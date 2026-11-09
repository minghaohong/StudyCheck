from __future__ import annotations

import urllib.parse
import uuid
import webbrowser
import threading
from pathlib import Path
import time
from typing import Any, Callable

from services import douyin_online, playback_http_service, playback_page_service, playback_service, resubmit_gate, video_service
from workflows import assignment_sync, cloud_profile, learning_progress, learning_timer, playback_page


def resolve_required_seconds(item: dict[str, Any], rule: dict[str, Any] | None) -> tuple[int, int]:
    """算这张卡的观看门槛，返回 ``(required_seconds, declared_video_duration_seconds)``。

    - ``required_seconds``：云端要求与卡内声明的观看时长取较小者。云端规则可以比长视频宽松，
      但不能比卡里声明的视频还长——否则 41 秒的短片会继承 1200 秒门槛，永远过不去。
    - 任一侧缺失（为 0）时保留云端值；云端也没有时交给在线兜底逻辑处理，本地播放器进度门槛仍然生效。
    - ``declared_video_duration_seconds`` 只用于展示与诊断，不参与判定。
    """
    rule = rule or {}
    declared_required = max(0, int(item.get("watch_required_seconds") or 0))
    teacher_required = max(0, int(rule.get("min_learning_seconds") or 0))
    declared_duration = max(0, int(item.get("video_duration_seconds") or declared_required))
    required = (
        min(teacher_required, declared_required)
        if teacher_required > 0 and declared_required > 0
        else teacher_required
    )
    return required, declared_duration


class PlaybackController:
    def __init__(
        self,
        *,
        sessions_path: Path,
        log_callback: Callable[[str], None],
        run_on_ui: Callable[..., None],
        refresh_learning_list: Callable[[], None],
        student_context_provider: Callable[[], dict[str, Any] | None] | None = None,
        timer_status_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.log_callback = log_callback
        self.run_on_ui = run_on_ui
        self.refresh_learning_list = refresh_learning_list
        self.student_context_provider = student_context_provider or (lambda: None)
        self.timer_status_callback = timer_status_callback or (lambda _result: None)
        self.server = None
        self.server_thread = None
        self.sessions = playback_service.PlaybackSessionStore(
            sessions_path,
            log_callback=log_callback,
        )
        self.tokens = self.sessions.tokens

    def open_player(self, markdown_path: Path, item: dict[str, Any], video_path: Path | None = None, *, open_browser: bool = True) -> str:
        token = uuid.uuid4().hex
        record: dict[str, Any] = {
            "markdown_path": str(markdown_path.resolve()),
            "video_id": str(item["id"]),
            "video_path": str(video_path.resolve()) if video_path is not None else "",
            "title": str(item.get("title") or f"视频 {item.get('index', '')}"),
            "session_id": uuid.uuid4().hex,
            "learning_session_duration_seconds": playback_service.answer_window_seconds(markdown_path),
            "day_key": str(item.get("day_key") or ""),
            "day_label": str(item.get("day_label") or ""),
        }
        # D4：本地没有可用视频文件时，统一提示「先拉取视频」；
        # 只有在真的解析到可监控的在线流时才走在线链路，**不再**默认降级成
        # 「打开抖音官方页」外链（旧行为会把外链观看误记成学习进度）。
        source_url = str(item.get("url") or "").strip()
        local_file = Path(str(video_path)) if video_path is not None else None
        if video_path is None or local_file is None or not local_file.is_file():
            record["needs_download"] = True
            if source_url and video_service.is_douyin_url(source_url):
                record["source_url"] = source_url
                try:
                    resolved = douyin_online.resolve_online_stream(source_url, timeout=8)
                except Exception as exc:  # 解析失败不能阻断普通播放器打开
                    resolved = {"ok": False, "error": str(exc)}
                if isinstance(resolved, dict) and resolved.get("ok") and resolved.get("stream_url"):
                    record["online_stream_url"] = str(resolved["stream_url"])
                    record["online_mode"] = False
                    record["needs_download"] = False
                    record["stream_source"] = str(resolved.get("source") or "resolved_stream")
                    self.log_callback("抖音已切换为本地流式监控模式。")
                else:
                    record["online_mode"] = False
                    record["stream_source"] = "missing_local_file"
                    self.log_callback(
                        "本地没有可用视频文件：请先在软件里「拉取视频」下载本条，再重新打开播放页。"
                    )
            else:
                self.log_callback(
                    "本地没有可用视频文件：请先在软件里「拉取视频」下载本条，再重新打开播放页。"
                )
        context = self.student_context_provider() or {}
        student_id = str(context.get("student_id") or "").strip()
        assignment_name = str(context.get("assignment_name") or markdown_path.stem).strip()
        rule = assignment_sync.cached_rule_for_assignment(assignment_name)
        record["student_id"] = student_id
        record["assignment_key"] = str(rule.get("assignment_id") or assignment_name)
        # 云端规则与卡内声明取较小者，避免短片继承不可能的 1200 秒门槛；
        # 判据集中在 resolve_required_seconds，便于单测与复用。
        required_seconds, declared_duration = resolve_required_seconds(item, rule)
        record["required_seconds"] = required_seconds
        record["declared_video_duration_seconds"] = declared_duration
        # The official Douyin page cannot expose media duration.  When the
        # teacher has not supplied a cloud-side minimum, use the MD's explicit
        # answer window (20 minutes by default) as a real low-supervision gate;
        # a zero-second timer would otherwise grant completion immediately.
        if bool(record.get("online_mode")) and record["required_seconds"] <= 0:
            record["required_seconds"] = int(record["learning_session_duration_seconds"])
        if student_id:
            timer = learning_timer.on_learning_start(
                student_id,
                record["required_seconds"],
                assignment_key=record["assignment_key"],
            )
            record["authoritative_timer"] = timer
            self.run_on_ui(self.timer_status_callback, timer)
        # Persist only after student/rule/timer fields are attached. Otherwise
        # callbacks receive a stale copy with no student_id and Douyin's
        # authoritative low-supervision timer can never advance.
        self.sessions.remember(token, record)
        server_url = self.ensure_server()
        url = f"{server_url}/player?token={urllib.parse.quote(token)}"
        if open_browser:
            webbrowser.open(url)
        self.log_callback(f"已打开本地学习播放器：{item.get('title') or item.get('url')}")
        return url

    @staticmethod
    def expired_message() -> str:
        return "播放页已过期或软件已重启。请回到软件里重新选择该视频，再点击保存作业。"

    def render_player_page(self, token: str, record: dict[str, Any]) -> str:
        page = playback_page.build_page_context(token, record)
        window = self.answer_window(record)
        page["learning_session_expires_at"] = str(float(window.get("expires_at") or 0))
        page["learning_session_duration_seconds"] = str(int(window.get("duration_seconds") or 0))
        page["initial_window_granted"] = "true" if window.get("granted") else "false"
        page["initial_grant_pending"] = "true" if window.get("needs_activation") else "false"
        page["pending_window_seconds"] = str(int(window.get("pending_window_seconds") or 0))
        page["pending_pickup_expires_at"] = str(float(window.get("pickup_expires_at") or 0))
        page["window_reopenable"] = "true" if window.get("reopenable") else "false"
        return playback_page_service.render_player_page(page)

    def answer_window(self, record: dict[str, Any]) -> dict[str, Any]:
        """当前视频作业的绝对作答窗口状态。"""
        return playback_service.answer_window_state(
            self.sessions.sessions_path,
            record.get("markdown_path"),
            str(record.get("day_key") or ""),
            video_id=str(record.get("video_id") or ""),
        )

    def _resubmit_context(self) -> dict[str, Any]:
        context = resubmit_gate.current_context()
        context.update({key: value for key, value in (self.student_context_provider() or {}).items() if value not in (None, "")})
        return context

    def request_resubmit(self, record: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        window = self.answer_window(record)
        if not window.get("enabled") or not window.get("frozen"):
            raise ValueError("作答窗口尚未到期，或视频尚未通过观看核验。")
        result = resubmit_gate.open_request(
            record, self._resubmit_context(), str(payload.get("reason") or ""),
            requested_minutes=payload.get("requested_minutes"),
        )
        result["answer_window"] = self.answer_window(record)
        return result

    def resubmit_status(self, record: dict[str, Any]) -> dict[str, Any]:
        result = resubmit_gate.sync_status(record, self._resubmit_context(), force=True)
        result["answer_window"] = self.answer_window(record)
        return result

    def activate_resubmit(self, record: dict[str, Any]) -> dict[str, Any]:
        """学生点「开始补时」：此刻才开始计时（服务端幂等，重复点不会延长）。"""
        result = resubmit_gate.activate(record, self._resubmit_context())
        result["answer_window"] = self.answer_window(record)
        return result

    def save_homework(self, record: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        # 作答窗口只在「视频核验完成」后开启，所以保存草稿本身不能创建窗口；
        # 窗口一旦过了截止时间，保存/改答案必须被冻结（作业不再可作答）。
        state = self._require_open_learning_window(record)
        result = learning_progress.save_video_homework(Path(str(record["markdown_path"])), str(record["video_id"]), payload)
        result["answer_window"] = self._window_payload(record, state)
        return result

    def upload_attachment(self, record: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        state = self._require_open_learning_window(record)
        result = learning_progress.upload_homework_attachment(
            Path(str(record["markdown_path"])),
            str(record["video_id"]),
            str(payload.get("field_key") or ""),
            str(payload.get("file_name") or ""),
            payload.get("content") if isinstance(payload.get("content"), bytes) else b"",
            str(payload.get("content_type") or ""),
        )
        result["answer_window"] = self._window_payload(record, state)
        return result

    def delete_attachment(self, record: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        state = self._require_open_learning_window(record)
        result = learning_progress.delete_homework_attachment(
            Path(str(record["markdown_path"])),
            str(record["video_id"]),
            str(payload.get("field_key") or ""),
            str(payload.get("saved_path") or ""),
        )
        result["answer_window"] = self._window_payload(record, state)
        return result

    def record_progress(self, record: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        result = learning_progress.record_video_watch(Path(str(record["markdown_path"])), str(record["video_id"]), payload)
        student_id = str(record.get("student_id") or "")
        if student_id:
            timer = learning_timer.on_learning_event(
                student_id,
                event=str(payload.get("event") or "progress"),
                video_key=str(record.get("video_id") or ""),
                position_seconds=float(payload.get("position_seconds") or 0),
                assignment_key=str(record.get("assignment_key") or ""),
            )
            record["authoritative_timer"] = timer
            result["authoritative_timer"] = timer
            # Official-page Douyin cannot expose media duration because of
            # cross-origin restrictions. Persist the server-authoritative wall
            # clock as low-supervision evidence so submit validation can use the
            # same 20-minute requirement instead of a permanent 0/0 ratio.
            # 2026-11-04：内置播放器卡住/解码失败时同样走这条路——媒体时间不可信，
            # 但服务端墙钟还在走，学生不能因为机器卡就交不了作业（逻辑对冲）。
            degraded = bool(payload.get("degraded_playback")) and not bool(record.get("online_mode"))
            if (bool(record.get("online_mode")) or degraded) and timer.get("ok") is not False:
                effective = max(0.0, float(timer.get("effective_seconds") or 0))
                required = max(0.0, float(timer.get("required_seconds") or record.get("required_seconds") or 0))
                if required <= 0:
                    # 老师没给最短学习时长时：在线页用 md 的作答窗口，本地降级用视频时长。
                    required = float(
                        record.get("learning_session_duration_seconds")
                        or payload.get("duration_seconds")
                        or 0
                    )
                low_supervision_payload = dict(payload)
                low_supervision_payload.update(
                    {
                        "duration_seconds": required,
                        "watched_seconds": effective,
                        "position_seconds": min(effective, required) if required > 0 else effective,
                        "supervision_mode": "official_page_low",
                        "authoritative_timer": True,
                        "low_supervision_seconds": effective,
                        "low_supervision_required_seconds": required,
                        "low_supervision_eligible": bool(timer.get("eligible"))
                        or (required > 0 and effective >= required),
                    }
                )
                result = learning_progress.record_video_watch(
                    Path(str(record["markdown_path"])),
                    str(record["video_id"]),
                    low_supervision_payload,
                )
                result["authoritative_timer"] = timer
            self.run_on_ui(self.timer_status_callback, timer)
        return result

    def complete_video(self, record: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        progress = self.record_progress(record, payload)
        timer = progress.get("authoritative_timer") if isinstance(progress, dict) else None
        if int(record.get("required_seconds") or 0) > 0 and not bool((timer or {}).get("eligible")):
            effective = int(float((timer or {}).get("effective_seconds") or 0))
            required = int(record.get("required_seconds") or 0)
            raise ValueError(f"服务端学习计时尚未达标（{effective}/{required} 秒），暂不能完成本视频。")
        result = learning_progress.set_video_completed(Path(str(record["markdown_path"])), str(record["video_id"]), True)
        if isinstance(result, dict) and result.get("ok") is False:
            # 观看证据没达标时 set_video_completed 会返回 ok=False（而不是抛异常）。
            # 这种情况不能顺手把 20 分钟窗口开起来 —— 窗口的起点是「核验成功」。
            result["answer_window"] = self.answer_window(record)
            return result
        # 单视频核验成功即开启该视频的绝对作答窗口；重播不得刷新。
        record.update(self.sessions.create_learning_session(record, restart_if_expired=False))
        self.sessions.write_sessions()
        # 作答窗口创建后立即异步同步，避免学生尚未保存答案就换机时重置计时。
        # 云端不可达不影响本地作答；保存答案时还会再次同步。
        context = self.student_context_provider() or {}
        student_name = str(context.get("student_name") or context.get("student_id") or "").strip()
        school_name = str(context.get("school_name") or "").strip()
        recovery_code = str(context.get("recovery_code") or "").strip()
        if student_name and school_name and recovery_code:
            threading.Thread(
                target=self._sync_answer_window,
                args=(student_name, school_name, recovery_code),
                daemon=True,
                name="studycheck-window-sync",
            ).start()
        result["learning_session_expires_at"] = record.get("learning_session_expires_at")
        result["learning_session_duration_seconds"] = record.get("learning_session_duration_seconds")
        result["answer_window"] = self.answer_window(record)
        return result

    def _sync_answer_window(self, student_name: str, school_name: str, recovery_code: str) -> None:
        try:
            cloud_profile.push_current(student_name, school_name, recovery_code)
        except Exception as exc:
            self.log_callback(f"作答窗口暂未同步云端，保存作业时会重试：{exc}")

    def _day_watch_requirement_met(self, record: dict[str, Any]) -> bool:
        """开启作答计时（窗口）的条件：**本次已保存作业的视频**都达到观看标准。

        判定复用提交前清单里的 ``watch`` 检查（唯一口径）。该检查自 v0.9.0 起
        只统计「已保存作业的视频」，未做的视频算「还没开始」而不是「没达标」，
        因此单池模式下（一个学习日几十上百个视频）不会因为大片未开始而永远开不了窗口。
        """
        markdown_path = str(record.get("markdown_path") or "")
        day_key = str(record.get("day_key") or "")
        if not markdown_path or not day_key:
            return True
        try:
            from learning import day_submit_store

            readiness = day_submit_store.course_day_readiness(Path(markdown_path), day_key)
        except Exception as exc:  # 读取失败不阻断学习
            self.log_callback(f"观看达标判定失败，本次暂不开启作答窗口：{exc}")
            return False
        watch = next((check for check in readiness.get("checks") or [] if check.get("code") == "watch"), None)
        if watch is None:
            return True
        return bool(watch.get("passed"))

    def ensure_server(self) -> str:
        if self.server is not None:
            host, port = self.server.server_address
            return f"http://{host}:{port}"

        callbacks = playback_http_service.PlaybackCallbacks(
            record_for_token=self.sessions.record_for_token,
            expired_message=self.expired_message,
            render_player=self.render_player_page,
            refresh_learning_list=lambda: self.run_on_ui(self.refresh_learning_list),
            log=lambda message: self.run_on_ui(self.log_callback, message),
            save_homework=self.save_homework,
            upload_attachment=self.upload_attachment,
            delete_attachment=self.delete_attachment,
            record_progress=self.record_progress,
            complete_video=self.complete_video,
            request_resubmit=self.request_resubmit,
            resubmit_status=self.resubmit_status,
        )
        self.server, self.server_thread, server_url = playback_http_service.start_server(callbacks)
        return server_url

    def shutdown_server(self) -> None:
        server = self.server
        if server is None:
            return
        self.server = None
        try:
            server.shutdown()
        except Exception:
            pass
        try:
            server.server_close()
        except Exception:
            pass
        thread = self.server_thread
        self.server_thread = None
        if thread and thread.is_alive():
            try:
                thread.join(timeout=2)
            except RuntimeError:
                pass
    def _require_open_learning_window(self, record: dict[str, Any]) -> dict[str, Any]:
        """单视频核验后才开始计时；窗口未开时允许存草稿，过期后冻结编辑。

        旧实现在「窗口尚未开启」时直接抛 ValueError，播放页只能显示一句没有
        原因的「保存失败，请回到软件重新打开视频后再试」，学生写好的答案也没
        落盘 —— 这就是作业保存失败的主因（视频还没核验完 / 核验被拒时不给存）。

        现在的口径分三层：
          - 窗口已冻结（20 分钟用尽）→ 仍然拒绝修改，防作弊语义不变；
          - 窗口未开启（还没通过观看核验）→ 允许落盘保存，标记 pending，
            由提交环节再校验「已核验 + 已完成作答」，不在这里卡人；
          - 窗口开启中 → 正常保存，并回填倒计时给播放页。
        """
        window = self.answer_window(record)
        if window.get("frozen"):
            try:
                resubmit_gate.sync_status(record, self._resubmit_context())
            except resubmit_gate.ResubmitError:
                pass  # Offline/unsupported never bypasses the absolute deadline.
            window = self.answer_window(record)
        if not window.get("enabled"):
            return {"enabled": False, "pending": True}
        expires_at = float(window.get("expires_at") or 0)
        if expires_at and time.time() >= expires_at:
            raise ValueError(str(window.get("frozen_text") or "作答窗口已结束，作业已冻结。"))
        record["learning_session_expires_at"] = expires_at
        record["learning_session_started_at"] = window.get("started_at")
        record["learning_session_duration_seconds"] = window.get("duration_seconds")
        return {"enabled": True, "pending": False}

    def _window_payload(self, record: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
        window = self.answer_window(record)
        window["pending"] = bool(state.get("pending"))
        return window

