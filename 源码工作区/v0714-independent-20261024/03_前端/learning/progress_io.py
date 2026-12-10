from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any

from storage import path_context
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
# 低监管（官方页面计时）证据：只存在会话上，汇总时聚合。合并时如果新会话里没有
# 这几个键，必须从旧会话补回来，否则一次保存就把证据抹掉了。
_WATCH_SUPERVISION_KEYS = (
    "supervision_mode",
    "low_supervision_seconds",
    "low_supervision_required_seconds",
    "low_supervision_eligible",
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
    for key in _WATCH_SUPERVISION_KEYS:
        if key in current_session and key not in outgoing_session:
            outgoing_session[key] = current_session.get(key)


def _declared_duration_for(item: dict[str, Any], declared_seconds: float = 0.0) -> float:
    """这条视频「真的多长」：优先显式传入，其次 item 里 md 声明的片长。"""
    declared = _safe_float(declared_seconds)
    if declared > 0:
        return declared
    return _safe_float(item.get("video_duration_seconds"))


def compute_watch_summary(item: dict[str, Any], *, declared_seconds: float = 0.0) -> dict[str, Any]:
    """观看汇总的**唯一实现**。

    ``learning.progress_store._compute_watch_summary`` 只是这里的别名。原先两处
    各写一份，``progress_io`` 那份少了 ``supervision_mode`` /
    ``low_supervision_*``，而 ``save_progress`` 的合并走的正是这一份——低监管
    （官方页面计时）证据保存一次就被整段抹掉，学生在报告里从「58% 未达标」
    变成「没有完整观看记录」。

    分母必须是「视频真的多长」
    --------------------------
    ``duration_seconds`` 取的是 ``watch_sessions`` 里的**最大值**。历史数据里
    播放器拿不到真实时长时会回退 1200 秒兜底门槛并写进 session，于是：

    * 41 秒的短片，分母记成 1200 → 有效观看 41 秒 → 比例 3.4%；
    * 每存一次盘都取 max，脏值再也降不下来，「看完了却永远未达标」。

    这里按 md 声明片长做一次**单向**校正：只有「落库分母明显大于声明片长」时才改用
    声明值。单向的意义是不会把分母改大，因此永远不会把「已经达标」变成「未达标」，
    只会把被 1200 撑坏的比例还原。声明值本身也可能是 1200 脏值，所以反向不动。
    """
    sessions = item.get("watch_sessions", {})
    if not isinstance(sessions, dict):
        sessions = {}
    session_values = [session for session in sessions.values() if isinstance(session, dict)]
    duration = max((_safe_float(session.get("duration_seconds")) for session in session_values), default=0.0)
    declared = _declared_duration_for(item, declared_seconds)
    if declared > 0 and duration > 0 and duration - declared > max(declared * 0.05, 30.0):
        duration = declared
    effective_seconds = sum(_safe_float(session.get("watched_seconds")) for session in session_values)
    if duration > 0:
        # 汇总层是「覆盖度」指标：41 秒的片子累计播 701 秒没有任何信息量，但播放页
        # 会把它渲染成「累计有效播放 701 秒」（playback_page.initial_watched_seconds）。
        # 原始值仍留在 watch_sessions[].watched_seconds，回看语义不丢。
        effective_seconds = min(effective_seconds, duration)
    max_position = max((_safe_float(session.get("max_position_seconds")) for session in session_values), default=0.0)
    last_position = max((_safe_float(session.get("last_position_seconds")) for session in session_values), default=0.0)
    max_position_ratio = max_position / duration if duration > 0 else 0.0
    effective_ratio = effective_seconds / duration if duration > 0 else 0.0
    low_sessions = [session for session in session_values if session.get("supervision_mode") == "official_page_low"]
    low_effective = max((_safe_float(session.get("low_supervision_seconds")) for session in low_sessions), default=0.0)
    low_required = max(
        (_safe_float(session.get("low_supervision_required_seconds")) for session in low_sessions), default=0.0
    )
    low_eligible = any(bool(session.get("low_supervision_eligible")) for session in low_sessions)
    return {
        "session_count": len(session_values),
        "duration_seconds": round(duration, 2),
        "effective_watch_seconds": round(effective_seconds, 2),
        "effective_watch_ratio": round(min(effective_ratio, 1.0), 4),
        "max_position_seconds": round(max_position, 2),
        "max_position_ratio": round(min(max_position_ratio, 1.0), 4),
        "last_position_seconds": round(last_position, 2),
        "last_event_at": max((str(session.get("updated_at") or "") for session in session_values), default=""),
        "supervision_mode": "official_page_low" if low_sessions else "standard",
        "low_supervision_seconds": round(low_effective, 2),
        "low_supervision_required_seconds": round(low_required, 2),
        "low_supervision_eligible": low_eligible and low_required > 0 and low_effective >= low_required,
    }


def _compute_watch_summary(item: dict[str, Any]) -> dict[str, Any]:
    """兼容旧调用名；新代码请用 :func:`compute_watch_summary`。"""
    return compute_watch_summary(item)


def _keep_supervision_evidence(current_summary: Any, summary: dict[str, Any]) -> dict[str, Any]:
    """重算出来的汇总不能把已有的低监管证据降级。

    会话里没带 ``supervision_mode``（云端精简快照会丢）时，重算结果会变回
    ``standard``；但旧汇总里已经记着「官方页面计时达标」，这时以旧证据为准。
    """
    if not isinstance(current_summary, dict) or current_summary.get("supervision_mode") != "official_page_low":
        return summary
    required = max(
        _safe_float(current_summary.get("low_supervision_required_seconds")),
        _safe_float(summary.get("low_supervision_required_seconds")),
    )
    effective = max(
        _safe_float(current_summary.get("low_supervision_seconds")),
        _safe_float(summary.get("low_supervision_seconds")),
    )
    summary["supervision_mode"] = "official_page_low"
    summary["low_supervision_seconds"] = round(effective, 2)
    summary["low_supervision_required_seconds"] = round(required, 2)
    summary["low_supervision_eligible"] = (
        bool(summary.get("low_supervision_eligible"))
        or (bool(current_summary.get("low_supervision_eligible")) and required > 0 and effective >= required)
    )
    return summary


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
            outgoing_item["watch_summary"] = _keep_supervision_evidence(
                current_item.get("watch_summary"),
                compute_watch_summary(outgoing_item),
            )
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


def _merge_duration_state(current_item: dict[str, Any], outgoing_item: dict[str, Any]) -> None:
    """片长防清零：出方向为 0（或缺失）而磁盘有正数时，保磁盘值。

    2026-11-21 体检验证（v0.12.1 收尾④-②）：一份修复前的旧进度副本调
    ``save_progress`` 存一次，就把磁盘上 281 张卡的片长从 284 清回 3——
    旧副本里 ``video_duration_seconds`` 全是 0，直接覆盖了磁盘值。
    其它状态（完成/观看/作业/自查/清理）都有合并保护，唯独片长没有。

    只防「0 覆盖正数」：出方向已有正数时以出方向为准（可能是新探到的值），
    绝不拿磁盘值无条件覆盖；出方向缺失按 0 计，同样保磁盘值。
    """
    if _safe_float(outgoing_item.get("video_duration_seconds")) > 0:
        return
    if _safe_float(current_item.get("video_duration_seconds")) <= 0:
        return
    outgoing_item["video_duration_seconds"] = current_item.get("video_duration_seconds")


# 与 services.video_service.MIN_MEDIA_BYTES 同值（32 KB）：下载被打断会留下
# 0 字节空壳或几 KB 半截文件，旧判据只看“存在”会把它们当成已下载，永远
# 不重下、点开黑屏（2026-11-20 刘家志/廖奕桢现场）。这里不直接 import
# video_service：它经 progress_store 反向依赖本模块，顶层 import 会成环。
_MIN_PLAYABLE_MEDIA_BYTES = 32 * 1024
# 与 learning.file_locator.VIDEO_EXTENSIONS 同值（同上，不直接 import：file_locator
# 经 progress_store 反向依赖本模块）。
_VIDEO_EXTENSIONS = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".flv", ".ts"}


def _existing_local_file(raw_path: Any) -> bool:
    """本地定位字段指向的文件是否真实存在且能用。

    视频文件沿用 video_service.is_non_empty_media_file 的口径：只存在不够，
    还得 ≥32 KB，否则 0 字节空壳/几 KB 半截文件会被当成已下载复活——自查修
    复（learning/self_repair.unplayable_media）刚清掉的坏登记，转头就被合
    并补回来（2026-12-10 回归）。非视频文件只看存在。
    """
    try:
        path = path_context.normalize_runtime_path(str(raw_path))
    except (OSError, RuntimeError, ValueError):
        return False
    try:
        if not path.is_file():
            return False
        if path.suffix.lower() in _VIDEO_EXTENSIONS:
            return path.stat().st_size >= _MIN_PLAYABLE_MEDIA_BYTES
        return True
    except OSError:
        return False


def _merge_local_locator_state(current_item: dict[str, Any], outgoing_item: dict[str, Any]) -> None:
    """本地定位防抹除：出方向缺失时，从磁盘补回已验证的 files/task_dir。

    2026-12-10 樊浩轩报告（v0.12.1）：云端快照为控体积不带本机字段
    （task_dir / files / task_config），课程级合并只补了课程字段，卡级
    合并没有补——云端形态保存一次，就把磁盘上已有的 files/task_dir 抹掉，
    课程页随后对已下载视频显示“先下载这条”。

    只补出方向缺失/为空的字段，不动出方向已有的值；只补磁盘上真实存在
    且能用的文件/目录，不复活已删的陈旧路径，也不复活 0 字节空壳/几 KB
    半截视频（见 _existing_local_file）。已清理的卡由清理分支提前跳过，
    不会走到这里，所以不会把用户已清理的任务恢复回来。
    """
    for key in ("files", "asset_files"):
        if outgoing_item.get(key):
            continue
        current_value = current_item.get(key)
        if not isinstance(current_value, list):
            continue
        kept = [entry for entry in current_value if _existing_local_file(entry)]
        if kept:
            outgoing_item[key] = kept
    if str(outgoing_item.get("task_dir") or "").strip():
        return
    current_dir = str(current_item.get("task_dir") or "").strip()
    if not current_dir:
        return
    try:
        if path_context.normalize_runtime_path(current_dir).is_dir():
            outgoing_item["task_dir"] = current_item.get("task_dir")
    except (OSError, RuntimeError, ValueError):
        return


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
            # 片长防清零必须在清理分支之前：清理分支一旦命中就 continue，
            # 其它合并都不会跑，片长保护也不能被它绕过去。
            _merge_duration_state(current_item, outgoing_item)
            if _merge_cleanup_state(current_item, outgoing_item):
                continue
            # 本地定位防抹除必须在清理分支之后：已清理/待清理的卡不恢复定位。
            _merge_local_locator_state(current_item, outgoing_item)
            _merge_completion_state(current_item, outgoing_item, preserve_completed)
            _merge_watch_state(current_item, outgoing_item)
            _merge_homework_state(current_item, outgoing_item)
            _merge_self_check_state(current_item, outgoing_item)


# 全量备份至少间隔这么久。学生现场 24.2 MB 的进度文件，每次保存都 copy2 一份
# .bak 等于每 10 秒多写 24 MB；而备份的意义是「防止最后一次写坏」，不需要每 10 秒一个。
_PROGRESS_BAK_MIN_INTERVAL_SECONDS = 600


def _progress_backup_is_stale(backup_path: Path) -> bool:
    try:
        return time.time() - backup_path.stat().st_mtime >= _PROGRESS_BAK_MIN_INTERVAL_SECONDS
    except OSError:
        return True


# Windows 下 os.replace（MoveFileEx）对目标文件被其它进程短暂占用时报 WinError 5
# （杀毒实时扫描、索引、另一进程的读句柄刚打开还没关）。该占用通常几十毫秒就消失，
# 直接抛错会让一次保存失败、联调里偶发 1 败；有界重试即可，耗尽后原样抛出，不掩盖
# 真正的权限问题。
_REPLACE_WINERROR5_MAX_ATTEMPTS = 10
_REPLACE_WINERROR5_BASE_DELAY_SECONDS = 0.01
_REPLACE_WINERROR5_MAX_DELAY_SECONDS = 0.1


def _replace_with_winerror5_retry(tmp_path: Path, progress_path: Path) -> None:
    """把临时文件 replace 到正式位置，WinError 5 时有界重试。"""
    delay = _REPLACE_WINERROR5_BASE_DELAY_SECONDS
    last_error: PermissionError | None = None
    for attempt in range(_REPLACE_WINERROR5_MAX_ATTEMPTS):
        try:
            tmp_path.replace(progress_path)
            return
        except PermissionError as exc:
            # 只对“拒绝访问”重试；其它 PermissionError（如 winerror 不是 5）
            # 不是瞬时占用，直接抛出。
            if os.name == "nt" and getattr(exc, "winerror", None) not in (None, 5):
                raise
            last_error = exc
            if attempt + 1 >= _REPLACE_WINERROR5_MAX_ATTEMPTS:
                break
            time.sleep(delay)
            delay = min(delay * 2, _REPLACE_WINERROR5_MAX_DELAY_SECONDS)
    assert last_error is not None  # 循环至少跑一次，必有 last_error
    raise last_error


def _write_progress_atomic(progress_path: Path, progress: dict[str, Any]) -> None:
    text = json.dumps(progress, ensure_ascii=False, indent=2)
    # 内容没变就什么都不做。观看上报每 10 秒一次，而全量写盘（dump + fsync + 备份）
    # 在 24 MB 的进度上是 0.85~1.35 秒——每次都重写就是「视频一卡一卡」「按暂停要按
    # 好几次」的直接放大器。读一遍比对约 30 毫秒，比盲写便宜一个数量级。
    try:
        if progress_path.is_file() and progress_path.read_text(encoding="utf-8-sig") == text:
            return
    except (OSError, UnicodeError):
        pass
    tmp_path = progress_path.with_name(f"{progress_path.name}.{threading.get_ident()}.tmp")
    backup_path = progress_path.with_name(f"{progress_path.name}.bak")
    try:
        with tmp_path.open("w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        if progress_path.exists() and _progress_backup_is_stale(backup_path):
            try:
                old = json.loads(progress_path.read_text(encoding="utf-8-sig"))
                if isinstance(old, dict) and isinstance(old.get("courses"), dict):
                    shutil.copy2(progress_path, backup_path)
            except (OSError, ValueError):
                pass
        _replace_with_winerror5_retry(tmp_path, progress_path)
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
