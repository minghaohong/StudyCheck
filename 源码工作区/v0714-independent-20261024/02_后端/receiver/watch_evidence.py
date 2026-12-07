# -*- coding: utf-8 -*-
"""摄像头监测（0.15.0 C 轨）服务端逻辑：接收、存储、留存、门禁输入。

只依赖标准库。receiver（``receiver_server_current.py``）与 Django
（``dashboard/watch_review.py``）都按文件路径装载本模块，不互相 import。

隐私底线（写进代码，不只写进文档）：
- 只在学生看视频时拍照，照片绝不进 git、不进评审库；
- 照片只存服务端独立目录，数据库只存索引行；
- 功能总开关默认关；开关关时拒收一切照片；
- 学生未同意时拒收；照片仅教师/管理员可见，查看记审计日志；
- 留存 90 天自动清除（有争议被标记保留的除外）；
- 照片是弱证据（拍到的可能是照片、另一个人或摆拍），只能作辅助复核，
  不能当作“看了”的铁证。

数据归属：
- 配置（开关/节奏/留存）：``watch_monitor_config.json``，与评审库同目录，
  与 SC-33 的 ``timer_decision_config.json`` 同一套存放口径；
- 同意记录 + 证据索引 + 会话监测状态：``watch_evidence.db``，同目录；
- 照片文件：``<同目录>/watch_evidence/<学生>/<会话>/<日期>/``。
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

CONFIG_FILENAME = "watch_monitor_config.json"
DB_FILENAME = "watch_evidence.db"
EVIDENCE_DIRNAME = "watch_evidence"

# 拍照节奏与留存的默认值（铭浩 2026-12-07 点头采用计划推荐值）。
CAPTURE_INTERVAL_SECONDS = 600          # 每 10 分钟一张
CAPTURE_WARNING_SECONDS = 3             # 拍照前 3 秒界面提示
ABSENCE_GRACE_SECONDS = 120             # 连续 2 分钟无面孔才提醒
PRESENCE_CHECK_INTERVAL_SECONDS = 30    # 每 30 秒做一次在场检测
RETENTION_DAYS_DEFAULT = 90
CAPTURE_WIDTH = 640                     # 客户端下采样到 640px 宽再传
CAPTURE_JPEG_QUALITY = 70
MAX_JPEG_BYTES = 512 * 1024             # 服务端拒收上限（约 100KB 的单张留足余量）
CONSENT_TEXT_VERSION = "2026-12-07-v1"

# 会话监测状态（客户端上报 / 服务端判定，门禁联动的输入）。
MONITORING_STATES = (
    "ok",                  # 同意 + 摄像头可用 + 在场，观看时长可计入门禁
    "no_consent",          # 未同意（或已撤回）
    "camera_unavailable",  # 无摄像头 / 权限被拒 / 取像失败
    "monitoring_off",      # 功能开关关（此时门禁不走本规则，见 counted_watch_seconds）
    "exempt",              # 教师豁免（后台对单个学生关监测）
    "absent",              # 连续 2 分钟无面孔（人不在屏幕前）
)
# 偏严规则：开关开着时，以下状态的观看时长不计入门禁。
NON_COUNTED_STATES = ("no_consent", "camera_unavailable", "absent")

_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


class WatchEvidenceError(Exception):
    """业务拒收：code 对应返回给客户端的 error_code。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _safe_segment(value: str, *, fallback: str = "unknown") -> str:
    """把学生/会话标识变成安全的目录名；不合规的用 sha256 前缀代替，绝不拼原值。"""
    text = str(value or "").strip()
    if _SAFE_ID.fullmatch(text):
        return text
    if not text:
        return fallback
    return "id-" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _iso_now(now: float | None = None) -> str:
    return datetime.fromtimestamp(time.time() if now is None else float(now), tz=timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# 配置（开关）：默认关
# ---------------------------------------------------------------------------

def default_config() -> dict[str, Any]:
    return {
        "enabled": False,
        "per_course": {},
        "capture_interval_seconds": CAPTURE_INTERVAL_SECONDS,
        "capture_warning_seconds": CAPTURE_WARNING_SECONDS,
        "absence_grace_seconds": ABSENCE_GRACE_SECONDS,
        "retention_days": RETENTION_DAYS_DEFAULT,
    }


def config_path(data_dir: str | Path) -> Path:
    return Path(data_dir) / CONFIG_FILENAME


def db_path(data_dir: str | Path) -> Path:
    return Path(data_dir) / DB_FILENAME


def evidence_base_dir(data_dir: str | Path) -> Path:
    return Path(data_dir) / EVIDENCE_DIRNAME


def load_config(data_dir: str | Path) -> dict[str, Any]:
    """读配置；文件不存在/损坏时收敛为默认（关），绝不因配置问题默认开启。"""
    path = config_path(data_dir)
    cfg = default_config()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return cfg
    if not isinstance(raw, dict):
        return cfg
    for key in ("enabled",):
        if isinstance(raw.get(key), bool):
            cfg[key] = raw[key]
    per_course = raw.get("per_course")
    if isinstance(per_course, dict):
        cfg["per_course"] = {str(k): bool(v) for k, v in per_course.items()}
    for key in ("capture_interval_seconds", "capture_warning_seconds",
                "absence_grace_seconds", "retention_days"):
        try:
            value = int(raw.get(key))
        except (TypeError, ValueError):
            continue
        if value > 0:
            cfg[key] = value
    return cfg


def is_monitoring_enabled(config: Mapping[str, Any], course_key: str | None = None) -> bool:
    """总开关关 → 全关；按课程开关关 → 该课程关。缺省（未配置课程）按总开关。"""
    if not bool(config.get("enabled", False)):
        return False
    per_course = config.get("per_course") or {}
    if course_key and course_key in per_course:
        return bool(per_course[course_key])
    return True


_CONFIG_INT_BOUNDS = {
    "capture_interval_seconds": (60, 3600),
    "capture_warning_seconds": (0, 30),
    "absence_grace_seconds": (30, 600),
    "retention_days": (7, 365),
}


def _validate_config_updates(updates: Mapping[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    for key, value in dict(updates).items():
        if key == "enabled":
            if not isinstance(value, bool):
                raise ValueError("enabled 必须是 true/false")
            clean[key] = value
        elif key == "per_course":
            if not isinstance(value, dict):
                raise ValueError("per_course 必须是对象")
            clean[key] = {str(k): bool(v) for k, v in value.items()}
        elif key in _CONFIG_INT_BOUNDS:
            try:
                number = int(value)
            except (TypeError, ValueError):
                raise ValueError(f"{key} 必须是整数") from None
            low, high = _CONFIG_INT_BOUNDS[key]
            if not low <= number <= high:
                raise ValueError(f"{key} 必须在 {low}~{high} 之间")
            clean[key] = number
        else:
            raise ValueError(f"不支持的配置项：{key}")
    return clean


def save_config(data_dir: str | Path, updates: Mapping[str, Any], *,
                actor: str, reason: str = "", now: float | None = None) -> dict[str, Any]:
    """校验并写配置 + 审计（谁/何时/从什么值改成什么值）。非法先抛，不写文件。"""
    clean = _validate_config_updates(updates)
    path = config_path(data_dir)
    before = load_config(data_dir)
    after = {**before, **clean}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(after, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    record = {
        "changed_at": _iso_now(now),
        "actor": str(actor or "").strip(),
        "reason": str(reason or "").strip(),
        "changes": {name: {"from": before.get(name), "to": after.get(name)} for name in clean},
    }
    with path.with_suffix(".audit.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return after


def last_audit_record(data_dir: str | Path) -> dict[str, Any] | None:
    try:
        lines = [line for line in config_path(data_dir).with_suffix(".audit.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    except OSError:
        return None
    if not lines:
        return None
    try:
        record = json.loads(lines[-1])
    except ValueError:
        return {"raw": lines[-1]}
    return record if isinstance(record, dict) else {"raw": lines[-1]}


# ---------------------------------------------------------------------------
# 同意记录 + 证据索引 + 会话监测状态（watch_evidence.db）
# ---------------------------------------------------------------------------

def _connect(db: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    return conn


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS watch_consent (
            student_id TEXT PRIMARY KEY,
            granted INTEGER NOT NULL DEFAULT 0,
            granted_at TEXT,
            revoked_at TEXT,
            text_version TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS watch_evidence (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id TEXT NOT NULL,
            session_id TEXT NOT NULL,
            video_key TEXT NOT NULL DEFAULT '',
            captured_at TEXT NOT NULL,
            position_seconds REAL NOT NULL DEFAULT 0,
            file_path TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            face_present INTEGER NOT NULL DEFAULT 0,
            retained INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_watch_evidence_student ON watch_evidence(student_id, captured_at)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_watch_evidence_session ON watch_evidence(session_id, captured_at)"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS watch_session_state (
            session_id TEXT PRIMARY KEY,
            student_id TEXT NOT NULL,
            monitoring_state TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        )
        """
    )


def record_consent(db: str | Path, student_id: str, granted: bool, *,
                   text_version: str = CONSENT_TEXT_VERSION,
                   now: float | None = None) -> dict[str, Any]:
    student_id = str(student_id or "").strip()
    if not student_id:
        raise WatchEvidenceError("INVALID_PAYLOAD", "student_id 必填")
    stamp = _iso_now(now)
    with _connect(db) as conn:
        ensure_schema(conn)
        conn.execute(
            """
            INSERT INTO watch_consent (student_id, granted, granted_at, revoked_at, text_version)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(student_id) DO UPDATE SET
                granted = excluded.granted,
                granted_at = CASE WHEN excluded.granted = 1 THEN excluded.granted_at ELSE watch_consent.granted_at END,
                revoked_at = CASE WHEN excluded.granted = 0 THEN excluded.revoked_at ELSE NULL END,
                text_version = excluded.text_version
            """,
            (student_id, 1 if granted else 0, stamp if granted else None,
             stamp if not granted else None, str(text_version or "")),
        )
        conn.commit()
    return get_consent(db, student_id)


def get_consent(db: str | Path, student_id: str) -> dict[str, Any]:
    student_id = str(student_id or "").strip()
    if not student_id:
        return {"granted": False, "student_id": ""}
    path = Path(db)
    if not path.is_file():
        return {"granted": False, "student_id": student_id}
    with _connect(db) as conn:
        ensure_schema(conn)
        row = conn.execute(
            "SELECT granted, granted_at, revoked_at, text_version FROM watch_consent WHERE student_id = ?",
            (student_id,),
        ).fetchone()
    if row is None:
        return {"granted": False, "student_id": student_id}
    return {
        "granted": bool(row["granted"]),
        "granted_at": row["granted_at"] or "",
        "revoked_at": row["revoked_at"] or "",
        "text_version": row["text_version"] or "",
        "student_id": student_id,
    }


def record_session_state(db: str | Path, session_id: str, student_id: str,
                         state: str, detail: str = "", *,
                         now: float | None = None) -> None:
    if state not in MONITORING_STATES:
        raise WatchEvidenceError("INVALID_PAYLOAD", f"不支持的监测状态：{state}")
    with _connect(db) as conn:
        ensure_schema(conn)
        conn.execute(
            """
            INSERT INTO watch_session_state (session_id, student_id, monitoring_state, detail, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(session_id) DO UPDATE SET
                student_id = excluded.student_id,
                monitoring_state = excluded.monitoring_state,
                detail = excluded.detail,
                updated_at = excluded.updated_at
            """,
            (str(session_id), str(student_id), state, str(detail or ""), _iso_now(now)),
        )
        conn.commit()


def get_session_state(db: str | Path, session_id: str) -> dict[str, Any] | None:
    path = Path(db)
    if not path.is_file():
        return None
    with _connect(db) as conn:
        ensure_schema(conn)
        row = conn.execute(
            "SELECT session_id, student_id, monitoring_state, detail, updated_at"
            " FROM watch_session_state WHERE session_id = ?",
            (str(session_id),),
        ).fetchone()
    if row is None:
        return None
    return dict(row)


def session_owner(learning_db: str | Path, session_id: str) -> str | None:
    """学习会话的归属学生；会话不存在返回 None。只读，不建表。"""
    return _session_owner(learning_db, session_id)


def _session_owner(learning_db: str | Path, session_id: str) -> str | None:
    path = Path(learning_db)
    if not path.is_file():
        return None
    with sqlite3.connect(str(path)) as conn:
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                "SELECT student_id FROM learning_sessions WHERE session_id = ?", (str(session_id),)
            ).fetchone()
        except sqlite3.Error:
            return None
    return str(row["student_id"]) if row is not None else None


def store_evidence(*, data_dir: str | Path, student_id: str, session_id: str,
                   video_key: str = "", captured_at: str = "",
                   position_seconds: float = 0.0, jpeg_bytes: bytes = b"",
                   face_present: bool = False,
                   course_key: str | None = None,
                   now: float | None = None) -> dict[str, Any]:
    """收一张照片：开关、同意、会话归属三道校验全过才落盘；否则拒收、不写文件。"""
    data_dir = Path(data_dir)
    student_id = str(student_id or "").strip()
    session_id = str(session_id or "").strip()
    if not student_id or not session_id:
        raise WatchEvidenceError("INVALID_PAYLOAD", "student_id 与 session_id 必填")
    if not jpeg_bytes:
        raise WatchEvidenceError("INVALID_PAYLOAD", "照片内容为空")
    if len(jpeg_bytes) > MAX_JPEG_BYTES:
        raise WatchEvidenceError("PAYLOAD_TOO_LARGE", f"照片超过 {MAX_JPEG_BYTES} 字节上限")
    if jpeg_bytes[:2] != b"\xff\xd8":
        raise WatchEvidenceError("INVALID_PAYLOAD", "照片必须是 JPEG")
    config = load_config(data_dir)
    if not is_monitoring_enabled(config, course_key):
        raise WatchEvidenceError("MONITORING_DISABLED", "摄像头监测未开启")
    if not get_consent(db_path(data_dir), student_id).get("granted"):
        raise WatchEvidenceError("NO_CONSENT", "学生未同意摄像头监测")
    learning_db = data_dir / "learning_sessions.db"
    owner = _session_owner(learning_db, session_id)
    if owner is None:
        raise WatchEvidenceError("SESSION_NOT_FOUND", "学习会话不存在")
    if owner != student_id:
        raise WatchEvidenceError("FORBIDDEN", "会话不属于该学生")

    stamp = _iso_now(now)
    captured = str(captured_at or "").strip() or stamp
    try:
        day = datetime.fromisoformat(captured.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        day = datetime.fromtimestamp(time.time() if now is None else float(now), tz=timezone.utc).date().isoformat()
    digest = hashlib.sha256(jpeg_bytes).hexdigest()
    # 同一秒内同一内容也可能连拍两张：文件名加随机后缀，绝不互相覆盖；
    # 删一张时另一张的文件不受影响。
    import uuid as _uuid
    filename = (f"{datetime.fromisoformat(stamp.replace('Z', '+00:00')).strftime('%H%M%S')}"
                f"_{digest[:12]}_{_uuid.uuid4().hex[:8]}.jpg")
    rel = Path(_safe_segment(student_id)) / _safe_segment(session_id) / day / filename
    target = evidence_base_dir(data_dir) / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(jpeg_bytes)

    with _connect(db_path(data_dir)) as conn:
        ensure_schema(conn)
        cur = conn.execute(
            """
            INSERT INTO watch_evidence
                (student_id, session_id, video_key, captured_at, position_seconds,
                 file_path, sha256, face_present, retained, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (student_id, session_id, str(video_key or ""), captured,
             float(position_seconds or 0), str(rel), digest,
             1 if face_present else 0, stamp),
        )
        conn.commit()
        evidence_id = cur.lastrowid
    return {
        "id": evidence_id, "student_id": student_id, "session_id": session_id,
        "video_key": str(video_key or ""), "captured_at": captured,
        "position_seconds": float(position_seconds or 0),
        "file_path": str(rel), "sha256": digest,
        "face_present": bool(face_present),
    }


def list_evidence(db: str | Path, *, student_id: str | None = None,
                  session_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    """复核页读索引：只返回索引行，不读照片文件本身。"""
    path = Path(db)
    if not path.is_file():
        return []
    query = ("SELECT id, student_id, session_id, video_key, captured_at, position_seconds,"
             " file_path, sha256, face_present, retained, created_at FROM watch_evidence")
    clauses, params = [], []
    if student_id:
        clauses.append("student_id = ?")
        params.append(str(student_id))
    if session_id:
        clauses.append("session_id = ?")
        params.append(str(session_id))
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY captured_at DESC, id DESC LIMIT ?"
    params.append(max(1, min(int(limit), 1000)))
    with _connect(db) as conn:
        ensure_schema(conn)
        rows = conn.execute(query, params).fetchall()
    return [dict(row) for row in rows]


def get_evidence(db: str | Path, evidence_id: int) -> dict[str, Any] | None:
    path = Path(db)
    if not path.is_file():
        return None
    with _connect(db) as conn:
        ensure_schema(conn)
        row = conn.execute(
            "SELECT id, student_id, session_id, video_key, captured_at, position_seconds,"
            " file_path, sha256, face_present, retained, created_at FROM watch_evidence WHERE id = ?",
            (int(evidence_id),),
        ).fetchone()
    return dict(row) if row is not None else None


def mark_retained(db: str | Path, evidence_id: int, retained: bool) -> bool:
    """老师标记“保留”：有争议的照片不随 90 天清理删掉，延长至争议解决。"""
    with _connect(db) as conn:
        ensure_schema(conn)
        cur = conn.execute(
            "UPDATE watch_evidence SET retained = ? WHERE id = ?",
            (1 if retained else 0, int(evidence_id)),
        )
        conn.commit()
        return cur.rowcount > 0


def purge_expired(*, data_dir: str | Path, retention_days: int | None = None,
                  now: float | None = None) -> dict[str, int]:
    """删过期照片（文件 + 索引行）：自拍摄日起 retention_days；retained=1 的跳过。"""
    data_dir = Path(data_dir)
    days = RETENTION_DAYS_DEFAULT if retention_days is None else int(retention_days)
    if days <= 0:
        raise ValueError("retention_days 必须大于 0")
    moment = time.time() if now is None else float(now)
    cutoff = datetime.fromtimestamp(moment - days * 86400, tz=timezone.utc)
    db = db_path(data_dir)
    if not db.is_file():
        return {"deleted_files": 0, "deleted_rows": 0, "kept_retained": 0}
    with _connect(db) as conn:
        ensure_schema(conn)
        rows = conn.execute(
            "SELECT id, file_path, captured_at, retained FROM watch_evidence"
        ).fetchall()
        deleted_files = deleted_rows = kept = 0
        for row in rows:
            try:
                captured = datetime.fromisoformat(str(row["captured_at"]).replace("Z", "+00:00"))
            except ValueError:
                continue
            if captured.tzinfo is None:
                captured = captured.replace(tzinfo=timezone.utc)
            if captured >= cutoff:
                continue
            if int(row["retained"] or 0):
                kept += 1
                continue
            target = evidence_base_dir(data_dir) / str(row["file_path"])
            try:
                target.unlink(missing_ok=True)
                deleted_files += 1
            except OSError:
                pass
            conn.execute("DELETE FROM watch_evidence WHERE id = ?", (row["id"],))
            deleted_rows += 1
        conn.commit()
    return {"deleted_files": deleted_files, "deleted_rows": deleted_rows, "kept_retained": kept}


# ---------------------------------------------------------------------------
# C4 门禁联动输入（A 轨第 1 项提交时长门禁调用本函数，不要重复实现门禁本身）
# ---------------------------------------------------------------------------

def _is_exempt(django_db: str | Path | None, student_id: str) -> bool:
    """教师豁免通道：Django 库 dashboard_watchexemption 有 active 行即豁免。
    库不存在 / 表不存在 → 不豁免（不静默放行）。"""
    if not django_db:
        return False
    path = Path(django_db)
    if not path.is_file():
        return False
    try:
        with sqlite3.connect(str(path)) as conn:
            row = conn.execute(
                "SELECT 1 FROM dashboard_watchexemption"
                " WHERE student_id = ? AND active = 1 LIMIT 1",
                (str(student_id),),
            ).fetchone()
    except sqlite3.Error:
        return False
    return row is not None


def counted_watch_seconds(*, data_dir: str | Path, session_id: str, student_id: str,
                          django_db: str | Path | None = None) -> dict[str, Any]:
    """门禁输入：该会话有多少 accepted 有效观看秒数可计入门禁。

    - 开关关 → 全部计入（老行为，老客户端不受影响）；
    - 开关开 + 豁免 → 全部计入；
    - 开关开 + 会话状态 ok → 全部计入；
    - 开关开 + 无同意 / 无摄像头 / 从未上报状态（老客户端）→ 计 0（偏严档，
      不是放行：时长不够就不能提交）；
    - total 始终是服务端 accepted 的有效秒数本身，不改写、不重算。
    """
    data_dir = Path(data_dir)
    student_id = str(student_id or "").strip()
    session_id = str(session_id or "").strip()
    total = 0.0
    learning_db = data_dir / "learning_sessions.db"
    if learning_db.is_file():
        try:
            with sqlite3.connect(str(learning_db)) as conn:
                row = conn.execute(
                    "SELECT effective_seconds FROM learning_sessions WHERE session_id = ?",
                    (session_id,),
                ).fetchone()
            if row is not None:
                total = float(row[0] or 0)
        except sqlite3.Error:
            total = 0.0
    config = load_config(data_dir)
    if not is_monitoring_enabled(config):
        return {"counted_seconds": total, "total_accepted_seconds": total,
                "monitoring_state": "monitoring_off", "reason": "监测未开启，按原有心跳规则计入"}
    if _is_exempt(django_db, student_id):
        return {"counted_seconds": total, "total_accepted_seconds": total,
                "monitoring_state": "exempt", "reason": "教师已豁免该学生"}
    state = get_session_state(db_path(data_dir), session_id)
    name = str((state or {}).get("monitoring_state") or "")
    if name == "ok":
        return {"counted_seconds": total, "total_accepted_seconds": total,
                "monitoring_state": "ok", "reason": ""}
    if name in NON_COUNTED_STATES:
        reason = {"no_consent": "学生未同意摄像头监测，该时段观看时长不计入门禁",
                  "camera_unavailable": "摄像头不可用，该时段观看时长不计入门禁",
                  "absent": "人不在屏幕前，该时段观看时长不计入门禁"}[name]
        return {"counted_seconds": 0.0, "total_accepted_seconds": total,
                "monitoring_state": name, "reason": reason}
    # 从未上报监测状态：老客户端（不上报）或新客户端尚未开始监测。
    return {"counted_seconds": 0.0, "total_accepted_seconds": total,
            "monitoring_state": "unknown",
            "reason": "监测开启后未收到该会话的监测状态（老客户端不上报），观看时长不计入门禁"}
