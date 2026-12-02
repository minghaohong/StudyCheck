"""服务端权威学习计时存储（authoritative_timer）。

设计要点：
- 独立 sqlite 库（默认与 review_results.db 同目录的 learning_sessions.db），
  不改动 review_results 表结构，保证教师网页只读契约。
- 有效时长由服务端根据心跳事件累计，不信任客户端上报的"完成状态"：
    * 仅当相邻两次心跳都是 foreground=True 且 playing=True 时，才把
      [上次服务端接收时间, 本次服务端接收时间] 的墙钟间隔计入有效时长；
    * 心跳间隔超过阈值（heartbeat_gap_threshold，默认 15 秒）视为心跳中断，
      该区间不计入；
    * 客户端上报时间与服务端时间偏差超过容忍（clock_skew_tolerance，默认 ±120 秒）
      或客户端时间倒流/大幅跳跃时，该区间不计入（改本机时间无法刷时长）；
    * 同一 (session_id, heartbeat_seq) 重放幂等，不重复累计；
    * 暂停（foreground=False 或 playing=False）不累计。
- eligible 由服务端按 effective_seconds >= required_seconds 派生。

审计表 learning_heartbeats 只记录会话/时间/序号/接受拒绝原因/有效秒，
不记录 token、Cookie、密码或隐私字段。
"""

from __future__ import annotations

import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


DEFAULT_HEARTBEAT_GAP_THRESHOLD = 15.0
DEFAULT_CLOCK_SKEW_TOLERANCE = 120.0

ACTIVE = "active"
FINISHED = "finished"


class TimerError(Exception):
    """计时模块基础错误。"""


class TimerSessionNotFound(TimerError):
    """会话不存在。"""


class TimerOwnershipError(TimerError):
    """越权访问他人会话。"""


def iso_now(epoch: float | None = None) -> str:
    value = time.time() if epoch is None else epoch
    return datetime.fromtimestamp(value, tz=timezone.utc).isoformat()


def _connect(db_path: Path | str) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    _ensure_schema(conn)
    return conn


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS learning_sessions (
            session_id TEXT PRIMARY KEY,
            student_id TEXT NOT NULL,
            assignment_key TEXT NOT NULL DEFAULT '',
            required_seconds REAL NOT NULL,
            server_started_at TEXT NOT NULL,
            effective_seconds REAL NOT NULL DEFAULT 0,
            last_heartbeat_at TEXT,
            last_heartbeat_seq INTEGER,
            status TEXT NOT NULL DEFAULT 'active',
            last_server_epoch REAL,
            last_client_epoch REAL,
            last_foreground INTEGER,
            last_playing INTEGER,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS learning_heartbeats (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            received_at TEXT NOT NULL,
            server_epoch REAL NOT NULL,
            client_timestamp REAL NOT NULL,
            heartbeat_seq INTEGER NOT NULL,
            video_key TEXT NOT NULL DEFAULT '',
            position_seconds REAL NOT NULL DEFAULT 0,
            foreground INTEGER NOT NULL,
            playing INTEGER NOT NULL,
            accepted INTEGER NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            effective_delta REAL NOT NULL DEFAULT 0,
            UNIQUE(session_id, heartbeat_seq)
        )
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_learning_heartbeats_session
        ON learning_heartbeats(session_id)
        """
    )


def _view(row: sqlite3.Row) -> dict[str, Any]:
    required = float(row["required_seconds"] or 0)
    effective = float(row["effective_seconds"] or 0)
    return {
        "session_id": row["session_id"],
        "student_id": row["student_id"],
        "assignment_key": row["assignment_key"] or "",
        "required_seconds": required,
        "server_started_at": row["server_started_at"],
        "effective_seconds": round(effective, 3),
        "eligible": effective >= required,
        "status": row["status"],
        "last_heartbeat_at": row["last_heartbeat_at"] or "",
        "last_heartbeat_seq": row["last_heartbeat_seq"],
    }


def find_active_session(
    db_path: Path | str,
    *,
    student_id: str,
    assignment_key: str,
) -> dict[str, Any] | None:
    """查找同一学生、同一作业下仍在进行中的会话。

    D-01 修复依据：计时窗口必须由服务端按（学生 + 作业）复用，
    否则客户端清缓存、换机或直接重发请求都能拿到一个全新会话，
    从而把已累计的有效学习时长清零。
    """
    with _connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT * FROM learning_sessions
            WHERE student_id = ? AND assignment_key = ? AND status = 'active'
            ORDER BY created_at DESC, rowid DESC
            LIMIT 1
            """,
            (student_id, assignment_key or ""),
        ).fetchone()
    return _view(row) if row is not None else None


def get_or_create_session(
    db_path: Path | str,
    *,
    student_id: str,
    required_seconds: float,
    assignment_key: str = "",
    now: float | None = None,
) -> dict[str, Any]:
    """复用已有活动会话；没有才新建。

    返回值比 create_session 多一个 reused 标记，便于客户端与服务端
    在同一契约下判断“这是一次续用还是首次开启”。
    """
    existing = find_active_session(
        db_path, student_id=student_id, assignment_key=assignment_key
    )
    if existing is not None:
        # 达标门槛只在提高时同步，避免客户端用更小的值把门槛压低。
        if float(required_seconds or 0) > float(existing.get("required_seconds") or 0):
            with _connect(db_path) as conn:
                conn.execute(
                    "UPDATE learning_sessions SET required_seconds = ? WHERE session_id = ?",
                    (float(required_seconds), existing["session_id"]),
                )
                row = conn.execute(
                    "SELECT * FROM learning_sessions WHERE session_id = ?",
                    (existing["session_id"],),
                ).fetchone()
            existing = _view(row)
        return {**existing, "reused": True}
    created = create_session(
        db_path,
        student_id=student_id,
        required_seconds=required_seconds,
        assignment_key=assignment_key,
        now=now,
    )
    return {**created, "reused": False}


def create_session(
    db_path: Path | str,
    *,
    student_id: str,
    required_seconds: float,
    assignment_key: str = "",
    now: float | None = None,
) -> dict[str, Any]:
    started = time.time() if now is None else now
    session_id = uuid.uuid4().hex
    started_at = iso_now(started)
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO learning_sessions (
                session_id, student_id, assignment_key, required_seconds,
                server_started_at, effective_seconds, status, created_at
            ) VALUES (?, ?, ?, ?, ?, 0, 'active', ?)
            """,
            (
                session_id,
                student_id,
                assignment_key or "",
                float(required_seconds),
                started_at,
                started_at,
            ),
        )
        row = conn.execute(
            "SELECT * FROM learning_sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
    return _view(row)


def get_session(
    db_path: Path | str,
    session_id: str,
    *,
    student_id: str | None = None,
    admin: bool = False,
) -> dict[str, Any]:
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM learning_sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
    if row is None:
        raise TimerSessionNotFound(session_id)
    if not admin and student_id is not None and row["student_id"] != student_id:
        raise TimerOwnershipError(session_id)
    return _view(row)


def apply_heartbeat(
    db_path: Path | str,
    session_id: str,
    *,
    student_id: str,
    video_key: str = "",
    position_seconds: float = 0.0,
    foreground: bool = False,
    playing: bool = False,
    client_timestamp: float = 0.0,
    heartbeat_seq: int,
    heartbeat_gap_threshold: float = DEFAULT_HEARTBEAT_GAP_THRESHOLD,
    clock_skew_tolerance: float = DEFAULT_CLOCK_SKEW_TOLERANCE,
    now: float | None = None,
) -> dict[str, Any]:
    server_now = time.time() if now is None else float(now)
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM learning_sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
        if row is None:
            raise TimerSessionNotFound(session_id)
        if row["student_id"] != student_id:
            raise TimerOwnershipError(session_id)

        foreground_b = 1 if foreground else 0
        playing_b = 1 if playing else 0

        # 会话结束后不再累计，但仍记录审计，返回当前状态。
        if row["status"] == FINISHED:
            conn.execute(
                """
                INSERT OR IGNORE INTO learning_heartbeats (
                    session_id, received_at, server_epoch, client_timestamp,
                    heartbeat_seq, video_key, position_seconds, foreground, playing,
                    accepted, reason, effective_delta
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'session_finished', 0)
                """,
                (
                    session_id, iso_now(server_now), server_now, float(client_timestamp),
                    int(heartbeat_seq), video_key or "", float(position_seconds),
                    foreground_b, playing_b,
                ),
            )
            conn.commit()
            fresh = conn.execute(
                "SELECT * FROM learning_sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            return _view(fresh)

        # 幂等：同一 heartbeat_seq 重放不重复累计。
        replay = conn.execute(
            "SELECT id FROM learning_heartbeats WHERE session_id = ? AND heartbeat_seq = ?",
            (session_id, int(heartbeat_seq)),
        ).fetchone()
        if replay is not None:
            return _view(row)

        prev_epoch = row["last_server_epoch"]
        prev_active = (
            bool(row["last_foreground"]) and bool(row["last_playing"])
            if row["last_foreground"] is not None
            else False
        )
        cur_active = bool(foreground) and bool(playing)

        delta = 0.0
        reason = "accepted"
        if prev_epoch is None:
            reason = "session_start"
        else:
            gap = server_now - float(prev_epoch)
            if gap < 0:
                reason = "server_time_reversal"
            elif gap > heartbeat_gap_threshold:
                reason = "heartbeat_gap"
            elif abs(float(client_timestamp) - server_now) > clock_skew_tolerance:
                reason = "clock_skew"
            elif (
                row["last_client_epoch"] is not None
                and float(client_timestamp) < float(row["last_client_epoch"]) - 1.0
            ):
                reason = "client_time_reversed"
            elif not (prev_active and cur_active):
                reason = "paused"
            else:
                delta = gap

        new_effective = float(row["effective_seconds"] or 0.0) + delta
        conn.execute(
            """
            UPDATE learning_sessions SET
                effective_seconds = ?,
                last_heartbeat_at = ?,
                last_heartbeat_seq = ?,
                last_server_epoch = ?,
                last_client_epoch = ?,
                last_foreground = ?,
                last_playing = ?
            WHERE session_id = ?
            """,
            (
                new_effective,
                iso_now(server_now),
                int(heartbeat_seq),
                server_now,
                float(client_timestamp),
                foreground_b,
                playing_b,
                session_id,
            ),
        )
        conn.execute(
            """
            INSERT INTO learning_heartbeats (
                session_id, received_at, server_epoch, client_timestamp,
                heartbeat_seq, video_key, position_seconds, foreground, playing,
                accepted, reason, effective_delta
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id, iso_now(server_now), server_now, float(client_timestamp),
                int(heartbeat_seq), video_key or "", float(position_seconds),
                foreground_b, playing_b,
                1 if reason == "accepted" else 0, reason, delta,
            ),
        )
        conn.commit()
        fresh = conn.execute(
            "SELECT * FROM learning_sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
    return _view(fresh)


def finish_session(
    db_path: Path | str,
    session_id: str,
    *,
    student_id: str,
    now: float | None = None,
) -> dict[str, Any]:
    server_now = time.time() if now is None else float(now)
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM learning_sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
        if row is None:
            raise TimerSessionNotFound(session_id)
        if row["student_id"] != student_id:
            raise TimerOwnershipError(session_id)
        conn.execute(
            "UPDATE learning_sessions SET status = 'finished' WHERE session_id = ?",
            (session_id,),
        )
        fresh = conn.execute(
            "SELECT * FROM learning_sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
    return _view(fresh)
