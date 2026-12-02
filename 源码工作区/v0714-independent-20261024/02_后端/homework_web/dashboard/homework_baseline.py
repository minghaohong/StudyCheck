"""Continue per-student homework counts from an imported, immutable baseline.

The workbook baseline is a historical fact.  New cloud reviews add one logical
homework unit after the baseline cutoff.  Retries for the same video are
deduplicated by ``progress_marker.video_id``; older clients without a marker
fall back to the unique review row id.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any, Iterable

from .course_lineage import episode_key



class HomeworkBaselineError(ValueError):
    pass


def _time(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def load_homework_baseline(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise HomeworkBaselineError("homework_baseline_unavailable") from error
    if payload.get("schema") != 1 or not isinstance(payload.get("students"), list):
        raise HomeworkBaselineError("homework_baseline_invalid")
    cutoff = _time(payload.get("increment_cutoff_at"))
    if cutoff is None:
        raise HomeworkBaselineError("homework_baseline_cutoff_invalid")
    seen = set()
    for row in payload["students"]:
        if not isinstance(row, dict):
            raise HomeworkBaselineError("homework_baseline_student_invalid")
        identity = (
            str(row.get("school_name") or "").strip(),
            str(row.get("student_name") or "").strip(),
        )
        if not all(identity) or identity in seen:
            raise HomeworkBaselineError("homework_baseline_identity_invalid")
        seen.add(identity)
        for field in ("video_total", "video_progress", "assignment_progress"):
            value = row.get(field)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                raise HomeworkBaselineError(f"homework_baseline_{field}_invalid")
        if row["video_total"] <= 0:
            raise HomeworkBaselineError("homework_baseline_video_total_invalid")
    return payload


def _extra(row: dict[str, Any]) -> dict[str, Any]:
    try:
        extra = json.loads(str(row.get("extra_json") or "{}"))
    except (TypeError, ValueError):
        return {}
    return extra if isinstance(extra, dict) else {}


def _is_personal_homework(row: dict[str, Any]) -> bool:
    """这条提交算不算「个人逐集进度」。

    2026-11-09：原来只认作业名里带「逐集个人作业」，导致
    「…_逐集作业_学生版」（光学包）和「…逐视频作业_学生版」（Codex 周包）
    虽然能提交、能入库，却一条都不进个人进度。现在按三个信号任一命中即计入：
    1) 作业名带「逐集」或「逐视频」（覆盖各包的命名）；
    2) 提交里带 ``progress_marker``（学到第几张）——新客户端都会带；
    3) 提交里带逐卡答案。
    同一集在不同作业名下重复提交仍按 video/集号去重，不会重复计数。
    """
    name = str(row.get("assignment_name") or "")
    if "逐集" in name or "逐视频" in name:
        return True
    extra = _extra(row)
    return bool(extra.get("progress_marker") or extra.get("answers"))


def _verified_episode_aliases(row: dict[str, Any]) -> dict[str, str]:
    """Map a local URL hash to a stable Bilibili episode only with matching evidence."""
    aliases = {}
    for item in _extra(row).get("answer_window_evidence") or []:
        if not isinstance(item, dict):
            continue
        video_id = str(item.get("video_id") or "").strip()
        url = str(item.get("video_url") or "").strip()
        key = episode_key(url)
        if video_id and key and video_id == hashlib.sha1(url.encode("utf-8", errors="ignore")).hexdigest()[:10]:
            aliases[video_id] = key
    return aliases


def _logical_units(row: dict[str, Any], aliases: dict[str, str] | None = None) -> set[str]:
    try:
        extra = json.loads(str(row.get("extra_json") or "{}"))
    except ValueError:
        extra = {}
    marker = extra.get("progress_marker") if isinstance(extra, dict) else None
    explicit_video_ids = {
        str(item.get("video_id") or "").strip()
        for item in (extra.get("answer_window_evidence") or [])
        if isinstance(item, dict) and str(item.get("video_id") or "").strip()
    } if isinstance(extra, dict) else set()
    answers = extra.get("answers") if isinstance(extra, dict) else None
    if isinstance(answers, dict):
        explicit_video_ids.update(str(key).strip() for key in answers if str(key).strip())
    if explicit_video_ids:
        return {f"episode:{aliases[video_id]}" if aliases and video_id in aliases else f"video:{video_id}"
                for video_id in explicit_video_ids}
    if isinstance(marker, dict):
        video_id = str(marker.get("video_id") or "").strip()
        try:
            count = max(1, int(marker.get("submitted_card_count") or 1))
            episode = int(marker.get("submitted_episode") or marker.get("position_index") or 0)
        except (TypeError, ValueError):
            count, episode = 1, 0
        # New clients normally provide every video id in answer_window_evidence.
        # Older batch submissions only report the ending episode and batch size;
        # represent the contiguous episode range so a retry overlaps instead of
        # adding the same batch again.
        if count > 1 and episode >= count:
            course = str(marker.get("course_card_count") or marker.get("total_episodes") or "").strip()
            return {f"episode:{course}:{index}" for index in range(episode - count + 1, episode + 1)}
        if video_id:
            return {f"episode:{aliases[video_id]}" if aliases and video_id in aliases else f"video:{video_id}"}
    # review_results.id is stable across submission retries linked to that review.
    review_id = str(row.get("id") or "").strip()
    if review_id:
        return {f"review:{review_id}"}
    upload_id = str(row.get("upload_id") or "").strip()
    return {f"upload:{upload_id}"} if upload_id else set()


def build_homework_tracking(
    baseline: dict[str, Any],
    reviews: Iterable[dict[str, Any]],
    *,
    identities: set[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    cutoff = _time(baseline.get("increment_cutoff_at"))
    if cutoff is None:
        raise HomeworkBaselineError("homework_baseline_cutoff_invalid")
    baseline_rows = {}
    for source in baseline.get("students", []):
        identity = (
            str(source.get("school_name") or "").strip(),
            str(source.get("student_name") or "").strip(),
        )
        if identities is None or identity in identities:
            baseline_rows[identity] = source

    review_rows = [dict(raw) for raw in reviews]
    aliases_by_identity: dict[tuple[str, str], dict[str, str]] = {identity: {} for identity in baseline_rows}
    ambiguous_by_identity: dict[tuple[str, str], set[str]] = {identity: set() for identity in baseline_rows}
    for row in review_rows:
        identity = (str(row.get("school_name") or "").strip(), str(row.get("student_name") or "").strip())
        if identity not in baseline_rows:
            continue
        for video_id, key in _verified_episode_aliases(row).items():
            if video_id in ambiguous_by_identity[identity]:
                continue
            previous = aliases_by_identity[identity].get(video_id)
            if previous is not None and previous != key:
                aliases_by_identity[identity].pop(video_id, None)
                ambiguous_by_identity[identity].add(video_id)
            else:
                aliases_by_identity[identity][video_id] = key

    units: dict[tuple[str, str], dict[str, str]] = {identity: {} for identity in baseline_rows}
    for row in review_rows:
        identity = (
            str(row.get("school_name") or "").strip(),
            str(row.get("student_name") or "").strip(),
        )
        if identity not in baseline_rows or not _is_personal_homework(row):
            continue
        checked = _time(row.get("checked_at") or row.get("created_at"))
        if checked is None or checked <= cutoff:
            continue
        stamp = checked.isoformat(timespec="seconds")
        for unit in _logical_units(row, aliases_by_identity[identity]):
            previous = units[identity].get(unit)
            if previous is None or stamp > previous:
                units[identity][unit] = stamp

    students = []
    for identity, source in baseline_rows.items():
        total = float(source["video_total"])
        baseline_progress = float(source["assignment_progress"])
        new_count = len(units[identity])
        uncapped = baseline_progress + new_count
        current = min(total, uncapped)
        students.append({
            "school_name": identity[0],
            "student_name": identity[1],
            "video_total": source["video_total"],
            "workbook_video_progress": source["video_progress"],
            "baseline_assignment_progress": source["assignment_progress"],
            "baseline_source": source.get("assignment_progress_source") or "workbook_value",
            "new_assignment_count": new_count,
            "current_assignment_progress": int(current) if current.is_integer() else current,
            "uncapped_assignment_progress": int(uncapped) if uncapped.is_integer() else uncapped,
            "progress_percent": round(100 * current / total, 1),
            "remaining_assignment_count": max(0, int(total - current) if (total - current).is_integer() else total - current),
            "last_increment_at": max(units[identity].values(), default=""),
            "is_capped": uncapped > total,
        })
    students.sort(key=lambda item: (item["school_name"], item["student_name"]))
    total_target = sum(float(row["video_total"]) for row in students)
    total_current = sum(float(row["current_assignment_progress"]) for row in students)
    return {
        "students": students,
        "summary": {
            "people": len(students),
            "target": int(total_target) if total_target.is_integer() else total_target,
            "baseline": sum(float(row["baseline_assignment_progress"]) for row in students),
            "new": sum(row["new_assignment_count"] for row in students),
            "current": int(total_current) if total_current.is_integer() else total_current,
            "remaining": sum(float(row["remaining_assignment_count"]) for row in students),
            "progress_percent": round(100 * total_current / total_target, 1) if total_target else 0.0,
        },
        "cutoff_at": cutoff.isoformat(timespec="seconds"),
        "source_file": baseline.get("source_file") or "",
        "source_sha256": baseline.get("source_sha256") or "",
    }
