from __future__ import annotations

import copy
import json
import shutil
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from learning import course_adoption, homework_field_scope, homework_store, progress_io, task_requirements
from services import user_messages
from storage import path_context, runtime_utils, submission_store


LEARNING_PROGRESS_PATH = path_context.DATA_DIR / "learning_progress.json"
LEARNING_TASK_CONFIG_DIR = path_context.LEARNING_TASK_CONFIG_DIR
LEARNING_TASK_CONFIG_NAME = "task_config.json"
LEARNING_TASK_CONFIG_SOURCE_POLICY = "md-codex-explicit-v3"
DEFAULT_HOMEWORK_FIELDS = (
    ("learning_summary", "本视频核心内容"),
    ("key_steps", "关键步骤/方法"),
    ("practice_result", "本人练习/复现结果"),
    ("reflection", "收获与问题"),
    ("unclear_questions", "仍不理解的问题"),
    ("ai_usage", "AI 使用记录"),
)
ATTACHMENTS_DIR_NAME = "attachments"
ATTACHMENT_MAX_BYTES = 20 * 1024 * 1024
WATCH_COMPLETE_EFFECTIVE_RATIO = 0.85
WATCH_COMPLETE_POSITION_RATIO = 0.90
COMPLETION_STATE_UPDATED_AT_KEY = "completion_state_updated_at"
HOMEWORK_STATE_UPDATED_AT_KEY = "homework_state_updated_at"
HOMEWORK_STATE_KEYS = (
    "homework_status",
    "homework_updated_at",
    HOMEWORK_STATE_UPDATED_AT_KEY,
    "homework_files",
    "homework_attachment_count",
)
_TASK_JSON_SAVE_LOCK = threading.RLock()
# 观看上报的全量落盘节流（见 _should_persist_watch_now）
WATCH_PERSIST_INTERVAL_SECONDS = 30.0
_WATCH_PERSIST_LOCK = threading.Lock()
_WATCH_PERSIST_AT: dict[str, float] = {}
ATTACHMENT_ALLOWED_SUFFIXES = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".gif",
    ".bmp",
    ".pdf",
    ".doc",
    ".docx",
    ".ppt",
    ".pptx",
    ".xls",
    ".xlsx",
    ".csv",
    ".txt",
    ".md",
    ".zip",
    ".7z",
    ".rar",
}


def _task_config_path_for_markdown(markdown_path: Path) -> Path:
    markdown_path = markdown_path.resolve()
    return LEARNING_TASK_CONFIG_DIR / f"{runtime_utils.learning_course_key(markdown_path)}_{LEARNING_TASK_CONFIG_NAME}"


def _find_task_config_by_content(markdown_path: Path, expected_content_key: str) -> Path | None:
    """裸键文件名对不上时，按正文摘要找回同一份 md 的历史解析缓存。

    task_config 文件名是「course_key + 固定后缀」，而 course_key 含 md 绝对路径哈希。
    学生把 md 从微信临时目录挪到桌面、或换台机器重新拷一份，路径一变就再也找不到
    自己那份缓存，界面直接报「缺少当前 md 对应的有效 task_config.json，请重新导入
    md」，等于逼着重新跑一遍 Codex 解析。正文没变就应当直接复用，这里按
    ``source_content_key`` 的末段 sha256[:12] 找。
    """
    if not expected_content_key:
        return None
    digest = str(expected_content_key).rsplit("_", 1)[-1]
    if len(digest) != 12:
        return None
    if not LEARNING_TASK_CONFIG_DIR.is_dir():
        return None
    try:
        candidates = sorted(LEARNING_TASK_CONFIG_DIR.glob(f"*_{LEARNING_TASK_CONFIG_NAME}"))
    except OSError:
        return None
    for candidate in candidates:
        try:
            raw = json.loads(candidate.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, UnicodeError):
            continue
        if not isinstance(raw, dict):
            continue
        if str(raw.get("source_policy") or "") != LEARNING_TASK_CONFIG_SOURCE_POLICY:
            continue
        if str(raw.get("generated_by") or "") == "local-md-parser":
            continue
        source_key = str(raw.get("source_content_key") or "")
        if source_key.rsplit("_", 1)[-1] != digest:
            continue
        _alias_task_config(candidate, markdown_path)
        return candidate
    return None


def _alias_task_config(source: Path, markdown_path: Path) -> None:
    """把找到的缓存复制一份成当前路径的规范文件名，下次直接命中，不再扫目录。"""
    target = _task_config_path_for_markdown(markdown_path)
    if target == source or target.exists():
        return
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    except OSError:
        pass


def _find_task_config_backup(markdown_path: Path, expected_content_key: str) -> Path | None:
    """规范文件丢失时，从最新的有效 ``.bak-*`` 备份恢复。

    故障模式（报告 §6.4）：重新导入/保存配置时旧配置先被备份为
    ``.bak-时间戳``，随后新配置未能成功落盘，规范文件丢失、播放页报错
    「缺少 task_config.json」。备份本身是有效的（JSON 合法、source_policy
    正确、正文摘要匹配），直接复制回规范文件名即可恢复，不用逼学生重新导入 md。
    """
    config_path = _task_config_path_for_markdown(markdown_path)
    parent = config_path.parent
    if not parent.is_dir():
        return None
    try:
        candidates = sorted(parent.glob(config_path.name + ".bak-*"), reverse=True)
    except OSError:
        return None
    for candidate in candidates:
        try:
            raw = json.loads(candidate.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, UnicodeError):
            continue
        if not isinstance(raw, dict):
            continue
        if raw.get("source_policy") != LEARNING_TASK_CONFIG_SOURCE_POLICY:
            continue
        if str(raw.get("generated_by") or "") == "local-md-parser":
            continue
        if not course_adoption.content_digest_matches(str(raw.get("source_content_key") or ""), expected_content_key):
            continue
        _alias_task_config(candidate, markdown_path)
        return config_path if config_path.exists() else candidate
    return None


def _load_task_config(markdown_path: Path) -> dict[str, Any]:
    markdown_path = markdown_path.resolve()
    if not markdown_path.is_file():
        # G1（P11）：第三个 choke point，与 runtime_context.load_task_config /
        # course_view.get_learning_course 同一口径。播放页经 homework_output_files、
        # homework_fields、homework_dir 走到这里时，记录里的路径可能仍指向旧机器/
        # 旧用户目录（如 D:\Users\牧馬\...），文件已不在该处；直接按原路径算
        # content_key 找不到配置。用共用口径 locate_markdown 归一化到真实文件；
        # 找不到时保持原路径，让调用方如实报「源文件缺失」。path_context 本来就是
        # 该模块的已有导入，无循环导入。文件存在时零行为变化。
        markdown_path = path_context.locate_markdown(markdown_path)
    expected_content_key = runtime_utils.learning_course_content_key(markdown_path, submission_store.file_sha256)
    config_path = _task_config_path_for_markdown(markdown_path)
    if not config_path.exists():
        # 路径换了但正文没换：先按内容找回落点，别逼学生重导 md。
        recovered = _find_task_config_by_content(markdown_path, expected_content_key)
        if recovered is None:
            # 内容找回也失败：再试 .bak-* 备份（新配置落盘失败的残留）。
            recovered = _find_task_config_backup(markdown_path, expected_content_key)
        if recovered is None:
            raise FileNotFoundError("缺少当前 md 对应的有效 task_config.json，请重新导入 md。")
        config_path = recovered
    raw = json.loads(config_path.read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict):
        raise RuntimeError("任务配置格式错误，请重新导入 md。")
    if raw.get("source_policy") != LEARNING_TASK_CONFIG_SOURCE_POLICY or str(raw.get("generated_by") or "") == "local-md-parser":
        raise RuntimeError("任务配置不是当前 Codex 解析结果，请重新导入 md。")
    # content_key 含文件名段，改名导入同一份正文时完整串不同、但末尾正文摘要相同。
    # 只比完整串会把「改了名的同一份 md」判成内容不符，逼学生重跑一遍 Codex。
    if not course_adoption.content_digest_matches(str(raw.get("source_content_key") or ""), expected_content_key):
        raise RuntimeError("任务配置缓存不是当前 md 内容，请重新导入 md。")
    return raw


def _course_item_from_progress(markdown_path: Path, video_id: str) -> dict[str, Any] | None:
    markdown_path = markdown_path.resolve()
    progress = load_progress()
    courses = progress.get("courses") if isinstance(progress.get("courses"), dict) else {}
    # 必须走 course_adoption.resolve_course_key：md 改名/换目录后裸键查不到，
    # 而首页是用认领后的键读的，两边一分叉就出现「列表有 121 张卡，一播放就说
    # 找不到当前视频记录」。解析口径统一由 course_adoption 提供。
    course_key = course_adoption.resolve_course_key(courses, markdown_path)
    course = courses.get(course_key) if isinstance(courses, dict) else None
    if not isinstance(course, dict):
        return None
    items = course.get("items") if isinstance(course.get("items"), dict) else {}
    item = items.get(video_id) if isinstance(items, dict) else None
    return item if isinstance(item, dict) else None


def _course_item_for_update(markdown_path: Path, video_id: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]] | None:
    markdown_path = markdown_path.resolve()
    progress = load_progress()
    courses = progress.get("courses") if isinstance(progress.get("courses"), dict) else {}
    course_key = course_adoption.resolve_course_key(courses, markdown_path)
    course = courses.get(course_key) if isinstance(courses, dict) else None
    if not isinstance(course, dict):
        return None
    items = course.get("items") if isinstance(course.get("items"), dict) else {}
    item = items.get(video_id) if isinstance(items, dict) else None
    if not isinstance(item, dict):
        return None
    return progress, course, item


def _course_item_for_update_or_repair(
    markdown_path: Path,
    video_id: str,
    repair_callback: Any | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]] | None:
    course_state = _course_item_for_update(markdown_path, video_id)
    if course_state is not None and _existing_task_dir(course_state[2]) is not None:
        return course_state
    if repair_callback is not None:
        try:
            repair_callback(markdown_path)
        except Exception:
            pass
    return _course_item_for_update(markdown_path, video_id)


def _empty_homework(fields: list[dict[str, str]]) -> dict[str, Any]:
    result = {str(field["key"]): "" for field in fields}
    result["attachments"] = {}
    return result


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
        if number != number or number in (float("inf"), float("-inf")):
            return default
        return max(default, number)
    except Exception:
        return default


def _compute_watch_summary(item: dict[str, Any]) -> dict[str, Any]:
    """观看汇总统一走 ``progress_io.compute_watch_summary``（唯一实现）。

    这里原来另抄了一份：两份一旦分叉，``save_progress`` 合并时用
    ``progress_io`` 的那份覆盖，``supervision_mode`` / ``low_supervision_*``
    会被抹平，低监管证据保存一次就丢。别名保留旧名字，避免改几十处调用点。
    """
    return progress_io.compute_watch_summary(item)


def _watch_summary_meets_completion_threshold(summary: dict[str, Any]) -> bool:
    return (
        float(summary.get("duration_seconds") or 0) > 0
        and float(summary.get("effective_watch_ratio") or 0) >= WATCH_COMPLETE_EFFECTIVE_RATIO
        and float(summary.get("max_position_ratio") or 0) >= WATCH_COMPLETE_POSITION_RATIO
    )


def _watch_evidence_meets_completion_threshold(
    item: dict[str, Any],
    summary: dict[str, Any] | None = None,
) -> bool:
    """Check media evidence or an explicitly authoritative official-page timer."""
    if not isinstance(summary, dict):
        summary = item.get("watch_summary")
    if isinstance(summary, dict) and _watch_summary_meets_completion_threshold(summary):
        return True
    sessions = item.get("watch_sessions")
    if not isinstance(sessions, dict):
        return False
    return any(
        isinstance(session, dict)
        and session.get("supervision_mode") == "official_page_low"
        and session.get("authoritative_timer") is True
        and session.get("low_supervision_eligible") is True
        and _safe_float(session.get("low_supervision_required_seconds")) > 0
        and _safe_float(session.get("low_supervision_seconds")) >= _safe_float(session.get("low_supervision_required_seconds"))
        for session in sessions.values()
    )


def _completion_state_time() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")


def _item_completion_state_time(item: dict[str, Any]) -> str:
    return str(item.get(COMPLETION_STATE_UPDATED_AT_KEY) or item.get("completed_at") or "")


def _raw_completion_state_time(raw: dict[str, Any]) -> str:
    return str(raw.get(COMPLETION_STATE_UPDATED_AT_KEY) or raw.get("completed_at") or "")


def _raw_completion_state_is_newer(raw: dict[str, Any], item: dict[str, Any]) -> bool:
    raw_time = _raw_completion_state_time(raw)
    item_time = _item_completion_state_time(item)
    if raw_time and (not item_time or raw_time > item_time):
        return True
    if raw_time == item_time and bool(raw.get("completed")) != bool(item.get("completed")):
        return bool(raw.get(COMPLETION_STATE_UPDATED_AT_KEY))
    return False


def _homework_state_time(value: dict[str, Any]) -> str:
    return str(value.get(HOMEWORK_STATE_UPDATED_AT_KEY) or value.get("homework_updated_at") or "")


def _watch_summary_time(value: dict[str, Any]) -> str:
    summary = value.get("watch_summary")
    if not isinstance(summary, dict):
        return ""
    return str(summary.get("last_event_at") or "")


def _merge_raw_task_state(raw: dict[str, Any], item: dict[str, Any], *, preserve_completed: bool) -> None:
    if preserve_completed and _raw_completion_state_is_newer(raw, item):
        item["completed"] = bool(raw.get("completed"))
        item["completed_at"] = raw.get("completed_at") or ""
        completion_state_updated_at = _raw_completion_state_time(raw)
        if completion_state_updated_at:
            item[COMPLETION_STATE_UPDATED_AT_KEY] = completion_state_updated_at

    if _watch_summary_time(raw) > _watch_summary_time(item):
        raw_summary = raw.get("watch_summary")
        if isinstance(raw_summary, dict):
            item["watch_summary"] = raw_summary

    if _homework_state_time(raw) > _homework_state_time(item):
        for key in HOMEWORK_STATE_KEYS:
            if key in raw:
                item[key] = raw.get(key)


def _mark_completed_from_watch_summary(
    item: dict[str, Any],
    event_time: str,
    *,
    force: bool = False,
    summary: dict[str, Any] | None = None,
) -> bool:
    if not isinstance(summary, dict):
        summary = item.get("watch_summary") if isinstance(item.get("watch_summary"), dict) else _compute_watch_summary(item)
    if not _watch_evidence_meets_completion_threshold(item, summary):
        return False
    changed = False
    if not item.get("completed"):
        item["completed"] = True
        changed = True
    if not item.get("completed_at"):
        item["completed_at"] = event_time or str(summary.get("last_event_at") or runtime_utils.now_text())
        changed = True
    if changed or not item.get(COMPLETION_STATE_UPDATED_AT_KEY):
        item[COMPLETION_STATE_UPDATED_AT_KEY] = _completion_state_time()
        changed = True
    return changed


def _merge_watch_session(existing: dict[str, Any], incoming: dict[str, Any]) -> bool:
    changed = False
    for key in ("duration_seconds", "watched_seconds", "max_position_seconds"):
        old_value = _safe_float(existing.get(key))
        new_value = _safe_float(incoming.get(key))
        if new_value > old_value:
            existing[key] = round(new_value, 2)
            changed = True
    incoming_last_position = _safe_float(incoming.get("last_position_seconds"))
    if (
        incoming_last_position
        and str(incoming.get("updated_at") or "") >= str(existing.get("updated_at") or "")
        and incoming_last_position != _safe_float(existing.get("last_position_seconds"))
    ):
        existing["last_position_seconds"] = round(incoming_last_position, 2)
        changed = True
    for key in ("session_id", "started_at", "updated_at", "last_event", "completed_at"):
        value = incoming.get(key)
        if value and existing.get(key) != value:
            existing[key] = value
            changed = True
    return changed


# 播放器拿不到真实时长时的兜底分母（与 self_repair.LEGACY_FALLBACK_SECONDS 同值）。
LEGACY_FALLBACK_SECONDS = 1200.0


def _clamp_recovered_durations(
    recovered_sessions: dict[str, dict[str, Any]], declared_seconds: float
) -> None:
    """把日志里恢复出来的分母按声明片长单向钳制。

    ``watch_log.json`` 还留着播放器拿不到真实时长时写的 1200 秒兜底事件；
    恢复逻辑按 ``max()`` 合并，会把 P10 已修好的分母再抬回去（Z3 follow-up）。
    钳制规则与修复侧同口径（``repair_durations._plan_item`` 与
    ``self_repair.fix_dirty_watch`` 的 1200 兜底分支）：分母明显大于声明片长
    （超 max(5%, 30 秒)容差）时钳到声明值；分母恰好是 1200 兜底值时，无论差
    多少都强制改成声明值（1200 是兜底脏值、不是探针误差）；分母被钳住时，
    超过片长的位置一并钳到声明值。单向绝不把分母改大；声明未知时不钳、不猜。
    已看秒数是累计实测值，原样保留。
    """
    declared = _safe_float(declared_seconds)
    if declared <= 0:
        return
    tolerance = max(declared * 0.05, 30.0)
    for session in recovered_sessions.values():
        if not isinstance(session, dict):
            continue
        duration = _safe_float(session.get("duration_seconds"))
        is_exact_fallback = (
            abs(duration - LEGACY_FALLBACK_SECONDS) < 0.5
            and abs(declared - LEGACY_FALLBACK_SECONDS) >= 0.5
        )
        if duration - declared > tolerance or is_exact_fallback:
            session["duration_seconds"] = round(declared, 2)
            for key in ("max_position_seconds", "last_position_seconds"):
                if _safe_float(session.get(key)) > declared:
                    session[key] = round(declared, 2)


def _sessions_from_watch_log(task_dir: Path) -> tuple[dict[str, dict[str, Any]], str]:
    log_path = task_dir / "watch_log.json"
    if not log_path.exists():
        return {}, ""
    try:
        raw = json.loads(log_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}, ""
    events = raw.get("events") if isinstance(raw, dict) else None
    if not isinstance(events, list):
        return {}, ""
    sessions: dict[str, dict[str, Any]] = {}
    completed_at = ""
    for event in events:
        if not isinstance(event, dict):
            continue
        session_id = str(event.get("session_id") or "").strip()
        if not session_id:
            continue
        event_name = str(event.get("event") or "progress")
        event_time = str(event.get("at") or "")
        session = sessions.setdefault(session_id, {"session_id": session_id, "started_at": event_time})
        incoming = {
            "session_id": session_id,
            "updated_at": event_time,
            "last_event": event_name,
            "duration_seconds": _safe_float(event.get("duration_seconds")),
            "watched_seconds": _safe_float(event.get("watched_seconds")),
            "max_position_seconds": _safe_float(event.get("position_seconds")),
            "last_position_seconds": _safe_float(event.get("position_seconds")),
        }
        if event_name == "complete" and incoming["duration_seconds"] > 0:
            incoming["completed_at"] = event_time
            completed_at = event_time or completed_at
        _merge_watch_session(session, incoming)
    return sessions, completed_at


def recover_watch_state_from_log(item: dict[str, Any], task_dir: Path) -> bool:
    """Restore durable watch state from watch_log.json if progress cache lost it.

    日志里恢复出来的 ``duration_seconds`` 先按声明片长单向钳制（见
    ``_clamp_recovered_durations``）：播放器拿不到真实时长时写的 1200 秒兜底
    事件不能把已修好的分母再抬回去。
    """

    recovered_sessions, completed_at = _sessions_from_watch_log(task_dir)
    if not recovered_sessions:
        return False
    # Z3 follow-up：日志里的 1200 兜底事件不能把已修好的分母抬回去。恢复出来的
    # 分母先按声明片长单向钳制，再与内存会话合并；只恢复、不修复的加载也不会复活它。
    _clamp_recovered_durations(
        recovered_sessions, _safe_float(item.get("video_duration_seconds"))
    )
    changed = False
    sessions = item.setdefault("watch_sessions", {})
    if not isinstance(sessions, dict):
        sessions = {}
        item["watch_sessions"] = sessions
        changed = True
    for session_id, recovered in recovered_sessions.items():
        existing = sessions.setdefault(session_id, {"session_id": session_id})
        if _merge_watch_session(existing, recovered):
            changed = True

    summary = _compute_watch_summary(item)
    if _mark_completed_from_watch_summary(
        item,
        completed_at or str(summary.get("last_event_at") or ""),
        force=False,
        summary=summary,
    ):
        changed = True
    if item.get("watch_summary") != summary:
        item["watch_summary"] = summary
        changed = True
    return changed


def _existing_task_dir(item: dict[str, Any]) -> Path | None:
    task_dir_text = str(item.get("task_dir") or "").strip()
    if not task_dir_text:
        return None
    task_dir = path_context.resolve_task_path(task_dir_text)
    if item.get("task_dir") != str(task_dir):
        item["task_dir"] = str(task_dir)
    return task_dir if task_dir.exists() else None


def _write_json_if_changed_atomic(path: Path, payload: dict[str, Any]) -> None:
    # 统一走带 fsync 与 .bak 备份的实现：task.json 是「这条视频做到哪」的
    # 权威记录，写坏一份就会让重启后的状态判定全错。
    runtime_utils.write_json_if_changed(path, payload)


def _write_task_json_common_state(
    task_dir: Path,
    item: dict[str, Any],
    updated_at: str,
    *,
    preserve_completed: bool = True,
) -> None:
    task_json_path = task_dir / "task.json"
    if not task_json_path.exists():
        return
    with _TASK_JSON_SAVE_LOCK:
        # task.json 被写坏时用 .bak 恢复：直接 return 会让「重启后状态丢了」
        # 看起来像学生的进度凭空消失，且没有任何线索。
        raw = runtime_utils.read_json_with_backup(task_json_path)
        if not isinstance(raw, dict) or not raw:
            return
        _merge_raw_task_state(raw, item, preserve_completed=preserve_completed)
        raw["completed"] = bool(item.get("completed"))
        raw["completed_at"] = item.get("completed_at", "")
        raw[COMPLETION_STATE_UPDATED_AT_KEY] = _item_completion_state_time(item)
        raw["watch_summary"] = item.get("watch_summary", {})
        raw["homework_status"] = item.get("homework_status", "not_started")
        raw["homework_updated_at"] = item.get("homework_updated_at", "")
        raw[HOMEWORK_STATE_UPDATED_AT_KEY] = _homework_state_time(item)
        raw["homework_files"] = item.get("homework_files", {})
        raw["homework_attachment_count"] = item.get("homework_attachment_count", 0)
        raw["updated_at"] = updated_at
        _write_json_if_changed_atomic(task_json_path, raw)


def _write_task_json_homework_state(task_dir: Path, item: dict[str, Any], updated_at: str) -> None:
    _write_task_json_common_state(task_dir, item, updated_at)


def _field_keys(fields: list[dict[str, Any]]) -> list[str]:
    return [str(field.get("key") or "").strip() for field in fields if str(field.get("key") or "").strip()]


def _field_index(fields: list[dict[str, Any]], field_key: str) -> int:
    for index, field in enumerate(fields, start=1):
        if str(field.get("key") or "").strip() == field_key:
            return index
    return 0


def _attachment_count(attachments: dict[str, list[dict[str, Any]]]) -> int:
    return sum(len(entries) for entries in attachments.values() if isinstance(entries, list))


def _normalize_attachments(value: Any, fields: list[dict[str, Any]] | None = None) -> dict[str, list[dict[str, Any]]]:
    if not isinstance(value, dict):
        return {}
    allowed_keys = set(_field_keys(fields or []))
    normalized: dict[str, list[dict[str, Any]]] = {}
    for raw_key, raw_entries in value.items():
        field_key = str(raw_key or "").strip()
        if not field_key or (allowed_keys and field_key not in allowed_keys):
            continue
        if not isinstance(raw_entries, list):
            continue
        entries: list[dict[str, Any]] = []
        for raw_entry in raw_entries:
            if not isinstance(raw_entry, dict):
                continue
            saved_path = str(raw_entry.get("saved_path") or "").strip().replace("\\", "/")
            file_name = str(raw_entry.get("file_name") or raw_entry.get("name") or Path(saved_path).name).strip()
            if not saved_path or not file_name:
                continue
            try:
                size = int(raw_entry.get("size") or 0)
            except Exception:
                size = 0
            entries.append(
                {
                    "file_name": file_name,
                    "saved_name": str(raw_entry.get("saved_name") or Path(saved_path).name),
                    "saved_path": saved_path,
                    "size": max(0, size),
                    "content_type": str(raw_entry.get("content_type") or ""),
                    "uploaded_at": str(raw_entry.get("uploaded_at") or ""),
                }
            )
        if entries:
            normalized[field_key] = entries
    return normalized


def _answers_from_homework_payload(payload: dict[str, Any], fields: list[dict[str, Any]]) -> dict[str, str]:
    raw_answers = payload.get("answers") if isinstance(payload.get("answers"), dict) else payload
    if not isinstance(raw_answers, dict):
        raw_answers = {}
    return {key: str(raw_answers.get(key) or "") for key in _field_keys(fields)}


def _load_homework_payload(target_dir: Path, output_files: dict[str, str]) -> dict[str, Any]:
    homework_path = target_dir / output_files["json"]
    if not homework_path.exists():
        legacy_path = target_dir / "student_work.json"
        if legacy_path.exists():
            homework_path = legacy_path
    if not homework_path.exists():
        return {}
    # 主文件被写坏时用 .bak 恢复，别把「读不出来」当成「学生没填过」。
    return runtime_utils.read_json_with_backup(homework_path)


def _attachment_dir_name(fields: list[dict[str, Any]], field_key: str) -> str:
    index = _field_index(fields, field_key)
    return f"question_{index:02d}" if index else runtime_utils.safe_filename(field_key)


def _unique_attachment_path(target_dir: Path, fields: list[dict[str, Any]], field_key: str, file_name: str) -> Path:
    original = Path(file_name).name.strip()
    suffix = Path(original).suffix.lower()
    stem = runtime_utils.safe_filename(Path(original).stem or "attachment")[:48]
    if suffix not in ATTACHMENT_ALLOWED_SUFFIXES:
        raise ValueError("附件类型暂不支持。请上传图片、PDF、Office 文档、文本、表格或压缩包。")
    field_dir = target_dir / ATTACHMENTS_DIR_NAME / _attachment_dir_name(fields, field_key)
    field_dir.mkdir(parents=True, exist_ok=True)
    candidate = field_dir / f"{stem}{suffix}"
    counter = 1
    while candidate.exists():
        candidate = field_dir / f"{stem}_{counter}{suffix}"
        counter += 1
    return candidate


def _relative_attachment_path(target_dir: Path, file_path: Path) -> str:
    try:
        return file_path.resolve().relative_to(target_dir.resolve()).as_posix()
    except Exception:
        return file_path.name


def _attachment_metadata(
    target_dir: Path,
    file_path: Path,
    *,
    original_name: str,
    size: int,
    content_type: str,
    uploaded_at: str,
) -> dict[str, Any]:
    return {
        "file_name": Path(original_name).name,
        "saved_name": file_path.name,
        "saved_path": _relative_attachment_path(target_dir, file_path),
        "size": int(size),
        "content_type": content_type,
        "uploaded_at": uploaded_at,
    }


def _capture_file_states(paths: list[Path]) -> dict[Path, bytes | None]:
    return {path: path.read_bytes() if path.exists() else None for path in paths}


def _restore_file_states(states: dict[Path, bytes | None]) -> None:
    errors: list[str] = []
    for path, content in states.items():
        try:
            if content is None:
                if path.exists() and path.is_file():
                    path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
        except OSError as exc:
            errors.append(f"{path}: {exc}")
    if errors:
        raise RuntimeError("附件操作失败，且恢复原文件时出现错误：" + "；".join(errors))


def _restore_mapping(target: dict[str, Any], snapshot: dict[str, Any]) -> None:
    target.clear()
    target.update(copy.deepcopy(snapshot))


def _remove_empty_attachment_dirs(path: Path, target_dir: Path) -> None:
    current = path.parent
    boundary = target_dir.resolve()
    while current != boundary:
        try:
            current.rmdir()
        except OSError:
            break
        current = current.parent


def _homework_status(fields: list[dict[str, Any]], answers: dict[str, str], attachments: dict[str, list[dict[str, Any]]]) -> str:
    keys = _field_keys(fields)
    completed_count = sum(1 for key in keys if answers.get(key, "").strip() or attachments.get(key))
    if keys and completed_count == len(keys):
        return "completed"
    if completed_count or _attachment_count(attachments):
        return "in_progress"
    return "not_started"


def _write_homework_outputs(
    *,
    video_id: str,
    item: dict[str, Any],
    task_dir: Path,
    target_dir: Path,
    output_files: dict[str, str],
    fields: list[dict[str, Any]],
    requirements: dict[str, Any],
    answers: dict[str, str],
    attachments: dict[str, list[dict[str, Any]]],
    updated_at: str,
) -> dict[str, Any]:
    cleaned = {
        "schema_version": 2,
        "video_id": video_id,
        "video_number": int(item.get("video_number") or item.get("index") or 0),
        "title": item.get("title", ""),
        "day_key": item.get("day_key", ""),
        "day_label": item.get("day_label", ""),
        "url": item.get("url", ""),
        "updated_at": updated_at,
        "homework_fields": fields,
        "task_requirements": requirements,
        "answers": answers,
        "attachments": attachments,
    }
    cleaned.update(answers)

    json_path = target_dir / output_files["json"]
    markdown_output_path = target_dir / output_files["markdown"]
    runtime_utils.write_json_if_changed(json_path, cleaned)
    markdown_output_path.write_text(
        homework_store.homework_markdown(
            item,
            cleaned,
            fields,
            task_requirements=requirements,
            format_requirements=task_requirements.format_requirements,
            now_text=runtime_utils.now_text,
        ),
        encoding="utf-8",
    )

    item["homework_status"] = _homework_status(fields, answers, attachments)
    item["homework_updated_at"] = updated_at
    item[HOMEWORK_STATE_UPDATED_AT_KEY] = _completion_state_time()
    item["homework_files"] = {
        "json": str(json_path),
        "markdown": str(markdown_output_path),
    }
    item["homework_attachment_count"] = _attachment_count(attachments)
    return {
        "json_path": json_path,
        "markdown_path": markdown_output_path,
        "cleaned": cleaned,
    }


def load_progress() -> dict[str, Any]:
    return progress_io.load_progress(LEARNING_PROGRESS_PATH)


VIDEO_QUALITY_KEY = "video_quality"


def record_video_quality(markdown_path: Path, by_url: dict[str, dict[str, Any]]) -> int:
    """把下载时的媒体检查结果写到对应卡片的记录上。

    学生报「没有声音」「播不动」时，先看这里：到底是源文件本来没有音轨、
    还是文件损坏、还是下载被截断。只写质量字段，不动观看与作业状态。
    """
    markdown_path = Path(markdown_path).resolve()
    if not by_url:
        return 0
    progress = load_progress()
    courses = progress.get("courses") if isinstance(progress.get("courses"), dict) else {}
    if not isinstance(courses, dict):
        return 0
    course_key = course_adoption.resolve_course_key(courses, markdown_path)
    course = courses.get(course_key)
    if not isinstance(course, dict):
        for candidate in courses.values():
            if not isinstance(candidate, dict):
                continue
            candidate_path = str(candidate.get("markdown_path") or "").strip()
            if not candidate_path:
                continue
            try:
                if Path(candidate_path).resolve() == markdown_path:
                    course = candidate
                    break
            except OSError:
                continue
    if not isinstance(course, dict):
        return 0
    items = course.get("items") if isinstance(course.get("items"), dict) else {}
    written = 0
    for item in items.values():
        if not isinstance(item, dict):
            continue
        quality = by_url.get(str(item.get("url") or ""))
        if not isinstance(quality, dict):
            continue
        item[VIDEO_QUALITY_KEY] = quality
        written += 1
    if written:
        save_progress(progress)
    return written


def save_progress(progress: dict[str, Any], *, preserve_completed: bool = True) -> None:
    progress_io.save_progress(LEARNING_PROGRESS_PATH, progress, preserve_completed=preserve_completed)


def _should_persist_watch_now(course_marker: str, event: str) -> bool:
    """观看上报这一次要不要立刻落 ``learning_progress.json``。

    学生现场这份进度是 24.2 MB / 113 门课 / 13323 张卡，一次全量保存 0.85~1.35 秒，
    而且保存时要拿跨进程文件锁。播放页每 10 秒上报一次，如果每次都同步整车重写，
    UI 线程/请求线程就被磁盘拖住——表现就是「视频一卡一卡」「按暂停要点好几次」。

    这里把「全量落盘」限制到 30 秒一次，其余事件仍然：
    1. 更新内存里的 ``watch_summary`` / ``completed``；
    2. 写本卡 ``task.json`` 与 ``watch_log.json``（都很小，且是崩溃恢复的数据源，
       见 ``recover_watch_state_from_log``）。

    所以最坏情况只丢 30 秒的**汇总缓存**，不会丢观看证据；而完成态变化、暂停、
    结束这些关键事件一律立即落盘。
    """
    now = time.monotonic()
    with _WATCH_PERSIST_LOCK:
        last = _WATCH_PERSIST_AT.get(course_marker)
        if (
            event in ("complete", "pause", "ended", "seek")
            or last is None
            or now - last >= WATCH_PERSIST_INTERVAL_SECONDS
        ):
            _WATCH_PERSIST_AT[course_marker] = now
            return True
    return False


def record_video_watch(
    markdown_path: Path,
    video_id: str,
    payload: dict[str, Any],
    repair_callback: Any | None = None,
) -> dict[str, Any]:
    course_state = _course_item_for_update_or_repair(markdown_path, video_id, repair_callback)
    if course_state is None:
        return {
            "ok": False,
            "error": "学习进度中没有找到当前视频记录，请重新导入 md 或刷新视频列表后再播放。",
        }

    progress, course, item = course_state
    task_dir = _existing_task_dir(item)
    if task_dir is None:
        return {
            "ok": False,
            "error": "当前视频任务目录不存在，请重新导入 md 或刷新视频列表后再播放。",
        }

    event = str(payload.get("event") or "progress")
    session_id = str(payload.get("session_id") or "").strip() or uuid.uuid4().hex
    event_time = runtime_utils.now_text()
    duration = _safe_float(payload.get("duration_seconds") or payload.get("duration"))
    watched = _safe_float(payload.get("watched_seconds") or payload.get("watched"))
    position = _safe_float(payload.get("position_seconds") or payload.get("current_time") or payload.get("position"))

    sessions = item.setdefault("watch_sessions", {})
    if not isinstance(sessions, dict):
        sessions = {}
        item["watch_sessions"] = sessions
    session = sessions.setdefault(session_id, {"session_id": session_id, "started_at": event_time})
    session["updated_at"] = event_time
    session["last_event"] = event
    session["duration_seconds"] = round(max(_safe_float(session.get("duration_seconds")), duration), 2)
    session["watched_seconds"] = round(max(_safe_float(session.get("watched_seconds")), watched), 2)
    session["max_position_seconds"] = round(max(_safe_float(session.get("max_position_seconds")), position), 2)
    session["last_position_seconds"] = round(position, 2)
    if payload.get("supervision_mode") == "official_page_low":
        session["supervision_mode"] = "official_page_low"
        session["authoritative_timer"] = bool(payload.get("authoritative_timer"))
        session["low_supervision_seconds"] = round(_safe_float(payload.get("low_supervision_seconds")), 2)
        session["low_supervision_required_seconds"] = round(_safe_float(payload.get("low_supervision_required_seconds")), 2)
        session["low_supervision_eligible"] = bool(payload.get("low_supervision_eligible"))
    if event == "complete":
        session["completed_at"] = event_time

    item["watch_summary"] = _compute_watch_summary(item)
    completion_changed = _mark_completed_from_watch_summary(item, event_time)
    course["updated_at"] = event_time
    if completion_changed or _should_persist_watch_now(str(course.get("markdown_path") or ""), event):
        save_progress(progress)

    log_path = task_dir / "watch_log.json"
    try:
        existing = json.loads(log_path.read_text(encoding="utf-8-sig")) if log_path.exists() else {}
        if not isinstance(existing, dict):
            existing = {}
    except Exception:
        existing = {}
    events = existing.get("events", [])
    if not isinstance(events, list):
        events = []
    events.append(
        {
            "event": event,
            "at": event_time,
            "session_id": session_id,
            "duration_seconds": round(duration, 2),
            "watched_seconds": round(watched, 2),
            "position_seconds": round(position, 2),
            "watched_ratio": round(watched / duration, 4) if duration > 0 else 0,
            "position_ratio": round(position / duration, 4) if duration > 0 else 0,
        }
    )
    runtime_utils.write_json_if_changed(
        log_path,
        {
            "schema_version": 1,
            "video_id": video_id,
            "title": item.get("title", ""),
            "summary": item.get("watch_summary", {}),
            "events": events[-2000:],
        },
    )
    _write_task_json_common_state(task_dir, item, event_time)
    return {
        "ok": True,
        "video_id": video_id,
        "task_dir": str(task_dir),
        "completed": bool(item.get("completed")),
        "watch_summary": item.get("watch_summary", {}),
    }


def set_video_completed(
    markdown_path: Path,
    video_id: str,
    completed: bool,
    repair_callback: Any | None = None,
) -> dict[str, Any]:
    course_state = _course_item_for_update_or_repair(markdown_path, video_id, repair_callback)
    if course_state is None:
        return {
            "ok": False,
            "error": "学习进度中没有找到当前视频记录，请重新导入 md 或刷新视频列表后再试。",
        }

    progress, course, item = course_state
    task_dir = _existing_task_dir(item)
    if task_dir is None:
        return {
            "ok": False,
            "error": "当前视频任务目录不存在，请重新导入 md 或刷新视频列表后再试。",
        }

    if completed and not _watch_evidence_meets_completion_threshold(item):
        return {
            "ok": False,
            "error": "当前观看证据尚未达到完成要求，不能手动标记完成。",
            "completed": bool(item.get("completed")),
            "watch_summary": item.get("watch_summary", {}),
        }

    event_time = runtime_utils.now_text()
    item["completed"] = completed
    item["completed_at"] = event_time if completed else ""
    item[COMPLETION_STATE_UPDATED_AT_KEY] = _completion_state_time()
    item["watch_summary"] = _compute_watch_summary(item)
    course["updated_at"] = event_time
    save_progress(progress, preserve_completed=completed)
    _write_task_json_common_state(task_dir, item, event_time, preserve_completed=completed)
    return {
        "ok": True,
        "video_id": video_id,
        "task_dir": str(task_dir),
        "completed": bool(item.get("completed")),
        "watch_summary": item.get("watch_summary", {}),
    }


def load_video_homework(markdown_path: Path, video_id: str, repair_callback: Any | None = None) -> dict[str, Any]:
    markdown_path = markdown_path.resolve()
    try:
        fields = homework_fields(markdown_path)
    except Exception:
        return {}

    item = _course_item_from_progress(markdown_path, video_id)
    if not item:
        if repair_callback is not None:
            try:
                repair_callback(markdown_path)
            except Exception:
                pass
        item = _course_item_from_progress(markdown_path, video_id)
        if not item:
            return _empty_homework(fields)

    task_dir_text = str(item.get("task_dir") or "")
    if not task_dir_text:
        if repair_callback is not None:
            try:
                repair_callback(markdown_path)
            except Exception:
                pass
        item = _course_item_from_progress(markdown_path, video_id)
        task_dir_text = str((item or {}).get("task_dir") or "")
        if not task_dir_text:
            return _empty_homework(fields)

    try:
        output_files = homework_output_files(markdown_path)
        target_dir = homework_dir(markdown_path, path_context.normalize_runtime_path(task_dir_text))
    except Exception:
        return _empty_homework(fields)

    homework_path = target_dir / output_files["json"]
    if not homework_path.exists():
        legacy_path = target_dir / "student_work.json"
        if legacy_path.exists():
            homework_path = legacy_path
    if not homework_path.exists():
        return _empty_homework(fields)

    try:
        raw = runtime_utils.read_json_with_backup(homework_path)
        if raw:
            result = _answers_from_homework_payload(raw, fields)
            result["attachments"] = _normalize_attachments(raw.get("attachments"), fields)
            result["updated_at"] = str(raw.get("updated_at") or "")
            return result
    except Exception:
        pass
    return _empty_homework(fields)


def save_video_homework(
    markdown_path: Path,
    video_id: str,
    payload: dict[str, Any],
    repair_callback: Any | None = None,
) -> dict[str, Any]:
    markdown_path = markdown_path.resolve()
    try:
        task_config = _load_task_config(markdown_path)
    except Exception:
        raise RuntimeError("缺少当前 md 对应的有效 task_config.json，请重新导入 md 后再保存作业。")

    course_state = _course_item_for_update_or_repair(markdown_path, video_id, repair_callback)
    if course_state is None:
        raise RuntimeError("学习进度中没有找到当前视频记录，请重新导入 md 或刷新视频列表后再保存作业。")

    progress, course, item = course_state
    task_dir = path_context.normalize_runtime_path(str(item.get("task_dir") or ""))
    if not task_dir.exists():
        if repair_callback is not None:
            try:
                repair_callback(markdown_path)
            except Exception:
                pass
        task_dir = path_context.normalize_runtime_path(str(item.get("task_dir") or ""))
        if not task_dir.exists():
            raise RuntimeError("当前视频任务目录不存在，请重新导入 md 或刷新视频列表后再保存作业。")

    fields = homework_field_scope.fields_for_video(
        list(task_config.get("homework_fields") or []), str(item.get("url") or "")
    )
    output_files = homework_store.output_files_from_config(task_config)
    requirements = task_requirements.requirements_from_config(task_config)
    target_dir = homework_store.homework_dir_from_config(
        task_config,
        task_dir,
        safe_filename=runtime_utils.safe_filename,
    )
    target_dir.mkdir(parents=True, exist_ok=True)

    existing_homework = _load_homework_payload(target_dir, output_files)
    existing_attachments = existing_homework.get("attachments")
    # 附件按「当前字段 + 学生已有的键」一起放开：重新解析课程后字段 key 会变，
    # 只认当前 key 会把学生传过的附件整批丢掉（自查立刻报「缺少答案/附件」）。
    attachment_fields = list(fields or [])
    known_keys = {str(field.get("key") or "") for field in attachment_fields}
    if isinstance(existing_attachments, dict):
        attachment_fields.extend(
            {"key": str(key)} for key in existing_attachments if str(key) not in known_keys
        )
    attachments = _normalize_attachments(existing_attachments, attachment_fields)
    existing_answers = existing_homework.get("answers") if isinstance(existing_homework.get("answers"), dict) else {}
    # The form only posts fields from the selected learning day. Preserve answers
    # saved for the other days instead of rebuilding the whole course as blanks.
    answers = {
        str(field["key"]): str(existing_answers.get(str(field["key"])) or "").strip()
        for field in fields
    }
    # 旧的（当前解析不再产出的）答案也要留着：字段 key 随 md 重新解析会变，
    # 只保当前 key 等于「学生再点一次保存，之前填的就没了」。
    for old_key, old_value in existing_answers.items():
        key = str(old_key or "").strip()
        if key and key not in answers:
            answers[key] = str(old_value or "").strip()
    for field in fields:
        field_key = str(field["key"])
        if field_key in payload:
            answers[field_key] = str(payload.get(field_key) or "").strip()
    filled_count = sum(1 for field in fields if answers.get(str(field["key"])))
    if fields and filled_count == 0 and _attachment_count(attachments) == 0:
        raise ValueError("还没有填写作业内容，暂不保存空作业。")

    updated_at = runtime_utils.now_text()
    output_state = _write_homework_outputs(
        video_id=video_id,
        item=item,
        task_dir=task_dir,
        target_dir=target_dir,
        output_files=output_files,
        fields=fields,
        requirements=requirements,
        answers=answers,
        attachments=attachments,
        updated_at=updated_at,
    )
    course["updated_at"] = updated_at
    save_progress(progress)
    _write_task_json_homework_state(task_dir, item, updated_at)
    return {
        "ok": True,
        "video_id": video_id,
        "task_dir": str(task_dir),
        "saved_homework_dir": str(target_dir),
        "saved_homework_files": {
            "json": str(output_state["json_path"]),
            "markdown": str(output_state["markdown_path"]),
        },
        "attachments": attachments,
        "homework_status": item.get("homework_status", "not_started"),
    }


def upload_homework_attachment(
    markdown_path: Path,
    video_id: str,
    field_key: str,
    file_name: str,
    content: bytes,
    content_type: str = "",
    repair_callback: Any | None = None,
) -> dict[str, Any]:
    markdown_path = markdown_path.resolve()
    field_key = str(field_key or "").strip()
    if not field_key:
        raise ValueError("缺少题号，无法保存附件。")
    if not file_name:
        raise ValueError(user_messages.missing("附件文件名", promise=user_messages.FILE_NOT_CHANGED))
    if not content:
        raise ValueError("附件内容为空。")
    size_problem = user_messages.check_file_size("单个附件", len(content), max_bytes=ATTACHMENT_MAX_BYTES)
    if size_problem:
        raise ValueError(size_problem)

    try:
        task_config = _load_task_config(markdown_path)
    except Exception:
        raise RuntimeError("缺少当前 md 对应的有效 task_config.json，请重新导入 md 后再上传附件。")

    fields = list(task_config.get("homework_fields") or [])
    if field_key not in _field_keys(fields):
        raise ValueError("附件对应的题目不存在，请关闭播放页后重新打开。")

    course_state = _course_item_for_update_or_repair(markdown_path, video_id, repair_callback)
    if course_state is None:
        raise RuntimeError("学习进度中没有找到当前视频记录，请重新导入 md 或刷新视频列表后再上传附件。")

    progress, course, item = course_state
    task_dir = path_context.normalize_runtime_path(str(item.get("task_dir") or ""))
    if not task_dir.exists():
        if repair_callback is not None:
            try:
                repair_callback(markdown_path)
            except Exception:
                pass
        task_dir = path_context.normalize_runtime_path(str(item.get("task_dir") or ""))
        if not task_dir.exists():
            raise RuntimeError("当前视频任务目录不存在，请重新导入 md 或刷新视频列表后再上传附件。")

    output_files = homework_store.output_files_from_config(task_config)
    requirements = task_requirements.requirements_from_config(task_config)
    target_dir = homework_store.homework_dir_from_config(
        task_config,
        task_dir,
        safe_filename=runtime_utils.safe_filename,
    )
    target_dir.mkdir(parents=True, exist_ok=True)

    existing_homework = _load_homework_payload(target_dir, output_files)
    answers = _answers_from_homework_payload(existing_homework, fields)
    attachments = _normalize_attachments(existing_homework.get("attachments"), fields)

    saved_path = _unique_attachment_path(target_dir, fields, field_key, file_name)
    tracked_paths = [
        target_dir / output_files["json"],
        target_dir / output_files["markdown"],
        LEARNING_PROGRESS_PATH,
        task_dir / "task.json",
    ]
    file_states = _capture_file_states(tracked_paths)
    item_state = copy.deepcopy(item)
    course_state = copy.deepcopy(course)
    try:
        saved_path.write_bytes(content)
        updated_at = runtime_utils.now_text()
        entry = _attachment_metadata(
            target_dir,
            saved_path,
            original_name=file_name,
            size=len(content),
            content_type=content_type,
            uploaded_at=updated_at,
        )
        attachments.setdefault(field_key, []).append(entry)

        output_state = _write_homework_outputs(
            video_id=video_id,
            item=item,
            task_dir=task_dir,
            target_dir=target_dir,
            output_files=output_files,
            fields=fields,
            requirements=requirements,
            answers=answers,
            attachments=attachments,
            updated_at=updated_at,
        )
        course["updated_at"] = updated_at
        save_progress(progress)
        _write_task_json_homework_state(task_dir, item, updated_at)
    except Exception:
        try:
            if saved_path.exists() and saved_path.is_file():
                saved_path.unlink()
            _remove_empty_attachment_dirs(saved_path, target_dir)
            _restore_file_states(file_states)
            _restore_mapping(item, item_state)
            _restore_mapping(course, course_state)
        except Exception as rollback_exc:
            raise RuntimeError(str(rollback_exc)) from rollback_exc
        raise
    return {
        "ok": True,
        "video_id": video_id,
        "field_key": field_key,
        "attachment": entry,
        "attachments": attachments,
        "saved_homework_dir": str(target_dir),
        "saved_homework_files": {
            "json": str(output_state["json_path"]),
            "markdown": str(output_state["markdown_path"]),
        },
        "homework_status": item.get("homework_status", "not_started"),
    }


def delete_homework_attachment(
    markdown_path: Path,
    video_id: str,
    field_key: str,
    saved_path: str,
    repair_callback: Any | None = None,
) -> dict[str, Any]:
    markdown_path = markdown_path.resolve()
    field_key = str(field_key or "").strip()
    saved_path = str(saved_path or "").strip().replace("\\", "/")
    if not field_key or not saved_path:
        raise ValueError("缺少附件信息，无法删除。")

    try:
        task_config = _load_task_config(markdown_path)
    except Exception:
        raise RuntimeError("缺少当前 md 对应的有效 task_config.json，请重新导入 md 后再删除附件。")

    fields = list(task_config.get("homework_fields") or [])
    course_state = _course_item_for_update_or_repair(markdown_path, video_id, repair_callback)
    if course_state is None:
        raise RuntimeError("学习进度中没有找到当前视频记录，请重新导入 md 或刷新视频列表后再删除附件。")

    progress, course, item = course_state
    task_dir = path_context.normalize_runtime_path(str(item.get("task_dir") or ""))
    if not task_dir.exists():
        raise RuntimeError("当前视频任务目录不存在，请重新导入 md 或刷新视频列表后再删除附件。")

    output_files = homework_store.output_files_from_config(task_config)
    requirements = task_requirements.requirements_from_config(task_config)
    target_dir = homework_store.homework_dir_from_config(
        task_config,
        task_dir,
        safe_filename=runtime_utils.safe_filename,
    )
    existing_homework = _load_homework_payload(target_dir, output_files)
    answers = _answers_from_homework_payload(existing_homework, fields)
    attachments = _normalize_attachments(existing_homework.get("attachments"), fields)
    entries = attachments.get(field_key, [])
    kept: list[dict[str, Any]] = []
    removed: dict[str, Any] | None = None
    for entry in entries:
        if str(entry.get("saved_path") or "").replace("\\", "/") == saved_path:
            removed = entry
        else:
            kept.append(entry)
    if removed is None:
        raise FileNotFoundError("没有找到要删除的附件记录。")
    if kept:
        attachments[field_key] = kept
    else:
        attachments.pop(field_key, None)

    file_path = (target_dir / saved_path).resolve()
    try:
        file_path.relative_to(target_dir.resolve())
    except ValueError:
        raise ValueError("附件路径不在当前作业目录内，已拒绝删除。")
    tracked_paths = [
        target_dir / output_files["json"],
        target_dir / output_files["markdown"],
        LEARNING_PROGRESS_PATH,
        task_dir / "task.json",
        file_path,
    ]
    file_states = _capture_file_states(tracked_paths)
    item_state = copy.deepcopy(item)
    course_state = copy.deepcopy(course)
    try:
        if file_path.exists() and file_path.is_file():
            file_path.unlink()

        updated_at = runtime_utils.now_text()
        output_state = _write_homework_outputs(
            video_id=video_id,
            item=item,
            task_dir=task_dir,
            target_dir=target_dir,
            output_files=output_files,
            fields=fields,
            requirements=requirements,
            answers=answers,
            attachments=attachments,
            updated_at=updated_at,
        )
        course["updated_at"] = updated_at
        save_progress(progress)
        _write_task_json_homework_state(task_dir, item, updated_at)
    except Exception:
        try:
            _restore_file_states(file_states)
            _restore_mapping(item, item_state)
            _restore_mapping(course, course_state)
        except Exception as rollback_exc:
            raise RuntimeError(str(rollback_exc)) from rollback_exc
        raise
    return {
        "ok": True,
        "video_id": video_id,
        "field_key": field_key,
        "removed": removed,
        "attachments": attachments,
        "saved_homework_dir": str(target_dir),
        "saved_homework_files": {
            "json": str(output_state["json_path"]),
            "markdown": str(output_state["markdown_path"]),
        },
        "homework_status": item.get("homework_status", "not_started"),
    }


def homework_fields(markdown_path: Path | None = None) -> list[dict[str, str]]:
    if markdown_path is None:
        return [{"key": key, "label": label} for key, label in DEFAULT_HOMEWORK_FIELDS]
    return list(_load_task_config(markdown_path).get("homework_fields") or [])


def task_config(markdown_path: Path) -> dict[str, Any]:
    return _load_task_config(markdown_path)


def homework_output_files(markdown_path: Path) -> dict[str, str]:
    return homework_store.output_files_from_config(_load_task_config(markdown_path))


def homework_dir(markdown_path: Path, task_dir: Path) -> Path:
    return homework_store.homework_dir_from_config(
        _load_task_config(markdown_path),
        task_dir,
        safe_filename=runtime_utils.safe_filename,
    )


def homework_status_text(item: dict[str, Any] | None) -> str:
    if not item:
        return "未填写"
    status = str(item.get("homework_status") or "not_started")
    if status == "completed":
        return "已填写"
    if status == "in_progress":
        return "填写中"
    return "未填写"


def watch_summary(item: dict[str, Any] | None) -> dict[str, Any]:
    if not item:
        return {}
    summary = item.get("watch_summary")
    if isinstance(summary, dict) and summary:
        return summary
    return _compute_watch_summary(item)
