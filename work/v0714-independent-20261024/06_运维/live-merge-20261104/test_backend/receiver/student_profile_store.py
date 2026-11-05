from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable


MAX_SNAPSHOT_BYTES = max(
    2 * 1024 * 1024,
    int(os.environ.get("STUDYCHECK_PROFILE_MAX_SNAPSHOT_BYTES", 20 * 1024 * 1024)),
)

# HTTP 请求体上限 = 快照上限 + 1 MB（JSON 包装、头像 base64 与其它字段的余量）。
# 以前这个数在 HTTP 层写死 3 MB，而快照校验按 20 MB，两套说法互相矛盾：
# 学生进度一旦接近 3 MB，会先被 HTTP 层拒掉，返回的还是笼统的「内容大小无效」，
# 既看不出是超限，也看不出到底限多少。
MAX_REQUEST_BYTES = MAX_SNAPSHOT_BYTES + 1024 * 1024

# 两台设备同时同步同一个学生时，读档案、算合并、写回必须落在同一个事务里，
# 否则后写的一方会用自己的旧快照覆盖掉对方刚写进去的卡（丢更新）。
WRITE_LOCK_TIMEOUT_SECONDS = float(os.environ.get("STUDYCHECK_PROFILE_LOCK_TIMEOUT", "15"))
WRITE_RETRY_ATTEMPTS = max(1, int(os.environ.get("STUDYCHECK_PROFILE_LOCK_RETRIES", "4")))

# 与 03_前端/learning/progress_store.py 保持一致：观看完成判定口径。
WATCH_COMPLETE_EFFECTIVE_RATIO = 0.85
WATCH_COMPLETE_POSITION_RATIO = 0.90

_TIME_PREFIX = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[ T](\d{1,2}):(\d{2})(?::(\d{2})(?:[.,](\d{1,9}))?)?"
)
_TIME_ZONE_TAIL = re.compile(r"^([+-])(\d{2}):?(\d{2})$")

# 逐卡状态按维度分开保护：不同维度各有自己的时间字段，不能用同一个时间
# 一刀切，否则「刚看完视频」会把「昨天改过的作业答案」一起判成更旧的。
CARD_HOMEWORK_KEYS = (
    "homework_status",
    "homework_updated_at",
    "homework_state_updated_at",
    "homework_files",
    "homework_attachment_count",
)
CARD_COMPLETION_KEYS = ("completed", "completed_at", "completion_state_updated_at")
CARD_SELF_CHECK_KEYS = (
    "self_check_status",
    "self_check_updated_at",
    "self_check_submission_id",
    "self_check_passed_at",
)


def _snapshot_too_large_message() -> str:
    return f"云端进度超过 {MAX_SNAPSHOT_BYTES // (1024 * 1024)} MB。"


class ProfileSyncError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _identity_key(student_name: str, school_name: str) -> str:
    normalized = f"{school_name.strip().casefold()}\n{student_name.strip().casefold()}"
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _code_hash(identity_key: str, recovery_code: str) -> str:
    return hashlib.sha256(f"{identity_key}:{recovery_code.strip().upper()}".encode("utf-8")).hexdigest()


def _new_code() -> str:
    # 试运营阶段统一由学校和姓名定位档案，恢复码由教师统一发放。
    return "12345678"


def _time_key(value: Any) -> float:
    """把各种写法的时间换算成可比较的时间戳，无法识别时返回 0（当作最旧）。

    直接拿字符串比大小会踩三个坑，本项目的数据里都已经出现过：

    - ``2026-11-04 9:00:00`` 小时没补零，字典序比 ``2026-11-04 12:00:00`` 大，
      实际却更早，会把旧状态判成新状态；
    - 带 ``T`` 的 ISO 写法和空格写法混用；
    - 客户端可能发带 ``+08:00`` 甚至 ``Z`` 的值，和本地 naive 时间放一起比没有意义。

    这里统一解析成绝对时间：带时区的按偏移折算，不带的按服务器本地时区理解。
    """
    text = str(value or "").strip()
    if not text:
        return 0.0
    match = _TIME_PREFIX.match(text)
    if not match:
        return 0.0
    year, month, day, hour, minute, second, fraction = match.groups()
    microsecond = int(str(fraction or "0")[:6].ljust(6, "0"))
    try:
        moment = datetime(
            int(year), int(month), int(day), int(hour), int(minute), int(second or 0), microsecond
        )
    except ValueError:
        return 0.0
    tail = text[match.end():].strip().replace(" ", "")
    if tail in ("Z", "z"):
        tail = "+00:00"
    if tail:
        zone = _TIME_ZONE_TAIL.match(tail)
        if zone is None:
            # 尾巴是别的东西（备注之类），退回按本地时间比较，不去猜。
            return moment.replace(tzinfo=datetime.now().astimezone().tzinfo).timestamp()
        sign = 1 if zone.group(1) == "+" else -1
        offset = sign * (int(zone.group(2)) * 60 + int(zone.group(3)))
        aware = moment.replace(tzinfo=timezone(timedelta(minutes=offset)))
        return aware.timestamp()
    return moment.replace(tzinfo=datetime.now().astimezone().tzinfo).timestamp()


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    return max(default, number)


def _recompute_watch_summary(item: dict[str, Any]) -> dict[str, Any] | None:
    """按合并后的 watch_sessions 重算观看汇总，公式与前端 progress_store 一致。

    不重算的后果很具体：A 设备看了 40%，B 设备看了 60%，两边 session 合并后
    实际已达标，但快照里的 ``watch_summary`` 还是某一台设备写下的旧值，
    教师端就会一直显示「没看完」。老数据里没有 duration 的卡不参与重算，
    避免把原本有效的汇总清零。
    """
    sessions = item.get("watch_sessions")
    if not isinstance(sessions, dict) or not sessions:
        return None
    values = [session for session in sessions.values() if isinstance(session, dict)]
    if not values:
        return None
    duration = max((_safe_float(session.get("duration_seconds")) for session in values), default=0.0)
    if duration <= 0:
        return None
    effective_seconds = sum(_safe_float(session.get("watched_seconds")) for session in values)
    max_position = max((_safe_float(session.get("max_position_seconds")) for session in values), default=0.0)
    last_position = max((_safe_float(session.get("last_position_seconds")) for session in values), default=0.0)
    low_sessions = [session for session in values if session.get("supervision_mode") == "official_page_low"]
    low_effective = max((_safe_float(session.get("low_supervision_seconds")) for session in low_sessions), default=0.0)
    low_required = max(
        (_safe_float(session.get("low_supervision_required_seconds")) for session in low_sessions), default=0.0
    )
    low_eligible = any(bool(session.get("low_supervision_eligible")) for session in low_sessions)
    return {
        "session_count": len(values),
        "duration_seconds": round(duration, 2),
        "effective_watch_seconds": round(effective_seconds, 2),
        "effective_watch_ratio": round(min(effective_seconds / duration, 1.0), 4),
        "max_position_seconds": round(max_position, 2),
        "max_position_ratio": round(min(max_position / duration, 1.0), 4),
        "last_position_seconds": round(last_position, 2),
        "last_event_at": max((str(session.get("updated_at") or "") for session in values), default=""),
        "supervision_mode": "official_page_low" if low_sessions else "standard",
        "low_supervision_seconds": round(low_effective, 2),
        "low_supervision_required_seconds": round(low_required, 2),
        "low_supervision_eligible": low_eligible and low_required > 0 and low_effective >= low_required,
    }


def _merge_watch_sessions(old_item: dict[str, Any], new_item: dict[str, Any]) -> dict[str, Any] | None:
    """逐条合并观看会话：同一 session 取 updated_at 更新的那份，不整组替换。"""
    old_sessions = old_item.get("watch_sessions")
    new_sessions = new_item.get("watch_sessions")
    old_sessions = old_sessions if isinstance(old_sessions, dict) else {}
    new_sessions = new_sessions if isinstance(new_sessions, dict) else {}
    if not old_sessions and not new_sessions:
        return None
    merged: dict[str, Any] = {}
    for session_id in set(old_sessions) | set(new_sessions):
        old_session = old_sessions.get(session_id)
        new_session = new_sessions.get(session_id)
        if not isinstance(old_session, dict):
            merged[session_id] = new_session
            continue
        if not isinstance(new_session, dict):
            merged[session_id] = old_session
            continue
        combined = {**old_session, **new_session}
        if _time_key(old_session.get("updated_at")) > _time_key(new_session.get("updated_at")):
            # 旧设备这一条会话记录更新（比如它后来才把进度写回），别被新设备覆盖。
            combined = {**new_session, **old_session}
        merged[session_id] = combined
    return merged


def _merge_card(old_item: dict[str, Any], new_item: dict[str, Any]) -> dict[str, Any]:
    merged = {**old_item, **new_item}
    if _time_key(old_item.get("homework_state_updated_at") or old_item.get("homework_updated_at")) > _time_key(
        new_item.get("homework_state_updated_at") or new_item.get("homework_updated_at")
    ):
        for key in CARD_HOMEWORK_KEYS:
            if key in old_item:
                merged[key] = old_item[key]
    if _time_key(old_item.get("completion_state_updated_at") or old_item.get("completed_at")) > _time_key(
        new_item.get("completion_state_updated_at") or new_item.get("completed_at")
    ):
        for key in CARD_COMPLETION_KEYS:
            if key in old_item:
                merged[key] = old_item[key]
    if _time_key(old_item.get("self_check_updated_at")) > _time_key(new_item.get("self_check_updated_at")):
        for key in CARD_SELF_CHECK_KEYS:
            if key in old_item:
                merged[key] = old_item[key]
    sessions = _merge_watch_sessions(old_item, new_item)
    if sessions is not None:
        merged["watch_sessions"] = sessions
        recomputed = _recompute_watch_summary(merged)
        if recomputed is not None:
            old_summary = old_item.get("watch_summary") if isinstance(old_item.get("watch_summary"), dict) else {}
            new_summary = new_item.get("watch_summary") if isinstance(new_item.get("watch_summary"), dict) else {}
            merged["watch_summary"] = {**old_summary, **new_summary, **recomputed}
    return merged


def _merge_progress(previous: Any, incoming: Any) -> dict[str, Any]:
    """Keep newer per-card state when two devices sync the same course."""
    old = previous if isinstance(previous, dict) else {}
    new = incoming if isinstance(incoming, dict) else {}
    old_courses = old.get("courses") if isinstance(old.get("courses"), dict) else {}
    new_courses = new.get("courses") if isinstance(new.get("courses"), dict) else {}
    courses = dict(old_courses)
    for course_id, new_course in new_courses.items():
        if not isinstance(new_course, dict):
            continue
        old_course = courses.get(course_id)
        if not isinstance(old_course, dict):
            courses[course_id] = new_course
            continue
        old_items = old_course.get("items") if isinstance(old_course.get("items"), dict) else {}
        new_items = new_course.get("items") if isinstance(new_course.get("items"), dict) else {}
        items = dict(old_items)
        for card_id, new_item in new_items.items():
            if not isinstance(new_item, dict):
                continue
            old_item = items.get(card_id)
            items[card_id] = new_item if not isinstance(old_item, dict) else _merge_card(old_item, new_item)
        courses[course_id] = {**old_course, **new_course, "items": items}
    return {**old, **new, "courses": courses}


def _merge_answer_windows(previous: Any, incoming: Any) -> list[dict[str, Any]]:
    """作答窗口是绝对时间证据。

    客户端可能离线或换机；同步时只能保留同一 (MD 内容摘要, 视频) 最早的窗口，
    不能用后上传的快照覆盖并续时。
    """
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for source in (previous, incoming):
        if not isinstance(source, list):
            continue
        for item in source:
            if not isinstance(item, dict):
                continue
            md_sha = str(item.get("markdown_sha256") or "").strip().lower()
            video_id = str(item.get("video_id") or "").strip()
            try:
                started = float(item.get("started_at") or 0)
                expires = float(item.get("expires_at") or 0)
            except (TypeError, ValueError):
                continue
            if (
                len(md_sha) != 64
                or any(char not in "0123456789abcdef" for char in md_sha)
                or not video_id
                or not math.isfinite(started)
                or not math.isfinite(expires)
                or started <= 0
                or expires <= started
            ):
                continue
            key = (md_sha, video_id)
            normalized = {
                "markdown_sha256": md_sha,
                "video_id": video_id,
                "started_at": started,
                "expires_at": expires,
            }
            old = merged.get(key)
            if old is None or started < old["started_at"]:
                merged[key] = normalized
    return list(merged.values())


def _merge_snapshot(previous: Any, incoming: Any) -> dict[str, Any]:
    previous = previous if isinstance(previous, dict) else {}
    incoming = incoming if isinstance(incoming, dict) else {}
    merged = {**previous, **incoming}
    # 空头像不等于「删除头像」：新设备同步进度时客户端会带一个空串回来，
    # 直接覆盖就把学生已经设好的头像抹掉了。只有明确传了图片才改变头像。
    if not str(incoming.get("avatar_data_url") or "").strip() and previous.get("avatar_data_url"):
        merged["avatar_data_url"] = previous["avatar_data_url"]
    merged["progress"] = _merge_progress(previous.get("progress"), incoming.get("progress"))
    merged["answer_windows"] = _merge_answer_windows(
        previous.get("answer_windows"), incoming.get("answer_windows")
    )
    return merged


def _snapshot_bytes(snapshot: dict[str, Any]) -> int:
    encoded = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))
    return len(encoded.encode("utf-8"))


def _ensure_snapshot_size(snapshot: dict[str, Any]) -> None:
    if _snapshot_bytes(snapshot) > MAX_SNAPSHOT_BYTES:
        raise ProfileSyncError("SNAPSHOT_TOO_LARGE", _snapshot_too_large_message())


@contextmanager
def _write_transaction(database_path: Path):
    """一个真正的写事务：入口就抓写锁，读-改-写全在里面完成。

    用 ``BEGIN IMMEDIATE`` 而不是默认的 deferred：两个设备同时 sync 时，
    deferred 事务要等到第一次写入才拿锁，那已经读完旧快照了，两边都会
    按同一份旧数据计算合并结果，后提交的一方把先提交的卡抹掉。
    """
    last_error: Exception | None = None
    for attempt in range(WRITE_RETRY_ATTEMPTS):
        connection = sqlite3.connect(
            str(database_path), timeout=WRITE_LOCK_TIMEOUT_SECONDS, isolation_level=None
        )
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            connection.close()
            last_error = exc
            time.sleep(min(0.05 * (2 ** attempt), 0.5))
            continue
        try:
            yield connection
            connection.execute("COMMIT")
        except BaseException:
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            connection.close()
        return
    raise ProfileSyncError(
        "PROFILE_BUSY", f"云端档案正在被其他设备写入，请稍后重试。（{last_error}）"
    )


def _bind_locked(
    connection: sqlite3.Connection, student_name: str, school_name: str, recovery_code: str
) -> dict[str, Any]:
    """在已有事务里定位档案；不存在则按规则新建。"""
    student_name = student_name.strip()
    school_name = school_name.strip()
    if not student_name or not school_name:
        raise ProfileSyncError("IDENTITY_REQUIRED", "姓名和学校都必须填写。")
    identity_key = _identity_key(student_name, school_name)
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    row = connection.execute(
        "SELECT * FROM student_cloud_profiles WHERE identity_key = ?", (identity_key,)
    ).fetchone()
    if row is None:
        # 带了恢复码却找不到档案：说明学校/姓名写法与原来不一致（或档案已被清理）。
        # 这时绝不能静默新建一份空档案——那会把一个人拆成两个云端身份，
        # 学生换机后看上去「数据全丢了」，而且旧恢复码从此再也对不上。
        if str(recovery_code or "").strip():
            raise ProfileSyncError(
                "IDENTITY_NOT_FOUND",
                "没有找到这个姓名和学校的云端档案。请核对学校全称是否与之前一致；"
                "如果是第一次使用，请先在客户端完成首次身份同步。",
            )
        issued_code = _new_code()
        connection.execute(
            "INSERT INTO student_cloud_profiles (identity_key, student_name, school_name, recovery_code_hash, snapshot_json, created_at, updated_at) VALUES (?, ?, ?, ?, '{}', ?, ?)",
            (identity_key, student_name, school_name, _code_hash(identity_key, issued_code), now, now),
        )
        return {"created": True, "recovery_code": issued_code, "snapshot": {}, "updated_at": now}
    if not recovery_code:
        raise ProfileSyncError("RECOVERY_CODE_REQUIRED", "该姓名和学校已有云端档案，请输入恢复码。")
    if not secrets.compare_digest(str(row["recovery_code_hash"]), _code_hash(identity_key, recovery_code)):
        raise ProfileSyncError("RECOVERY_CODE_INVALID", "恢复码不正确。")
    try:
        snapshot = json.loads(str(row["snapshot_json"] or "{}"))
    except json.JSONDecodeError:
        snapshot = {}
    return {
        "created": False,
        "recovery_code": recovery_code.strip().upper(),
        "snapshot": snapshot,
        "updated_at": row["updated_at"],
    }


def _save_with_mutator(
    database_path: Path,
    student_name: str,
    school_name: str,
    recovery_code: str,
    mutate: Callable[[dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    """读档案 → 按 mutate 生成待写入内容 → 与旧快照合并 → 写回，全程一个事务。"""
    with _write_transaction(database_path) as connection:
        binding = _bind_locked(connection, student_name, school_name, recovery_code)
        previous = binding.get("snapshot") if isinstance(binding.get("snapshot"), dict) else {}
        incoming = mutate(previous)
        merged = _merge_snapshot(previous, incoming)
        _ensure_snapshot_size(merged)
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        connection.execute(
            "UPDATE student_cloud_profiles SET snapshot_json = ?, updated_at = ? WHERE identity_key = ?",
            (
                json.dumps(merged, ensure_ascii=False, separators=(",", ":")),
                now,
                _identity_key(student_name, school_name),
            ),
        )
    return {**binding, "snapshot": merged, "updated_at": now}


def init_profile_tables(database_path: Path) -> None:
    with sqlite3.connect(database_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS student_cloud_profiles (
                identity_key TEXT PRIMARY KEY,
                student_name TEXT NOT NULL,
                school_name TEXT NOT NULL,
                recovery_code_hash TEXT NOT NULL,
                snapshot_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )


def bind_profile(database_path: Path, student_name: str, school_name: str, recovery_code: str = "") -> dict[str, Any]:
    with _write_transaction(database_path) as connection:
        return _bind_locked(connection, student_name, school_name, recovery_code)


def save_snapshot(database_path: Path, student_name: str, school_name: str, recovery_code: str, snapshot: Any) -> dict[str, Any]:
    if not isinstance(snapshot, dict):
        raise ProfileSyncError("INVALID_SNAPSHOT", "云端进度必须是 JSON 对象。")
    _ensure_snapshot_size(snapshot)
    return _save_with_mutator(
        database_path, student_name, school_name, recovery_code, lambda previous: snapshot
    )


def save_answer_windows(database_path: Path, student_name: str, school_name: str,
                        recovery_code: str, windows: Any) -> dict[str, Any]:
    """Sync only timer evidence while retaining the student's existing progress."""
    if not isinstance(windows, list) or len(windows) > 500:
        raise ProfileSyncError("INVALID_WINDOWS", "作答窗口格式无效。")
    return _save_with_mutator(
        database_path,
        student_name,
        school_name,
        recovery_code,
        lambda previous: {**previous, "answer_windows": windows},
    )


def save_avatar(database_path: Path, student_name: str, school_name: str,
                recovery_code: str, data_url: str) -> dict[str, Any]:
    """Store a small raster avatar without replacing progress or timer evidence."""
    if not isinstance(data_url, str) or not data_url.startswith("data:image/jpeg;base64,"):
        raise ProfileSyncError("INVALID_AVATAR", "头像必须是 JPEG 图片。")
    try:
        image = base64.b64decode(data_url.partition(",")[2], validate=True)
    except (ValueError, base64.binascii.Error) as exc:
        raise ProfileSyncError("INVALID_AVATAR", "头像图片无法读取。") from exc
    if len(image) > 128 * 1024 or len(image) < 4 or image[:3] != b"\xff\xd8\xff":
        raise ProfileSyncError("INVALID_AVATAR", "头像需为小于 128 KB 的 JPEG 图片。")
    return _save_with_mutator(
        database_path,
        student_name,
        school_name,
        recovery_code,
        lambda previous: {**previous, "avatar_data_url": data_url},
    )


def watch_summary_is_complete(summary: Any) -> bool:
    """教师端与客户端共用的完成判定（有效观看 ≥85% 且最大进度 ≥90%）。"""
    if not isinstance(summary, dict):
        return False
    return (
        _safe_float(summary.get("duration_seconds")) > 0
        and _safe_float(summary.get("effective_watch_ratio")) >= WATCH_COMPLETE_EFFECTIVE_RATIO
        and _safe_float(summary.get("max_position_ratio")) >= WATCH_COMPLETE_POSITION_RATIO
    )
