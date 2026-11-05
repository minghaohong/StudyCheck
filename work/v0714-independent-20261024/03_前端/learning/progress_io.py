from __future__ import annotations

import json
import os
import re
import shutil
import threading
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any

from storage.file_lock import exclusive_file_lock


_PROGRESS_SAVE_LOCK = threading.RLock()
_COMPLETION_STATE_UPDATED_AT_KEY = "completion_state_updated_at"
_HOMEWORK_STATE_UPDATED_AT_KEY = "homework_state_updated_at"
_HOMEWORK_STATE_KEYS = (
    "homework_status",
    "homework_updated_at",
    _HOMEWORK_STATE_UPDATED_AT_KEY,
    "homework_files",
    "homework_attachment_count",
)
_SELF_CHECK_STATE_KEYS = (
    "self_check_status",
    "self_check_updated_at",
    "self_check_submission_id",
    "self_check_content_sha256",
)
_CLEANUP_STATE_KEYS = (
    "active",
    "completed",
    "completed_at",
    "completion_state_updated_at",
    "files",
    "asset_files",
    "watch_sessions",
    "watch_summary",
    "homework_status",
    "homework_updated_at",
    "homework_state_updated_at",
    "homework_files",
    "homework_attachment_count",
    "submission_status",
    "local_data_cleaned",
    "local_data_cleaned_at",
    "task_dir",
)
_WATCH_NUMERIC_KEYS = (
    "duration_seconds",
    "watched_seconds",
    "max_position_seconds",
)


def empty_progress() -> dict[str, Any]:
    return {"courses": {}}


def _load_progress_unlocked(progress_path: Path) -> dict[str, Any]:
    backup_path = progress_path.with_name(f"{progress_path.name}.bak")
    if not progress_path.exists():
        text = ""
    else:
        try:
            text = progress_path.read_text(encoding="utf-8-sig")
        except OSError:
            text = ""
    try:
        raw = json.loads(text)
        if isinstance(raw, dict) and isinstance(raw.get("courses"), dict):
            return raw
    except Exception:
        pass
    repaired = repair_legacy_json_text(text)
    if repaired != text:
        try:
            raw = json.loads(repaired)
            if isinstance(raw, dict) and isinstance(raw.get("courses"), dict):
                save_progress(progress_path, raw)
                return raw
        except Exception:
            pass
    if backup_path.exists():
        try:
            raw = json.loads(backup_path.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict) and isinstance(raw.get("courses"), dict):
                if text:
                    damaged_path = progress_path.with_name(f"{progress_path.name}.damaged")
                    if not damaged_path.exists():
                        shutil.copy2(progress_path, damaged_path)
                shutil.copy2(backup_path, progress_path)
                return raw
        except (OSError, ValueError):
            pass
    return empty_progress()


def load_progress(progress_path: Path) -> dict[str, Any]:
    with _PROGRESS_SAVE_LOCK:
        return _load_progress_unlocked(progress_path)


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
        if number != number or number in (float("inf"), float("-inf")):
            return default
        return max(default, number)
    except Exception:
        return default


def _completion_state_time(item: dict[str, Any]) -> str:
    return str(item.get(_COMPLETION_STATE_UPDATED_AT_KEY) or item.get("completed_at") or "")


def _copy_completion_state(source: dict[str, Any], target: dict[str, Any]) -> None:
    target["completed"] = bool(source.get("completed"))
    target["completed_at"] = str(source.get("completed_at") or "")
    state_time = str(source.get(_COMPLETION_STATE_UPDATED_AT_KEY) or source.get("completed_at") or "")
    if state_time:
        target[_COMPLETION_STATE_UPDATED_AT_KEY] = state_time
    else:
        target.pop(_COMPLETION_STATE_UPDATED_AT_KEY, None)


def _merge_completion_state(current_item: dict[str, Any], outgoing_item: dict[str, Any], preserve_completed: bool) -> None:
    if not preserve_completed:
        return
    current_time = _completion_state_time(current_item)
    outgoing_time = _completion_state_time(outgoing_item)
    current_completed = bool(current_item.get("completed"))
    outgoing_completed = bool(outgoing_item.get("completed"))
    current_has_state_time = bool(current_item.get(_COMPLETION_STATE_UPDATED_AT_KEY))

    if current_time and (not outgoing_time or current_time > outgoing_time):
        _copy_completion_state(current_item, outgoing_item)
        return
    if current_time == outgoing_time:
        if current_completed and not outgoing_completed:
            _copy_completion_state(current_item, outgoing_item)
        elif current_has_state_time and not current_completed and outgoing_completed:
            _copy_completion_state(current_item, outgoing_item)


def _merge_watch_session(current_session: dict[str, Any], outgoing_session: dict[str, Any]) -> None:
    current_updated_at = str(current_session.get("updated_at") or "")
    outgoing_updated_at = str(outgoing_session.get("updated_at") or "")
    for key in _WATCH_NUMERIC_KEYS:
        current_value = _safe_float(current_session.get(key))
        if current_value > _safe_float(outgoing_session.get(key)):
            outgoing_session[key] = round(current_value, 2)
    if current_updated_at > outgoing_updated_at:
        for key in ("last_position_seconds", "updated_at", "last_event", "completed_at"):
            if key in current_session:
                outgoing_session[key] = current_session.get(key)
    if current_session.get("started_at") and (
        not outgoing_session.get("started_at") or str(current_session.get("started_at")) < str(outgoing_session.get("started_at"))
    ):
        outgoing_session["started_at"] = current_session.get("started_at")
    if current_session.get("session_id") and not outgoing_session.get("session_id"):
        outgoing_session["session_id"] = current_session.get("session_id")


def _compute_watch_summary(item: dict[str, Any]) -> dict[str, Any]:
    sessions = item.get("watch_sessions", {})
    if not isinstance(sessions, dict):
        sessions = {}
    session_values = [session for session in sessions.values() if isinstance(session, dict)]
    duration = max((_safe_float(session.get("duration_seconds")) for session in session_values), default=0.0)
    effective_seconds = sum(_safe_float(session.get("watched_seconds")) for session in session_values)
    max_position = max((_safe_float(session.get("max_position_seconds")) for session in session_values), default=0.0)
    last_position = max((_safe_float(session.get("last_position_seconds")) for session in session_values), default=0.0)
    max_position_ratio = max_position / duration if duration > 0 else 0.0
    effective_ratio = effective_seconds / duration if duration > 0 else 0.0
    return {
        "session_count": len(session_values),
        "duration_seconds": round(duration, 2),
        "effective_watch_seconds": round(effective_seconds, 2),
        "effective_watch_ratio": round(min(effective_ratio, 1.0), 4),
        "max_position_seconds": round(max_position, 2),
        "max_position_ratio": round(min(max_position_ratio, 1.0), 4),
        "last_position_seconds": round(last_position, 2),
        "last_event_at": max((str(session.get("updated_at") or "") for session in session_values), default=""),
    }


def _merge_watch_state(current_item: dict[str, Any], outgoing_item: dict[str, Any]) -> None:
    current_sessions = current_item.get("watch_sessions") if isinstance(current_item.get("watch_sessions"), dict) else {}
    outgoing_sessions = outgoing_item.get("watch_sessions") if isinstance(outgoing_item.get("watch_sessions"), dict) else {}
    if isinstance(current_sessions, dict) and isinstance(outgoing_sessions, dict):
        for session_id, current_session in current_sessions.items():
            if not isinstance(current_session, dict):
                continue
            outgoing_session = outgoing_sessions.get(session_id)
            if not isinstance(outgoing_session, dict):
                outgoing_sessions[session_id] = dict(current_session)
                continue
            _merge_watch_session(current_session, outgoing_session)
        if outgoing_sessions:
            outgoing_item["watch_sessions"] = outgoing_sessions
            outgoing_item["watch_summary"] = _compute_watch_summary(outgoing_item)
            return

    current_summary = current_item.get("watch_summary")
    outgoing_summary = outgoing_item.get("watch_summary")
    if not isinstance(current_summary, dict):
        return
    if not isinstance(outgoing_summary, dict) or str(current_summary.get("last_event_at") or "") > str(
        outgoing_summary.get("last_event_at") or ""
    ):
        outgoing_item["watch_summary"] = current_summary


def _merge_self_check_state(current_item: dict[str, Any], outgoing_item: dict[str, Any]) -> None:
    """逐卡自查状态有自己的时间轴，不能被其它字段的新时间顺手覆盖。"""
    current_time = str(current_item.get("self_check_updated_at") or "")
    outgoing_time = str(outgoing_item.get("self_check_updated_at") or "")
    if not current_time or current_time <= outgoing_time:
        return
    for key in _SELF_CHECK_STATE_KEYS:
        if key in current_item:
            outgoing_item[key] = current_item.get(key)


def _merge_homework_state(current_item: dict[str, Any], outgoing_item: dict[str, Any]) -> None:
    current_time = str(current_item.get(_HOMEWORK_STATE_UPDATED_AT_KEY) or current_item.get("homework_updated_at") or "")
    outgoing_time = str(outgoing_item.get(_HOMEWORK_STATE_UPDATED_AT_KEY) or outgoing_item.get("homework_updated_at") or "")
    if not current_time or current_time <= outgoing_time:
        return
    for key in _HOMEWORK_STATE_KEYS:
        if key in current_item:
            outgoing_item[key] = current_item.get(key)


def _merge_cleanup_state(current_item: dict[str, Any], outgoing_item: dict[str, Any]) -> bool:
    current_cleaned = current_item.get("local_data_cleaned") is True
    outgoing_cleaned = outgoing_item.get("local_data_cleaned") is True
    current_pending = current_item.get("local_data_cleanup_pending") is True
    outgoing_pending = outgoing_item.get("local_data_cleanup_pending") is True

    if outgoing_cleaned:
        return True
    if current_cleaned:
        for key in _CLEANUP_STATE_KEYS:
            if key in current_item:
                outgoing_item[key] = deepcopy(current_item[key])
            else:
                outgoing_item.pop(key, None)
        for key in ("local_data_cleanup_pending", "local_data_cleanup_requested_at", "local_data_cleanup_error", "saved_homework_files"):
            outgoing_item.pop(key, None)
        return True
    if current_pending and not outgoing_pending:
        outgoing_item["active"] = False
        outgoing_item["submission_status"] = str(current_item.get("submission_status") or "submitted")
        outgoing_item["local_data_cleanup_pending"] = True
        for key in ("local_data_cleanup_requested_at", "local_data_cleanup_error"):
            if key in current_item:
                outgoing_item[key] = deepcopy(current_item[key])
        return True
    if outgoing_pending:
        outgoing_item["active"] = False
        return True
    return False


def _merge_current_item_state(
    progress_path: Path, progress: dict[str, Any], *, preserve_completed: bool,
    prefer_existing_course_on_content_conflict: bool = False,
) -> None:
    if not progress_path.exists():
        return
    try:
        current = json.loads(progress_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return
    current_courses = current.get("courses") if isinstance(current, dict) and isinstance(current.get("courses"), dict) else {}
    outgoing_courses = progress.get("courses") if isinstance(progress.get("courses"), dict) else {}
    if not isinstance(current_courses, dict) or not isinstance(outgoing_courses, dict):
        return
    for course_key, current_course in current_courses.items():
        if not isinstance(current_course, dict):
            continue
        outgoing_course = outgoing_courses.get(course_key)
        if not isinstance(outgoing_course, dict):
            outgoing_courses[course_key] = deepcopy(current_course)
            continue
        current_content = str(current_course.get("content_key") or "")
        outgoing_content = str(outgoing_course.get("content_key") or "")
        if current_content and outgoing_content and current_content != outgoing_content:
            # 同一路径的 MD 换了正文：旧进度已在归档键保存，不能按旧 key
            # 把旧答案、完成状态或下载目录重新并进新版课程。
            if prefer_existing_course_on_content_conflict:
                # 云端同步的入参可能仍是旧版正文。保留本机正在使用的版本，
                # 将云端另一版另存，避免同步一下就退回 Day 1。
                archive_key = f"{course_key}__remote__{outgoing_content.rsplit('_', 1)[-1]}"
                existing_archive = current_courses.get(archive_key) or outgoing_courses.get(archive_key)
                if not isinstance(existing_archive, dict) or str(existing_archive.get("content_key") or "") != outgoing_content:
                    archived = deepcopy(outgoing_course)
                    archived["archived_at"] = datetime.now().isoformat()
                    outgoing_courses[archive_key] = archived
                else:
                    outgoing_courses[archive_key] = deepcopy(existing_archive)
                outgoing_courses[course_key] = deepcopy(current_course)
            continue
        # 云端快照为控体积不带本机字段（task_dir / files / task_config）。
        # 直接拿它覆盖本地课程，会把「视频在哪」整段抹掉——换个设备同步一次就找不到文件。
        # 这里按「本地有、云端没有」补齐，updated_at 取较新者。
        merged_course = deepcopy(outgoing_course)
        for key, value in current_course.items():
            if key == "items":
                continue
            if key == "updated_at":
                merged_course[key] = max(str(outgoing_course.get(key) or ""), str(value or ""))
                continue
            merged_course.setdefault(key, deepcopy(value))
        outgoing_course = merged_course
        outgoing_courses[course_key] = merged_course
        current_items = current_course.get("items") if isinstance(current_course.get("items"), dict) else {}
        outgoing_items = outgoing_course.get("items") if isinstance(outgoing_course.get("items"), dict) else {}
        if not isinstance(current_items, dict):
            continue
        if not isinstance(outgoing_items, dict):
            outgoing_items = {}
            outgoing_course["items"] = outgoing_items
        for video_id, current_item in current_items.items():
            if not isinstance(current_item, dict):
                continue
            outgoing_item = outgoing_items.get(video_id)
            if not isinstance(outgoing_item, dict):
                outgoing_items[video_id] = deepcopy(current_item)
                continue
            if _merge_cleanup_state(current_item, outgoing_item):
                continue
            _merge_completion_state(current_item, outgoing_item, preserve_completed)
            _merge_watch_state(current_item, outgoing_item)
            _merge_homework_state(current_item, outgoing_item)
            _merge_self_check_state(current_item, outgoing_item)


def _write_progress_atomic(progress_path: Path, progress: dict[str, Any]) -> None:
    tmp_path = progress_path.with_name(f"{progress_path.name}.{threading.get_ident()}.tmp")
    backup_path = progress_path.with_name(f"{progress_path.name}.bak")
    try:
        with tmp_path.open("w", encoding="utf-8") as stream:
            json.dump(progress, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        if progress_path.exists():
            try:
                old = json.loads(progress_path.read_text(encoding="utf-8-sig"))
                if isinstance(old, dict) and isinstance(old.get("courses"), dict):
                    shutil.copy2(progress_path, backup_path)
            except (OSError, ValueError):
                pass
        tmp_path.replace(progress_path)
    finally:
        tmp_path.unlink(missing_ok=True)


def save_progress(
    progress_path: Path, progress: dict[str, Any], *, preserve_completed: bool = True,
    prefer_existing_course_on_content_conflict: bool = False,
) -> None:
    with _PROGRESS_SAVE_LOCK:
        progress_path.parent.mkdir(parents=True, exist_ok=True)
        # 线程锁挡不住「开了两个窗口」：再上一层跨进程文件锁，
        # 否则两个进程各自读到旧内容、各自写回，后写的把前一个的卡覆盖掉。
        with exclusive_file_lock(progress_path):
            _merge_current_item_state(
                progress_path, progress, preserve_completed=preserve_completed,
                prefer_existing_course_on_content_conflict=prefer_existing_course_on_content_conflict,
            )
            _write_progress_atomic(progress_path, progress)


def mark_items_self_check_state(
    progress_path: Path,
    course_key: str,
    video_ids: list[str],
    *,
    status: str,
    submission_id: str = "",
    checked_at: str = "",
    content_hashes: dict[str, str] | None = None,
) -> list[str]:
    """把逐卡自查状态写进学习进度，让它跟着云档案同步给教师端。

    自查结果原先只落在 ``DATA_DIR/self_check_state/<key>.json``，那份文件不进
    云快照，教师端无论怎么刷新都看不到「已自查」。这里在进度卡上另记一份显式
    字段：界面读得快，云端合并也有独立时间轴可比较。

    只更新点名的卡；显式传空列表一条都不改。
    """
    wanted = [str(value).strip() for value in (video_ids or []) if str(value).strip()]
    if not wanted or not str(course_key or "").strip():
        return []
    stamp = str(checked_at or "").strip() or datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")
    with _PROGRESS_SAVE_LOCK:
        progress = load_progress(progress_path)
        courses = progress.get("courses") if isinstance(progress.get("courses"), dict) else {}
        course = courses.get(course_key) if isinstance(courses, dict) else None
        if not isinstance(course, dict):
            return []
        items = course.get("items")
        if not isinstance(items, dict):
            return []
        updated: list[str] = []
        for video_id in wanted:
            item = items.get(video_id)
            if not isinstance(item, dict):
                continue
            item["self_check_status"] = str(status or "unchecked")
            item["self_check_updated_at"] = stamp
            if submission_id:
                item["self_check_submission_id"] = str(submission_id)
            # 指纹一起带上：换台电脑没有本地 self_check_state/*.json 时，
            # 仍然能靠它判断「通过之后有没有再改过」，不用只靠时间戳猜。
            fingerprint = str((content_hashes or {}).get(video_id) or "").strip()
            if fingerprint:
                item["self_check_content_sha256"] = fingerprint
            updated.append(video_id)
        if not updated:
            return []
        save_progress(progress_path, progress)
    return updated


def repair_legacy_bad_backslashes(text: str) -> str:
    """Repair old JSON files that contain Windows paths with unescaped backslashes."""
    return re.sub(r"(?<!\\)\\(?![\\\"/bfnrtu])", r"\\\\", text)


def repair_legacy_unclosed_string_lines(text: str) -> str:
    """Repair old progress lines where mojibake left a JSON string unclosed before a comma."""
    repaired_lines: list[str] = []
    for line in text.splitlines():
        stripped = line.rstrip()
        if not stripped:
            repaired_lines.append(line)
            continue
        quote_count = 0
        escaped = False
        for char in stripped:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quote_count += 1
        if quote_count % 2 == 1 and re.match(r'^\s*"', stripped):
            suffix = ""
            body = stripped
            if body.endswith(","):
                body = body[:-1].rstrip()
                suffix = ","
            repaired_lines.append(body + '"' + suffix)
        else:
            repaired_lines.append(line)
    return "\n".join(repaired_lines)


def repair_legacy_json_text(text: str) -> str:
    return repair_legacy_bad_backslashes(repair_legacy_unclosed_string_lines(text))
