from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from learning import day_submit_store, file_locator, first_run, progress_io, progress_store, video_items
from storage import config_store, path_context, submission_store
from services import video_service
from workflows import assignment_sync, runtime_context


def _json_object(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (FileNotFoundError, OSError, UnicodeError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _self_check_status_for(raw: dict[str, Any]) -> str:
    """逐卡自查状态：本地指纹记录优先，其次用云档案带回的显式字段。

    本地 ``self_check_state/*.json`` 存了作业内容指纹，判断「改过没」最准；
    换台设备时这份文件不在，只能看进度卡上的 ``self_check_status``，
    否则学生在新电脑上会看到所有卡都「未自查」，教师端也拿不到状态。
    """
    saved_at = str(raw.get("homework_updated_at") or "")
    checked = day_submit_store._read_self_check_state(raw, {})
    if checked.get("passed") is True:
        checked_at = str(checked.get("checked_at") or "")
        return "checked" if checked_at >= saved_at else "stale"
    status = str(raw.get("self_check_status") or "")
    if status == "checked":
        checked_at = str(raw.get("self_check_updated_at") or "")
        return "checked" if checked_at >= saved_at else "stale"
    if status in ("stale", "unchecked"):
        return status
    return "unchecked"


def _course_items(course: dict[str, Any]) -> list[dict[str, Any]]:
    source = course.get("items")
    if not isinstance(source, dict):
        return []
    items: list[dict[str, Any]] = []
    for item_id, raw in source.items():
        if not isinstance(raw, dict) or raw.get("active") is False:
            continue
        summary = progress_store.watch_summary(raw)
        has_video = file_locator.first_existing_video_file(raw) is not None
        online = bool(str(raw.get("url") or "").strip()) and not has_video and not bool(raw.get("no_video"))
        self_check_status = _self_check_status_for(raw)
        items.append(
            {
                "id": str(item_id),
                "index": int(raw.get("index") or 0),
                "title": str(raw.get("title") or f"视频 {raw.get('index') or ''}").strip(),
                "day_key": str(raw.get("day_key") or "undated"),
                "day_label": str(raw.get("day_label") or "未分组"),
                "completed": bool(raw.get("completed")),
                "downloaded": has_video or bool(raw.get("asset_files")),
                "online": online,
                "playback_mode": "local" if has_video else ("online" if online else "none"),
                "no_video": bool(raw.get("no_video")),
                "homework_status": str(raw.get("homework_status") or "not_started"),
                "self_check_status": self_check_status,
                "watch_seconds": int(float(summary.get("effective_watch_seconds") or 0)),
                "watch_ratio": max(0.0, min(float(summary.get("effective_watch_ratio") or 0), 1.0)),
            }
        )
    return sorted(items, key=lambda item: (item["index"], item["title"]))


def _latest_course(progress: dict[str, Any], preferred_path: str) -> dict[str, Any]:
    courses = progress.get("courses")
    if not isinstance(courses, dict):
        return {}
    candidates = [course for course in courses.values() if isinstance(course, dict) and not course.get("archived_at")]
    if preferred_path:
        preferred = str(Path(preferred_path).resolve(strict=False))
        for course in candidates:
            raw_path = str(course.get("markdown_path") or "").strip()
            if raw_path and str(Path(raw_path).resolve(strict=False)) == preferred:
                return course
    return max(candidates, key=lambda course: str(course.get("updated_at") or ""), default={})


def _calendar_day(value: object) -> str:
    text = str(value or "").strip()[:10]
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return ""


def _study_activity(items: list[dict[str, Any]], submissions: list[dict[str, Any]]) -> dict[str, Any]:
    activity: dict[str, dict[str, Any]] = {}
    for item in items:
        day = _calendar_day(item.get("day_key"))
        if not day:
            continue
        watched = max(0, int(item.get("watch_seconds") or 0))
        active = watched > 0 or item.get("homework_status") not in {"", "not_started", None}
        if not active:
            continue
        row = activity.setdefault(day, {"date": day, "watch_seconds": 0, "completed": 0, "submissions": 0})
        row["watch_seconds"] += watched
        row["completed"] += int(bool(item.get("completed")))
    for submission in submissions:
        day = _calendar_day(submission.get("updated_at") or submission.get("created_at"))
        if not day:
            continue
        row = activity.setdefault(day, {"date": day, "watch_seconds": 0, "completed": 0, "submissions": 0})
        row["submissions"] += 1
    active_days = sorted(activity)
    streak = 0
    cursor = date.today()
    active_set = set(active_days)
    if cursor.isoformat() not in active_set:
        cursor -= timedelta(days=1)
    while cursor.isoformat() in active_set:
        streak += 1
        cursor -= timedelta(days=1)
    return {"total_days": len(active_days), "streak_days": streak, "days": [activity[key] for key in active_days]}


def snapshot() -> dict[str, Any]:
    """Return a read-only UI snapshot without synchronizing or rewriting progress."""
    ui_state = _json_object(path_context.UI_STATE_PATH)
    progress = progress_io.load_progress(path_context.DATA_DIR / "learning_progress.json")
    course = _latest_course(progress, str(ui_state.get("learning_md_path") or "").strip())
    items = _course_items(course)
    baseline_total = int(course.get("baseline_total_count") or 0) if course.get("adoption_reason") == "same_course_watch_only" else 0
    baseline_completed = int(course.get("baseline_completed_count") or 0) if baseline_total else 0
    completed = sum(1 for item in items if item["completed"]) + min(baseline_total, max(0, baseline_completed))
    total = len(items) + max(0, baseline_total)
    watch_seconds = sum(int(item["watch_seconds"]) for item in items)
    markdown_path = str(course.get("markdown_path") or ui_state.get("learning_md_path") or "").strip()
    days: list[dict[str, str]] = []
    seen_days: set[str] = set()
    for item in items:
        day_key = str(item.get("day_key") or video_items.LEARNING_UNDATED_DAY_KEY)
        if day_key in seen_days:
            continue
        seen_days.add(day_key)
        days.append({"key": day_key, "label": str(item.get("day_label") or video_items.day_label(day_key))})
    try:
        submissions = submission_store.list_submissions_by_student(
            runtime_context.DB_PATH,
            str(ui_state.get("student_name") or "").strip(),
        )
    except Exception:
        submissions = []
    result_rows: list[dict[str, Any]] = []
    for row in submissions[:20]:
        try:
            check = json.loads(str(row.get("self_check_json") or "{}"))
        except (TypeError, json.JSONDecodeError):
            check = {}
        try:
            cloud_receipt = json.loads(str(row.get("cloud_receipt_json") or "{}"))
        except (TypeError, json.JSONDecodeError):
            cloud_receipt = {}
        local_status = str(row.get("status") or "")
        check_status = str(check.get("status") or "")
        if not check_status:
            check_status = "passed" if check.get("passed") is True else ("failed" if local_status == "self_check_failed" else "")
        result_rows.append({
            "id": str(row.get("id") or ""),
            "submission_id": str(cloud_receipt.get("submission_id") or row.get("id") or ""),
            "assignment_name": str(row.get("assignment_name") or ""),
            "learning_day_key": str(check.get("learning_day_key") or ""),
            "learning_day_label": str(check.get("learning_day_label") or ""),
            "status": local_status,
            "cloud_status": str(row.get("cloud_status") or ("submitted" if local_status == "submitted" else "")),
            "cloud_submitted_at": str(row.get("cloud_submitted_at") or ""),
            "submission_version": int(cloud_receipt.get("version") or check.get("submission_version") or 1),
            "check_status": check_status,
            "updated_at": str(row.get("updated_at") or row.get("created_at") or ""),
            "passed": check.get("passed") is True,
            "summary": str(check.get("summary") or "暂无评价摘要"),
            "grade": str(check.get("grade") or ""),
            "score": check.get("score"),
            "issues": [str(value) for value in check.get("issues") or []],
            "suggestions": [str(value) for value in check.get("suggestions") or []],
            "report_path": str(row.get("review_report_path") or ""),
        })
    study_activity = _study_activity(items, submissions)
    assignments: list[dict[str, Any]] = []
    cache_path = assignment_sync.default_cache_path()
    if cache_path and cache_path.exists():
        cached = _json_object(cache_path)
        cache_matches_profile = (
            str(cached.get("student_id") or "").strip() == str(ui_state.get("student_name") or "").strip()
            and str(cached.get("school_name") or "").strip() == str(ui_state.get("school_name") or "").strip()
        )
        for raw in (cached.get("assignments") or []) if cache_matches_profile else []:
            if not isinstance(raw, dict):
                continue
            assignments.append({
                "assignment_id": str(raw.get("assignment_id") or ""),
                "title": str(raw.get("title") or "未命名任务"),
                "task_version": int(raw.get("task_version") or 1),
                "priority": int(raw.get("priority") or 50),
                "deadline_at": str(raw.get("deadline_at") or ""),
                "opens_at": str(raw.get("opens_at") or ""),
                "status": str(raw.get("status") or "published"),
                "estimated_minutes": int(raw.get("estimated_minutes") or raw.get("duration_minutes") or 0),
                "local_path": str(raw.get("local_path") or ""),
                "groups": raw.get("groups") if isinstance(raw.get("groups"), list) else [],
            })
    pending_cloud = [row for row in submissions if str(row.get("status") or "") in {"self_check_passed", "cloud_submit_skipped", "cloud_submit_failed"}]
    return {
        "app": {"name": "StudyCheck", "version": config_store.APP_VERSION},
        "profile": {
            "student_name": str(ui_state.get("student_name") or "").strip(),
            "school_name": str(ui_state.get("school_name") or "").strip(),
            "recovery_code": str(ui_state.get("cloud_recovery_code") or "").strip(),
            "cloud_updated_at": str(ui_state.get("cloud_profile_updated_at") or "").strip(),
            "avatar_data_url": str(ui_state.get("avatar_data_url") or ""),
        },
        "course": {
            "title": str(course.get("title") or (Path(markdown_path).stem if markdown_path else "")).strip(),
            "markdown_path": markdown_path,
            "updated_at": str(course.get("updated_at") or ""),
            "completed_count": completed,
            "total_count": total,
            "percent": int(completed / total * 100) if total else 0,
            "watch_seconds": watch_seconds,
            "items": items,
            "days": days,
        },
        "results": result_rows,
        "study_activity": study_activity,
        "assignments": assignments,
        "sync_queue": {"pending_count": len(pending_cloud), "submission_ids": [str(row.get("id") or "") for row in pending_cloud]},
        # 新版本首次启动做过结构适配时，页面要解释一次「升级后你的记录长什么样」。
        # 只读：acknowledge 由 POST 接口负责，页面刷新不会重复迁移。
        "first_run": first_run.notice(path_context.DATA_DIR, config_store.APP_VERSION),
        "capabilities": {
            "read_state": True,
            "import_task": True,
            "download": True,
            "playback": True,
            "homework": True,
            "self_check": True,
            "cloud_submit": True,
        },
    }
