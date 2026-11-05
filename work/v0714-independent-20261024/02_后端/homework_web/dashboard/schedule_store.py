"""学生课表的云端存储（教师端与接收器共用一份）。

为什么放在 dashboard 下
-----------------------
接收器已经在 `sys.path` 里挂了 `homework_web` 并 `from dashboard import resubmit_store`，
所以把课表存储放在同一个包内，接收器与教师端读写同一份数据、同一套规则，
不需要在接收器里再复制一份逻辑。

约定
----
- 只存**学生确认过**的课表；草稿留在本地 `user_data`，不上传。
- 修订号（revision）单调递增；内容没变时重复上传不产生新修订。
- 上传必须带 `base_revision`（上次拿到的云端修订号，首次为 0）。不一致返回
  `REVISION_CONFLICT`，避免两台设备互相覆盖。
- 历史修订写 `student_schedule_history`，用于审计与回滚，不覆盖不删除。
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "1.0"
MAX_PAYLOAD_BYTES = 256 * 1024
MAX_ENTRIES = 200
MAX_UNAVAILABLE = 50
TIME_RE = re.compile(r"^\d{1,2}:[0-5]\d$")


class ScheduleError(ValueError):
    def __init__(self, code: str, message: str, detail: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.detail = detail or {}


def identity_key(student_name: str, school_name: str) -> str:
    normalized = f"{school_name.strip().casefold()}\n{student_name.strip().casefold()}"
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


@contextmanager
def _connect(database_path: Path | str):
    conn = sqlite3.connect(str(database_path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=10000")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_tables(database_path: Path | str) -> None:
    with _connect(database_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS student_schedules (
                student_key TEXT PRIMARY KEY,
                student_name TEXT NOT NULL,
                school_name TEXT NOT NULL,
                schema_version TEXT NOT NULL,
                revision INTEGER NOT NULL DEFAULT 0,
                payload_sha256 TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT '',
                confirmed_at TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS student_schedule_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_key TEXT NOT NULL,
                revision INTEGER NOT NULL,
                payload_sha256 TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(student_key, revision)
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_schedule_history_student
            ON student_schedule_history(student_key, revision DESC)
        """)


def _payload_sha(payload_json: str) -> str:
    return hashlib.sha256(payload_json.encode("utf-8")).hexdigest()


def _validate(payload: Any) -> tuple[dict[str, Any], str]:
    """服务端只做结构与上限校验；语义规则（冲突、周次）由客户端负责并让学生确认。"""
    if not isinstance(payload, dict):
        raise ScheduleError("INVALID_PAYLOAD", "课表内容必须是对象。")
    version = str(payload.get("schema_version") or SCHEMA_VERSION)
    if version != SCHEMA_VERSION:
        raise ScheduleError("SCHEMA_UNSUPPORTED", f"课表结构版本 {version} 暂不支持，请升级客户端。")
    semester = payload.get("semester")
    if not isinstance(semester, dict):
        raise ScheduleError("INVALID_SEMESTER", "缺少学期信息。")
    try:
        weeks = int(semester.get("weeks") or 0)
    except (TypeError, ValueError) as exc:
        raise ScheduleError("INVALID_SEMESTER", "学期周数无效。") from exc
    if not 1 <= weeks <= 60:
        raise ScheduleError("INVALID_SEMESTER", "学期周数须在 1–60 之间。")

    entries = payload.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ScheduleError("EMPTY_SCHEDULE", "课表里没有任何课程，不能上传。")
    if len(entries) > MAX_ENTRIES:
        raise ScheduleError("TOO_MANY_ENTRIES", f"课程条目不能超过 {MAX_ENTRIES} 条。")
    for raw in entries:
        if not isinstance(raw, dict):
            raise ScheduleError("INVALID_ENTRY", "课程条目格式无效。")
        course = str(raw.get("course") or "").strip()
        if not course or len(course) > 60:
            raise ScheduleError("INVALID_ENTRY", "课程名不能为空且不超过 60 字。")
        try:
            weekday = int(raw.get("weekday"))
        except (TypeError, ValueError) as exc:
            raise ScheduleError("INVALID_ENTRY", f"{course} 的星期无效。") from exc
        if not 1 <= weekday <= 7:
            raise ScheduleError("INVALID_ENTRY", f"{course} 的星期须在 1–7。")
        start, end = str(raw.get("start") or ""), str(raw.get("end") or "")
        if not TIME_RE.match(start) or not TIME_RE.match(end):
            raise ScheduleError("INVALID_ENTRY", f"{course} 的上课时间须为 HH:MM。")
        to_minutes = lambda text: int(text.split(":")[0]) * 60 + int(text.split(":")[1])  # noqa: E731
        if to_minutes(end) <= to_minutes(start):
            raise ScheduleError("INVALID_ENTRY", f"{course} 的结束时间须晚于开始时间。")

    unavailable = payload.get("unavailable") or []
    if not isinstance(unavailable, list):
        raise ScheduleError("INVALID_PAYLOAD", "不可用时段格式无效。")
    if len(unavailable) > MAX_UNAVAILABLE:
        raise ScheduleError("TOO_MANY_BLOCKS", f"不可用时段不能超过 {MAX_UNAVAILABLE} 条。")

    payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if len(payload_json.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise ScheduleError("PAYLOAD_TOO_LARGE", "课表内容超过 256 KB，请精简后再上传。")
    return payload, payload_json


def _public(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "student_name": row["student_name"],
        "school_name": row["school_name"],
        "schema_version": row["schema_version"],
        "revision": int(row["revision"]),
        "payload_sha256": row["payload_sha256"],
        "source": row["source"],
        "confirmed_at": row["confirmed_at"],
        "updated_at": row["updated_at"],
        "payload": json.loads(row["payload_json"] or "{}"),
    }


def get_schedule(database_path: Path | str, *, student_name: str, school_name: str) -> dict[str, Any] | None:
    key = identity_key(student_name, school_name)
    with _connect(database_path) as conn:
        return _public(conn.execute(
            "SELECT * FROM student_schedules WHERE student_key=?", (key,)
        ).fetchone())


def save_schedule(database_path: Path | str, *, student_name: str, school_name: str,
                  payload: Any, base_revision: int = 0, source: str = "") -> dict[str, Any]:
    if not student_name.strip() or not school_name.strip():
        raise ScheduleError("IDENTITY_REQUIRED", "姓名和学校不能为空。")
    _, payload_json = _validate(payload)
    sha = _payload_sha(payload_json)
    key = identity_key(student_name, school_name)
    now = datetime.now(timezone.utc).isoformat()

    with _connect(database_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute("SELECT * FROM student_schedules WHERE student_key=?", (key,)).fetchone()
        if current and current["payload_sha256"] == sha:
            # 内容没变：不产生新修订，重复点「上传」是安全的。
            result = _public(current) or {}
            result["unchanged"] = True
            return result
        current_revision = int(current["revision"]) if current else 0
        try:
            base = int(base_revision or 0)
        except (TypeError, ValueError) as exc:
            raise ScheduleError("INVALID_REVISION", "修订号无效。") from exc
        if current_revision and base != current_revision:
            raise ScheduleError(
                "REVISION_CONFLICT",
                "云端课表已被其他设备更新，请先拉取最新版本再修改。",
                {"server_revision": current_revision},
            )
        revision = current_revision + 1
        payload_obj = payload if isinstance(payload, dict) else {}
        confirmed_at = str(payload_obj.get("confirmed_at") or now)
        conn.execute("""
            INSERT INTO student_schedules
            (student_key, student_name, school_name, schema_version, revision,
             payload_sha256, payload_json, source, confirmed_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(student_key) DO UPDATE SET
                student_name=excluded.student_name, school_name=excluded.school_name,
                schema_version=excluded.schema_version, revision=excluded.revision,
                payload_sha256=excluded.payload_sha256, payload_json=excluded.payload_json,
                source=excluded.source, confirmed_at=excluded.confirmed_at, updated_at=excluded.updated_at
        """, (key, student_name.strip(), school_name.strip(),
              str(payload_obj.get("schema_version") or SCHEMA_VERSION), revision,
              sha, payload_json, str(source or "")[:40], confirmed_at, now))
        conn.execute("""
            INSERT OR IGNORE INTO student_schedule_history
            (student_key, revision, payload_sha256, payload_json, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (key, revision, sha, payload_json, now))
        return _public(conn.execute(
            "SELECT * FROM student_schedules WHERE student_key=?", (key,)
        ).fetchone()) or {}


def history(database_path: Path | str, *, student_name: str, school_name: str,
            limit: int = 20) -> list[dict[str, Any]]:
    key = identity_key(student_name, school_name)
    with _connect(database_path) as conn:
        rows = conn.execute("""
            SELECT revision, payload_sha256, created_at FROM student_schedule_history
            WHERE student_key=? ORDER BY revision DESC LIMIT ?
        """, (key, max(1, min(100, limit)))).fetchall()
    return [dict(row) for row in rows]


def list_schedules(database_path: Path | str) -> list[dict[str, Any]]:
    with _connect(database_path) as conn:
        rows = conn.execute("SELECT * FROM student_schedules ORDER BY school_name, student_name").fetchall()
    return [item for item in (_public(row) for row in rows) if item]


def delete_schedule(database_path: Path | str, *, student_name: str, school_name: str) -> bool:
    """仅用于学生主动撤回或测试清理；历史修订保留审计。"""
    key = identity_key(student_name, school_name)
    with _connect(database_path) as conn:
        cursor = conn.execute("DELETE FROM student_schedules WHERE student_key=?", (key,))
        return cursor.rowcount > 0


def uploaded_keys(database_path: Path | str) -> set[tuple[str, str]]:
    with _connect(database_path) as conn:
        rows = conn.execute("SELECT school_name, student_name FROM student_schedules").fetchall()
    return {(str(row["school_name"]).strip().casefold(), str(row["student_name"]).strip().casefold()) for row in rows}
