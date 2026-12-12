from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import json
import sqlite3
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

_receiver_dir = str(Path(__file__).resolve().parent)
if _receiver_dir not in sys.path:
    sys.path.insert(0, _receiver_dir)

from student_profile_store import (MAX_REQUEST_BYTES, ProfileSyncError, bind_profile, init_profile_tables, save_snapshot, save_answer_windows, save_avatar)

_web_dir = str(Path(__file__).resolve().parent.parent / "homework_web")
if _web_dir not in sys.path:
    sys.path.insert(0, _web_dir)
from dashboard import resubmit_store

# ==== v0.6.0 学生流程（诊断 / 追踪 / 绝对答题窗口） begin ====
try:
    import student_flow as _student_flow
except Exception:  # pragma: no cover - 模块缺失时新接口返回 503，旧链路不受影响
    _student_flow = None

# ==== v0.7.1 学生端复盘中心（错题本 / 薄弱点 / 学习日历 / 成绩趋势） begin ====
try:
    import review_hub as _review_hub
except Exception:  # pragma: no cover - 复盘中心缺失时只影响这四条只读接口
    _review_hub = None
# ==== v0.7.1 学生端复盘中心 end ====
# ==== v0.6.0 学生流程 end ====

# ==== doubao authoritative_timer begin ====
import sys as _timer_sys

_timer_receiver_dir = str(Path(__file__).resolve().parent)
if _timer_receiver_dir not in _timer_sys.path:
    _timer_sys.path.insert(0, _timer_receiver_dir)
try:
    import timer_store as _timer_store
except Exception:  # pragma: no cover - timer_store 缺失时静默降级，不影响既有链路
    _timer_store = None

# ==== prof-20261208 SC-36 begin ====
try:
    import review_rules as _review_rules
except Exception:  # pragma: no cover - 缺失时复核规则不启用，旧链路不受影响
    _review_rules = None
# ==== prof-20261208 SC-36 end ====
# ==== doubao authoritative_timer end ====

# ==== 0.15.0 摄像头监测（C 轨） begin ====
try:
    import watch_evidence as _watch_evidence
except Exception:  # pragma: no cover - 模块缺失时监测接口返回 503，旧链路不受影响
    _watch_evidence = None
# ==== 0.15.0 摄像头监测（C 轨） end ====


SUPPORTED_SCHEMA_VERSION = "1.0"
ALLOWED_STATUS_VALUES = {"passed", "failed", "warning", "error", "needs_manual_review"}
PUBLIC_CLIENT_KEY = "studycheck-public-v086"


def require_teacher_confirmation(payload: Any) -> Any:
    """Preserve the AI proposal, but never let a client declare a final grade."""
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        return payload
    safe = dict(payload)
    safe_results = []
    for result in payload["results"]:
        if not isinstance(result, dict):
            safe_results.append(result)
            continue
        item = dict(result)
        extra = item.get("extra")
        extra = dict(extra) if isinstance(extra, dict) else {}
        extra["ai_initial_status"] = str(item.get("status") or "")
        extra["ai_initial_score"] = item.get("score")
        extra["teacher_confirmation_required"] = True
        item["extra"] = extra
        item["status"] = "needs_manual_review"
        safe_results.append(item)
    safe["results"] = safe_results
    return safe
ALLOWED_ISSUE_LEVELS = {"info", "warning", "error", "critical"}
LOCAL_TZ = timezone(timedelta(hours=8))
ATTACHMENT_CONTENT_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}
MAX_ATTACHMENT_COUNT = 20
MAX_ATTACHMENT_SIZE_BYTES = 20 * 1024 * 1024
MAX_ATTACHMENTS_TOTAL_BYTES = 80 * 1024 * 1024
MAX_REQUEST_BODY_BYTES = 110 * 1024 * 1024

# S4/A8：客户端最低版本（教授建议）。低于它只提示升级，不拦截、不丢心跳。
MIN_CLIENT_VERSION = "0.12.1"


def client_version_upgrade_hint(version: str) -> dict[str, Any]:
    """S4/A8：最低版本校验（只提示、不拦截）。

    低于 0.12.1 的客户端（0.12.0 的心跳基本是坏的）在心跳响应里收到
    upgrade_required=true + 最低版本；老客户端忽略未知字段，不断连、
    不丢心跳。版本号解析失败时当作未知，不提示（不误伤）。
    """
    current = str(version or "").strip().lstrip("vV")
    if not current:
        return {"min_client_version": MIN_CLIENT_VERSION, "upgrade_required": False}
    try:
        parts = tuple(int(p) for p in current.split("."))
        minimum = tuple(int(p) for p in MIN_CLIENT_VERSION.split("."))
    except ValueError:
        return {"min_client_version": MIN_CLIENT_VERSION, "upgrade_required": False}
    if parts < minimum:
        return {
            "min_client_version": MIN_CLIENT_VERSION,
            "upgrade_required": True,
            "upgrade_message": "当前客户端版本 %s 低于最低版本 %s，请升级后继续学习（旧版本心跳可能被拒，学习时长记不全）。" % (current, MIN_CLIENT_VERSION),
        }
    return {"min_client_version": MIN_CLIENT_VERSION, "upgrade_required": False}


@dataclass(frozen=True)
class ReceiverConfig:
    host: str
    port: int
    database_path: Path
    api_token: str
    admin_token: str
    auto_close_after_final: bool
    auto_close_time: str
    auto_close_check_interval_seconds: int
    # S4/I05：空闲会话自动 finished 的开关与参数（默认开，30 分钟，15 分钟一轮）。
    idle_close_enabled: bool = True
    idle_close_minutes: float = 30.0
    idle_close_interval_seconds: int = 900
    submission_files_dir: Path | None = None
    teacher_feedback_db_path: Path | None = None
    # ==== doubao authoritative_timer begin ====
    heartbeat_gap_threshold_seconds: float = 15.0
    clock_skew_tolerance_seconds: float = 120.0
    # ==== doubao authoritative_timer end ====
    # Previously released desktop clients may retain an older seed token when
    # they are upgraded in place.  Keep a bounded, explicit compatibility list
    # during the migration window instead of weakening authentication.
    api_tokens: tuple[str, ...] = ()


class PayloadValidationError(ValueError):
    pass


class AssignmentClosedError(PayloadValidationError):
    pass


class AssignmentPolicyError(PayloadValidationError):
    def __init__(self, error_code: str, message: str):
        super().__init__(message)
        self.error_code = error_code


class SubmissionConflictError(PayloadValidationError):
    """The same submission ID must never overwrite different content."""


class WatchTimeInsufficientError(PayloadValidationError):
    """提交时长门禁（prof-batch2 第 1 项）：有效观看未达该集要求时长。

    携带与 student_flow.diagnose() 同形的 blocker，调用方直接返回给客户端。
    """

    def __init__(self, blocker: dict[str, Any]):
        super().__init__(str(blocker.get("detail") or "watch_time_insufficient"))
        self.blocker = blocker


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_date() -> date:
    return datetime.now(LOCAL_TZ).date()


def load_config(path: Path) -> ReceiverConfig:
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    configured_api_tokens = raw.get("api_tokens")
    if not isinstance(configured_api_tokens, list):
        configured_api_tokens = []
    api_tokens = tuple(
        dict.fromkeys(
            str(token).strip()
            for token in [raw.get("api_token", ""), *configured_api_tokens]
            if str(token or "").strip()
        )
    )
    database_path = Path(str(raw.get("database_path", "../data/review_results.db")))
    if not database_path.is_absolute():
        database_path = (path.parent / database_path).resolve()
    submission_files_dir = Path(str(raw.get("submission_files_dir") or database_path.parent / "submission_files"))
    if not submission_files_dir.is_absolute():
        submission_files_dir = (path.parent / submission_files_dir).resolve()
    feedback_value = str(raw.get("teacher_feedback_db_path") or "").strip()
    teacher_feedback_db_path = Path(feedback_value) if feedback_value else None
    if teacher_feedback_db_path is not None and not teacher_feedback_db_path.is_absolute():
        teacher_feedback_db_path = (path.parent / teacher_feedback_db_path).resolve()
    return ReceiverConfig(
        host=str(raw.get("host", "127.0.0.1")),
        port=int(raw.get("port", 8790)),
        database_path=database_path,
        api_token=str(raw.get("api_token", "")),
        admin_token=str(raw.get("admin_token") or raw.get("api_token") or ""),
        auto_close_after_final=raw.get("auto_close_after_final") is not False,
        auto_close_time=str(raw.get("auto_close_time") or "10:00"),
        auto_close_check_interval_seconds=max(60, int(raw.get("auto_close_check_interval_seconds") or 300)),
        idle_close_enabled=raw.get("idle_close_enabled") is not False,
        idle_close_minutes=float(raw.get("idle_close_minutes") or 30.0),
        idle_close_interval_seconds=max(60, int(raw.get("idle_close_interval_seconds") or 900)),
        submission_files_dir=submission_files_dir,
        teacher_feedback_db_path=teacher_feedback_db_path,
        # ==== doubao authoritative_timer begin ====
        heartbeat_gap_threshold_seconds=float(raw.get("heartbeat_gap_threshold_seconds", 15.0)),
        clock_skew_tolerance_seconds=float(raw.get("clock_skew_tolerance_seconds", 120.0)),
        # ==== doubao authoritative_timer end ====
        api_tokens=api_tokens,
    )


def _create_review_results_table(conn: sqlite3.Connection, table_name: str = "review_results") -> None:
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {table_name} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            upload_id TEXT NOT NULL,
            source TEXT NOT NULL,
            schema_version TEXT NOT NULL,
            batch_id TEXT NOT NULL,
            class_name TEXT NOT NULL DEFAULT '',
            school_name TEXT NOT NULL DEFAULT '',
            assignment_name TEXT NOT NULL,
            assignment_id TEXT,
            assignment_key TEXT NOT NULL DEFAULT '',
            learning_day_key TEXT NOT NULL DEFAULT '',
            learning_day_label TEXT NOT NULL DEFAULT '',
            learning_day_index INTEGER NOT NULL DEFAULT 0,
            learning_total_days INTEGER NOT NULL DEFAULT 0,
            is_final_learning_day INTEGER NOT NULL DEFAULT 0,
            checked_at TEXT NOT NULL,
            task_start_date TEXT,
            task_end_date TEXT,
            source_ip TEXT,
            student_id TEXT NOT NULL,
            student_name TEXT NOT NULL,
            score REAL,
            max_score REAL NOT NULL,
            status TEXT NOT NULL,
            summary TEXT,
            issues_json TEXT NOT NULL,
            extra_json TEXT NOT NULL,
            raw_result_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            reminded_at TEXT,
            reminder_batch_id TEXT,
            reported_at TEXT,
            report_batch_id TEXT,
            grade_pending_reason TEXT NOT NULL DEFAULT '',
            UNIQUE(school_name, assignment_key, learning_day_key, student_name)
        )
        """
    )


def _unique_index_columns(conn: sqlite3.Connection, index_name: str) -> list[str]:
    return [str(row[2]) for row in conn.execute(f"PRAGMA index_info({index_name})").fetchall()]


def _drop_legacy_batch_student_unique(conn: sqlite3.Connection) -> None:
    """Remove the old UNIQUE(batch_id, student_id) constraint from existing databases."""
    indexes = conn.execute("PRAGMA index_list(review_results)").fetchall()
    legacy_indexes = []
    for row in indexes:
        index_name = str(row[1])
        is_unique = int(row[2]) == 1
        origin = str(row[3]) if len(row) > 3 else ""
        if is_unique and _unique_index_columns(conn, index_name) == ["batch_id", "student_id"]:
            legacy_indexes.append((index_name, origin))

    if not legacy_indexes:
        return

    for index_name, origin in legacy_indexes:
        if not index_name.startswith("sqlite_autoindex") and origin == "c":
            conn.execute(f"DROP INDEX IF EXISTS {index_name}")
            return

    migrated_table = "review_results_migrated"
    conn.execute(f"DROP TABLE IF EXISTS {migrated_table}")
    _create_review_results_table(conn, migrated_table)
    conn.execute(
        f"""
        INSERT INTO {migrated_table} (
            id, upload_id, source, schema_version, batch_id, class_name, school_name, assignment_name,
            assignment_id, assignment_key, learning_day_key, learning_day_label,
            learning_day_index, learning_total_days, is_final_learning_day,
            checked_at, task_start_date, task_end_date, source_ip, student_id, student_name, score, max_score, status,
            summary, issues_json, extra_json, raw_result_json, created_at, updated_at,
            reminded_at, reminder_batch_id, reported_at, report_batch_id
        )
        SELECT
            id, upload_id, source, schema_version, batch_id, class_name, school_name, assignment_name,
            assignment_id, assignment_key, learning_day_key, learning_day_label,
            learning_day_index, learning_total_days, is_final_learning_day,
            checked_at, task_start_date, task_end_date, source_ip, student_id, student_name, score, max_score, status,
            summary, issues_json, extra_json, raw_result_json, created_at, updated_at,
            reminded_at, reminder_batch_id, reported_at, report_batch_id
        FROM review_results
        WHERE id IN (
            SELECT MAX(id)
            FROM review_results
            GROUP BY school_name, assignment_key, learning_day_key, student_name
        )
        ORDER BY id
        """
    )
    conn.execute("DROP TABLE review_results")
    conn.execute(f"ALTER TABLE {migrated_table} RENAME TO review_results")


def init_db(database_path: Path) -> None:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(database_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS review_uploads (
                upload_id TEXT PRIMARY KEY,
                source TEXT NOT NULL,
                schema_version TEXT NOT NULL,
                batch_id TEXT NOT NULL,
                class_name TEXT NOT NULL DEFAULT '',
                school_name TEXT NOT NULL DEFAULT '',
                assignment_name TEXT NOT NULL,
                assignment_id TEXT,
                assignment_key TEXT NOT NULL DEFAULT '',
                learning_day_key TEXT NOT NULL DEFAULT '',
                learning_day_label TEXT NOT NULL DEFAULT '',
                learning_day_index INTEGER NOT NULL DEFAULT 0,
                learning_total_days INTEGER NOT NULL DEFAULT 0,
                is_final_learning_day INTEGER NOT NULL DEFAULT 0,
                checked_at TEXT NOT NULL,
                task_start_date TEXT,
                task_end_date TEXT,
                source_ip TEXT,
                payload_json TEXT NOT NULL,
                accepted_count INTEGER NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        _create_review_results_table(conn)
        # prof-batch2 附 A：评审历史表。重提交先把旧版评审行追加进来再更新当前行，
        # 当前行仍指向最新版；日报快照不再是唯一还原证据。
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS review_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                review_result_id INTEGER,
                school_name TEXT NOT NULL DEFAULT '',
                assignment_key TEXT NOT NULL DEFAULT '',
                learning_day_key TEXT NOT NULL DEFAULT '',
                student_name TEXT NOT NULL DEFAULT '',
                student_id TEXT NOT NULL DEFAULT '',
                checked_at TEXT NOT NULL DEFAULT '',
                score REAL,
                max_score REAL,
                content_sha256 TEXT NOT NULL DEFAULT '',
                version INTEGER NOT NULL DEFAULT 0,
                upload_id TEXT NOT NULL DEFAULT '',
                archived_at TEXT NOT NULL,
                changed_by TEXT NOT NULL DEFAULT '',
                change_reason TEXT NOT NULL DEFAULT ''
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_review_history_student_day
            ON review_history(school_name, assignment_key, learning_day_key, student_name, version)
            """
        )
        # S4/A7：改分记录的操作人/原因列。老库在启动时补列（与
        # grade_pending_reason 同款做法），新库建表即带这两列。
        _history_columns = {row[1] for row in conn.execute("PRAGMA table_info(review_history)").fetchall()}
        if "changed_by" not in _history_columns:
            conn.execute("ALTER TABLE review_history ADD COLUMN changed_by TEXT NOT NULL DEFAULT ''")
        if "change_reason" not in _history_columns:
            conn.execute("ALTER TABLE review_history ADD COLUMN change_reason TEXT NOT NULL DEFAULT ''")
        # prof-batch2 第 4 项：老库 score 列是 NOT NULL 时重建为可空（NULL=待复核，
        # 不是 0 分），数据原样搬过去；grade_pending_reason 列缺失时补上。
        _result_columns = {row[1]: row for row in conn.execute("PRAGMA table_info(review_results)").fetchall()}
        if "grade_pending_reason" not in _result_columns:
            conn.execute("ALTER TABLE review_results ADD COLUMN grade_pending_reason TEXT NOT NULL DEFAULT ''")
            _result_columns = {row[1]: row for row in conn.execute("PRAGMA table_info(review_results)").fetchall()}
        if _result_columns.get("score", (None, None, None, 0))[3] == 1:
            _create_review_results_table(conn, "review_results_nullable")
            conn.execute(
                """
                INSERT INTO review_results_nullable (
                    id, upload_id, source, schema_version, batch_id, class_name, school_name, assignment_name,
                    assignment_id, assignment_key, learning_day_key, learning_day_label,
                    learning_day_index, learning_total_days, is_final_learning_day,
                    checked_at, task_start_date, task_end_date, source_ip, student_id, student_name, score, max_score, status,
                    summary, issues_json, extra_json, raw_result_json, created_at, updated_at,
                    reminded_at, reminder_batch_id, reported_at, report_batch_id, grade_pending_reason
                )
                SELECT
                    id, COALESCE(upload_id, ''), COALESCE(source, ''), COALESCE(schema_version, ''),
                    COALESCE(batch_id, ''), COALESCE(class_name, ''), COALESCE(school_name, ''),
                    COALESCE(assignment_name, ''), assignment_id, COALESCE(assignment_key, ''),
                    COALESCE(learning_day_key, ''), COALESCE(learning_day_label, ''),
                    COALESCE(learning_day_index, 0), COALESCE(learning_total_days, 0),
                    COALESCE(is_final_learning_day, 0),
                    COALESCE(checked_at, ''), task_start_date, task_end_date, source_ip,
                    COALESCE(student_id, ''), COALESCE(student_name, ''), score,
                    COALESCE(max_score, 0), COALESCE(status, ''), COALESCE(summary, ''),
                    COALESCE(issues_json, '[]'), COALESCE(extra_json, '{}'), COALESCE(raw_result_json, '{}'),
                    COALESCE(created_at, ''), COALESCE(updated_at, ''),
                    reminded_at, reminder_batch_id, reported_at, report_batch_id, ''
                FROM review_results
                """
            )
            conn.execute("DROP TABLE review_results")
            conn.execute("ALTER TABLE review_results_nullable RENAME TO review_results")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS review_attachments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                review_result_id INTEGER NOT NULL,
                upload_id TEXT NOT NULL,
                original_name TEXT NOT NULL,
                stored_name TEXT NOT NULL,
                content_type TEXT NOT NULL,
                size_bytes INTEGER NOT NULL,
                sha256 TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(review_result_id) REFERENCES review_results(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_review_attachments_result
            ON review_attachments(review_result_id)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                submission_id TEXT NOT NULL UNIQUE,
                school_name TEXT NOT NULL DEFAULT '',
                assignment_key TEXT NOT NULL DEFAULT '',
                learning_day_key TEXT NOT NULL DEFAULT '',
                student_id TEXT NOT NULL,
                student_name TEXT NOT NULL,
                content_sha256 TEXT NOT NULL DEFAULT '',
                version INTEGER NOT NULL DEFAULT 1,
                parent_submission_id TEXT,
                status TEXT NOT NULL DEFAULT 'received',
                upload_id TEXT NOT NULL,
                review_result_id INTEGER,
                received_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                client_version TEXT NOT NULL DEFAULT ''
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_submissions_student_assignment
            ON submissions(school_name, assignment_key, student_id, version)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_submissions_upload
            ON submissions(upload_id)
            """
        )
        _sub_columns = {row[1] for row in conn.execute("PRAGMA table_info(submissions)").fetchall()}
        if "client_version" not in _sub_columns:
            conn.execute("ALTER TABLE submissions ADD COLUMN client_version TEXT NOT NULL DEFAULT ''")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS assignment_state (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                school_name TEXT NOT NULL,
                assignment_key TEXT NOT NULL,
                assignment_name TEXT NOT NULL,
                assignment_id TEXT,
                status TEXT NOT NULL,
                closed_at TEXT,
                closed_by TEXT,
                deleted_upload_count INTEGER NOT NULL DEFAULT 0,
                deleted_result_count INTEGER NOT NULL DEFAULT 0,
                note TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(school_name, assignment_key)
            )
            """
        )
        for table_name in ("review_uploads", "review_results"):
            existing_columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()}
            if "school_name" not in existing_columns:
                conn.execute(f"ALTER TABLE {table_name} ADD COLUMN school_name TEXT NOT NULL DEFAULT ''")
            if "assignment_key" not in existing_columns:
                conn.execute(f"ALTER TABLE {table_name} ADD COLUMN assignment_key TEXT NOT NULL DEFAULT ''")
            if "learning_day_key" not in existing_columns:
                conn.execute(f"ALTER TABLE {table_name} ADD COLUMN learning_day_key TEXT NOT NULL DEFAULT ''")
            if "learning_day_label" not in existing_columns:
                conn.execute(f"ALTER TABLE {table_name} ADD COLUMN learning_day_label TEXT NOT NULL DEFAULT ''")
            if "learning_day_index" not in existing_columns:
                conn.execute(f"ALTER TABLE {table_name} ADD COLUMN learning_day_index INTEGER NOT NULL DEFAULT 0")
            if "learning_total_days" not in existing_columns:
                conn.execute(f"ALTER TABLE {table_name} ADD COLUMN learning_total_days INTEGER NOT NULL DEFAULT 0")
            if "is_final_learning_day" not in existing_columns:
                conn.execute(f"ALTER TABLE {table_name} ADD COLUMN is_final_learning_day INTEGER NOT NULL DEFAULT 0")
            if "source_ip" not in existing_columns:
                conn.execute(f"ALTER TABLE {table_name} ADD COLUMN source_ip TEXT")
            if "task_start_date" not in existing_columns:
                conn.execute(f"ALTER TABLE {table_name} ADD COLUMN task_start_date TEXT")
            if "task_end_date" not in existing_columns:
                conn.execute(f"ALTER TABLE {table_name} ADD COLUMN task_end_date TEXT")
        existing_result_columns = {row[1] for row in conn.execute("PRAGMA table_info(review_results)").fetchall()}
        if "reminded_at" not in existing_result_columns:
            conn.execute("ALTER TABLE review_results ADD COLUMN reminded_at TEXT")
        if "reminder_batch_id" not in existing_result_columns:
            conn.execute("ALTER TABLE review_results ADD COLUMN reminder_batch_id TEXT")
        if "reported_at" not in existing_result_columns:
            conn.execute("ALTER TABLE review_results ADD COLUMN reported_at TEXT")
        if "report_batch_id" not in existing_result_columns:
            conn.execute("ALTER TABLE review_results ADD COLUMN report_batch_id TEXT")
        _drop_legacy_batch_student_unique(conn)
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_review_results_assignment_day_student
            ON review_results(school_name, assignment_key, learning_day_key, student_name)
            """
        )
        conn.commit()


def require_string(payload: dict[str, Any], field: str, parent: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise PayloadValidationError(f"{parent}.{field} must be a non-empty string")
    return value.strip()


def _optional_required_seconds(batch: dict[str, Any]) -> float | None:
    """batch.watch_required_seconds / required_seconds：有则取数，无则 None（不拦）。"""
    for field in ("watch_required_seconds", "required_seconds"):
        value = batch.get(field)
        if value is None or value == "":
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise PayloadValidationError(f"batch.{field} must be a number")
        if number < 0:
            raise PayloadValidationError(f"batch.{field} must be >= 0")
        return number
    return None


def require_number(payload: dict[str, Any], field: str, parent: str) -> float:
    value = payload.get(field)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PayloadValidationError(f"{parent}.{field} must be a number")
    return float(value)


def optional_int(payload: dict[str, Any], field: str, parent: str) -> int:
    value = payload.get(field)
    if value in (None, ""):
        return 0
    if isinstance(value, bool):
        raise PayloadValidationError(f"{parent}.{field} must be an integer")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise PayloadValidationError(f"{parent}.{field} must be an integer") from exc


def assignment_key_from_values(assignment_id: str, assignment_name: str) -> str:
    return (assignment_id or assignment_name).strip()


def assignment_state(database_path: Path, school_name: str, assignment_key: str) -> dict[str, Any]:
    school_name = str(school_name or "").strip()
    assignment_key = str(assignment_key or "").strip()
    if not school_name or not assignment_key:
        return {"status": "open", "closed_at": "", "note": ""}
    with sqlite3.connect(database_path) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            """
            SELECT status, closed_at, note
            FROM assignment_state
            WHERE school_name = ? AND assignment_key = ?
            """,
            (school_name, assignment_key),
        ).fetchone()
    if not row:
        return {"status": "open", "closed_at": "", "note": ""}
    return {key: row[key] or "" for key in row.keys()}


def ensure_assignment_is_open(database_path: Path, school_name: str, assignment_key: str) -> None:
    state = assignment_state(database_path, school_name, assignment_key)
    if str(state.get("status") or "").strip().lower() == "closed":
        closed_at = str(state.get("closed_at") or "").strip()
        note = str(state.get("note") or "").strip()
        message = "assignment is closed and no longer accepts submissions"
        if closed_at:
            message += f"; closed_at={closed_at}"
        if note:
            message += f"; note={note}"
        raise AssignmentClosedError(message)


def ensure_published_assignment_accepts_submission(
    accounts_database_path: Path | None,
    school_name: str,
    assignment_key: str,
) -> None:
    """Enforce Django Assignment status/deadline without importing Django.

    Missing databases/tables and unmatched legacy assignments deliberately remain
    compatible. Once a task matches a managed Assignment, its server-side policy
    is authoritative and cannot be bypassed by an old desktop client.
    """
    if accounts_database_path is None or not Path(accounts_database_path).is_file():
        return
    school_name = str(school_name or "").strip()
    assignment_key = str(assignment_key or "").strip()
    if not school_name or not assignment_key:
        return
    try:
        uri = f"{Path(accounts_database_path).resolve().as_uri()}?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=1.0) as conn:
            conn.row_factory = sqlite3.Row
            table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='dashboard_assignment'"
            ).fetchone()
            if not table:
                return
            row = conn.execute(
                """SELECT assignment_id, title, status, opens_at, deadline_at
                   FROM dashboard_assignment
                   WHERE school_name = ? AND (assignment_id = ? OR title = ?)
                   ORDER BY CASE WHEN assignment_id = ? THEN 0 ELSE 1 END, id DESC
                   LIMIT 1""",
                (school_name, assignment_key, assignment_key, assignment_key),
            ).fetchone()
    except sqlite3.Error:
        # This policy source is optional for legacy installations. Existing local
        # assignment_state still remains enforced by ensure_assignment_is_open.
        return
    if row is None:
        return
    status = str(row["status"] or "").strip().lower()
    if status == "closed":
        raise AssignmentPolicyError("ASSIGNMENT_CLOSED", "作业已被教师关闭，云端不再接收提交。")
    if status != "published":
        raise AssignmentPolicyError("ASSIGNMENT_NOT_PUBLISHED", "作业尚未发布，暂不能提交。")

    def parse_db_time(value: Any) -> datetime | None:
        text = str(value or "").strip()
        if not text:
            return None
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)

    now = datetime.now(timezone.utc)
    opens_at = parse_db_time(row["opens_at"])
    deadline_at = parse_db_time(row["deadline_at"])
    if opens_at and now < opens_at:
        raise AssignmentPolicyError("ASSIGNMENT_NOT_OPEN", "作业尚未到开放时间，暂不能提交。")
    if deadline_at and now > deadline_at:
        raise AssignmentPolicyError("ASSIGNMENT_DEADLINE_PASSED", "作业已超过截止时间，云端不再接收提交。")


def user_message_for_closed_assignment(message: str) -> str:
    detail = str(message or "").strip()
    if detail:
        return f"作业已截止，云端不再接收本作业提交。{detail}"
    return "作业已截止，云端不再接收本作业提交。"


def close_assignment(
    database_path: Path,
    school_name: str,
    assignment_name: str,
    assignment_id: str = "",
    closed_by: str = "reporter",
    note: str = "",
    delete_results: bool = True,
) -> dict[str, Any]:
    school_name = str(school_name or "").strip()
    assignment_name = str(assignment_name or "").strip()
    assignment_id = str(assignment_id or "").strip()
    assignment_key = assignment_key_from_values(assignment_id, assignment_name)
    if not school_name:
        raise PayloadValidationError("school_name is required")
    if not assignment_key:
        raise PayloadValidationError("assignment_id or assignment_name is required")

    now = now_text()
    deleted_upload_count = 0
    deleted_result_count = 0
    with sqlite3.connect(database_path) as conn:
        if delete_results:
            deleted_result_count = conn.execute(
                """
                DELETE FROM review_results
                WHERE school_name = ? AND assignment_key = ?
                """,
                (school_name, assignment_key),
            ).rowcount
            deleted_upload_count = conn.execute(
                """
                DELETE FROM review_uploads
                WHERE school_name = ? AND assignment_key = ?
                """,
                (school_name, assignment_key),
            ).rowcount
        conn.execute(
            """
            INSERT INTO assignment_state (
                school_name, assignment_key, assignment_name, assignment_id, status,
                closed_at, closed_by, deleted_upload_count, deleted_result_count,
                note, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 'closed', ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(school_name, assignment_key) DO UPDATE SET
                assignment_name = excluded.assignment_name,
                assignment_id = excluded.assignment_id,
                status = 'closed',
                closed_at = excluded.closed_at,
                closed_by = excluded.closed_by,
                deleted_upload_count = assignment_state.deleted_upload_count + excluded.deleted_upload_count,
                deleted_result_count = assignment_state.deleted_result_count + excluded.deleted_result_count,
                note = excluded.note,
                updated_at = excluded.updated_at
            """,
            (
                school_name,
                assignment_key,
                assignment_name or assignment_key,
                assignment_id,
                now,
                closed_by,
                deleted_upload_count,
                deleted_result_count,
                note,
                now,
                now,
            ),
        )
        conn.commit()
    return {
        "school_name": school_name,
        "assignment_key": assignment_key,
        "assignment_name": assignment_name or assignment_key,
        "assignment_id": assignment_id,
        "status": "closed",
        "closed_at": now,
        "deleted_upload_count": deleted_upload_count,
        "deleted_result_count": deleted_result_count,
    }


def parse_hhmm(value: str) -> tuple[int, int]:
    raw = str(value or "").strip()
    try:
        hour_text, minute_text = raw.split(":", 1)
        hour = int(hour_text)
        minute = int(minute_text)
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour, minute
    except (TypeError, ValueError):
        pass
    return 10, 0


def date_from_text(value: str) -> date | None:
    raw = str(value or "").strip()
    if len(raw) < 10:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def task_end_close_due(task_end_date: date, now_local: datetime, close_hour: int, close_minute: int) -> bool:
    close_date = task_end_date + timedelta(days=1)
    if now_local.date() > close_date:
        return True
    if now_local.date() < close_date:
        return False
    return (now_local.hour, now_local.minute) >= (close_hour, close_minute)


def auto_close_due_assignments(database_path: Path, close_time: str) -> int:
    close_hour, close_minute = parse_hhmm(close_time)
    now_local = datetime.now(LOCAL_TZ)
    with sqlite3.connect(database_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT
                upload.school_name,
                upload.assignment_name,
                upload.assignment_id,
                upload.assignment_key,
                MAX(substr(upload.task_end_date, 1, 10)) AS task_end_date
            FROM review_uploads AS upload
            LEFT JOIN assignment_state AS state
              ON state.school_name = upload.school_name
             AND state.assignment_key = upload.assignment_key
             AND state.status = 'closed'
            WHERE upload.is_final_learning_day = 1
              AND TRIM(COALESCE(upload.task_end_date, '')) != ''
              AND TRIM(upload.school_name) != ''
              AND TRIM(upload.assignment_key) != ''
              AND state.id IS NULL
            GROUP BY upload.school_name, upload.assignment_key, upload.assignment_name, upload.assignment_id
            """
        ).fetchall()

    closed_count = 0
    for row in rows:
        end_date = date_from_text(str(row["task_end_date"] or ""))
        if not end_date or not task_end_close_due(end_date, now_local, close_hour, close_minute):
            continue
        close_assignment(
            database_path,
            school_name=str(row["school_name"] or ""),
            assignment_name=str(row["assignment_name"] or row["assignment_key"] or ""),
            assignment_id=str(row["assignment_id"] or ""),
            closed_by="receiver-auto-close",
            note=f"auto closed after task_end_date at {now_text()}",
            delete_results=False,
        )
        closed_count += 1
    return closed_count


def close_assignments_by_name(
    database_path: Path,
    school_name: str,
    assignment_name: str,
    closed_by: str = "reporter",
    note: str = "",
    delete_results: bool = True,
) -> list[dict[str, Any]]:
    school_name = str(school_name or "").strip()
    assignment_name = str(assignment_name or "").strip()
    if not school_name or not assignment_name:
        raise PayloadValidationError("school_name and assignment_name are required")
    with sqlite3.connect(database_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT assignment_key, assignment_name, assignment_id
            FROM review_results
            WHERE school_name = ? AND assignment_name = ?
            GROUP BY assignment_key, assignment_name, assignment_id
            """,
            (school_name, assignment_name),
        ).fetchall()
    if not rows:
        return [
            close_assignment(
                database_path,
                school_name=school_name,
                assignment_name=assignment_name,
                assignment_id="",
                closed_by=closed_by,
                note=note,
                delete_results=delete_results,
            )
        ]
    return [
        close_assignment(
            database_path,
            school_name=school_name,
            assignment_name=str(row["assignment_name"] or assignment_name),
            assignment_id=str(row["assignment_id"] or row["assignment_key"] or ""),
            closed_by=closed_by,
            note=note,
            delete_results=delete_results,
        )
        for row in rows
    ]


def run_auto_close_loop(config: ReceiverConfig) -> None:
    while True:
        try:
            closed_count = auto_close_due_assignments(config.database_path, config.auto_close_time)
            if closed_count:
                print(f"[{now_text()}] Auto-closed {closed_count} assignment(s) after final learning day.")
        except Exception as exc:
            print(f"[{now_text()}] Auto-close check failed: {exc}")
        time.sleep(config.auto_close_check_interval_seconds)


def run_idle_close_loop(config: ReceiverConfig) -> None:
    """S4/I05：定期把空闲超 idle_close_minutes 无心跳的 active 会话标 finished。

    只改 status，不删行、不动 effective_seconds；首轮会一次 finished
    数百个历史遗留会话（2026-12-10 干跑：653 个 active 里 644 个），
    这是预期行为（挂机判定规则定稿），不是误删。循环里任何异常只打印，
    不让接收端主进程退出；间隔可配，默认 15 分钟。
    """
    timer_db = Path(config.database_path).parent / "learning_sessions.db"
    while True:
        try:
            finished = _timer_store.close_idle_sessions(
                timer_db,
                idle_minutes=config.idle_close_minutes,
            )
            if finished:
                print(f"[{now_text()}] Idle-close finished {len(finished)} session(s).")
        except Exception as exc:
            print(f"[{now_text()}] Idle-close check failed: {exc}")
        time.sleep(config.idle_close_interval_seconds)


def validate_payload(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise PayloadValidationError("payload must be a JSON object")
    required = {"upload_id", "source", "schema_version", "batch", "results"}
    missing = sorted(required - set(payload))
    if missing:
        raise PayloadValidationError(f"missing top-level field(s): {', '.join(missing)}")

    upload_id = require_string(payload, "upload_id", "payload")
    source = require_string(payload, "source", "payload")
    schema_version = require_string(payload, "schema_version", "payload")
    if schema_version != SUPPORTED_SCHEMA_VERSION:
        raise PayloadValidationError(f"payload.schema_version must be {SUPPORTED_SCHEMA_VERSION}")

    batch = payload.get("batch")
    if not isinstance(batch, dict):
        raise PayloadValidationError("payload.batch must be an object")
    batch_required = {"batch_id", "assignment_name", "checked_at"}
    missing_batch = sorted(batch_required - set(batch))
    if missing_batch:
        raise PayloadValidationError(f"missing batch field(s): {', '.join(missing_batch)}")

    normalized_batch = {
        "batch_id": require_string(batch, "batch_id", "batch"),
        "class_name": str(batch.get("class_name") or "").strip(),
        "school_name": str(batch.get("school_name") or "").strip(),
        "assignment_name": require_string(batch, "assignment_name", "batch"),
        "assignment_id": str(batch.get("assignment_id") or "").strip(),
        "learning_day_key": str(batch.get("learning_day_key") or "").strip(),
        "learning_day_label": str(batch.get("learning_day_label") or "").strip(),
        "learning_day_index": optional_int(batch, "learning_day_index", "batch"),
        "learning_total_days": optional_int(batch, "learning_total_days", "batch"),
        "is_final_learning_day": 1 if batch.get("is_final_learning_day") is True else 0,
        "checked_at": require_string(batch, "checked_at", "batch"),
        "task_start_date": str(batch.get("task_start_date") or "").strip(),
        "task_end_date": str(batch.get("task_end_date") or "").strip(),
        # prof-batch2 第 1 项：该集要求时长（task_config 分集真实时长），老客户端可不传。
        "watch_required_seconds": _optional_required_seconds(batch),
    }
    normalized_batch["assignment_key"] = assignment_key_from_values(
        normalized_batch["assignment_id"],
        normalized_batch["assignment_name"],
    )

    results = payload.get("results")
    if not isinstance(results, list) or not results:
        raise PayloadValidationError("payload.results must contain at least one item")

    normalized_results: list[dict[str, Any]] = []
    seen_students: set[str] = set()
    for index, result in enumerate(results, start=1):
        if not isinstance(result, dict):
            raise PayloadValidationError(f"results[{index}] must be an object")
        result_required = {"student_id", "student_name", "score", "max_score", "status"}
        missing_result = sorted(result_required - set(result))
        if missing_result:
            raise PayloadValidationError(f"results[{index}] missing field(s): {', '.join(missing_result)}")

        student_id = require_string(result, "student_id", f"results[{index}]")
        if student_id in seen_students:
            raise PayloadValidationError(f"duplicate student_id in one upload: {student_id}")
        seen_students.add(student_id)

        status = require_string(result, "status", f"results[{index}]")
        if status not in ALLOWED_STATUS_VALUES:
            raise PayloadValidationError(f"results[{index}].status is invalid: {status}")

        issues = result.get("issues", [])
        if issues is None:
            issues = []
        if not isinstance(issues, list):
            raise PayloadValidationError(f"results[{index}].issues must be an array")
        for issue_index, issue in enumerate(issues, start=1):
            if not isinstance(issue, dict):
                raise PayloadValidationError(f"results[{index}].issues[{issue_index}] must be an object")
            require_string(issue, "type", f"results[{index}].issues[{issue_index}]")
            level = require_string(issue, "level", f"results[{index}].issues[{issue_index}]")
            if level not in ALLOWED_ISSUE_LEVELS:
                raise PayloadValidationError(f"results[{index}].issues[{issue_index}].level is invalid: {level}")
            require_string(issue, "message", f"results[{index}].issues[{issue_index}]")

        extra = result.get("extra", {})
        if extra is None:
            extra = {}
        if not isinstance(extra, dict):
            raise PayloadValidationError(f"results[{index}].extra must be an object")

        submission_id = str(extra.get("submission_id") or "").strip()
        content_sha256 = str(extra.get("content_sha256") or "").strip().casefold()
        if content_sha256 and (
            len(content_sha256) != 64
            or any(character not in "0123456789abcdef" for character in content_sha256)
        ):
            raise PayloadValidationError(f"results[{index}].extra.content_sha256 is invalid")
        parent_submission_id = str(extra.get("parent_submission_id") or "").strip()
        requested_version = extra.get("submission_version")
        if requested_version in (None, ""):
            requested_version = 0
        elif isinstance(requested_version, bool) or not isinstance(requested_version, int):
            raise PayloadValidationError(f"results[{index}].extra.submission_version must be an integer")
        elif requested_version < 1:
            raise PayloadValidationError(f"results[{index}].extra.submission_version must be >= 1")

        normalized_results.append(
            {
                "student_id": student_id,
                "student_name": require_string(result, "student_name", f"results[{index}]"),
                # prof-batch2 第 4 项：score 允许为 None（批改器故障时前端不带 0 分，
                # 服务端写 NULL + 待复核；真实 0 分仍是数字 0，不受影响）。
                "score": None if result.get("score") is None else require_number(result, "score", f"results[{index}]"),
                "max_score": require_number(result, "max_score", f"results[{index}]"),
                "status": status,
                "summary": str(result.get("summary") or "").strip(),
                "issues": issues,
                "extra": extra,
                "submission_id": submission_id,
                "content_sha256": content_sha256,
                "parent_submission_id": parent_submission_id,
                "requested_version": int(requested_version),
                "raw": result,
            }
        )

    attachments = payload.get("attachments", [])
    if attachments is None:
        attachments = []
    if not isinstance(attachments, list):
        raise PayloadValidationError("payload.attachments must be an array")
    if len(attachments) > MAX_ATTACHMENT_COUNT:
        raise PayloadValidationError(f"payload.attachments cannot contain more than {MAX_ATTACHMENT_COUNT} items")

    result_student_ids = {result["student_id"] for result in normalized_results}
    normalized_attachments: list[dict[str, Any]] = []
    total_attachment_size = 0
    for index, attachment in enumerate(attachments, start=1):
        parent = f"attachments[{index}]"
        if not isinstance(attachment, dict):
            raise PayloadValidationError(f"{parent} must be an object")
        result_student_id = require_string(attachment, "result_student_id", parent)
        if result_student_id not in result_student_ids:
            raise PayloadValidationError(f"{parent}.result_student_id does not match any result")

        supplied_name = require_string(attachment, "file_name", parent)
        original_name = supplied_name.replace("\\", "/").rsplit("/", 1)[-1].strip()
        if (
            original_name in {"", ".", ".."}
            or len(original_name) > 255
            or any(ord(character) < 32 or ord(character) == 127 for character in original_name)
        ):
            raise PayloadValidationError(f"{parent}.file_name is invalid")
        suffix = Path(original_name).suffix.casefold()
        expected_content_type = ATTACHMENT_CONTENT_TYPES.get(suffix)
        if expected_content_type is None:
            raise PayloadValidationError(f"{parent}.file_name has an unsupported image type")
        content_type = require_string(attachment, "content_type", parent).casefold()
        if content_type != expected_content_type:
            raise PayloadValidationError(f"{parent}.content_type does not match file_name")

        size = attachment.get("size")
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise PayloadValidationError(f"{parent}.size must be a non-negative integer")
        if size > MAX_ATTACHMENT_SIZE_BYTES:
            raise PayloadValidationError(f"{parent} exceeds the 20MB limit")
        encoded_content = attachment.get("content_base64")
        if not isinstance(encoded_content, str) or not encoded_content:
            raise PayloadValidationError(f"{parent}.content_base64 must be a non-empty string")
        try:
            content = base64.b64decode(encoded_content, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise PayloadValidationError(f"{parent}.content_base64 is invalid") from exc
        if len(content) != size:
            raise PayloadValidationError(f"{parent}.size does not match decoded content")

        sha256 = require_string(attachment, "sha256", parent).casefold()
        if len(sha256) != 64 or any(character not in "0123456789abcdef" for character in sha256):
            raise PayloadValidationError(f"{parent}.sha256 is invalid")
        if hashlib.sha256(content).hexdigest() != sha256:
            raise PayloadValidationError(f"{parent}.sha256 does not match decoded content")
        detected_content_type = _detect_image_content_type(content)
        if detected_content_type != expected_content_type:
            raise PayloadValidationError(f"{parent} content is not a valid {expected_content_type} image")

        total_attachment_size += size
        if total_attachment_size > MAX_ATTACHMENTS_TOTAL_BYTES:
            raise PayloadValidationError("payload.attachments exceed the 80MB total limit")
        normalized_attachments.append(
            {
                "result_student_id": result_student_id,
                "original_name": original_name,
                "suffix": suffix,
                "content_type": content_type,
                "size": size,
                "sha256": sha256,
                "content": content,
            }
        )

    return {
        "upload_id": upload_id,
        "source": source,
        "client_version": str(payload.get("client_version") or "").strip(),
        "schema_version": schema_version,
        "batch": normalized_batch,
        "results": normalized_results,
        "attachments": normalized_attachments,
        "raw_payload": payload,
    }


def _detect_image_content_type(content: bytes) -> str:
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    return ""


def _payload_without_attachment_contents(payload: dict[str, Any]) -> dict[str, Any]:
    stored_payload = dict(payload)
    attachments = payload.get("attachments")
    if isinstance(attachments, list):
        stored_payload["attachments"] = [
            {key: value for key, value in attachment.items() if key != "content_base64"}
            if isinstance(attachment, dict)
            else attachment
            for attachment in attachments
        ]
    return stored_payload


def _safe_stored_path(root: Path, stored_name: str) -> Path | None:
    resolved_root = root.resolve()
    candidate = (resolved_root / stored_name).resolve()
    try:
        candidate.relative_to(resolved_root)
    except ValueError:
        return None
    return candidate


def map_result_status(status: str) -> str:
    return {
        "passed": "self_check_passed",
        "failed": "self_check_failed",
        "warning": "self_check_warning",
        "error": "self_check_error",
        "needs_manual_review": "needs_manual_review",
    }.get(status, status)


def submission_receipt_no(submission_id: str, received_at: str = "") -> str:
    """可读提交编号：由 submission_id 确定性派生，重复提交得到同一个编号。"""
    raw = str(submission_id or "").strip()
    if not raw:
        return ""
    digits = "".join(ch for ch in str(received_at or "")[:10] if ch.isdigit())
    day = digits if len(digits) == 8 else "00000000"
    digest = hashlib.sha256(raw.encode("utf-8", errors="surrogatepass")).hexdigest()
    return f"SC-{day}-{digest[:6].upper()}"


def _submission_receipt(row: sqlite3.Row) -> dict[str, Any]:
    submission_id = str(row["submission_id"] or "")
    received_at = str(row["received_at"] or "")
    return {
        "submission_id": submission_id,
        "receipt_no": submission_receipt_no(submission_id, received_at),
        "status": str(row["status"] or "received"),
        "version": int(row["version"] or 1),
        "content_sha256": str(row["content_sha256"] or ""),
        "received_at": received_at,
        "parent_submission_id": str(row["parent_submission_id"] or ""),
    }


def _fallback_receipt(normalized: dict[str, Any]) -> dict[str, Any]:
    first = normalized["results"][0]
    submission_id = str(first.get("submission_id") or "") or f"{normalized['upload_id']}:{first['student_id']}"
    received_at = str(normalized["batch"].get("checked_at") or "")
    return {
        "submission_id": submission_id,
        "receipt_no": submission_receipt_no(submission_id, received_at),
        "status": "received",
        "version": 1,
        "content_sha256": str(first.get("content_sha256") or ""),
        "received_at": received_at,
        "parent_submission_id": str(first.get("parent_submission_id") or ""),
    }


def get_submission_status(database_path: Path, submission_id: str) -> dict[str, Any] | None:
    submission_id = str(submission_id or "").strip()
    if not submission_id:
        return None
    with sqlite3.connect(database_path) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            """
            SELECT sub.*, rr.assignment_name, rr.learning_day_label
            FROM submissions AS sub
            LEFT JOIN review_results AS rr ON rr.id = sub.review_result_id
            WHERE sub.submission_id = ?
            """,
            (submission_id,),
        ).fetchone()
    return None if row is None else {key: row[key] for key in row.keys()}


# ==== v0.7.2 补做次数消费 begin ====
def _record_redo_attempts(
    accounts_database_path: Path | None,
    *,
    batch: dict[str, Any],
    results: list[dict[str, Any]],
    upload_id: str,
) -> list[dict[str, Any]]:
    """提交落库后，把「补做」这一次占用记到 Django 侧。

    只在该作业最新反馈为 returned 且次数未用尽时生效；重复上传同一份内容
    会被 ``submission_id`` 去重。异常一律吞掉，绝不影响学生交作业。
    """
    flow = _student_flow
    if flow is None or not accounts_database_path:
        return []
    recorded: list[dict[str, Any]] = []
    school_name = str(batch.get("school_name") or "")
    assignment_key = str(batch.get("assignment_key") or "")
    learning_day_key = str(batch.get("learning_day_key") or "")
    for result in results:
        student_id = str(result.get("student_id") or "")
        student_name = str(result.get("student_name") or "")
        if not student_id or not student_name:
            continue
        submission_id = str(result.get("submission_id") or "") or f"{upload_id}:{student_id}"
        try:
            outcome = flow.record_redo_attempt(
                accounts_database_path,
                school_name=school_name,
                student_name=student_name,
                student_id=student_id,
                assignment_key=assignment_key,
                submission_id=submission_id,
                learning_day_key=learning_day_key,
            )
        except Exception:
            continue
        if outcome.get("recorded"):
            recorded.append(
                {
                    "student_id": student_id,
                    "submission_id": submission_id,
                    "attempt_no": outcome.get("attempt_no"),
                    "attempts_left": outcome.get("attempts_left"),
                }
            )
    return recorded


# ==== v0.7.2 补做次数消费 end ====


# ===========================================================================
# prof-batch2 第 1 项：提交时长门禁 / 第 4 项：批改器故障 0 分改待复核
# ---------------------------------------------------------------------------
# 门禁只拦新提交：以 learning_sessions.db 里该（学生、作业）accepted 心跳
# effective_delta 之和，对比该集 required_seconds（task_config 分集真实时长；
# 绝不允许 1200 秒全局兜底）。required<=0/未知（文字任务等）不拦；同一
# （作业、天）已有已出分提交的重提交直接放行；老客户端不传新字段时服务端
# 仍按心跳表校验，不依赖客户端自报。已出分成绩一律不动。
# ===========================================================================

# ===========================================================================
# prof-20261208 I04: 防刷三件套(只转人工,不静默扣分、不删已出分)
# ---------------------------------------------------------------------------
# 推荐阈值(待铭浩定,见 REPORT 待定 D-I04):
#   BURST_WINDOW_MINUTES=10、BURST_FULL_MARKS=4:同一学生 10 分钟内满分
#     达到 4 个之后的新满分转人工。校准:12-07 陈跃欣 7 个/95 秒、
#     谢文海 7 个/5 分 34 秒触发;曾岳阳 3 满分 + 1 个 88.33 不触发。
#   MIN_ANSWER_SECONDS=60:单集作答 < 60 秒出满分转人工。作答时长由
#     客户端随提交带 answer_seconds(新可选字段);老客户端不带时不判。
#   ZERO_WATCH:当天心跳增量严格为 0 秒却出分转人工(0.15.0 时长门禁
#     部署后新提交会被门禁拦;本条抓老客户端/门禁未覆盖的提交)。
#     注意:不是"四舍五入 0.0h"(不足 3 分钟也舍成 0.0h):黄深濠 66.5 秒、
#     陈汝涛 162.2 秒都有实测观看,只是显示舍成 0.0h,不能按 0 观看处理。
#     日报"异常出分"区的 0.0h 名单是展示口径(四舍五入),只列出来给人看,
#     不自动转人工;接收端这条只拦严格 0 秒。
# 转人工 = score 写 NULL + status='needs_manual_review' +
# grade_pending_reason=<原因>,沿用第 4 项故障 0 分的同一写法;人工复核
# 后由教师在后台改回分数,不自动恢复。
# ===========================================================================
BURST_WINDOW_MINUTES = 10
BURST_FULL_MARKS = 4
MIN_ANSWER_SECONDS = 60


def _heartbeat_effective_seconds(
    learning_db_path: Path | str | None,
    *,
    student_id: str,
    assignment_key: str,
) -> float:
    """accepted 心跳 effective_delta 之和；心跳表缺失时回落会话 effective_seconds。"""
    if not learning_db_path:
        return 0.0
    path = Path(learning_db_path)
    if not path.is_file():
        return 0.0
    try:
        with sqlite3.connect(path) as conn:
            conn.row_factory = sqlite3.Row
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "learning_sessions" not in tables:
                return 0.0
            if "learning_heartbeats" in tables:
                row = conn.execute(
                    """
                    SELECT COALESCE(SUM(h.effective_delta), 0) AS total
                    FROM learning_heartbeats h
                    JOIN learning_sessions s ON s.session_id = h.session_id
                    WHERE s.student_id = ? AND s.assignment_key = ? AND h.accepted = 1
                    """,
                    (str(student_id or ""), str(assignment_key or "")),
                ).fetchone()
                total = float(row["total"] or 0) if row is not None else 0.0
                if total > 0:
                    return total
            row = conn.execute(
                "SELECT COALESCE(MAX(effective_seconds), 0) AS total FROM learning_sessions WHERE student_id = ? AND assignment_key = ?",
                (str(student_id or ""), str(assignment_key or "")),
            ).fetchone()
            return float(row["total"] or 0) if row is not None else 0.0
    except sqlite3.Error:
        return 0.0


def _already_scored(
    review_db_path: Path | str | None,
    *,
    school_name: str,
    assignment_key: str,
    learning_day_key: str,
    student_name: str,
) -> bool:
    """同一（作业、天）已有已出分提交（score 非 NULL）→ 重提交已满足过门槛，放行。"""
    if not review_db_path:
        return False
    path = Path(review_db_path)
    if not path.is_file():
        return False
    try:
        with sqlite3.connect(path) as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) FROM review_results
                WHERE school_name = ? AND assignment_key = ? AND learning_day_key = ?
                  AND student_name = ? AND score IS NOT NULL
                """,
                (str(school_name or ""), str(assignment_key or ""), str(learning_day_key or ""), str(student_name or "")),
            ).fetchone()
            return int(row[0] or 0) > 0
    except sqlite3.Error:
        return False


def check_watch_time_gate(
    learning_db_path: Path | str | None,
    *,
    student_id: str,
    student_name: str = "",
    school_name: str = "",
    assignment_key: str,
    learning_day_key: str = "",
    required_seconds: float | None = None,
    review_db_path: Path | str | None = None,
) -> dict[str, Any]:
    """提交时长门禁判定（纯查，不写库）。返回 met/effective/required/shortfall。

    required 为 0/None/未知时 met=True（文字任务等无观看要求的作业不拦）。
    """
    required = float(required_seconds or 0)
    if required <= 0:
        return {
            "met": True, "effective_seconds": 0.0, "required_seconds": 0.0,
            "shortfall_seconds": 0.0, "reason": "no_watch_requirement",
        }
    name = str(student_name or student_id or "")
    if _already_scored(review_db_path, school_name=school_name, assignment_key=assignment_key,
                       learning_day_key=learning_day_key, student_name=name):
        effective = _heartbeat_effective_seconds(learning_db_path, student_id=student_id, assignment_key=assignment_key)
        return {
            "met": True, "effective_seconds": round(effective, 1), "required_seconds": required,
            "shortfall_seconds": 0.0, "reason": "already_scored",
        }
    effective = _heartbeat_effective_seconds(learning_db_path, student_id=student_id, assignment_key=assignment_key)
    shortfall = max(0.0, required - effective)
    return {
        "met": effective >= required,
        "effective_seconds": round(effective, 1),
        "required_seconds": required,
        "shortfall_seconds": round(shortfall, 1),
        "reason": "ok" if effective >= required else "watch_time_insufficient",
    }


def watch_time_blocker(gate: dict[str, Any]) -> dict[str, Any]:
    """与 student_flow.diagnose() 同形的 blocker（code=watch_time_insufficient）。"""
    return {
        "code": "watch_time_insufficient",
        "level": "block",
        "title": "有效观看时长还没达到该集要求。",
        "detail": "已看 %.0f 秒，还需要 %.0f 秒（要求 %.0f 秒）。" % (
            float(gate.get("effective_seconds") or 0),
            float(gate.get("shortfall_seconds") or 0),
            float(gate.get("required_seconds") or 0),
        ),
        "fix": {
            "action": "open_video",
            "effective_seconds": gate.get("effective_seconds"),
            "required_seconds": gate.get("required_seconds"),
            "shortfall_seconds": gate.get("shortfall_seconds"),
        },
    }


def is_grader_fault(result: dict[str, Any]) -> bool:
    """批改器故障判定（prof-batch2 第 4 项）：以下任一成立即为故障，不是学生考砸。

    - issues 里有 type=runtime_error；
    - 自查摘要写明本机 Codex 不可用 / Codex CLI 返回异常；
    - extra.self_check 明确 passed=false 且耗时为 0（自查根本没跑起来）。
    真实内容原因的 0 分（如陈文轩 2026-11-12）不带这些信号，不受影响。
    """
    summary = str(result.get("summary") or "")
    for issue in result.get("issues") or []:
        if isinstance(issue, dict) and str(issue.get("type") or "") == "runtime_error":
            return True
    if "Codex 不可用" in summary or "Codex CLI 返回异常" in summary:
        return True
    extra = result.get("extra") or {}
    self_check = extra.get("self_check") if isinstance(extra, dict) else None
    if isinstance(self_check, dict):
        passed = self_check.get("passed")
        duration = self_check.get("duration_seconds", self_check.get("elapsed_seconds", self_check.get("duration")))
        try:
            duration_value = float(duration) if duration is not None else None
        except (TypeError, ValueError):
            duration_value = None
        if passed is False and duration_value == 0.0:
            return True
    return False


def list_review_history(
    database_path: Path | str,
    *,
    school_name: str,
    assignment_key: str,
    learning_day_key: str,
    student_name: str,
) -> list[dict[str, Any]]:
    """按（作业、天、学生）查评审历史（prof-batch2 附 A），新版在前。"""
    path = Path(database_path)
    if not path.is_file():
        return []
    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "review_history" not in tables:
            return []
        rows = conn.execute(
            """
            SELECT * FROM review_history
            WHERE school_name = ? AND assignment_key = ? AND learning_day_key = ? AND student_name = ?
            ORDER BY version DESC, id DESC
            """,
            (str(school_name or ""), str(assignment_key or ""), str(learning_day_key or ""), str(student_name or "")),
        ).fetchall()
    return [dict(row) for row in rows]


def _parse_checked_at(value: Any) -> datetime | None:
    """出分/提交时间串 -> naive CST datetime;解析失败返回 None。"""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone(timedelta(hours=8))).replace(tzinfo=None)
    return parsed


def _full_mark_count_recent(
    review_db_path: Path | str | None,
    *,
    student_id: str,
    school_name: str,
    since_text: str,
    until_text: str,
) -> int:
    """review_results 里该学生在 [since, until] 内满分(score == max_score,
    score 非 NULL)的条数。库文件不存在/表不存在/查询失败返回 0(不拦,
    只影响防刷判定,不影响提交本身)。"""
    if review_db_path is None:
        return 0
    path = Path(review_db_path)
    if not path.exists():
        return 0
    try:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5) as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM review_results "
                "WHERE student_id = ? AND school_name = ? "
                "AND score IS NOT NULL AND max_score IS NOT NULL "
                "AND score = max_score AND checked_at >= ? AND checked_at <= ?",
                (str(student_id), str(school_name), since_text, until_text),
            ).fetchone()
    except sqlite3.Error:
        return 0
    return int(row[0] or 0) if row else 0


def check_score_burst(
    review_db_path: Path | str | None,
    *,
    student_id: str,
    school_name: str,
    checked_at: str = "",
    prior_in_payload: int = 0,
    window_minutes: int = BURST_WINDOW_MINUTES,
    limit: int = BURST_FULL_MARKS,
) -> dict[str, Any]:
    """满分突发判定(纯查,不写库)。

    prior_count = 库里窗口内满分数 + 同一载荷里已通过的同学生满分数。
    prior_count >= limit 时 burst=True(即第 limit+1 个满分起转人工)。
    checked_at 为空时按当前时间算窗口。
    """
    now = _parse_checked_at(checked_at) or datetime.now()
    start = now - timedelta(minutes=int(window_minutes))
    fmt = "%Y-%m-%d %H:%M:%S"
    db_count = _full_mark_count_recent(
        review_db_path, student_id=student_id, school_name=school_name,
        since_text=start.strftime(fmt), until_text=now.strftime(fmt),
    )
    prior = db_count + int(prior_in_payload or 0)
    return {
        "burst": prior >= int(limit),
        "prior_count": prior,
        "db_count": db_count,
        "prior_in_payload": int(prior_in_payload or 0),
        "window_minutes": int(window_minutes),
        "limit": int(limit),
    }


def _day_heartbeat_delta_seconds(
    learning_db_path: Path | str | None,
    *,
    student_id: str,
    day_text: str,
) -> float | None:
    """该学生某 CST 日 accepted 心跳 effective_delta 之和(秒)。
    库文件不存在/表不存在返回 None(不判)。day_text 为 'YYYY-MM-DD'(CST 日);
    UTC 窗口为 [前一日 16:00, 当日 16:00)。"""
    if learning_db_path is None:
        return None
    path = Path(learning_db_path)
    if not path.exists():
        return None
    try:
        day = date.fromisoformat(str(day_text)[:10])
    except ValueError:
        return None
    start = (day - timedelta(days=1)).isoformat() + "T16:00:00+00:00"
    end = day.isoformat() + "T16:00:00+00:00"
    try:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5) as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(h.effective_delta), 0) FROM learning_heartbeats h "
                "JOIN learning_sessions s ON s.session_id = h.session_id "
                "WHERE h.accepted = 1 AND s.student_id = ? "
                "AND h.received_at >= ? AND h.received_at < ?",
                (str(student_id), start, end),
            ).fetchone()
    except sqlite3.Error:
        return None
    return float(row[0] or 0) if row else 0.0


def check_zero_watch(
    learning_db_path: Path | str | None,
    *,
    student_id: str,
    checked_at: str = "",
) -> dict[str, Any]:
    """当天 0 观看出分判定(纯查,不写库)。当天心跳增量严格为 0 秒且出分
    -> zero_watch=True。不足 3 分钟的增量显示上舍成 0.0h,但不是 0 观看,
    不拦(黄深濠 66.5 秒、陈汝涛 162.2 秒就是这种情况)。学习库缺失时
    zero_watch=False(不判,老链路不受影响)。"""
    moment = _parse_checked_at(checked_at)
    if moment is None:
        return {"zero_watch": False, "hb_delta_seconds": None}
    delta = _day_heartbeat_delta_seconds(
        learning_db_path, student_id=student_id, day_text=moment.date().isoformat())
    if delta is None:
        return {"zero_watch": False, "hb_delta_seconds": None}
    return {"zero_watch": delta == 0.0,
            "hb_delta_seconds": round(delta, 1)}


def _answer_seconds_of(result: dict[str, Any]) -> float | None:
    """单集作答时长(秒):result['answer_seconds'] 或 extra['answer_seconds']。
    缺失/非法 -> None(老客户端不判)。客户端尚未发送该字段,先接后验。"""
    raw = result.get("answer_seconds")
    if raw is None:
        extra = result.get("extra") if isinstance(result.get("extra"), dict) else {}
        raw = extra.get("answer_seconds")
    try:
        value = float(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None
    return value if value is not None and value >= 0 else None


def save_payload(
    database_path: Path,
    payload: dict[str, Any],
    source_ip: str = "",
    submission_files_dir: Path | None = None,
    assignment_policy_db_path: Path | None = None,
    # prof-batch2 第 1 项：传了 learning_db_path 才启用时长门禁（不传=老行为，不拦）。
    # watch_required_seconds 为 None 时取载荷 batch / 各 result extra 里的同名字段。
    learning_db_path: Path | None = None,
    watch_required_seconds: float | None = None,
) -> dict[str, Any]:
    normalized = validate_payload(payload)
    batch = normalized["batch"]
    ensure_assignment_is_open(database_path, batch["school_name"], batch["assignment_key"])
    ensure_published_assignment_accepts_submission(
        assignment_policy_db_path, batch["school_name"], batch["assignment_key"]
    )
    total_result_count = len(normalized["results"])
    now = now_text()
    overwritten_count = 0
    source_ip = str(source_ip or "").strip()
    storage_root = Path(submission_files_dir or database_path.parent / "submission_files")
    attachments_by_student: dict[str, list[dict[str, Any]]] = {}
    for attachment in normalized["attachments"]:
        attachments_by_student.setdefault(attachment["result_student_id"], []).append(attachment)
    new_file_paths: list[Path] = []
    replaced_file_names: list[str] = []

    try:
        with sqlite3.connect(database_path) as conn:
            conn.row_factory = sqlite3.Row
            existing_upload = conn.execute(
                "SELECT upload_id FROM review_uploads WHERE upload_id = ?",
                (normalized["upload_id"],),
            ).fetchone()
            if existing_upload:
                rows = conn.execute(
                    "SELECT * FROM submissions WHERE upload_id = ? ORDER BY version, id",
                    (normalized["upload_id"],),
                ).fetchall()
                return {
                    "accepted_count": 0,
                    "duplicate_count": total_result_count,
                    "overwritten_count": 0,
                    "attachment_count": 0,
                    "receipts": [_submission_receipt(row) for row in rows] or [_fallback_receipt(normalized)],
                }

            upload_insert = conn.execute(
            """
            INSERT OR IGNORE INTO review_uploads (
                upload_id, source, schema_version, batch_id, class_name, school_name, assignment_name,
                assignment_id, assignment_key, learning_day_key, learning_day_label,
                learning_day_index, learning_total_days, is_final_learning_day,
                checked_at, task_start_date, task_end_date, source_ip, payload_json, accepted_count, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                normalized["upload_id"],
                normalized["source"],
                normalized["schema_version"],
                batch["batch_id"],
                batch["class_name"],
                batch["school_name"],
                batch["assignment_name"],
                batch["assignment_id"],
                batch["assignment_key"],
                batch["learning_day_key"],
                batch["learning_day_label"],
                batch["learning_day_index"],
                batch["learning_total_days"],
                batch["is_final_learning_day"],
                batch["checked_at"],
                batch["task_start_date"],
                batch["task_end_date"],
                source_ip,
                json.dumps(_payload_without_attachment_contents(normalized["raw_payload"]), ensure_ascii=False, indent=2),
                total_result_count,
                now,
            ),
            )
            if upload_insert.rowcount == 0:
                rows = conn.execute(
                    "SELECT * FROM submissions WHERE upload_id = ? ORDER BY version, id",
                    (normalized["upload_id"],),
                ).fetchall()
                return {
                    "accepted_count": 0,
                    "duplicate_count": total_result_count,
                    "overwritten_count": 0,
                    "attachment_count": 0,
                    "receipts": [_submission_receipt(row) for row in rows] or [_fallback_receipt(normalized)],
                }

            if normalized["attachments"]:
                storage_root.mkdir(parents=True, exist_ok=True)

            receipts: list[dict[str, Any]] = []
            _burst_seen: dict[str, int] = {}  # prof-20261208 I04: 同载荷内已通过的满分数
            accepted_count = 0
            duplicate_count = 0
            for result in normalized["results"]:
                submission_id = str(result.get("submission_id") or "") or f"{normalized['upload_id']}:{result['student_id']}"
                content_sha256 = str(result.get("content_sha256") or "")
                # prof-batch2 第 1 项：写评审行之前先过时长门禁（只拦新提交）。
                if learning_db_path is not None:
                    _required = watch_required_seconds
                    if _required is None:
                        _required = normalized["batch"].get("watch_required_seconds")
                    if _required is None:
                        _extra_required = (result.get("extra") or {}).get("watch_required_seconds", (result.get("extra") or {}).get("required_seconds"))
                        _required = _extra_required
                    _gate = check_watch_time_gate(
                        learning_db_path,
                        student_id=str(result["student_id"]),
                        student_name=str(result["student_name"]),
                        school_name=str(batch["school_name"]),
                        assignment_key=str(batch["assignment_key"]),
                        learning_day_key=str(batch["learning_day_key"]),
                        required_seconds=_required,
                        review_db_path=database_path,
                    )
                    if not _gate["met"]:
                        raise WatchTimeInsufficientError(watch_time_blocker(_gate))
                # prof-batch2 第 4 项：批改器故障 → score 写 NULL（不是 0），
                # status=needs_manual_review，grade_pending_reason='grader_fault'。
                # prof-20261208 I04：防刷三件套（只转人工，不拦提交、不改已出分）。
                # 顺序：故障 0 分 > 突发满分 > 0 观看出分 > 短作答满分；先触发的
                # 原因写进 grade_pending_reason；人工复核后由教师改回分数。
                _grader_fault = is_grader_fault(result)
                _write_score = None if _grader_fault else result["score"]
                _write_status = "needs_manual_review" if _grader_fault else result["status"]
                _pending_reason = "grader_fault" if _grader_fault else ""
                _score_is_full = (
                    result.get("score") is not None
                    and result.get("max_score")
                    and float(result["score"]) == float(result["max_score"])
                )
                if not _grader_fault:
                    if _score_is_full:
                        _burst = check_score_burst(
                            database_path,
                            student_id=str(result["student_id"]),
                            school_name=str(batch["school_name"]),
                            checked_at=str(batch.get("checked_at") or ""),
                            prior_in_payload=_burst_seen.get(str(result["student_id"]), 0),
                        )
                        if _burst["burst"]:
                            _write_score = None
                            _write_status = "needs_manual_review"
                            _pending_reason = "burst_full_marks"
                    if not _pending_reason and learning_db_path is not None and result.get("score") is not None:
                        _zw = check_zero_watch(
                            learning_db_path,
                            student_id=str(result["student_id"]),
                            checked_at=str(batch.get("checked_at") or ""),
                        )
                        if _zw["zero_watch"]:
                            _write_score = None
                            _write_status = "needs_manual_review"
                            _pending_reason = "zero_watch_scored"
                    if not _pending_reason and _score_is_full:
                        _ans = _answer_seconds_of(result)
                        if _ans is not None and _ans < MIN_ANSWER_SECONDS:
                            _write_score = None
                            _write_status = "needs_manual_review"
                            _pending_reason = "short_answer_full_mark"
                if _score_is_full and not _pending_reason:
                    _burst_seen[str(result["student_id"])] = _burst_seen.get(str(result["student_id"]), 0) + 1
                existing_submission = conn.execute(
                    "SELECT * FROM submissions WHERE submission_id = ?",
                    (submission_id,),
                ).fetchone()
                if existing_submission is not None:
                    existing_hash = str(existing_submission["content_sha256"] or "")
                    if existing_hash and content_sha256 and existing_hash != content_sha256:
                        raise SubmissionConflictError(
                            f"submission_id {submission_id} was already received with different content"
                        )
                    receipts.append(_submission_receipt(existing_submission))
                    duplicate_count += 1
                    continue

                # prof-20261208 SC-36: 任务书复核规则（规则自动通过 + 10% 随机抽检）。
                # 只路由到人工复核，不拦提交、不改已出分；每次判定都把规则版本写进
                # extra["review_rule"]，自动通过也能查到版本。已有 hold（故障/I04）
                # 时不覆盖原因，只补记判定。非 passing 提交不路由，记 not_applicable。
                _sc36 = None
                if _review_rules is not None:
                    _sc36 = _review_rules.evaluate_for_payload(
                        conn,
                        result=result,
                        batch=batch,
                        upload_id=str(normalized["upload_id"]),
                        prior_hold_reason=_pending_reason,
                    )
                    _sc36_extra = result.get("extra")
                    if not isinstance(_sc36_extra, dict):
                        _sc36_extra = {}
                        result["extra"] = _sc36_extra
                    _sc36_decision = _sc36["decision"]
                    # Inbound HTTP payloads are first forced to
                    # needs_manual_review by require_teacher_confirmation;
                    # the client's passing claim survives in ai_initial_status.
                    # Route on that claim so clean inbound submissions can
                    # auto-pass instead of always recording not_applicable.
                    _initial_status = str(
                        _sc36_extra.get("ai_initial_status")
                        or result.get("status") or "")
                    if _initial_status != "passed":
                        _sc36_decision = "not_applicable"
                    _sc36_extra["review_rule"] = {
                        "version": _sc36["rule_version"],
                        "decision": _sc36_decision,
                        "reasons": list(_sc36["reasons"]),
                        "sampled": bool(_sc36["sampled"]),
                        "prior_hold_reason": _sc36["prior_hold_reason"],
                    }
                    if _sc36_decision == "auto_pass" and not _pending_reason:
                        _write_status = "passed"
                    elif (
                        _sc36_decision == "manual_review"
                        and not _pending_reason
                        and _sc36["reasons"]
                    ):
                        _write_score = None
                        _write_status = "needs_manual_review"
                        _pending_reason = _sc36["reasons"][0]
                version_row = conn.execute(
                    """
                    SELECT COALESCE(MAX(version), 0) AS current_version
                    FROM submissions
                    WHERE school_name = ? AND assignment_key = ? AND student_id = ?
                    """,
                    (batch["school_name"], batch["assignment_key"], result["student_id"]),
                ).fetchone()
                version = int(version_row["current_version"] or 0) + 1
                # The server is authoritative for version allocation. Clients may
                # have stale local history after reinstalling or moving devices;
                # rejecting their locally predicted version prevents otherwise
                # valid work from reaching the teacher. Keep the requested value
                # for protocol compatibility, but always assign the next server
                # version here.
                requested_version = int(result.get("requested_version") or 0)
                parent_submission_id = str(result.get("parent_submission_id") or "")
                if parent_submission_id:
                    parent_row = conn.execute(
                        "SELECT * FROM submissions WHERE submission_id = ?",
                        (parent_submission_id,),
                    ).fetchone()
                    if parent_row is None:
                        raise PayloadValidationError(f"parent_submission_id not found: {parent_submission_id}")
                    if (
                        str(parent_row["school_name"] or "") != batch["school_name"]
                        or str(parent_row["assignment_key"] or "") != batch["assignment_key"]
                        or str(parent_row["student_id"] or "") != result["student_id"]
                    ):
                        raise PayloadValidationError(
                            "parent_submission_id does not belong to the same school, assignment and student"
                        )
                elif version > 1:
                    # 上一版必须落在同一个学习日里。多天作业按天提交时，第 2 天的
                    # 第一次提交不应被当成“第 1 天的再提交”。
                    previous_row = conn.execute(
                        """
                        SELECT submission_id FROM submissions
                        WHERE school_name = ? AND assignment_key = ? AND student_id = ?
                          AND learning_day_key = ? AND version < ?
                        ORDER BY version DESC
                        LIMIT 1
                        """,
                        (
                            batch["school_name"],
                            batch["assignment_key"],
                            result["student_id"],
                            str(batch["learning_day_key"] or ""),
                            version,
                        ),
                    ).fetchone()
                    parent_submission_id = str(previous_row["submission_id"] or "") if previous_row else ""

                existing_result = conn.execute(
                """
                SELECT * FROM review_results
                WHERE school_name = ? AND assignment_key = ? AND learning_day_key = ? AND student_name = ?
                """,
                (batch["school_name"], batch["assignment_key"], batch["learning_day_key"], result["student_name"]),
            ).fetchone()
                if existing_result:
                    overwritten_count += 1
                    # prof-batch2 附 A：重提交先把旧版评审行追加进历史表再更新当前行。
                    _old_version_row = conn.execute(
                        """
                        SELECT COALESCE(MAX(version), 0) AS v, COALESCE(MAX(content_sha256), '') AS h
                        FROM submissions
                        WHERE school_name = ? AND assignment_key = ? AND learning_day_key = ? AND student_id = ?
                        """,
                        (batch["school_name"], batch["assignment_key"], batch["learning_day_key"], result["student_id"]),
                    ).fetchone()
                    conn.execute(
                        """
                        INSERT INTO review_history (
                            review_result_id, school_name, assignment_key, learning_day_key,
                            student_name, student_id, checked_at, score, max_score,
                            content_sha256, version, upload_id, archived_at,
                            changed_by, change_reason
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            int(existing_result["id"]),
                            str(existing_result["school_name"] or ""),
                            str(existing_result["assignment_key"] or ""),
                            str(existing_result["learning_day_key"] or ""),
                            str(existing_result["student_name"] or ""),
                            str(existing_result["student_id"] or ""),
                            str(existing_result["checked_at"] or ""),
                            existing_result["score"],
                            existing_result["max_score"],
                            str(_old_version_row["h"] or "") if _old_version_row is not None else "",
                            int(_old_version_row["v"] or 0) if _old_version_row is not None else 0,
                            str(existing_result["upload_id"] or ""),
                            now,
                            "system:resubmission",
                            "学生重交新版，旧版分数归档（第 %d 版）" % (int(_old_version_row["v"] or 0) if _old_version_row is not None else 0),
                        ),
                    )
                    replaced_file_names.extend(
                        str(row[0])
                        for row in conn.execute(
                            "SELECT stored_name FROM review_attachments WHERE review_result_id = ?",
                            (int(existing_result[0]),),
                        ).fetchall()
                    )
                conn.execute(
                """
                INSERT INTO review_results (
                    upload_id, source, schema_version, batch_id, class_name, school_name, assignment_name,
                    assignment_id, assignment_key, learning_day_key, learning_day_label,
                    learning_day_index, learning_total_days, is_final_learning_day,
                    checked_at, task_start_date, task_end_date, source_ip, student_id, student_name, score, max_score, status,
                    summary, issues_json, extra_json, raw_result_json, created_at, updated_at,
                    reported_at, report_batch_id, grade_pending_reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?)
                ON CONFLICT(school_name, assignment_key, learning_day_key, student_name) DO UPDATE SET
                    upload_id = excluded.upload_id,
                    source = excluded.source,
                    schema_version = excluded.schema_version,
                    batch_id = excluded.batch_id,
                    class_name = excluded.class_name,
                    school_name = excluded.school_name,
                    assignment_name = excluded.assignment_name,
                    assignment_id = excluded.assignment_id,
                    assignment_key = excluded.assignment_key,
                    learning_day_key = excluded.learning_day_key,
                    learning_day_label = excluded.learning_day_label,
                    learning_day_index = excluded.learning_day_index,
                    learning_total_days = excluded.learning_total_days,
                    is_final_learning_day = excluded.is_final_learning_day,
                    checked_at = excluded.checked_at,
                    task_start_date = excluded.task_start_date,
                    task_end_date = excluded.task_end_date,
                    source_ip = excluded.source_ip,
                    student_name = excluded.student_name,
                    score = excluded.score,
                    max_score = excluded.max_score,
                    status = excluded.status,
                    summary = excluded.summary,
                    issues_json = excluded.issues_json,
                    extra_json = excluded.extra_json,
                    raw_result_json = excluded.raw_result_json,
                    updated_at = excluded.updated_at,
                    reported_at = NULL,
                    report_batch_id = NULL,
                    grade_pending_reason = excluded.grade_pending_reason
                """,
                (
                    normalized["upload_id"],
                    normalized["source"],
                    normalized["schema_version"],
                    batch["batch_id"],
                    batch["class_name"],
                    batch["school_name"],
                    batch["assignment_name"],
                    batch["assignment_id"],
                    batch["assignment_key"],
                    batch["learning_day_key"],
                    batch["learning_day_label"],
                    batch["learning_day_index"],
                    batch["learning_total_days"],
                    batch["is_final_learning_day"],
                    batch["checked_at"],
                    batch["task_start_date"],
                    batch["task_end_date"],
                    source_ip,
                    result["student_id"],
                    result["student_name"],
                    _write_score,
                    result["max_score"],
                    _write_status,
                    result["summary"],
                    json.dumps(result["issues"], ensure_ascii=False),
                    json.dumps(result["extra"], ensure_ascii=False),
                    json.dumps(result["raw"], ensure_ascii=False),
                    now,
                    now,
                    _pending_reason,
                ),
                )
                review_result = conn.execute(
                    """
                    SELECT id FROM review_results
                    WHERE school_name = ? AND assignment_key = ? AND learning_day_key = ? AND student_name = ?
                    """,
                    (batch["school_name"], batch["assignment_key"], batch["learning_day_key"], result["student_name"]),
                ).fetchone()
                if review_result is None:
                    raise sqlite3.IntegrityError("saved review result could not be found")
                review_result_id = int(review_result[0])
                conn.execute("DELETE FROM review_attachments WHERE review_result_id = ?", (review_result_id,))
                for attachment in attachments_by_student.get(result["student_id"], []):
                    stored_name = f"{uuid.uuid4().hex}{attachment['suffix']}"
                    target_path = storage_root / stored_name
                    target_path.write_bytes(attachment["content"])
                    new_file_paths.append(target_path)
                    conn.execute(
                        """
                        INSERT INTO review_attachments (
                            review_result_id, upload_id, original_name, stored_name,
                            content_type, size_bytes, sha256, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            review_result_id,
                            normalized["upload_id"],
                            attachment["original_name"],
                            stored_name,
                            attachment["content_type"],
                            attachment["size"],
                            attachment["sha256"],
                            now,
                        ),
                    )
                ledger_status = map_result_status(result["status"])
                conn.execute(
                    """
                    INSERT INTO submissions (
                        submission_id, school_name, assignment_key, learning_day_key,
                        student_id, student_name, content_sha256, version, parent_submission_id,
                        status, upload_id, review_result_id, received_at, created_at,
                        client_version
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        submission_id,
                        batch["school_name"],
                        batch["assignment_key"],
                        batch["learning_day_key"],
                        result["student_id"],
                        result["student_name"],
                        content_sha256,
                        version,
                        parent_submission_id,
                        ledger_status,
                        normalized["upload_id"],
                        review_result_id,
                        now,
                        now,
                        str(normalized.get("client_version") or ""),
                    ),
                )
                receipts.append(
                    {
                        "submission_id": submission_id,
                        "receipt_no": submission_receipt_no(submission_id, now),
                        "status": ledger_status,
                        "version": version,
                        "content_sha256": content_sha256,
                        "received_at": now,
                        "parent_submission_id": parent_submission_id,
                    }
                )
                accepted_count += 1
            conn.commit()
    except Exception:
        for target_path in new_file_paths:
            try:
                target_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise

    for stored_name in replaced_file_names:
        old_path = _safe_stored_path(storage_root, stored_name)
        if old_path is not None and old_path.is_file():
            try:
                old_path.unlink()
            except OSError:
                pass

    # ==== v0.7.2 补做次数消费 begin ====
    _record_redo_attempts(
        assignment_policy_db_path,
        batch=batch,
        results=normalized["results"],
        upload_id=str(normalized["upload_id"] or ""),
    )
    # ==== v0.7.2 补做次数消费 end ====

    return {
        "accepted_count": accepted_count,
        "duplicate_count": duplicate_count,
        "overwritten_count": overwritten_count,
        "attachment_count": len(normalized["attachments"]),
        "receipt_no": str(receipts[0].get("receipt_no") or "") if receipts else "",
        "receipts": receipts,
    }


def assignment_key(row: sqlite3.Row) -> str:
    assignment_id = str(row["assignment_id"] or "").strip()
    assignment_name = str(row["assignment_name"] or "").strip()
    return assignment_id or assignment_name


def _list_student_notifications(
    accounts_database_path: Path | None,
    student_name: str,
    school_name: str,
) -> list[dict[str, Any]]:
    student_name = str(student_name or "").strip()
    school_name = str(school_name or "").strip()
    if not accounts_database_path or not accounts_database_path.is_file() or not student_name or not school_name:
        return []
    delivered_at = datetime.now(timezone.utc).isoformat()
    try:
        with sqlite3.connect(accounts_database_path) as conn:
            conn.row_factory = sqlite3.Row
            table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='dashboard_studentnotification'"
            ).fetchone()
            if not table:
                return []
            rows = conn.execute(
                """
                SELECT notification_id, assignment_key, assignment_name, message,
                       created_at, delivered_at, read_at
                FROM dashboard_studentnotification
                WHERE target_school_name = ? AND target_student_name = ? AND read_at IS NULL
                ORDER BY created_at DESC, id DESC
                LIMIT 50
                """,
                (school_name, student_name),
            ).fetchall()
            ids = [str(row["notification_id"]) for row in rows]
            if ids:
                placeholders = ",".join("?" for _ in ids)
                conn.execute(
                    f"UPDATE dashboard_studentnotification SET delivered_at = COALESCE(delivered_at, ?) WHERE notification_id IN ({placeholders})",
                    [delivered_at, *ids],
                )
                conn.commit()
    except sqlite3.Error:
        return []
    return [
        {
            "notification_id": str(row["notification_id"]),
            "assignment_key": str(row["assignment_key"] or ""),
            "assignment_name": str(row["assignment_name"] or ""),
            "message": str(row["message"] or ""),
            "created_at": str(row["created_at"] or ""),
        }
        for row in rows
    ]


def acknowledge_student_notifications(
    accounts_database_path: Path | None,
    student_name: str,
    school_name: str,
    notification_ids: list[str],
) -> int:
    student_name = str(student_name or "").strip()
    school_name = str(school_name or "").strip()
    ids = list(dict.fromkeys(str(item or "").strip() for item in notification_ids if str(item or "").strip()))[:50]
    if not accounts_database_path or not accounts_database_path.is_file() or not student_name or not school_name or not ids:
        return 0
    placeholders = ",".join("?" for _ in ids)
    read_at = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(accounts_database_path) as conn:
        cursor = conn.execute(
            f"""
            UPDATE dashboard_studentnotification
            SET delivered_at = COALESCE(delivered_at, ?), read_at = COALESCE(read_at, ?)
            WHERE target_school_name = ? AND target_student_name = ?
              AND notification_id IN ({placeholders})
            """,
            [read_at, read_at, school_name, student_name, *ids],
        )
        conn.commit()
        return int(cursor.rowcount or 0)


def list_daily_reminders(
    database_path: Path,
    source_ip: str,
    target_date: date | None = None,
    *,
    accounts_database_path: Path | None = None,
    student_name: str = "",
    school_name: str = "",
) -> dict[str, Any]:
    """Return assignment types this IP has submitted before, but not today."""
    source_ip = str(source_ip or "").strip()
    target_date = target_date or today_date()
    target_date_text = target_date.isoformat()
    notifications = _list_student_notifications(accounts_database_path, student_name, school_name)
    if not source_ip:
        return {
            "success": True,
            "date": target_date_text,
            "client_ip": source_ip,
            "has_missing": False,
            "missing_assignments": [],
            "notifications": notifications,
            "unread_count": len(notifications),
            "message": "missing client ip",
        }

    with sqlite3.connect(database_path) as conn:
        conn.row_factory = sqlite3.Row
        history_rows = conn.execute(
            """
            SELECT assignment_name, assignment_id, MAX(substr(checked_at, 1, 10)) AS last_submitted_date
            FROM review_results
            WHERE source_ip = ?
              AND substr(checked_at, 1, 10) < ?
              AND TRIM(assignment_name) != ''
            GROUP BY COALESCE(NULLIF(assignment_id, ''), assignment_name), assignment_name, assignment_id
            ORDER BY assignment_name
            """,
            (source_ip, target_date_text),
        ).fetchall()
        today_rows = conn.execute(
            """
            SELECT assignment_name, assignment_id
            FROM review_results
            WHERE source_ip = ?
              AND substr(checked_at, 1, 10) = ?
              AND TRIM(assignment_name) != ''
            GROUP BY COALESCE(NULLIF(assignment_id, ''), assignment_name), assignment_name, assignment_id
            """,
            (source_ip, target_date_text),
        ).fetchall()

    today_keys = {assignment_key(row) for row in today_rows}
    missing = []
    for row in history_rows:
        key = assignment_key(row)
        if key and key not in today_keys:
            missing.append(
                {
                    "assignment_name": str(row["assignment_name"] or "").strip(),
                    "assignment_id": str(row["assignment_id"] or "").strip(),
                    "last_submitted_date": str(row["last_submitted_date"] or ""),
                }
            )

    return {
        "success": True,
        "date": target_date_text,
        "client_ip": source_ip,
        "expected_count": len(history_rows),
        "submitted_today_count": len(today_rows),
        "has_missing": bool(missing),
        "missing_assignments": missing,
        "notifications": notifications,
        "unread_count": len(notifications),
        "message": "ok",
    }


def _issue_messages_from_json(value: Any) -> list[str]:
    try:
        issues = json.loads(str(value or "[]"))
    except json.JSONDecodeError:
        return []
    if not isinstance(issues, list):
        return []
    messages: list[str] = []
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        level = str(issue.get("level") or "").strip()
        message = str(issue.get("message") or "").strip()
        if not message:
            continue
        messages.append(f"{level}: {message}" if level else message)
    return messages


def status_note_for_row(row: sqlite3.Row) -> str:
    summary = str(row["summary"] or "").strip()
    issues = _issue_messages_from_json(row["issues_json"])
    if summary and issues:
        return f"{summary}\n问题：{'；'.join(issues[:5])}"
    if summary:
        return summary
    if issues:
        return f"问题：{'；'.join(issues[:5])}"
    return "云端已接收本地 Codex 自查结果，等待老师或云端智能体复评。"


def _teacher_feedback_by_record(
    database_path: Path | None,
    record_submissions: dict[int, tuple[str, int]],
) -> dict[int, dict[str, Any]]:
    if database_path is None or not database_path.is_file() or not record_submissions:
        return {}
    try:
        with sqlite3.connect(database_path) as conn:
            conn.row_factory = sqlite3.Row
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='dashboard_teacherfeedback'"
            ).fetchone()
            if not exists:
                return {}
            columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(dashboard_teacherfeedback)")}
            record_ids = list(record_submissions)
            submission_ids = [value[0] for value in record_submissions.values() if value[0]]
            placeholders = ",".join("?" for _ in record_ids)
            submission_clause = ""
            params: list[Any] = list(record_ids)
            if "submission_id" in columns and submission_ids:
                submission_placeholders = ",".join("?" for _ in submission_ids)
                submission_clause = f" OR current.submission_id IN ({submission_placeholders})"
                params.extend(submission_ids)
            override_column = "current.override_status" if "override_status" in columns else "''"
            teacher_score_column = "current.teacher_score" if "teacher_score" in columns else "NULL"
            ai_weight_column = "current.ai_weight_percent" if "ai_weight_percent" in columns else "NULL"
            final_score_column = "current.final_score" if "final_score" in columns else "NULL"
            rows = conn.execute(
                f"""
                SELECT current.review_record_id,
                       {"current.submission_id" if "submission_id" in columns else "''"} AS submission_id,
                       current.decision, {override_column} AS override_status,
                       current.comment, current.created_at,
                       {teacher_score_column} AS teacher_score,
                       {ai_weight_column} AS ai_weight_percent,
                       {final_score_column} AS final_score,
                       {"current.reviewer_id" if "reviewer_id" in columns else "NULL"} AS reviewer_id
                FROM dashboard_teacherfeedback AS current
                WHERE (current.review_record_id IN ({placeholders}){submission_clause})
                  AND NOT EXISTS (
                    SELECT 1 FROM dashboard_teacherfeedback AS newer
                    WHERE (
                        newer.review_record_id = current.review_record_id
                        OR ({"newer.submission_id = current.submission_id AND current.submission_id != ''" if "submission_id" in columns else "0"})
                    )
                      AND (newer.created_at > current.created_at OR (newer.created_at = current.created_at AND newer.id > current.id))
                  )
                """,
                params,
            ).fetchall()
            user_rows = {}
            auth_user_exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='auth_user'"
            ).fetchone()
            reviewer_ids = [int(row["reviewer_id"]) for row in rows if row["reviewer_id"] is not None]
            if auth_user_exists and reviewer_ids:
                reviewer_placeholders = ",".join("?" for _ in reviewer_ids)
                user_rows = {
                    int(row["id"]): str(row["username"] or "")
                    for row in conn.execute(
                        f"SELECT id, username FROM auth_user WHERE id IN ({reviewer_placeholders})",
                        reviewer_ids,
                    )
                }
                profile_exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='accounts_profile'"
                ).fetchone()
                if profile_exists:
                    for profile in conn.execute(
                        f"SELECT user_id, student_name FROM accounts_profile WHERE user_id IN ({reviewer_placeholders})",
                        reviewer_ids,
                    ):
                        display_name = str(profile["student_name"] or "").strip()
                        if display_name:
                            user_rows[int(profile["user_id"])] = display_name
    except sqlite3.Error:
        return {}
    submission_to_record = {
        submission[0]: record_id for record_id, submission in record_submissions.items() if submission[0]
    }
    result = {}
    for row in rows:
        record_id = submission_to_record.get(str(row["submission_id"] or ""), int(row["review_record_id"]))
        result[record_id] = {
            # Expose one canonical decision to both teacher and student clients.
            "decision": str(row["decision"] or ""),
            "comment": str(row["comment"] or ""),
            "created_at": str(row["created_at"] or ""),
            "reviewer": user_rows.get(int(row["reviewer_id"]), "") if row["reviewer_id"] is not None else "",
            "teacher_score": row["teacher_score"],
            "ai_weight_percent": row["ai_weight_percent"],
            "final_score": row["final_score"],
        }
    return result


def list_student_status(
    database_path: Path,
    student_id: str,
    limit: int = 50,
    teacher_feedback_db_path: Path | None = None,
    school_name: str = "",
) -> dict[str, Any]:
    student_id = str(student_id or "").strip()
    if not student_id:
        return {
            "ok": False,
            "success": False,
            "error_code": "MISSING_STUDENT_ID",
            "message": "student_id is required",
            "items": [],
        }
    limit = max(1, min(int(limit or 50), 200))
    with sqlite3.connect(database_path) as conn:
        conn.row_factory = sqlite3.Row
        school_name = str(school_name or "").strip()
        school_clause = " AND school_name = ?" if school_name else ""
        params: list[Any] = [student_id]
        if school_name:
            params.append(school_name)
        params.append(limit)
        rows = conn.execute(
            f"""
            SELECT id, upload_id, source, batch_id, class_name, assignment_name, assignment_id,
                   checked_at, task_start_date, task_end_date, student_id, student_name,
                   score, max_score, status, summary, issues_json, extra_json,
                   created_at, updated_at, reported_at, report_batch_id
            FROM review_results
            WHERE student_id = ?
              {school_clause}
            ORDER BY checked_at DESC, updated_at DESC, id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
        record_submissions = {}
        for row in rows:
            submission = conn.execute(
                "SELECT submission_id, version FROM submissions WHERE review_result_id = ? ORDER BY version DESC, id DESC LIMIT 1",
                (int(row["id"]),),
            ).fetchone()
            record_submissions[int(row["id"])] = (
                str(submission["submission_id"] or "") if submission else "",
                int(submission["version"] or 1) if submission else 1,
            )

    feedback_by_record = _teacher_feedback_by_record(teacher_feedback_db_path, record_submissions)
    items = []
    for row in rows:
        feedback = feedback_by_record.get(int(row["id"]))
        teacher_status = str(feedback.get("decision") if feedback else "none")
        teacher_note = str(feedback.get("comment") if feedback else "")
        submission_id, submission_version = record_submissions.get(int(row["id"]), ("", 1))
        items.append(
            {
                "id": row["id"],
                "submission_id": submission_id or str(row["id"]),
                "submission_version": submission_version,
                "version": submission_version,
                "upload_id": row["upload_id"],
                "source": row["source"],
                "batch_id": row["batch_id"],
                "class_name": row["class_name"],
                "assignment_name": row["assignment_name"],
                "assignment_id": row["assignment_id"] or "",
                "checked_at": row["checked_at"],
                "task_start_date": row["task_start_date"] or "",
                "task_end_date": row["task_end_date"] or "",
                "student_id": row["student_id"],
                "student_name": row["student_name"],
                "score": row["score"],
                "max_score": row["max_score"],
                "status": row["status"],
                "summary": row["summary"] or "",
                "teacher_status": teacher_status,
                "teacher_note": teacher_note,
                "teacher_updated_at": str(feedback.get("created_at") if feedback else ""),
                "teacher_reviewed_at": str(feedback.get("created_at") if feedback else ""),
                "teacher_reviewer": str(feedback.get("reviewer") if feedback else ""),
                "teacher_score": feedback.get("teacher_score") if feedback else None,
                "ai_weight_percent": feedback.get("ai_weight_percent") if feedback else None,
                "final_score": feedback.get("final_score") if feedback else None,
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "reported_at": row["reported_at"] or "",
                "report_batch_id": row["report_batch_id"] or "",
            }
        )
    return {
        "ok": True,
        "success": True,
        "student_id": student_id,
        "count": len(items),
        "items": items,
        "message": "ok",
    }


def make_json_response(status: int, data: dict[str, Any]) -> tuple[int, dict[str, str], bytes]:
    return status, {"Content-Type": "application/json; charset=utf-8"}, json.dumps(data, ensure_ascii=False).encode("utf-8")


class ReceiverHandler(BaseHTTPRequestHandler):
    server_version = "ReviewResultReceiver/1.0"

    def do_GET(self) -> None:
        parsed_url = urlparse(self.path)
        path = unquote(parsed_url.path)
        if path in {"/", "/api/health"}:
            self.respond(
                *make_json_response(
                    HTTPStatus.OK,
                    {
                        "success": True,
                        "service": "review-result-receiver",
                        "database": str(self.server.config.database_path),
                    },
                )
            )
            return
        if path == "/api/status":
            if not self.authorized():
                self.respond(
                    *make_json_response(
                        HTTPStatus.UNAUTHORIZED,
                        {"ok": False, "success": False, "error_code": "UNAUTHORIZED", "message": "invalid or missing token"},
                    )
                )
                return
            query = parse_qs(parsed_url.query)
            student_id = str((query.get("student_id") or [""])[0]).strip()
            school_name = str((query.get("school_name") or [""])[0]).strip()
            raw_limit = str((query.get("limit") or ["50"])[0]).strip()
            try:
                limit = int(raw_limit or "50")
            except ValueError:
                self.respond(
                    *make_json_response(
                        HTTPStatus.BAD_REQUEST,
                        {"ok": False, "success": False, "error_code": "INVALID_LIMIT", "message": "limit must be an integer"},
                    )
                )
                return
            result = list_student_status(
                self.server.config.database_path,
                student_id,
                limit,
                self.server.config.teacher_feedback_db_path,
                school_name,
            )
            status_code = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
            self.respond(*make_json_response(status_code, result))
            return
        if path == "/api/student-profile":
            if not self.authorized():
                self.respond(*make_json_response(HTTPStatus.UNAUTHORIZED, {"ok": False, "error_code": "UNAUTHORIZED", "message": "invalid or missing token"}))
                return
            query = parse_qs(parsed_url.query)
            try:
                result = bind_profile(
                    self.server.config.database_path,
                    str((query.get("student_name") or [""])[0]),
                    str((query.get("school_name") or [""])[0]),
                    str((query.get("recovery_code") or [""])[0]),
                )
            except ProfileSyncError as exc:
                self.respond(*make_json_response(HTTPStatus.FORBIDDEN if exc.code.endswith(("REQUIRED", "INVALID")) else HTTPStatus.BAD_REQUEST, {"ok": False, "error_code": exc.code, "message": str(exc)}))
                return
            self.respond(*make_json_response(HTTPStatus.OK, {"ok": True, "success": True, **result}))
            return
        if path.startswith("/api/v1/"):
            self.handle_v1_get(path, parse_qs(parsed_url.query))
            return
        if path == "/api/daily-reminders":
            if not self.authorized():
                self.respond(
                    *make_json_response(
                        HTTPStatus.UNAUTHORIZED,
                        {"success": False, "error_code": "UNAUTHORIZED", "message": "invalid or missing token"},
                    )
                )
                return
            query = parse_qs(parsed_url.query)
            student_name = str((query.get("student_name") or query.get("student_id") or [""])[0]).strip()
            school_name = str((query.get("school_name") or [""])[0]).strip()
            date_text = str((query.get("date") or [""])[0]).strip()
            target_date = today_date()
            if date_text:
                try:
                    target_date = date.fromisoformat(date_text)
                except ValueError:
                    self.respond(
                        *make_json_response(
                            HTTPStatus.BAD_REQUEST,
                            {"success": False, "error_code": "INVALID_DATE", "message": "date must be YYYY-MM-DD"},
                        )
                    )
                    return
            self.respond(
                *make_json_response(
                    HTTPStatus.OK,
                    list_daily_reminders(
                        self.server.config.database_path,
                        self.request_client_ip(),
                        target_date,
                        accounts_database_path=self.server.config.teacher_feedback_db_path,
                        student_name=student_name,
                        school_name=school_name,
                    ),
                )
            )
            return
        if path.startswith("/api/submissions/"):
            if not self.authorized():
                self.respond(
                    *make_json_response(
                        HTTPStatus.UNAUTHORIZED,
                        {"ok": False, "success": False, "error_code": "UNAUTHORIZED", "message": "invalid or missing token"},
                    )
                )
                return
            submission_id = path[len("/api/submissions/"):].strip().rstrip("/")
            if not submission_id:
                self.respond(
                    *make_json_response(
                        HTTPStatus.BAD_REQUEST,
                        {"ok": False, "success": False, "error_code": "MISSING_SUBMISSION_ID", "message": "submission_id is required"},
                    )
                )
                return
            submission = get_submission_status(self.server.config.database_path, submission_id)
            if submission is None:
                self.respond(
                    *make_json_response(
                        HTTPStatus.NOT_FOUND,
                        {"ok": False, "success": False, "error_code": "SUBMISSION_NOT_FOUND", "message": "submission not found"},
                    )
                )
                return
            self.respond(
                *make_json_response(
                    HTTPStatus.OK,
                    {"ok": True, "success": True, "submission": submission, "message": "ok"},
                )
            )
            return
        # ==== doubao authoritative_timer begin ====
        if path == "/api/learning-sessions" or path.startswith("/api/learning-sessions/"):
            self.handle_learning_session_get(parsed_url)
            return
        # ==== doubao authoritative_timer end ====
        self.respond(*make_json_response(HTTPStatus.NOT_FOUND, {"success": False, "error_code": "NOT_FOUND", "message": "not found"}))

    def do_POST(self) -> None:
        path = unquote(urlparse(self.path).path)
        if path == "/api/resubmit-request":
            self.handle_resubmit_request()
            return
        if path.startswith("/api/v1/"):
            self.handle_v1_post(path, parse_qs(urlparse(self.path).query))
            return
        if path == "/api/student-profile":
            if not self.authorized():
                self.respond(*make_json_response(HTTPStatus.UNAUTHORIZED, {"ok": False, "error_code": "UNAUTHORIZED", "message": "invalid or missing token"}))
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > MAX_REQUEST_BYTES:
                    raise ProfileSyncError(
                        "INVALID_PAYLOAD",
                        f"档案同步内容超过上限（{MAX_REQUEST_BYTES // (1024 * 1024)} MB），"
                        "请确认不是重复上传了整份课程记录。",
                    )
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(payload, dict):
                    raise ProfileSyncError("INVALID_PAYLOAD", "档案同步内容必须是 JSON 对象。")
                action = str(payload.get("action") or "bind")
                if action == "avatar":
                    result = save_avatar(
                        self.server.config.database_path,
                        str(payload.get("student_name") or ""),
                        str(payload.get("school_name") or ""),
                        str(payload.get("recovery_code") or ""),
                        payload.get("avatar_data_url"),
                    )
                elif action == "sync-windows":
                    result = save_answer_windows(
                        self.server.config.database_path,
                        str(payload.get("student_name") or ""),
                        str(payload.get("school_name") or ""),
                        str(payload.get("recovery_code") or ""),
                        payload.get("answer_windows"),
                    )
                elif action == "sync":
                    result = save_snapshot(
                        self.server.config.database_path,
                        str(payload.get("student_name") or ""),
                        str(payload.get("school_name") or ""),
                        str(payload.get("recovery_code") or ""),
                        payload.get("snapshot"),
                    )
                else:
                    result = bind_profile(
                        self.server.config.database_path,
                        str(payload.get("student_name") or ""),
                        str(payload.get("school_name") or ""),
                        str(payload.get("recovery_code") or ""),
                    )
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, {"ok": False, "error_code": "INVALID_PAYLOAD", "message": str(exc)}))
                return
            except ProfileSyncError as exc:
                self.respond(*make_json_response(HTTPStatus.FORBIDDEN if exc.code.endswith(("REQUIRED", "INVALID")) else HTTPStatus.BAD_REQUEST, {"ok": False, "error_code": exc.code, "message": str(exc)}))
                return
            self.respond(*make_json_response(HTTPStatus.OK, {"ok": True, "success": True, **result}))
            return
        if path == "/api/notifications/ack":
            if not self.authorized():
                self.respond(*make_json_response(HTTPStatus.UNAUTHORIZED, {"success": False, "error_code": "UNAUTHORIZED", "message": "invalid or missing token"}))
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 0 or length > 64 * 1024:
                    raise ValueError("invalid content length")
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                notification_ids = payload.get("notification_ids") or []
                if not isinstance(notification_ids, list):
                    raise ValueError("notification_ids must be a list")
                updated = acknowledge_student_notifications(
                    self.server.config.teacher_feedback_db_path,
                    str(payload.get("student_name") or payload.get("student_id") or ""),
                    str(payload.get("school_name") or ""),
                    notification_ids,
                )
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, {"success": False, "error_code": "INVALID_PAYLOAD", "message": str(exc)}))
                return
            self.respond(*make_json_response(HTTPStatus.OK, {"success": True, "acknowledged_count": updated, "message": "ok"}))
            return
        if path == "/api/assignments/close":
            self.handle_close_assignment()
            return
        # ==== doubao authoritative_timer begin ====
        if path == "/api/learning-sessions" or path.startswith("/api/learning-sessions/"):
            self.handle_learning_session_post()
            return
        # ==== doubao authoritative_timer end ====
        if path != "/api/review-results":
            self.respond(*make_json_response(HTTPStatus.NOT_FOUND, {"success": False, "error_code": "NOT_FOUND", "message": "not found"}))
            return
        if not self.authorized():
            self.respond(
                *make_json_response(
                    HTTPStatus.UNAUTHORIZED,
                    {"success": False, "error_code": "UNAUTHORIZED", "message": "invalid or missing token"},
                )
            )
            return
        if "application/json" not in str(self.headers.get("Content-Type", "")):
            self.respond(
                *make_json_response(
                    HTTPStatus.BAD_REQUEST,
                    {"success": False, "error_code": "INVALID_PAYLOAD", "message": "Content-Type must be application/json"},
                )
            )
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0 or length > MAX_REQUEST_BODY_BYTES:
                self.respond(
                    *make_json_response(
                        HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                        {
                            "success": False,
                            "error_code": "PAYLOAD_TOO_LARGE",
                            "message": "request body exceeds the 110MB limit",
                        },
                    )
                )
                return
            payload = require_teacher_confirmation(json.loads(self.rfile.read(length).decode("utf-8")))
            stats = save_payload(
                self.server.config.database_path,
                payload,
                self.request_client_ip(),
                self.server.config.submission_files_dir,
                self.server.config.teacher_feedback_db_path,
                learning_db_path=self._timer_db_path(),
            )
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, {"success": False, "error_code": "INVALID_PAYLOAD", "message": f"invalid JSON: {exc}"}))
            return
        except WatchTimeInsufficientError as exc:
            # prof-batch2 第 1 项：时长不够拒绝提交，返回 diagnose() 同形 blocker。
            self.respond(
                *make_json_response(
                    HTTPStatus.FORBIDDEN,
                    {"success": False, "error_code": "WATCH_TIME_INSUFFICIENT", "blocker": exc.blocker, "message": str(exc)},
                )
            )
            return
        except AssignmentClosedError as exc:
            self.respond(
                *make_json_response(
                    HTTPStatus.GONE,
                    {
                        "success": False,
                        "error_code": "ASSIGNMENT_CLOSED",
                        "message": user_message_for_closed_assignment(str(exc)),
                    },
                )
            )
            return
        except AssignmentPolicyError as exc:
            self.respond(
                *make_json_response(
                    HTTPStatus.GONE if exc.error_code in {"ASSIGNMENT_CLOSED", "ASSIGNMENT_DEADLINE_PASSED"} else HTTPStatus.FORBIDDEN,
                    {"success": False, "error_code": exc.error_code, "message": str(exc)},
                )
            )
            return
        except SubmissionConflictError as exc:
            self.respond(
                *make_json_response(
                    HTTPStatus.CONFLICT,
                    {"success": False, "error_code": "SUBMISSION_CONFLICT", "message": str(exc)},
                )
            )
            return
        except PayloadValidationError as exc:
            self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, {"success": False, "error_code": "INVALID_PAYLOAD", "message": str(exc)}))
            return
        except ValueError as exc:
            self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, {"success": False, "error_code": "INVALID_PAYLOAD", "message": str(exc)}))
            return
        except sqlite3.IntegrityError as exc:
            self.respond(
                *make_json_response(
                    HTTPStatus.CONFLICT,
                    {"success": False, "error_code": "DATABASE_CONFLICT", "message": str(exc)},
                )
            )
            return

        submitted_receipts = stats.get("receipts", [])
        self.respond(
            *make_json_response(
                HTTPStatus.OK,
                {
                    "success": True,
                    "ok": True,
                    "upload_id": str(payload.get("upload_id", "")),
                    "accepted_count": stats["accepted_count"],
                    "duplicate_count": stats["duplicate_count"],
                    "overwritten_count": stats["overwritten_count"],
                    "attachment_count": stats["attachment_count"],
                    "receipt_no": str((submitted_receipts[0] or {}).get("receipt_no") or "") if submitted_receipts else "",
                    "receipts": submitted_receipts,
                    "message": "ok",
                },
            )
        )

    def handle_close_assignment(self) -> None:
        if not self.admin_authorized():
            self.respond(
                *make_json_response(
                    HTTPStatus.UNAUTHORIZED,
                    {"success": False, "error_code": "UNAUTHORIZED", "message": "invalid or missing admin token"},
                )
            )
            return
        if "application/json" not in str(self.headers.get("Content-Type", "")):
            self.respond(
                *make_json_response(
                    HTTPStatus.BAD_REQUEST,
                    {"success": False, "error_code": "INVALID_PAYLOAD", "message": "Content-Type must be application/json"},
                )
            )
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise PayloadValidationError("payload must be a JSON object")
            assignment_id = str(payload.get("assignment_id") or "").strip()
            if assignment_id:
                result = close_assignment(
                    self.server.config.database_path,
                    school_name=str(payload.get("school_name") or ""),
                    assignment_name=str(payload.get("assignment_name") or ""),
                    assignment_id=assignment_id,
                    closed_by=str(payload.get("closed_by") or "reporter"),
                    note=str(payload.get("note") or ""),
                    delete_results=payload.get("delete_results") is not False,
                )
            else:
                closed = close_assignments_by_name(
                    self.server.config.database_path,
                    school_name=str(payload.get("school_name") or ""),
                    assignment_name=str(payload.get("assignment_name") or ""),
                    closed_by=str(payload.get("closed_by") or "reporter"),
                    note=str(payload.get("note") or ""),
                    delete_results=payload.get("delete_results") is not False,
                )
                result = {"closed_count": len(closed), "closed_assignments": closed}
        except json.JSONDecodeError as exc:
            self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, {"success": False, "error_code": "INVALID_PAYLOAD", "message": f"invalid JSON: {exc}"}))
            return
        except PayloadValidationError as exc:
            self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, {"success": False, "error_code": "INVALID_PAYLOAD", "message": str(exc)}))
            return

        self.respond(*make_json_response(HTTPStatus.OK, {"success": True, **result, "message": "closed"}))

    # ==== doubao authoritative_timer begin ===
    # ==== v0.6.0 学生流程 API begin ====
    def _v1_unavailable(self) -> None:
        self.respond(*make_json_response(HTTPStatus.SERVICE_UNAVAILABLE, {
            "ok": False, "success": False, "error": {"code": "SERVER_TEMPORARILY_UNAVAILABLE", "message": "student flow module unavailable"},
            "api_version": "v1",
        }))

    def _v1_paths(self) -> dict[str, Any]:
        config = self.server.config
        return {
            "review_db": config.database_path,
            "django_db": config.teacher_feedback_db_path,
            "learning_db": Path(config.database_path).parent / "learning_sessions.db",
        }

    def _v1_query(self, query: dict[str, list[str]]) -> dict[str, str]:
        return {key: str((values or [""])[0]).strip() for key, values in query.items()}

    def handle_v1_get(self, path: str, query: dict[str, list[str]]) -> None:
        if _student_flow is None:
            self._v1_unavailable()
            return
        if path == "/api/v1/contract":
            self.respond(*make_json_response(HTTPStatus.OK, _student_flow.envelope({
                "api_version": _student_flow.API_VERSION,
                "error_codes": _student_flow.ERROR_MESSAGES,
                "answer_window_minutes": {"default": _student_flow.DEFAULT_ANSWER_MINUTES,
                                          "min": _student_flow.MIN_ANSWER_MINUTES,
                                          "max": _student_flow.MAX_ANSWER_MINUTES},
            })))
            return
        if not self.authorized():
            self.respond(*make_json_response(HTTPStatus.UNAUTHORIZED, _student_flow.failure("UNAUTHORIZED", message="invalid or missing token")))
            return
        params = self._v1_query(query)
        paths = self._v1_paths()
        student_id = params.get("student_id", "")
        school_name = params.get("school_name", "")
        student_name = params.get("student_name", "") or student_id
        assignment_key = params.get("assignment_key", "")
        day_key = params.get("learning_day", params.get("learning_day_key", ""))
        video_id = params.get("video_id", "")

        if path == "/api/v1/answer-window":
            if not student_id or not assignment_key:
                self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, _student_flow.failure("INVALID_PAYLOAD", message="student_id 与 assignment_key 必填")))
                return
            window = _student_flow.get_answer_window(
                paths["review_db"], student_id=student_id,
                assignment_key=assignment_key, learning_day_key=day_key, video_id=video_id,
            )
            self.respond(*make_json_response(HTTPStatus.OK, _student_flow.envelope({"answer_window": window})))
            return

        if path == "/api/v1/diagnosis":
            if not student_id or not assignment_key:
                self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, _student_flow.failure("INVALID_PAYLOAD", message="student_id 与 assignment_key 必填")))
                return
            result = _student_flow.diagnose(
                review_db=paths["review_db"], django_db=paths["django_db"], learning_db=paths["learning_db"],
                student_id=student_id, school_name=school_name, student_name=student_name,
                assignment_key=assignment_key, learning_day_key=day_key,
            )
            self.respond(*make_json_response(HTTPStatus.OK, _student_flow.envelope(result)))
            return

        if path == "/api/v1/tracking":
            if not student_id or not assignment_key:
                self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, _student_flow.failure("INVALID_PAYLOAD", message="student_id 与 assignment_key 必填")))
                return
            result = _student_flow.tracking(
                review_db=paths["review_db"], django_db=paths["django_db"],
                student_id=student_id, school_name=school_name, student_name=student_name,
                assignment_key=assignment_key, learning_day_key=day_key,
            )
            self.respond(*make_json_response(HTTPStatus.OK, _student_flow.envelope(result)))
            return

        if path == "/api/v1/redo-tasks":
            result = _student_flow.redo_tasks(
                review_db=paths["review_db"], django_db=paths["django_db"],
                student_id=student_id, school_name=school_name, student_name=student_name,
            )
            self.respond(*make_json_response(HTTPStatus.OK, _student_flow.envelope(result)))
            return

        if path == "/api/v1/grade":
            if not student_id or not assignment_key:
                self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, _student_flow.failure("INVALID_PAYLOAD", message="student_id 与 assignment_key 必填")))
                return
            result = _student_flow.grade(
                review_db=paths["review_db"], django_db=paths["django_db"],
                student_id=student_id, school_name=school_name, student_name=student_name,
                assignment_key=assignment_key, learning_day_key=day_key,
            )
            self.respond(*make_json_response(HTTPStatus.OK, _student_flow.envelope(result)))
            return

        # ==== v0.7.0 换机恢复 begin ====
        if path == "/api/v1/profile/export":
            result = _student_flow.profile_export(
                review_db=paths["review_db"], django_db=paths["django_db"], learning_db=paths["learning_db"],
                student_id=student_id, school_name=school_name, student_name=student_name,
            )
            self.respond(*make_json_response(HTTPStatus.OK, _student_flow.envelope({"profile": result})))
            return
        # ==== v0.7.0 换机恢复 end ====

        # ==== v0.7.1 学生端复盘中心 begin ====
        if path in {"/api/v1/wrong-book", "/api/v1/weak-points", "/api/v1/calendar", "/api/v1/score-trend"}:
            self._handle_review_hub(path, params)
            return
        # ==== v0.7.1 学生端复盘中心 end ====

        self.respond(*make_json_response(HTTPStatus.NOT_FOUND, _student_flow.failure("NOT_FOUND", message="unknown v1 endpoint")))

    # ==== v0.7.1 学生端复盘中心 begin ====
    def _handle_review_hub(self, path: str, params: dict[str, str]) -> None:
        """学生端四张复盘表（错题本 / 薄弱点 / 学习日历 / 成绩趋势）。

        四条接口都是只读聚合，服务端不落任何状态；「已掌握」标记在 v0.7.2
        改走下面单独的 POST（只写 dashboard_masteredissue 一张表）。任何计算异常
        都退化成带 ``data_error`` 的空结果，而不是 500 — 复盘算不出来不该拦住
        学生交作业。
        """
        if _review_hub is None:
            self._v1_unavailable()
            return
        student_id = params.get("student_id", "")
        school_name = params.get("school_name", "")
        student_name = params.get("student_name", "") or student_id
        if not student_id and not (school_name and student_name):
            self.respond(*make_json_response(
                HTTPStatus.BAD_REQUEST,
                _student_flow.failure("INVALID_PAYLOAD", message="student_id 或 school_name + student_name 必填"),
            ))
            return
        paths = self._v1_paths()
        identity = {
            "student_id": student_id,
            "school_name": school_name,
            "student_name": student_name,
        }
        try:
            if path == "/api/v1/wrong-book":
                limit = params.get("limit", "")
                data = _review_hub.wrong_book(
                    review_db=paths["review_db"],
                    django_db=paths["django_db"],
                    limit=int(limit) if limit.isdigit() else _review_hub.WRONG_BOOK_LIMIT,
                    **identity,
                )
            elif path == "/api/v1/weak-points":
                data = _review_hub.weak_points(review_db=paths["review_db"], **identity)
            elif path == "/api/v1/calendar":
                data = _review_hub.calendar(
                    review_db=paths["review_db"],
                    learning_db=paths["learning_db"],
                    month=params.get("month", ""),
                    **identity,
                )
            else:
                data = _review_hub.score_trend(
                    review_db=paths["review_db"],
                    django_db=paths["django_db"],
                    **identity,
                )
        except Exception:
            data = {"data_error": "复盘数据暂时不可用，请稍后再试。", "items": [], "topics": [], "points": []}
        data["identity"] = identity
        self.respond(*make_json_response(HTTPStatus.OK, _student_flow.envelope(data)))

    # ==== v0.7.1 学生端复盘中心 end ====

    # ==== v0.7.2 错题已掌握 begin ====
    def _handle_mastered_issue(self) -> None:
        """POST /api/v1/wrong-book/mastered：写入 / 撤销一条「已掌握」标记。

        这是全服务「只读」原则的唯一例外，只增删 ``dashboard_masteredissue``
        一张表。表缺了、库只读、库损坏都回 503 + 明确错误码，前端据此把标记
        留在本机，而不是让整页错题本 500。
        """
        if _review_hub is None:
            self._v1_unavailable()
            return
        payload = self._timer_read_json_body() if hasattr(self, "_timer_read_json_body") else None
        if payload is None:
            return
        student_id = str(payload.get("student_id") or "").strip()
        school_name = str(payload.get("school_name") or "").strip()
        student_name = str(payload.get("student_name") or "").strip() or student_id
        if not student_id and not (school_name and student_name):
            self.respond(*make_json_response(
                HTTPStatus.BAD_REQUEST,
                _student_flow.failure("INVALID_PAYLOAD", message="student_id 或 school_name + student_name 必填"),
            ))
            return
        raw_mastered = payload.get("mastered", True)
        if isinstance(raw_mastered, str):
            mastered = raw_mastered.strip().lower() not in {"false", "0", "no", ""}
        else:
            mastered = bool(raw_mastered)
        try:
            outcome = _review_hub.set_mastered(
                self._v1_paths()["django_db"],
                student_id=student_id,
                school_name=school_name,
                student_name=student_name,
                assignment_key=str(payload.get("assignment_key") or ""),
                issue_key=str(payload.get("issue_key") or ""),
                issue_message=str(payload.get("issue_message") or ""),
                mastered=mastered,
            )
        except Exception:
            outcome = {"ok": False, "reason": "db_error", "issue_key": ""}
        if not outcome.get("ok"):
            reason = str(outcome.get("reason") or "")
            if reason in {"no_identity", "no_assignment", "no_issue_key"}:
                self.respond(*make_json_response(
                    HTTPStatus.BAD_REQUEST,
                    _student_flow.failure("INVALID_PAYLOAD", message="assignment_key 与 issue_key（或 issue_message）必填"),
                ))
                return
            self.respond(*make_json_response(HTTPStatus.SERVICE_UNAVAILABLE, {
                **_student_flow.failure("MASTERED_UNAVAILABLE", message="「已掌握」暂时存不到服务端，先记在本机。"),
                "reason": reason,
                "mastered": False,
                "issue_key": str(outcome.get("issue_key") or ""),
            }))
            return
        self.respond(*make_json_response(HTTPStatus.OK, _student_flow.envelope({
            "mastered": mastered,
            "issue_key": str(outcome.get("issue_key") or ""),
        })))
    # ==== v0.7.2 错题已掌握 end ====

    def handle_v1_post(self, path: str, query: dict[str, list[str]]) -> None:
        if _student_flow is None:
            self._v1_unavailable()
            return
        if not self.authorized():
            self.respond(*make_json_response(HTTPStatus.UNAUTHORIZED, _student_flow.failure("UNAUTHORIZED", message="invalid or missing token")))
            return
        # ==== v0.7.0 换机恢复 begin ====
        if path == "/api/v1/profile/restore":
            payload = self._timer_read_json_body() if hasattr(self, "_timer_read_json_body") else None
            if payload is None:
                return
            if not isinstance(payload, dict):
                self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, _student_flow.failure("INVALID_PAYLOAD", message="请求体必须是 JSON 对象")))
                return
            bundle = payload.get("bundle")
            device_state = payload.get("device_state")
            if not isinstance(bundle, dict) or not bundle:
                self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, _student_flow.failure("INVALID_PAYLOAD", message="bundle 必填，且必须是档案对象")))
                return
            if device_state is not None and not isinstance(device_state, dict):
                self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, _student_flow.failure("INVALID_PAYLOAD", message="device_state 必须是对象")))
                return
            result = _student_flow.profile_restore(bundle=bundle, device_state=device_state or {})
            self.respond(*make_json_response(HTTPStatus.OK, _student_flow.envelope({"restore": result})))
            return
        # ==== v0.7.0 换机恢复 end ====
        # ==== v0.7.2 错题已掌握 begin ====
        if path == "/api/v1/wrong-book/mastered":
            self._handle_mastered_issue()
            return
        # ==== v0.7.2 错题已掌握 end ====
        # ==== 0.15.0 camera watch (C track) begin ====
        if path in {"/api/v1/watch-evidence", "/api/v1/watch-evidence/consent",
                    "/api/v1/watch-evidence/status", "/api/v1/watch-evidence/state"}:
            self._handle_watch_evidence(path)
            return
        # ==== 0.15.0 camera watch (C track) end ====
        if path != "/api/v1/answer-window":
            self.respond(*make_json_response(HTTPStatus.NOT_FOUND, _student_flow.failure("NOT_FOUND", message="unknown v1 endpoint")))
            return
        payload = self._timer_read_json_body() if hasattr(self, "_timer_read_json_body") else None
        if payload is None:
            return
        student_id = str(payload.get("student_id") or "").strip()
        assignment_key = str(payload.get("assignment_key") or "").strip()
        if not student_id or not assignment_key:
            self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, _student_flow.failure("INVALID_PAYLOAD", message="student_id 与 assignment_key 必填")))
            return
        try:
            window = _student_flow.open_answer_window(
                self._v1_paths()["review_db"],
                student_id=student_id,
                assignment_key=assignment_key,
                school_name=str(payload.get("school_name") or ""),
                learning_day_key=str(payload.get("learning_day_key") or payload.get("learning_day") or ""),
                video_id=str(payload.get("video_id") or ""),
                task_version=int(payload.get("task_version") or 0),
                limit_minutes=payload.get("limit_minutes", _student_flow.DEFAULT_ANSWER_MINUTES),
            )
        except ValueError as exc:
            self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, _student_flow.failure("INVALID_PAYLOAD", message=str(exc))))
            return
        self.respond(*make_json_response(HTTPStatus.OK, _student_flow.envelope({"answer_window": window})))
    # ==== v0.6.0 学生流程 API end ====

    # ==== 0.15.0 摄像头监测（C 轨） begin ====
    def _watch_data_dir(self) -> Path:
        return Path(self.server.config.database_path).parent

    def _handle_watch_evidence(self, path: str) -> None:
        """摄像头监测接口：状态拉取 / 同意 / 上报状态 / 上传照片。

        走现有设备令牌鉴权（与心跳同一套）；照片校验（开关/同意/会话归属）
        全部在 watch_evidence 里做，本方法只做路由与错误码映射。
        老客户端不调这些接口，行为完全不受影响。
        """
        if _watch_evidence is None:
            self.respond(*make_json_response(
                HTTPStatus.SERVICE_UNAVAILABLE,
                _student_flow.failure("WATCH_UNAVAILABLE", message="摄像头监测模块不可用")))
            return
        payload = self._timer_read_json_body() if hasattr(self, "_timer_read_json_body") else None
        if payload is None:
            return
        if not isinstance(payload, dict):
            self.respond(*make_json_response(
                HTTPStatus.BAD_REQUEST,
                _student_flow.failure("INVALID_PAYLOAD", message="请求体必须是 JSON 对象")))
            return
        data_dir = self._watch_data_dir()
        student_id = str(payload.get("student_id") or "").strip()
        if not student_id:
            self.respond(*make_json_response(
                HTTPStatus.BAD_REQUEST,
                _student_flow.failure("INVALID_PAYLOAD", message="student_id 必填")))
            return
        try:
            if path == "/api/v1/watch-evidence/status":
                config = _watch_evidence.load_config(data_dir)
                consent = _watch_evidence.get_consent(_watch_evidence.db_path(data_dir), student_id)
                self.respond(*make_json_response(HTTPStatus.OK, _student_flow.envelope({
                    "watch_monitor": {
                        "enabled": _watch_evidence.is_monitoring_enabled(
                            config, str(payload.get("course_key") or "") or None),
                        "consented": bool(consent.get("granted")),
                        "consent_text_version": _watch_evidence.CONSENT_TEXT_VERSION,
                        "capture_interval_seconds": int(config["capture_interval_seconds"]),
                        "capture_warning_seconds": int(config["capture_warning_seconds"]),
                        "absence_grace_seconds": int(config["absence_grace_seconds"]),
                        "retention_days": int(config["retention_days"]),
                    },
                })))
                return
            if path == "/api/v1/watch-evidence/consent":
                granted = payload.get("granted")
                if not isinstance(granted, bool):
                    self.respond(*make_json_response(
                        HTTPStatus.BAD_REQUEST,
                        _student_flow.failure("INVALID_PAYLOAD", message="granted 必须是 true/false")))
                    return
                consent = _watch_evidence.record_consent(
                    _watch_evidence.db_path(data_dir), student_id, granted,
                    text_version=str(payload.get("text_version") or _watch_evidence.CONSENT_TEXT_VERSION))
                self.respond(*make_json_response(
                    HTTPStatus.OK, _student_flow.envelope({"consent": consent})))
                return
            if path == "/api/v1/watch-evidence/state":
                session_id = str(payload.get("session_id") or "").strip()
                state = str(payload.get("monitoring_state") or "").strip()
                if not session_id or state not in _watch_evidence.MONITORING_STATES:
                    self.respond(*make_json_response(
                        HTTPStatus.BAD_REQUEST,
                        _student_flow.failure("INVALID_PAYLOAD", message="session_id 与合法的 monitoring_state 必填")))
                    return
                owner = _watch_evidence.session_owner(data_dir / "learning_sessions.db", session_id)
                if owner is None:
                    self.respond(*make_json_response(
                        HTTPStatus.NOT_FOUND,
                        _student_flow.failure("SESSION_NOT_FOUND", message="学习会话不存在")))
                    return
                if owner != student_id:
                    self.respond(*make_json_response(
                        HTTPStatus.FORBIDDEN,
                        _student_flow.failure("FORBIDDEN", message="会话不属于该学生")))
                    return
                _watch_evidence.record_session_state(
                    _watch_evidence.db_path(data_dir), session_id, student_id, state,
                    str(payload.get("detail") or ""))
                self.respond(*make_json_response(
                    HTTPStatus.OK, _student_flow.envelope(
                        {"monitoring_state": state, "session_id": session_id})))
                return
            # POST /api/v1/watch-evidence：上传一张照片（JSON + base64 JPEG）。
            session_id = str(payload.get("session_id") or "").strip()
            jpeg_b64 = payload.get("jpeg_base64")
            if not session_id or not isinstance(jpeg_b64, str) or not jpeg_b64:
                self.respond(*make_json_response(
                    HTTPStatus.BAD_REQUEST,
                    _student_flow.failure("INVALID_PAYLOAD", message="session_id 与 jpeg_base64 必填")))
                return
            try:
                jpeg_bytes = base64.b64decode(jpeg_b64, validate=True)
            except (binascii.Error, ValueError):
                self.respond(*make_json_response(
                    HTTPStatus.BAD_REQUEST,
                    _student_flow.failure("INVALID_PAYLOAD", message="jpeg_base64 不是合法的 base64")))
                return
            try:
                position = float(payload.get("position_seconds") or 0)
            except (TypeError, ValueError):
                position = 0.0
            row = _watch_evidence.store_evidence(
                data_dir=data_dir, student_id=student_id, session_id=session_id,
                video_key=str(payload.get("video_key") or ""),
                captured_at=str(payload.get("captured_at") or ""),
                position_seconds=position, jpeg_bytes=jpeg_bytes,
                face_present=bool(payload.get("face_present")),
                course_key=str(payload.get("course_key") or "") or None)
            # 拍到人脸的一张就是“摄像头可用 + 在场”的活证据：会话状态记 ok。
            if row.get("face_present"):
                _watch_evidence.record_session_state(
                    _watch_evidence.db_path(data_dir), session_id, student_id, "ok")
            self.respond(*make_json_response(
                HTTPStatus.OK, _student_flow.envelope({"evidence": row})))
        except _watch_evidence.WatchEvidenceError as exc:
            status = {
                "MONITORING_DISABLED": HTTPStatus.FORBIDDEN,
                "NO_CONSENT": HTTPStatus.FORBIDDEN,
                "FORBIDDEN": HTTPStatus.FORBIDDEN,
                "SESSION_NOT_FOUND": HTTPStatus.NOT_FOUND,
                "PAYLOAD_TOO_LARGE": HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
            }.get(exc.code, HTTPStatus.BAD_REQUEST)
            self.respond(*make_json_response(
                status, _student_flow.failure(exc.code, message=exc.message)))
    # ==== 0.15.0 摄像头监测（C 轨） end ====

    def _timer_db_path(self) -> Path:
        return Path(self.server.config.database_path).parent / "learning_sessions.db"

    def _timer_thresholds(self) -> tuple[float, float]:
        cfg = self.server.config
        gap = float(getattr(cfg, "heartbeat_gap_threshold_seconds", 15.0))
        skew = float(getattr(cfg, "clock_skew_tolerance_seconds", 120.0))
        return gap, skew

    def _timer_any_authorized(self) -> bool:
        # 学生 token 或 admin token 都视为已通过认证；
        # 具体能否写某会话由归属检查（403）决定。
        return self.authorized() or self.admin_authorized()

    def _timer_read_json_body(self) -> dict[str, Any] | None:
        if "application/json" not in str(self.headers.get("Content-Type", "")):
            self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, {"success": False, "error_code": "INVALID_PAYLOAD", "message": "Content-Type must be application/json"}))
            return None
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        if length > 1024 * 1024:
            self.respond(*make_json_response(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"success": False, "error_code": "PAYLOAD_TOO_LARGE", "message": "timer request body too large"}))
            return None
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, {"success": False, "error_code": "INVALID_PAYLOAD", "message": f"invalid JSON: {exc}"}))
            return None
        if not isinstance(payload, dict):
            self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, {"success": False, "error_code": "INVALID_PAYLOAD", "message": "payload must be a JSON object"}))
            return None
        return payload

    def _timer_legacy_response(self) -> None:
        self.respond(*make_json_response(HTTPStatus.OK, {
            "success": False,
            "compatible": True,
            "legacy_mode": "no_session",
            "eligible_unverified": False,
            "error_code": "LEGACY_NO_SESSION",
            "message": "client does not report a session_id; learning time is unverified",
        }))

    def handle_learning_session_post(self) -> None:
        path = unquote(urlparse(self.path).path).strip("/")
        parts = path.split("/") if path else []
        if _timer_store is None:
            self.respond(*make_json_response(HTTPStatus.SERVICE_UNAVAILABLE, {"success": False, "error_code": "TIMER_UNAVAILABLE", "message": "timer store module unavailable"}))
            return
        if len(parts) == 2:
            self._timer_create_session()
            return
        if len(parts) < 3 or not parts[2]:
            self.respond(*make_json_response(HTTPStatus.NOT_FOUND, {"success": False, "error_code": "NOT_FOUND", "message": "not found"}))
            return
        sid = parts[2]
        action = parts[3] if len(parts) >= 4 else ""
        # 旧客户端：POST /api/learning-sessions/heartbeat（缺 session_id）
        if sid == "heartbeat" and not action:
            self._timer_legacy_response()
            return
        if action == "heartbeat":
            self._timer_heartbeat(sid)
            return
        if action == "finish":
            self._timer_finish(sid)
            return
        self.respond(*make_json_response(HTTPStatus.NOT_FOUND, {"success": False, "error_code": "NOT_FOUND", "message": "unknown learning-sessions action"}))

    def _timer_create_session(self) -> None:
        if not self._timer_any_authorized():
            self.respond(*make_json_response(HTTPStatus.UNAUTHORIZED, {"success": False, "error_code": "UNAUTHORIZED", "message": "invalid or missing token"}))
            return
        payload = self._timer_read_json_body()
        if payload is None:
            return
        student_id = str(payload.get("student_id") or "").strip()
        if not student_id:
            self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, {"success": False, "error_code": "MISSING_STUDENT_ID", "message": "student_id is required"}))
            return
        try:
            required_seconds = float(payload.get("required_seconds", 0))
        except (TypeError, ValueError):
            self.respond(*make_json_response(HTTPStatus.UNPROCESSABLE_ENTITY, {"success": False, "error_code": "INVALID_REQUIRED_SECONDS", "message": "required_seconds must be a number"}))
            return
        if required_seconds < 0:
            self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, {"success": False, "error_code": "INVALID_REQUIRED_SECONDS", "message": "required_seconds must be >= 0"}))
            return
        assignment_key = str(payload.get("assignment_key") or "").strip()
        # D-01：服务端按（学生 + 作业）复用活动会话，重开不重置已累计时长。
        session = _timer_store.get_or_create_session(
            self._timer_db_path(),
            student_id=student_id,
            required_seconds=required_seconds,
            assignment_key=assignment_key,
        )
        # S4/A8：会话记客户端版本（老客户端不传即空串，不阻断建会话）。
        _session_client_version = str(payload.get("client_version") or "").strip()
        if _session_client_version:
            try:
                _timer_store.set_session_client_version(
                    self._timer_db_path(),
                    str(session.get("session_id") or ""),
                    _session_client_version,
                )
            except Exception:
                pass
        # prof-batch2 附 B：会话创建时随带 video_key + 标题/URL/要求时长一起上报注册；
        # 老客户端只带 video_tasks 列表时用分集 URL 哈希反推。注册失败不阻断建会话。
        try:
            _timer_db = self._timer_db_path()
            _video_key = str(payload.get("video_key") or "").strip()
            if _video_key:
                _timer_store.register_video_key(
                    _timer_db, _video_key,
                    title=str(payload.get("video_title") or ""),
                    url=str(payload.get("video_url") or ""),
                    required_seconds=(float(payload.get("video_duration_seconds")) if payload.get("video_duration_seconds") not in (None, "") else required_seconds),
                    assignment_key=assignment_key,
                    learning_day_key=str(payload.get("learning_day_key") or ""),
                )
            _video_tasks = payload.get("video_tasks")
            if isinstance(_video_tasks, list) and _video_tasks:
                _timer_store.resolve_video_key_by_url(
                    _timer_db, _video_tasks,
                    assignment_key=assignment_key,
                    learning_day_key=str(payload.get("learning_day_key") or ""),
                )
        except Exception:
            pass
        reused = bool(session.pop("reused", False))
        self.respond(*make_json_response(HTTPStatus.OK, {
            "success": True,
            **session,
            "reused": reused,
            "message": "session resumed" if reused else "session started",
        }))

    def _timer_heartbeat(self, session_id: str) -> None:
        if not self._timer_any_authorized():
            self.respond(*make_json_response(HTTPStatus.UNAUTHORIZED, {"success": False, "error_code": "UNAUTHORIZED", "message": "invalid or missing token"}))
            return
        payload = self._timer_read_json_body()
        if payload is None:
            return
        student_id = str(payload.get("student_id") or "").strip()
        if not student_id:
            self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, {"success": False, "error_code": "MISSING_STUDENT_ID", "message": "student_id is required"}))
            return
        try:
            seq = int(payload.get("heartbeat_seq"))
        except (TypeError, ValueError):
            self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, {"success": False, "error_code": "MISSING_HEARTBEAT_SEQ", "message": "heartbeat_seq (integer) is required"}))
            return
        foreground = bool(payload.get("foreground"))
        playing = bool(payload.get("playing"))
        try:
            position_seconds = float(payload.get("position_seconds") or 0)
            client_timestamp = float(payload.get("client_timestamp") or 0)
        except (TypeError, ValueError):
            self.respond(*make_json_response(HTTPStatus.UNPROCESSABLE_ENTITY, {"success": False, "error_code": "INVALID_NUMERIC_FIELD", "message": "position_seconds/client_timestamp must be numbers"}))
            return
        gap, skew = self._timer_thresholds()
        try:
            view = _timer_store.apply_heartbeat(
                self._timer_db_path(),
                session_id,
                student_id=student_id,
                video_key=str(payload.get("video_key") or ""),
                position_seconds=position_seconds,
                foreground=foreground,
                playing=playing,
                client_timestamp=client_timestamp,
                heartbeat_seq=seq,
                heartbeat_gap_threshold=gap,
                clock_skew_tolerance=skew,
                # prof-batch2 第 2 项：冻结校验需要这几个字段（老客户端不传即 None/默认）。
                supervision_mode=str(payload.get("supervision_mode") or ""),
                interaction_ok=payload.get("interaction_ok"),
                speed=payload.get("speed", payload.get("playback_rate")),
                seek=bool(payload.get("seek")),
                client_version=str(payload.get("client_version") or ""),
            )
            # prof-batch2 附 B：未知 key 的心跳记入 unmapped_keys 清单。
            _hb_key = str(payload.get("video_key") or "").strip()
            if _hb_key and _timer_store.lookup_video_key(self._timer_db_path(), _hb_key) is None:
                _timer_store.record_unmapped_key(self._timer_db_path(), _hb_key)
        except _timer_store.TimerSessionNotFound:
            self.respond(*make_json_response(HTTPStatus.NOT_FOUND, {"success": False, "error_code": "SESSION_NOT_FOUND", "message": "learning session not found"}))
            return
        except _timer_store.TimerOwnershipError:
            self.respond(*make_json_response(HTTPStatus.FORBIDDEN, {"success": False, "error_code": "FORBIDDEN", "message": "student_id does not own this session"}))
            return
        _cv = str(payload.get("client_version") or "").strip()
        _upgrade = client_version_upgrade_hint(_cv)
        self.respond(*make_json_response(HTTPStatus.OK, {"success": True, **view, "message": "heartbeat accepted", **_upgrade}))

    def _timer_finish(self, session_id: str) -> None:
        if not self._timer_any_authorized():
            self.respond(*make_json_response(HTTPStatus.UNAUTHORIZED, {"success": False, "error_code": "UNAUTHORIZED", "message": "invalid or missing token"}))
            return
        payload = self._timer_read_json_body()
        if payload is None:
            return
        student_id = str(payload.get("student_id") or "").strip()
        if not student_id:
            self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, {"success": False, "error_code": "MISSING_STUDENT_ID", "message": "student_id is required"}))
            return
        try:
            view = _timer_store.finish_session(self._timer_db_path(), session_id, student_id=student_id)
        except _timer_store.TimerSessionNotFound:
            self.respond(*make_json_response(HTTPStatus.NOT_FOUND, {"success": False, "error_code": "SESSION_NOT_FOUND", "message": "learning session not found"}))
            return
        except _timer_store.TimerOwnershipError:
            self.respond(*make_json_response(HTTPStatus.FORBIDDEN, {"success": False, "error_code": "FORBIDDEN", "message": "student_id does not own this session"}))
            return
        self.respond(*make_json_response(HTTPStatus.OK, {"success": True, **view, "message": "session finished"}))

    def handle_learning_session_get(self, parsed_url) -> None:
        path = unquote(parsed_url.path).strip("/")
        parts = path.split("/") if path else []
        if _timer_store is None:
            self.respond(*make_json_response(HTTPStatus.SERVICE_UNAVAILABLE, {"success": False, "error_code": "TIMER_UNAVAILABLE", "message": "timer store module unavailable"}))
            return
        if len(parts) < 3 or not parts[2]:
            self._timer_legacy_response()
            return
        session_id = parts[2]
        admin = self.admin_authorized()
        if not admin and not self.authorized():
            self.respond(*make_json_response(HTTPStatus.UNAUTHORIZED, {"success": False, "error_code": "UNAUTHORIZED", "message": "invalid or missing token"}))
            return
        query = parse_qs(parsed_url.query)
        student_id = str((query.get("student_id") or [""])[0]).strip()
        try:
            view = _timer_store.get_session(
                self._timer_db_path(), session_id, student_id=(None if admin else student_id), admin=admin
            )
        except _timer_store.TimerSessionNotFound:
            self.respond(*make_json_response(HTTPStatus.NOT_FOUND, {"success": False, "error_code": "SESSION_NOT_FOUND", "message": "learning session not found"}))
            return
        except _timer_store.TimerOwnershipError:
            self.respond(*make_json_response(HTTPStatus.FORBIDDEN, {"success": False, "error_code": "FORBIDDEN", "message": "student_id does not own this session"}))
            return
        self.respond(*make_json_response(HTTPStatus.OK, {"success": True, **view, "message": "ok"}))
    # ==== doubao authoritative_timer end ====

    def handle_resubmit_request(self) -> None:
        if not self.authorized():
            self.respond(*make_json_response(HTTPStatus.UNAUTHORIZED, {
                "ok": False, "error_code": "UNAUTHORIZED", "message": "invalid or missing token",
            }))
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 96 * 1024:
                raise resubmit_store.ResubmitError("INVALID_PAYLOAD", "申请内容大小无效。")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise resubmit_store.ResubmitError("INVALID_PAYLOAD", "申请必须是 JSON 对象。")
            action = str(payload.get("action") or "").strip()
            if action not in {"create", "status"}:
                raise resubmit_store.ResubmitError("INVALID_ACTION", "不支持该申请操作。")
            student_name = str(payload.get("student_name") or "").strip()
            school_name = str(payload.get("school_name") or "").strip()
            recovery_code = str(payload.get("recovery_code") or "").strip()
            binding = bind_profile(self.server.config.database_path, student_name, school_name, recovery_code)
            md_sha = str(payload.get("markdown_sha256") or "").strip().lower()
            video_id = str(payload.get("video_id") or "").strip()
            if not resubmit_store.MD_SHA_RE.fullmatch(md_sha) or not video_id:
                raise resubmit_store.ResubmitError("INVALID_TARGET", "作业或视频标识无效。")
            if action == "status":
                result = resubmit_store.student_status(
                    self.server.config.database_path, student_name=student_name,
                    school_name=school_name, markdown_sha256=md_sha, video_id=video_id,
                    day_key=str(payload.get("day_key") or ""),
                    request_id=str(payload.get("request_id") or "").strip(),
                )
            else:
                # An existing, expired cloud-synced first window is required.
                # Never grant a new window just because a client claims it timed out.
                snapshot = binding.get("snapshot") if isinstance(binding.get("snapshot"), dict) else {}
                windows = snapshot.get("answer_windows") if isinstance(snapshot.get("answer_windows"), list) else []
                matching = [item for item in windows if isinstance(item, dict)
                            and item.get("markdown_sha256") == md_sha and str(item.get("video_id") or "") == video_id]
                if not matching:
                    raise resubmit_store.ResubmitError("WINDOW_NOT_FOUND", "云端尚无本视频的原始作答窗口，请先同步学习进度。")
                first = min(matching, key=lambda item: float(item.get("started_at") or 0))
                started = float(first.get("started_at") or 0)
                expires = float(first.get("expires_at") or 0)
                if started <= 0 or expires <= started:
                    raise resubmit_store.ResubmitError("INVALID_WINDOW", "原始作答窗口记录无效。")
                if expires > time.time():
                    raise resubmit_store.ResubmitError("WINDOW_NOT_EXPIRED", "原始作答窗口尚未结束，无需申请补交。")
                result = resubmit_store.create_request(
                    self.server.config.database_path, student_name=student_name, school_name=school_name,
                    markdown_sha256=md_sha, video_id=video_id,
                    day_key=str(payload.get("day_key") or ""),
                    assignment_key=str(payload.get("assignment_key") or ""),
                    window_seconds=(payload.get("requested_window_seconds")
                                    if payload.get("requested_window_seconds") is not None
                                    else int(round(expires - started))),
                    reason=str(payload.get("reason") or ""),
                    client_request_id=str(payload.get("client_request_id") or ""),
                    answer_snapshot=payload.get("answer_snapshot"),
                )
            self.respond(*make_json_response(HTTPStatus.OK, {"ok": True, "request": result}))
        except ProfileSyncError as exc:
            self.respond(*make_json_response(HTTPStatus.FORBIDDEN, {
                "ok": False, "error_code": exc.code, "message": str(exc),
            }))
        except resubmit_store.ResubmitError as exc:
            self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, {
                "ok": False, "error_code": exc.code, "message": str(exc),
            }))
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self.respond(*make_json_response(HTTPStatus.BAD_REQUEST, {
                "ok": False, "error_code": "INVALID_PAYLOAD", "message": str(exc),
            }))

    def authorized(self) -> bool:
        authorization = str(self.headers.get("Authorization", "")).strip()
        legacy_token = str(self.headers.get("X-Homework-Token", "")).strip()
        if authorization == f"Bearer {PUBLIC_CLIENT_KEY}" or legacy_token == PUBLIC_CLIENT_KEY:
            return True
        expected_tokens = tuple(
            token.strip()
            for token in (self.server.config.api_tokens or (self.server.config.api_token,))
            if token.strip()
        )
        if not expected_tokens:
            return True
        return any(
            authorization == f"Bearer {expected}" or legacy_token == expected
            for expected in expected_tokens
        )

    def admin_authorized(self) -> bool:
        expected = self.server.config.admin_token.strip()
        if not expected:
            return self.authorized()
        authorization = str(self.headers.get("Authorization", "")).strip()
        admin_token = str(self.headers.get("X-Admin-Token", "")).strip()
        return authorization == f"Bearer {expected}" or admin_token == expected

    def request_client_ip(self) -> str:
        for header_name in ("CF-Connecting-IP", "X-Real-IP", "X-Forwarded-For"):
            value = str(self.headers.get(header_name, "")).strip()
            if value:
                return value.split(",", 1)[0].strip()
        return str(self.client_address[0] or "").strip()

    def respond(self, status: int, headers: dict[str, str], body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        print(f"[{now_text()}] {self.address_string()} {format % args}")


class ReceiverHTTPServer(ThreadingHTTPServer):
    config: ReceiverConfig


def main() -> int:
    parser = argparse.ArgumentParser(description="Receive homework review result JSON.")
    parser.add_argument("--config", default="config.json")
    args = parser.parse_args()

    config_path = Path(args.config).resolve()
    config = load_config(config_path)
    init_db(config.database_path)
    init_profile_tables(config.database_path)
    resubmit_store.init_tables(config.database_path)

    server = ReceiverHTTPServer((config.host, config.port), ReceiverHandler)
    server.config = config
    print(f"Receiver started: http://{config.host}:{config.port}")
    print(f"Database: {config.database_path}")
    if config.auto_close_after_final:
        thread = threading.Thread(target=run_auto_close_loop, args=(config,), daemon=True)
        thread.start()
        print(f"Auto close enabled: task_end_date + 1 at {config.auto_close_time}, delete_results=false.")
    if config.idle_close_enabled:
        idle_thread = threading.Thread(target=run_idle_close_loop, args=(config,), daemon=True)
        idle_thread.start()
        print(f"Idle close enabled: idle > {config.idle_close_minutes} min -> finished, every {config.idle_close_interval_seconds}s.")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping receiver.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
