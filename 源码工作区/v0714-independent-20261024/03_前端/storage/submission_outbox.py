"""v0.6.0 提交可靠性中心：持久化发件箱（outbox）。

设计目标（对应验收标准）：
1. 断网自动排队——提交前先落库为 ``queued``，网络失败不丢；
2. 恢复后补传——按 ``next_attempt_at`` 指数退避重试，进程重启后仍能续传；
3. 服务器回执后才显示成功——只有写入了 ``receipt_no`` 才算 ``sent``；
4. 教师端可查提交编号——``receipt_no`` 与 ``receipt_json`` 同时保留。

状态机::

    queued --claim--> uploading --mark_sent--> sent
                          |
                          +--mark_failed--> failed --(退避到期)--> uploading
                                                |
                                                +--达到上限--> dead

幂等：``idempotency_key`` 由学生、作业、学习日与内容哈希合成，
同一份内容重复入队只会更新既有行，不会产生第二条上传。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

STATE_QUEUED = "queued"
STATE_UPLOADING = "uploading"
STATE_SENT = "sent"
STATE_FAILED = "failed"
STATE_DEAD = "dead"
# 上传中状态的最长占有时长：超过即视为发送进程已中断，放回队列自动重试。
# 正常一次上传（含附件打包）远小于该值；服务端内容级去重保证重发不产生重复记录。
STALE_UPLOAD_SECONDS = 30 * 60

LIVE_STATES = (STATE_QUEUED, STATE_UPLOADING, STATE_FAILED)

# 退避阶梯（秒）：30s / 2m / 8m / 30m / 2h
BACKOFF_SECONDS = (30, 120, 480, 1800, 7200)
DEFAULT_MAX_ATTEMPTS = len(BACKOFF_SECONDS)

STATE_LABELS = {
    STATE_QUEUED: "排队待传",
    STATE_UPLOADING: "正在上传",
    STATE_SENT: "服务器已接收",
    STATE_FAILED: "等待重试",
    STATE_DEAD: "多次失败，需人工处理",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def iso(value: datetime | None = None) -> str:
    return (value or _now()).astimezone(timezone.utc).isoformat(timespec="seconds")


def parse_iso(text: Any) -> datetime | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def idempotency_key(
    *,
    student_id: str,
    assignment_key: str,
    learning_day_key: str,
    content_sha256: str,
) -> str:
    raw = "\0".join(
        (
            str(student_id or "").strip(),
            str(assignment_key or "").strip(),
            str(learning_day_key or "").strip(),
            str(content_sha256 or "").strip(),
        )
    )
    return hashlib.sha256(raw.encode("utf-8", errors="surrogatepass")).hexdigest()


SCHEMA = """
CREATE TABLE IF NOT EXISTS submission_outbox (
    id TEXT PRIMARY KEY,
    submission_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    assignment_key TEXT NOT NULL DEFAULT '',
    learning_day_key TEXT NOT NULL DEFAULT '',
    student_id TEXT NOT NULL DEFAULT '',
    content_sha256 TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 5,
    next_attempt_at TEXT NOT NULL DEFAULT '',
    last_error TEXT NOT NULL DEFAULT '',
    last_error_code TEXT NOT NULL DEFAULT '',
    receipt_no TEXT NOT NULL DEFAULT '',
    receipt_json TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    sent_at TEXT NOT NULL DEFAULT ''
)
"""

INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_outbox_due ON submission_outbox(state, next_attempt_at)",
    "CREATE INDEX IF NOT EXISTS idx_outbox_submission ON submission_outbox(submission_id)",
)


def init_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute(SCHEMA)
        for statement in INDEXES:
            conn.execute(statement)
        conn.commit()


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    data = {key: row[key] for key in row.keys()}
    data["state_label"] = STATE_LABELS.get(str(data.get("state") or ""), str(data.get("state") or ""))
    data["retryable"] = str(data.get("state") or "") in (STATE_QUEUED, STATE_FAILED)
    return data


def enqueue(
    db_path: Path,
    *,
    submission_id: str,
    student_id: str,
    assignment_key: str,
    learning_day_key: str = "",
    content_sha256: str = "",
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> dict[str, Any]:
    """把一次提交放进发件箱；相同内容重复入队只刷新既有行。"""
    init_db(db_path)
    key = idempotency_key(
        student_id=student_id,
        assignment_key=assignment_key,
        learning_day_key=learning_day_key,
        content_sha256=content_sha256,
    )
    stamp = iso()
    row_id = hashlib.sha256(f"{key}:{stamp}".encode("utf-8")).hexdigest()[:24]
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        existing = conn.execute(
            "SELECT * FROM submission_outbox WHERE idempotency_key = ?", (key,)
        ).fetchone()
        if existing is not None:
            state = str(existing["state"] or "")
            # 已发送的保持不动（避免重复上传）；死信重新入队时给一次机会。
            if state == STATE_SENT:
                return _row_to_dict(existing)
            conn.execute(
                """
                UPDATE submission_outbox
                SET submission_id = ?, state = ?, next_attempt_at = ?, updated_at = ?
                WHERE idempotency_key = ?
                """,
                (str(submission_id or ""), STATE_QUEUED, stamp, stamp, key),
            )
            conn.commit()
            refreshed = conn.execute(
                "SELECT * FROM submission_outbox WHERE idempotency_key = ?", (key,)
            ).fetchone()
            return _row_to_dict(refreshed)
        conn.execute(
            """
            INSERT INTO submission_outbox
                (id, submission_id, idempotency_key, assignment_key, learning_day_key,
                 student_id, content_sha256, state, attempt_count, max_attempts,
                 next_attempt_at, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
            """,
            (
                row_id,
                str(submission_id or ""),
                key,
                str(assignment_key or ""),
                str(learning_day_key or ""),
                str(student_id or ""),
                str(content_sha256 or ""),
                STATE_QUEUED,
                max(1, int(max_attempts or DEFAULT_MAX_ATTEMPTS)),
                stamp,
                stamp,
                stamp,
            ),
        )
        conn.commit()
        created = conn.execute("SELECT * FROM submission_outbox WHERE id = ?", (row_id,)).fetchone()
        return _row_to_dict(created)


def claim(db_path: Path, limit: int = 5) -> list[dict[str, Any]]:
    """取一批到期的待传任务并标记为上传中，避免并发重复发送。"""
    init_db(db_path)
    stamp = iso()
    claimed: list[dict[str, Any]] = []
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN IMMEDIATE")
        # 进程在上传中途崩溃/被杀会把行永远留在 uploading：claim 不认、退避不看，
        # 学生端只剩一条「正在上传」的死状态且不会再自动补传。超过阈值的视为
        # 上传已中断，放回队列重试。发送本身有服务端内容级去重兜底，重发不会
        # 产生重复记录，所以这里宁可重发也不能让提交卡死。
        stale_before = iso(datetime.now(timezone.utc) - timedelta(seconds=STALE_UPLOAD_SECONDS))
        conn.execute(
            """
            UPDATE submission_outbox SET state = ?, updated_at = ?
            WHERE state = ? AND updated_at <= ?
            """,
            (STATE_QUEUED, stamp, STATE_UPLOADING, stale_before),
        )
        rows = conn.execute(
            """
            SELECT * FROM submission_outbox
            WHERE state IN (?, ?) AND (next_attempt_at = '' OR next_attempt_at <= ?)
            ORDER BY created_at ASC
            LIMIT ?
            """,
            (STATE_QUEUED, STATE_FAILED, stamp, max(1, int(limit or 1))),
        ).fetchall()
        for row in rows:
            conn.execute(
                "UPDATE submission_outbox SET state = ?, updated_at = ? WHERE id = ?",
                (STATE_UPLOADING, stamp, str(row["id"])),
            )
            data = {key: row[key] for key in row.keys()}
            data["state"] = STATE_UPLOADING
            claimed.append(data)
        conn.commit()
    return claimed


def mark_sent(
    db_path: Path,
    outbox_id: str,
    *,
    receipt_no: str = "",
    receipt: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    init_db(db_path)
    stamp = iso()
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute(
            """
            UPDATE submission_outbox
            SET state = ?, receipt_no = ?, receipt_json = ?, sent_at = ?,
                updated_at = ?, last_error = '', last_error_code = ''
            WHERE id = ?
            """,
            (
                STATE_SENT,
                str(receipt_no or ""),
                json.dumps(receipt or {}, ensure_ascii=False),
                stamp,
                stamp,
                str(outbox_id or ""),
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM submission_outbox WHERE id = ?", (str(outbox_id or ""),)).fetchone()
        return None if row is None else _row_to_dict(row)


def mark_failed(
    db_path: Path,
    outbox_id: str,
    *,
    error: str = "",
    error_code: str = "",
    retryable: bool = True,
) -> dict[str, Any] | None:
    """记录一次失败；可重试时按阶梯退避，不可重试或超额则落 dead。"""
    init_db(db_path)
    now = _now()
    stamp = iso(now)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM submission_outbox WHERE id = ?", (str(outbox_id or ""),)).fetchone()
        if row is None:
            return None
        attempts = int(row["attempt_count"] or 0) + 1
        max_attempts = max(1, int(row["max_attempts"] or DEFAULT_MAX_ATTEMPTS))
        if not retryable or attempts >= max_attempts:
            state = STATE_DEAD
            next_at = ""
        else:
            state = STATE_FAILED
            delay = BACKOFF_SECONDS[min(attempts - 1, len(BACKOFF_SECONDS) - 1)]
            next_at = iso(now + timedelta(seconds=delay))
        conn.execute(
            """
            UPDATE submission_outbox
            SET state = ?, attempt_count = ?, next_attempt_at = ?,
                last_error = ?, last_error_code = ?, updated_at = ?
            WHERE id = ?
            """,
            (state, attempts, next_at, str(error or ""), str(error_code or ""), stamp, str(outbox_id or "")),
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM submission_outbox WHERE id = ?", (str(outbox_id or ""),)).fetchone()
        return _row_to_dict(updated)


def list_items(db_path: Path, limit: int = 50) -> list[dict[str, Any]]:
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM submission_outbox ORDER BY created_at DESC LIMIT ?",
            (max(1, int(limit or 50)),),
        ).fetchall()
        return [_row_to_dict(row) for row in rows]


def find_by_submission(db_path: Path, submission_id: str) -> dict[str, Any] | None:
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM submission_outbox WHERE submission_id = ? ORDER BY created_at DESC LIMIT 1",
            (str(submission_id or ""),),
        ).fetchone()
        return None if row is None else _row_to_dict(row)


def reset_dead(db_path: Path, outbox_id: str) -> dict[str, Any] | None:
    """人工点一次“重试”给死信一次机会，清空计数重新排队。"""
    init_db(db_path)
    stamp = iso()
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute(
            """
            UPDATE submission_outbox
            SET state = ?, attempt_count = 0, next_attempt_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (STATE_QUEUED, stamp, stamp, str(outbox_id or "")),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM submission_outbox WHERE id = ?", (str(outbox_id or ""),)).fetchone()
        return None if row is None else _row_to_dict(row)


def stats(db_path: Path) -> dict[str, Any]:
    """提交可靠性中心顶部的计数卡。"""
    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT state, COUNT(*) AS total FROM submission_outbox GROUP BY state"
        ).fetchall()
        pending_row = conn.execute(
            """
            SELECT COUNT(*) AS total FROM submission_outbox
            WHERE state IN (?, ?) AND next_attempt_at <> '' AND next_attempt_at <= ?
            """,
            (STATE_QUEUED, STATE_FAILED, iso()),
        ).fetchone()
    counts = {str(row["state"]): int(row["total"] or 0) for row in rows}
    pending = sum(counts.get(state, 0) for state in LIVE_STATES)
    return {
        "counts": counts,
        "pending": pending,
        "due_now": int(pending_row["total"] or 0) if pending_row is not None else 0,
        "sent": counts.get(STATE_SENT, 0),
        "failed": counts.get(STATE_FAILED, 0),
        "dead": counts.get(STATE_DEAD, 0),
        "uploading": counts.get(STATE_UPLOADING, 0),
    }
