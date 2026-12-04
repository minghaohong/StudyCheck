# -*- coding: utf-8 -*-
"""学生流程服务（v0.6.0）。

这个模块把原先散落在 receiver_server.py 里的学生侧流程收拢成一处，
对外只暴露四件事，避免每个接口各写一套返回结构：

1. 统一契约：所有 /api/v1/* 接口返回 {ok, data, error, request_id, server_time, api_version}
2. 绝对答题窗口：服务端落库，重开 / 换机 / 重装都不能重置
3. 任务诊断：把“为什么不能提交”拆成可执行的阻塞项
4. 提交追踪：服务器是否收到、老师是否处理、最终成绩是多少

另外提供教师端数据看板聚合（按作业 / 分组筛选）。

设计约束：
- 只读 Django 库时一律用 mode=ro，避免误写正式数据。
- 不信任客户端上报的完成状态，只依据服务端已有记录。
- 所有时间统一 UTC ISO8601 存储，展示交给前端。
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

API_VERSION = "v1"

DEFAULT_ANSWER_MINUTES = 20
MIN_ANSWER_MINUTES = 5
MAX_ANSWER_MINUTES = 180
# 老师没配置门槛时的兜底通过线，与 Django 端 Assignment.self_check_pass_score 默认值一致。
DEFAULT_SELF_CHECK_THRESHOLD = 70


# --------------------------------------------------------------------------
# 统一契约
# --------------------------------------------------------------------------

ERROR_MESSAGES: dict[str, str] = {
    "IDENTITY_NOT_FOUND": "还没有建立学习身份，请先填写学校与姓名。",
    "ASSIGNMENT_NOT_FOUND": "找不到这份作业，可能已被删除或编号有误。",
    "ASSIGNMENT_NOT_OPEN": "作业还没开放，开放后会自动出现在任务列表。",
    "ASSIGNMENT_CLOSED": "作业已被老师关闭，无法继续提交。",
    "ASSIGNMENT_DEADLINE_PASSED": "已超过截止时间，请联系老师重新开放。",
    # 20 分钟只冻结「作答/保存」，不再冻结提交：多视频场景下先看完的视频必然超时，
    # 若拿这条去拦提交，学生学得越多越交不上去。
    "ANSWER_WINDOW_EXPIRED": "本学习日的 20 分钟作答时间已用完，答案已冻结（不能再改）；已保存内容仍可正常提交。",
    "VIDEO_REQUIREMENT_NOT_MET": "还有必看视频没有完成。",
    "MIN_LEARNING_TIME_NOT_MET": "有效学习时长还没达到老师要求。",
    "SELF_CHECK_NOT_RUN": "还没有运行自查。",
    "SELF_CHECK_BELOW_THRESHOLD": "自查分数没有达到老师设置的通过线。",
    "MANUAL_REVIEW_REQUIRED": "自查结果需要人工复核，暂时不能提交。",
    "TECH_ERROR": "自查过程出现技术错误，请重新自查。",
    "TEACHER_RETURNED": "老师已退回，需要按意见修改后重新提交。",
    "REDO_NOT_ALLOWED": "老师没有开放补做，如需重做请联系老师。",
    "REDO_DEADLINE_PASSED": "补做期限已过，联系老师重新开放。",
    "SERVER_TEMPORARILY_UNAVAILABLE": "服务器暂时不可用，请稍后重试。",
    "INVALID_PAYLOAD": "请求内容不完整或格式不对。",
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(value: datetime | None = None) -> str:
    return (value or utc_now()).astimezone(timezone.utc).isoformat()


def parse_iso(text: str | None) -> datetime | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
            try:
                parsed = datetime.strptime(raw, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def envelope(data: Any = None, *, ok: bool = True) -> dict[str, Any]:
    """统一响应信封。error 结构与 data 同层，前端只需判断 ok。"""
    return {
        "ok": bool(ok),
        "success": bool(ok),  # 兼容旧客户端判断
        "data": data if data is not None else {},
        "error": None if ok else (data or {}),
        "request_id": "R-" + uuid.uuid4().hex[:16],
        "server_time": iso(),
        "api_version": API_VERSION,
    }


def failure(code: str, *, message: str = "", detail: Any = None) -> dict[str, Any]:
    text = message or ERROR_MESSAGES.get(code, "请求未能完成。")
    return envelope(
        {"code": code, "message": text, "detail": detail or {}},
        ok=False,
    )


def _read_only(db_path: Path | str | None) -> sqlite3.Connection | None:
    if not db_path:
        return None
    path = Path(db_path)
    if not path.is_file():
        return None
    uri = "file:%s?mode=ro" % path.as_posix()
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _read_write(db_path: Path | str) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def _table_exists(conn: sqlite3.Connection | None, name: str) -> bool:
    if conn is None:
        return False
    try:
        return (
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
            ).fetchone()
            is not None
        )
    except sqlite3.Error:
        return False


def _columns(conn: sqlite3.Connection | None, table: str) -> set[str]:
    if conn is None:
        return set()
    try:
        return {str(row[1]) for row in conn.execute("PRAGMA table_info(%s)" % table)}
    except sqlite3.Error:
        return set()


def _json_loads(text: Any, default: Any) -> Any:
    if isinstance(text, (dict, list)):
        return text
    try:
        return json.loads(str(text or ""))
    except (ValueError, TypeError):
        return default


# --------------------------------------------------------------------------
# 绝对答题窗口
# --------------------------------------------------------------------------

_ANSWER_SCHEMA = """
CREATE TABLE IF NOT EXISTS answer_windows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id TEXT NOT NULL,
    school_name TEXT NOT NULL DEFAULT '',
    assignment_key TEXT NOT NULL,
    learning_day_key TEXT NOT NULL DEFAULT '',
    task_version INTEGER NOT NULL DEFAULT 0,
    limit_minutes INTEGER NOT NULL,
    started_at TEXT NOT NULL,
    deadline_at TEXT NOT NULL,
    extension_minutes INTEGER NOT NULL DEFAULT 0,
    extended_deadline_at TEXT,
    last_seen_at TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL,
    UNIQUE(student_id, assignment_key, learning_day_key)
)
"""

# 旧表按学习日唯一，保留原数据和旧客户端语义；新客户端按视频写独立表。
_VIDEO_ANSWER_SCHEMA = """
CREATE TABLE IF NOT EXISTS video_answer_windows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id TEXT NOT NULL,
    school_name TEXT NOT NULL DEFAULT '',
    assignment_key TEXT NOT NULL,
    learning_day_key TEXT NOT NULL DEFAULT '',
    video_id TEXT NOT NULL,
    task_version INTEGER NOT NULL DEFAULT 0,
    limit_minutes INTEGER NOT NULL,
    started_at TEXT NOT NULL,
    deadline_at TEXT NOT NULL,
    extension_minutes INTEGER NOT NULL DEFAULT 0,
    extended_deadline_at TEXT,
    last_seen_at TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL,
    UNIQUE(student_id, assignment_key, video_id)
)
"""


def _ensure_answer_schema(conn: sqlite3.Connection) -> None:
    conn.execute(_ANSWER_SCHEMA)
    conn.execute(_VIDEO_ANSWER_SCHEMA)
    columns = _columns(conn, "answer_windows")
    for name, ddl in (
        ("extension_minutes", "ALTER TABLE answer_windows ADD COLUMN extension_minutes INTEGER NOT NULL DEFAULT 0"),
        ("extended_deadline_at", "ALTER TABLE answer_windows ADD COLUMN extended_deadline_at TEXT"),
        ("status", "ALTER TABLE answer_windows ADD COLUMN status TEXT NOT NULL DEFAULT 'open'"),
    ):
        if name not in columns:
            conn.execute(ddl)


def _clamp_minutes(minutes: Any) -> int:
    try:
        value = int(float(minutes))
    except (TypeError, ValueError):
        return DEFAULT_ANSWER_MINUTES
    return max(MIN_ANSWER_MINUTES, min(MAX_ANSWER_MINUTES, value))


def _answer_view(row: sqlite3.Row, now: datetime) -> dict[str, Any]:
    started = parse_iso(row["started_at"]) or now
    deadline = parse_iso(row["extended_deadline_at"]) or parse_iso(row["deadline_at"]) or now
    remaining = max(0.0, (deadline - now).total_seconds())
    return {
        "student_id": row["student_id"],
        "school_name": row["school_name"] or "",
        "assignment_key": row["assignment_key"],
        "learning_day_key": row["learning_day_key"] or "",
        "video_id": row["video_id"] if "video_id" in row.keys() else "",
        "task_version": int(row["task_version"] or 0),
        "limit_minutes": int(row["limit_minutes"] or DEFAULT_ANSWER_MINUTES),
        "started_at": iso(started),
        "deadline_at": iso(deadline),
        "original_deadline_at": row["deadline_at"],
        "extension_minutes": int(row["extension_minutes"] or 0),
        "remaining_seconds": round(remaining, 3),
        "expired": remaining <= 0,
        "reused": True,
    }


def open_answer_window(
    db_path: Path | str,
    *,
    student_id: str,
    assignment_key: str,
    school_name: str = "",
    learning_day_key: str = "",
    video_id: str = "",
    task_version: int = 0,
    limit_minutes: Any = DEFAULT_ANSWER_MINUTES,
    now: datetime | None = None,
) -> dict[str, Any]:
    """第一次开启时落库；之后无论重开多少次都返回同一个窗口。"""
    moment = now or utc_now()
    minutes = _clamp_minutes(limit_minutes)
    student_id = str(student_id or "").strip()
    assignment_key = str(assignment_key or "").strip()
    if not student_id or not assignment_key:
        raise ValueError("student_id and assignment_key are required")
    video_id = str(video_id or "").strip()
    table = "video_answer_windows" if video_id else "answer_windows"
    scope_sql = "video_id = ?" if video_id else "learning_day_key = ?"
    scope_value = video_id or (learning_day_key or "")
    with _read_write(db_path) as conn:
        _ensure_answer_schema(conn)
        row = conn.execute(
            f"SELECT * FROM {table} WHERE student_id = ? AND assignment_key = ? AND {scope_sql}",
            (student_id, assignment_key, scope_value),
        ).fetchone()
        if row is not None:
            conn.execute(
                f"UPDATE {table} SET last_seen_at = ? WHERE id = ?",
                (iso(moment), row["id"]),
            )
            conn.commit()
            return _answer_view(row, moment)

        started = iso(moment)
        deadline = iso(moment + timedelta(minutes=minutes))
        fields = "student_id, school_name, assignment_key, learning_day_key, "
        values: tuple[Any, ...] = (student_id, str(school_name or "").strip(), assignment_key, learning_day_key or "")
        if video_id:
            fields += "video_id, "
            values += (video_id,)
        fields += "task_version, limit_minutes, started_at, deadline_at, created_at"
        values += (int(task_version or 0), minutes, started, deadline, started)
        placeholders = ", ".join("?" for _ in values)
        conn.execute(f"INSERT INTO {table} ({fields}) VALUES ({placeholders})", values)
        conn.commit()
        row = conn.execute(
            f"SELECT * FROM {table} WHERE student_id = ? AND assignment_key = ? AND {scope_sql}",
            (student_id, assignment_key, scope_value),
        ).fetchone()
    view = _answer_view(row, moment)
    view["reused"] = False
    return view


def get_answer_window(
    db_path: Path | str,
    *,
    student_id: str,
    assignment_key: str,
    learning_day_key: str = "",
    video_id: str = "",
    now: datetime | None = None,
) -> dict[str, Any] | None:
    moment = now or utc_now()
    conn = _read_only(db_path)
    video_id = str(video_id or "").strip()
    table = "video_answer_windows" if video_id else "answer_windows"
    if conn is None or not _table_exists(conn, table):
        if conn is not None:
            conn.close()
        return None
    try:
        row = conn.execute(
            f"SELECT * FROM {table} WHERE student_id = ? AND assignment_key = ? AND {'video_id' if video_id else 'learning_day_key'} = ?",
            (student_id, str(assignment_key or ""), video_id or (learning_day_key or "")),
        ).fetchone()
    finally:
        conn.close()
    return _answer_view(row, moment) if row is not None else None


def extend_answer_window(
    db_path: Path | str,
    *,
    student_id: str,
    assignment_key: str,
    learning_day_key: str = "",
    video_id: str = "",
    extra_minutes: int = 20,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """教师批准补做时延长窗口，只在原到期时间基础上叠加一次。"""
    moment = now or utc_now()
    extra = max(1, min(MAX_ANSWER_MINUTES, int(extra_minutes or 0)))
    video_id = str(video_id or "").strip()
    table = "video_answer_windows" if video_id else "answer_windows"
    with _read_write(db_path) as conn:
        _ensure_answer_schema(conn)
        row = conn.execute(
            f"SELECT * FROM {table} WHERE student_id = ? AND assignment_key = ? AND {'video_id' if video_id else 'learning_day_key'} = ?",
            (student_id, str(assignment_key or ""), video_id or (learning_day_key or "")),
        ).fetchone()
        if row is None:
            return None
        base = parse_iso(row["extended_deadline_at"]) or parse_iso(row["deadline_at"]) or moment
        extended = iso(max(base, moment) + timedelta(minutes=extra))
        conn.execute(
            f"""
            UPDATE {table}
            SET extension_minutes = extension_minutes + ?, extended_deadline_at = ?, status = 'extended'
            WHERE id = ?
            """,
            (extra, extended, row["id"]),
        )
        conn.commit()
        fresh = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (row["id"],)).fetchone()
    return _answer_view(fresh, moment)


# --------------------------------------------------------------------------
# 作业与身份读取（只读 Django 库）
# --------------------------------------------------------------------------

def load_personal_deadline(
    django_db: Path | str | None,
    *,
    school_name: str,
    student_name: str,
    assignment_key: str,
) -> datetime | None:
    """个人截止时间（dashboard_studentdeadline，kind='assignment'）；没有返回 None。"""
    conn = _read_only(django_db)
    if conn is None or not _table_exists(conn, "dashboard_studentdeadline"):
        if conn is not None:
            conn.close()
        return None
    try:
        row = conn.execute(
            """SELECT deadline_at FROM dashboard_studentdeadline
               WHERE kind = 'assignment' AND target_key = ?
               AND school_name = ? AND student_name = ? LIMIT 1""",
            (str(assignment_key or ""), str(school_name or "").strip(), str(student_name or "").strip()),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    return parse_iso(row["deadline_at"])


def load_assignment(django_db: Path | str | None, assignment_key: str) -> dict[str, Any] | None:
    conn = _read_only(django_db)
    if conn is None or not _table_exists(conn, "dashboard_assignment"):
        if conn is not None:
            conn.close()
        return None
    try:
        columns = _columns(conn, "dashboard_assignment")
        if "assignment_id" not in columns:
            return None
        row = conn.execute(
            "SELECT * FROM dashboard_assignment WHERE assignment_id = ? LIMIT 1",
            (str(assignment_key or ""),),
        ).fetchone()
        if row is None:
            return None
        data = {key: row[key] for key in row.keys()}
    finally:
        conn.close()

    assignment = {
        "assignment_key": str(data.get("assignment_id") or ""),
        "pk": int(data.get("id") or 0),
        "title": str(data.get("title") or ""),
        "school_name": str(data.get("school_name") or ""),
        "status": str(data.get("status") or ""),
        "task_version": int(data.get("task_version") or 1),
        "opens_at": str(data.get("opens_at") or ""),
        "deadline_at": str(data.get("deadline_at") or ""),
        "min_learning_seconds": int(data.get("min_learning_seconds") or 0),
        "self_check_pass_score": int(data.get("self_check_pass_score") or 70),
        "required_videos": _json_loads(data.get("required_videos"), []),
        "fields_schema": _json_loads(data.get("fields_schema"), {}),
        "rubric": _json_loads(data.get("rubric"), {}),
    }
    assignment["group_ids"], assignment["group_names"] = _assignment_groups(conn=None, django_db=django_db, assignment_pk=assignment["pk"])
    return assignment


def _assignment_groups(*, conn, django_db: Path | str | None, assignment_pk: int) -> tuple[list[int], list[str]]:
    link = _read_only(django_db)
    if link is None:
        return [], []
    try:
        if not _table_exists(link, "dashboard_assignment_target_groups"):
            return [], []
        rows = link.execute(
            """
            SELECT g.id, g.name FROM dashboard_assignment_target_groups AS m
            JOIN dashboard_studentgroup AS g ON g.id = m.studentgroup_id
            WHERE m.assignment_id = ? AND g.is_active = 1
            """,
            (int(assignment_pk),),
        ).fetchall()
        return [int(row[0]) for row in rows], [str(row[1]) for row in rows]
    except sqlite3.Error:
        return [], []
    finally:
        link.close()


def load_student_profile(django_db: Path | str | None, *, school_name: str, student_name: str) -> dict[str, Any] | None:
    conn = _read_only(django_db)
    if conn is None or not _table_exists(conn, "accounts_profile"):
        if conn is not None:
            conn.close()
        return None
    try:
        row = conn.execute(
            """
            SELECT user_id, school_name, student_name FROM accounts_profile
            WHERE school_name = ? AND student_name = ? LIMIT 1
            """,
            (str(school_name or "").strip(), str(student_name or "").strip()),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    return {
        "user_id": int(row["user_id"]),
        "school_name": str(row["school_name"] or ""),
        "student_name": str(row["student_name"] or ""),
    }


def _latest_review_result(db_path: Path | str | None, *, school_name: str, assignment_key: str, student_id: str, learning_day_key: str = "") -> dict[str, Any] | None:
    conn = _read_only(db_path)
    if conn is None or not _table_exists(conn, "review_results"):
        if conn is not None:
            conn.close()
        return None
    try:
        clause = "same = current.assignment_key"
        if learning_day_key:
            clause += " AND same.learning_day_key = current.learning_day_key"
        row = conn.execute(
            f"""
            SELECT * FROM review_results AS current
            WHERE current.assignment_key = ?
              AND (current.student_id = ? OR (current.school_name = ? AND current.student_name = ?))
            ORDER BY current.id DESC LIMIT 1
            """,
            (str(assignment_key or ""), str(student_id or ""), str(school_name or ""), str(student_id or "")),
        ).fetchone()
        if row is None:
            return None
        data = {key: row[key] for key in row.keys()}
    finally:
        conn.close()
    return {
        "score": float(data.get("score") or 0),
        "max_score": float(data.get("max_score") or 0),
        "status": str(data.get("status") or ""),
        "issues": _json_loads(data.get("issues_json"), []),
        "checked_at": str(data.get("checked_at") or ""),
        "summary": str(data.get("summary") or ""),
        "learning_day_key": str(data.get("learning_day_key") or ""),
        "submission_id": "",
    }


def _latest_submission(db_path: Path | str | None, *, assignment_key: str, student_id: str, learning_day_key: str = "") -> dict[str, Any] | None:
    conn = _read_only(db_path)
    if conn is None or not _table_exists(conn, "submissions"):
        if conn is not None:
            conn.close()
        return None
    try:
        sql = "SELECT * FROM submissions WHERE assignment_key = ? AND student_id = ?"
        params: list[Any] = [str(assignment_key or ""), str(student_id or "")]
        if learning_day_key:
            sql += " AND learning_day_key = ?"
            params.append(learning_day_key)
        sql += " ORDER BY version DESC, id DESC LIMIT 1"
        row = conn.execute(sql, params).fetchone()
        if row is None:
            return None
        data = {key: row[key] for key in row.keys()}
    finally:
        conn.close()
    return {
        "submission_id": str(data.get("submission_id") or ""),
        "version": int(data.get("version") or 1),
        "status": str(data.get("status") or ""),
        "received_at": str(data.get("received_at") or ""),
        "school_name": str(data.get("school_name") or ""),
        "learning_day_key": str(data.get("learning_day_key") or ""),
    }


def _latest_teacher_feedback(django_db: Path | str | None, *, assignment_key: str, student_name: str, school_name: str) -> dict[str, Any] | None:
    conn = _read_only(django_db)
    if conn is None or not _table_exists(conn, "dashboard_teacherfeedback"):
        if conn is not None:
            conn.close()
        return None
    try:
        columns = _columns(conn, "dashboard_teacherfeedback")
        row = conn.execute(
            """
            SELECT * FROM dashboard_teacherfeedback
            WHERE assignment_key = ? AND school_name = ? AND student_name = ?
            ORDER BY created_at DESC, id DESC LIMIT 1
            """,
            (str(assignment_key or ""), str(school_name or ""), str(student_name or "")),
        ).fetchone()
        if row is None:
            return None
        data = {key: row[key] for key in row.keys()}
    finally:
        conn.close()
    for optional in ("redo_deadline_at", "redo_max_attempts", "redo_allowed", "redo_note", "redo_attempt"):
        if optional not in columns:
            data.setdefault(optional, None)
    return {
        "decision": str(data.get("decision") or ""),
        "comment": str(data.get("comment") or ""),
        "teacher_score": data.get("teacher_score"),
        "ai_weight_percent": data.get("ai_weight_percent"),
        "final_score": data.get("final_score"),
        "created_at": str(data.get("created_at") or ""),
        "reviewer_id": data.get("reviewer_id"),
        "redo_allowed": bool(data.get("redo_allowed")) if data.get("redo_allowed") is not None else str(data.get("decision") or "") == "returned",
        "redo_deadline_at": str(data.get("redo_deadline_at") or ""),
        "redo_max_attempts": data.get("redo_max_attempts"),
        "redo_note": str(data.get("redo_note") or ""),
    }


def _video_status(learning_db: Path | str | None, *, student_id: str, assignment_key: str, required_seconds: int) -> dict[str, Any]:
    conn = _read_only(learning_db)
    if conn is None or not _table_exists(conn, "learning_sessions"):
        if conn is not None:
            conn.close()
        return {
            "effective_seconds": 0.0,
            "required_seconds": float(required_seconds or 0),
            "remaining_seconds": round(float(required_seconds or 0), 1),
            "met": float(required_seconds or 0) <= 0,
        }
    try:
        row = conn.execute(
            """
            SELECT MAX(effective_seconds) AS effective FROM learning_sessions
            WHERE student_id = ? AND (assignment_key = ? OR ? = '')
            """,
            (str(student_id or ""), str(assignment_key or ""), str(assignment_key or "")),
        ).fetchone()
        effective = float(row["effective"] or 0) if row is not None else 0.0
    except sqlite3.Error:
        effective = 0.0
    finally:
        conn.close()
    required = float(required_seconds or 0)
    return {
        "effective_seconds": round(effective, 1),
        "required_seconds": required,
        "remaining_seconds": round(max(0.0, required - effective), 1),
        "met": effective >= required,
    }


# --------------------------------------------------------------------------
# 任务诊断
# --------------------------------------------------------------------------

BLOCK = "block"
WARN = "warn"
INFO = "info"


def _blocker(code: str, *, level: str = BLOCK, title: str = "", detail: str = "", fix: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "code": code,
        "level": level,
        "title": title or ERROR_MESSAGES.get(code, code),
        "detail": detail,
        "fix": fix or {},
    }


def diagnose(
    *,
    review_db: Path | str | None,
    django_db: Path | str | None,
    learning_db: Path | str | None,
    student_id: str,
    school_name: str,
    student_name: str = "",
    assignment_key: str,
    learning_day_key: str = "",
    now: datetime | None = None,
) -> dict[str, Any]:
    """返回“能不能交、差在哪、点哪里去补”的结构化结论。"""
    moment = now or utc_now()
    blockers: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    assignment = load_assignment(django_db, assignment_key)
    threshold = int((assignment or {}).get("self_check_pass_score") or DEFAULT_SELF_CHECK_THRESHOLD)
    required_seconds = int((assignment or {}).get("min_learning_seconds") or 0)
    status = str((assignment or {}).get("status") or "")

    if assignment is None:
        # 作业本身查不到时也要把窗口、学习时长、自查结果一起给出来，
        # 否则学生只能看到一个“找不到作业”，无从判断卡在哪一步。
        blockers.append(_blocker("ASSIGNMENT_NOT_FOUND", fix={"action": "contact_teacher"}))
    else:
        opens_at = parse_iso(assignment["opens_at"])
        deadline = parse_iso(assignment["deadline_at"])
        personal = load_personal_deadline(
            django_db,
            school_name=school_name,
            student_name=(student_name or student_id),
            assignment_key=assignment_key,
        )
        if personal is not None:
            deadline = personal
        if status not in {"published", "closed"}:
            blockers.append(_blocker("ASSIGNMENT_NOT_FOUND", detail="当前状态：%s" % status,
                                     fix={"action": "contact_teacher"}))
        if opens_at and moment < opens_at:
            blockers.append(
                _blocker("ASSIGNMENT_NOT_OPEN", detail="%s 开放" % opens_at.astimezone().strftime("%m-%d %H:%M"),
                         fix={"action": "wait", "at": iso(opens_at)})
            )
        if status == "closed":
            blockers.append(_blocker("ASSIGNMENT_CLOSED", fix={"action": "contact_teacher"}))
        elif deadline and moment > deadline:
            blockers.append(
                _blocker("ASSIGNMENT_DEADLINE_PASSED", detail="截止于 %s" % deadline.astimezone().strftime("%m-%d %H:%M"),
                         fix={"action": "contact_teacher"})
            )

    videos = _video_status(
        learning_db,
        student_id=student_id,
        assignment_key=assignment_key,
        required_seconds=required_seconds,
    )
    if required_seconds and not videos["met"]:
        blockers.append(
            _blocker(
                "MIN_LEARNING_TIME_NOT_MET",
                detail="还需要 %.0f 分钟有效学习" % (videos["remaining_seconds"] / 60),
                fix={"action": "open_video", "remaining_seconds": videos["remaining_seconds"]},
            )
        )

    window = get_answer_window(
        review_db,
        student_id=student_id,
        assignment_key=assignment_key,
        learning_day_key=learning_day_key,
        now=moment,
    )
    if window is not None and window["expired"]:
        # 20 分钟只限制「作答/保存」，不限制提交（与客户端 ensure_learning_window_open 对齐）。
        # 这里降级为 warn：仍会在诊断列表里提示「已用完、不能再改」，但不参与
        # can_submit 判定，否则多视频场景下先看完的视频会让整份作业永远交不上去。
        blockers.append(
            _blocker(
                "ANSWER_WINDOW_EXPIRED",
                level=WARN,
                detail="本学习日 %d 分钟作答时间已用完，答案已冻结（不能再改）；已保存内容仍可提交"
                % window["limit_minutes"],
                fix={"action": "request_extension", "deadline_at": window["deadline_at"]},
            )
        )

    review = _latest_review_result(
        review_db,
        school_name=school_name,
        assignment_key=assignment_key,
        student_id=student_id,
        learning_day_key=learning_day_key,
    )
    self_check = None
    if review is None:
        blockers.append(_blocker("SELF_CHECK_NOT_RUN", fix={"action": "run_self_check"}))
    else:
        percent = (100.0 * review["score"] / review["max_score"]) if review["max_score"] else 0.0
        self_check = {
            "score": review["score"],
            "max_score": review["max_score"],
            "percent": round(percent, 1),
            "status": review["status"],
            "checked_at": review["checked_at"],
            "issues": review["issues"],
            "threshold": threshold,
        }
        if review["status"] in {"error", "self_check_error"}:
            blockers.append(_blocker("TECH_ERROR", fix={"action": "run_self_check"}))
        elif review["status"] in {"needs_manual_review", "self_check_warning"}:
            blockers.append(_blocker("MANUAL_REVIEW_REQUIRED", fix={"action": "contact_teacher"}))
        elif percent + 1e-6 < threshold:
            blockers.append(
                _blocker(
                    "SELF_CHECK_BELOW_THRESHOLD",
                    detail="%d 分 / 通过线 %d 分" % (round(percent), threshold),
                    fix={"action": "revise_answer", "gap": round(threshold - percent, 1)},
                )
            )

    teacher = _latest_teacher_feedback(
        django_db,
        assignment_key=assignment_key,
        student_name=student_name or student_id,
        school_name=school_name,
    )
    submission = _latest_submission(review_db, assignment_key=assignment_key, student_id=student_id, learning_day_key=learning_day_key)
    if teacher and teacher["decision"] == "returned":
        redo_note = teacher.get("redo_note") or teacher.get("comment") or ""
        redo_deadline = parse_iso(teacher.get("redo_deadline_at"))
        resubmitted = bool(
            submission and teacher.get("created_at") and submission["received_at"] > teacher["created_at"]
        )
        if not resubmitted:
            if redo_deadline and moment > redo_deadline:
                blockers.append(_blocker("REDO_DEADLINE_PASSED", detail="补做截止 %s" % redo_deadline.astimezone().strftime("%m-%d %H:%M"),
                                         fix={"action": "contact_teacher"}))
            else:
                blockers.append(
                    _blocker(
                        "TEACHER_RETURNED",
                        detail=redo_note or teacher["comment"],
                        fix={"action": "open_redo", "note": redo_note, "deadline_at": teacher.get("redo_deadline_at") or ""},
                    )
                )

    if submission and submission["status"] == "received":
        warnings.append(_blocker("ALREADY_SUBMITTED", level=INFO, title="本学习日已提交",
                                 detail="提交编号 %s（第 %d 版），可继续更新" % (submission["submission_id"], submission["version"])))

    can_submit = not any(item["level"] == BLOCK for item in blockers)
    assignment_view = None
    if assignment is not None:
        assignment_view = {
            "assignment_key": assignment["assignment_key"],
            "title": assignment["title"],
            "school_name": assignment["school_name"],
            "task_version": assignment["task_version"],
            "self_check_pass_score": assignment["self_check_pass_score"],
            "min_learning_seconds": assignment["min_learning_seconds"],
            "deadline_at": assignment["deadline_at"],
            "status": status,
        }
    return {
        "can_submit": can_submit,
        "blockers": blockers,
        "warnings": warnings,
        "assignment": assignment_view,
        "answer_window": window,
        "videos": videos,
        "self_check": self_check,
        "teacher": teacher,
        "submission": submission,
    }


# --------------------------------------------------------------------------
# 提交追踪
# --------------------------------------------------------------------------

STAGE_LABELS = {
    "local_saved": "本地已保存",
    "self_checked": "自查完成",
    "queued": "等待上传",
    "uploading": "上传中",
    "server_received": "服务器已接收",
    "teacher_pending": "教师待审核",
    "teacher_scored": "教师已评分",
    "returned": "已退回修改",
}


def tracking(
    *,
    review_db: Path | str | None,
    django_db: Path | str | None,
    student_id: str,
    school_name: str,
    student_name: str = "",
    assignment_key: str,
    learning_day_key: str = "",
) -> dict[str, Any]:
    """把“服务器收到没有 / 老师处理没有 / 最终多少分”讲清楚。"""
    submission = _latest_submission(review_db, assignment_key=assignment_key, student_id=student_id, learning_day_key=learning_day_key)
    review = _latest_review_result(review_db, school_name=school_name, assignment_key=assignment_key, student_id=student_id, learning_day_key=learning_day_key)
    teacher = _latest_teacher_feedback(django_db, assignment_key=assignment_key, student_name=student_name or student_id, school_name=school_name)

    steps: list[dict[str, Any]] = []
    if submission:
        steps.append({"key": "server_received", "label": STAGE_LABELS["server_received"], "state": "done", "at": submission["received_at"],
                      "note": "提交编号 %s · 第 %d 版" % (submission["submission_id"], submission["version"])})
    else:
        steps.append({"key": "server_received", "label": STAGE_LABELS["server_received"], "state": "pending", "at": "", "note": "还没有上传到服务器"})

    if review:
        steps.append({"key": "self_checked", "label": STAGE_LABELS["self_checked"], "state": "done", "at": review["checked_at"],
                      "note": "%s 分" % review["score"]})
    else:
        steps.append({"key": "self_checked", "label": STAGE_LABELS["self_checked"], "state": "pending", "at": "", "note": "尚未自查"})

    if teacher:
        decision = teacher["decision"]
        if decision == "returned":
            steps.append({"key": "returned", "label": STAGE_LABELS["returned"], "state": "current", "at": teacher["created_at"],
                          "note": teacher.get("redo_note") or teacher["comment"] or "老师要求修改"})
        else:
            steps.append({"key": "teacher_pending", "label": STAGE_LABELS["teacher_pending"], "state": "done", "at": teacher["created_at"],
                          "note": "教师已处理"})
        final = teacher.get("final_score")
        steps.append({
            "key": "teacher_scored",
            "label": STAGE_LABELS["teacher_scored"],
            "state": "done" if final is not None else "pending",
            "at": teacher["created_at"] if final is not None else "",
            "note": ("最终成绩 %.1f" % float(final)) if final is not None else "等待评分",
        })
    else:
        steps.append({"key": "teacher_pending", "label": STAGE_LABELS["teacher_pending"], "state": "current" if submission else "pending",
                      "at": "", "note": "已送达，等待老师处理" if submission else "尚未送达"})
        steps.append({"key": "teacher_scored", "label": STAGE_LABELS["teacher_scored"], "state": "pending", "at": "", "note": "等待评分"})

    # key 与 code 并存：老前端读 key，新前端与联调契约读 code。
    for step in steps:
        step.setdefault("code", step.get("key", ""))

    return {
        "submission": submission,
        "review": None if review is None else {"score": review["score"], "max_score": review["max_score"], "status": review["status"], "checked_at": review["checked_at"]},
        "teacher": teacher,
        "steps": steps,
        "final_score": (teacher or {}).get("final_score"),
        "settled": bool(teacher and teacher.get("final_score") is not None and teacher["decision"] != "returned"),
    }


# --------------------------------------------------------------------------
# 退回补做
# --------------------------------------------------------------------------

# ==== v0.7.2 补做次数消费 begin ====
def _ledger_moment(text: Any) -> datetime | None:
    """解析提交台账 ``submissions.received_at``。

    receiver 用 ``now_text()`` 写的是「本地时间、不带时区」的字符串，
    而 ``parse_iso()`` 把无时区一律当 UTC —— 两者直接比较会整体偏一个
    时区差（东八区就是 8 小时），把「退回前的提交」误判成「退回后的补做」。
    所以这里无时区的按本机时区解释，再统一转成 UTC 比较。
    """
    raw = str(text or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                parsed = datetime.strptime(raw, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed.astimezone(timezone.utc)


def _submission_stamps(
    review_db: Path | str | None,
    *,
    assignment_key: str,
    student_id: str,
    after: datetime | None,
) -> list[str]:
    """返回 ``after`` 之后该学生在这份作业上的提交编号（按时间升序）。

    补做次数的权威来源是提交台账：学生真的传了新内容，就会多一条
    ``submissions`` 记录。相比客户端本地计数，它不怕清缓存、换机、重装。
    """
    conn = _read_only(review_db)
    if conn is None:
        return []
    try:
        if not _table_exists(conn, "submissions"):
            return []
        columns = _columns(conn, "submissions")
        if "assignment_key" not in columns or "student_id" not in columns or "received_at" not in columns:
            return []
        rows = conn.execute(
            """
            SELECT submission_id, received_at, version
            FROM submissions
            WHERE assignment_key = ? AND student_id = ?
            ORDER BY version, id
            """,
            (str(assignment_key or ""), str(student_id or "")),
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    stamps: list[str] = []
    for row in rows:
        moment = _ledger_moment(row["received_at"])
        if moment is None:
            continue
        if after is not None and moment <= after:
            continue
        stamps.append(str(row["submission_id"] or "") or "v%s" % (row["version"],))
    return stamps


def _redo_attempts_recorded(django_db: Path | str | None, feedback_id: Any) -> list[str]:
    """读取 ``dashboard_redoattempt`` 里该条退回记录已登记的补做编号。"""
    conn = _read_only(django_db)
    if conn is None:
        return []
    try:
        if not _table_exists(conn, "dashboard_redoattempt"):
            return []
        rows = conn.execute(
            "SELECT attempt_no, submission_id FROM dashboard_redoattempt ORDER BY attempt_no"
            if feedback_id in (None, "")
            else "SELECT attempt_no, submission_id FROM dashboard_redoattempt WHERE feedback_id = ? ORDER BY attempt_no",
            () if feedback_id in (None, "") else (int(feedback_id),),
        ).fetchall()
    except (sqlite3.Error, TypeError, ValueError):
        return []
    finally:
        conn.close()
    return [str(row["submission_id"] or "") or "#%s" % (row["attempt_no"],) for row in rows]


def record_redo_attempt(
    django_db: Path | str | None,
    *,
    school_name: str,
    student_name: str,
    student_id: str = "",
    assignment_key: str = "",
    submission_id: str = "",
    learning_day_key: str = "",
) -> dict[str, Any]:
    """学生补做提交成功后，占用一次补做次数。

    只在「该作业最新一条反馈是 returned、允许补做、次数未用尽」时写入。
    重复提交靠 ``submission_id`` 去重，并发靠 ``feedback + attempt_no``
    唯一约束兜底。任何异常都不上抛——占用失败不该让学生交不上作业。
    """
    result: dict[str, Any] = {"recorded": False, "reason": ""}
    if not django_db:
        result["reason"] = "no_db"
        return result
    if not str(school_name or "").strip() or not str(student_name or "").strip():
        result["reason"] = "no_identity"
        return result
    try:
        conn = _read_write(django_db)
    except (sqlite3.Error, OSError):
        result["reason"] = "db_unavailable"
        return result
    try:
        if not _table_exists(conn, "dashboard_teacherfeedback") or not _table_exists(conn, "dashboard_redoattempt"):
            result["reason"] = "table_missing"
            return result
        columns = _columns(conn, "dashboard_teacherfeedback")
        attempts_expr = "f.redo_max_attempts" if "redo_max_attempts" in columns else "1"
        allowed_expr = "f.redo_allowed" if "redo_allowed" in columns else "1"
        row = conn.execute(
            f"""
            SELECT f.id AS feedback_id, f.decision,
                   {attempts_expr} AS redo_max_attempts, {allowed_expr} AS redo_allowed
            FROM dashboard_teacherfeedback AS f
            WHERE f.assignment_key = ? AND f.school_name = ? AND f.student_name = ?
              AND NOT EXISTS (
                  SELECT 1 FROM dashboard_teacherfeedback AS newer
                  WHERE newer.assignment_key = f.assignment_key
                    AND newer.school_name = f.school_name
                    AND newer.student_name = f.student_name
                    AND (newer.created_at > f.created_at
                         OR (newer.created_at = f.created_at AND newer.id > f.id))
              )
            ORDER BY f.created_at DESC, f.id DESC LIMIT 1
            """,
            (str(assignment_key or ""), str(school_name or ""), str(student_name or "")),
        ).fetchone()
        if row is None or str(row["decision"] or "") != "returned":
            result["reason"] = "no_returned_feedback"
            return result
        if row["redo_allowed"] is not None and not int(row["redo_allowed"] or 0):
            result["reason"] = "redo_not_allowed"
            return result
        feedback_id = int(row["feedback_id"])
        try:
            max_attempts = max(1, int(row["redo_max_attempts"] or 1))
        except (TypeError, ValueError):
            max_attempts = 1
        if submission_id:
            duplicate = conn.execute(
                "SELECT 1 FROM dashboard_redoattempt WHERE feedback_id = ? AND submission_id = ? LIMIT 1",
                (feedback_id, str(submission_id)),
            ).fetchone()
            if duplicate is not None:
                result.update({"recorded": False, "reason": "duplicate", "feedback_id": feedback_id})
                return result
        used_row = conn.execute(
            "SELECT COUNT(*) AS used FROM dashboard_redoattempt WHERE feedback_id = ?",
            (feedback_id,),
        ).fetchone()
        used = int(used_row["used"] or 0) if used_row is not None else 0
        if used >= max_attempts:
            result.update(
                {
                    "recorded": False,
                    "reason": "exhausted",
                    "feedback_id": feedback_id,
                    "attempts_used": used,
                    "redo_max_attempts": max_attempts,
                }
            )
            return result
        conn.execute(
            """
            INSERT INTO dashboard_redoattempt (
                feedback_id, student_id, student_ref, school_name, student_name,
                assignment_key, learning_day_key, attempt_no, submission_id, created_at
            ) VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                feedback_id,
                str(student_id or ""),
                str(school_name or ""),
                str(student_name or ""),
                str(assignment_key or ""),
                str(learning_day_key or ""),
                used + 1,
                str(submission_id or ""),
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        conn.commit()
        result.update(
            {
                "recorded": True,
                "reason": "recorded",
                "feedback_id": feedback_id,
                "attempt_no": used + 1,
                "attempts_used": used + 1,
                "redo_max_attempts": max_attempts,
                "attempts_left": max(0, max_attempts - used - 1),
            }
        )
        return result
    except sqlite3.IntegrityError:
        result["reason"] = "duplicate"
        return result
    except sqlite3.Error as exc:
        result.update({"reason": "db_error", "detail": str(exc)})
        return result
    finally:
        try:
            conn.close()
        except sqlite3.Error:
            pass


# ==== v0.7.2 补做次数消费 end ====


def redo_tasks(
    *,
    review_db: Path | str | None,
    django_db: Path | str | None,
    student_id: str,
    school_name: str,
    student_name: str = "",
    now: datetime | None = None,
) -> dict[str, Any]:
    moment = now or utc_now()
    conn = _read_only(django_db)
    items: list[dict[str, Any]] = []
    if conn is None or not _table_exists(conn, "dashboard_teacherfeedback"):
        if conn is not None:
            conn.close()
        return {"items": items, "count": 0, "todo_count": 0, "exhausted_count": 0}
    try:
        columns = _columns(conn, "dashboard_teacherfeedback")
        redo_deadline = "f.redo_deadline_at" if "redo_deadline_at" in columns else "NULL"
        redo_note = "f.redo_note" if "redo_note" in columns else "''"
        redo_attempts = "f.redo_max_attempts" if "redo_max_attempts" in columns else "1"
        redo_allowed = "f.redo_allowed" if "redo_allowed" in columns else "1"
        rows = conn.execute(
            f"""
            SELECT f.id AS feedback_id, f.assignment_key, f.assignment_name, f.comment, f.created_at,
                   f.final_score, {redo_deadline} AS redo_deadline_at, {redo_note} AS redo_note,
                   {redo_attempts} AS redo_max_attempts, {redo_allowed} AS redo_allowed
            FROM dashboard_teacherfeedback AS f
            WHERE f.school_name = ? AND (f.student_name = ? OR f.student_id = ?)
              AND f.decision = 'returned'
              AND NOT EXISTS (
                  SELECT 1 FROM dashboard_teacherfeedback AS newer
                  WHERE newer.assignment_key = f.assignment_key
                    AND newer.school_name = f.school_name
                    AND newer.student_name = f.student_name
                    AND (newer.created_at > f.created_at
                         OR (newer.created_at = f.created_at AND newer.id > f.id))
              )
            ORDER BY f.created_at DESC
            """,
            (str(school_name or ""), str(student_name or ""), str(student_id or "")),
        ).fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        conn.close()

    for row in rows:
        key = str(row["assignment_key"] or "")
        returned_at = parse_iso(row["created_at"])
        # 记账表保证审计可查，提交台账兜住漏登记（老数据、写入失败），取大不取小。
        recorded = _redo_attempts_recorded(django_db, row["feedback_id"])
        stamps = _submission_stamps(review_db, assignment_key=key, student_id=student_id, after=returned_at)
        used = max(len(recorded), len(stamps))
        try:
            max_attempts = max(1, int(row["redo_max_attempts"] or 1))
        except (TypeError, ValueError):
            max_attempts = 1
        allowed = True if row["redo_allowed"] is None else bool(int(row["redo_allowed"] or 0))
        deadline = parse_iso(row["redo_deadline_at"])
        expired = bool(deadline and moment > deadline)
        exhausted = used >= max_attempts
        resubmitted = used > 0
        # 状态描述的是「学生还需要做什么」。已经重交了就是在等老师处理，
        # 这时候哪怕过了截止或次数用尽，也不该显示成"已过期/次数用完"。
        if resubmitted:
            status = "resubmitted"
        elif exhausted:
            status = "exhausted"
        elif expired:
            status = "expired"
        else:
            status = "todo"
        items.append({
            "assignment_key": key,
            "assignment_name": str(row["assignment_name"] or ""),
            "reason": str(row["redo_note"] or row["comment"] or ""),
            "returned_at": str(row["created_at"] or ""),
            "redo_deadline_at": str(row["redo_deadline_at"] or ""),
            "redo_note": str(row["redo_note"] or ""),
            "redo_allowed": allowed,
            "redo_expired": expired,
            "resubmitted": resubmitted,
            "redo_max_attempts": max_attempts,
            "attempt_no": used,
            "attempts_used": used,
            "attempts_left": max(0, max_attempts - used),
            "exhausted": exhausted,
            "can_redo": bool(allowed and not expired and not exhausted),
            "status": status,
            "last_score": row["final_score"],
        })
    return {
        "items": items,
        "count": len(items),
        "todo_count": sum(1 for item in items if item["status"] == "todo"),
        "exhausted_count": sum(1 for item in items if item["status"] == "exhausted"),
    }


# --------------------------------------------------------------------------
# 评分完整回流（AI 分 / 教师分 / 权重 / 最终分 / 教师姓名 / 评语 / 更新时间）
# --------------------------------------------------------------------------

def _teacher_display_name(conn: sqlite3.Connection, reviewer_id: Any) -> str:
    """从 auth_user 取教师显示名；取不到就退回空串，前端显示“任课教师”。"""
    if reviewer_id in (None, ""):
        return ""
    if not _table_exists(conn, "auth_user"):
        return ""
    try:
        row = conn.execute(
            "SELECT first_name, last_name, username FROM auth_user WHERE id = ?",
            (int(reviewer_id),),
        ).fetchone()
    except (sqlite3.Error, TypeError, ValueError):
        return ""
    if row is None:
        return ""
    keys = row.keys()
    last = str(row["last_name"] or "").strip()
    first = str(row["first_name"] or "").strip()
    if last and first:
        # 中文姓名直接相连（李晓明），西文姓名保留空格（Li Xiaoming）。
        joiner = "" if any("\u4e00" <= ch <= "\u9fff" for ch in last + first) else " "
        return f"{last}{joiner}{first}"
    if last or first:
        return last or first
    return str(row["username"] or "").strip() if "username" in keys else ""


def grade(
    *,
    review_db: Path | str | None,
    django_db: Path | str | None,
    student_id: str,
    school_name: str,
    student_name: str = "",
    assignment_key: str,
    learning_day_key: str = "",
) -> dict[str, Any]:
    """一份可以直接渲染的评分卡：学生看得见每一项分是怎么来的。"""
    ai = _latest_review_result(
        review_db,
        school_name=school_name,
        assignment_key=assignment_key,
        student_id=student_id,
        learning_day_key=learning_day_key,
    )
    feedback: dict[str, Any] = {}
    teacher_name = ""
    conn = _read_only(django_db)
    if conn is not None and _table_exists(conn, "dashboard_teacherfeedback"):
        try:
            columns = _columns(conn, "dashboard_teacherfeedback")
            redo_note = "f.redo_note" if "redo_note" in columns else "''"
            redo_deadline = "f.redo_deadline_at" if "redo_deadline_at" in columns else "NULL"
            row = conn.execute(
                f"""
                SELECT f.*, {redo_note} AS redo_note_value, {redo_deadline} AS redo_deadline_value
                FROM dashboard_teacherfeedback AS f
                WHERE f.assignment_key = ? AND f.school_name = ?
                  AND (f.student_name = ? OR f.student_id = ?)
                ORDER BY f.created_at DESC, f.id DESC LIMIT 1
                """,
                (
                    str(assignment_key or ""),
                    str(school_name or ""),
                    str(student_name or student_id or ""),
                    str(student_id or ""),
                ),
            ).fetchone()
            if row is not None:
                data = {key: row[key] for key in row.keys()}
                teacher_name = _teacher_display_name(conn, data.get("reviewer_id"))
                feedback = {
                    "decision": str(data.get("decision") or ""),
                    "comment": str(data.get("comment") or ""),
                    "teacher_score": data.get("teacher_score"),
                    "ai_weight_percent": data.get("ai_weight_percent"),
                    "final_score": data.get("final_score"),
                    "updated_at": str(data.get("created_at") or ""),
                    "teacher_name": teacher_name,
                    "redo_note": str(data.get("redo_note_value") or ""),
                    "redo_deadline_at": str(data.get("redo_deadline_value") or ""),
                }
        except sqlite3.Error:
            feedback = {}
        finally:
            conn.close()

    submission = _latest_submission(
        review_db,
        assignment_key=assignment_key,
        student_id=student_id,
        learning_day_key=learning_day_key,
    )

    ai_score = float(ai["score"]) if ai else None
    ai_max = float(ai["max_score"]) if ai else 0.0
    ai_percent = None
    if ai_score is not None and ai_max > 0:
        ai_percent = round(ai_score * 100.0 / ai_max, 1)

    weight = feedback.get("ai_weight_percent")
    try:
        weight_int = max(0, min(100, int(weight))) if weight is not None else 40
    except (TypeError, ValueError):
        weight_int = 40

    teacher_score = feedback.get("teacher_score")
    final_score = feedback.get("final_score")
    if final_score is None and teacher_score is not None and ai_percent is not None:
        try:
            final_score = round(
                ai_percent * weight_int / 100.0
                + float(teacher_score) * (100 - weight_int) / 100.0,
                1,
            )
        except (TypeError, ValueError):
            final_score = None

    decided = bool(feedback.get("decision"))
    return {
        "assignment_key": str(assignment_key or ""),
        "learning_day_key": str(learning_day_key or ""),
        "ai": {
            "score": ai_score,
            "max_score": ai_max,
            "percent": ai_percent,
            "summary": str(ai.get("summary") or "") if ai else "",
            "issues": ai.get("issues") if ai else [],
            "checked_at": str(ai.get("checked_at") or "") if ai else "",
        },
        "teacher": {
            "decision": str(feedback.get("decision") or ""),
            "score": teacher_score,
            "name": teacher_name,
            "comment": str(feedback.get("comment") or ""),
            "updated_at": str(feedback.get("updated_at") or ""),
            "decided": decided,
        },
        "weights": {
            "ai_percent": weight_int,
            "teacher_percent": 100 - weight_int,
            "explain": f"AI 初评占 {weight_int}%，教师评分占 {100 - weight_int}%",
        },
        "final_score": final_score,
        "final_score_source": "teacher_final" if feedback.get("final_score") is not None else "computed",
        "submission": submission,
        "receipt_no": str((submission or {}).get("submission_id") or ""),
        "returned_for_redo": str(feedback.get("decision") or "") == "returned",
        "redo": {
            "reason": str(feedback.get("redo_note") or ""),
            "deadline_at": str(feedback.get("redo_deadline_at") or ""),
        },
    }


# --------------------------------------------------------------------------
# 学习档案导出 / 换机恢复（v0.7.0 · P1）
# --------------------------------------------------------------------------
#
# 场景：学生换电脑、重装系统、清缓存之后，本地答案与学习记录还在服务端，
# 但新机器是空的。这里提供两件事：
#
# 1. profile_export  把该学生的服务端记录打成一份可携带档案（含提交、
#    答题窗口、成绩、退回补做、通知），学生可以自己保存。
# 2. profile_restore 拿这份档案 + 新机器当前状态，算出一份"恢复清单"：
#    哪些可以直接恢复、哪些两边都有但内容不同（冲突，需要学生自己选）。
#
# 重要约束：服务端只读，不接收客户端回写。恢复是"客户端从服务端拉"，
# 不是"客户端推给服务端"。冲突项返回给学生决策，不自动覆盖任何一侧。

PROFILE_SCHEMA_VERSION = 1
MAX_PROFILE_ROWS = 500


def _profile_rows(conn: sqlite3.Connection | None, table: str, where: str, params: tuple) -> list[dict[str, Any]]:
    if conn is None or not _table_exists(conn, table):
        return []
    try:
        rows = conn.execute(
            "SELECT * FROM %s WHERE %s ORDER BY id DESC LIMIT %d" % (table, where, MAX_PROFILE_ROWS),
            params,
        ).fetchall()
    except sqlite3.Error:
        return []
    return [{key: row[key] for key in row.keys()} for row in rows]


def profile_export(
    *,
    review_db: Path | str | None,
    django_db: Path | str | None,
    learning_db: Path | str | None,
    student_id: str,
    school_name: str = "",
    student_name: str = "",
) -> dict[str, Any]:
    """导出该学生的服务端学习档案。"""
    student_id = str(student_id or "").strip()
    school_name = str(school_name or "").strip()
    student_name = str(student_name or "").strip()
    if not student_id and not (school_name and student_name):
        return {
            "identity": {},
            "submissions": [],
            "answer_windows": [],
            "grades": [],
            "redos": [],
            "notifications": [],
            "learning_summary": {},
            "counts": {},
            "schema_version": PROFILE_SCHEMA_VERSION,
        }

    review = _read_only(review_db)
    django = _read_only(django_db)
    learning = _read_only(learning_db)

    submissions = _profile_rows(
        review,
        "review_results",
        "(student_id = ? OR (school_name = ? AND student_name = ?))",
        (student_id, school_name, student_name),
    )
    # review_results 本身没有提交编号与内容摘要（真实表结构只有 id/upload_id），
    # 换机恢复要靠 (submission_id, content_sha256) 判断"是不是同一份"。
    # 从 submissions 表按 review_result_id 关联补齐，否则任何同范围记录
    # 都会被误判成内容冲突。
    if review is not None and submissions and _table_exists(review, "submissions"):
        meta_rows = _profile_rows(
            review,
            "submissions",
            "(student_id = ? OR (school_name = ? AND student_name = ?))",
            (student_id, school_name, student_name),
        )
        by_result: dict[int, dict[str, Any]] = {}
        for meta in meta_rows:  # 已按 id DESC，同一评审记录保留最新一版
            key = meta.get("review_result_id")
            if key is None:
                continue
            by_result.setdefault(int(key), meta)
        for item in submissions:
            meta = by_result.get(int(item.get("id") or 0))
            if meta:
                item["submission_id"] = str(meta.get("submission_id") or "")
                item["content_sha256"] = str(meta.get("content_sha256") or "")
                item["submission_version"] = int(meta.get("version") or 1)
    windows = _profile_rows(
        review,
        "answer_windows",
        "student_id = ? OR (school_name = ? AND assignment_key != '')",
        (student_id, school_name),
    )
    windows = [item for item in windows if str(item.get("student_id") or "") == student_id] if student_id else windows

    grades = _profile_rows(
        django,
        "dashboard_teacherfeedback",
        "(student_id = ? OR (school_name = ? AND student_name = ?))",
        (student_id, school_name, student_name),
    )
    redos = _profile_rows(
        django,
        "dashboard_redoattempt",
        "(student_ref = ? OR (school_name = ? AND student_name = ?))",
        (student_id, school_name, student_name),
    )
    notices = _profile_rows(
        django,
        "dashboard_studentnotification",
        "target_school_name = ? AND target_student_name = ?",
        (school_name, student_name),
    )
    # ==== v0.7.2 错题已掌握 begin ====
    # 错题本里的「已掌握」标记（v0.7.1 只存 localStorage，换机就丢）。
    # 只按本人范围导出，和学生端错题本同一套 student_ref 口径。
    mastered_ref = student_id or (f"{student_name}@{school_name}" if school_name and student_name else "")
    if mastered_ref and school_name and student_name:
        mastered_where = "(student_ref = ? OR (school_name = ? AND student_name = ?))"
        mastered_params = (mastered_ref, school_name, student_name)
    elif mastered_ref:
        mastered_where, mastered_params = "student_ref = ?", (mastered_ref,)
    else:
        mastered_where, mastered_params = "(school_name = ? AND student_name = ?)", (school_name, student_name)
    mastered_issues = _profile_rows(django, "dashboard_masteredissue", mastered_where, mastered_params)
    # ==== v0.7.2 错题已掌握 end ====

    sessions = _profile_rows(
        learning,
        "learning_sessions",
        "student_id = ?",
        (student_id,),
    )
    total_seconds = 0.0
    for item in sessions:
        try:
            total_seconds += float(item.get("accumulated_seconds") or item.get("total_seconds") or 0)
        except (TypeError, ValueError):
            continue

    for conn in (review, django, learning):
        if conn is not None:
            conn.close()

    return {
        "identity": {
            "student_id": student_id,
            "school_name": school_name,
            "student_name": student_name,
            "exported_at": iso(),
        },
        "submissions": submissions,
        "answer_windows": windows,
        "grades": grades,
        "redos": redos,
        "notifications": notices,
        "mastered_issues": mastered_issues,
        "learning_summary": {
            "session_count": len(sessions),
            "accumulated_seconds": round(total_seconds, 3),
            "accumulated_minutes": round(total_seconds / 60.0, 1),
        },
        "counts": {
            "submissions": len(submissions),
            "answer_windows": len(windows),
            "grades": len(grades),
            "redos": len(redos),
            "notifications": len(notices),
            "mastered_issues": len(mastered_issues),
        },
        "schema_version": PROFILE_SCHEMA_VERSION,
    }


def _scope_of(item: dict[str, Any]) -> tuple[str, str]:
    """一条记录的范围键：作业 + 学习日。冲突判定只用这个粒度。"""
    return (
        str(item.get("assignment_key") or item.get("assignment_name") or "").strip(),
        str(item.get("learning_day_key") or "").strip(),
    )


def _fingerprint(item: dict[str, Any]) -> str:
    raw = "|".join((
        str(item.get("submission_id") or item.get("id") or ""),
        str(item.get("content_sha256") or ""),
        str(item.get("package_sha256") or ""),
    ))
    return raw


def _mastered_owner_ok(item: dict[str, Any], identity: dict[str, Any]) -> bool:
    """（v0.7.2）只有档案本人名下的「已掌握」标记才允许进恢复清单。

    档案是可以被学生自己保存、传来传去的文件，所以恢复时不相信文件里写的
    归属：必须和 ``bundle.identity`` 对得上，否则一律丢弃，避免把别人的标记
    灌到自己名下（恢复只允许写学生自己的数据）。
    """
    ref = str(identity.get("student_id") or "").strip()
    school = str(identity.get("school_name") or "").strip()
    name = str(identity.get("student_name") or "").strip()
    if not (ref or (school and name)):
        return False
    item_ref = str(item.get("student_ref") or "").strip()
    if ref and item_ref and item_ref == ref:
        return True
    if school and name:
        return (
            str(item.get("school_name") or "").strip() == school
            and str(item.get("student_name") or "").strip() == name
        )
    return False


def profile_restore(*, bundle: dict[str, Any], device_state: dict[str, Any]) -> dict[str, Any]:
    """算出换机恢复清单。

    ``bundle``       —— profile_export 的输出
    ``device_state`` —— 新机器当前已有的记录摘要，形如
                        ``{"submissions": [{"assignment_key","learning_day_key","submission_id","content_sha256"}]}``
    """
    bundle = bundle if isinstance(bundle, dict) else {}
    device_state = device_state if isinstance(device_state, dict) else {}
    bundle_submissions = [item for item in (bundle.get("submissions") or []) if isinstance(item, dict)]
    device_submissions = [item for item in (device_state.get("submissions") or []) if isinstance(item, dict)]

    device_by_scope: dict[tuple[str, str], dict[str, Any]] = {}
    for item in device_submissions:
        device_by_scope.setdefault(_scope_of(item), item)

    restore, already, conflicts = [], [], []
    for item in bundle_submissions:
        scope = _scope_of(item)
        local = device_by_scope.get(scope)
        entry = {
            "assignment_key": scope[0],
            "learning_day_key": scope[1],
            "server_submission_id": str(item.get("submission_id") or item.get("upload_id") or ""),
            "checked_at": str(item.get("checked_at") or ""),
            "score": item.get("score"),
            "max_score": item.get("max_score"),
            "status": str(item.get("status") or ""),
        }
        if local is None:
            restore.append(entry)
            continue
        if _fingerprint(local) and _fingerprint(local) == _fingerprint(item):
            already.append(entry)
            continue
        conflicts.append({
            **entry,
            "device_submission_id": str(local.get("submission_id") or ""),
            "device_content_sha256": str(local.get("content_sha256") or ""),
            "server_content_sha256": str(item.get("content_sha256") or ""),
            "reason": (
                "同一作业同一学习日，新机器和服务端各有一份不同内容的提交。"
                "服务端这份已计入成绩，建议保留服务端版本；如果你确定新机器这份是后写的，请联系老师。"
            ),
        })

    bundle_windows = [item for item in (bundle.get("answer_windows") or []) if isinstance(item, dict)]
    device_windows = {
        (str(item.get("assignment_key") or ""), str(item.get("learning_day_key") or ""))
        for item in (device_state.get("answer_windows") or [])
        if isinstance(item, dict)
    }
    window_plan = [
        {
            "assignment_key": str(item.get("assignment_key") or ""),
            "learning_day_key": str(item.get("learning_day_key") or ""),
            "started_at": str(item.get("started_at") or ""),
            "deadline_at": str(item.get("extended_deadline_at") or item.get("deadline_at") or ""),
            "limit_minutes": int(item.get("limit_minutes") or DEFAULT_ANSWER_MINUTES),
            "expired": bool(item.get("status") == "expired") or str(item.get("status") or "") in ("expired", "closed"),
        }
        for item in bundle_windows
        if (str(item.get("assignment_key") or ""), str(item.get("learning_day_key") or "")) not in device_windows
    ]

    # ==== v0.7.2 错题已掌握 begin ====
    # 「已掌握」标记跟着档案走：本机还没有的才进恢复清单，已有就跳过。
    # 只允许恢复档案本人的标记，越权的条目直接丢弃。
    bundle_identity = bundle.get("identity") if isinstance(bundle.get("identity"), dict) else {}
    device_mastered = {
        (str(item.get("assignment_key") or "").strip(), str(item.get("issue_key") or "").strip())
        for item in (device_state.get("mastered_issues") or [])
        if isinstance(item, dict)
    }
    mastered_plan: list[dict[str, Any]] = []
    for item in (bundle.get("mastered_issues") or []):
        if not isinstance(item, dict):
            continue
        assignment_key = str(item.get("assignment_key") or "").strip()
        issue_key = str(item.get("issue_key") or "").strip()
        if not assignment_key or not issue_key:
            continue
        if (assignment_key, issue_key) in device_mastered:
            continue
        if not _mastered_owner_ok(item, bundle_identity):
            continue
        mastered_plan.append({
            "assignment_key": assignment_key,
            "issue_key": issue_key,
            "issue_message": str(item.get("issue_message") or ""),
            "mastered_at": str(item.get("mastered_at") or ""),
        })
    # ==== v0.7.2 错题已掌握 end ====

    return {
        "plan": {
            "restore": restore,
            "already_present": already,
            "conflicts": conflicts,
            "answer_windows": window_plan,
            "mastered_issues": mastered_plan,
        },
        "counts": {
            "restore": len(restore),
            "already_present": len(already),
            "conflicts": len(conflicts),
            "answer_windows": len(window_plan),
            "mastered_issues": len(mastered_plan),
        },
        "summary": (
            f"服务端有 {len(bundle_submissions)} 份提交：可直接恢复 {len(restore)} 份，"
            f"新机器已有同样内容 {len(already)} 份，内容冲突需你确认 {len(conflicts)} 份。"
        ),
        "safe_to_restore": len(conflicts) == 0,
    }
