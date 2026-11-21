from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from storage import runtime_utils


@dataclass(frozen=True)
class ReportStoreContext:
    reports_dir: Path
    student_rules_path: Path
    ensure_dirs: Callable[[], None]
    now_text: Callable[[], str]
    now_iso_text: Callable[[], str]
    safe_filename: Callable[[str], str]
    short_hash: Callable[[str], str]
    format_bytes: Callable[[int], str]
    file_sha256: Callable[[Path], str]
    source_content_sha256: Callable[[Path], str]
    task_config_path_for_markdown: Callable[[Path], Path]


def save_self_check_report(
    ctx: ReportStoreContext,
    submission_id: str,
    meta: dict[str, str],
    result: dict[str, Any],
) -> Path:
    ctx.ensure_dirs()
    report_name = (
        f"self-check-{ctx.safe_filename(str(meta.get('student_id', 'id')))}-"
        f"{ctx.safe_filename(str(meta.get('assignment_name', 'assignment')))}-"
        f"{ctx.safe_filename(submission_id)}.json"
    )
    report_path = ctx.reports_dir / report_name
    payload = {
        "generated_at": ctx.now_text(),
        "submission_id": submission_id,
        "student": {
            "student_name": meta.get("student_name", ""),
            "student_id": meta.get("student_id", ""),
            "class_name": meta.get("class_name", ""),
            "school_name": meta.get("school_name", ""),
        },
        "assignment_name": meta.get("assignment_name", ""),
        "result": result,
    }
    report_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return report_path


def review_result_protocol_status(result: dict[str, Any]) -> str:
    """Map the local D-module status to the cloud contract (passed/failed/warning/error).

    Local five-value status (incl. needs_manual_review) -> cloud four-value:
    needs_manual_review is uploaded as warning and annotated in issues so the
    cloud never treats it as a definitive pass/fail verdict.
    """
    local_status = str(result.get("status") or "")
    if local_status in ("passed", "failed", "warning", "error"):
        return local_status
    if local_status == "needs_manual_review":
        return "warning"
    # 旧格式回退（无 status 字段的遗留结果）
    if result.get("passed") is True:
        return "passed"
    summary = str(result.get("summary") or "").lower()
    return_code = result.get("return_code")
    error_keywords = ("失败", "超时", "异常", "错误", "error", "timeout", "exception")
    if return_code not in (None, 0) or any(keyword in summary for keyword in error_keywords):
        return "error"
    return "failed"


def review_result_protocol_score(result: dict[str, Any], status: str) -> float:
    score = result.get("score")
    if isinstance(score, (int, float)) and not isinstance(score, bool):
        return float(score)
    if status == "passed":
        return 100.0
    if status == "warning":
        return 80.0
    return 0.0


def review_result_protocol_issues(result: dict[str, Any], status: str) -> list[dict[str, str]]:
    manual = str(result.get("status") or "") == "needs_manual_review"
    level = "warning" if status == "warning" else "error" if status in {"failed", "error"} else "info"
    issue_type = "runtime_error" if status == "error" else "self_check"
    issues: list[dict[str, str]] = []
    if manual:
        issues.append(
            {
                "type": "self_check",
                "level": "warning",
                "message": "需老师人工复核：自动审核未能可靠判定，不自动通过或不通过。",
                "location": "self_check",
            }
        )
    for issue in result.get("issues") or []:
        message = str(issue).strip()
        if message:
            issues.append(
                {
                    "type": issue_type,
                    "level": level,
                    "message": message[:1200],
                    "location": "self_check",
                }
            )
    if not issues and status != "passed":
        issues.append(
            {
                "type": issue_type,
                "level": level,
                "message": str(result.get("summary") or "Codex 自查未通过。")[:1200],
                "location": "self_check",
            }
        )
    return issues


def stable_assignment_id(ctx: ReportStoreContext, meta: dict[str, str], markdown_path: Path | None) -> str:
    if markdown_path is not None:
        try:
            config_path = ctx.task_config_path_for_markdown(markdown_path.resolve())
            if config_path.exists():
                return ctx.short_hash(ctx.file_sha256(config_path))
        except Exception:
            pass
        try:
            if markdown_path.exists():
                return ctx.short_hash(ctx.file_sha256(markdown_path))
        except Exception:
            pass
    assignment_name = str(meta.get("assignment_name") or "").strip()
    school_name = str(meta.get("school_name") or "").strip()
    return ctx.short_hash(f"{school_name}|{assignment_name}") if assignment_name or school_name else ""


def cloud_sample_files_for_protocol(source_path: Path, files: list[Path], max_items: int = 8) -> list[str]:
    """Return only compact, useful proof file names for the cloud record."""
    if source_path.is_file():
        return [source_path.name]

    base_path = source_path
    preferred: list[str] = []
    fallback: list[str] = []
    allowed_submit_suffixes = {".md", ".docx", ".pdf", ".pptx", ".ppt", ".xlsx", ".xls", ".csv", ".txt"}

    for file_path in files:
        try:
            rel = file_path.relative_to(base_path).as_posix()
        except ValueError:
            rel = file_path.name
        rel_lower = rel.lower()
        suffix = file_path.suffix.lower()
        if rel_lower.startswith("05_submit/") and suffix in allowed_submit_suffixes:
            preferred.append(rel)
        elif file_path.name.lower() in {"self_check_report.json", "submission_manifest.json"}:
            fallback.append(rel)

    selected = preferred or fallback
    return selected[:max_items]


def artifact_summary_for_protocol(ctx: ReportStoreContext, source_path: Path, max_items: int = 8) -> dict[str, Any]:
    source_path = source_path.resolve()
    if not source_path.exists():
        return {
            "exists": False,
            "file_count": 0,
            "total_size_bytes": 0,
            "file_types": {},
            "sample_files": [],
            "summary": "本地作业目录不存在。",
        }

    files = [source_path] if source_path.is_file() else sorted(path for path in source_path.rglob("*") if path.is_file())
    suffix_counts: dict[str, int] = {}
    total_size = 0
    for file_path in files:
        try:
            total_size += file_path.stat().st_size
        except OSError:
            pass
        suffix = file_path.suffix.lower() or "(no_ext)"
        suffix_counts[suffix] = suffix_counts.get(suffix, 0) + 1
    sample_files = cloud_sample_files_for_protocol(source_path, files, max_items=max_items)
    type_text = ", ".join(f"{key}:{value}" for key, value in sorted(suffix_counts.items())[:12]) or "无"
    summary = f"本地作业产出共 {len(files)} 个文件，约 {ctx.format_bytes(total_size)}。文件类型：{type_text}。"
    return {
        "exists": True,
        "file_count": len(files),
        "total_size_bytes": total_size,
        "file_types": suffix_counts,
        "sample_files": sample_files,
        "summary": summary,
    }


MAX_ANSWER_FIELD_CHARS = 2000
MAX_ANSWERS_TOTAL_BYTES = 256 * 1024
MAX_ANSWER_FIELDS_PER_CARD = 20


def _answers_payload(raw: Any) -> dict[str, Any]:
    """学生本次提交的逐卡答案与附件清单。

    教师端后台要能直接看到「这张卡答了什么」，只传「已填写」等于没传。
    只保留白名单结构，单字段截断 2000 字、总量限 256 KB —— 防止把整本笔记
    塞进提交记录，也避免一次提交把接口撑爆。
    """
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    total = 0
    for video_id, entry in raw.items():
        if not isinstance(entry, dict):
            continue
        raw_answers = entry.get("answers") if isinstance(entry.get("answers"), dict) else {}
        answers: dict[str, str] = {}
        for key, value in raw_answers.items():
            if len(answers) >= MAX_ANSWER_FIELDS_PER_CARD:
                break
            text_value = str(value or "").strip()[:MAX_ANSWER_FIELD_CHARS]
            if text_value:
                answers[str(key)[:64]] = text_value
        attachments: list[dict[str, Any]] = []
        raw_attachments = entry.get("attachments")
        if isinstance(raw_attachments, list):
            for item in raw_attachments[:20]:
                if not isinstance(item, dict):
                    continue
                attachments.append({
                    "field": str(item.get("field") or "")[:64],
                    "name": str(item.get("name") or "")[:120],
                    "size": int(item.get("size") or 0) if str(item.get("size") or "").isdigit() else 0,
                })
        if not answers and not attachments:
            continue
        payload = {
            "video_number": int(entry.get("video_number") or 0),
            "title": str(entry.get("title") or "")[:120],
            "answers": answers,
            "attachments": attachments,
        }
        size = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        if total + size > MAX_ANSWERS_TOTAL_BYTES:
            break
        total += size
        out[str(video_id)[:64]] = payload
    return out


def _progress_marker_payload(raw: Any) -> dict[str, Any]:
    """学生这次上传的最新卡位置。教师端综合进度以它为准，不自己数已完成卡。

    只放白名单字段并做长度收敛：这份内容会直接落进云端 review_results 的
    extra_json，不能让任意结构随自查结果一起塞进去。
    """
    if not isinstance(raw, dict):
        return {}

    def _int(value: Any) -> int:
        try:
            return max(0, int(value or 0))
        except (TypeError, ValueError):
            return 0

    marker = {
        "marker_version": _int(raw.get("marker_version")) or 2,
        "day_key": str(raw.get("day_key") or "").strip()[:32],
        "day_label": str(raw.get("day_label") or "").strip()[:64],
        "video_id": str(raw.get("video_id") or "").strip()[:64],
        "video_number": _int(raw.get("video_number")),
        "card_title": str(raw.get("card_title") or "").strip()[:120],
        # 后台校准要看的就是这两个数：全部多少集、这次交的是第几集。
        # 白名单漏掉它们时，云端只剩 position_index 这类旧名字，教师端
        # 虽然能兜底读出来，但契约就对不上了。
        "submitted_episode": _int(raw.get("submitted_episode") or raw.get("position_index")),
        "total_episodes": _int(raw.get("total_episodes") or raw.get("course_card_count")),
        "position_index": _int(raw.get("position_index") or raw.get("submitted_episode")),
        "course_card_count": _int(raw.get("course_card_count") or raw.get("total_episodes")),
        "day_card_count": _int(raw.get("day_card_count")),
        "submitted_card_count": _int(raw.get("submitted_card_count")),
        # 四个口径一起上云，教师端不用自己数：视频总数 / 看完 / 作业填完 / 自查通过。
        # 只给「已完成卡数」的话，「先看后写」和「先写后看」在后台长得一模一样。
        "course_video_total": _int(raw.get("course_video_total")),
        "course_watch_completed": _int(raw.get("course_watch_completed")),
        "course_homework_done": _int(raw.get("course_homework_done")),
        "course_self_check_done": _int(raw.get("course_self_check_done")),
        "marked_at": str(raw.get("marked_at") or "").strip()[:32],
    }
    issues = [str(item)[:64] for item in (raw.get("issues") or []) if str(item).strip()][:8]
    if issues:
        marker["issues"] = issues
    if not marker["video_id"] and not marker["position_index"]:
        return {}
    return marker


def build_review_result_upload_payload(
    ctx: ReportStoreContext,
    submission_id: str,
    meta: dict[str, str],
    self_check_result: dict[str, Any],
    source_path: Path,
    markdown_path: Path | None = None,
    report_path: Path | None = None,
) -> dict[str, Any]:
    """Build the cloud JSON protocol payload without uploading local files."""
    ctx.ensure_dirs()
    source_path = source_path.resolve()
    status = review_result_protocol_status(self_check_result)
    artifact = artifact_summary_for_protocol(ctx, source_path)
    checked_at = ctx.now_iso_text()
    batch_id = ctx.safe_filename(
        "-".join(
            part
            for part in [
                meta.get("school_name", ""),
                meta.get("class_name", ""),
                meta.get("assignment_name", ""),
            ]
            if str(part).strip()
        )
        or meta.get("assignment_name", "")
        or "assignment"
    )
    rules_hash = ctx.file_sha256(ctx.student_rules_path) if ctx.student_rules_path.exists() else ""
    task_config_hash = ""
    course_days = course_days_for_protocol(source_path, markdown_path=markdown_path)
    if markdown_path is not None:
        config_path = ctx.task_config_path_for_markdown(markdown_path.resolve())
        if config_path.exists():
            task_config_hash = ctx.file_sha256(config_path)

    grade = str(self_check_result.get("grade") or "").strip()
    grade_reason = str(self_check_result.get("grade_reason") or "").strip()
    result_entry = {
        "student_id": str(meta.get("student_id") or "").strip(),
        "student_name": str(meta.get("student_name") or "").strip(),
        "score": review_result_protocol_score(self_check_result, status),
        "max_score": 100,
        "status": status,
        "grade": grade,
        "grade_reason": grade_reason,
        "summary": str(self_check_result.get("summary") or "").strip(),
        "issues": review_result_protocol_issues(self_check_result, status),
        "extra": {
            "submission_id": submission_id,
            # 后端要求 submission_version >= 1，写 0 会直接 400「提交数据格式不符合要求」。
            # 真实自查走 reserve_review_attempt 时这个值一定有；但降级路径
            # （自查引擎不可用、老数据回放、外部调用方）可能拿不到，写 0 等于
            # 必然提交失败，所以这里兜底成 1（首次提交）。
            "submission_version": max(
                1,
                int(meta.get("submission_version") or self_check_result.get("submission_version") or 1),
            ),
            "parent_submission_id": str(meta.get("parent_submission_id") or ""),
            "school_name": str(meta.get("school_name") or "").strip(),
            "grade": grade,
            "grade_reason": grade_reason,
            "file_count": artifact["file_count"],
            "content_sha256": ctx.source_content_sha256(source_path) if source_path.exists() else "",
            "task_config_hash": task_config_hash,
            "rules_hash": rules_hash,
            "self_check": {
                "engine": str(self_check_result.get("engine") or "codex-cli"),
                "passed": result_entry_passed(self_check_result),
                "duration_seconds": float(self_check_result.get("duration_seconds") or 0),
                "return_code": self_check_result.get("return_code"),
                "attempt_id": str(self_check_result.get("attempt_id") or ""),
                "submission_version": int(self_check_result.get("submission_version") or 0),
                "content_sha256": str(self_check_result.get("content_sha256") or ""),
                "rule_version": str(self_check_result.get("rule_version") or ""),
                "input_snapshot_id": str(self_check_result.get("input_snapshot_id") or ""),
                "binding_status": str(self_check_result.get("binding_status") or ""),
            },
            "answer_window_evidence": self_check_result.get("answer_window_evidence") or [],
            "progress_marker": _progress_marker_payload(self_check_result.get("progress_marker")),
            # 逐卡答案正文与附件清单：教师后台据此判断「答了什么」，不只看到「已填写」。
            "answers": _answers_payload(self_check_result.get("answers")),
            # 学生自评（2026-11-20）：提交前学生自己写的一句判断。留空就是空串，
            # 教师端显示「学生未填写自评」，绝不拿 AI 的结论冒充学生的话。
            "student_self_assessment": str(
                self_check_result.get("student_self_assessment") or ""
            ).strip(),
            "evidence": {
                "artifact_summary": artifact["summary"],
                "sample_files": artifact["sample_files"],
                "completed_questions": [],
                "missing_items": [str(item) for item in self_check_result.get("issues") or []],
                "warnings": [str(item) for item in self_check_result.get("warnings") or []],
                "suggestions": [str(item) for item in self_check_result.get("suggestions") or []],
                "review_evidence": [str(item) for item in self_check_result.get("evidence") or []],
                "local_report_sha256": ctx.file_sha256(report_path) if report_path and report_path.exists() else "",
            },
        },
    }
    content_hash = ctx.source_content_sha256(source_path) if source_path.exists() else submission_id
    return {
        "upload_id": f"{ctx.safe_filename(submission_id)}-{ctx.short_hash(content_hash)}",
        "source": "local-codex-reviewer",
        "schema_version": "1.0",
        "batch": {
            "batch_id": batch_id,
            "class_name": str(meta.get("class_name") or "").strip(),
            "school_name": str(meta.get("school_name") or "").strip(),
            "assignment_name": str(meta.get("assignment_name") or "").strip(),
            "assignment_id": stable_assignment_id(ctx, meta, markdown_path),
            "learning_day_key": str(meta.get("learning_day_key") or "").strip(),
            "learning_day_label": str(meta.get("learning_day_label") or "").strip(),
            "learning_day_index": course_days["current_day_index"],
            "learning_total_days": course_days["total_days"],
            "learning_days": course_days["days"],
            "is_final_learning_day": course_days["is_final_day"],
            "has_explicit_submit_date": course_days["has_explicit_submit_date"],
            "checked_at": checked_at,
        },
        "results": [result_entry],
    }


def course_days_for_protocol(source_path: Path, markdown_path: Path | None = None) -> dict[str, Any]:
    """Return stable course day metadata for cloud-side final-day aggregation."""
    source_path = source_path.resolve()
    course_dir = source_path.parent if source_path.name.lower().startswith("day") else source_path
    index_path = course_dir / "video_index.json"
    current_day_key = source_path.name.lower() if source_path.name.lower().startswith("day") else ""
    days: list[dict[str, Any]] = []
    if index_path.exists():
        try:
            raw = json.loads(index_path.read_text(encoding="utf-8"))
            seen: dict[str, dict[str, Any]] = {}
            for item in raw.get("items") or []:
                if not isinstance(item, dict):
                    continue
                key = str(item.get("day_key") or "").strip()
                if not key:
                    continue
                entry = seen.setdefault(
                    key,
                    {
                        "day_key": key,
                        "day_label": str(item.get("day_label") or key).strip(),
                        "video_count": 0,
                    },
                )
                entry["video_count"] = int(entry.get("video_count") or 0) + 1
            days = sorted(seen.values(), key=lambda item: day_sort_value(str(item.get("day_key") or "")))
        except Exception:
            days = []
    if not days:
        day_dirs = [path for path in course_dir.glob("Day*") if path.is_dir()]
        days = [
            {
                "day_key": day_key_from_dir(path.name),
                "day_label": day_label_from_key(day_key_from_dir(path.name)),
                "video_count": len([child for child in path.iterdir() if child.is_dir() and child.name.lower().startswith("video")]),
            }
            for path in sorted(day_dirs, key=lambda path: day_sort_value(day_key_from_dir(path.name)))
        ]
    current_key = day_key_from_dir(source_path.name) if source_path.name.lower().startswith("day") else ""
    current_index = next(
        (index + 1 for index, item in enumerate(days) if str(item.get("day_key") or "") == current_key),
        0,
    )
    has_explicit_submit_date = markdown_has_explicit_submit_date(markdown_path)
    return {
        "total_days": len(days),
        "current_day_index": current_index,
        "days": days,
        "is_final_day": bool(has_explicit_submit_date and days and current_index == len(days)),
        "has_explicit_submit_date": has_explicit_submit_date,
    }


def markdown_has_explicit_submit_date(markdown_path: Path | None) -> bool:
    if markdown_path is None or not markdown_path.exists():
        return False
    try:
        text = runtime_utils.read_text_smart(markdown_path)
    except Exception:
        return False
    context_pattern = re.compile(r"(提交|截止|期限|关闭|收作业|交作业|submit|deadline|due)", re.IGNORECASE)
    date_pattern = re.compile(
        r"("
        r"\d{4}[-/.年]\s*\d{1,2}[-/.月]\s*\d{1,2}\s*(?:日)?"
        r"|"
        r"\d{1,2}\s*月\s*\d{1,2}\s*(?:日|号)?"
        r")"
    )
    for line in text.splitlines():
        if context_pattern.search(line) and date_pattern.search(line):
            return True
    return False


def day_key_from_dir(name: str) -> str:
    digits = "".join(ch for ch in str(name) if ch.isdigit())
    return f"day{int(digits):02d}" if digits else str(name).strip().lower()


def day_label_from_key(day_key: str) -> str:
    digits = "".join(ch for ch in str(day_key) if ch.isdigit())
    return f"第 {int(digits)} 天" if digits else day_key


def day_sort_value(day_key: str) -> int:
    digits = "".join(ch for ch in str(day_key) if ch.isdigit())
    return int(digits) if digits else 9999


def result_entry_passed(self_check_result: dict[str, Any]) -> bool:
    return self_check_result.get("passed") is True


def save_review_result_upload_payload(
    ctx: ReportStoreContext,
    submission_id: str,
    meta: dict[str, str],
    self_check_result: dict[str, Any],
    source_path: Path,
    markdown_path: Path | None = None,
    report_path: Path | None = None,
) -> Path:
    payload = build_review_result_upload_payload(
        ctx,
        submission_id,
        meta,
        self_check_result,
        source_path,
        markdown_path=markdown_path,
        report_path=report_path,
    )
    filename = (
        f"review-results-{ctx.safe_filename(str(meta.get('student_id', 'id')))}-"
        f"{ctx.safe_filename(str(meta.get('assignment_name', 'assignment')))}-"
        f"{ctx.safe_filename(submission_id)}.json"
    )
    output_path = ctx.reports_dir / filename
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return output_path
