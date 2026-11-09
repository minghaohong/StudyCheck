"""Shared SQLite ledger for teacher-approved answer-window renewals.

This module intentionally has no Django imports so the receiver and teacher web
can use the same review database without a second source of truth.
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


MD_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_REASON = 500
AUTO_APPROVE_UNTIL_ENV = "STUDYCHECK_RESUBMIT_AUTO_APPROVE_UNTIL"
AUTO_APPROVER_NAME = "系统自动审批"


class ResubmitError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _auto_approve_active(now: float | None = None) -> bool:
    """Return whether the temporary, explicitly configured auto-approval is active."""
    raw = str(os.environ.get(AUTO_APPROVE_UNTIL_ENV) or "").strip()
    if not raw:
        return False
    try:
        deadline = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
    except ValueError:
        return False
    return float(now if now is not None else time.time()) <= deadline.timestamp()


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
            CREATE TABLE IF NOT EXISTS answer_window_requests (
                request_id TEXT PRIMARY KEY,
                client_request_id TEXT NOT NULL UNIQUE,
                identity_key TEXT NOT NULL,
                student_name TEXT NOT NULL,
                school_name TEXT NOT NULL,
                markdown_sha256 TEXT NOT NULL,
                video_id TEXT NOT NULL,
                day_key TEXT NOT NULL,
                assignment_key TEXT NOT NULL,
                window_seconds INTEGER NOT NULL,
                reason TEXT NOT NULL,
                status TEXT NOT NULL,
                requested_at TEXT NOT NULL,
                decided_at TEXT NOT NULL DEFAULT '',
                teacher_note TEXT NOT NULL DEFAULT '',
                decided_by TEXT NOT NULL DEFAULT '',
                window_index INTEGER NOT NULL DEFAULT 0,
                grant_started_at REAL NOT NULL DEFAULT 0,
                grant_expires_at REAL NOT NULL DEFAULT 0
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_answer_window_requests_student
            ON answer_window_requests(identity_key, markdown_sha256, video_id, day_key, requested_at)
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_answer_window_requests_status
            ON answer_window_requests(status, requested_at)
        """)


def _public(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    value = dict(row)
    return {
        "request_id": value["request_id"],
        "student_name": value["student_name"],
        "school_name": value["school_name"],
        "markdown_sha256": value["markdown_sha256"],
        "video_id": value["video_id"],
        "day_key": value["day_key"],
        "assignment_key": value["assignment_key"],
        "window_seconds": value["window_seconds"],
        "reason": value["reason"],
        "status": value["status"],
        "requested_at": value["requested_at"],
        "decided_at": value["decided_at"] or None,
        "teacher_note": value["teacher_note"],
        "window_index": value["window_index"],
        "grant_started_at": value["grant_started_at"],
        "grant_expires_at": value["grant_expires_at"],
    }


def create_request(database_path: Path | str, *, student_name: str, school_name: str,
                   markdown_sha256: str, video_id: str, day_key: str,
                   assignment_key: str, window_seconds: int, reason: str,
                   client_request_id: str) -> dict[str, Any]:
    md_sha = str(markdown_sha256).strip().lower()
    video = str(video_id).strip()
    client_id = str(client_request_id).strip()
    if not MD_SHA_RE.fullmatch(md_sha) or not video or len(video) > 128:
        raise ResubmitError("INVALID_TARGET", "作业或视频标识无效。")
    if not client_id or len(client_id) > 128:
        raise ResubmitError("INVALID_REQUEST_ID", "申请标识无效。")
    try:
        seconds = int(window_seconds)
    except (TypeError, ValueError) as exc:
        raise ResubmitError("INVALID_WINDOW", "作答时长无效。") from exc
    if not 300 <= seconds <= 10800:
        raise ResubmitError("INVALID_WINDOW", "作答时长须在 5–180 分钟之间。")
    identity = identity_key(student_name, school_name)
    if not student_name.strip() or not school_name.strip():
        raise ResubmitError("IDENTITY_REQUIRED", "姓名和学校不能为空。")
    now = time.time()
    with _connect(database_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        old = conn.execute("SELECT * FROM answer_window_requests WHERE client_request_id=?", (client_id,)).fetchone()
        if old:
            if old["identity_key"] != identity or old["markdown_sha256"] != md_sha or old["video_id"] != video:
                raise ResubmitError("REQUEST_ID_CONFLICT", "申请编号已用于其他作业。")
            return _public(old) or {}
        day = str(day_key)[:80]
        pending = conn.execute("""
            SELECT * FROM answer_window_requests WHERE identity_key=? AND markdown_sha256=?
              AND video_id=? AND day_key=? AND status='pending' ORDER BY requested_at DESC LIMIT 1
        """, (identity, md_sha, video, day)).fetchone()
        if pending:
            return _public(pending) or {}
        active = conn.execute("""
            SELECT grant_expires_at FROM answer_window_requests
            WHERE identity_key=? AND markdown_sha256=? AND video_id=? AND day_key=? AND status='approved'
            ORDER BY grant_expires_at DESC LIMIT 1
        """, (identity, md_sha, video, day)).fetchone()
        if active and float(active["grant_expires_at"] or 0) > now:
            raise ResubmitError("WINDOW_ACTIVE", "老师批准的补交窗口仍在进行中。")
        request_id = "rq_" + uuid.uuid4().hex
        auto_approved = _auto_approve_active(now)
        status = "approved" if auto_approved else "pending"
        decided_at = datetime.now(timezone.utc).isoformat() if auto_approved else ""
        window_index = 0
        if auto_approved:
            previous = conn.execute("""
                SELECT MAX(window_index) AS max_index FROM answer_window_requests
                WHERE identity_key=? AND markdown_sha256=? AND video_id=? AND day_key=? AND status='approved'
            """, (identity, md_sha, video, day)).fetchone()
            window_index = max(1, int(previous["max_index"] or 1)) + 1
        conn.execute("""
            INSERT INTO answer_window_requests
            (request_id, client_request_id, identity_key, student_name, school_name,
             markdown_sha256, video_id, day_key, assignment_key, window_seconds,
             reason, status, requested_at, decided_at, teacher_note, decided_by,
             window_index, grant_started_at, grant_expires_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (request_id, client_id, identity, student_name.strip(), school_name.strip(),
              md_sha, video, day, str(assignment_key)[:256], seconds,
              str(reason or "")[:MAX_REASON], status, datetime.now(timezone.utc).isoformat(),
              decided_at, "本周申请自动通过" if auto_approved else "",
              AUTO_APPROVER_NAME if auto_approved else "", window_index,
              now if auto_approved else 0, now + seconds if auto_approved else 0))
        return _public(conn.execute("SELECT * FROM answer_window_requests WHERE request_id=?", (request_id,)).fetchone()) or {}


def student_status(database_path: Path | str, *, student_name: str, school_name: str,
                   markdown_sha256: str, video_id: str, day_key: str = "", request_id: str = "") -> dict[str, Any] | None:
    identity = identity_key(student_name, school_name)
    with _connect(database_path) as conn:
        if request_id:
            row = conn.execute("""
                SELECT * FROM answer_window_requests WHERE request_id=? AND identity_key=?
                  AND markdown_sha256=? AND video_id=? AND day_key=?
            """, (request_id, identity, markdown_sha256, video_id, day_key)).fetchone()
        else:
            row = conn.execute("""
                SELECT * FROM answer_window_requests WHERE identity_key=? AND markdown_sha256=?
                  AND video_id=? AND day_key=? ORDER BY requested_at DESC LIMIT 1
            """, (identity, markdown_sha256, video_id, day_key)).fetchone()
        return _public(row)


def list_requests(database_path: Path | str, *, status: str = "pending", limit: int = 100) -> list[dict[str, Any]]:
    if status not in {"pending", "approved", "rejected", "all"}:
        raise ResubmitError("INVALID_STATUS", "申请状态无效。")
    with _connect(database_path) as conn:
        if status == "all":
            rows = conn.execute("SELECT * FROM answer_window_requests ORDER BY requested_at DESC LIMIT ?", (min(limit, 200),)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM answer_window_requests WHERE status=? ORDER BY requested_at DESC LIMIT ?", (status, min(limit, 200))).fetchall()
        return [_public(row) or {} for row in rows]


def decide_request(database_path: Path | str, *, request_id: str, decision: str,
                   teacher_name: str, teacher_note: str = "") -> dict[str, Any]:
    if decision not in {"approved", "rejected"}:
        raise ResubmitError("INVALID_DECISION", "审批动作无效。")
    with _connect(database_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM answer_window_requests WHERE request_id=?", (request_id,)).fetchone()
        if not row:
            raise ResubmitError("NOT_FOUND", "申请不存在。")
        if row["status"] != "pending":
            raise ResubmitError("ALREADY_DECIDED", "该申请已经审批，不可重复操作。")
        now = time.time()
        index = 0
        if decision == "approved":
            previous = conn.execute("""
                SELECT MAX(window_index) AS max_index FROM answer_window_requests
                WHERE identity_key=? AND markdown_sha256=? AND video_id=? AND day_key=? AND status='approved'
            """, (row["identity_key"], row["markdown_sha256"], row["video_id"], row["day_key"])).fetchone()
            index = max(1, int(previous["max_index"] or 1)) + 1
        conn.execute("""
            UPDATE answer_window_requests SET status=?, decided_at=?, teacher_note=?, decided_by=?,
                window_index=?, grant_started_at=?, grant_expires_at=? WHERE request_id=? AND status='pending'
        """, (decision, datetime.now(timezone.utc).isoformat(), str(teacher_note or "")[:MAX_REASON],
              str(teacher_name or "")[:100], index,
              now if decision == "approved" else 0,
              now + int(row["window_seconds"]) if decision == "approved" else 0,
              request_id))
        return _public(conn.execute("SELECT * FROM answer_window_requests WHERE request_id=?", (request_id,)).fetchone()) or {}
