"""服务端权威学习计时存储（authoritative_timer）。

设计要点：
- 独立 sqlite 库（默认与 review_results.db 同目录的 learning_sessions.db），
  不改动 review_results 表结构，保证教师网页只读契约。
- 有效时长由服务端根据心跳事件判定，不信任客户端上报的"完成状态"：
    * SC-33 判定核心是 :func:`evaluate_effective_seconds`（纯函数）；
      落库链路（lane B，2026-12-14）只判定（上一跳 -> 本跳）一个区间，
      把 counted delta 原子累加到 effective_seconds，判定状态（重复观看
      轮次 / 位置冻结锚点 / 单日累计）checkpoint 在会话行
      ``sc33_inc_state``。旧会话首次心跳从历史心跳有界推导 checkpoint，
      不再每跳全历史重扫——重扫持写锁是生产 database is locked 的根因。
      全量 evaluate 保留作离线审计/等价对照，不进心跳热路径。
    * 空档阈值默认 30.0 秒（SC-33 口径），超过该间隔的区间不计入；可经
      `timer_decision_config.json` 后台配置，dashboard/sc33_config.py 提供入口；
    * 时间基准只认服务端接收时间 server_epoch；客户端时间戳只作审计，
      不参与有效时长计算。虚拟机墙钟缺失、时区错误或时间倒流不会阻断学习，
      改本机时间也无法刷时长；
    * 同一 (session_id, heartbeat_seq) 重放幂等，不重复累计；
    * 暂停（foreground=False 或 playing=False）不累计。
- eligible 由服务端按 effective_seconds >= required_seconds 派生；required 是
  门槛、duration 是分母，两个字段严格分开，分母取不到时标 duration_unknown，
  绝不猜、绝不回落 required。

审计表 learning_heartbeats 只记录会话/时间/序号/接受拒绝原因/有效秒，
不记录 token、Cookie、密码或隐私字段。
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
import uuid
from collections.abc import Mapping as _Mapping
from dataclasses import dataclass as _dataclass, replace as _replace
from datetime import datetime, timezone
import json as _json
from pathlib import Path
from typing import Any


# SC-33 已拍板：空档阈值 30.0 秒（旧口径 15 秒作废）。
DEFAULT_HEARTBEAT_GAP_THRESHOLD = 30.0
SC33_GAP_SECONDS = 30.0
# 老客户端只上报 foreground/playing/position/时间戳，不上报 interaction/speed；
# 缺这些字段时按“满足”计但标 low_confidence，避免把全部有效时长清零。
SC33_MINIMAL_POLICY = "lenient"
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


def _beijing_date(epoch: float) -> str:
    """心跳所属北京时间日（UTC+8），单日上限按此分日。"""
    from datetime import timedelta as _td

    return datetime.fromtimestamp(epoch, tz=timezone(_td(hours=8))).date().isoformat()


_SCHEMA_READY: set[tuple[str, int]] = set()
_SCHEMA_LOCK = threading.Lock()


def _connect(db_path: Path | str) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Lane B (2026-12-14): 心跳写者不能死于 "database is locked"。
    # WAL 让读者与单写者并行；busy_timeout 让写者排队而不是默认 5 秒
    # 后抛错；schema DDL 每进程每库文件只跑一次（DDL 也抢写锁）。
    conn = sqlite3.connect(path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    try:
        key = (str(path.resolve()), int(path.stat().st_ino))
    except OSError:
        key = (str(path.resolve()), 0)
    if key not in _SCHEMA_READY:
        with _SCHEMA_LOCK:
            if key not in _SCHEMA_READY:
                _ensure_schema(conn)
                conn.commit()
                _SCHEMA_READY.add(key)
    return conn


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    """运行时自愈加列：老库缺列时补上，不写迁移文件、不动既有数据。

    学生机上的老库不能靠一次性脚本回填；每次连库都幂等检查一次，缺什么补什么。
    """
    names = {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in names:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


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
    # Lane B：上一跳查询 / 单日累计 / 冻结锚点回溯都按 (会话, 时间) 走索引，
    # 不再全表/全会话扫描。791MB 生产库首次建索引由部署脚本停服时预跑。
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_learning_heartbeats_session_epoch
        ON learning_heartbeats(session_id, server_epoch, heartbeat_seq)
        """
    )
    # prof-batch2 附 B：video_key 注册表（video_key → 标题/URL/时长/作业/天）。
    # 老客户端不上报时由调用方用 task_config 的分集 URL 哈希反推（见 resolve_video_key_by_url）。
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS video_key_map (
            video_key TEXT PRIMARY KEY,
            title TEXT NOT NULL DEFAULT '',
            url TEXT NOT NULL DEFAULT '',
            required_seconds REAL,
            assignment_key TEXT NOT NULL DEFAULT '',
            learning_day_key TEXT NOT NULL DEFAULT '',
            first_seen_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS unmapped_keys (
            video_key TEXT PRIMARY KEY,
            first_seen_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            heartbeat_count INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    # D1/D2/D3 + SC-33 审计列：老库在运行时补齐，绝不写一次性回填脚本。
    for column, ddl in (
        # D2：分母未知时库里留 NULL，绝不写 0（0 会被当成“真实的 0 秒片长”）。
        ("duration_seconds", "REAL"),
        ("duration_unknown", "INTEGER NOT NULL DEFAULT 0"),
        ("client_version", "TEXT NOT NULL DEFAULT ''"),
        # Lane B 增量判定 checkpoint（JSON）：重复观看轮次 / 冻结锚点 /
        # 单日累计。空串 = 尚未初始化，首次心跳从历史推导后写入。
        ("sc33_inc_state", "TEXT NOT NULL DEFAULT ''"),
    ):
        _ensure_column(conn, "learning_sessions", column, ddl)
    for column, ddl in (
        ("sc33_interaction_ok", "INTEGER"),
        ("sc33_speed", "REAL"),
        ("sc33_seek", "INTEGER NOT NULL DEFAULT 0"),
        ("sc33_window_id", "TEXT NOT NULL DEFAULT ''"),
        ("sc33_segment_id", "TEXT NOT NULL DEFAULT ''"),
        ("sc33_watch_id", "TEXT NOT NULL DEFAULT '0'"),
        ("supervision_mode", "TEXT NOT NULL DEFAULT ''"),
        ("sc33_audit", "TEXT NOT NULL DEFAULT ''"),
        ("client_version", "TEXT NOT NULL DEFAULT ''"),
    ):
        _ensure_column(conn, "learning_heartbeats", column, ddl)


def _view(row: sqlite3.Row) -> dict[str, Any]:
    required = float(row["required_seconds"] or 0)
    effective = float(row["effective_seconds"] or 0)
    return {
        "session_id": row["session_id"],
        "student_id": row["student_id"],
        "assignment_key": row["assignment_key"] or "",
        "required_seconds": required,
        # D2：门槛（required）与分母（duration）是两个字段。库里分母未知存 NULL，
        # D1 允许对外返回 0，但必须用 duration_unknown=true 区分“未知”与“真 0 秒”。
        "duration_seconds": float(row["duration_seconds"] or 0) if "duration_seconds" in row.keys() else 0.0,
        "duration_unknown": bool(row["duration_unknown"]) if "duration_unknown" in row.keys() else False,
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
    configured_duration: float | None = None,
    video_duration: float | None = None,
    platform_duration: float | None = None,
) -> dict[str, Any]:
    """复用已有活动会话；没有才新建。

    返回值比 create_session 多一个 reused 标记，便于客户端与服务端
    在同一契约下判断“这是一次续用还是首次开启”。
    """
    resolution = resolve_duration_seconds(
        configured_duration=configured_duration,
        video_duration=video_duration,
        platform_duration=platform_duration,
        required_seconds=required_seconds,
    )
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
        # D1/D2：分母只在解析出正数时覆盖，未知不写 0、不回落 required。
        if not resolution.duration_unknown:
            with _connect(db_path) as conn:
                conn.execute(
                    "UPDATE learning_sessions SET duration_seconds = ?, duration_unknown = 0 WHERE session_id = ?",
                    (resolution.duration_seconds, existing["session_id"]),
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
        configured_duration=configured_duration,
        video_duration=video_duration,
        platform_duration=platform_duration,
    )
    return {**created, "reused": False}


def create_session(
    db_path: Path | str,
    *,
    student_id: str,
    required_seconds: float,
    assignment_key: str = "",
    now: float | None = None,
    configured_duration: float | None = None,
    video_duration: float | None = None,
    platform_duration: float | None = None,
) -> dict[str, Any]:
    started = time.time() if now is None else now
    session_id = uuid.uuid4().hex
    started_at = iso_now(started)
    # D1/D2：duration 与 required 是两个字段；取不到分母只写 duration_unknown=true，
    # 库里 duration_seconds 留 NULL，绝不写 0、绝不回落 required。
    resolution = resolve_duration_seconds(
        configured_duration=configured_duration,
        video_duration=video_duration,
        platform_duration=platform_duration,
        required_seconds=required_seconds,
    )
    stored_duration = None if resolution.duration_unknown else resolution.duration_seconds
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO learning_sessions (
                session_id, student_id, assignment_key, required_seconds,
                duration_seconds, duration_unknown,
                server_started_at, effective_seconds, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 'active', ?)
            """,
            (
                session_id,
                student_id,
                assignment_key or "",
                float(required_seconds),
                stored_duration,
                int(resolution.duration_unknown),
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


@_dataclass(frozen=True)
class DurationResolution:
    """D1/D2：门槛分母解析结果。required 是门槛、duration 是分母，严格分开。"""

    duration_seconds: float
    duration_unknown: bool
    source: str
    required_seconds: float


def resolve_duration_seconds(
    *,
    configured_duration: float | None = None,
    video_duration: float | None = None,
    platform_duration: float | None = None,
    required_seconds: float = 0.0,
) -> DurationResolution:
    """D1/D2：分母优先级 = 配置 duration → video.duration → 平台接口。

    取不到就写 ``duration_unknown=True`` 并留 0，**不猜、绝不回落 required**。
    这里没有、也不允许有任何固定秒数兜底；required 只作为独立门槛字段返回。
    """
    required = float(required_seconds or 0)
    for source, value in (
        ("config", configured_duration),
        ("video.duration", video_duration),
        ("platform", platform_duration),
    ):
        number = _as_number(value)
        if number is not None and number > 0:
            return DurationResolution(number, False, source, required)
    return DurationResolution(0.0, True, "unknown", required)


def normalize_position_seconds(position_seconds: float, supervision_mode: str = "") -> float:
    """D3：低监管（official_page_low）会话的 position_seconds 固定 0。

    墙钟时间不是播放位置；把它当 position 会让短片算出 100% 的假完成。
    """
    if str(supervision_mode or "") == "official_page_low":
        return 0.0
    number = _as_number(position_seconds)
    return number if number is not None and number > 0 else 0.0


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
    # ---- SC-33 / D1-D3 扩展参数（老客户端不传，保持向后兼容）----
    client_version: str = "",
    supervision_mode: str = "",
    interaction_ok: bool | None = None,
    speed: float | None = None,
    seek: bool = False,
    window_id: str = "",
    segment_id: str = "",
    watch_id: str = "0",
    configured_duration: float | None = None,
    video_duration: float | None = None,
    platform_duration: float | None = None,
) -> dict[str, Any]:
    server_now = time.time() if now is None else float(now)
    # D3：低监管会话的 position 固定 0，墙钟不能冒充播放位置。
    position_seconds = normalize_position_seconds(position_seconds, supervision_mode)
    with _connect(db_path) as conn:
        # Lane B：判定+落库一个写事务。判定已是 O(1) 区间判定，
        # 持锁毫秒级；并发心跳靠 busy_timeout 排队，不再 locked 断连。
        # 异常时连接上下文管理器回滚，整跳不落，客户端可同 seq 重试。
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM learning_sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
        if row is None:
            raise TimerSessionNotFound(session_id)
        if row["student_id"] != student_id:
            raise TimerOwnershipError(session_id)

        foreground_b = 1 if foreground else 0
        playing_b = 1 if playing else 0
        interaction_b = None if interaction_ok is None else (1 if interaction_ok else 0)
        speed_value = _as_number(speed)
        seek_b = 1 if seek else 0

        # 会话结束后不再累计，但仍记录审计，返回当前状态。
        if row["status"] == FINISHED:
            conn.execute(
                """
                INSERT OR IGNORE INTO learning_heartbeats (
                    session_id, received_at, server_epoch, client_timestamp,
                    heartbeat_seq, video_key, position_seconds, foreground, playing,
                    accepted, reason, effective_delta,
                    sc33_interaction_ok, sc33_speed, sc33_seek, sc33_window_id,
                    sc33_segment_id, sc33_watch_id, supervision_mode
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'session_finished', 0, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id, iso_now(server_now), server_now, float(client_timestamp),
                    int(heartbeat_seq), video_key or "", float(position_seconds),
                    foreground_b, playing_b,
                    interaction_b, speed_value, seek_b, str(window_id or ""),
                    str(segment_id or ""), str(watch_id or "0"), str(supervision_mode or ""),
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

        # D1/D2：分母（duration）与门槛（required）分开解析。未知时只标 unknown，
        # duration_seconds 保持 NULL（绝不写 0、绝不回落 required）。
        if configured_duration is not None or video_duration is not None or platform_duration is not None:
            resolution = resolve_duration_seconds(
                configured_duration=configured_duration,
                video_duration=video_duration,
                platform_duration=platform_duration,
                required_seconds=float(row["required_seconds"] or 0),
            )
            if resolution.duration_unknown:
                conn.execute(
                    "UPDATE learning_sessions SET duration_unknown = 1 WHERE session_id = ?",
                    (session_id,),
                )
            else:
                conn.execute(
                    "UPDATE learning_sessions SET duration_seconds = ?, duration_unknown = 0 WHERE session_id = ?",
                    (resolution.duration_seconds, session_id),
                )

        prev_epoch = row["last_server_epoch"]
        prev_active = (
            bool(row["last_foreground"]) and bool(row["last_playing"])
            if row["last_foreground"] is not None
            else False
        )
        cur_active = bool(foreground) and bool(playing)
        # SC-33 #2：读取后台配置；调用方显式覆盖仍优先。
        sc33_params = effective_params(db_path, heartbeat_gap_threshold=heartbeat_gap_threshold)
        gap_threshold = sc33_params.gap_seconds

        delta = 0.0
        reason = "accepted"
        if prev_epoch is None:
            reason = "session_start"
        else:
            gap = server_now - float(prev_epoch)
            if gap < 0:
                reason = "server_time_reversal"
            elif gap > gap_threshold:
                reason = "heartbeat_gap"
            elif not (prev_active and cur_active):
                reason = "paused"
            else:
                delta = gap

        # ---- Lane B 增量判定：只判定（上一跳 -> 本跳）一个区间 ----
        # 心跳按 server_epoch append-only，历史区间判定不再变化；
        # 重复观看 / 冻结 / 单日上限状态由 checkpoint 带入（旧会话首次
        # 从历史有界推导）。判定函数与全量 evaluate 共用 _decide_interval，
        # 等价性由 test_timer_incremental_lane_b 覆盖（含单日跨零点、
        # 冻结、repeat、seek）。参数变更只影响新区间，历史不回算。
        prev_row = conn.execute(
            """
            SELECT server_epoch, foreground, playing, position_seconds, client_timestamp,
                   heartbeat_seq, sc33_interaction_ok, sc33_speed, sc33_seek, sc33_window_id,
                   sc33_segment_id, sc33_watch_id, supervision_mode
            FROM learning_heartbeats WHERE session_id = ?
            ORDER BY server_epoch DESC, heartbeat_seq DESC
            LIMIT 1
            """,
            (session_id,),
        ).fetchone()
        inc_state = _load_inc_state(
            conn, row, student_id=student_id, session_id=session_id,
            now_epoch=server_now, params=sc33_params,
        )
        if prev_row is not None:
            prev_fact = {
                "timestamp": float(prev_row["server_epoch"]),
                "foreground": bool(prev_row["foreground"]),
                "playing": bool(prev_row["playing"]),
                "position_seconds": float(prev_row["position_seconds"] or 0),
                "client_timestamp": float(prev_row["client_timestamp"] or 0),
                "heartbeat_seq": int(prev_row["heartbeat_seq"]),
                "interaction_ok": (
                    None if prev_row["sc33_interaction_ok"] is None
                    else bool(prev_row["sc33_interaction_ok"])
                ),
                "speed": prev_row["sc33_speed"],
                "seek": bool(prev_row["sc33_seek"]),
                "window_id": str(prev_row["sc33_window_id"] or ""),
                "segment_id": str(prev_row["sc33_segment_id"] or ""),
                "watch_id": str(prev_row["sc33_watch_id"] or "0"),
                "supervision_mode": str(prev_row["supervision_mode"] or ""),
                "student_id": student_id,
                "session_id": session_id,
            }
            cur_fact = {
                "timestamp": server_now,
                "foreground": bool(foreground),
                "playing": bool(playing),
                "position_seconds": float(position_seconds),
                "client_timestamp": float(client_timestamp),
                "heartbeat_seq": int(heartbeat_seq),
                "interaction_ok": interaction_ok,
                "speed": speed_value,
                "seek": bool(seek),
                "window_id": str(window_id or ""),
                "segment_id": str(segment_id or ""),
                "watch_id": str(watch_id or "0"),
                "supervision_mode": str(supervision_mode or ""),
                "student_id": student_id,
                "session_id": session_id,
            }
            # P0-1: ingestion path uses lenient for missing SC-33 fields
            # （与旧全量重算同一口径，见 evaluate 调用处历史注释）。
            segment, _seg_low = _decide_interval(
                _normalize_hb(prev_fact, 0),
                _normalize_hb(cur_fact, 1),
                _replace(sc33_params, missing_field_policy="lenient"),
                inc_state,
                0,
            )
            delta_effective = (
                float(segment.end_ts) - float(segment.start_ts)
            ) if segment.counted else 0.0
            accepted_final = 1 if segment.counted else 0
            reason_final = "accepted" if segment.counted else next(
                (r for r in segment.reasons if r != "accepted"), "not_counted"
            )
            sc33_audit = (
                f"{SC33_RULE_VERSION}|gap={sc33_params.gap_seconds:g}"
                f"|policy={sc33_params.missing_field_policy}"
                f"|low={int(_seg_low)}|segments=1"
                f"|delta={delta_effective:g}|mode=incremental"
            )
        else:
            delta_effective = 0.0
            accepted_final = 1 if reason == "accepted" else 0
            reason_final = reason
            sc33_audit = (
                f"{SC33_RULE_VERSION}|gap={sc33_params.gap_seconds:g}"
                f"|policy={sc33_params.missing_field_policy}"
                f"|low=0|segments=0|delta=0|mode=incremental"
            )
        conn.execute(
            """
            UPDATE learning_sessions SET
                last_heartbeat_at = ?,
                last_heartbeat_seq = ?,
                last_server_epoch = ?,
                last_client_epoch = ?,
                last_foreground = ?,
                last_playing = ?,
                client_version = ?,
                effective_seconds = effective_seconds + ?,
                sc33_inc_state = ?
            WHERE session_id = ?
            """,
            (
                iso_now(server_now),
                int(heartbeat_seq),
                server_now,
                float(client_timestamp),
                foreground_b,
                playing_b,
                str(client_version or ""),
                delta_effective,
                _dump_inc_state(
                    inc_state, student_id=student_id, session_id=session_id,
                    cur_date=_beijing_date(server_now),
                ),
                session_id,
            ),
        )
        conn.execute(
            """
            INSERT INTO learning_heartbeats (
                session_id, received_at, server_epoch, client_timestamp,
                heartbeat_seq, video_key, position_seconds, foreground, playing,
                accepted, reason, effective_delta,
                sc33_interaction_ok, sc33_speed, sc33_seek, sc33_window_id,
                sc33_segment_id, sc33_watch_id, supervision_mode, client_version,
                sc33_audit
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id, iso_now(server_now), server_now, float(client_timestamp),
                int(heartbeat_seq), video_key or "", float(position_seconds),
                foreground_b, playing_b,
                accepted_final, reason_final, delta_effective,
                interaction_b, speed_value, seek_b, str(window_id or ""),
                str(segment_id or ""), str(watch_id or "0"), str(supervision_mode or ""),
                str(client_version or ""), sc33_audit,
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


def set_session_client_version(db_path: Path | str, session_id: str, version: str) -> None:
    """S4/A8：会话建好后补记客户端版本（列不存在的老库先补列）。"""
    if not str(session_id or "").strip():
        return
    with _connect(db_path) as conn:
        _ensure_column(conn, "learning_sessions", "client_version", "TEXT NOT NULL DEFAULT ''")
        conn.execute(
            "UPDATE learning_sessions SET client_version = ? WHERE session_id = ?",
            (str(version or "").strip(), str(session_id)),
        )
        conn.commit()


def close_idle_sessions(
    db_path: Path | str,
    *,
    idle_minutes: float = 30.0,
    now: float | None = None,
) -> list[str]:
    """prof-20261208 I05：把空闲超 idle_minutes 无心跳的 active 会话标 finished。

    判定基准：last_heartbeat_at（有心跳的）；从未心跳过的用
    server_started_at。只改 status，不删行、不动 effective_seconds
    （冻结位置的时长仍按 SC-33 规则由心跳重算；日报里冻结段不计入
    是展示口径，不在这里扣时长）。
    推荐 idle_minutes=30：与 SC-33 空档阈值 30 秒不同，这是会话级空闲，
    半小时没心跳基本等于人走了；小于 30 分钟会误杀短暂切后台。
    返回本次 finished 的 session_id 清单。调用方（定时巡检）每天跑一次即可。
    """
    server_now = time.time() if now is None else float(now)
    cutoff = server_now - float(idle_minutes) * 60.0
    finished: list[str] = []
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT session_id, last_heartbeat_at, server_started_at"
            " FROM learning_sessions WHERE status = 'active'"
        ).fetchall()
        for row in rows:
            last = row["last_heartbeat_at"] or row["server_started_at"]
            try:
                last_epoch = datetime.fromisoformat(str(last)).timestamp()
            except (TypeError, ValueError):
                continue
            if last_epoch <= cutoff:
                conn.execute(
                    "UPDATE learning_sessions SET status = 'finished' WHERE session_id = ?",
                    (row["session_id"],),
                )
                finished.append(str(row["session_id"]))
        conn.commit()
    return finished


# ===========================================================================
# prof-batch2 附 B：video_key 注册表
# ---------------------------------------------------------------------------
# 生成点已定位：前端 video_key = storage/runtime_utils.learning_video_id(url)
# = sha1(url.strip())[:10]（course_view 建课时以它为 items 的键；心跳
# state_provider 经 playback_controller 以 video_id 传给 timer_client）。
# 会话创建时客户端把 video_key + 标题/URL/要求时长一起上报，接收端记入
# video_key_map；老客户端不上报时用 task_config 分集 URL 哈希反推
# （resolve_video_key_by_url），对不上的进 unmapped_keys 清单，不猜。
# ===========================================================================

def video_key_for_url(url: str) -> str:
    """与前端 learning_video_id 同口径：sha1(url.strip())[:10]。"""
    import hashlib as _hashlib

    return _hashlib.sha1(str(url or "").strip().encode("utf-8", errors="ignore")).hexdigest()[:10]


def register_video_key(
    db_path: Path | str,
    video_key: str,
    *,
    title: str = "",
    url: str = "",
    required_seconds: float | None = None,
    assignment_key: str = "",
    learning_day_key: str = "",
    now: float | None = None,
) -> dict[str, Any] | None:
    """会话创建时上报注册；空 key 不记。已存在则更新最后出现时间与非空字段。"""
    key = str(video_key or "").strip()
    if not key:
        return None
    stamp = iso_now(now)
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO video_key_map (
                video_key, title, url, required_seconds, assignment_key,
                learning_day_key, first_seen_at, last_seen_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(video_key) DO UPDATE SET
                title = COALESCE(NULLIF(excluded.title, ''), title),
                url = COALESCE(NULLIF(excluded.url, ''), url),
                required_seconds = COALESCE(excluded.required_seconds, required_seconds),
                assignment_key = COALESCE(NULLIF(excluded.assignment_key, ''), assignment_key),
                learning_day_key = COALESCE(NULLIF(excluded.learning_day_key, ''), learning_day_key),
                last_seen_at = excluded.last_seen_at
            """,
            (
                key, str(title or ""), str(url or ""),
                None if required_seconds is None else float(required_seconds),
                str(assignment_key or ""), str(learning_day_key or ""), stamp, stamp,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM video_key_map WHERE video_key = ?", (key,)
        ).fetchone()
    return dict(row) if row is not None else None


def lookup_video_key(db_path: Path | str, video_key: str) -> dict[str, Any] | None:
    """按 key 反查集名/标题/URL/要求时长；查不到返回 None（不猜）。"""
    key = str(video_key or "").strip()
    if not key:
        return None
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM video_key_map WHERE video_key = ?", (key,)
        ).fetchone()
    return dict(row) if row is not None else None


def resolve_video_key_by_url(
    db_path: Path | str,
    video_tasks: list[dict[str, Any]],
    *,
    assignment_key: str = "",
    learning_day_key: str = "",
) -> dict[str, str]:
    """老客户端反推：对 task_config 的分集 (url, 标题, 时长) 算 sha1[:10] 入表。

    返回 {video_key: url}；url 为空或已在表里的跳过。只认精确 URL 字符串，
    对不上的 key 不写映射、不猜标题。
    """
    resolved: dict[str, str] = {}
    for task in video_tasks or []:
        if not isinstance(task, dict):
            continue
        url = str(task.get("url") or "").strip()
        if not url:
            continue
        key = video_key_for_url(url)
        if lookup_video_key(db_path, key) is not None:
            resolved[key] = url
            continue
        required = _as_number(task.get("video_duration_seconds", task.get("watch_required_seconds", task.get("required_seconds"))))
        register_video_key(
            db_path, key,
            title=str(task.get("title") or task.get("name") or ""),
            url=url, required_seconds=required,
            assignment_key=str(task.get("assignment_key") or assignment_key or ""),
            learning_day_key=str(task.get("learning_day_key") or learning_day_key or ""),
        )
        resolved[key] = url
    return resolved


def record_unmapped_key(db_path: Path | str, video_key: str, *, now: float | None = None) -> None:
    """未知 key 的心跳记入 unmapped_keys 清单（计数 + 最后出现时间）。"""
    key = str(video_key or "").strip()
    if not key:
        return
    stamp = iso_now(now)
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO unmapped_keys (video_key, first_seen_at, last_seen_at, heartbeat_count)
            VALUES (?, ?, ?, 1)
            ON CONFLICT(video_key) DO UPDATE SET
                last_seen_at = excluded.last_seen_at,
                heartbeat_count = heartbeat_count + 1
            """,
            (key, stamp, stamp),
        )
        conn.commit()


def list_unmapped_keys(db_path: Path | str) -> list[dict[str, Any]]:
    """未映射 key 清单，供日报核查与教师端排查。"""
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM unmapped_keys ORDER BY heartbeat_count DESC, last_seen_at DESC"
        ).fetchall()
    return [dict(row) for row in rows]



# ===========================================================================
# SC-33 有效学习时长判定（纯函数层，2026-11-30）
# ---------------------------------------------------------------------------
# 本段是判定核心：只读入参、只返回结果，不读全局状态、不写库、不发网络请求。
# 落库由既有 apply_heartbeat / 调用方负责，本段不改变上面任何既有口径。
#
# 规则（一条不多、一条不少）：
#   1) 片段有效需同时满足：窗口在前台 AND (视频在播放 OR 作答页有输入)
#      AND 最近 interaction_idle_seconds 秒内有交互 AND 倍速 <= max_speed；
#   2) 拖动跳过（显式 seek 或播放位置倒退）的片段不计；
#   3) 同一片段重复观看最多 max_repeat_per_segment 次，第三次起不计；
#   4) 心跳间隔 > gap_seconds 的空档不计（断网/挂机/崩溃）；
#      断网补传的心跳按自身时间戳还原后仍按本规则判定，不给补传开后门；
#   5) 双开（同一学生同一时刻多窗口上报）只保留一个窗口，时长不叠加；
#   6) 客户端缺字段的记录按 missing_field_policy 保守处理并标记 low_confidence，
#      不报错、不丢弃整条记录。
#
# 参数默认值即任务书给定值；后台可配与审计见本段末尾 load/update 函数。
# ===========================================================================

SC33_RULE_VERSION = "sc33-r1"


@_dataclass(frozen=True)
class DecisionParams:
    """SC-33 判定的四个可配参数 + 缺字段策略。

    - interaction_idle_seconds：最近交互窗口（默认 120 秒）
    - max_speed：允许的最大倍速（默认 2.0）
    - max_repeat_per_segment：同一片段最多计入次数（默认 2）
    - gap_seconds：心跳空档上限，超过则不计（默认 30 秒）
    - missing_field_policy：conservative（缺字段→该条件不满足、片段不计、标记低可信）
      或 lenient（缺字段→按条件满足、仍标记低可信；仅联调用）
    - daily_cap_seconds：每学生每北京时间日 accepted 有效秒累计上限（默认 43200=12 小时）
    - position_freeze_window_seconds：playing=1 且位置推进 <1 秒持续该窗口即判冻结（默认 120 秒）
    """

    interaction_idle_seconds: float = 120.0
    max_speed: float = 2.0
    max_repeat_per_segment: int = 2
    gap_seconds: float = 30.0
    missing_field_policy: str = "conservative"
    daily_cap_seconds: float = 43200.0
    position_freeze_window_seconds: float = 120.0


DEFAULT_DECISION_PARAMS = DecisionParams()

_PARAM_RULES = {
    "interaction_idle_seconds": (float, lambda v: v >= 0),
    "max_speed": (float, lambda v: v > 0),
    "max_repeat_per_segment": (int, lambda v: v >= 1),
    "gap_seconds": (float, lambda v: v > 0),
    "daily_cap_seconds": (float, lambda v: v > 0),
    "position_freeze_window_seconds": (float, lambda v: v >= 0),
}
_MISSING_POLICIES = frozenset({"conservative", "lenient"})
_MISSING = object()


def _as_number(value: Any) -> float | None:
    """只接受有限实数，bool 不算数字。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value.strip())
        except (TypeError, ValueError):
            return None
    else:
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _hb_get(hb: Any, name: str, default: Any = _MISSING) -> Any:
    if isinstance(hb, _Mapping):
        return hb.get(name, default)
    return getattr(hb, name, default)


def _coerce_params(params: DecisionParams | _Mapping[str, Any] | None) -> DecisionParams:
    if params is None:
        return DEFAULT_DECISION_PARAMS
    if isinstance(params, DecisionParams):
        return params
    if isinstance(params, _Mapping):
        return DecisionParams(
            interaction_idle_seconds=float(params.get("interaction_idle_seconds", 120.0)),
            max_speed=float(params.get("max_speed", 2.0)),
            max_repeat_per_segment=int(params.get("max_repeat_per_segment", 2)),
            gap_seconds=float(params.get("gap_seconds", 30.0)),
            missing_field_policy=str(params.get("missing_field_policy", "conservative")),
            daily_cap_seconds=float(params.get("daily_cap_seconds", 43200.0)),
            position_freeze_window_seconds=float(params.get("position_freeze_window_seconds", 120.0)),
        )
    raise TypeError("params 必须是 DecisionParams / 映射 / None")


@_dataclass(frozen=True)
class SegmentDecision:
    """一个相邻心跳片段的判定明细。"""
    index: int                 # 片段序号（排序去重后）
    segment_key: str           # 重复观看计数键
    start_ts: float            # 区间起点（秒）
    end_ts: float              # 区间终点（秒）
    delta: float               # 区间时长（秒）
    counted: bool              # 是否计入有效秒数
    reasons: tuple[str, ...]   # 计/不计原因码，供审计手算
    low_confidence: bool       # 是否因缺字段低可信
    window_id: str             # 该片段归属窗口


@_dataclass(frozen=True)
class EffectiveDurationResult:
    """evaluate_effective_seconds 的返回值。"""
    effective_seconds: float                    # 有效秒数（计入选段 delta 之和）
    segments: tuple[SegmentDecision, ...]       # 逐段明细
    low_confidence: bool                        # 是否存在低可信片段
    params: DecisionParams                       # 本次使用的参数（回溯用）
    rule_version: str = SC33_RULE_VERSION


def _normalize_hb(hb: Any, seq: int) -> dict[str, Any]:
    """把一条心跳事实归一成内部结构，记录缺失字段。容忍 dict 与对象。"""
    missing: list[str] = []

    ts = None
    ts_source = ""
    for key in ("timestamp", "ts", "server_epoch", "client_timestamp"):
        value = _as_number(_hb_get(hb, key))
        if value is not None:
            ts, ts_source = value, key
            break
    if ts is None:
        missing.append("timestamp")

    foreground_raw = _hb_get(hb, "foreground", _MISSING)
    playing_raw = _hb_get(hb, "playing", _MISSING)
    answer_raw = _hb_get(hb, "answer_input", _hb_get(hb, "has_input", _MISSING))
    interaction_ok_raw = _hb_get(hb, "interaction_ok", _MISSING)
    last_interaction_raw = _as_number(_hb_get(hb, "last_interaction_at", _MISSING))
    speed_raw = _as_number(_hb_get(hb, "speed", _hb_get(hb, "playback_rate", _MISSING)))

    if foreground_raw is _MISSING:
        missing.append("foreground")
    if playing_raw is _MISSING and answer_raw is _MISSING:
        missing.append("playing/answer_input")
    if interaction_ok_raw is _MISSING or interaction_ok_raw is None:
        if last_interaction_raw is None:
            missing.append("interaction")
    if speed_raw is None:
        missing.append("speed")

    position = _as_number(_hb_get(hb, "position_seconds", _MISSING))
    seek_raw = _hb_get(hb, "seek", False)
    seek = seek_raw is True or str(seek_raw).lower() in ("1", "true", "yes")

    return {
        "seq": seq,
        "ts": ts,
        "ts_source": ts_source,
        "student_id": str(_hb_get(hb, "student_id", "") or ""),
        "window_id": str(_hb_get(hb, "window_id", "") or ""),
        "session_id": str(_hb_get(hb, "session_id", "") or ""),
        "supervision_mode": str(_hb_get(hb, "supervision_mode", "") or ""),
        "heartbeat_seq": _as_number(_hb_get(hb, "heartbeat_seq")),
        "foreground": bool(foreground_raw) if foreground_raw is not _MISSING else None,
        "playing": bool(playing_raw) if playing_raw is not _MISSING else None,
        "answer_input": bool(answer_raw) if answer_raw is not _MISSING else None,
        "interaction_ok": (
            bool(interaction_ok_raw)
            if interaction_ok_raw is not _MISSING and interaction_ok_raw is not None
            else None
        ),
        "last_interaction_at": last_interaction_raw,
        "speed": speed_raw,
        "video_key": str(_hb_get(hb, "video_key", "") or ""),
        "segment_id": str(_hb_get(hb, "segment_id", "") or ""),
        "watch_id": str(_hb_get(hb, "watch_id", "0") or "0"),  # 第几轮观看，用于重复计数
        "position": position,
        "seek": seek,
        "missing": tuple(missing),
    }


def _dedup_and_sort(hbs: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[tuple[int, str]]]:
    """幂等去重 + 双开去重，然后按时间戳升序稳定排序。

    - 幂等：同一 (session_id, heartbeat_seq) 只留第一条，其余 reason duplicate_seq；
    - 双开：同一学生同一时刻多窗口，只留 window_id 字典序最小的一条，
      其余 reason duplicate_window —— 时长不叠加。
    返回 (保留的心跳, [(被丢弃seq, reason), ...])。
    """
    dropped: list[tuple[int, str]] = []
    seen_seq: set[tuple[str, int]] = set()
    # 先按时间（缺失时间用 seq 兜底）分组处理双开
    for hb in hbs:
        hseq = hb["heartbeat_seq"]
        key = (hb["session_id"], int(hseq)) if hseq is not None else None
        if key is not None:
            if key in seen_seq:
                dropped.append((hb["seq"], "duplicate_seq"))
                continue
            seen_seq.add(key)
    survivors = [hb for hb in hbs if all(hb["seq"] != d[0] for d in dropped)]

    groups: dict[tuple[str, float], list[dict[str, Any]]] = {}
    for hb in survivors:
        ts = hb["ts"] if hb["ts"] is not None else float(hb["seq"])
        groups.setdefault((hb["student_id"], ts), []).append(hb)
    kept: list[dict[str, Any]] = []
    for (_sid, _ts), group in groups.items():
        if len(group) > 1:
            window_ids = {hb["window_id"] for hb in group}
            if len(window_ids) > 1:
                ordered = sorted(group, key=lambda h: (h["window_id"], h["seq"]))
                kept.append(ordered[0])
                for hb in ordered[1:]:
                    dropped.append((hb["seq"], "duplicate_window"))
                continue
        kept.extend(group)
    kept.sort(key=lambda h: (h["ts"] if h["ts"] is not None else float(h["seq"]), h["seq"]))
    return kept, dropped


def _segment_key(hb: dict[str, Any]) -> str:
    if hb["segment_id"]:
        return f"{hb['video_key']}#{hb['segment_id']}"
    if hb["position"] is not None:
        return f"{hb['video_key']}@{int(hb['position'])}"
    return hb["video_key"] or f"seq:{hb['seq']}"


def _instant_ok(hb: dict[str, Any], params: DecisionParams) -> tuple[bool, list[str], bool]:
    """单个心跳的瞬时有效条件。返回 (是否通过, 原因码, 是否低可信)。

    四个条件任一不满足即 hard_fail。字段缺失时：
    - conservative：按“不满足”处理并标低可信（宁可少计，不误记有效时长）；
    - lenient：按“满足”处理但仍标低可信（仅联调用）。
    """
    reasons: list[str] = []
    low = False
    hard_fail = False
    conservative = params.missing_field_policy == "conservative"

    # C1 前台
    if hb["foreground"] is None:
        low = True
        reasons.append("missing:foreground")
        if conservative:
            reasons.append("background")
            hard_fail = True
    elif not hb["foreground"]:
        reasons.append("background")
        hard_fail = True

    # C2 视频在播放 OR 作答页有输入
    playing = hb["playing"]
    answer = hb["answer_input"]
    if playing is None and answer is None:
        low = True
        reasons.append("missing:playing/answer_input")
        if conservative:
            reasons.append("inactive")
            hard_fail = True
    elif not (bool(playing) or bool(answer)):
        reasons.append("inactive")
        hard_fail = True

    # C3 最近交互窗口
    if hb["interaction_ok"] is not None:
        interaction_ok = bool(hb["interaction_ok"])
    elif hb["last_interaction_at"] is not None and hb["ts"] is not None:
        age = hb["ts"] - hb["last_interaction_at"]
        interaction_ok = 0 <= age <= params.interaction_idle_seconds
    else:
        low = True
        reasons.append("missing:interaction")
        interaction_ok = not conservative
        if conservative:
            hard_fail = True
    if not interaction_ok:
        reasons.append("idle")
        hard_fail = True

    # C4 倍速
    if hb["speed"] is None:
        low = True
        reasons.append("missing:speed")
        speed_ok = not conservative
        if conservative:
            hard_fail = True
    else:
        speed_ok = hb["speed"] <= params.max_speed
    if not speed_ok:
        reasons.append("fast_playback")
        hard_fail = True

    return not hard_fail, reasons, low


def _decide_interval(prev, cur, p, state, index):
    """判定单个相邻心跳区间（全量 evaluate 与增量落库共用同一逻辑）。

    state 为可变判定状态 dict：counted_watches（已计入的
    (segment_key, watch_id) 集合）、freeze_anchor（冻结锚点）、
    daily_totals（单日累计）。本函数按 evaluate 原顺序更新 state，
    返回 (SegmentDecision, low_confidence)。
    """
    state_counted_watches = state["counted_watches"]
    state_freeze_anchor = state["freeze_anchor"]
    state_daily_totals = state["daily_totals"]
    t0 = prev["ts"] if prev["ts"] is not None else float(prev["seq"])
    t1 = cur["ts"] if cur["ts"] is not None else float(cur["seq"])
    delta = t1 - t0
    key = _segment_key(cur)
    reasons: list[str] = []
    low = bool(cur["missing"]) or bool(prev["missing"])
    counted = True

    # 规则 4：空档 / 时间倒流
    if delta <= 0:
        counted = False
        reasons.append("non_positive_delta")
    elif delta > p.gap_seconds:
        counted = False
        reasons.append("heartbeat_gap")

    # 规则 2：拖动跳过（显式标记或位置倒退）
    if cur["seek"]:
        counted = False
        reasons.append("seek")
    if prev["position"] is not None and cur["position"] is not None and cur["position"] < prev["position"]:
        counted = False
        reasons.append("seek_backward")

    # 规则 3：同一片段重复观看上限（按观看轮次计，同一轮内连续心跳只算一次）
    watch_key = (key, cur["watch_id"])
    if counted:
        rounds_for_key = {wid for (k, wid) in state_counted_watches if k == key}
        if cur["watch_id"] not in rounds_for_key and len(rounds_for_key) >= p.max_repeat_per_segment:
            counted = False
            reasons.append("repeat_limit")

    # 规则 1：瞬时有效条件（区间两端都要满足，保守）
    passed_prev, prev_reasons, prev_low = _instant_ok(prev, p)
    passed_cur, cur_reasons, cur_low = _instant_ok(cur, p)
    low = low or prev_low or cur_low
    _decisive = ("background", "inactive", "idle", "fast_playback")
    for _label, _passed, _rlist in (
        ("prev", passed_prev, prev_reasons), ("cur", passed_cur, cur_reasons)
    ):
        # 否决项与缺字段项都写进明细，便于审计手算；缺字段未必否决（lenient）。
        for _r in _rlist:
            if _r in _decisive or _r.startswith("missing:"):
                reasons.append(f"{_label}:{_r}")
        if not _passed:
            counted = False

    # 规则 7：位置冻结 —— playing=1、位置在冻结窗口内推进 <1 秒的段不计。
    # 位置缺失（None）不适用本条；低监管会话（position 被归零）不适用本条，改走单日上限。
    _low_sup = cur.get("supervision_mode") == "official_page_low" or prev.get("supervision_mode") == "official_page_low"
    if counted and cur.get("playing") is True and not _low_sup and prev["position"] is not None and cur["position"] is not None:
        _fkey = (cur["student_id"], cur["session_id"], cur["video_key"])
        _advance = float(cur["position"]) - float(prev["position"])
        if _advance >= 1.0 or cur["seek"]:
            state_freeze_anchor[_fkey] = {"ts": t1, "pos": float(cur["position"])}
        else:
            _anchor = state_freeze_anchor.get(_fkey)
            if _anchor is None:
                state_freeze_anchor[_fkey] = {"ts": t0, "pos": float(prev["position"])}
                _anchor = state_freeze_anchor[_fkey]
            if t1 - float(_anchor["ts"]) >= p.position_freeze_window_seconds:
                counted = False
                reasons.append("position_frozen")

    # 规则 8：单日上限 —— 每学生每北京时间日 accepted 累计超上限的段不计。
    if counted:
        _dkey = (cur["student_id"], _beijing_date(t1))
        if state_daily_totals.get(_dkey, 0.0) + delta > p.daily_cap_seconds:
            counted = False
            reasons.append("daily_cap")
        else:
            state_daily_totals[_dkey] = state_daily_totals.get(_dkey, 0.0) + delta

    if counted:
        state_counted_watches.add(watch_key)
        reasons.append("accepted")
    if not reasons:
        reasons.append("not_counted")

    segment = SegmentDecision(
        index=index,
        segment_key=key,
        start_ts=t0,
        end_ts=t1,
        delta=round(delta, 6),
        counted=counted,
        reasons=tuple(dict.fromkeys(reasons)),
        low_confidence=low,
        window_id=cur["window_id"],
    )
    return segment, low


def evaluate_effective_seconds(
    heartbeats: Any,
    *,
    params: DecisionParams | _Mapping[str, Any] | None = None,
) -> EffectiveDurationResult:
    """SC-33 有效秒数判定（纯函数）。

    heartbeats：心跳事实的可迭代序列，每条为 dict 或对象，可含字段：
      timestamp/ts/server_epoch/client_timestamp（还原用时间，秒）、foreground、
      playing、answer_input/has_input、interaction_ok、last_interaction_at、
      speed/playback_rate、position_seconds、seek、video_key、segment_id、
      student_id、window_id、session_id、heartbeat_seq。
    缺失字段按 missing_field_policy 处理并标记 low_confidence，不报错、不丢弃。

    返回有效秒数 + 逐段明细 + 是否低可信 + 本次参数。
    """
    p = _coerce_params(params)
    raw = list(heartbeats) if heartbeats is not None else []
    normalized = [_normalize_hb(hb, seq) for seq, hb in enumerate(raw)]
    kept, dropped = _dedup_and_sort(normalized)

    segments: list[SegmentDecision] = []
    # 重复观看按「(片段key, 观看轮次watch_id)」去重：同一轮内连续心跳属同一次观看，
    # 只计一次；重看时客户端/调用方递增 watch_id，达到 max_repeat_per_segment 轮后不计。
    counted_watches: set[tuple[str, str]] = set()
    total = 0.0
    any_low = False
    # prof-batch2 第 2 项：位置冻结 + 单日上限（只影响新判定，历史数据不重算）。
    # 冻结锚点按 (学生, 会话, video_key) 跟踪：位置推进 >=1 秒或 seek 即复位锚点。
    _freeze_anchor: dict[tuple[str, str, str], dict[str, float]] = {}
    # 单日累计按 (学生, 北京时间日) 计，段归属取段终点所在日。
    _daily_totals: dict[tuple[str, str], float] = {}

    state = {
        "counted_watches": counted_watches,
        "freeze_anchor": _freeze_anchor,
        "daily_totals": _daily_totals,
    }
    for i, (prev, cur) in enumerate(zip(kept, kept[1:])):
        segment, low = _decide_interval(prev, cur, p, state, i)
        if segment.counted:
            total += segment.end_ts - segment.start_ts
        any_low = any_low or low
        segments.append(segment)

    for seq, reason in dropped:
        segments.append(SegmentDecision(
            index=seq, segment_key=f"dropped:{seq}", start_ts=0.0, end_ts=0.0,
            delta=0.0, counted=False, reasons=(reason,), low_confidence=False, window_id="",
        ))

    return EffectiveDurationResult(
        effective_seconds=round(total, 6),
        segments=tuple(segments),
        low_confidence=any_low,
        params=p,
    )


# ---------------------------------------------------------------------------
# Lane B 增量判定 checkpoint（2026-12-14）
# ---------------------------------------------------------------------------
# 状态存 learning_sessions.sc33_inc_state（JSON）：
#   counted_watches: [[segment_key, watch_id], ...] 已计入的观看轮次
#   freeze_anchor_ts: 位置冻结锚点时间（None = 尚无锚点）
#   daily_date / daily_total: 当前北京时间日已计入秒数（单日上限用）
# 旧会话（checkpoint 为空）首次心跳从历史心跳推导：counted_watches 与
# 单日累计按已落库的 accepted/effective_delta 精确汇总（旧全量重算的
# 写回值）；冻结锚点从最近区间回溯——正常播放时上一区间位置推进 >=1 秒
# 即锚点重置，回溯通常 1-2 行，冻结时回溯约一个冻结窗口，都有界。
# 推导只在写事务内做一次，之后每跳 O(1)。


def _beijing_day_range(date_text: str) -> tuple[float, float]:
    from datetime import timedelta as _td

    tz = timezone(_td(hours=8))
    start = datetime.strptime(date_text, "%Y-%m-%d").replace(tzinfo=tz)
    return start.timestamp(), (start + _td(days=1)).timestamp()


def _derive_daily_total(conn, session_id: str, date_text: str) -> float:
    start, end = _beijing_day_range(date_text)
    row = conn.execute(
        """
        SELECT COALESCE(SUM(effective_delta), 0) FROM learning_heartbeats
        WHERE session_id = ? AND accepted = 1
          AND server_epoch >= ? AND server_epoch < ?
        """,
        (session_id, start, end),
    ).fetchone()
    return float(row[0] or 0.0)


def _derive_counted_watches(conn, session_id: str) -> set[tuple[str, str]]:
    # segment_key 口径与 _segment_key 一致（落库 facts 无 video_key）：
    # 有 segment_id -> "#<segment_id>"，否则 "@<int(position)>"。
    watches: set[tuple[str, str]] = set()
    for seg, pos_int, watch in conn.execute(
        """
        SELECT DISTINCT sc33_segment_id,
               CAST(position_seconds AS INTEGER), sc33_watch_id
        FROM learning_heartbeats
        WHERE session_id = ? AND accepted = 1
        """,
        (session_id,),
    ):
        seg_text = str(seg or "")
        key = f"#{seg_text}" if seg_text else f"@{int(pos_int or 0)}"
        watches.add((key, str(watch or "0")))
    return watches


def _derive_freeze_anchor(conn, session_id: str, *, now_epoch: float, params) -> float | None:
    """从历史区间回溯冻结锚点时间；无锚点返回 None。

    锚点只会被「判定到冻结规则时位置推进 >=1 秒」的区间重置为该区间
    终点，或在首个此类区间推进 <1 秒时设为其起点。回溯按区间倒序找
    最近一次重置；找不到重置但已有推进 <1 秒的合格区间起点早于
    now-冻结窗口时，该起点作锚点与真实锚点判定等价（都已过窗口，
    且锚点在下次重置前不再移动）。
    """
    threshold = now_epoch - float(params.position_freeze_window_seconds)
    earliest_eligible_start: float | None = None
    cursor_epoch: float | None = None
    cursor_seq: int | None = None
    prev_row = None  # 倒序遍历中上一行是当前区间的终点行
    while True:
        if cursor_epoch is None:
            rows = conn.execute(
                """
                SELECT server_epoch, heartbeat_seq, position_seconds, foreground,
                       playing, sc33_interaction_ok, sc33_speed, sc33_seek,
                       supervision_mode
                FROM learning_heartbeats WHERE session_id = ?
                ORDER BY server_epoch DESC, heartbeat_seq DESC LIMIT 256
                """,
                (session_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT server_epoch, heartbeat_seq, position_seconds, foreground,
                       playing, sc33_interaction_ok, sc33_speed, sc33_seek,
                       supervision_mode
                FROM learning_heartbeats
                WHERE session_id = ?
                  AND (server_epoch, heartbeat_seq) < (?, ?)
                ORDER BY server_epoch DESC, heartbeat_seq DESC LIMIT 256
                """,
                (session_id, cursor_epoch, cursor_seq),
            ).fetchall()
        if not rows:
            break
        for row in rows:
            if prev_row is not None:
                cur, prev = prev_row, row
                t0 = float(prev["server_epoch"])
                t1 = float(cur["server_epoch"])
                delta = t1 - t0
                advance = float(cur["position_seconds"] or 0) - float(
                    prev["position_seconds"] or 0
                )
                eligible = (
                    0 < delta <= float(params.gap_seconds)
                    and bool(cur["playing"]) and bool(prev["playing"])
                    and bool(cur["foreground"]) and bool(prev["foreground"])
                    and not bool(cur["sc33_seek"])
                    and advance >= 0
                    and str(cur["supervision_mode"] or "") != "official_page_low"
                    and str(prev["supervision_mode"] or "") != "official_page_low"
                    and cur["sc33_interaction_ok"] != 0
                    and prev["sc33_interaction_ok"] != 0
                    and not (
                        cur["sc33_speed"] is not None
                        and float(cur["sc33_speed"]) > float(params.max_speed)
                    )
                    and not (
                        prev["sc33_speed"] is not None
                        and float(prev["sc33_speed"]) > float(params.max_speed)
                    )
                )
                if eligible:
                    if advance >= 1.0:
                        return t1
                    earliest_eligible_start = t0
                    if t0 <= threshold:
                        return t0
            prev_row = row
        if len(rows) < 256:
            break
        cursor_epoch = float(rows[-1]["server_epoch"])
        cursor_seq = int(rows[-1]["heartbeat_seq"])
    return earliest_eligible_start


def _load_inc_state(conn, row, *, student_id: str, session_id: str,
                    now_epoch: float, params) -> dict[str, Any]:
    cur_date = _beijing_date(now_epoch)
    counted_watches: set[tuple[str, str]] | None = None
    freeze_anchor_ts: float | None = None
    daily_total: float | None = None
    raw = ""
    try:
        raw = str(row["sc33_inc_state"] or "")
    except (IndexError, KeyError):
        raw = ""
    if raw:
        try:
            data = _json.loads(raw)
            if isinstance(data, dict) and data.get("v") == 1:
                counted_watches = {
                    (str(k), str(w)) for k, w in data.get("counted_watches", [])
                }
                anchor_value = data.get("freeze_anchor_ts")
                freeze_anchor_ts = (
                    None if anchor_value is None else float(anchor_value)
                )
                if str(data.get("daily_date") or "") == cur_date:
                    daily_total = float(data.get("daily_total") or 0.0)
        except (ValueError, TypeError):
            counted_watches = None
            freeze_anchor_ts = None
            daily_total = None
    if counted_watches is None:
        counted_watches = _derive_counted_watches(conn, session_id)
        freeze_anchor_ts = _derive_freeze_anchor(
            conn, session_id, now_epoch=now_epoch, params=params
        )
    if daily_total is None:
        # 跨北京时间零点（或时钟倒流换日）时按新日已落库 accepted 重汇总，
        # 不假设为 0，避免把当天已计入的秒数漏掉。
        daily_total = _derive_daily_total(conn, session_id, cur_date)
    freeze_anchor: dict[tuple[str, str, str], dict[str, float]] = {}
    if freeze_anchor_ts is not None:
        freeze_anchor[(student_id, session_id, "")] = {
            "ts": freeze_anchor_ts, "pos": 0.0,
        }
    return {
        "counted_watches": counted_watches,
        "freeze_anchor": freeze_anchor,
        "daily_totals": {(student_id, cur_date): daily_total},
    }


def _dump_inc_state(state, *, student_id: str, session_id: str, cur_date: str) -> str:
    anchor = state["freeze_anchor"].get((student_id, session_id, ""))
    payload = {
        "v": 1,
        "counted_watches": sorted(
            [list(pair) for pair in state["counted_watches"]]
        ),
        "freeze_anchor_ts": None if anchor is None else float(anchor["ts"]),
        "daily_date": cur_date,
        "daily_total": float(
            state["daily_totals"].get((student_id, cur_date), 0.0)
        ),
    }
    return _json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


# ---------------------------------------------------------------------------
# 参数后台可配 + 审计（读写落盘，非纯函数；由后台/H3 调用）
# ---------------------------------------------------------------------------

PARAM_FIELD_NAMES = tuple(_PARAM_RULES) + ("missing_field_policy",)


def _validate_param_updates(updates: _Mapping[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    for name, value in updates.items():
        if name not in PARAM_FIELD_NAMES:
            raise ValueError(f"未知参数: {name}")
        if name == "missing_field_policy":
            policy = str(value)
            if policy not in _MISSING_POLICIES:
                raise ValueError(f"missing_field_policy 只能是 conservative/lenient")
            clean[name] = policy
            continue
        caster, valid = _PARAM_RULES[name]
        if isinstance(value, bool):
            raise ValueError(f"{name} 不接受布尔值")
        try:
            number = caster(value)
        except (TypeError, ValueError):
            raise ValueError(f"{name} 必须是数字")
        if not valid(number):
            raise ValueError(f"{name} 取值不合法: {value}")
        clean[name] = number
    return clean


def load_decision_params(config_path: str | Path) -> DecisionParams:
    """读取配置；文件不存在或字段不全时用默认值。不写文件。"""
    path = Path(config_path)
    if not path.is_file():
        return DEFAULT_DECISION_PARAMS
    try:
        data = _json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return DEFAULT_DECISION_PARAMS
    if not isinstance(data, _Mapping):
        return DEFAULT_DECISION_PARAMS
    raw = data.get("params", data)
    if not isinstance(raw, _Mapping):
        return DEFAULT_DECISION_PARAMS
    try:
        clean = _validate_param_updates(raw)
    except ValueError:
        return DEFAULT_DECISION_PARAMS
    return _replace(DEFAULT_DECISION_PARAMS, **clean)


def effective_params(db_path: str | Path, *, heartbeat_gap_threshold: float | None = None) -> DecisionParams:
    """SC-33 #2：落库链路读取后台配置；无配置文件时回默认值。

    默认配置与数据库同目录，dashboard 的 `sc33_params` 端点也使用这一路径。
    `heartbeat_gap_threshold` 是调用方显式覆盖值；只有显式传入时优先，
    否则后台配置生效。配置损坏/越界由 `load_decision_params` 收敛为默认，
    绝不让学生心跳失败。
    """
    explicit = None if heartbeat_gap_threshold is None else float(heartbeat_gap_threshold)
    params = load_decision_params(
        os.environ.get("SC33_DECISION_PARAMS_PATH", "")
        or Path(db_path).parent / "timer_decision_config.json"
    )
    if explicit is not None and explicit != DEFAULT_HEARTBEAT_GAP_THRESHOLD:
        params = _replace(params, gap_seconds=float(explicit))
    return params


def update_decision_params(
    config_path: str | Path,
    updates: _Mapping[str, Any],
    *,
    actor: str,
    reason: str = "",
    now: float | None = None,
) -> DecisionParams:
    """校验并更新参数，写配置与审计日志（谁/何时/从什么值改成什么值）。"""
    path = Path(config_path)
    clean = _validate_param_updates(updates)
    before = load_decision_params(path)
    after = _replace(before, **clean)
    path.parent.mkdir(parents=True, exist_ok=True)

    payload = {"params": {name: getattr(after, name) for name in PARAM_FIELD_NAMES}}
    path.write_text(_json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    record = {
        "rule_version": SC33_RULE_VERSION,
        "changed_at": iso_now(now),
        "actor": str(actor or "").strip(),
        "reason": str(reason or "").strip(),
        "changes": {
            name: {"from": getattr(before, name), "to": getattr(after, name)}
            for name in clean
        },
    }
    audit_path = path.with_suffix(".audit.jsonl")
    with audit_path.open("a", encoding="utf-8") as fh:
        fh.write(_json.dumps(record, ensure_ascii=False) + "\n")
    return after
