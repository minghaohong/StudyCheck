"""Shared SQLite ledger for teacher-approved answer-window renewals.

This module intentionally has no Django imports so the receiver and teacher web
can use the same review database without a second source of truth.
"""

from __future__ import annotations

import hashlib
import json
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

# 批准后不是立刻开始倒计时，而是进入「待领取」：学生回到软件、点「开始补时」
# 的那一刻才写 started_at/expires_at。理由：老师可能在上课时间批，学生两三小时
# 后才看到；若按批准时刻起算，20 分钟窗口早就过期，学生重进也拿不到。
PICKUP_TTL_SECONDS = 72 * 3600

GRANT_NONE = "none"
GRANT_PENDING = "pending_pickup"
GRANT_ACTIVE = "active"
GRANT_EXPIRED = "expired"

# 旧客户端只认「批准即给 started_at/expires_at」，不会调用激活接口；
# 新客户端在请求里声明 client_api_version=2 才会拿到「待领取」语义。
CLIENT_API_LEGACY = 1
CLIENT_API_PICKUP = 2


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
        columns = {row[1] for row in conn.execute("PRAGMA table_info(answer_window_requests)")}
        if "answer_snapshot_json" not in columns:
            conn.execute("ALTER TABLE answer_window_requests ADD COLUMN answer_snapshot_json TEXT NOT NULL DEFAULT '{}' ")
        if "grant_state" not in columns:
            # 只补「状态标记」，不动历史时间：已过期的历史窗口按文档要求不重发。
            conn.execute("ALTER TABLE answer_window_requests ADD COLUMN grant_state TEXT NOT NULL DEFAULT ''")
            conn.execute("ALTER TABLE answer_window_requests ADD COLUMN grant_pickup_expires_at REAL NOT NULL DEFAULT 0")
            conn.execute("ALTER TABLE answer_window_requests ADD COLUMN client_api_version INTEGER NOT NULL DEFAULT 1")
            conn.execute("""
                UPDATE answer_window_requests SET grant_state = CASE
                    WHEN status='approved' AND grant_expires_at > ? THEN 'active'
                    WHEN status='approved' THEN 'expired'
                    ELSE 'none' END
            """, (time.time(),))
        if "grant_pickup_expires_at" not in columns and "grant_state" in columns:
            conn.execute("ALTER TABLE answer_window_requests ADD COLUMN grant_pickup_expires_at REAL NOT NULL DEFAULT 0")
        if "client_api_version" not in columns and "grant_state" in columns:
            conn.execute("ALTER TABLE answer_window_requests ADD COLUMN client_api_version INTEGER NOT NULL DEFAULT 1")
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_answer_window_requests_student
            ON answer_window_requests(identity_key, markdown_sha256, video_id, day_key, requested_at)
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_answer_window_requests_status
            ON answer_window_requests(status, requested_at)
        """)


def _effective_grant_state(row: sqlite3.Row | dict[str, Any], now: float) -> str:
    """把库里的标记和真实时间对齐，老数据（grant_state='')也能算对。"""
    status = str(row["status"] if "status" in row.keys() else row.get("status") or "")
    if status != "approved":
        return GRANT_NONE
    raw = str(row["grant_state"] if "grant_state" in row.keys() else row.get("grant_state") or "").strip()
    started = float(row["grant_started_at"] or 0)
    expires = float(row["grant_expires_at"] or 0)
    if raw == GRANT_PENDING:
        pickup = float(row["grant_pickup_expires_at"] or 0)
        return GRANT_PENDING if pickup <= 0 or now <= pickup else GRANT_EXPIRED
    if raw == GRANT_EXPIRED:
        return GRANT_EXPIRED
    if raw == GRANT_ACTIVE or (raw == "" and started > 0):
        return GRANT_ACTIVE if expires > now else GRANT_EXPIRED
    return GRANT_EXPIRED


def _fmt_ts(value: Any) -> str:
    try:
        stamp = float(value or 0)
    except (TypeError, ValueError):
        return ""
    if stamp <= 0:
        return ""
    return datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M")


def _public(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    value = dict(row)
    now = time.time()
    state = _effective_grant_state(value, now)
    pickup_expires = float(value.get("grant_pickup_expires_at") or 0)
    started = float(value.get("grant_started_at") or 0)
    expires = float(value.get("grant_expires_at") or 0)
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
        "grant_started_at": started,
        "grant_expires_at": expires,
        # v2：批准 ≠ 开始计时。needs_activation=True 时 started/expires 都是 0，
        # 客户端必须先调 activate 领取，服务端才写真实起止时间。
        "grant_state": state,
        "grant_pickup_expires_at": pickup_expires,
        "pickup_expires_at": pickup_expires,
        "needs_activation": state == GRANT_PENDING,
        "pickup_expired": state == GRANT_EXPIRED and pickup_expires > 0 and started <= 0,
        "grant_started_text": _fmt_ts(started),
        "grant_expires_text": _fmt_ts(expires),
        "grant_pickup_expires_text": _fmt_ts(pickup_expires),
        "client_api_version": int(value.get("client_api_version") or CLIENT_API_LEGACY),
        "answer_snapshot": json.loads(value.get("answer_snapshot_json") or "{}"),
    }


def create_request(database_path: Path | str, *, student_name: str, school_name: str,
                   markdown_sha256: str, video_id: str, day_key: str,
                   assignment_key: str, window_seconds: int, reason: str,
                   client_request_id: str, answer_snapshot: dict[str, Any] | None = None,
                   client_api_version: int = CLIENT_API_LEGACY) -> dict[str, Any]:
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
    if answer_snapshot is None:
        answer_snapshot = {}
    if not isinstance(answer_snapshot, dict):
        raise ResubmitError("INVALID_SNAPSHOT", "答案快照格式无效。")
    snapshot_json = json.dumps(answer_snapshot, ensure_ascii=False, separators=(",", ":"))
    if len(snapshot_json.encode("utf-8")) > 64 * 1024:
        raise ResubmitError("SNAPSHOT_TOO_LARGE", "申请时答案快照超过 64 KB，请先缩减文本。")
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
            SELECT * FROM answer_window_requests
            WHERE identity_key=? AND markdown_sha256=? AND video_id=? AND day_key=? AND status='approved'
            ORDER BY requested_at DESC LIMIT 1
        """, (identity, md_sha, video, day)).fetchone()
        if active:
            active_state = _effective_grant_state(active, now)
            if active_state == GRANT_PENDING:
                # 已经批了但还没领取：不能再开一条申请，否则老师会被重复申请淹没。
                raise ResubmitError("GRANT_PENDING_PICKUP", "老师已批准的补时还没领取，请先点「开始补时」。")
            if active_state == GRANT_ACTIVE and float(active["grant_expires_at"] or 0) > now:
                raise ResubmitError("WINDOW_ACTIVE", "老师批准的补交窗口仍在进行中。")
        request_id = "rq_" + uuid.uuid4().hex
        auto_approved = _auto_approve_active(now)
        status = "approved" if auto_approved else "pending"
        decided_at = datetime.now(timezone.utc).isoformat() if auto_approved else ""
        api_version = CLIENT_API_PICKUP if int(client_api_version or CLIENT_API_LEGACY) >= CLIENT_API_PICKUP else CLIENT_API_LEGACY
        pickup_mode = auto_approved and api_version >= CLIENT_API_PICKUP
        window_index = 0
        if auto_approved:
            previous = conn.execute("""
                SELECT MAX(window_index) AS max_index FROM answer_window_requests
                WHERE identity_key=? AND markdown_sha256=? AND video_id=? AND day_key=? AND status='approved'
            """, (identity, md_sha, video, day)).fetchone()
            window_index = max(1, int(previous["max_index"] or 1)) + 1
        grant_state = GRANT_NONE
        if auto_approved:
            grant_state = GRANT_PENDING if pickup_mode else GRANT_ACTIVE
        conn.execute("""
            INSERT INTO answer_window_requests
            (request_id, client_request_id, identity_key, student_name, school_name,
             markdown_sha256, video_id, day_key, assignment_key, window_seconds,
             reason, status, requested_at, decided_at, teacher_note, decided_by,
             window_index, grant_started_at, grant_expires_at, answer_snapshot_json,
             grant_state, grant_pickup_expires_at, client_api_version)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (request_id, client_id, identity, student_name.strip(), school_name.strip(),
              md_sha, video, day, str(assignment_key)[:256], seconds,
              str(reason or "")[:MAX_REASON], status, datetime.now(timezone.utc).isoformat(),
              decided_at, "本周申请自动通过" if auto_approved else "",
              AUTO_APPROVER_NAME if auto_approved else "", window_index,
              0 if pickup_mode else (now if auto_approved else 0),
              0 if pickup_mode else (now + seconds if auto_approved else 0), snapshot_json,
              grant_state, now + PICKUP_TTL_SECONDS if pickup_mode else 0, api_version))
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
        items = [_public(row) or {} for row in rows]
    for item in items:
        item["submission_evidence"] = submission_evidence(database_path, item)
    return items


def submission_evidence(database_path: Path | str, request: dict[str, Any]) -> dict[str, Any] | None:
    """Find the latest new-client submission evidence for this renewal request.

    Old clients have no answer_window_evidence; their submissions remain valid.
    """
    try:
        with _connect(database_path) as conn:
            rows = conn.execute("""
                SELECT extra_json, score, checked_at FROM review_results
                WHERE school_name=? AND student_name=? AND learning_day_key=?
                ORDER BY updated_at DESC LIMIT 20
            """, (request["school_name"], request["student_name"], request["day_key"])).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table: review_results" in str(exc):
            return None
        raise
    for row in rows:
        try:
            extra = json.loads(row["extra_json"] or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(extra, dict):
            continue
        for entry in extra.get("answer_window_evidence") or []:
            if not isinstance(entry, dict):
                continue
            if (entry.get("video_id") == request["video_id"]
                    and entry.get("markdown_sha256") == request["markdown_sha256"]):
                return {**entry, "score": row["score"], "checked_at": row["checked_at"]}
    return None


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
        # 新客户端（申请时声明 v2）走「批准待领取」：先不给起止时间，
        # 学生点「开始补时」再写，避免老师上课时批、学生几小时后回来已经过期。
        pickup_mode = decision == "approved" and int(row["client_api_version"] or CLIENT_API_LEGACY) >= CLIENT_API_PICKUP
        conn.execute("""
            UPDATE answer_window_requests SET status=?, decided_at=?, teacher_note=?, decided_by=?,
                window_index=?, grant_started_at=?, grant_expires_at=?,
                grant_state=?, grant_pickup_expires_at=? WHERE request_id=? AND status='pending'
        """, (decision, datetime.now(timezone.utc).isoformat(), teacher_note and str(teacher_note)[:MAX_REASON] or "",
              str(teacher_name or "")[:100], index,
              0 if pickup_mode else (now if decision == "approved" else 0),
              0 if pickup_mode else (now + int(row["window_seconds"]) if decision == "approved" else 0),
              (GRANT_PENDING if pickup_mode else (GRANT_ACTIVE if decision == "approved" else GRANT_NONE)),
              now + PICKUP_TTL_SECONDS if pickup_mode else 0,
              request_id))
        return _public(conn.execute("SELECT * FROM answer_window_requests WHERE request_id=?", (request_id,)).fetchone()) or {}


def activate_grant(database_path: Path | str, *, request_id: str, student_name: str, school_name: str,
                   markdown_sha256: str, video_id: str, day_key: str = "") -> dict[str, Any]:
    """学生点「开始补时」时调用：此刻才开始计时。

    幂等：同一窗口重复调用不会重置或延长倒计时，直接返回第一次激活的起止时间。
    """
    identity = identity_key(student_name, school_name)
    now = time.time()
    with _connect(database_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if request_id:
            row = conn.execute("""
                SELECT * FROM answer_window_requests WHERE request_id=? AND identity_key=?
                  AND markdown_sha256=? AND video_id=? AND day_key=?
            """, (request_id, identity, markdown_sha256, video_id, day_key)).fetchone()
        else:
            row = conn.execute("""
                SELECT * FROM answer_window_requests WHERE identity_key=? AND markdown_sha256=?
                  AND video_id=? AND day_key=? AND status='approved'
                ORDER BY requested_at DESC LIMIT 1
            """, (identity, markdown_sha256, video_id, day_key)).fetchone()
        if not row:
            raise ResubmitError("NOT_FOUND", "没有找到这条补时批准记录，请重新申请。")
        if row["status"] != "approved":
            raise ResubmitError("NOT_APPROVED", "老师还没有批准这次申请。")
        state = _effective_grant_state(row, now)
        if state == GRANT_ACTIVE:
            if float(row["grant_expires_at"] or 0) > now:
                return _public(row) or {}
            conn.execute("UPDATE answer_window_requests SET grant_state=? WHERE request_id=?", (GRANT_EXPIRED, row["request_id"]))
            raise ResubmitError("WINDOW_EXPIRED", "这次补时已经用完，请重新申请。")
        if state == GRANT_PENDING:
            seconds = int(row["window_seconds"])
            conn.execute("""
                UPDATE answer_window_requests SET grant_state=?, grant_started_at=?, grant_expires_at=?
                WHERE request_id=? AND grant_state IN ('', ?)
            """, (GRANT_ACTIVE, now, now + seconds, row["request_id"], GRANT_PENDING))
            return _public(conn.execute("SELECT * FROM answer_window_requests WHERE request_id=?", (row["request_id"],)).fetchone()) or {}
        if state == GRANT_EXPIRED:
            conn.execute("UPDATE answer_window_requests SET grant_state=? WHERE request_id=? AND status='approved'",
                         (GRANT_EXPIRED, row["request_id"]))
            raise ResubmitError("PICKUP_EXPIRED", "这次补时的领取期限已过，请重新申请。")
        raise ResubmitError("NOT_APPROVED", "这条申请不是已批准状态，无法开始补时。")
