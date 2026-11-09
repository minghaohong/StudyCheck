from __future__ import annotations

import json
import os
import tkinter as tk
from pathlib import Path
from typing import Any

from desktop.dialogs import ResultDialog
from learning import file_locator, video_items
from storage import path_context
from storage import runtime_utils, submission_store
from workflows import course_view, runtime_context


STATUS_LABELS = {
    "draft": "待处理",
    "self_check_failed": "自查未通过",
    "self_check_passed": "自查通过，等待云端提交",
    "self_check_error": "自查服务不可用，未提交",
    "self_check_review_needed": "自查待老师复核",
    "cloud_submit_skipped": "自查通过，未提交云端",
    "cloud_submit_failed": "自查通过，但云端提交失败",
    "submitted": "已通过并已提交云端",
    "teacher_check_failed": "已退回",
    "manual_rejected": "已退回",
    "approved": "已通过",
}
RETRYABLE_STATUSES = {"self_check_passed", "cloud_submit_skipped", "cloud_submit_failed"}


class ResultController:
    def __init__(self, app: tk.Misc) -> None:
        self.app = app

    def show_current_result(self) -> None:
        app = self.app
        if not self.refresh_availability():
            app._show_info("暂无结果", "请先完成本次“自查并提交”，再查看结果。")
            return
        context = self.current_context(show_message=True)
        if context is None:
            return
        rows = self.current_rows(context)
        remote_rows: list[dict[str, Any]] = []
        try:
            student_id = str(context.get("student_id") or "").strip()
            if student_id:
                remote_rows = list(app.fetch_remote_status(student_id) or [])
        except Exception as exc:
            app._append_log(f"查询云端状态失败：{exc}")
        message = self.build_message(context, rows, remote_rows=remote_rows)
        app._append_user_log(f"已打开{context['day_label']}结果。")
        ResultDialog(app, "查看结果", message)

    def refresh_availability(self, _event: tk.Event | None = None) -> bool:
        app = self.app
        context = self.current_context(show_message=False)
        rows = self.current_rows(context) if context else []
        available = bool(rows)
        app.current_result_available = available
        button = getattr(app, "view_result_button", None)
        if button is not None:
            button.configure(state=tk.NORMAL if available else tk.DISABLED)
        retry_button = getattr(app, "retry_cloud_submit_button", None)
        if retry_button is not None:
            retry_button.configure(
                state=tk.NORMAL if context and self.latest_retryable_submission(context, rows=rows) else tk.DISABLED
            )
        return available

    def current_context(self, *, show_message: bool) -> dict[str, Any] | None:
        app = self.app
        markdown_path = app._current_learning_md()
        if markdown_path is None:
            if show_message:
                app._show_warning("未选择学习任务", "请先导入老师给的学习任务 md，再查看结果。")
            return None
        day_key = app._current_learning_day_key()
        try:
            course = course_view.get_learning_course(markdown_path, sync=show_message)
        except Exception as exc:
            if show_message:
                app._append_log(f"查看结果时读取学习任务失败：{exc}")
                app._show_warning("学习任务未准备好", "无法读取当前学习任务，请重新解析 md 或刷新清单。")
            return None
        course_dir = Path(str(course.get("download_dir") or "")).resolve()
        all_day_paths = {self.normalized_path(course_dir)}
        if day_key == video_items.LEARNING_ALL_DAYS_KEY:
            for item in course.get("items", []):
                item_day_key = video_items.day_key(item.get("day_key"), safe_filename=runtime_utils.safe_filename)
                if item_day_key != video_items.LEARNING_ALL_DAYS_KEY:
                    all_day_paths.add(self.normalized_path(self.result_day_dir(course, item_day_key, course_dir)))
        return {
            "student_id": app._entry_value(app.student_name),
            "assignment_name": app._assignment_name_from_path(markdown_path),
            "markdown_path": markdown_path,
            "day_key": day_key,
            "day_label": app._current_learning_day_label(),
            "source_path": course_dir if day_key == video_items.LEARNING_ALL_DAYS_KEY else self.result_day_dir(course, day_key, course_dir),
            "all_day_paths": all_day_paths if day_key == video_items.LEARNING_ALL_DAYS_KEY else None,
        }

    def result_day_dir(self, course: dict[str, Any], day_key: str, course_dir: Path) -> Path:
        for item in course.get("items", []):
            if video_items.day_key(item.get("day_key"), safe_filename=runtime_utils.safe_filename) != day_key:
                continue
            task_dir_text = str(item.get("task_dir") or "").strip()
            if task_dir_text:
                return path_context.normalize_runtime_path(task_dir_text).parent.resolve()
        digits = "".join(ch for ch in day_key if ch.isdigit())
        if digits:
            day_prefix = f"Day{int(digits):02d}"
            submit_dir = course_dir / "05_submit"
            if submit_dir.exists() and any(submit_dir.glob(f"{day_prefix}_*.md")):
                return course_dir.resolve()
        if digits:
            return (course_dir / f"Day{int(digits):02d}").resolve()
        return file_locator.day_video_dir(course, day_key, course_dir).resolve()

    def current_rows(self, context: dict[str, Any]) -> list[dict[str, Any]]:
        rows = submission_store.list_submissions_by_student(
            runtime_context.DB_PATH,
            str(context.get("student_id") or ""),
        )
        return [row for row in rows if self.local_row_matches(row, context)]

    def latest_retryable_submission(
        self,
        context: dict[str, Any],
        *,
        rows: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        if context.get("day_key") == video_items.LEARNING_ALL_DAYS_KEY:
            return None
        candidates = rows if rows is not None else self.current_rows(context)
        for row in sorted(candidates, key=lambda item: str(item.get("updated_at") or item.get("created_at") or ""), reverse=True):
            if str(row.get("status") or "") in RETRYABLE_STATUSES:
                return row
        return None

    def local_row_matches(self, row: dict[str, Any], context: dict[str, Any]) -> bool:
        if str(row.get("student_id") or "").strip() != str(context.get("student_id") or "").strip():
            return False
        if str(row.get("assignment_name") or "").strip() != str(context["assignment_name"]):
            return False
        source_path = self.normalized_path(row.get("source_path"))
        if context.get("day_key") == video_items.LEARNING_ALL_DAYS_KEY:
            return source_path in context["all_day_paths"]
        return source_path == self.normalized_path(context["source_path"])

    @staticmethod
    def normalized_path(value: Any) -> str:
        text = str(value or "").strip()
        if not text:
            return ""
        return os.path.normcase(os.path.abspath(os.path.normpath(text)))

    def build_message(
        self,
        context: dict[str, Any],
        local_rows: list[dict[str, Any]],
        *,
        remote_rows: list[dict[str, Any]] | None = None,
    ) -> str:
        sorted_rows = sorted(local_rows, key=lambda row: str(row.get("updated_at") or row.get("created_at") or ""), reverse=True)
        submitted_name = (
            str(sorted_rows[0].get("student_name") or context.get("student_id") or "未记录")
            if sorted_rows
            else str(context.get("student_id") or "未记录")
        )
        lines = [
            f"提交姓名：{submitted_name}",
            f"作业：{context['assignment_name']}",
            f"范围：{context['day_label']}",
            f"md 文件：{context['markdown_path']}",
            "",
            "Codex 自查与提交结果",
        ]
        if not sorted_rows:
            lines.append("暂无结果。完成“自查并提交”后，这里会显示 Codex 的评价和提交状态。")
        else:
            for index, row in enumerate(sorted_rows, start=1):
                lines.extend(self.format_local_result_row(index, row))
        lines.extend(self.format_cloud_status_rows(context, remote_rows or []))
        return "\n".join(lines)

    @staticmethod
    def format_cloud_status_rows(context: dict[str, Any], remote_rows: list[dict[str, Any]]) -> list[str]:
        assignment = str(context.get("assignment_name") or "").strip()
        matched: list[dict[str, Any]] = []
        for row in remote_rows:
            if not isinstance(row, dict):
                continue
            candidate = str(row.get("assignment_name") or row.get("assignment_id") or "").strip()
            if not assignment or not candidate or candidate == assignment:
                matched.append(row)
        if not matched:
            return [
                "",
                "云端状态",
                "云端已收件：暂无云端回执（可能尚未上传或查询暂不可用）。",
                "教师已确认：暂无教师确认结果。",
            ]
        latest = sorted(
            matched,
            key=lambda row: str(row.get("updated_at") or row.get("created_at") or ""),
            reverse=True,
        )[0]
        status = str(latest.get("status") or latest.get("review_status") or "").strip().lower()
        accepted = status in {
            "submitted", "pending_teacher", "received", "accepted", "approved", "teacher_confirmed", "passed"
        }
        teacher_confirmed = status in {
            "approved", "rejected", "teacher_confirmed", "teacher_check_failed", "manual_rejected"
        }
        if status in {"approved", "teacher_confirmed", "passed"}:
            teacher_text = "已确认"
        elif status in {"rejected", "teacher_check_failed", "manual_rejected"}:
            teacher_text = "已退回"
        else:
            teacher_text = "待教师确认"
        return [
            "",
            "云端状态",
            f"云端已收件：{'是' if accepted else '否'}（{status or '未知'}）",
            f"教师已确认：{'是' if teacher_confirmed else '否'}（{teacher_text}）",
        ]

    def format_local_result_row(self, index: int, row: dict[str, Any]) -> list[str]:
        status = STATUS_LABELS.get(str(row.get("status") or ""), str(row.get("status") or "未知"))
        try:
            self_check = json.loads(str(row.get("self_check_json") or "{}"))
            if not isinstance(self_check, dict):
                self_check = {}
        except Exception:
            self_check = {}
        check_status = str(self_check.get("status") or "")
        if check_status == "error":
            passed = "未形成结论"
        elif check_status == "needs_manual_review":
            passed = "待人工复核"
        else:
            passed = "通过" if self_check.get("passed") is True else "未通过"
        summary = str(self_check.get("summary") or "暂无评价摘要。").strip()
        grade = str(self_check.get("grade") or "").strip()
        score = self_check.get("score")
        max_score = self_check.get("max_score")
        grade_reason = str(self_check.get("grade_reason") or "").strip()
        issues = [str(item) for item in self_check.get("issues") or [] if str(item).strip()]
        warnings = [str(item) for item in self_check.get("warnings") or [] if str(item).strip()]
        suggestions = [str(item) for item in self_check.get("suggestions") or [] if str(item).strip()]
        evidence = [str(item) for item in self_check.get("evidence") or [] if str(item).strip()]
        retryable = bool(self_check.get("retryable"))
        technical_error = self_check.get("technical_error")
        rule_version = str(self_check.get("rule_version") or "")
        input_snapshot_id = str(self_check.get("input_snapshot_id") or "")
        attempt_id = str(self_check.get("attempt_id") or "")
        submission_version = int(self_check.get("submission_version") or 0)
        binding_status = str(self_check.get("binding_status") or "")
        lines = [
            f"{index}. {row.get('updated_at') or row.get('created_at') or '未知时间'}",
            f"状态：{status}",
            f"Codex 自查：{passed}",
        ]
        # 结论：一行说清本次结果属于哪种情形（D04）
        if check_status == "error":
            te_code = (technical_error or {}).get("code") or "unknown"
            lines.append("结论：AI 自查服务暂时不可用，你的作业没有被判定为不合格，请稍后重试。")
            if te_code == "codex_missing":
                lines.append("原因：未找到 Codex CLI，请先点击“检测/修复 Codex CLI”。")
            elif te_code == "codex_auth_required":
                lines.append("原因：Codex 未登录或认证失效，请重新登录后重试。")
            elif te_code == "network_timeout":
                lines.append("原因：与 AI 服务连接超时或受限。")
            elif te_code == "schema_or_output_failed":
                lines.append("原因：AI 未返回有效审核结果，已自动重试。")
            elif te_code == "cancelled":
                lines.append("原因：本次自查被手动取消。")
        elif check_status == "needs_manual_review":
            lines.append("结论：本次作业需要老师人工复核，不自动判定通过或不通过。")
        elif check_status == "warning":
            lines.append("结论：作业基本符合要求，但有需要留意的问题。")
        elif check_status == "passed":
            lines.append("结论：作业符合要求。")
        else:
            lines.append("结论：本次作业需要修改。")
        if grade or score not in (None, ""):
            grade_text = grade or "未给等级"
            if isinstance(score, (int, float)) and not isinstance(score, bool):
                score_text = f"{score:g}"
                if isinstance(max_score, (int, float)) and not isinstance(max_score, bool):
                    score_text = f"{score:g}/{max_score:g}"
            else:
                score_text = str(score)
            lines.append(f"等级/分数：{grade_text} / {score_text}")
        if grade_reason:
            lines.append(f"评级依据：{grade_reason}")
        lines.append(f"评价：{summary}")
        if issues:
            lines.append("问题：")
            lines.extend(f"- {item}" for item in issues[:8])
            if len(issues) > 8:
                lines.append(f"- 还有 {len(issues) - 8} 条问题未显示")
        if warnings:
            lines.append("留意：")
            lines.extend(f"- {item}" for item in warnings[:5])
        if suggestions:
            lines.append("建议操作：")
            lines.extend(f"- {item}" for item in suggestions[:5])
        if evidence:
            lines.append("证据（前 5 条）：")
            lines.extend(f"- {item}" for item in evidence[:5])
        if retryable:
            lines.append("可否重试：可以重试（确认问题处理后重新点击“自查并提交”）。")
        if check_status == "needs_manual_review":
            lines.append("老师确认前，本结果不视为正式成绩。")
        if rule_version or input_snapshot_id:
            snapshot = input_snapshot_id[:8] if input_snapshot_id else "-"
            lines.append(f"规则版本：{rule_version or '-'}；作业快照：{snapshot}")
        if attempt_id or submission_version:
            lines.append(
                f"提交版本：v{submission_version or 0}；自查批次：{attempt_id[:8] or '-'}；"
                f"绑定状态：{'当前' if binding_status == 'current' else '已过期' if binding_status == 'stale' else '-'}"
            )
        teacher_note = str(row.get("teacher_note") or "").strip()
        if teacher_note:
            lines.append(f"备注：{teacher_note}")
        lines.append("")
        return lines
