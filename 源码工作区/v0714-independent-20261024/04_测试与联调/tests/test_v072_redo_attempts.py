# -*- coding: utf-8 -*-
"""v0.7.2 补做次数消费链路测试。

历史问题：老师设了「允许补做 2 次」，但学生端只有"待补做/已重交"两态，
次数既没落库也没消费，清缓存或换机就能无限重交。

本组用例锁死三件事：
1. 占用必须落库（``dashboard_redoattempt``），不是只在响应里算一次；
2. 同一份内容重复上传只占一次（``submission_id`` 去重）；
3. 次数用尽 / 未允许补做 / 最新反馈已通过，都不能再占用。
"""

import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from tests._layout import backend_root

RECEIVER_DIR = backend_root() / "receiver"
if str(RECEIVER_DIR) not in sys.path:
    sys.path.insert(0, str(RECEIVER_DIR))

import student_flow  # noqa: E402


SCHOOL = "示例学校"
STUDENT = "张三"
SID = "张三@示例学校"
ASSIGNMENT = "A-1"


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


def _make_django_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE dashboard_teacherfeedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            review_record_id INTEGER NOT NULL DEFAULT 0,
            submission_id TEXT NOT NULL DEFAULT '',
            student_id TEXT NOT NULL DEFAULT '',
            assignment_key TEXT NOT NULL DEFAULT '',
            school_name TEXT NOT NULL DEFAULT '',
            student_name TEXT NOT NULL DEFAULT '',
            assignment_name TEXT NOT NULL DEFAULT '',
            decision TEXT NOT NULL DEFAULT '',
            override_status TEXT NOT NULL DEFAULT '',
            override_reason TEXT NOT NULL DEFAULT '',
            comment TEXT NOT NULL DEFAULT '',
            teacher_score REAL,
            ai_weight_percent INTEGER NOT NULL DEFAULT 40,
            final_score REAL,
            redo_allowed INTEGER NOT NULL DEFAULT 0,
            redo_deadline_at TEXT,
            redo_max_attempts INTEGER NOT NULL DEFAULT 1,
            redo_note TEXT NOT NULL DEFAULT '',
            answer_window_extra_minutes INTEGER NOT NULL DEFAULT 0,
            reviewer_id INTEGER,
            created_at TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE dashboard_redoattempt (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            feedback_id INTEGER NOT NULL,
            student_id INTEGER,
            student_ref TEXT NOT NULL DEFAULT '',
            school_name TEXT NOT NULL DEFAULT '',
            student_name TEXT NOT NULL DEFAULT '',
            assignment_key TEXT NOT NULL DEFAULT '',
            learning_day_key TEXT NOT NULL DEFAULT '',
            attempt_no INTEGER NOT NULL,
            submission_id TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT ''
        );
        CREATE UNIQUE INDEX unique_redo_attempt_no ON dashboard_redoattempt (feedback_id, attempt_no);
        """
    )
    conn.commit()
    conn.close()


def _make_review_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE submissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            submission_id TEXT NOT NULL DEFAULT '',
            school_name TEXT NOT NULL DEFAULT '',
            assignment_key TEXT NOT NULL DEFAULT '',
            learning_day_key TEXT NOT NULL DEFAULT '',
            student_id TEXT NOT NULL DEFAULT '',
            student_name TEXT NOT NULL DEFAULT '',
            content_sha256 TEXT NOT NULL DEFAULT '',
            version INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT '',
            received_at TEXT NOT NULL DEFAULT ''
        );
        """
    )
    conn.commit()
    conn.close()


def _add_feedback(
    path: Path,
    *,
    decision: str = "returned",
    max_attempts: int = 1,
    allowed: int = 1,
    created_at: str = "2026-10-01T09:00:00+00:00",
    deadline: str | None = "2026-10-10T09:00:00+00:00",
    assignment_key: str = ASSIGNMENT,
    comment: str = "步骤不完整",
) -> int:
    conn = sqlite3.connect(path)
    cursor = conn.execute(
        """
        INSERT INTO dashboard_teacherfeedback (
            assignment_key, school_name, student_name, student_id, assignment_name,
            decision, comment, final_score, redo_allowed, redo_deadline_at,
            redo_max_attempts, redo_note, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            assignment_key,
            SCHOOL,
            STUDENT,
            SID,
            "光学作业",
            decision,
            comment,
            55.0,
            allowed,
            deadline,
            max_attempts,
            "请补完整步骤" if decision == "returned" else "",
            created_at,
        ),
    )
    conn.commit()
    feedback_id = int(cursor.lastrowid)
    conn.close()
    return feedback_id


def _add_submission(path: Path, *, submission_id: str, received_at: str, version: int = 2, assignment_key: str = ASSIGNMENT) -> None:
    conn = sqlite3.connect(path)
    conn.execute(
        """
        INSERT INTO submissions (
            submission_id, school_name, assignment_key, learning_day_key,
            student_id, student_name, version, status, received_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (submission_id, SCHOOL, assignment_key, "day-1", SID, STUDENT, version, "needs_review", received_at),
    )
    conn.commit()
    conn.close()


def _rows(path: Path) -> list[dict]:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT * FROM dashboard_redoattempt ORDER BY attempt_no").fetchall()
    conn.close()
    return [dict(row) for row in rows]


@pytest.fixture()
def dbs(tmp_path: Path) -> tuple[Path, Path]:
    django_db = tmp_path / "accounts.sqlite3"
    review_db = tmp_path / "review_results.db"
    _make_django_db(django_db)
    _make_review_db(review_db)
    return django_db, review_db


def _record(django_db: Path, **overrides):
    payload = {
        "school_name": SCHOOL,
        "student_name": STUDENT,
        "student_id": SID,
        "assignment_key": ASSIGNMENT,
        "submission_id": "SUB-1",
        "learning_day_key": "day-1",
    }
    payload.update(overrides)
    return student_flow.record_redo_attempt(django_db, **payload)


# ---------------------------------------------------------------------------
# 占用本身
# ---------------------------------------------------------------------------


def test_first_submission_without_feedback_does_not_consume(dbs):
    django_db, _ = dbs
    outcome = _record(django_db)
    assert outcome["recorded"] is False
    assert outcome["reason"] == "no_returned_feedback"
    assert _rows(django_db) == []


def test_returned_feedback_consumes_one_attempt(dbs):
    django_db, _ = dbs
    feedback_id = _add_feedback(django_db, max_attempts=2)
    outcome = _record(django_db)
    assert outcome["recorded"] is True
    assert outcome["attempt_no"] == 1
    assert outcome["attempts_used"] == 1
    assert outcome["attempts_left"] == 1
    rows = _rows(django_db)
    assert len(rows) == 1
    assert rows[0]["feedback_id"] == feedback_id
    assert rows[0]["attempt_no"] == 1
    assert rows[0]["submission_id"] == "SUB-1"
    assert rows[0]["student_ref"] == SID
    assert rows[0]["assignment_key"] == ASSIGNMENT


def test_duplicate_submission_id_is_idempotent(dbs):
    django_db, _ = dbs
    _add_feedback(django_db, max_attempts=3)
    first = _record(django_db)
    second = _record(django_db)
    assert first["recorded"] is True
    assert second["recorded"] is False
    assert second["reason"] == "duplicate"
    assert len(_rows(django_db)) == 1


def test_attempts_increment_and_stop_at_limit(dbs):
    django_db, _ = dbs
    _add_feedback(django_db, max_attempts=2)
    assert _record(django_db, submission_id="SUB-1")["attempt_no"] == 1
    assert _record(django_db, submission_id="SUB-2")["attempt_no"] == 2
    third = _record(django_db, submission_id="SUB-3")
    assert third["recorded"] is False
    assert third["reason"] == "exhausted"
    assert third["attempts_used"] == 2
    assert len(_rows(django_db)) == 2


def test_redo_not_allowed_is_rejected(dbs):
    django_db, _ = dbs
    _add_feedback(django_db, max_attempts=2, allowed=0)
    outcome = _record(django_db)
    assert outcome["recorded"] is False
    assert outcome["reason"] == "redo_not_allowed"


def test_later_approval_blocks_further_consumption(dbs):
    django_db, _ = dbs
    _add_feedback(django_db, max_attempts=3, created_at="2026-10-01T09:00:00+00:00")
    _add_feedback(django_db, decision="approved", created_at="2026-10-02T09:00:00+00:00")
    outcome = _record(django_db, submission_id="SUB-LATE")
    assert outcome["recorded"] is False
    assert outcome["reason"] == "no_returned_feedback"


def test_missing_database_is_tolerated(tmp_path: Path):
    outcome = student_flow.record_redo_attempt(
        tmp_path / "nope.sqlite3",
        school_name=SCHOOL,
        student_name=STUDENT,
        student_id=SID,
        assignment_key=ASSIGNMENT,
        submission_id="SUB-1",
    )
    assert outcome["recorded"] is False
    assert outcome["reason"] in {"table_missing", "db_error"}


def test_blank_identity_is_rejected(dbs):
    django_db, _ = dbs
    _add_feedback(django_db)
    outcome = _record(django_db, student_name="")
    assert outcome["recorded"] is False
    assert outcome["reason"] == "no_identity"


# ---------------------------------------------------------------------------
# 学生端读取（redo_tasks）
# ---------------------------------------------------------------------------


def _redo(django_db: Path, review_db: Path, *, now=None):
    return student_flow.redo_tasks(
        review_db=review_db,
        django_db=django_db,
        student_id=SID,
        school_name=SCHOOL,
        student_name=STUDENT,
        now=now,
    )


def test_redo_tasks_reports_attempts_after_recording(dbs):
    django_db, review_db = dbs
    _add_feedback(django_db, max_attempts=2)
    _record(django_db, submission_id="SUB-1")
    # 固定 now，避免真实时间越过默认截止（2026-10-10）导致判定成 expired
    payload = _redo(django_db, review_db, now=datetime(2026, 10, 3, tzinfo=timezone.utc))
    item = payload["items"][0]
    assert item["redo_max_attempts"] == 2
    assert item["attempts_used"] == 1
    assert item["attempts_left"] == 1
    assert item["exhausted"] is False
    assert item["can_redo"] is True
    assert item["status"] == "resubmitted"
    assert item["resubmitted"] is True


def test_redo_tasks_marks_exhausted(dbs):
    django_db, review_db = dbs
    _add_feedback(django_db, max_attempts=1)
    _record(django_db, submission_id="SUB-1")
    item = _redo(django_db, review_db, now=datetime(2026, 10, 3, tzinfo=timezone.utc))["items"][0]
    assert item["attempts_used"] == 1
    assert item["attempts_left"] == 0
    assert item["exhausted"] is True
    assert item["can_redo"] is False
    # 已经重交过一次，状态仍是"已重新提交"（在等老师处理），
    # 但 can_redo / attempts_left 明确告诉前端不能再交了。
    assert item["status"] == "resubmitted"


def test_redo_tasks_falls_back_to_submission_ledger(dbs):
    """记账表被清空（例如换了历史数据）时，仍能用提交台账算出已用次数。"""
    django_db, review_db = dbs
    _add_feedback(django_db, max_attempts=2, created_at="2026-10-01T09:00:00+00:00")
    _add_submission(review_db, submission_id="OLD-1", received_at="2026-09-30T09:00:00+00:00", version=1)
    _add_submission(review_db, submission_id="NEW-1", received_at="2026-10-02T09:00:00+00:00", version=2)
    _add_submission(review_db, submission_id="NEW-2", received_at="2026-10-03T09:00:00+00:00", version=3)
    assert _rows(django_db) == []
    item = _redo(django_db, review_db)["items"][0]
    # 退回前的 OLD-1 不算补做，退回后的两条算两次
    assert item["attempts_used"] == 2
    assert item["attempts_left"] == 0
    assert item["exhausted"] is True


def test_redo_tasks_expired_blocks_redo(dbs):
    django_db, review_db = dbs
    _add_feedback(django_db, max_attempts=1, deadline="2026-10-05T00:00:00+00:00")
    item = _redo(django_db, review_db, now=datetime(2026, 10, 20, tzinfo=timezone.utc))["items"][0]
    assert item["status"] == "expired"
    assert item["redo_expired"] is True
    assert item["can_redo"] is False
    assert item["attempts_used"] == 0


def test_naive_ledger_time_is_read_as_local(dbs):
    """台账里是「本地时间、无时区」，反馈是 UTC。

    旧实现用 parse_iso() 把无时区当 UTC，东八区会整体偏 8 小时，
    把退回前 1 小时的提交误判成退回后的补做。这条用例专门锁这个坑。
    构造方式与时区无关：都以「退回时刻」为基准换算成本地时间再抹掉时区。
    """
    from datetime import timedelta

    django_db, review_db = dbs
    returned_utc = datetime(2026, 10, 5, 2, 0, tzinfo=timezone.utc)
    _add_feedback(django_db, max_attempts=3, created_at=returned_utc.isoformat(), deadline=None)

    before_local = (returned_utc - timedelta(hours=1)).astimezone().replace(tzinfo=None)
    _add_submission(
        review_db,
        submission_id="BEFORE",
        received_at=before_local.strftime("%Y-%m-%d %H:%M:%S"),
    )
    assert _redo(django_db, review_db)["items"][0]["attempts_used"] == 0

    after_local = (returned_utc + timedelta(hours=1)).astimezone().replace(tzinfo=None)
    _add_submission(
        review_db,
        submission_id="AFTER",
        received_at=after_local.strftime("%Y-%m-%d %H:%M:%S"),
    )
    assert _redo(django_db, review_db)["items"][0]["attempts_used"] == 1


def test_redo_tasks_without_tables_is_empty(dbs, tmp_path: Path):
    _, review_db = dbs
    empty = tmp_path / "empty.sqlite3"
    sqlite3.connect(empty).close()
    payload = _redo(empty, review_db)
    assert payload == {"items": [], "count": 0, "todo_count": 0, "exhausted_count": 0}


def test_redo_tasks_ignores_superseded_returns(dbs):
    django_db, review_db = dbs
    _add_feedback(django_db, max_attempts=2, created_at="2026-10-01T09:00:00+00:00")
    _add_feedback(django_db, decision="approved", created_at="2026-10-05T09:00:00+00:00")
    payload = _redo(django_db, review_db)
    assert payload["count"] == 0


# ---------------------------------------------------------------------------
# 提交入口接线
# ---------------------------------------------------------------------------


def test_receiver_records_attempt_on_submission(dbs):
    """receiver 的提交落库后应把补做次数记到 Django 侧。"""
    django_db, _ = dbs
    _add_feedback(django_db, max_attempts=2)
    import receiver_server

    results = [{"student_id": SID, "student_name": STUDENT, "submission_id": "SUB-X"}]
    recorded = receiver_server._record_redo_attempts(
        django_db,
        batch={"school_name": SCHOOL, "assignment_key": ASSIGNMENT, "learning_day_key": "day-1"},
        results=results,
        upload_id="UPLOAD-1",
    )
    assert len(recorded) == 1
    assert recorded[0]["attempt_no"] == 1
    assert recorded[0]["submission_id"] == "SUB-X"
    assert len(_rows(django_db)) == 1


def test_receiver_skips_blank_identity(dbs):
    django_db, _ = dbs
    _add_feedback(django_db, max_attempts=2)
    import receiver_server

    recorded = receiver_server._record_redo_attempts(
        django_db,
        batch={"school_name": SCHOOL, "assignment_key": ASSIGNMENT},
        results=[{"student_id": "", "student_name": "", "submission_id": "SUB-Y"}],
        upload_id="UPLOAD-2",
    )
    assert recorded == []
    assert _rows(django_db) == []
