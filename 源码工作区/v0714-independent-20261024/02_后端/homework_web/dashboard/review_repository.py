import json
import math
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterator, Mapping


STATUS_LABELS = {
    "passed": "通过",
    "warning": "需注意",
    "failed": "未通过",
    "error": "评审异常",
    "needs_manual_review": "待人工复核",
    "self_check_passed": "AI 自查通过",
    "self_check_failed": "AI 自查未通过",
    "self_check_warning": "AI 自查需注意",
    "self_check_error": "AI 自查异常",
    "teacher_approved": "教师确认通过",
    "returned_for_revision": "教师退回修改",
}

REQUIRED_COLUMNS = {
    "id",
    "school_name",
    "student_name",
    "assignment_name",
    "assignment_key",
    "learning_day_key",
    "learning_day_label",
    "checked_at",
    "score",
    "max_score",
    "status",
    "summary",
    "issues_json",
    "updated_at",
}

LATEST_RECORD_CONDITION = """
NOT EXISTS (
    SELECT 1
    FROM review_results AS newer
    WHERE newer.school_name = current.school_name
      AND newer.assignment_key = current.assignment_key
      AND newer.learning_day_key = current.learning_day_key
      AND newer.student_name = current.student_name
      AND (
          newer.updated_at > current.updated_at
          OR (newer.updated_at = current.updated_at AND newer.id > current.id)
      )
)
"""

BASE_SELECT_COLUMNS = """
current.id, current.school_name, current.student_name,
current.assignment_name, current.assignment_key,
current.learning_day_key, current.learning_day_label,
current.checked_at, current.score, current.max_score,
current.status, current.summary, current.issues_json, current.updated_at
"""


def _select_columns(connection: sqlite3.Connection) -> str:
    columns = {str(row["name"]) for row in connection.execute("PRAGMA table_info(review_results)")}
    student_id = "current.student_id" if "student_id" in columns else "'' AS student_id"
    # 老库可能没有 extra_json 列（更早的收件端版本），缺列时补空串，
    # 这样「学生自评」在历史库上只是不显示，而不是整页 500。
    extra_json = "current.extra_json" if "extra_json" in columns else "'' AS extra_json"
    pending_reason = (
        "current.grade_pending_reason"
        if "grade_pending_reason" in columns
        else "'' AS grade_pending_reason"
    )
    return f"{BASE_SELECT_COLUMNS}, {student_id}, {extra_json}, {pending_reason}"


class ReviewDataError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class ReviewAttachment:
    id: int
    review_result_id: int
    upload_id: str
    original_name: str
    stored_name: str
    content_type: str
    size_bytes: int
    sha256: str
    created_at: str


@dataclass(frozen=True)
class ReviewAnswerItem:
    question_id: str
    text: str


@dataclass(frozen=True)
class ReviewAnswerVideo:
    video_id: str
    video_number: int | None
    title: str
    items: tuple[ReviewAnswerItem, ...]


@dataclass(frozen=True)
class ReviewGradeChange:
    """review_history 的一行：一次被覆盖的旧版分数。

    changed_by / change_reason 只有新归档的行才有值（S4 补丁后接收端
    写入）；老行这两项为空串，页面如实显示“未记录”，不补编。
    """
    id: int
    review_result_id: int
    student_name: str
    score: float | None
    max_score: float | None
    version: int
    content_sha256: str
    archived_at: str
    changed_by: str = ""
    change_reason: str = ""


@dataclass(frozen=True)
class ReviewRecord:
    id: int
    school_name: str
    student_name: str
    assignment_name: str
    assignment_key: str
    learning_day_key: str
    learning_day_label: str
    checked_at: str
    checked_at_display: str
    # prof-batch2：批改器故障待复核时 score 为 None（不是 0），聚合时排除。
    score: float | None
    max_score: float
    status: str
    status_label: str
    summary: str
    issues: tuple[dict[str, str], ...]
    updated_at: str
    student_id: str = ""
    attachments: tuple[ReviewAttachment, ...] = ()
    # 学生自评（2026-11-20）：提交前学生自己写的一句判断，存在 extra_json 里。
    # 空串表示学生没写——教师端要显示「未填写」，不能拿 AI 的结论顶替。
    student_self_assessment: str = ""
    # prof-batch2：待复核原因（如 grader_fault），空串表示无。
    grade_pending_reason: str = ""
    # S4/A5：答案原文（extra_json.answers 解析后），无答案时为空元组。
    answers: tuple[ReviewAnswerVideo, ...] = ()


@dataclass(frozen=True)
class ReviewPage:
    records: tuple[ReviewRecord, ...]
    page_number: int
    total_pages: int
    total_count: int

    @property
    def has_previous(self) -> bool:
        return self.page_number > 1

    @property
    def has_next(self) -> bool:
        return self.page_number < self.total_pages

    @property
    def previous_page_number(self) -> int:
        return max(1, self.page_number - 1)

    @property
    def next_page_number(self) -> int:
        return min(self.total_pages, self.page_number + 1)


def _safe_page_number(value) -> int:
    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        return 1


def _format_checked_at(value: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        return "未记录"
    try:
        parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
    except ValueError:
        return normalized
    return parsed.strftime("%Y-%m-%d %H:%M")


def _parse_issues(value: str) -> tuple[dict[str, str], ...]:
    try:
        decoded = json.loads(value or "[]")
    except (TypeError, json.JSONDecodeError):
        return ()
    if not isinstance(decoded, list):
        return ()

    issues = []
    for item in decoded:
        if not isinstance(item, dict):
            continue
        issues.append(
            {
                "level": str(item.get("level") or "").strip(),
                "message": str(item.get("message") or "").strip(),
                "location": str(item.get("location") or "").strip(),
            }
        )
    return tuple(issues)


def _parse_extra(row: sqlite3.Row) -> dict:
    """读取收件端存下的 extra_json（学生自评、进度、逐卡答案都在里面）。

    老库没有这一列、或内容被截断/写坏时返回空字典：详情页少显示一块，
    但不能因为一条脏数据整页打不开。
    """
    try:
        raw = row["extra_json"]
    except (KeyError, IndexError):
        return {}
    try:
        decoded = json.loads(str(raw or "{}"))
    except (TypeError, ValueError):
        return {}
    return decoded if isinstance(decoded, dict) else {}


def _parse_answers(extra: dict) -> tuple[ReviewAnswerVideo, ...]:
    """A5：把 extra_json.answers 解析成按视频/题号排好的答案原文。

    结构（生产库实测，id 7467）：answers 是 {video_key: {video_number,
    title, answers: {题号: 文本}, attachments}}。脏数据只跳过该视频，
    不让整页打不开；空文本保留原样（教师要看到“学生交了空答案”）。
    """
    raw = extra.get("answers")
    if not isinstance(raw, dict):
        return ()
    videos: list[ReviewAnswerVideo] = []
    for video_id, entry in raw.items():
        if not isinstance(entry, dict):
            continue
        inner = entry.get("answers")
        if not isinstance(inner, dict):
            continue
        items = tuple(
            ReviewAnswerItem(question_id=str(qid), text=str(text or ""))
            for qid, text in sorted(inner.items(), key=lambda kv: str(kv[0]))
        )
        try:
            number = int(entry.get("video_number"))
        except (TypeError, ValueError):
            number = None
        videos.append(ReviewAnswerVideo(
            video_id=str(video_id),
            video_number=number,
            title=str(entry.get("title") or "").strip(),
            items=items,
        ))
    videos.sort(key=lambda v: (v.video_number is None, v.video_number or 0, v.video_id))
    return tuple(videos)


def _record_from_row(
    row: sqlite3.Row,
    attachments: tuple[ReviewAttachment, ...] = (),
) -> ReviewRecord:
    status = str(row["status"] or "").strip()
    learning_day_label = str(row["learning_day_label"] or "").strip()
    learning_day_key = str(row["learning_day_key"] or "").strip()
    extra = _parse_extra(row)
    return ReviewRecord(
        id=int(row["id"]),
        school_name=str(row["school_name"] or "").strip(),
        student_name=str(row["student_name"] or "").strip(),
        assignment_name=str(row["assignment_name"] or "").strip(),
        assignment_key=str(row["assignment_key"] or "").strip(),
        learning_day_key=learning_day_key,
        learning_day_label=learning_day_label or learning_day_key or "未标注学习日",
        checked_at=str(row["checked_at"] or "").strip(),
        checked_at_display=_format_checked_at(row["checked_at"]),
        score=None if row["score"] is None else float(row["score"]),
        max_score=float(row["max_score"] or 0),
        status=status,
        status_label=STATUS_LABELS.get(status, "未知状态"),
        summary=str(row["summary"] or "").strip(),
        issues=_parse_issues(row["issues_json"]),
        updated_at=str(row["updated_at"] or "").strip(),
        student_id=str(row["student_id"] or "").strip(),
        attachments=attachments,
        student_self_assessment=str(extra.get("student_self_assessment") or "").strip(),
        answers=_parse_answers(extra),
        grade_pending_reason=str(row["grade_pending_reason"] or "").strip()
        if "grade_pending_reason" in row.keys()
        else "",
    )


def _attachment_from_row(row: sqlite3.Row) -> ReviewAttachment:
    return ReviewAttachment(
        id=int(row["id"]),
        review_result_id=int(row["review_result_id"]),
        upload_id=str(row["upload_id"] or "").strip(),
        original_name=str(row["original_name"] or "").strip(),
        stored_name=str(row["stored_name"] or "").strip(),
        content_type=str(row["content_type"] or "").strip(),
        size_bytes=int(row["size_bytes"] or 0),
        sha256=str(row["sha256"] or "").strip(),
        created_at=str(row["created_at"] or "").strip(),
    )


def _attachment_table_exists(connection: sqlite3.Connection) -> bool:
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'review_attachments'"
    ).fetchone() is not None


def _attachments_for_record(
    connection: sqlite3.Connection,
    record_id: int,
) -> tuple[ReviewAttachment, ...]:
    if not _attachment_table_exists(connection):
        return ()
    rows = connection.execute(
        """
        SELECT id, review_result_id, upload_id, original_name, stored_name,
               content_type, size_bytes, sha256, created_at
        FROM review_attachments
        WHERE review_result_id = ?
        ORDER BY id
        """,
        (record_id,),
    ).fetchall()
    return tuple(_attachment_from_row(row) for row in rows)


@contextmanager
def _readonly_connection(database_path: Path | str) -> Iterator[sqlite3.Connection]:
    path = Path(database_path)
    if not path.is_file():
        raise ReviewDataError("database_unavailable")

    try:
        uri = f"{path.resolve().as_uri()}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=1.0)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only = ON")
            columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(review_results)").fetchall()
            }
            if not REQUIRED_COLUMNS.issubset(columns):
                raise ReviewDataError("database_schema_invalid")
            yield connection
    except ReviewDataError:
        raise
    except sqlite3.Error as exc:
        raise ReviewDataError("database_unavailable") from exc


def _paged_query(
    connection: sqlite3.Connection,
    where_clauses: list[str],
    parameters: list[object],
    page,
    per_page: int,
) -> ReviewPage:
    where_sql = " AND ".join([LATEST_RECORD_CONDITION, *where_clauses])
    count_row = connection.execute(
        f"SELECT COUNT(*) AS total FROM review_results AS current WHERE {where_sql}",
        parameters,
    ).fetchone()
    total_count = int(count_row["total"] if count_row else 0)
    total_pages = max(1, math.ceil(total_count / per_page))
    page_number = min(_safe_page_number(page), total_pages)
    offset = (page_number - 1) * per_page
    rows = connection.execute(
        f"""
        SELECT {_select_columns(connection)}
        FROM review_results AS current
        WHERE {where_sql}
        ORDER BY current.updated_at DESC, current.id DESC
        LIMIT ? OFFSET ?
        """,
        [*parameters, per_page, offset],
    ).fetchall()
    return ReviewPage(
        records=tuple(_record_from_row(row) for row in rows),
        page_number=page_number,
        total_pages=total_pages,
        total_count=total_count,
    )


def list_student_records(
    database_path: Path | str,
    school_name: str,
    student_name: str,
    *,
    page=1,
    per_page: int = 20,
) -> ReviewPage:
    with _readonly_connection(database_path) as connection:
        return _paged_query(
            connection,
            ["current.school_name = ?", "current.student_name = ?"],
            [school_name.strip(), student_name.strip()],
            page,
            per_page,
        )


def list_teacher_records(
    database_path: Path | str,
    *,
    filters: Mapping[str, str],
    page=1,
    per_page: int = 50,
) -> ReviewPage:
    where_clauses = []
    parameters: list[object] = []
    filter_columns = {
        "school": "current.school_name",
        "assignment": "current.assignment_name",
        "student": "current.student_name",
        "learning_day": "current.learning_day_label",
    }
    for filter_name, column_name in filter_columns.items():
        value = str(filters.get(filter_name) or "").strip()
        if value:
            where_clauses.append(f"{column_name} LIKE ?")
            parameters.append(f"%{value}%")

    status = str(filters.get("status") or "").strip()
    if status in STATUS_LABELS:
        where_clauses.append("current.status = ?")
        parameters.append(status)

    with _readonly_connection(database_path) as connection:
        return _paged_query(connection, where_clauses, parameters, page, per_page)


def list_latest_records(database_path: Path | str) -> tuple[ReviewRecord, ...]:
    """Return the latest row for every student/assignment/day combination.

    This deliberately remains a read-only repository operation.  Teacher
    dashboard statistics use the same latest-record rule as the visible
    submission list, so old retries cannot inflate completion or ranking.
    """
    with _readonly_connection(database_path) as connection:
        rows = connection.execute(
            f"""
            SELECT {_select_columns(connection)}
            FROM review_results AS current
            WHERE {LATEST_RECORD_CONDITION}
            ORDER BY current.assignment_name, current.learning_day_key,
                     current.school_name, current.student_name
            """
        ).fetchall()
        return tuple(_record_from_row(row) for row in rows)


def pending_review_count(database_path: Path | str) -> int:
    """待人工复核条数（最新评审行里 score IS NULL 的条数）。

    prof-batch2：批改器故障的提交写 NULL 而不是 0，教师端/日报用这个
    数展示「待复核 N 条」，不进最低分/平均分聚合。
    """
    with _readonly_connection(database_path) as connection:
        row = connection.execute(
            f"""
            SELECT COUNT(*) AS n
            FROM review_results AS current
            WHERE current.score IS NULL
              AND {LATEST_RECORD_CONDITION}
            """
        ).fetchone()
        return int(row["n"]) if row is not None else 0


def get_record(database_path: Path | str, record_id: int) -> ReviewRecord | None:
    with _readonly_connection(database_path) as connection:
        row = connection.execute(
            f"""
            SELECT {_select_columns(connection)}
            FROM review_results AS current
            WHERE current.id = ? AND {LATEST_RECORD_CONDITION}
            """,
            (record_id,),
        ).fetchone()
        if row is None:
            return None
        return _record_from_row(row, _attachments_for_record(connection, int(row["id"])))


def get_submission_record(
    database_path: Path | str,
    submission_identifier: str,
) -> tuple[ReviewRecord, "SubmissionVersion | None"] | None:
    """Resolve either the public submission id or the legacy review-result id."""
    identifier = str(submission_identifier or "").strip()
    with _readonly_connection(database_path) as connection:
        submission_row = None
        if connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='submissions'"
        ).fetchone():
            submission_row = connection.execute(
                """
                SELECT submission_id, version, parent_submission_id, content_sha256,
                       status, received_at, review_result_id
                FROM submissions
                WHERE submission_id = ?
                """,
                (identifier,),
            ).fetchone()
        record_id = submission_row["review_result_id"] if submission_row else None
        if record_id is None and identifier.isdigit():
            record_id = int(identifier)
        if record_id is None:
            return None
        row = connection.execute(
            f"SELECT {_select_columns(connection)} FROM review_results AS current WHERE current.id = ?",
            (record_id,),
        ).fetchone()
        if row is None:
            return None
        record = _record_from_row(row, _attachments_for_record(connection, int(row["id"])))
        version = _submission_version_from_row(submission_row) if submission_row else None
        return record, version


def submission_ids_for_records(
    database_path: Path | str,
    record_ids: list[int] | tuple[int, ...],
) -> dict[int, "SubmissionVersion"]:
    """Return the public immutable ledger identity for records on a list page."""
    normalized_ids = sorted({int(value) for value in record_ids})
    if not normalized_ids:
        return {}
    with _readonly_connection(database_path) as connection:
        if not connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='submissions'"
        ).fetchone():
            return {}
        placeholders = ",".join("?" for _ in normalized_ids)
        rows = connection.execute(
            f"""
            SELECT submission_id, version, parent_submission_id, content_sha256,
                   status, received_at, review_result_id
            FROM submissions
            WHERE review_result_id IN ({placeholders})
            ORDER BY version DESC, id DESC
            """,
            normalized_ids,
        ).fetchall()
    result: dict[int, SubmissionVersion] = {}
    for row in rows:
        record_id = int(row["review_result_id"])
        result.setdefault(record_id, _submission_version_from_row(row))
    return result


def get_attachment(database_path: Path | str, attachment_id: int) -> ReviewAttachment | None:
    with _readonly_connection(database_path) as connection:
        if not _attachment_table_exists(connection):
            return None
        row = connection.execute(
            """
            SELECT id, review_result_id, upload_id, original_name, stored_name,
                   content_type, size_bytes, sha256, created_at
            FROM review_attachments
            WHERE id = ?
            """,
            (attachment_id,),
        ).fetchone()
        return _attachment_from_row(row) if row else None


@dataclass(frozen=True)
class SubmissionVersion:
    submission_id: str
    version: int
    parent_submission_id: str
    content_sha256: str
    status: str
    status_label: str
    received_at: str
    review_result_id: int | None


def _submission_version_from_row(row: sqlite3.Row) -> SubmissionVersion:
    status = str(row["status"] or "received")
    return SubmissionVersion(
        submission_id=str(row["submission_id"] or ""),
        version=int(row["version"] or 1),
        parent_submission_id=str(row["parent_submission_id"] or ""),
        content_sha256=str(row["content_sha256"] or ""),
        status=status,
        status_label=STATUS_LABELS.get(status, status),
        received_at=str(row["received_at"] or ""),
        review_result_id=row["review_result_id"],
    )


def list_submission_versions(
    database_path: Path | str,
    *,
    school_name: str,
    assignment_key: str,
    student_id: str,
) -> tuple[SubmissionVersion, ...]:
    """Read the immutable cloud version ledger without modifying the receiver DB."""
    with _readonly_connection(database_path) as connection:
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='submissions'"
        ).fetchone()
        if not exists:
            return ()
        rows = connection.execute(
            """
            SELECT submission_id, version, parent_submission_id, content_sha256,
                   status, received_at, review_result_id
            FROM submissions
            WHERE school_name = ? AND assignment_key = ? AND student_id = ?
            ORDER BY version, id
            """,
            (school_name.strip(), assignment_key.strip(), student_id.strip()),
        ).fetchall()
    return tuple(_submission_version_from_row(row) for row in rows)


def list_review_history(
    database_path: Path | str,
    record_id: int,
) -> tuple[ReviewGradeChange, ...]:
    """A7：读 review_history 里该评审行的旧版分数（只新增不覆盖的证据）。

    表不存在（老库）返回空元组；changed_by/change_reason 两列不存在
    的老表同样返回空串，不报错。按归档时间排序。
    """
    with _readonly_connection(database_path) as connection:
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_history'"
        ).fetchone()
        if not exists:
            return ()
        columns = {row[1] for row in connection.execute("PRAGMA table_info(review_history)").fetchall()}
        extra_cols = ""
        if "changed_by" in columns:
            extra_cols += ", changed_by"
        if "change_reason" in columns:
            extra_cols += ", change_reason"
        rows = connection.execute(
            f"""
            SELECT id, review_result_id, student_name, score, max_score,
                   version, content_sha256, archived_at{extra_cols}
            FROM review_history
            WHERE review_result_id = ?
            ORDER BY archived_at, id
            """,
            (int(record_id),),
        ).fetchall()
    changes: list[ReviewGradeChange] = []
    for row in rows:
        data = dict(row)
        changes.append(ReviewGradeChange(
            id=int(data["id"]),
            review_result_id=int(data["review_result_id"]),
            student_name=str(data.get("student_name") or ""),
            score=None if data.get("score") is None else float(data["score"]),
            max_score=None if data.get("max_score") is None else float(data["max_score"]),
            version=int(data.get("version") or 0),
            content_sha256=str(data.get("content_sha256") or ""),
            archived_at=str(data.get("archived_at") or ""),
            changed_by=str(data.get("changed_by") or ""),
            change_reason=str(data.get("change_reason") or ""),
        ))
    return tuple(changes)
