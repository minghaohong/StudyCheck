from __future__ import annotations

import urllib.parse
import uuid
import webbrowser
import threading
from pathlib import Path
import time
from typing import Any, Callable

from learning import duration_backfill
from learning import watch_client as watch_client_mod
from learning import watch_monitor as watch_monitor_mod
from services import douyin_online, playback_http_service, playback_page_service, playback_service, resubmit_gate, video_service
from workflows import assignment_sync, cloud_profile, learning_progress, learning_timer, playback_page, runtime_context


# 观看门槛分母的可信下限：低于这个数认为是占位/解析失败，不是真实时长。
MIN_TRUSTED_WATCH_SECONDS = 5.0
# 没声明门槛、但知道片长时的兜底比例（与 progress_store.WATCH_COMPLETE_EFFECTIVE_RATIO 同口径）。
WATCH_REQUIRED_FALLBACK_RATIO = 0.85


def _positive_seconds(value: Any) -> float:
    """把任意输入转成正的秒数；非数、NaN、±inf、<=0 一律当「没有」。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if number != number or number in (float("inf"), float("-inf")) or number <= 0:
        return 0.0
    return number


def resolve_watch_duration_seconds(
    *,
    player_duration: Any = 0,
    item: dict[str, Any] | None = None,
    platform_duration: Any = 0,
    cached: Any = 0,
) -> float:
    """观看门槛的**分母**：唯一来源，四级优先，全缺就返回 0。

    1. 播放器 ``video.duration``（媒体自己报的，最可信）
    2. ``task_config`` 逐卡声明的 ``video_duration_seconds``
    3. 平台接口时长（B 站 duration 等）
    4. 上次已核验并落库的时长

    **不允许回退到作答窗口（1200 秒）**：那是「允许作答多久」，不是「视频多长」。
    返回 0 表示「不知道」，调用方必须据此跳过门槛，而不是猜一个数
    （不按文件大小、码率、时长文本反推）。
    """
    item = item or {}
    for candidate in (
        player_duration,
        item.get("video_duration_seconds"),
        # 0.11.x 起片长的权威来源是课程配置，课程视图把它单列成 ``declared_seconds``；
        # 只读 ``video_duration_seconds`` 的话，片长只在配置里的整门课会被判成
        # 「不知道多长」，门槛退回课程下限甚至 20 分钟 —— 学生看完也不动。
        item.get("declared_seconds"),
        platform_duration,
        cached,
    ):
        seconds = _positive_seconds(candidate)
        if seconds >= MIN_TRUSTED_WATCH_SECONDS:
            return seconds
    return 0.0


def resolve_required_seconds(
    item: dict[str, Any],
    rule: dict[str, Any] | None,
) -> tuple[int, int, str]:
    """算这张卡的观看门槛，返回 ``(required_seconds, watch_duration_seconds, source)``。

    - 第一来源：卡内声明的 ``watch_required_seconds``（task_config 逐卡，等于该集 md 时长）。
    - 第二来源：``video_duration_seconds * 0.85``（没声明门槛、但知道片长时）。
    - 云端 ``min_learning_seconds`` 只作**上限**：可以让长视频宽松，不许把短片门槛抬高。
    - 三者皆无 → 返回 0，交给下游「跳过闸门」。
    - **不看** ``timer.required_seconds``：那是 ``student_id + assignment_key`` 粒度，
      会把长卡门槛串给同作业的短片，是 41 秒卡被判 20 分钟的元凶之一。
    """
    rule = rule or {}
    declared_required = _positive_seconds(item.get("watch_required_seconds"))
    # 卡上的 ``video_duration_seconds`` 是缓存，课程配置里那份才是源；
    # 缓存空着而配置有值时，这里必须回落到 ``declared_seconds``，
    # 否则「有片长的课」照样按「片长未知」判定。
    declared_duration = _positive_seconds(item.get("video_duration_seconds")) or _positive_seconds(
        item.get("declared_seconds")
    )
    teacher_required = _positive_seconds(rule.get("min_learning_seconds"))

    if declared_required > 0:
        required, source = declared_required, "declared"
    elif declared_duration > 0:
        required, source = declared_duration * WATCH_REQUIRED_FALLBACK_RATIO, "duration_ratio"
    elif teacher_required > 0:
        required, source = teacher_required, "course_floor"
    else:
        return 0, int(round(declared_duration)), "unknown"

    if teacher_required > 0:
        required = min(required, teacher_required)      # 云端只能往下压
    if declared_duration > 0:
        required = min(required, declared_duration)     # 门槛不得超过本集片长
    return int(round(max(0.0, required))), int(round(declared_duration)), source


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
        consent_prompt: Callable[[str], bool] | None = None,
    ) -> None:
        self.log_callback = log_callback
        self.run_on_ui = run_on_ui
        self.refresh_learning_list = refresh_learning_list
        self.student_context_provider = student_context_provider or (lambda: None)
        self.timer_status_callback = timer_status_callback or (lambda _result: None)
        self.server = None
        self.server_thread = None
        # 0.15.0 C 轨：摄像头监测（key 为播放会话 session_id）。best-effort：
        # 任何一步失败都只记日志，绝不阻断播放；开关关/未同意时根本不建 monitor。
        self.consent_prompt = consent_prompt
        self._watch_monitors: dict[str, Any] = {}
        self._watch_runners: dict[str, Any] = {}
        self._watch_clients: dict[str, Any] = {}
        self._homework_trackers: dict[str, Any] = {}
        self._watch_last_state: dict[str, str] = {}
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
        # P1（2026-11-29 播放卡顿修复）：本地文件缺失要显性标记，解析出在线流
        # 也不清掉——播放页据此提示「先下载」，而不是静默回退到在线流。
        record["local_file_missing"] = video_path is None or local_file is None or not local_file.is_file()
        if video_path is None or local_file is None or not local_file.is_file():
            record["needs_download"] = True
            if source_url and video_service.is_douyin_url(source_url):
                record["source_url"] = source_url
                record["online_mode"] = False
                # P1-2：解析改后台线程（timeout 8 → 15），先开播放页骨架，
                # 解析完成再把直链填进已保存的会话记录；/video 代理按请求时
                # 读记录，解析完成前页面靠重试拿到新直链。同步等解析会让
                # 打开播放页卡住 8 秒以上，超时失败还直接判死刑。
                # 线程在 remember() 之后才启动（见下），保证它能拿到已保存的记录。
                record["stream_resolving"] = True
                record["stream_source"] = "resolving"
            else:
                self.log_callback(
                    "本地没有可用视频文件：请先在软件里「拉取视频」下载本条，再重新打开播放页。"
                )
        # 片长只认「下载下来的那个文件」：读得到就反补回进度卡，读不到按未知处理。
        # 学生 2026-11-20 明确要求：任何情况下都不要拿 20 分钟作答窗口兜底。
        if int(_positive_seconds(item.get("video_duration_seconds"))) <= 0:
            seconds = duration_backfill.ensure_item_duration(
                markdown_path, str(item.get("id") or ""), video_path=video_path
            )
            if seconds > 0:
                item = dict(item)
                item["video_duration_seconds"] = seconds
                if int(_positive_seconds(item.get("declared_seconds"))) <= 0:
                    item["declared_seconds"] = seconds
        context = self.student_context_provider() or {}
        student_id = str(context.get("student_id") or "").strip()
        assignment_name = str(context.get("assignment_name") or markdown_path.stem).strip()
        rule = assignment_sync.cached_rule_for_assignment(assignment_name)
        record["student_id"] = student_id
        record["assignment_key"] = str(rule.get("assignment_id") or assignment_name)
        # 观看门槛与「作答窗口」是两个字段，永远不许互相赋值：
        #   learning_session_duration_seconds = 作答窗口（20 分钟，playback_service 管）
        #   watch_duration_seconds           = 观看门槛的分母（真实片长，本文件管）
        # 历史上把前者复用成后者，才有「41 秒的卡要求看满 1200 秒」。
        required_seconds, declared_duration, duration_source = resolve_required_seconds(item, rule)
        record["required_seconds"] = required_seconds
        record["declared_video_duration_seconds"] = declared_duration
        record["watch_duration_seconds"] = declared_duration
        record["watch_duration_source"] = duration_source
        if declared_duration <= 0:
            # 片长未知：不猜、也不拿作答窗口顶替；下游按「跳过闸门」处理。
            self.log_callback(
                f"未能取得「{item.get('title') or item.get('url')}」的真实片长，"
                "本次按课程下限判定，不套用 20 分钟作答窗口。"
            )
        if student_id:
            timer = learning_timer.on_learning_start(
                student_id,
                record["required_seconds"],
                assignment_key=record["assignment_key"],
                # prof-batch2 附 B：video_key + 标题/URL/要求时长随会话创建上报。
                video_key=str(record.get("video_id") or ""),
                video_title=str(record.get("title") or ""),
                video_url=source_url,
                video_duration_seconds=float(record.get("declared_video_duration_seconds") or 0),
                learning_day_key=str(record.get("day_key") or ""),
            )
            record["authoritative_timer"] = timer
            self.run_on_ui(self.timer_status_callback, timer)
        # 0.15.0 C 轨：看视频才启动摄像头监测；做作业时长从打开播放页起计。
        self._start_watch_monitor(record)
        tracker = watch_monitor_mod.HomeworkFocusTracker()
        tracker.start()
        self._homework_trackers[str(record.get("session_id") or "")] = tracker
        # Persist only after student/rule/timer fields are attached. Otherwise
        # callbacks receive a stale copy with no student_id and Douyin's
        # authoritative low-supervision timer can never advance.
        self.sessions.remember(token, record)
        if record.get("stream_resolving"):
            threading.Thread(
                target=self._resolve_online_stream_in_background,
                args=(token, str(record.get("source_url") or "")),
                daemon=True,
                name="studycheck-stream-resolve",
            ).start()
        server_url = self.ensure_server()
        url = f"{server_url}/player?token={urllib.parse.quote(token)}"
        if open_browser:
            webbrowser.open(url)
        self.log_callback(f"已打开本地学习播放器：{item.get('title') or item.get('url')}")
        return url

    def _resolve_online_stream_in_background(self, token: str, source_url: str) -> None:
        """后台解析抖音直链（P1-2），解析完成直接更新已保存的会话记录。

        注意：remember() 存的是 record 的副本，这里必须改 self.tokens 里
        那份已保存的记录（/video 代理按请求时读它），改 open_player 的
        局部 record 没有用。解析失败时只清 resolving 标志，页面按
        needs_download 走「先拉取视频」提示，不阻断播放页打开。
        """
        try:
            resolved = douyin_online.resolve_online_stream(source_url, timeout=15)
        except Exception as exc:  # 解析失败不能阻断普通播放器打开
            resolved = {"ok": False, "error": str(exc)}
        stored = self.tokens.get(token)
        if stored is None:
            return  # 播放页已过期/关闭，本次解析结果不再有人消费
        if isinstance(resolved, dict) and resolved.get("ok") and resolved.get("stream_url"):
            stream_url = str(resolved["stream_url"])
            # P0-1：刚解析到的直链也可能已过期（缓存/慢解析），过期不入库，
            # 否则播放页一打开就拿到一条死链；local_file_missing 保持 True，
            # 播放页继续提示先下载。
            if douyin_online.is_stream_url_expired(stream_url):
                stored["stream_resolving"] = False
                stored["stream_source"] = "missing_local_file"
                self.run_on_ui(
                    self.log_callback,
                    "解析到的在线直链已过期，请重新打开播放页重试，或先在软件里下载本条视频。",
                )
            else:
                stored["online_stream_url"] = stream_url
                stored["online_mode"] = False
                stored["needs_download"] = False
                stored["stream_source"] = str(resolved.get("source") or "resolved_stream")
                stored["stream_resolving"] = False
                self.run_on_ui(self.log_callback, "抖音已切换为本地流式监控模式。")
        else:
            stored["stream_resolving"] = False
            stored["stream_source"] = "missing_local_file"
            self.run_on_ui(
                self.log_callback,
                "本地没有可用视频文件：请先在软件里「拉取视频」下载本条，再重新打开播放页。",
            )
        try:
            self.sessions.write_sessions()
        except Exception:
            pass

    @staticmethod
    def expired_message() -> str:
        return "播放页已过期或软件已重启。请回到软件里重新选择该视频，再点击保存作业。"

    def render_player_page(self, token: str, record: dict[str, Any]) -> str:
        page = playback_page.build_page_context(token, record)
        window = self.answer_window(record)
        # 只有真的取到值才覆盖：以前无条件写 str(int(... or 0))，
        # 窗口未建立/已过期时会把 build_page_context 里的合理默认值覆盖成
        # "0" / "0.0"，播放页据此认为「本视频没有作答窗口」，
        # 前端于是各自去硬编码 20 分钟——这正是「作答窗口 20 分钟」散落各处的源头。
        expires_at = float(window.get("expires_at") or 0)
        if expires_at > 0:
            page["learning_session_expires_at"] = str(expires_at)
        window_seconds = int(window.get("duration_seconds") or 0)
        if window_seconds > 0:
            page["learning_session_duration_seconds"] = str(window_seconds)
        page["initial_window_granted"] = "true" if window.get("granted") else "false"
        page["initial_grant_pending"] = "true" if window.get("needs_activation") else "false"
        page["pending_window_seconds"] = str(int(window.get("pending_window_seconds") or 0))
        page["pending_pickup_expires_at"] = str(float(window.get("pickup_expires_at") or 0))
        page["window_reopenable"] = "true" if window.get("reopenable") else "false"
        # 0.15.0 C 轨：播放页常驻监测标识（不可隐藏）+ 两行实时时长。
        watch = self._watch_status(record)
        page["watch_monitoring"] = "true" if (watch and watch.get("monitoring")) else "false"
        page["watch_durations_text"] = (
            f"看视频 {watch['durations']['watch_text']} · 做作业 {watch['durations']['homework_text']}"
            if watch else ""
        )
        # P1-2：直链解析状态供播放页脚本用（后台解析完成前页面靠重试拿新直链）。
        page["stream_resolving"] = "true" if record.get("stream_resolving") else "false"
        page["has_online_stream"] = "true" if str(record.get("online_stream_url") or "").strip() else "false"
        page["has_online_source"] = "true" if str(record.get("source_url") or "").strip() else "false"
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

    def delete_video(self, record: dict[str, Any]) -> dict[str, Any]:
        """播放页「删除文件」：只删已下载的媒体文件（软删进 _trash），绝不动作业。"""
        return video_service.delete_local_video_files(
            Path(str(record.get("markdown_path") or "")),
            str(record.get("video_id") or ""),
        )

    def redownload_video(self, record: dict[str, Any]) -> dict[str, Any]:
        """播放页「重新下载这条」：丢线程池后台重下，立刻返回 started=True 不阻塞轮询。"""
        markdown_path = Path(str(record.get("markdown_path") or ""))
        video_id = str(record.get("video_id") or "")
        # 重下是分钟级慢操作（几百 MB），同步等会让播放页的进度轮询断掉。
        # 丢线程池后立刻返回受理，前端提示「已开始重新下载，完成后刷新本页」。
        threading.Thread(
            target=video_service.redownload_single_video,
            args=(markdown_path, video_id),
            kwargs={"emit": lambda msg: self.run_on_ui(self.log_callback, msg)},
            daemon=True,
        ).start()
        return {"started": True, "video_id": video_id}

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
        # P0-2 纯心跳：播放页本地模式每 5 秒发一次，只保服务端会话不丢。
        # 不调 record_video_watch（进度落盘仍保持 30 秒节流），只走服务端计时。
        if payload.get("heartbeat_only"):
            result: dict[str, Any] = {"ok": True, "heartbeat_only": True}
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
                self.run_on_ui(self.timer_status_callback, timer)
            self._feed_watch_monitor(record, payload)
            watch_status = self._watch_status(record)
            if watch_status is not None:
                result["watch_monitor"] = watch_status
            return result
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
            # 仅官方外链页沿用低监管计时；本地/可监控媒体必须以实际播放证据为准。
            # 卡住、暂停或解码失败不代表有效观看，不能用服务器墙钟补足观看时长。
            if bool(record.get("online_mode")) and timer.get("ok") is not False:
                effective = max(0.0, float(timer.get("effective_seconds") or 0))
                # 分母：播放器 > 卡片声明 > 平台接口 > 上次落库；全无 → 本条证据不落盘。
                watch_duration = resolve_watch_duration_seconds(
                    player_duration=payload.get("duration_seconds"),
                    item={"video_duration_seconds": record.get("declared_video_duration_seconds")},
                    platform_duration=record.get("platform_duration_seconds"),
                    cached=record.get("watch_duration_seconds"),
                )
                # 门槛只认本卡自己的值；**不用** timer.required_seconds（作业级，会串卡）。
                required = _positive_seconds(record.get("required_seconds"))
                if watch_duration > 0:
                    required = (
                        min(required, watch_duration)
                        if required > 0
                        else watch_duration * WATCH_REQUIRED_FALLBACK_RATIO
                    )
                if watch_duration <= 0 or required <= 0:
                    self.log_callback(
                        "本集真实片长未知，本次低监管观看证据不落盘（不再回退 1200 秒作答窗口）。"
                    )
                else:
                    watched = min(effective, watch_duration)
                    low_supervision_payload = dict(payload)
                    low_supervision_payload.update(
                        {
                            "duration_seconds": watch_duration,
                            "watched_seconds": watched,
                            # 墙钟不从 position 派生：否则 41 秒的卡也能算出 100% 位置。
                            "position_seconds": 0.0,
                            "supervision_mode": "official_page_low",
                            "authoritative_timer": True,
                            "low_supervision_seconds": watched,
                            "low_supervision_required_seconds": required,
                            "low_supervision_eligible": bool(timer.get("eligible"))
                            or watched >= required,
                        }
                    )
                    result = learning_progress.record_video_watch(
                        Path(str(record["markdown_path"])),
                        str(record["video_id"]),
                        low_supervision_payload,
                    )
                    result["authoritative_timer"] = timer
            self.run_on_ui(self.timer_status_callback, timer)
        self._feed_watch_monitor(record, payload)
        watch_status = self._watch_status(record)
        if watch_status is not None:
            result["watch_monitor"] = watch_status
        return result

    def complete_video(self, record: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        progress = self.record_progress(record, payload)
        timer = progress.get("authoritative_timer") if isinstance(progress, dict) else None
        # 绝对秒数闸门。门槛 = 本集片长 × 0.85，与播放页 completionReady
        # （watchedRatio >= 0.85）同口径：以前用卡上声明的 required_seconds
        # （常等于整集片长，即 100%），页面 85% 自动完成、服务端却要 100%，
        # 255 秒看完仍被服务端判未达标。片长未知时整道闸跳过——
        # 「未知」只影响本次是否记为完成，不清已有进度、也不写 completed=false。
        required_gate = int(float(record.get("required_seconds") or 0))
        watch_duration = int(float(record.get("watch_duration_seconds") or 0))
        if watch_duration > 0:
            required_gate = round(watch_duration * 0.85)
        if watch_duration > 0 and required_gate > 0:
            required_gate = min(required_gate, watch_duration)
        if watch_duration > 0 and required_gate > 0:
            effective = int(float((timer or {}).get("effective_seconds") or 0))
            # 服务端的 eligible 是按「作业级 required」算的：长卡门槛会串给短卡，
            # 于是 41 秒的卡看满 701 秒仍被判不合格。这里改成本卡口径直接比：
            # 服务端达标，或本卡有效时长已到本卡门槛，二者任一即放行。
            if not bool((timer or {}).get("eligible")) and effective < required_gate:
                raise ValueError(
                    f"服务端学习计时尚未达标（{effective}/{required_gate} 秒），暂不能完成本视频。"
                )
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
            activate_resubmit=self.activate_resubmit,
            # P0-1：/video 播放前校验 dy_q、过期重解析后把新直链写回会话并落盘。
            save_sessions=lambda: self.sessions.write_sessions(),
        )
        # 单卡删除 / 重新下载（用户要求：视频卡住时降级本地播放也没用，要能单独
        # 删掉重下）。绑定真实实现；删除只动媒体文件、软删进 _trash，作业不动。
        callbacks.delete_video = self.delete_video
        callbacks.redownload_video = self.redownload_video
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


    # ==== 0.15.0 摄像头监测（C 轨） begin ====
    def _watch_session_key(self, record: dict[str, Any]) -> str:
        return str(record.get("session_id") or "")

    def _start_watch_monitor(self, record: dict[str, Any]) -> None:
        """开播放页时启动监测。开关关 / 未同意 / 无会话时直接跳过（不初始化摄像头）。"""
        try:
            timer = record.get("authoritative_timer") or {}
            session_id = str(timer.get("session_id") or "")
            student_id = str(record.get("student_id") or "")
            if not session_id or not student_id:
                return
            config = runtime_context.load_config()
            client = watch_client_mod.WatchClient(
                config.backend_base_url, config.device_token, student_id)
            key = self._watch_session_key(record)
            self._watch_clients[key] = client
            try:
                status = client.fetch_status(str(record.get("assignment_key") or ""))
            except Exception as exc:
                self.log_callback(f"摄像头监测状态拉取失败，本次不启动监测：{exc}")
                return
            if not status.get("enabled"):
                return
            consent_store = watch_monitor_mod.ConsentStore(
                runtime_context.DATA_DIR / "watch_consent.json")
            consented = bool(consent_store.load().get("granted")) or bool(status.get("consented"))
            if not consented:
                granted = False
                if self.consent_prompt is not None:
                    try:
                        granted = bool(self.consent_prompt(watch_monitor_mod.CONSENT_TEXT))
                    except Exception:
                        granted = False
                if not granted:
                    record["watch_monitor_needs_consent"] = True
                    self.log_callback("未同意摄像头监测，本次不启动监测；观看时长不计入门禁。")
                    return
                consent_store.save(True)
                try:
                    client.send_consent(True, text_version=watch_monitor_mod.CONSENT_TEXT_VERSION)
                except Exception as exc:
                    self.log_callback(f"同意记录同步到服务端失败：{exc}")
            monitor = watch_monitor_mod.WatchMonitor(
                on_event=lambda event, _r=record: self._handle_watch_event(_r, event))
            state = monitor.start(session_id=session_id,
                                  video_key=str(record.get("video_id") or ""),
                                  consented=True)
            self._watch_monitors[key] = monitor
            if state == "monitoring":
                runner = watch_monitor_mod.WatchMonitorRunner(
                    monitor, on_error=lambda exc: self.log_callback(f"摄像头监测异常：{exc}"))
                runner.start()
                self._watch_runners[key] = runner
                self._report_watch_state(record, "ok")
            else:
                self.log_callback(f"摄像头监测未启动（{state}）：观看时长不计入门禁。")
                if state in ("camera_unavailable", "no_consent"):
                    self._report_watch_state(record, state)
        except Exception as exc:
            self.log_callback(f"摄像头监测启动失败，本次不监测：{exc}")

    def _handle_watch_event(self, record: dict[str, Any], event: dict[str, Any]) -> None:
        etype = str(event.get("type") or "")
        if etype == "warn_capture":
            self.log_callback("即将拍照留证（摄像头监测）")
        elif etype == "captured":
            threading.Thread(target=self._upload_watch_evidence, args=(record, event),
                             daemon=True, name="studycheck-watch-upload").start()
        elif etype == "absence_alert":
            self.log_callback("摄像头监测：在屏幕前未检测到人，已暂停观看时长累计，请回到屏幕前。")
            self._report_watch_state(record, "absent", "连续 2 分钟无面孔")
        elif etype == "presence_restored":
            self.log_callback("摄像头监测：已回到屏幕前，恢复观看时长累计。")
            self._report_watch_state(record, "ok")
        elif etype == "camera_unavailable":
            self.log_callback(f"摄像头不可用，观看时长不计入门禁：{event.get('detail') or ''}")
            self._report_watch_state(record, "camera_unavailable", str(event.get("detail") or ""))

    def _upload_watch_evidence(self, record: dict[str, Any], event: dict[str, Any]) -> None:
        key = self._watch_session_key(record)
        client = self._watch_clients.get(key)
        if client is None:
            return
        try:
            client.upload_evidence(
                session_id=str(event.get("session_id") or ""),
                video_key=str(event.get("video_key") or ""),
                captured_at=str(event.get("captured_at") or ""),
                position_seconds=float(event.get("position_seconds") or 0),
                face_present=bool(event.get("face_present")),
                jpeg_bytes=bytes(event.get("jpeg_bytes") or b""),
                course_key=str(record.get("assignment_key") or ""))
        except Exception as exc:
            # 上传失败只记日志、不阻断播放；该时段观看时长由门禁按“未收到证据”处理。
            self.log_callback(f"监测照片上传失败：{exc}")

    def _report_watch_state(self, record: dict[str, Any], state: str, detail: str = "") -> None:
        key = self._watch_session_key(record)
        if self._watch_last_state.get(key) == state:
            return
        client = self._watch_clients.get(key)
        timer = record.get("authoritative_timer") or {}
        session_id = str(timer.get("session_id") or "")
        if client is None or not session_id:
            return
        try:
            client.report_state(session_id, state, detail)
            self._watch_last_state[key] = state
        except Exception:
            pass

    def _feed_watch_monitor(self, record: dict[str, Any], payload: dict[str, Any]) -> None:
        """播放页心跳/事件喂给监测：暂停、关闭、完成即停拍；切到答题页即停。"""
        key = self._watch_session_key(record)
        monitor = self._watch_monitors.get(key)
        if monitor is None:
            return
        event = str(payload.get("event") or "progress")
        try:
            position = float(payload.get("position_seconds") or 0)
        except (TypeError, ValueError):
            position = 0.0
        monitor.set_playing(event not in {"pause", "close", "complete"}, position)
        if event == "complete":
            monitor.set_page(watch_monitor_mod.PAGE_ANSWER)
        if event == "close":
            self._stop_watch_monitor(record)

    def _stop_watch_monitor(self, record: dict[str, Any]) -> None:
        key = self._watch_session_key(record)
        runner = self._watch_runners.pop(key, None)
        if runner is not None:
            try:
                runner.stop()
            except Exception:
                pass
        monitor = self._watch_monitors.pop(key, None)
        if monitor is not None:
            try:
                monitor.stop()
            except Exception:
                pass
        tracker = self._homework_trackers.pop(key, None)
        if tracker is not None:
            try:
                tracker.stop()
            except Exception:
                pass

    def _watch_status(self, record: dict[str, Any]) -> dict[str, Any] | None:
        """C4 两行实时数字 + 监测状态；无监测时返回 None（页面不显示标识）。"""
        key = self._watch_session_key(record)
        monitor = self._watch_monitors.get(key)
        if monitor is None:
            return None
        timer = record.get("authoritative_timer") or {}
        try:
            watch_seconds = float(timer.get("effective_seconds") or 0)
        except (TypeError, ValueError):
            watch_seconds = 0.0
        tracker = self._homework_trackers.get(key)
        homework_seconds = float(tracker.elapsed()) if tracker is not None else 0.0
        try:
            required = float(record.get("required_seconds") or 0)
        except (TypeError, ValueError):
            required = 0.0
        status = monitor.status()
        status["durations"] = watch_monitor_mod.durations_summary(
            watch_seconds, homework_seconds, required_seconds=required)
        return status
    # ==== 0.15.0 摄像头监测（C 轨） end ====
