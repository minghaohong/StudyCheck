from __future__ import annotations

import json
import threading
import tkinter as tk
import uuid
from pathlib import Path
from tkinter import messagebox
from typing import Any

from learning import video_items
from services import learning_recorder
from workflows import assignment_sync, cloud_submit, codex_setup, course_view, day_submit, submission_bus, submit_review


def _null_score_on_grader_fault(result: dict) -> None:
    """prof-batch2 第 4 项：自查失败是批改器故障时，载荷不带 0 分。

    score 置 None（不是 0），另记 grade_pending_reason='grader_fault'；
    接收端据此写 NULL + status=needs_manual_review。真实 0 分（内容问题、
    无故障信号）原样保留。
    """
    issues = result.get("issues") or []
    issue_texts = []
    for item in issues:
        if isinstance(item, dict):
            issue_texts.append(str(item.get("type") or "") + str(item.get("message") or ""))
        else:
            issue_texts.append(str(item))
    summary = str(result.get("summary") or "")
    extra = result.get("extra") if isinstance(result.get("extra"), dict) else {}
    self_check = extra.get("self_check") if isinstance(extra.get("self_check"), dict) else {}
    fault = (
        str(result.get("status") or "").strip().lower() in {"error", "needs_manual_review"}
        and (
            any("runtime_error" in text for text in issue_texts)
            or "Codex 不可用" in summary
            or "Codex CLI 返回异常" in summary
            or (self_check.get("passed") is False and float(self_check.get("duration_seconds") or 0) == 0)
        )
    ) or str(result.get("status") or "").strip() == "self_check_error"
    if fault:
        result["score"] = None
        result["grade_pending_reason"] = "grader_fault"


def _progress_extras(fields: dict[str, str]) -> dict[str, Any]:
    """桌面提交也要带「学到第几张」和「每题答了什么」。

    网页端从 `regenerate_day_submission()` 拿到这两样；桌面端只有 fields，
    历史上因此提交记录里始终缺这两块。这里按同一口径现场算一份。
    """
    markdown_text = str(fields.get("learning_md_path") or "").strip()
    day_key = str(fields.get("learning_day_key") or "").strip()
    if not markdown_text or not day_key:
        return {}
    raw_ids = str(fields.get("learning_submitted_video_ids") or "")
    video_ids = [item.strip() for item in raw_ids.split(",") if item.strip()]
    return day_submit.submission_extras(Path(markdown_text), day_key, video_ids or None)


def apply_self_check_threshold(result: dict, threshold: object) -> tuple[bool, int]:
    """Apply the teacher's score gate without bypassing technical/manual errors."""
    try:
        required = max(0, min(100, int(float(threshold))))
    except (TypeError, ValueError):
        # v0.9.1：教师端没下发通过线时，兜底门槛从 70 降到 60。
        # 自查口径已经按学生难度放宽，兜底再卡 70 分会让「答完但写得简单」的学生交不上去。
        required = 60
    status = str(result.get("status") or "").strip().lower()
    if status in {"error", "needs_manual_review", "cancelled"}:
        return False, required
    try:
        score = float(result.get("score"))
        maximum = float(result.get("max_score"))
    except (TypeError, ValueError):
        return result.get("passed") is True or status in {"passed", "warning"}, required
    if maximum <= 0:
        return result.get("passed") is True or status in {"passed", "warning"}, required
    percent = max(0.0, min(100.0, score * 100.0 / maximum))
    allowed = percent >= required
    result["passed"] = allowed
    result["status"] = "passed" if allowed and percent >= 100 else "warning" if allowed else "failed"
    result["self_check_pass_score"] = required
    result["self_check_score_percent"] = round(percent, 2)
    if allowed:
        result["summary"] = (
            f"{result.get('summary') or '自查完成'}（得分 {percent:.0f}，已达到教师设置的 {required} 分提交门槛。）"
        )
    return allowed, required


class SubmitController:
    """Owns the student Codex self-check and cloud submit flow."""

    def __init__(self, app: tk.Misc) -> None:
        self.app = app
        self.cancel_event: threading.Event | None = None

    @staticmethod
    def incomplete_learning_items(course: dict[str, Any], day_key: str) -> list[dict[str, Any]]:
        """返回当前提交范围内尚未完成的必学视频，供 Codex 启动前快速拦截。"""
        result = []
        for item in course.get("items") or []:
            if not isinstance(item, dict) or item.get("no_video"):
                continue
            item_day = str(item.get("day_key") or "")
            if day_key != video_items.LEARNING_ALL_DAYS_KEY and item_day != day_key:
                continue
            if not bool(item.get("completed")):
                result.append(item)
        return result

    @staticmethod
    def watch_shortfalls(course: dict[str, Any], day_key: str, student_id: str) -> list[dict[str, Any]]:
        """prof-batch2 第 1 项：提交前本地预检——按本地心跳累计 vs 该集要求时长。

        只做预检、服务端是最终裁决。本地 14 天内没有任何心跳记录时直接
        跳过（不拿“本地没数据”当成“没看过”，避免误拦跨设备观看）。
        文字任务（required 为 0/未知）不拦。
        """
        try:
            from datetime import date, timedelta

            recorder = learning_recorder.get_recorder(student_id or "anonymous")
            watched: dict[str, float] = {}
            seen_any = False
            today = date.today()
            for offset in range(14):
                day = (today - timedelta(days=offset)).isoformat()
                for row in recorder._read_lines(recorder.file_path(day)):
                    if not isinstance(row, dict) or row.get("event_type") != "learning_heartbeat":
                        continue
                    payload = row.get("payload") or {}
                    if not isinstance(payload, dict):
                        continue
                    key = learning_recorder.video_key_of(payload)
                    if not key:
                        continue
                    seen_any = True
                    try:
                        watched[key] = watched.get(key, 0.0) + float(payload.get("interval_seconds") or 0)
                    except (TypeError, ValueError):
                        continue
            if not seen_any:
                return []
            shortfalls = []
            for item in course.get("items") or []:
                if not isinstance(item, dict) or item.get("no_video"):
                    continue
                item_day = str(item.get("day_key") or "")
                if day_key != video_items.LEARNING_ALL_DAYS_KEY and item_day != day_key:
                    continue
                required = 0.0
                for field in ("required_seconds", "watch_duration_seconds", "video_duration_seconds"):
                    try:
                        required = float(item.get(field) or 0)
                    except (TypeError, ValueError):
                        required = 0.0
                    if required > 0:
                        break
                if required <= 0:
                    continue
                video_key = str(item.get("id") or "")
                have = watched.get(video_key, 0.0)
                if have < required:
                    shortfalls.append({
                        "title": str(item.get("title") or video_key),
                        "watched_seconds": round(have, 1),
                        "required_seconds": required,
                        "shortfall_seconds": round(required - have, 1),
                    })
            return shortfalls
        except Exception:
            return []

    def _learning_preflight(self, learning_md: Path | None, day_key: str) -> bool:
        if learning_md is None:
            return True
        try:
            course = course_view.get_learning_course(learning_md, sync=False)
            pending = self.incomplete_learning_items(course, day_key)
        except Exception as exc:
            self.app._append_log(f"提交前学习进度检查失败：{exc}")
            self.app._show_warning("暂时无法自查", "学习进度读取失败，请刷新学习清单后重试。")
            return False
        if not pending:
            return True
        names = [str(item.get("title") or f"视频 {item.get('index') or ''}").strip() for item in pending]
        preview = "\n".join(f"- {name}" for name in names[:8])
        if len(names) > 8:
            preview += f"\n- 另有 {len(names) - 8} 项未完成"
        # prof-batch2 第 1 项：本地心跳累计 vs 要求时长预检（服务端最终裁决）。
        student_id = ""
        try:
            student_id = str((self.app._student_fields() or {}).get("student_id") or "")
        except Exception:
            student_id = ""
        shortfalls = self.watch_shortfalls(course, day_key, student_id)
        if shortfalls:
            lines = "\n".join(
                f"- {item['title']}：已看 {item['watched_seconds']} 秒 / 要求 {item['required_seconds']} 秒，"
                f"还差 {item['shortfall_seconds']} 秒"
                for item in shortfalls[:8]
            )
            preview += "\n\n本地计时预检（服务端是最终裁决）：\n" + lines
        self.app._show_warning(
            "还不能自查提交",
            "以下必学内容尚未完成，请观看至服务端计时达标后再提交：\n\n" + preview,
        )
        self.app._append_user_log(f"自查未启动：还有 {len(names)} 项必学内容未完成。")
        return False

    @staticmethod
    def _validate_day_submit_ready(submit_bundle: dict[str, Any]) -> tuple[bool, str]:
        submit_path = Path(str(submit_bundle.get("submit_markdown") or ""))
        if not submit_path.exists() or not submit_path.is_file():
            return False, "正式提交文件还没有生成。"
        try:
            text = submit_path.read_text(encoding="utf-8", errors="ignore")
        except Exception as exc:
            return False, f"正式提交文件暂时无法读取：{exc}"
        if len(text.strip()) < 80:
            return False, "正式提交文件内容还没有写完整。"
        issues = submit_bundle.get("validation_issues")
        if isinstance(issues, list) and issues:
            messages = [str(issue.get("message") or "").strip() for issue in issues if isinstance(issue, dict)]
            messages = [message for message in messages if message]
            if messages:
                return False, "\n".join(messages[:8])
        return True, ""

    def _prepare_day_submit_or_defer(self, fields: dict[str, str], day_label: str) -> bool:
        app = self.app
        learning_md_path = fields.get("learning_md_path", "").strip()
        day_key = fields.get("learning_day_key", "").strip()
        if not learning_md_path or day_key == video_items.LEARNING_ALL_DAYS_KEY:
            return True
        app._set_codex_progress(8, "正在检查提交文件是否准备好...")
        submit_bundle = day_submit.regenerate_day_submission(Path(learning_md_path), day_key)
        app._append_user_log(f"已根据当前保存内容更新正式提交文件：{submit_bundle.get('submit_markdown')}")
        app._append_log("正式提交文件已重新生成：\n" + json.dumps(submit_bundle, ensure_ascii=False, indent=2))
        ready, reason = self._validate_day_submit_ready(submit_bundle)
        if ready:
            return True
        app._finish_codex_progress("提交前检查未通过。")
        app._append_user_log(f"提交前检查未通过：{reason}")
        app._append_log(f"自查未启动：{reason}\n提交文件检查：\n" + json.dumps(submit_bundle, ensure_ascii=False, indent=2))
        app._show_warning("提交前检查未通过", reason)
        return False

    def start_student_submit(self) -> None:
        app = self.app
        fields = app._student_fields()
        if not fields:
            return
        app._save_ui_state()
        if app.codex_check_running:
            messagebox.showinfo("正在检测", "Codex 检测正在进行中，请稍等。")
            return
        learning_md = app._current_learning_md()
        day_key = str(fields.get("learning_day_key") or app._current_learning_day_key())
        if not self._learning_preflight(learning_md, day_key):
            return
        fields["delete_videos_after_submit"] = "1" if app.delete_videos_after_submit.get() else ""
        fields["learning_md_path"] = str(learning_md) if learning_md else ""
        fields["learning_day_key"] = day_key
        self.cancel_event = threading.Event()
        app._start_codex_progress("正在检查提交文件...")
        app.task_runner.run_thread(self._worker, fields)

    def cancel_student_submit(self) -> None:
        app = self.app
        if self.cancel_event is None or not app.codex_check_running:
            return
        self.cancel_event.set()
        app._append_user_log("已请求取消 Codex 自查，正在停止正在运行的 Codex 进程...")
        app._set_codex_progress(70, "正在取消 Codex 自查...")

    def start_cloud_retry(self) -> None:
        app = self.app
        if app.codex_check_running:
            messagebox.showinfo("正在处理", "当前提交处理还没有结束，请稍等。")
            return
        context = app.result_controller.current_context(show_message=True)
        if context is None:
            return
        rows = app.result_controller.current_rows(context)
        submission = app.result_controller.latest_retryable_submission(context, rows=rows)
        if submission is None:
            app._show_info("没有可重试的提交", "当前作业没有等待云端提交或云端提交失败的记录。")
            return
        upload_json_path = Path(str(submission.get("review_upload_json_path") or ""))
        if not upload_json_path.exists() or not upload_json_path.is_file():
            app._show_warning(
                "无法重试云端提交",
                "原上传结构化结果文件已经不存在，无法安全重试。请重新进行一次自查并提交。",
            )
            return
        fields = {
            "learning_md_path": str(context.get("markdown_path") or ""),
            "learning_day_key": str(context.get("day_key") or video_items.LEARNING_ALL_DAYS_KEY),
            "delete_videos_after_submit": "1" if app.delete_videos_after_submit.get() else "",
        }
        retry_button = getattr(app, "retry_cloud_submit_button", None)
        if retry_button is not None:
            retry_button.configure(state=tk.DISABLED)
        app._start_codex_progress("正在使用原提交结果重试云端提交...")
        app.task_runner.run_thread(self._retry_worker, submission, fields)

    def _retry_worker(self, submission: dict[str, Any], fields: dict[str, str]) -> None:
        app = self.app
        try:
            app._set_busy("正在重试云端提交，请等待...")
            app._append_user_log("正在使用原上传结构化结果重试云端提交。")
            remote_result = submission_bus.deliver(submission)
            if remote_result.get("ok") is True:
                updated = {"status": str(remote_result.get("local_status") or "submitted")}
                if not updated or updated.get("status") != "submitted":
                    app._append_log(f"云端已返回成功，但本地提交状态没有保存：{updated}")
                    app._finish_codex_progress("云端已接收，但本地记录保存失败。")
                    app._show_warning(
                        "云端已接收",
                        "云端已经收到这次提交，但本地记录保存失败。视频和作业文件未删除，请联系老师或管理员检查本地数据库。",
                    )
                    return
                cleanup_message = ""
                if fields.get("delete_videos_after_submit") == "1":
                    cleanup_result = app._delete_learning_videos_after_submit(
                        fields.get("learning_md_path", ""),
                        fields.get("learning_day_key", video_items.LEARNING_ALL_DAYS_KEY),
                    )
                    if cleanup_result:
                        cleanup_message = "\n\n" + str(cleanup_result.get("summary") or cleanup_result.get("error") or "")
                app._append_user_log("原提交结果已重新提交到云端。")
                app._finish_codex_progress("已使用原提交结果提交云端。")
                app._show_info("重试提交完成", "原提交结果已提交到云端。" + cleanup_message)
                app.task_runner.call_soon(app.refresh_current_result_availability)
                return
            if remote_result.get("skipped"):
                submit_review.update_local_submission_status(str(submission.get("id") or ""), "cloud_submit_skipped")
                app._finish_codex_progress("云端未配置，暂未提交。")
                app._show_info("暂未提交云端", "云端地址未配置，原提交结果仍保留在本地。")
                return
            submit_review.update_local_submission_status(str(submission.get("id") or ""), "cloud_submit_failed")
            error_text = str(remote_result.get("error") or "请稍后重试或联系老师")
            app._finish_codex_progress("重试云端提交失败。")
            app.task_runner.call_soon(app.show_cloud_failure_notice, error_text)
        except Exception as exc:
            app._append_log(f"重试云端提交异常：{exc}")
            app._finish_codex_progress("重试云端提交异常。")
            app._show_error("重试提交失败", "重试云端提交时出现异常，请稍后再试。")
        finally:
            app._set_busy("就绪")

    @staticmethod
    def _student_failure_message(result: dict[str, Any], report_path: Path, upload_json_path: Path) -> str:
        summary = str(result.get("summary") or "Codex 自查未通过。").strip()
        grade = str(result.get("grade") or "").strip()
        score = result.get("score")
        grade_reason = str(result.get("grade_reason") or "").strip()
        issues = [str(item).strip() for item in result.get("issues") or [] if str(item).strip()]
        suggestions = [str(item).strip() for item in result.get("suggestions") or [] if str(item).strip()]
        lines = [
            "Codex 自查没有通过，本次不会提交到云端。",
            "",
            f"原因概括：{summary}",
        ]
        if grade or score not in (None, ""):
            score_text = f"{score:g}" if isinstance(score, (int, float)) and not isinstance(score, bool) else str(score)
            lines.append(f"等级/分数：{grade or '未给等级'} / {score_text}")
        if grade_reason:
            lines.append(f"判断依据：{grade_reason}")
        if issues:
            lines.extend(["", "需要修改的地方："])
            lines.extend(f"{index}. {item}" for index, item in enumerate(issues[:6], start=1))
            if len(issues) > 6:
                lines.append(f"还有 {len(issues) - 6} 条问题，可点击“查看结果”查看完整内容。")
        if suggestions:
            lines.extend(["", "建议怎么改："])
            lines.extend(f"{index}. {item}" for index, item in enumerate(suggestions[:4], start=1))
        else:
            lines.extend(
                [
                    "",
                    "建议怎么改：",
                    "1. 回到对应视频下面修改作业答案。",
                    "2. 保存作业后重新点击“自查并提交”。",
                ]
            )
        lines.extend(
            [
                "",
                "你也可以点击“查看结果”查看本次 Codex 的评价。",
                f"本地报告：{report_path}",
                f"提交记录：{upload_json_path}",
            ]
        )
        return "\n".join(lines)

    def _submit_without_self_check(
        self,
        submission_id: str,
        fields: dict[str, str],
        result: dict[str, Any],
        source_path: Path,
        review_path: Path,
        upload_json_path: Path,
    ) -> tuple[bool, dict[str, Any]]:
        """把「Codex 不可用」的作业按 self_check_error 提交给老师人工复核。

        只在 allow_submit_when_codex_unavailable 打开时才会被调用；载荷里的
        submission_version 由 submit_review.bind_unavailable_attempt() 预留，
        与正常自查路径同一套版本号，服务端不会再因为缺字段拒收。
        """
        app = self.app
        submit_fields = dict(fields)
        submit_fields["submission_version"] = str(int(result.get("submission_version") or 0))
        extras = _progress_extras(submit_fields)
        if extras.get("progress_marker") and not result.get("progress_marker"):
            result["progress_marker"] = extras["progress_marker"]
        if extras.get("submitted_answers") and not result.get("answers"):
            result["answers"] = extras["submitted_answers"]
        try:
            submission, _replaced = submit_review.save_local_submission(
                submission_id, submit_fields, result, source_path, review_path, upload_json_path
            )
        except Exception as exc:
            app._append_log(f"保存本地提交记录失败：{exc}")
            return False, {"ok": False, "error": f"保存本地提交记录失败：{exc}"}
        app.task_runner.set_attr(app, "current_result_available", True)
        result_button = getattr(app, "view_result_button", None)
        if result_button is not None:
            app.task_runner.call_soon(result_button.configure, state=tk.NORMAL)
        app.task_runner.call_soon(app.refresh_current_result_availability)
        remote_result = submission_bus.deliver(submission)
        if remote_result.get("ok") is True:
            app._append_log(
                "已提交云端（无 AI 自查，待人工复核），服务器回执编号："
                f"{remote_result.get('receipt_no') or '（见本地记录）'}"
            )
            return True, remote_result
        if remote_result.get("skipped"):
            submit_review.update_local_submission_status(submission["id"], "cloud_submit_skipped")
            return False, {"ok": False, "error": "云端未配置，无法提交。"}
        submit_review.update_local_submission_status(submission["id"], "cloud_submit_failed")
        app._append_log(f"提交到审核后端失败：{remote_result.get('error', remote_result)}")
        return False, remote_result

    def _worker(self, fields: dict[str, str]) -> None:
        app = self.app
        app._set_busy("正在自查，请等待...")
        app.task_runner.set_attr(app, "current_result_available", False)
        result_button = getattr(app, "view_result_button", None)
        if result_button is not None:
            app.task_runner.call_soon(result_button.configure, state=tk.DISABLED)
        app._append_user_log("开始学生自查。")
        submission_id = uuid.uuid4().hex[:12]
        source_path = Path(fields["source_path"]).resolve()
        review_path = source_path
        day_label = fields.get("learning_day_label") or fields.get("learning_day_key") or ""
        try:
            if not self._prepare_day_submit_or_defer(fields, day_label):
                return
            app._set_codex_progress(15, "正在检测 Codex CLI...")
            check_result = codex_setup.check_cli()
            command_status = check_result["command_status"]
            app._append_log("Codex 命令检测结果：\n" + json.dumps(command_status, ensure_ascii=False, indent=2))
            app._append_log(
                f"Codex 命令检测状态码：{check_result.get('status_code', '')}\n"
                f"软件动作：{check_result.get('software_action', '')}"
            )
            app._append_log(str(check_result.get("connection_note", "")))
            if not check_result.get("ok"):
                user_message = str(check_result.get("user_message") or "Codex 命令行工具不可用。")
                app._finish_codex_progress(user_message)
                result, report_path, upload_json_path = submit_review.save_unavailable_report(
                    submission_id, fields, command_status
                )
                # prof-batch2 第 4 项：Codex 不可用是批改器故障，载荷不带 0 分。
                _null_score_on_grader_fault(result)
                app._append_log(json.dumps(result, ensure_ascii=False, indent=2))
                app._append_user_log(f"{user_message} 自查未启动。报告已保存：{report_path}")
                # BUG-009：默认仍然“不自查不提交”；只有配置显式打开
                # allow_submit_when_codex_unavailable 时，才把这次作业按
                # self_check_error 提交给老师人工复核（载荷带 submission_version）。
                if submit_review.codex_unavailable_submit_allowed() and int(result.get("submission_version") or 0) > 0:
                    remote_submitted, remote_result = self._submit_without_self_check(
                        submission_id, fields, result, source_path, review_path, upload_json_path
                    )
                    if remote_submitted:
                        app._finish_codex_progress("Codex 不可用，已提交待人工复核。")
                        app._append_user_log("本机 Codex 不可用，已按配置提交，等待老师人工复核。")
                        app._show_info(
                            "已提交，待老师复核",
                            f"{user_message}\n\n"
                            "本机无法完成 AI 自查，作业已按当前配置提交给老师人工复核。\n\n"
                            f"服务器回执编号：{remote_result.get('receipt_no') or '（见本地记录）'}\n"
                            f"报告位置：{report_path}",
                        )
                        return
                    app._show_error(
                        "提交失败",
                        f"{user_message}\n\n"
                        f"尝试提交到云端失败：{remote_result.get('error', '请稍后重试或联系老师')}\n\n"
                        f"报告位置：{report_path}",
                    )
                    return
                app._show_error(
                    "Codex 自查未启动",
                    f"{user_message}\n\n"
                    "本次作业没有提交。\n\n"
                    f"报告位置：{report_path}\n\n"
                    "请先点击“检测”或“修复 Codex CLI”处理后再提交。",
                )
                return

            app._set_codex_progress(55, "Codex CLI 可用，准备正式自查...")
            app._append_user_log("Codex CLI 可用，准备正式自查。")

            fields, requirements_log = submit_review.attach_learning_requirements(fields)
            if requirements_log:
                app._append_log(requirements_log)

            app._set_codex_progress(62, "正在汇总当前天数作业...")
            learning_md_path = fields.get("learning_md_path", "").strip()
            day_key = fields.get("learning_day_key", "").strip()
            if learning_md_path and day_key != video_items.LEARNING_ALL_DAYS_KEY:
                submit_bundle = day_submit.regenerate_day_submission(Path(learning_md_path), day_key)
                app._append_user_log(f"已根据当前作答更新正式提交文件：{submit_bundle.get('submit_markdown')}")
                app._append_log("正式提交文件已重新生成：\n" + json.dumps(submit_bundle, ensure_ascii=False, indent=2))
            elif learning_md_path:
                app._append_user_log("当前学习范围是“全部视频”，已按整个作业目录自查；不会自动生成某一天的正式提交文件。")
                app._append_log("学习范围为全部视频，跳过按天生成 05_submit 文件。")
            app._append_log(submit_review.build_review_input_summary(review_path, fields))
            app._set_codex_progress(70, f"正在调用 Codex 自查{day_label}，可能需要几分钟...")
            app._append_user_log(f"开始调用 Codex 自查。当前只检查：{day_label or review_path.name}。")
            app._start_formal_codex_timer()
            try:
                result = submit_review.run_student_codex_check(review_path, fields, cancel_event=self.cancel_event)
            finally:
                app._stop_formal_codex_timer()
            # prof-batch2 第 4 项：批改器故障时载荷不带 0 分（score 置 None）。
            _null_score_on_grader_fault(result)
            if result.get("cancelled"):
                app._finish_codex_progress("已取消 | 本次自查没有提交。")
                app._append_log(json.dumps(result, ensure_ascii=False, indent=2))
                app._append_user_log("本次 Codex 自查已取消，没有提交云端。")
                app._show_info("已取消自查", "本次 Codex 自查已取消，没有生成提交记录，也没有上传云端。")
                return
            # 正常自查路径也补上进度与答案：桌面端原来只交分数与总结，
            # 教师端看不到「学到第几集」「每题怎么答」。
            extras = _progress_extras(fields)
            if extras.get("progress_marker") and not result.get("progress_marker"):
                result["progress_marker"] = extras["progress_marker"]
            if extras.get("submitted_answers") and not result.get("answers"):
                result["answers"] = extras["submitted_answers"]
            app._set_codex_progress(90, "Codex 已返回结果，正在生成报告和评审结果 JSON...")
            output_paths = submit_review.save_review_outputs(submission_id, fields, result, review_path)
            report_path = output_paths["report_path"]
            upload_json_path = output_paths["upload_json_path"]
            app._append_log(json.dumps(result, ensure_ascii=False, indent=2))
            app._append_user_log(f"Codex 自查完成。报告已保存：{report_path}")
            app._append_log(f"自查报告已保存：{report_path}")
            app._append_log(f"云端评审结果 JSON 已保存：{upload_json_path}")
            cached_rule = assignment_sync.cached_rule_for_assignment(fields.get("assignment_name", ""))
            should_submit, pass_score = apply_self_check_threshold(
                result, cached_rule.get("self_check_pass_score", 70)
            )
            app._append_user_log(f"本作业自查提交门槛：{pass_score} 分。")
            submission, replaced = submit_review.save_local_submission(
                submission_id,
                fields,
                result,
                source_path,
                review_path,
                upload_json_path,
            )
            app.task_runner.set_attr(app, "current_result_available", True)
            result_button = getattr(app, "view_result_button", None)
            if result_button is not None:
                app.task_runner.call_soon(result_button.configure, state=tk.NORMAL)
            app.task_runner.call_soon(app.refresh_current_result_availability)
            if should_submit:
                remote_result = submission_bus.deliver(submission)
                remote_submitted = remote_result.get("ok") is True
                if remote_submitted:
                    app._append_user_log("已提交评审结果到云端。")
                    app._append_log(
                        f"已提交评审结果到云端，服务器回执编号：{remote_result.get('receipt_no') or '（见本地记录）'}"
                    )
                elif remote_result.get("skipped"):
                    submit_review.update_local_submission_status(submission["id"], "cloud_submit_skipped")
                    app._append_user_log("云端未配置，暂不上传；本地评审结果 JSON 已生成。")
                    app._append_log(f"云端未配置，暂不上传；本地评审结果 JSON 已生成：{upload_json_path}")
                else:
                    submit_review.update_local_submission_status(submission["id"], "cloud_submit_failed")
                    app._append_user_log(f"提交到云端失败：{remote_result.get('error', '请稍后重试或联系老师')}")
                    app._append_log(f"提交到审核后端失败：{remote_result.get('error', remote_result)}")
                    app.task_runner.call_soon(app.show_cloud_failure_notice, str(remote_result.get("error", remote_result)))
                    app._finish_codex_progress("自查通过，但云端提交失败。")
                    return
                app._append_log(f"提交完成，已生成评审结果 JSON：{upload_json_path}")
                cleanup_message = ""
                if remote_submitted and fields.get("delete_videos_after_submit") == "1":
                    cleanup_result = app._delete_learning_videos_after_submit(
                        fields.get("learning_md_path", ""),
                        fields.get("learning_day_key", video_items.LEARNING_ALL_DAYS_KEY),
                    )
                    if cleanup_result:
                        cleanup_message = "\n\n" + str(cleanup_result.get("summary") or cleanup_result.get("error") or "")
                if remote_submitted:
                    app.task_runner.call_soon(lambda: app.after(1000, app.start_daily_reminder_check))
                if remote_submitted:
                    app._finish_codex_progress("自查通过，已提交云端。")
                    app._show_info(
                        "提交完成",
                        ("检测到相同文件，已覆盖原提交记录。" if replaced else "自查通过，评审结果 JSON 已生成。") + cleanup_message,
                    )
                else:
                    app._finish_codex_progress("自查通过，未提交云端。")
                    app._show_info(
                        "自查完成",
                        "自查通过，但云端未配置，本次没有提交到云端。评审结果 JSON 已保存到本地。",
                    )
            else:
                app._finish_codex_progress("自查未通过，已保存报告。")
                app._append_user_log("Codex 自查未通过，报告已保存。")
                app.task_runner.set_attr(app, "current_result_available", True)
                result_button = getattr(app, "view_result_button", None)
                if result_button is not None:
                    app.task_runner.call_soon(result_button.configure, state=tk.NORMAL)
                app.task_runner.call_soon(app.refresh_current_result_availability)
                app._show_warning(
                    "自查未通过",
                    self._student_failure_message(result, report_path, upload_json_path),
                )
        except Exception as exc:
            app._append_user_log("提交失败，请按提示处理或联系老师。")
            app._append_log(f"错误：{exc}")
            # 异常分支也必须复位自查/修复按钮，否则 codex_check_running 卡 True，
            # 后续任何自查都会被拦截，必须重启程序才能恢复（修复“按钮不复位/保存后无法自查”）。
            app._finish_codex_progress("自查遇到异常，已恢复；请重新点击“自查并提交”。")
            app.task_runner.set_attr(app, "current_result_available", True)
            result_button = getattr(app, "view_result_button", None)
            if result_button is not None:
                app.task_runner.call_soon(result_button.configure, state=tk.NORMAL)
            app.task_runner.call_soon(app.refresh_current_result_availability)
            app._show_error("提交失败", "自查或提交过程中出现异常，自查已恢复；请重新点击“自查并提交”再试。如果仍失败，请联系老师。")
        finally:
            self.cancel_event = None
            app._set_busy("就绪")

    @staticmethod
    def _has_existing_course_day_submit_files(source_path: Path, day_key: str) -> bool:
        digits = "".join(ch for ch in str(day_key) if ch.isdigit())
        day_prefix = f"Day{int(digits):02d}" if digits else str(day_key)
        submit_dir = source_path / "05_submit"
        if not submit_dir.exists() or not submit_dir.is_dir():
            return False
        for path in submit_dir.glob(f"{day_prefix}_*.md"):
            try:
                if path.is_file() and path.stat().st_size > 0:
                    return True
            except OSError:
                continue
        return False
