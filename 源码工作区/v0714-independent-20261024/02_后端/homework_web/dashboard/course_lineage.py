"""Read-only reconciliation for successive personal episode MD versions.

Student reports are a teacher-reviewable baseline, never playback telemetry.
Existing review records and student snapshots remain untouched.
"""

from __future__ import annotations

import json
import hashlib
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
    try:
        target_count = max(1, int(student.get("target_count") or len(valid)))
    except (TypeError, ValueError):
        target_count = len(valid)
    proposed_baseline = {str(item["key"]) for item in student.get("episodes", []) if item.get("baseline_source")}
    calibration = student.get("sheet_baseline_credit") or {}
    try:
        calibration_count = max(0, min(len(valid), int(calibration.get("count") or 0)))
    except (AttributeError, TypeError, ValueError):
        calibration_count = 0
    calibrated = set(sorted(valid)[:calibration_count])
    # A hold on publishing the continuation MD does not invalidate episodes
    # already identified precisely by a report or the cloud snapshot.
    baseline = proposed_baseline | calibrated
    watched: set[str] = set()
    filled: set[str] = set()
    video_to_episode: dict[str, set[str]] = {}
    # Older receipts contain only the client's URL-derived video_id.  Recover
    # it from this student's manifest without relying on a current cloud copy.
    # Keep sets so reused IDs or conflicting URL spellings are never guessed.
    for episode in student.get("episodes", []):
        if not isinstance(episode, dict):
            continue
        url = str(episode.get("url") or "").strip()
        key = str(episode.get("key") or "")
        if url and key in valid and episode_key(url) == key:
            video_id = hashlib.sha1(url.encode("utf-8", errors="ignore")).hexdigest()[:10]
            video_to_episode.setdefault(video_id, set()).add(key)
    courses = ((profile.get("progress") or {}).get("courses") or {}) if isinstance(profile, dict) else {}
    for course_key, course in courses.items():
        if not isinstance(course, dict):
            continue
        path = str(course.get("markdown_path") or "")
        for item_id, item in (course.get("items") or {}).items():
            if not isinstance(item, dict):
                continue
            key = episode_key(str(item.get("url") or ""))
            if key not in valid:
                continue
            video_id = str(item.get("id") or item_id or "").strip()
            if video_id:
                video_to_episode.setdefault(video_id, set()).add(key)
            if _qualified_watch(item):
                watched.add(key)
            if item.get("homework_status") == "completed":
                filled.add(key)
    receipt_ids: set[str] = set()
    submitted_days: set[str] = set()
    submitted: set[str] = set()
    unmatched_receipts = 0
    for row in reviews:
        if str(row.get("student_name") or "").strip() != student["name"]:
            continue
        if str(row.get("school_name") or "").strip() != student["school"]:
            continue
        name = str(row.get("assignment_name") or "")
        try:
            extra = json.loads(str(row.get("extra_json") or "{}"))
        except (TypeError, ValueError):
            extra = {}
        if not isinstance(extra, dict):
            extra = {}
        video_ids = {str(item.get("video_id") or "").strip()
                     for item in (extra.get("answer_window_evidence") or [])
                     if isinstance(item, dict) and item.get("video_id")}
        direct_keys = {
            episode_key(str(item.get("video_url") or ""))
            for item in (extra.get("answer_window_evidence") or [])
            if isinstance(item, dict)
            and str(item.get("video_id") or "").strip()
            == hashlib.sha1(str(item.get("video_url") or "").strip().encode("utf-8", errors="ignore")).hexdigest()[:10]
        }
        direct_keys.discard(None)
        direct_keys &= valid
        answers = extra.get("answers")
        if isinstance(answers, dict):
            video_ids.update(str(value).strip() for value in answers if str(value).strip())
        marker = extra.get("progress_marker")
        if not video_ids and isinstance(marker, dict) and marker.get("video_id"):
            video_ids.add(str(marker["video_id"]).strip())
        named_personal = (_personal_assignment(name, student["student_id"], student["name"])
                          or "逐集" in name or "逐视频" in name)
        # Generic assignment names are accepted only with a unique episode
        # identity from this student's manifest.  This excludes other courses.
        if not named_personal and not (direct_keys or any(
                len(video_to_episode.get(video_id, set())) == 1 for video_id in video_ids)):
            continue
        identifier = str(row.get("submission_id") or row.get("receipt_no") or row.get("upload_id") or "").strip()
        if identifier:
            receipt_ids.add(identifier)
        day = str(row.get("learning_day_key") or "").strip()
        if day:
            submitted_days.add(day)
        matched = bool(direct_keys)
        submitted.update(direct_keys)
        for video_id in video_ids:
            candidates = video_to_episode.get(video_id, set())
            if len(candidates) == 1:
                submitted.update(candidates)
                matched = True
        if not matched:
            unmatched_receipts += 1
    recognized = baseline | watched | filled | submitted
    # 证据口径：真正落到具体集上的完成（自报/云端基线、观看、作答、提交）。
    # 注意 baseline 里混着 calibrated（老师表校准数按顺序硬贴到前 N 集，
    # 没有单集证据），所以证据集只取 proposed_baseline，不取 baseline。
    evidence_unique = proposed_baseline | watched | filled | submitted
    # The teacher-calibrated count is a separate, protected floor.  Keep it in
    # the displayed planning progress even when old per-episode flags are
    # incomplete; never present it as a measured submission count.
    try:
        calibrated_floor = min(target_count, max(0, int(student.get("baseline_count") or 0)))
    except (TypeError, ValueError):
        calibrated_floor = 0
    planning_count = min(target_count, max(len(recognized), calibrated_floor))
    return {
        "lineage_id": student["lineage_id"],
        "student_id": student["student_id"],
        "target_video_count": target_count,
        # 名字即契约：这一格是「按集核对过」的基线（自报/云端/校准落到具体集），
        # 学生真的看过、填过、交过的证据。11-18 的 v2.4.1 改成返回统计表校准数，
        # 于是这一格和旁边的 report_calibration_count 数值相同、"已核对"变成
        # "老师表上写着"——数字重复，语义变假。恢复为证据口径，老师校准的底数
        # 单独给出，规划进度（recognized_unique_count）仍取两者较大值，不减保守度。
        "student_report_or_cloud_baseline_count": len(baseline),
        "report_calibration_count": calibration_count,
        "evidence_baseline_count": len(proposed_baseline),
        "calibrated_baseline_count": calibrated_floor,
        "pending_review_baseline_count": 0,
        "measured_watch_count": len(watched),
        "filled_count": len(filled),
        "submitted_video_count": len(submitted),
        "unmatched_submission_count": unmatched_receipts,
        "recognized_unique_count": planning_count,
        # A6：规划进度里含老师表校准数（无单集证据），「已完成」展示只认
        # evidence_unique_count；两者之差在 group_learning_analytics 里
        # 以 calibrated_completed 单独列出，不混进已完成。
        "evidence_unique_count": len(evidence_unique),
        "remaining_video_count": target_count - planning_count,
        "unmatched_video_keys": sorted(valid - recognized),
        "submitted_day_keys": sorted(submitted_days),
        "receipt_count": len(receipt_ids),
        "baseline_basis": student.get("basis") or "none",
        "review_required": bool(student.get("review_required")),
    }
