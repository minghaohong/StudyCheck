"""成绩统计只读数据层。

所有对云端评审库（review_results.db）的访问都复用
``dashboard.review_repository._readonly_connection``（``mode=ro`` + ``query_only``），
因此本模块不会、也无法写评审库。教师结论来自 Django 自身数据库的
``TeacherFeedback``，两者通过 review_result_id / submission_id 在内存中合并。
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from pathlib import Path

from django.db.models import Q

from dashboard.models import TeacherFeedback
from dashboard.review_repository import (
    LATEST_RECORD_CONDITION,
    STATUS_LABELS,
    ReviewDataError,
    _readonly_connection,
)

# 最终结论分桶：无论 AI 自查 / 云端收件层原始状态如何，叠加教师结论后归一到这五类。
FINAL_BUCKETS = {
    "passed": "通过",
    "returned": "退回修改",
    "warning": "需注意",
    "failed": "未通过",
    "error": "异常/待复核",
}

SELF_CHECK_PREFIX = "self_check_"

CSV_HEADERS = (
    "学校",
    "班级",
    "学生编号",
    "姓名",
    "作业",
    "提交版本",
    "提交时间",
    "AI 分数",
    "AI 状态",
    "教师结论",
    "教师反馈",
)

CSV_INJECTION_PREFIXES = ("=", "+", "-", "@")


@dataclass
class CoreRow:
    """一行"当前最新提交"的窄字段（用于聚合与合并教师反馈）。"""

    row_id: int
    school_name: str
    class_name: str
    student_id: str
    student_name: str
    assignment_name: str
    assignment_key: str
    checked_at: str
    score: float
    max_score: float
    status: str
    updated_at: str
    submission_id: str = ""
    submission_version: int = 1


@dataclass(frozen=True)
class EnrichedRow:
    """面向页面与 CSV 的完整一行。"""

    core: CoreRow
    final_bucket: str
    final_label: str
    teacher_decision: str
    teacher_comment: str
    ai_status_label: str


@dataclass(frozen=True)
class StatisticsSummary:
    submitted_count: int
    roster_count: int
    not_submitted_count: int
    passed_count: int
    returned_count: int
    warning_count: int
    failed_count: int
    error_count: int
    average_score: float | None
    average_max_score: float | None
    version_distribution: tuple[tuple[int, int], ...]


def parse_filters(query) -> dict:
    """从 request.GET 解析筛选条件（纯读取，无副作用）。"""
    return {
        "school": str(query.get("school") or "").strip()[:120],
        "class_name": str(query.get("class_name") or "").strip()[:120],
        "assignment": str(query.get("assignment") or "").strip()[:160],
        "student": str(query.get("student") or "").strip()[:80],
        "date_from": str(query.get("date_from") or "").strip(),
        "date_to": str(query.get("date_to") or "").strip(),
        "final_status": str(query.get("final_status") or "").strip(),
        "show_history": str(query.get("show_history") or "").strip().lower() in {"1", "on", "true", "yes"},
    }


def _column_set(connection) -> set[str]:
    return {
        str(row["name"])
        for row in connection.execute("PRAGMA table_info(review_results)").fetchall()
    }


def _dynamic_select(columns: set[str]) -> tuple[str, list[str]]:
    """兼容旧库：student_id / class_name 缺失时退化为空字符串。"""
    fields = [
        "current.id",
        "current.school_name",
        "current.student_name",
        "current.assignment_name",
        "current.assignment_key",
        "current.checked_at",
        "current.score",
        "current.max_score",
        "current.status",
        "current.updated_at",
    ]
    fields.append("current.student_id" if "student_id" in columns else "'' AS student_id")
    fields.append("current.class_name" if "class_name" in columns else "'' AS class_name")
    return ", ".join(fields)


def _build_where(filters: dict, columns: set[str]) -> tuple[str, list[object]]:
    clauses: list[str] = []
    params: list[object] = []

    def add_like(column: str, value: str) -> None:
        if value:
            clauses.append(f"{column} LIKE ?")
            params.append(f"%{value}%")

    add_like("current.school_name", filters.get("school", ""))
    if "class_name" in columns:
        add_like("current.class_name", filters.get("class_name", ""))
    add_like("current.assignment_name", filters.get("assignment", ""))
    student = filters.get("student", "")
    if student:
        if "student_id" in columns:
            clauses.append("(current.student_name LIKE ? OR current.student_id LIKE ?)")
            params.extend([f"%{student}%", f"%{student}%"])
        else:
            clauses.append("current.student_name LIKE ?")
            params.append(f"%{student}%")

    date_from = filters.get("date_from", "")
    if date_from:
        clauses.append("current.checked_at >= ?")
        params.append(f"{date_from}T00:00:00")
    date_to = filters.get("date_to", "")
    if date_to:
        clauses.append("current.checked_at <= ?")
        params.append(f"{date_to}T23:59:59")

    return " AND ".join(clauses) if clauses else "1=1", params


def _bucket_for(status: str, teacher_decision: str) -> str:
    """最终结论分桶：教师结论优先，note/无教师结论时回落 AI/云端层。"""
    if teacher_decision == TeacherFeedback.Decision.APPROVED:
        return "passed"
    if teacher_decision == TeacherFeedback.Decision.RETURNED:
        return "returned"
    value = (status or "").strip()
    if value in {"passed", "self_check_passed", "teacher_approved"}:
        return "passed"
    if value in {"returned_for_revision"}:
        return "returned"
    if value in {"warning", "self_check_warning"}:
        return "warning"
    if value in {"failed", "self_check_failed"}:
        return "failed"
    return "error"


def _teacher_decision_label(decision: str) -> str:
    return {
        TeacherFeedback.Decision.APPROVED: "教师确认通过",
        TeacherFeedback.Decision.RETURNED: "教师退回修改",
        TeacherFeedback.Decision.NOTE: "教师备注",
    }.get(decision, "")


def _fetch_core_rows(connection, filters: dict, columns: set[str]) -> list[CoreRow]:
    where_sql, params = _build_where(filters, columns)
    select_sql = _dynamic_select(columns)
    latest_clause = "" if filters.get("show_history") else f" AND {LATEST_RECORD_CONDITION}"
    rows = connection.execute(
        f"""
        SELECT {select_sql}
        FROM review_results AS current
        WHERE {where_sql}{latest_clause}
        ORDER BY current.checked_at DESC, current.id DESC
        """,
        params,
    ).fetchall()
    return [
        CoreRow(
            row_id=int(row["id"]),
            school_name=str(row["school_name"] or "").strip(),
            class_name=str(row["class_name"] or "").strip(),
            student_id=str(row["student_id"] or "").strip(),
            student_name=str(row["student_name"] or "").strip(),
            assignment_name=str(row["assignment_name"] or "").strip(),
            assignment_key=str(row["assignment_key"] or "").strip(),
            checked_at=str(row["checked_at"] or "").strip(),
            score=float(row["score"] or 0),
            max_score=float(row["max_score"] or 0),
            status=str(row["status"] or "").strip(),
            updated_at=str(row["updated_at"] or "").strip(),
        )
        for row in rows
    ]


def _attach_submission_versions(connection, rows: list[CoreRow]) -> None:
    """按 review_result_id 挂上最高提交版本号与对应 submission_id（历史台账只读）。"""
    has_ledger = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='submissions'"
    ).fetchone() is not None
    if not has_ledger or not rows:
        return
    record_ids = sorted({row.row_id for row in rows})
    # 分段避免 SQLite 变量数上限
    by_record: dict[int, CoreRow] = {}
    id_lists = [record_ids[i:i + 200] for i in range(0, len(record_ids), 200)]
    for chunk in id_lists:
        placeholders = ", ".join("?" for _ in chunk)
        ledger_rows = connection.execute(
            f"""
            SELECT review_result_id, submission_id, version
            FROM submissions
            WHERE review_result_id IN ({placeholders})
            ORDER BY version DESC, id DESC
            """,
            chunk,
        ).fetchall()
        for ledger_row in ledger_rows:
            rid = int(ledger_row["review_result_id"])
            if rid not in by_record:
                by_record[rid] = None
                # 该 rid 第一条即最高版本（已按 version DESC）
                for row in rows:
                    if row.row_id == rid:
                        row.submission_id = str(ledger_row["submission_id"] or "")
                        row.submission_version = int(ledger_row["version"] or 1)
                        break


def _merge_teacher_feedback(rows: list[CoreRow]) -> dict[int, EnrichedRow]:
    """从 Django 库读取教师反馈并与评审行合并（每个评审行取最近一条教师结论）。"""
    record_ids = {row.row_id for row in rows}
    submission_ids = {row.submission_id for row in rows if row.submission_id}
    feedback_by_record: dict[int, TeacherFeedback] = {}
    feedback_by_submission: dict[str, TeacherFeedback] = {}
    if record_ids or submission_ids:
        query = Q()
        if record_ids:
            query |= Q(review_record_id__in=record_ids)
        if submission_ids:
            query |= Q(submission_id__in=submission_ids)
        for feedback in TeacherFeedback.objects.filter(query).order_by("-created_at", "-id"):
            rid = int(feedback.review_record_id or 0)
            if rid and rid not in feedback_by_record:
                feedback_by_record[rid] = feedback
            sid = (feedback.submission_id or "").strip()
            if sid and sid not in feedback_by_submission:
                feedback_by_submission[sid] = feedback

    enriched: dict[int, EnrichedRow] = {}
    for row in rows:
        feedback = feedback_by_record.get(row.row_id) or feedback_by_submission.get(row.submission_id)
        decision = feedback.decision if feedback else ""
        comment = (feedback.comment or "").strip() if feedback else ""
        bucket = _bucket_for(row.status, decision)
        enriched[row.row_id] = EnrichedRow(
            core=row,
            final_bucket=bucket,
            final_label=FINAL_BUCKETS[bucket],
            teacher_decision=decision,
            teacher_comment=comment,
            ai_status_label=STATUS_LABELS.get(row.status, row.status or "未知"),
        )
    return enriched


def _load(database_path: Path | str, filters: dict) -> tuple[list[CoreRow], dict[int, EnrichedRow]]:
    with _readonly_connection(database_path) as connection:
        columns = _column_set(connection)
        rows = _fetch_core_rows(connection, filters, columns)
        _attach_submission_versions(connection, rows)
    enriched = _merge_teacher_feedback(rows)
    return rows, enriched


def _roster_students(connection, filters: dict, columns: set[str]) -> set[tuple[str, str]]:
    """学生名册口径：评审库中出现过的 (学校, 学生姓名) 去重。"""
    school = filters.get("school", "")
    clause = " WHERE current.school_name LIKE ?" if school else ""
    params = [f"%{school}%"] if school else []
    rows = connection.execute(
        f"""
        SELECT DISTINCT current.school_name, current.student_name
        FROM review_results AS current{clause}
        """,
        params,
    ).fetchall()
    return {(str(r["school_name"] or "").strip(), str(r["student_name"] or "").strip()) for r in rows}


def build_summary(database_path: Path | str, filters: dict) -> StatisticsSummary:
    rows, enriched = _load(database_path, filters)

    bucket_filter = filters.get("final_status", "")
    if bucket_filter in FINAL_BUCKETS:
        rows = [row for row in rows if enriched[row.row_id].final_bucket == bucket_filter]

    passed = sum(1 for r in rows if enriched[r.row_id].final_bucket == "passed")
    returned = sum(1 for r in rows if enriched[r.row_id].final_bucket == "returned")
    warning = sum(1 for r in rows if enriched[r.row_id].final_bucket == "warning")
    failed = sum(1 for r in rows if enriched[r.row_id].final_bucket == "failed")
    error = sum(1 for r in rows if enriched[r.row_id].final_bucket == "error")

    score_sum = sum(r.score for r in rows)
    max_score_sum = sum(r.max_score for r in rows)
    average_score = round(score_sum / len(rows), 2) if rows else None
    average_max_score = round(max_score_sum / len(rows), 2) if rows else None

    version_counter: dict[int, int] = {}
    for r in rows:
        version_counter[r.submission_version] = version_counter.get(r.submission_version, 0) + 1
    version_distribution = tuple(sorted(version_counter.items()))

    # 未交口径：学校范围内名册人数 - 该筛选条件下已提交的学生数。
    with _readonly_connection(database_path) as connection:
        columns = _column_set(connection)
        roster = _roster_students(connection, filters, columns)
    submitted_students = {(r.school_name, r.student_name) for r in rows}
    not_submitted = max(0, len(roster - submitted_students))

    return StatisticsSummary(
        submitted_count=len(rows),
        roster_count=len(roster),
        not_submitted_count=not_submitted,
        passed_count=passed,
        returned_count=returned,
        warning_count=warning,
        failed_count=failed,
        error_count=error,
        average_score=average_score,
        average_max_score=average_max_score,
        version_distribution=version_distribution,
    )


def iter_enriched_rows(database_path: Path | str, filters: dict) -> list[EnrichedRow]:
    """返回当前筛选下全部（已叠加最终结论）的行，页面分页与导出共用同一口径。"""
    rows, enriched = _load(database_path, filters)
    bucket_filter = filters.get("final_status", "")
    result = [enriched[r.row_id] for r in rows]
    if bucket_filter in FINAL_BUCKETS:
        result = [e for e in result if e.final_bucket == bucket_filter]
    return result


def _csv_cell(value) -> str:
    text = "" if value is None else str(value)
    if text and text[0] in CSV_INJECTION_PREFIXES:
        text = "'" + text
    return text


def _row_to_csv_values(enriched: EnrichedRow) -> list[str]:
    core = enriched.core
    score_text = (
        f"{core.score:g}/{core.max_score:g}" if core.max_score else f"{core.score:g}"
    )
    return [
        _csv_cell(core.school_name),
        _csv_cell(core.class_name),
        _csv_cell(core.student_id),
        _csv_cell(core.student_name),
        _csv_cell(core.assignment_name),
        _csv_cell(core.submission_version),
        _csv_cell(core.checked_at),
        _csv_cell(score_text),
        _csv_cell(enriched.ai_status_label),
        _csv_cell(_teacher_decision_label(enriched.teacher_decision)),
        _csv_cell(enriched.teacher_comment),
    ]


def csv_row_stream(rows: list[EnrichedRow]):
    """流式产出 CSV 字节：首行 UTF-8 BOM，单元格做公式注入转义。

    逐行写入 StringIO 缓冲后立即 yield 编码字节，不在内存中持有整份文件。
    """
    yield "\ufeff".encode("utf-8")
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(CSV_HEADERS)
    yield buffer.getvalue().encode("utf-8")
    buffer.seek(0)
    buffer.truncate(0)
    for enriched in rows:
        writer.writerow(_row_to_csv_values(enriched))
        yield buffer.getvalue().encode("utf-8")
        buffer.seek(0)
        buffer.truncate(0)
