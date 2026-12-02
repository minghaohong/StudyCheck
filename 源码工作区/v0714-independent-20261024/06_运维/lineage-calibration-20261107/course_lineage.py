"""Read-only reconciliation for successive personal episode MD versions.

Student reports are a teacher-reviewable baseline, never playback telemetry.
Existing review records and student snapshots remain untouched.
"""

from __future__ import annotations

import re
from typing import Any, Iterable
from urllib.parse import parse_qs, urlparse


def episode_key(url: str) -> str | None:
    parsed = urlparse(str(url or "").strip())
    if parsed.hostname not in {"bilibili.com", "www.bilibili.com", "m.bilibili.com"}:
        return None
    match = re.search(r"/video/(BV[A-Za-z0-9]+)", parsed.path, re.I)
    page = parse_qs(parsed.query).get("p", ["1"])[0]
    if not match or not page.isdigit():
        return None
    return f"{match.group(1).upper()}:P{int(page)}"


def _qualified_watch(item: dict[str, Any]) -> bool:
    summary = item.get("watch_summary")
    if not isinstance(summary, dict) or item.get("completed") is not True:
        return False
    try:
        return float(summary.get("effective_watch_ratio") or 0) >= 0.85 and float(summary.get("max_position_ratio") or 0) >= 0.90
    except (ValueError, TypeError):
        return False


def _personal_assignment(name: str, student_id: str, student_name: str) -> bool:
    prefix = f"{student_id}_{student_name}_逐集个人作业"
    return str(name or "").startswith(prefix) and (
        len(name) == len(prefix) or name[len(prefix)] in "-_（("
    )


def summarize_student_lineage(student: dict[str, Any], profile: dict[str, Any], reviews: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate one student's old/new MD snapshots against the original URL set.

    ``student`` is one entry of 课程谱系映射.json. ``profile`` is the student's
    cloud snapshot, not the entire student_cloud_profiles table. ``reviews``
    contains existing review_results rows as mappings.
    """
    valid = {str(item["key"]) for item in student.get("episodes", [])}
    proposed_baseline = {str(item["key"]) for item in student.get("episodes", []) if item.get("baseline_source")}
    calibration = student.get("sheet_baseline_credit") or {}
    try:
        calibration_count = max(0, min(len(valid), int(calibration.get("count") or 0)))
    except (AttributeError, TypeError, ValueError):
        calibration_count = 0
    # The frozen report is a lower bound only.  Selecting deterministic slots
    # lets later watch/fill evidence deduplicate against the historical credit.
    calibrated = set(sorted(valid)[:calibration_count])
    # A hold on publishing the continuation MD does not invalidate episodes
    # already identified precisely by a report or the cloud snapshot.
    baseline = proposed_baseline | calibrated
    watched: set[str] = set()
    filled: set[str] = set()
    courses = ((profile.get("progress") or {}).get("courses") or {}) if isinstance(profile, dict) else {}
    for course_key, course in courses.items():
        if not isinstance(course, dict):
            continue
        path = str(course.get("markdown_path") or "")
        if "逐集个人作业" not in str(course_key) and "逐集个人作业" not in path:
            continue
        for item in (course.get("items") or {}).values():
            if not isinstance(item, dict):
                continue
            key = episode_key(str(item.get("url") or ""))
            if key not in valid:
                continue
            if _qualified_watch(item):
                watched.add(key)
            if item.get("homework_status") == "completed":
                filled.add(key)
    receipt_ids: set[str] = set()
    submitted_days: set[str] = set()
    for row in reviews:
        if str(row.get("student_name") or "").strip() != student["name"]:
            continue
        if str(row.get("school_name") or "").strip() != student["school"]:
            continue
        if not _personal_assignment(str(row.get("assignment_name") or ""), student["student_id"], student["name"]):
            continue
        identifier = str(row.get("submission_id") or row.get("receipt_no") or row.get("upload_id") or "").strip()
        if identifier:
            receipt_ids.add(identifier)
        day = str(row.get("learning_day_key") or "").strip()
        if day:
            submitted_days.add(day)
    recognized = baseline | watched | filled
    return {
        "lineage_id": student["lineage_id"],
        "student_id": student["student_id"],
        "target_video_count": len(valid),
        "student_report_or_cloud_baseline_count": len(baseline),
        "report_calibration_count": calibration_count,
        "pending_review_baseline_count": 0,
        "measured_watch_count": len(watched),
        "filled_count": len(filled),
        "recognized_unique_count": len(recognized),
        "remaining_video_count": len(valid - recognized),
        "unmatched_video_keys": sorted(valid - recognized),
        "submitted_day_keys": sorted(submitted_days),
        "receipt_count": len(receipt_ids),
        "baseline_basis": student.get("basis") or "none",
        "review_required": bool(student.get("review_required")),
    }
