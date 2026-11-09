from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import json
import os
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import warnings
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

warnings.filterwarnings("ignore", message="mkl-service package failed to import.*", category=UserWarning)

from PIL import Image, ImageDraw, ImageFont


@dataclass(frozen=True)
class ReporterConfig:
    database_path: Path
    poll_interval_seconds: int
    limit: int
    roster_csv_path: Path
    output_dir: Path
    task_start_date: date | None
    task_end_date: date | None
    report_mode: str
    total_review_model: str
    total_review_api_key: str
    total_review_base_url: str
    total_review_api_type: str
    wecom_send_mode: str
    wecom_corp_id: str
    wecom_agent_id: str
    wecom_agent_secret: str
    wecom_to_user: str
    wecom_webhook_url: str
    mark_reported_without_webhook: bool
    receiver_base_url: str
    receiver_admin_token: str
    close_assignment_after_final: bool
    delete_results_after_close: bool


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def resolve_config_path(config_path: Path, value: Any, default: str) -> Path:
    path = Path(str(value or default))
    if not path.is_absolute():
        path = (config_path.parent / path).resolve()
    return path


def parse_ymd_date(value: Any) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.strptime(text[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def load_config(path: Path) -> ReporterConfig:
    raw = json.loads(path.read_text(encoding="utf-8"))
    database_path = resolve_config_path(path, raw.get("database_path"), "../data/review_results.db")
    return ReporterConfig(
        database_path=database_path,
        poll_interval_seconds=int(raw.get("poll_interval_seconds", 300)),
        limit=int(raw.get("limit", 500)),
        roster_csv_path=resolve_config_path(path, raw.get("roster_csv_path"), "../samples/student_roster.csv"),
        output_dir=resolve_config_path(path, raw.get("output_dir"), "../data/reports"),
        task_start_date=parse_ymd_date(raw.get("task_start_date")),
        task_end_date=parse_ymd_date(raw.get("task_end_date")),
        report_mode=str(raw.get("report_mode", "auto")).strip().lower(),
        total_review_model=str(raw.get("total_review_model", "gpt-5.4-mini")),
        total_review_api_key=str(
            raw.get("total_review_api_key")
            or raw.get("llm_api_key")
            or os.getenv("TOTAL_REVIEW_API_KEY")
            or os.getenv("OPENAI_API_KEY")
            or ""
        ).strip(),
        total_review_base_url=str(
            raw.get("total_review_base_url")
            or raw.get("llm_base_url")
            or os.getenv("TOTAL_REVIEW_BASE_URL")
            or os.getenv("OPENAI_BASE_URL")
            or ""
        ).strip(),
        total_review_api_type=str(
            raw.get("total_review_api_type")
            or raw.get("llm_api_type")
            or os.getenv("TOTAL_REVIEW_API_TYPE")
            or "auto"
        ).strip().lower(),
        wecom_send_mode=str(raw.get("wecom_send_mode") or os.getenv("WECOM_SEND_MODE") or "app").strip().lower(),
        wecom_corp_id=str(raw.get("wecom_corp_id") or os.getenv("WECOM_CORP_ID") or "").strip(),
        wecom_agent_id=str(raw.get("wecom_agent_id") or os.getenv("WECOM_AGENT_ID") or "").strip(),
        wecom_agent_secret=str(raw.get("wecom_agent_secret") or os.getenv("WECOM_AGENT_SECRET") or "").strip(),
        wecom_to_user=str(raw.get("wecom_to_user") or os.getenv("WECOM_TO_USER") or "").strip(),
        wecom_webhook_url=str(raw.get("wecom_webhook_url", "")),
        mark_reported_without_webhook=bool(raw.get("mark_reported_without_webhook", False)),
        receiver_base_url=str(raw.get("receiver_base_url") or os.getenv("RECEIVER_BASE_URL") or "").strip(),
        receiver_admin_token=str(raw.get("receiver_admin_token") or os.getenv("RECEIVER_ADMIN_TOKEN") or "").strip(),
        close_assignment_after_final=raw.get("close_assignment_after_final") is not False,
        delete_results_after_close=raw.get("delete_results_after_close") is not False,
    )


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
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS review_results (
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
                checked_at TEXT NOT NULL,
                task_start_date TEXT,
                task_end_date TEXT,
                source_ip TEXT,
                student_id TEXT NOT NULL,
                student_name TEXT NOT NULL,
                score REAL NOT NULL,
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
                UNIQUE(school_name, assignment_key, learning_day_key, student_name)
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
            if "source_ip" not in existing_columns:
                conn.execute(f"ALTER TABLE {table_name} ADD COLUMN source_ip TEXT")
            if "task_start_date" not in existing_columns:
                conn.execute(f"ALTER TABLE {table_name} ADD COLUMN task_start_date TEXT")
            if "task_end_date" not in existing_columns:
                conn.execute(f"ALTER TABLE {table_name} ADD COLUMN task_end_date TEXT")
        existing_columns = {row[1] for row in conn.execute("PRAGMA table_info(review_results)").fetchall()}
        if "reminded_at" not in existing_columns:
            conn.execute("ALTER TABLE review_results ADD COLUMN reminded_at TEXT")
        if "reminder_batch_id" not in existing_columns:
            conn.execute("ALTER TABLE review_results ADD COLUMN reminder_batch_id TEXT")
        conn.execute(
            """
            UPDATE review_results
            SET reminded_at = reported_at, reminder_batch_id = report_batch_id
            WHERE reminded_at IS NULL AND reported_at IS NOT NULL
            """
        )
        conn.commit()


def list_pending_results(
    database_path: Path,
    limit: int,
    pending_column: str,
    task_start_date: date | None = None,
    task_end_date: date | None = None,
) -> list[dict[str, Any]]:
    if pending_column not in {"reported_at", "reminded_at"}:
        raise ValueError(f"unsupported pending column: {pending_column}")
    with sqlite3.connect(database_path) as conn:
        conn.row_factory = sqlite3.Row
        where_clause = f"WHERE review_results.{pending_column} IS NULL"
        params: list[Any] = []
        if task_start_date and task_end_date:
            where_clause += " AND substr(review_results.checked_at, 1, 10) BETWEEN ? AND ?"
            params.extend([task_start_date.isoformat(), task_end_date.isoformat()])
        rows = conn.execute(
            f"""
            SELECT review_results.*, review_uploads.payload_json AS upload_payload_json
            FROM review_results
            LEFT JOIN review_uploads ON review_uploads.upload_id = review_results.upload_id
            {where_clause}
            ORDER BY review_results.checked_at ASC, review_results.updated_at ASC, review_results.id ASC
            LIMIT ?
            """,
            (*params, limit),
        ).fetchall()
    return [{key: row[key] for key in row.keys()} for row in rows]


def list_open_results(
    database_path: Path,
    limit: int,
    task_start_date: date | None = None,
    task_end_date: date | None = None,
) -> list[dict[str, Any]]:
    with sqlite3.connect(database_path) as conn:
        conn.row_factory = sqlite3.Row
        where_clause = "WHERE (review_results.reminded_at IS NULL OR review_results.reported_at IS NULL)"
        params: list[Any] = []
        if task_start_date and task_end_date:
            where_clause += " AND substr(review_results.checked_at, 1, 10) BETWEEN ? AND ?"
            params.extend([task_start_date.isoformat(), task_end_date.isoformat()])
        rows = conn.execute(
            f"""
            SELECT review_results.*, review_uploads.payload_json AS upload_payload_json
            FROM review_results
            LEFT JOIN review_uploads ON review_uploads.upload_id = review_results.upload_id
            {where_clause}
            ORDER BY review_results.checked_at ASC, review_results.updated_at ASC, review_results.id ASC
            LIMIT ?
            """,
            (*params, limit),
        ).fetchall()
    return [{key: row[key] for key in row.keys()} for row in rows]


def mark_results(database_path: Path, result_ids: list[int], timestamp_column: str, batch_column: str, batch_id: str) -> None:
    if timestamp_column not in {"reported_at", "reminded_at"}:
        raise ValueError(f"unsupported timestamp column: {timestamp_column}")
    if batch_column not in {"report_batch_id", "reminder_batch_id"}:
        raise ValueError(f"unsupported batch column: {batch_column}")
    if not result_ids:
        return
    placeholders = ",".join("?" for _ in result_ids)
    values: list[Any] = [now_text(), batch_id, *result_ids]
    with sqlite3.connect(database_path) as conn:
        conn.execute(
            f"UPDATE review_results SET {timestamp_column} = ?, {batch_column} = ? WHERE id IN ({placeholders})",
            values,
        )
        conn.commit()


def status_text(status: str) -> str:
    return {
        "passed": "通过",
        "failed": "未通过",
        "warning": "需关注",
        "error": "审查失败",
    }.get(status, status)


def parse_json_object(text: Any) -> dict[str, Any]:
    if not isinstance(text, str) or not text.strip():
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def checked_date_text(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        normalized = text.replace("Z", "+00:00")
        dt = datetime.fromisoformat(normalized)
        return f"{dt.month}.{dt.day}"
    except ValueError:
        return text[:10]


def checked_date_object(value: Any) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        normalized = text.replace("Z", "+00:00")
        return datetime.fromisoformat(normalized).date()
    except ValueError:
        return parse_ymd_date(text)


def row_task_start_date(row: dict[str, Any]) -> date | None:
    value = parse_ymd_date(row.get("task_start_date"))
    if value:
        return value
    payload = parse_json_object(row.get("upload_payload_json"))
    batch = payload.get("batch")
    if isinstance(batch, dict):
        return parse_ymd_date(batch.get("task_start_date"))
    return None


def row_task_end_date(row: dict[str, Any]) -> date | None:
    value = parse_ymd_date(row.get("task_end_date"))
    if value:
        return value
    payload = parse_json_object(row.get("upload_payload_json"))
    batch = payload.get("batch")
    if isinstance(batch, dict):
        return parse_ymd_date(batch.get("task_end_date"))
    return None


def school_name_for_row(row: dict[str, Any]) -> str:
    school = str(row.get("school_name") or "").strip()
    if school:
        return school
    extra = parse_json_object(row.get("extra_json"))
    school = str(extra.get("school_name") or "").strip()
    if school:
        return school
    raw = parse_json_object(row.get("raw_result_json"))
    raw_extra = raw.get("extra")
    if isinstance(raw_extra, dict):
        school = str(raw_extra.get("school_name") or "").strip()
        if school:
            return school
    upload_payload = parse_json_object(row.get("upload_payload_json"))
    batch = upload_payload.get("batch")
    if isinstance(batch, dict):
        school = str(batch.get("school_name") or "").strip()
        if school:
            return school
    return "未填写学校"


def batch_object_for_row(row: dict[str, Any]) -> dict[str, Any]:
    payload = parse_json_object(row.get("upload_payload_json"))
    batch = payload.get("batch")
    return batch if isinstance(batch, dict) else {}


def assignment_key_for_row(row: dict[str, Any]) -> str:
    value = str(row.get("assignment_key") or "").strip()
    if value:
        return value
    value = str(row.get("assignment_id") or "").strip()
    if value:
        return value
    batch = batch_object_for_row(row)
    value = str(batch.get("assignment_id") or "").strip()
    if value:
        return value
    return str(row.get("assignment_name") or "").strip()


def learning_day_key_for_row(row: dict[str, Any]) -> str:
    value = str(row.get("learning_day_key") or "").strip()
    if value:
        return value
    batch = batch_object_for_row(row)
    return str(batch.get("learning_day_key") or "").strip()


def learning_day_label_for_row(row: dict[str, Any]) -> str:
    value = str(row.get("learning_day_label") or "").strip()
    if value:
        return value
    batch = batch_object_for_row(row)
    return str(batch.get("learning_day_label") or "").strip()


def grade_for_row(row: dict[str, Any]) -> str:
    extra = parse_json_object(row.get("extra_json"))
    for key in ("grade", "level", "rating", "rank"):
        value = str(extra.get(key) or "").strip()
        if value:
            return value
    score = float(row.get("score") or 0)
    max_score = float(row.get("max_score") or 100) or 100
    percent = score / max_score * 100
    if percent >= 90:
        return "A"
    if percent >= 80:
        return "B+"
    if percent >= 70:
        return "B"
    if percent >= 60:
        return "C"
    return "D"


def evaluation_for_row(row: dict[str, Any]) -> str:
    grade = grade_for_row(row)
    summary = str(row.get("summary") or "").strip()
    issues = []
    try:
        parsed = json.loads(str(row.get("issues_json") or "[]"))
        if isinstance(parsed, list):
            issues = [str(item.get("message") or "").strip() for item in parsed if isinstance(item, dict) and str(item.get("message") or "").strip()]
    except json.JSONDecodeError:
        issues = []

    body = summary or "无评价内容"
    if issues and not summary:
        body = "；".join(issues[:3])
    elif issues:
        body = f"{body}；{'；'.join(issues[:2])}"
    if re.match(r"^[A-D][+-]?[。\\.、\\s]", body):
        return body
    return f"{grade}。{body}"


def load_roster(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = []
        for raw in reader:
            row = {str(key or "").strip(): str(value or "").strip() for key, value in raw.items()}
            aliases = {
                "school_name": ("school_name", "学校", "學校", "院校", "学校名称"),
                "class_name": ("class_name", "班级", "班級", "班级名称"),
                "student_id": ("student_id", "学号", "學號", "学生号", "学生编号"),
                "student_name": ("student_name", "姓名", "学生姓名", "名字"),
            }
            for canonical, keys in aliases.items():
                if row.get(canonical):
                    continue
                for key in keys:
                    if row.get(key):
                        row[canonical] = row[key]
                        break
            if row.get("student_name"):
                rows.append(row)
        return rows


def group_rows(rows: list[dict[str, Any]]) -> dict[tuple[str, str, str, str, str], list[dict[str, Any]]]:
    groups: dict[tuple[str, str, str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        key = (
            school_name_for_row(row),
            assignment_key_for_row(row),
            learning_day_key_for_row(row),
            row_task_start_date(row).isoformat() if row_task_start_date(row) else "",
            row_task_end_date(row).isoformat() if row_task_end_date(row) else "",
        )
        groups[key].append(row)
    return groups


def group_rows_by_assignment(rows: list[dict[str, Any]]) -> dict[tuple[str, str, str, str], list[dict[str, Any]]]:
    groups: dict[tuple[str, str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        assignment_name = str(row.get("assignment_name") or "").strip()
        key = (
            school_name_for_row(row),
            assignment_name or assignment_key_for_row(row),
            row_task_start_date(row).isoformat() if row_task_start_date(row) else "",
            row_task_end_date(row).isoformat() if row_task_end_date(row) else "",
        )
        groups[key].append(row)
    return groups


def roster_students_for_group(roster: list[dict[str, str]], school_name: str) -> list[dict[str, str]]:
    school_matched = [row for row in roster if str(row.get("school_name") or "").strip() == school_name]
    if school_matched:
        return school_matched
    return roster if len({str(row.get("school_name") or "").strip() for row in roster if str(row.get("school_name") or "").strip()}) <= 1 else []


def sort_rows_by_date(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        rows,
        key=lambda item: (
            checked_date_object(item.get("checked_at")) or date.min,
            str(item.get("student_name") or ""),
            str(item.get("student_id") or ""),
        ),
    )


def row_was_previously_reminded(row: dict[str, Any]) -> bool:
    return bool(str(row.get("reminded_at") or "").strip() or str(row.get("reminder_batch_id") or "").strip())


def has_prior_reminder_in_group(rows: list[dict[str, Any]]) -> bool:
    return any(row_was_previously_reminded(row) for row in rows)


def is_late_submission(row: dict[str, Any], group_already_reminded: bool) -> bool:
    return group_already_reminded and not row_was_previously_reminded(row)


def display_student_name_for_row(row: dict[str, Any], group_already_reminded: bool = False) -> str:
    name = str(row.get("student_name") or "").strip()
    if is_late_submission(row, group_already_reminded):
        return f"{name}（补交）"
    return name


def date_range(start_date: date, end_date: date) -> list[date]:
    days = []
    current = start_date
    while current <= end_date:
        days.append(current)
        current += timedelta(days=1)
    return days


def learning_day_sort_key(value: str) -> tuple[str, int, str]:
    text = str(value or "").strip()
    match = re.search(r"(\d+)", text)
    if match:
        return (text[: match.start()], int(match.group(1)), text)
    return (text, 0, text)


def missing_rows_by_learning_day(
    roster: list[dict[str, str]],
    rows: list[dict[str, Any]],
    school_name: str,
) -> list[list[str]]:
    students = roster_students_for_group(roster, school_name)
    if not students:
        return []
    roster_names = [
        str(student.get("student_name") or "").strip()
        for student in students
        if str(student.get("student_name") or "").strip()
    ]
    if not roster_names:
        return []

    day_labels: dict[str, str] = {}
    submitted_by_day: dict[str, set[str]] = defaultdict(set)
    reminded_by_day: dict[str, bool] = defaultdict(bool)
    for row in rows:
        day_key = learning_day_key_for_row(row)
        if not day_key:
            continue
        day_labels[day_key] = learning_day_label_for_row(row) or day_key
        if row_was_previously_reminded(row):
            reminded_by_day[day_key] = True
        student_name = str(row.get("student_name") or "").strip()
        if student_name:
            submitted_by_day[day_key].add(student_name)

    result_rows: list[list[str]] = []
    for day_key in sorted(day_labels, key=learning_day_sort_key):
        submitted = submitted_by_day.get(day_key, set())
        missing = [name for name in roster_names if name not in submitted]
        submitted_names = [
            display_student_name_for_row(row, reminded_by_day.get(day_key, False))
            for row in sort_rows_by_date(rows)
            if learning_day_key_for_row(row) == day_key and str(row.get("student_name") or "").strip()
        ]
        submitted_text = "、".join(submitted_names) if submitted_names else "无"
        missing_text = "、".join(missing) if missing else "无"
        result_rows.append([school_name, day_labels[day_key], submitted_text, missing_text])
    return result_rows


def cumulative_missing_rows(
    roster: list[dict[str, str]],
    rows: list[dict[str, Any]],
    school_name: str,
    start_date: date | None,
    end_date: date | None,
) -> list[list[str]]:
    students = roster_students_for_group(roster, school_name)
    if not students:
        return []

    row_dates = [
        checked_date_object(row.get("checked_at"))
        for row in rows
    ]
    row_dates = [item for item in row_dates if item is not None]
    if start_date is None:
        start_date = min(row_dates) if row_dates else None
    if end_date is None:
        end_date = max(row_dates) if row_dates else None
    if start_date is None or end_date is None:
        return []

    roster_order = []
    seen = set()
    for student in students:
        student_name = str(student.get("student_name") or "").strip()
        roster_order.append(("", student_name))

    rows_with_dates = [
        (
            checked_date_object(row.get("checked_at")),
            "",
            str(row.get("student_name") or "").strip(),
        )
        for row in rows
    ]

    cumulative_seen: set[str] = set()
    cumulative_seen_names: set[str] = set()
    result_rows: list[list[str]] = []
    for current_date in date_range(start_date, end_date):
        for row_date, student_id, student_name in rows_with_dates:
            if row_date is None or row_date > current_date:
                continue
            if student_id:
                cumulative_seen.add(student_id)
            if student_name:
                cumulative_seen_names.add(student_name)

        missing = []
        for student_id, student_name in roster_order:
            if student_name not in cumulative_seen_names:
                missing.append(student_name)
        result_rows.append([school_name, f"{current_date.month}.{current_date.day}", "、".join(missing) if missing else "无"])
    return result_rows


def infer_school_from_roster(roster: list[dict[str, str]], school_name: str, class_name: str = "") -> str:
    if school_name != "未填写学校":
        return school_name
    schools = {
        str(row.get("school_name") or "").strip()
        for row in roster
        if str(row.get("school_name") or "").strip()
    }
    if len(schools) == 1:
        return next(iter(schools))
    return school_name


def task_window_label(start_date: date | None, end_date: date | None) -> str:
    if start_date and end_date:
        if start_date == end_date:
            return f"{start_date.month}.{start_date.day}"
        return f"{start_date.month}.{start_date.day}-{end_date.month}.{end_date.day}"
    if start_date:
        return f"{start_date.month}.{start_date.day}"
    if end_date:
        return f"{end_date.month}.{end_date.day}"
    return ""


def find_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "C:/Windows/Fonts/msyhbd.ttc" if bold else "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "C:/Windows/Fonts/simsun.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc" if bold else "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc" if bold else "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/truetype/arphic/uming.ttc",
    ]
    for candidate in candidates:
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size=size)
    return ImageFont.load_default()


def text_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont) -> int:
    bbox = draw.textbbox((0, 0), text, font=font)
    return bbox[2] - bbox[0]


def wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int) -> list[str]:
    text = str(text or "")
    if not text:
        return [""]
    lines: list[str] = []
    for paragraph in text.splitlines() or [""]:
        current = ""
        for char in paragraph:
            test = current + char
            if current and text_width(draw, test, font) > max_width:
                lines.append(current)
                current = char
            else:
                current = test
        lines.append(current)
    return lines or [""]


def draw_table_image(title: str, headers: list[str], rows: list[list[str]], output_path: Path, column_widths: list[int]) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    title_font = find_font(26, bold=True)
    header_font = find_font(18, bold=True)
    body_font = find_font(17)
    padding_x = 18
    padding_y = 12
    line_height = 28
    table_width = sum(column_widths)
    canvas_width = table_width + padding_x * 2
    probe = Image.new("RGB", (10, 10), "white")
    draw = ImageDraw.Draw(probe)

    row_heights = []
    wrapped_rows: list[list[list[str]]] = []
    for row in rows:
        wrapped_cells = []
        max_lines = 1
        for cell, width in zip(row, column_widths):
            wrapped = wrap_text(draw, cell, body_font, width - padding_x * 2)
            wrapped_cells.append(wrapped)
            max_lines = max(max_lines, len(wrapped))
        wrapped_rows.append(wrapped_cells)
        row_heights.append(max(48, padding_y * 2 + max_lines * line_height))

    title_height = 58
    header_height = 48
    canvas_height = title_height + header_height + sum(row_heights) + 28
    image = Image.new("RGB", (canvas_width, canvas_height), "white")
    draw = ImageDraw.Draw(image)
    draw.text((padding_x, 14), title, fill="#111827", font=title_font)

    y = title_height
    x = padding_x
    draw.rectangle((x, y, x + table_width, y + header_height), fill="#F3F4F6")
    cursor_x = x
    for header, width in zip(headers, column_widths):
        draw.text((cursor_x + padding_x, y + 13), header, fill="#111827", font=header_font)
        cursor_x += width
    draw.line((x, y + header_height, x + table_width, y + header_height), fill="#D1D5DB", width=1)
    y += header_height

    for wrapped_cells, row_height in zip(wrapped_rows, row_heights):
        cursor_x = x
        for wrapped, width in zip(wrapped_cells, column_widths):
            text_y = y + padding_y
            for line in wrapped:
                draw.text((cursor_x + padding_x, text_y), line, fill="#1F2937", font=body_font)
                text_y += line_height
            cursor_x += width
        draw.line((x, y + row_height, x + table_width, y + row_height), fill="#E5E7EB", width=1)
        y += row_height

    image.save(output_path)


def build_report_images(
    rows: list[dict[str, Any]],
    roster: list[dict[str, str]],
    output_dir: Path,
    task_start_date: date | None,
    task_end_date: date | None,
    include_evaluations: bool = True,
    include_missing: bool = True,
    missing_end_date: date | None = None,
    group_by_day: bool = True,
    missing_source_rows: list[dict[str, Any]] | None = None,
) -> list[Path]:
    if group_by_day:
        groups = group_rows(rows)
    else:
        sorted_rows = sort_rows_by_date(rows)
        first = sorted_rows[0] if sorted_rows else {}
        groups = {
            (
                school_name_for_row(first),
                assignment_key_for_row(first),
                "",
                row_task_start_date(first).isoformat() if first and row_task_start_date(first) else "",
                row_task_end_date(first).isoformat() if first and row_task_end_date(first) else "",
            ): sorted_rows
        }
    created: list[Path] = []
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    for (school_name, assignment_key, learning_day_key, group_start_text, group_end_text), items in groups.items():
        display_school = infer_school_from_roster(roster, school_name)
        group_items = sort_rows_by_date(items)
        group_start = checked_date_object(group_items[0].get("checked_at")) if group_items else None
        group_end = checked_date_object(group_items[-1].get("checked_at")) if group_items else None
        key_start = parse_ymd_date(group_start_text)
        key_end = parse_ymd_date(group_end_text)
        has_task_window = bool(task_start_date or task_end_date or key_start or key_end)
        window_start = task_start_date if task_start_date else key_start or group_start
        window_end = task_end_date if task_end_date else key_end or group_end
        first_item = group_items[0] if group_items else {}
        batch_id = str(first_item.get("batch_id") or assignment_key)
        assignment_name = str(first_item.get("assignment_name") or assignment_key)
        learning_day_label = learning_day_label_for_row(first_item) or learning_day_key
        date_text = checked_date_text(first_item.get("checked_at"))
        report_label = (
            date_text or task_window_label(window_start, window_end)
            if has_task_window
            else learning_day_label or date_text
        )
        safe_name_source = batch_id if group_by_day else f"{school_name}-{assignment_key}-final"
        safe_batch = "".join(char if char.isalnum() else "_" for char in safe_name_source)[:80]
        group_already_reminded = has_prior_reminder_in_group(group_items)
        if include_evaluations:
            title = f"{report_label} {assignment_name}评价"
            sorted_evaluation_items = sorted(
                group_items,
                key=lambda item: (
                    learning_day_sort_key(learning_day_key_for_row(item)),
                    str(item["student_name"]),
                    str(item["student_id"]),
                ),
            )
            evaluation_path = output_dir / f"{stamp}-{safe_batch}-evaluations.png"
            if group_by_day:
                evaluation_rows = [
                    [display_student_name_for_row(item, group_already_reminded), display_school, evaluation_for_row(item)]
                    for item in sorted_evaluation_items
                ]
                draw_table_image(title, ["学生", "学校", "评价"], evaluation_rows, evaluation_path, [220, 220, 620])
            else:
                evaluation_rows = [
                    [
                        learning_day_label_for_row(item) or learning_day_key_for_row(item),
                        display_student_name_for_row(item, group_already_reminded),
                        display_school,
                        evaluation_for_row(item),
                    ]
                    for item in sorted_evaluation_items
                ]
                draw_table_image(title, ["天数", "学生", "学校", "评价"], evaluation_rows, evaluation_path, [140, 180, 180, 620])
            created.append(evaluation_path)

        if not include_missing:
            continue
        effective_missing_end = missing_end_date or window_end
        missing_date_label = (
            task_window_label(window_start, effective_missing_end) or date_text
            if has_task_window
            else learning_day_label or date_text
        )
        missing_context_rows = missing_source_rows if missing_source_rows is not None else group_items
        missing_rows = missing_rows_by_learning_day(roster, missing_context_rows, display_school)
        if not missing_rows:
            missing_rows = cumulative_missing_rows(roster, missing_context_rows, display_school, window_start, effective_missing_end)
        if missing_rows:
            missing_rows_for_table = missing_rows
        elif roster:
            missing_rows_for_table = [[display_school, missing_date_label, "无", "无"]]
        else:
            missing_rows_for_table = [[display_school, missing_date_label, "无", "未配置完整名单，无法计算"]]
        missing_path = output_dir / f"{stamp}-{safe_batch}-missing.png"
        draw_table_image(
            f"{missing_date_label} {assignment_name}缺交名单",
            ["学校", "日期", "已提交名单", "当前缺交名单"],
            missing_rows_for_table,
            missing_path,
            [180, 140, 390, 390],
        )
        created.append(missing_path)
    return created


def build_message(rows: list[dict[str, Any]]) -> str:
    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[(school_name_for_row(row), assignment_key_for_row(row), learning_day_key_for_row(row))].append(row)

    lines = ["【作业审查汇总】", f"时间：{now_text()}", f"新增结果：{len(rows)} 条", ""]
    for (school_name, assignment_key, learning_day_key), items in groups.items():
        first_item = items[0]
        assignment_name = str(first_item.get("assignment_name") or assignment_key)
        learning_day_label = learning_day_label_for_row(first_item) or learning_day_key
        counts = {"passed": 0, "failed": 0, "warning": 0, "error": 0}
        total_score = 0.0
        for item in items:
            status = str(item["status"])
            counts[status] = counts.get(status, 0) + 1
            total_score += float(item["score"])

        average_score = total_score / len(items) if items else 0.0
        pass_rate = counts.get("passed", 0) / len(items) * 100 if items else 0.0
        lines.extend(
            [
                f"Group: {assignment_key} / {learning_day_label}",
                f"作业：{assignment_name}",
                f"人数：{len(items)}，通过：{counts.get('passed', 0)}，需关注：{counts.get('warning', 0)}，未通过：{counts.get('failed', 0)}，审查失败：{counts.get('error', 0)}",
                f"平均分：{average_score:.1f}，通过率：{pass_rate:.1f}%",
            ]
        )

        problem_items = [item for item in items if item["status"] in {"failed", "warning", "error"}]
        if problem_items:
            lines.append("需关注名单：")
            for item in problem_items[:20]:
                summary = str(item.get("summary") or "").strip()
                suffix = f"：{summary}" if summary else ""
                lines.append(
                    f"- {item['student_name']}({item['student_id']}) {status_text(str(item['status']))} {float(item['score']):.1f}/{float(item['max_score']):.1f}{suffix}"
                )
            if len(problem_items) > 20:
                lines.append(f"- 还有 {len(problem_items) - 20} 人未展示")
        lines.append("")
    return "\n".join(lines).strip()


def build_summary_payload(rows: list[dict[str, Any]], roster: list[dict[str, str]]) -> dict[str, Any]:
    groups = group_rows(rows)
    batches: list[dict[str, Any]] = []
    for (school_name, assignment_key, learning_day_key, task_start_text, task_end_text), items in groups.items():
        display_school = infer_school_from_roster(roster, school_name)
        sorted_items = sort_rows_by_date(items)
        first_item = sorted_items[0] if sorted_items else {}
        batches.append(
            {
                "school_name": display_school,
                "assignment_name": str(first_item.get("assignment_name") or assignment_key),
                "assignment_id": str(first_item.get("assignment_id") or assignment_key),
                "assignment_key": assignment_key,
                "learning_day_key": learning_day_key,
                "learning_day_label": learning_day_label_for_row(first_item),
                "batch_id": str(first_item.get("batch_id") or assignment_key),
                "task_start_date": task_start_text,
                "task_end_date": task_end_text,
                "submitted_count": len(sorted_items),
                "submitted_students": [
                    {
                        "student_name": str(item.get("student_name") or ""),
                        "student_id": str(item.get("student_id") or ""),
                        "grade": grade_for_row(item),
                        "summary": str(item.get("summary") or "").strip(),
                        "status": str(item.get("status") or ""),
                    }
                    for item in sorted_items
                ],
            }
        )

    return {
        "total_submitted": len(rows),
        "batches": batches,
    }


def build_student_period_review_payload(rows: list[dict[str, Any]], roster: list[dict[str, str]]) -> dict[str, Any]:
    sorted_rows = sort_rows_by_date(rows)
    first_item = sorted_rows[0] if sorted_rows else {}
    school_name = infer_school_from_roster(roster, school_name_for_row(first_item)) if first_item else ""
    assignment_name = str(first_item.get("assignment_name") or assignment_key_for_row(first_item) or "") if first_item else ""
    roster_students = roster_students_for_group(roster, school_name)
    roster_names = [
        str(student.get("student_name") or "").strip()
        for student in roster_students
        if str(student.get("student_name") or "").strip()
    ]

    day_labels_by_key: dict[str, str] = {}
    by_student_day: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for row in sorted_rows:
        day_key = learning_day_key_for_row(row)
        if not day_key:
            checked_date = checked_date_object(row.get("checked_at"))
            day_key = checked_date.isoformat() if checked_date else checked_date_text(row.get("checked_at"))
        if not day_key:
            continue
        day_labels_by_key[day_key] = learning_day_label_for_row(row) or day_key
        student_name = str(row.get("student_name") or "").strip()
        if student_name:
            by_student_day[student_name][day_key] = row

    day_keys = sorted(day_labels_by_key, key=learning_day_sort_key)
    student_names = roster_names or sorted(by_student_day)
    students = []
    for student_name in student_names:
        day_results = []
        for index, day_key in enumerate(day_keys, start=1):
            row = by_student_day.get(student_name, {}).get(day_key)
            if row:
                grade = grade_for_row(row)
                status = str(row.get("status") or "")
                summary = str(row.get("summary") or "").strip()
            else:
                grade = "没交"
                status = "missing"
                summary = ""
            day_results.append(
                {
                    "day_key": day_key,
                    "day_label": day_labels_by_key.get(day_key, day_key),
                    "display_label": f"D{index}",
                    "grade": grade,
                    "status": status,
                    "summary": summary,
                }
            )
        students.append({"student_name": student_name, "day_results": day_results})

    return {
        "school_name": school_name,
        "assignment_name": assignment_name,
        "days": [
            {
                "day_key": day_key,
                "day_label": day_labels_by_key.get(day_key, day_key),
                "display_label": f"D{index}",
            }
            for index, day_key in enumerate(day_keys, start=1)
        ],
        "students": students,
    }


def fallback_student_review(day_results: list[dict[str, Any]]) -> str:
    grades = [str(item.get("grade") or "").strip() for item in day_results]
    missing_count = sum(1 for grade in grades if grade == "没交")
    submitted = [grade for grade in grades if grade and grade != "没交"]
    if not submitted:
        return "作业期间未见提交记录，需要尽快补交并跟进基础完成情况。"
    strong_count = sum(1 for grade in submitted if grade in {"A", "A+", "B+"})
    weak_count = sum(1 for grade in submitted if grade in {"C", "D", "E"})
    if missing_count and strong_count >= max(1, len(submitted) - 1):
        return "整体质量较稳定，但存在缺交记录，需要补齐连续性。"
    if missing_count:
        return "有阶段性提交，但连续性不足，需重点跟进缺交部分。"
    if strong_count == len(submitted):
        return "全程表现稳定，完成质量较高。"
    if weak_count >= max(1, len(submitted) // 2):
        return "基础完成情况偏弱，后续需要加强过程说明和质量稳定性。"
    return "整体能完成主要要求，部分天数质量有波动，建议继续巩固。"


def normalize_student_review_text(value: Any, day_results: list[dict[str, Any]]) -> str:
    text = str(value or "").strip()
    text = re.sub(r"\s+", "，", text)
    if not text:
        return fallback_student_review(day_results)
    return text[:80]


def extract_llm_text(response: Any) -> str:
    output_text = str(getattr(response, "output_text", "") or "").strip()
    if output_text:
        return output_text
    choices = getattr(response, "choices", None)
    if choices:
        first_choice = choices[0]
        message = getattr(first_choice, "message", None)
        content = getattr(message, "content", "") if message is not None else ""
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, dict):
                    parts.append(str(item.get("text") or item.get("content") or ""))
                else:
                    parts.append(str(item))
            return "".join(parts).strip()
        return str(content or "").strip()
    return ""


def generate_student_period_reviews(
    summary_payload: dict[str, Any],
    model_name: str,
    api_key: str = "",
    base_url: str = "",
    api_type: str = "auto",
) -> dict[str, str]:
    api_key = str(api_key or os.getenv("OPENAI_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError("total_review_api_key/OPENAI_API_KEY is required for student period review generation")
    from openai import OpenAI

    students = summary_payload.get("students") if isinstance(summary_payload, dict) else []
    if not isinstance(students, list) or not students:
        return {}
    compact_students = []
    for student in students:
        if not isinstance(student, dict):
            continue
        day_results = student.get("day_results")
        if not isinstance(day_results, list):
            day_results = []
        compact_students.append(
            {
                "student_name": str(student.get("student_name") or ""),
                "grades": [
                    {
                        "day": str(item.get("display_label") or item.get("day_label") or ""),
                        "grade": str(item.get("grade") or ""),
                        "status": str(item.get("status") or ""),
                        "summary": str(item.get("summary") or "")[:60],
                    }
                    for item in day_results
                    if isinstance(item, dict)
                ],
            }
        )

    client_kwargs: dict[str, Any] = {"api_key": api_key}
    if base_url:
        client_kwargs["base_url"] = base_url.rstrip("/")
    client = OpenAI(**client_kwargs)
    prompt = (
        "你是老师视角的作业期间总评助手。"
        "只根据每位学生每天的等级、提交状态和已有摘要，为每位学生写一句中文总评。"
        "不要重新批改，不要引入未提供的信息。"
        "评价要短，最多30个中文字符，重点概括稳定性、进步、退步、缺交或薄弱点。"
        "只输出JSON对象，键为学生姓名，值为总评文本。"
    )
    messages = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": json.dumps({"students": compact_students}, ensure_ascii=False)},
    ]
    resolved_api_type = (api_type or "auto").strip().lower()
    if resolved_api_type not in {"auto", "responses", "chat"}:
        raise RuntimeError("total_review_api_type must be auto, responses, or chat")
    if resolved_api_type == "chat" or (resolved_api_type == "auto" and base_url):
        response = client.chat.completions.create(
            model=model_name,
            messages=messages,
            temperature=0.2,
        )
    else:
        response = client.responses.create(
            model=model_name,
            input=messages,
        )
    text = extract_llm_text(response)
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"model returned invalid JSON for student period reviews: {text}") from exc
    if not isinstance(parsed, dict):
        raise RuntimeError("model returned non-object student period reviews")
    return {str(key): str(value).strip() for key, value in parsed.items()}


def student_period_review_table_to_image(
    title: str,
    summary_payload: dict[str, Any],
    review_by_student: dict[str, str],
    output_path: Path,
) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    days = summary_payload.get("days") if isinstance(summary_payload, dict) else []
    students = summary_payload.get("students") if isinstance(summary_payload, dict) else []
    days = days if isinstance(days, list) else []
    students = students if isinstance(students, list) else []

    name_width = 140
    day_width = 54
    review_width = 330
    column_widths = [name_width, *([day_width] * len(days)), review_width]
    table_width = sum(column_widths)
    padding_x = 8
    padding_y = 7
    title_height = 0 if not title else 42
    header_height = 34
    row_min_height = 38
    body_font = find_font(17)
    header_font = find_font(17, bold=True)
    title_font = find_font(23, bold=True)
    line_height = 25

    probe = Image.new("RGB", (10, 10), "white")
    draw = ImageDraw.Draw(probe)
    wrapped_reviews: list[list[str]] = []
    row_heights: list[int] = []
    for student in students:
        if not isinstance(student, dict):
            wrapped = [""]
        else:
            name = str(student.get("student_name") or "")
            day_results = student.get("day_results")
            if not isinstance(day_results, list):
                day_results = []
            review_text = normalize_student_review_text(review_by_student.get(name), day_results)
            wrapped = wrap_text(draw, review_text, body_font, review_width - padding_x * 2)
        wrapped_reviews.append(wrapped)
        row_heights.append(max(row_min_height, padding_y * 2 + len(wrapped) * line_height))

    canvas_width = table_width + 2
    canvas_height = title_height + header_height + sum(row_heights) + 2
    image = Image.new("RGB", (canvas_width, canvas_height), "white")
    draw = ImageDraw.Draw(image)
    y = 0
    if title:
        draw.text((8, 8), title, fill="#111827", font=title_font)
        y = title_height

    header_fill = "#1F4E79"
    grid = "#CFCFCF"
    x = 0
    headers = ["姓名", *[str(day.get("display_label") or day.get("day_label") or "") for day in days], "总评"]
    for header, width in zip(headers, column_widths):
        draw.rectangle((x, y, x + width, y + header_height), fill=header_fill, outline=grid)
        bbox = draw.textbbox((0, 0), header, font=header_font)
        draw.text((x + (width - (bbox[2] - bbox[0])) / 2, y + 6), header, fill="white", font=header_font)
        x += width
    y += header_height

    for student, row_height, review_lines in zip(students, row_heights, wrapped_reviews):
        if not isinstance(student, dict):
            continue
        name = str(student.get("student_name") or "")
        day_results = student.get("day_results")
        if not isinstance(day_results, list):
            day_results = []
        grades_by_label = {
            str(item.get("display_label") or ""): str(item.get("grade") or "")
            for item in day_results
            if isinstance(item, dict)
        }
        cells = [name, *[grades_by_label.get(str(day.get("display_label") or ""), "没交") for day in days]]
        x = 0
        for cell, width in zip(cells, column_widths[:-1]):
            draw.rectangle((x, y, x + width, y + row_height), fill="white", outline=grid)
            bbox = draw.textbbox((0, 0), cell, font=body_font)
            draw.text(
                (x + (width - (bbox[2] - bbox[0])) / 2, y + (row_height - (bbox[3] - bbox[1])) / 2 - 1),
                cell,
                fill="#111827",
                font=body_font,
            )
            x += width
        draw.rectangle((x, y, x + review_width, y + row_height), fill="white", outline=grid)
        text_y = y + padding_y
        for line in review_lines:
            draw.text((x + padding_x, text_y), line, fill="#111827", font=body_font)
            text_y += line_height
        y += row_height

    image.save(output_path)


def total_review_text_to_image(title: str, review_text: str, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    title_font = find_font(26, bold=True)
    body_font = find_font(20)
    probe = Image.new("RGB", (10, 10), "white")
    draw = ImageDraw.Draw(probe)
    max_width = 1040
    wrapped_lines: list[str] = []
    for paragraph in str(review_text or "").splitlines():
        if not paragraph.strip():
            wrapped_lines.append("")
            continue
        current = ""
        for char in paragraph:
            test = current + char
            if current and text_width(draw, test, body_font) > max_width:
                wrapped_lines.append(current)
                current = char
            else:
                current = test
        wrapped_lines.append(current)
    if not wrapped_lines:
        wrapped_lines = [""]

    line_height = 32
    height = 60 + len(wrapped_lines) * line_height + 40
    image = Image.new("RGB", (1120, height), "white")
    draw = ImageDraw.Draw(image)
    draw.text((20, 16), title, fill="#111827", font=title_font)
    y = 70
    for line in wrapped_lines:
        draw.text((20, y), line, fill="#1F2937", font=body_font)
        y += line_height
    image.save(output_path)


def generate_total_review(summary_payload: dict[str, Any], model_name: str) -> str:
    api_key = str(os.getenv("OPENAI_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is required for total review generation")
    from openai import OpenAI

    client = OpenAI(api_key=api_key)
    prompt = (
        "你是老师视角的作业总评助手。"
        "只根据输入的汇总数据写一段简短总评，不要重新批改，不要引入未提供的信息。"
        "输出 2 到 4 句中文，语气自然、客观、简洁。"
    )
    response = client.responses.create(
        model=model_name,
        input=[
            {"role": "system", "content": prompt},
            {"role": "user", "content": json.dumps(summary_payload, ensure_ascii=False)},
        ],
    )
    text = getattr(response, "output_text", "") or ""
    text = str(text).strip()
    if not text:
        raise RuntimeError("model returned empty total review")
    return text


def image_payload(path: Path) -> dict[str, Any]:
    data = path.read_bytes()
    return {
        "msgtype": "image",
        "image": {
            "base64": base64.b64encode(data).decode("ascii"),
            "md5": hashlib.md5(data).hexdigest(),
        },
    }


def send_wecom_markdown(webhook_url: str, message: str) -> tuple[bool, str]:
    if not webhook_url.strip():
        return False, "wecom_webhook_url is empty"
    payload = json.dumps(
        {"msgtype": "markdown", "markdown": {"content": message}},
        ensure_ascii=False,
    ).encode("utf-8")
    request = urllib.request.Request(
        webhook_url,
        data=payload,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            body = response.read().decode("utf-8", errors="replace")
    except urllib.error.URLError as exc:
        return False, str(exc)
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return False, body
    return str(data.get("errcode", "0")) == "0", body


def send_wecom_image(webhook_url: str, image_path: Path) -> tuple[bool, str]:
    if not webhook_url.strip():
        return False, "wecom_webhook_url is empty"
    payload = json.dumps(image_payload(image_path), ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        webhook_url,
        data=payload,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            body = response.read().decode("utf-8", errors="replace")
    except urllib.error.URLError as exc:
        return False, str(exc)
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return False, body
    return str(data.get("errcode", "0")) == "0", body


def require_wecom_app_config(config: ReporterConfig) -> tuple[str, int, str, str]:
    missing = []
    if not config.wecom_corp_id:
        missing.append("WECOM_CORP_ID/wecom_corp_id")
    if not config.wecom_agent_id:
        missing.append("WECOM_AGENT_ID/wecom_agent_id")
    if not config.wecom_agent_secret:
        missing.append("WECOM_AGENT_SECRET/wecom_agent_secret")
    if not config.wecom_to_user:
        missing.append("WECOM_TO_USER/wecom_to_user")
    if missing:
        raise RuntimeError(f"missing enterprise WeChat app config: {', '.join(missing)}")
    try:
        agent_id = int(config.wecom_agent_id)
    except ValueError as exc:
        raise RuntimeError("wecom_agent_id must be an integer") from exc
    return config.wecom_corp_id, agent_id, config.wecom_agent_secret, config.wecom_to_user


def wecom_api_json(url: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8"} if payload is not None else {},
        method="POST" if payload is not None else "GET",
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        body = response.read().decode("utf-8", errors="replace")
    try:
        parsed = json.loads(body)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"enterprise WeChat returned non-JSON response: {body}") from exc
    return parsed


def get_wecom_access_token(corp_id: str, agent_secret: str) -> str:
    url = (
        "https://qyapi.weixin.qq.com/cgi-bin/gettoken"
        f"?corpid={urllib.parse.quote(corp_id)}&corpsecret={urllib.parse.quote(agent_secret)}"
    )
    data = wecom_api_json(url)
    if str(data.get("errcode", "0")) != "0":
        raise RuntimeError(f"enterprise WeChat gettoken failed: {data}")
    token = str(data.get("access_token") or "").strip()
    if not token:
        raise RuntimeError(f"enterprise WeChat gettoken returned empty access_token: {data}")
    return token


def upload_wecom_image(access_token: str, image_path: Path) -> str:
    boundary = f"----ReviewReporter{uuid.uuid4().hex}"
    file_bytes = image_path.read_bytes()
    filename = image_path.name.encode("utf-8").decode("latin1")
    parts = [
        f"--{boundary}\r\n".encode("ascii"),
        f'Content-Disposition: form-data; name="media"; filename="{filename}"\r\n'.encode("latin1"),
        b"Content-Type: image/png\r\n\r\n",
        file_bytes,
        b"\r\n",
        f"--{boundary}--\r\n".encode("ascii"),
    ]
    body = b"".join(parts)
    url = f"https://qyapi.weixin.qq.com/cgi-bin/media/upload?access_token={urllib.parse.quote(access_token)}&type=image"
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}", "Content-Length": str(len(body))},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        response_body = response.read().decode("utf-8", errors="replace")
    try:
        data = json.loads(response_body)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"enterprise WeChat upload returned non-JSON response: {response_body}") from exc
    if str(data.get("errcode", "0")) != "0":
        raise RuntimeError(f"enterprise WeChat upload image failed: {data}")
    media_id = str(data.get("media_id") or "").strip()
    if not media_id:
        raise RuntimeError(f"enterprise WeChat upload returned empty media_id: {data}")
    return media_id


def send_wecom_app_image(config: ReporterConfig, access_token: str, image_path: Path) -> tuple[bool, str]:
    _, agent_id, _, to_user = require_wecom_app_config(config)
    try:
        media_id = upload_wecom_image(access_token, image_path)
        data = wecom_api_json(
            f"https://qyapi.weixin.qq.com/cgi-bin/message/send?access_token={urllib.parse.quote(access_token)}",
            {
                "touser": to_user,
                "msgtype": "image",
                "agentid": agent_id,
                "image": {"media_id": media_id},
                "safe": 0,
            },
        )
    except Exception as exc:
        return False, str(exc)
    ok = str(data.get("errcode", "0")) == "0"
    return ok, json.dumps(data, ensure_ascii=False)


def prepare_wecom_app_access_token(config: ReporterConfig) -> str:
    corp_id, _, agent_secret, _ = require_wecom_app_config(config)
    return get_wecom_access_token(corp_id, agent_secret)


def close_assignment_in_receiver(
    config: ReporterConfig,
    school_name: str,
    assignment_name: str,
    assignment_id: str,
    note: str = "",
) -> tuple[bool, str]:
    if not config.receiver_base_url:
        return False, "receiver_base_url is empty"
    payload = json.dumps(
        {
            "school_name": school_name,
            "assignment_name": assignment_name,
            "assignment_id": assignment_id,
            "closed_by": "reporter",
            "delete_results": config.delete_results_after_close,
            "note": note,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if config.receiver_admin_token:
        headers["Authorization"] = f"Bearer {config.receiver_admin_token}"
        headers["X-Admin-Token"] = config.receiver_admin_token
    request = urllib.request.Request(
        config.receiver_base_url.rstrip("/") + "/api/assignments/close",
        data=payload,
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            body = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return False, f"HTTP {exc.code}: {body}"
    except urllib.error.URLError as exc:
        return False, str(exc)
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return False, body
    return bool(data.get("success")), json.dumps(data, ensure_ascii=False)


def resolve_effective_report_mode(config: ReporterConfig, task_end_date: date | None = None) -> str:
    mode = config.report_mode or "auto"
    if mode in {"daily", "final"}:
        return mode
    if mode != "auto":
        raise ValueError("report_mode must be auto, daily, or final")
    if task_end_date and date.today() >= task_end_date:
        return "final"
    return "daily"


def run_once(config: ReporterConfig, dry_run: bool, mark_dry_run: bool, skip_total_review: bool = False) -> bool:
    init_db(config.database_path)
    rows = list_open_results(config.database_path, max(1, config.limit))
    if not rows:
        print(f"[{now_text()}] No pending review results.")
        return False

    roster = load_roster(config.roster_csv_path)
    grouped_rows = group_rows_by_assignment(rows)
    handled_any = False

    app_access_token = ""
    if not dry_run and config.wecom_send_mode == "app":
        try:
            app_access_token = prepare_wecom_app_access_token(config)
        except Exception as exc:
            print(f"[{now_text()}] enterprise-wechat app config/token FAILED {exc}")
            app_access_token = ""

    for (school_name, assignment_key, task_start_text, task_end_text), group_items in grouped_rows.items():
        explicit_task_start_date = parse_ymd_date(task_start_text)
        explicit_task_end_date = parse_ymd_date(task_end_text)
        task_start_date = explicit_task_start_date
        task_end_date = explicit_task_end_date
        effective_mode = resolve_effective_report_mode(config, task_end_date)
        if effective_mode == "final":
            work_groups: list[tuple[str, str, list[dict[str, Any]]]] = [("", assignment_key, group_items)]
        else:
            work_groups = [
                (day_key, day_assignment_key, day_items)
                for (_day_school, day_assignment_key, day_key, _day_start, _day_end), day_items in group_rows(group_items).items()
            ]

        for learning_day_key, _work_assignment_key, work_items in work_groups:
            pending_column = "reported_at" if effective_mode == "final" else "reminded_at"
            pending_rows = [row for row in work_items if not row.get(pending_column)]
            if not pending_rows:
                continue

            include_evaluations = True
            if effective_mode == "final":
                missing_end_date = task_end_date
            elif task_end_date:
                missing_end_date = min(date.today(), task_end_date)
            else:
                missing_end_date = None
            report_rows = work_items if effective_mode == "final" else pending_rows
            image_paths = build_report_images(
                report_rows,
                roster,
                config.output_dir,
                task_start_date,
                task_end_date,
                include_evaluations=include_evaluations,
                include_missing=True,
                missing_end_date=missing_end_date,
                group_by_day=effective_mode != "final",
                missing_source_rows=group_items,
            )
            total_review = ""
            if effective_mode != "final":
                print(f"[{now_text()}] Daily mode: skipped model total review.")
            elif skip_total_review:
                print(f"[{now_text()}] Skipped model total review.")
            else:
                summary_payload = build_student_period_review_payload(report_rows, roster)
                review_by_student = generate_student_period_reviews(
                    summary_payload,
                    config.total_review_model,
                    config.total_review_api_key,
                    config.total_review_base_url,
                    config.total_review_api_type,
                )
                total_review = json.dumps(review_by_student, ensure_ascii=False)
                safe_school = "".join(char if char.isalnum() else "_" for char in school_name)[:30]
                safe_assignment = "".join(char if char.isalnum() else "_" for char in assignment_key)[:60] or uuid.uuid4().hex[:8]
                total_review_path = config.output_dir / f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{safe_school}-{safe_assignment}-student-period-review.png"
                title = f"{task_window_label(task_start_date, task_end_date) or '总评'} 作业期间总评"
                student_period_review_table_to_image(title, summary_payload, review_by_student, total_review_path)
                image_paths.append(total_review_path)

            message = build_message(pending_rows)
            print(f"[{now_text()}] Report mode: {effective_mode}")
            print(f"[{now_text()}] Group: {school_name} / {assignment_key} / {learning_day_key or 'all-days'}")
            print(message)
            if total_review:
                print(total_review)
            print(f"[{now_text()}] Generated {len(image_paths)} report image(s):")
            for path in image_paths:
                print(f"- {path}")
            result_ids = [int(row["id"]) for row in pending_rows]
            report_batch_id = uuid.uuid4().hex[:12]

            if dry_run:
                print(f"[{now_text()}] Dry run: skipped enterprise WeChat image notification.")
                if mark_dry_run:
                    if effective_mode == "final":
                        mark_results(config.database_path, result_ids, "reported_at", "report_batch_id", report_batch_id)
                    else:
                        mark_results(config.database_path, result_ids, "reminded_at", "reminder_batch_id", report_batch_id)
                    print(f"[{now_text()}] Marked {len(result_ids)} result(s) as {effective_mode} sent for local testing.")
                handled_any = True
                continue

            send_results = []
            for image_path in image_paths:
                if config.wecom_send_mode == "app":
                    if not app_access_token:
                        ok, response = False, "enterprise WeChat app access_token is unavailable"
                    else:
                        ok, response = send_wecom_app_image(config, app_access_token, image_path)
                else:
                    ok, response = send_wecom_image(config.wecom_webhook_url, image_path)
                send_results.append(ok)
                print(f"[{now_text()}] enterprise-wechat {config.wecom_send_mode} image {image_path.name}: {'OK' if ok else 'FAILED'} {response}")
            all_sent = bool(send_results) and all(send_results)
            can_mark_without_webhook = (
                config.wecom_send_mode == "webhook"
                and not config.wecom_webhook_url.strip()
                and config.mark_reported_without_webhook
            )
            if all_sent or can_mark_without_webhook:
                if effective_mode == "final":
                    mark_results(config.database_path, result_ids, "reported_at", "report_batch_id", report_batch_id)
                    if config.close_assignment_after_final:
                        if explicit_task_end_date:
                            first_row = pending_rows[0]
                            ok, response = close_assignment_in_receiver(
                                config,
                                school_name,
                                str(first_row.get("assignment_name") or assignment_key),
                                "",
                                note=f"final report sent at {now_text()}",
                            )
                            print(f"[{now_text()}] close assignment in receiver: {'OK' if ok else 'FAILED'} {response}")
                        else:
                            print(f"[{now_text()}] Skipped closing assignment in receiver: task_end_date is empty.")
                else:
                    mark_results(config.database_path, result_ids, "reminded_at", "reminder_batch_id", report_batch_id)
                print(f"[{now_text()}] Marked {len(result_ids)} result(s) as {effective_mode} sent.")
                handled_any = True
                continue

            print(f"[{now_text()}] Results remain unreported.")

    if not handled_any:
        print(f"[{now_text()}] No pending groups matched the current reporting mode.")
    return handled_any

def main() -> int:
    parser = argparse.ArgumentParser(description="Summarize unreported homework review results and send them to enterprise WeChat.")
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--mark-dry-run", action="store_true")
    parser.add_argument("--skip-total-review", action="store_true")
    args = parser.parse_args()

    config = load_config(Path(args.config).resolve())
    if args.once:
        run_once(config, args.dry_run, args.mark_dry_run, args.skip_total_review)
        return 0

    print(f"Reporter started. Database: {config.database_path}")
    print(f"Interval: {config.poll_interval_seconds}s")
    try:
        while True:
            run_once(config, args.dry_run, args.mark_dry_run, args.skip_total_review)
            time.sleep(max(10, config.poll_interval_seconds))
    except KeyboardInterrupt:
        print("\nStopping reporter.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
