# -*- coding: utf-8 -*-
"""v0.6.0 学生流程模块测试（不依赖 Django 运行环境）。

覆盖：
- 绝对答题窗口：重开不刷新、到期判定
- 计时会话复用（D-01 回归）
- 任务诊断：各类阻塞项与放行条件
- 提交追踪：阶段推进
- 退回补做清单
"""

import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from tests._layout import backend_root

RECEIVER_DIR = backend_root() / "receiver"
if str(RECEIVER_DIR) not in sys.path:
    sys.path.insert(0, str(RECEIVER_DIR))

import student_flow  # noqa: E402
import timer_store  # noqa: E402


ASSIGNMENT_KEY = "A-v060test"
SCHOOL = "示例学校"
STUDENT = "张三"
SID = "张三@示例学校"


def _schema(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE review_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_name TEXT NOT NULL DEFAULT '',
            assignment_name TEXT NOT NULL DEFAULT '',
            assignment_key TEXT NOT NULL DEFAULT '',
            learning_day_key TEXT NOT NULL DEFAULT '',
            learning_day_label TEXT NOT NULL DEFAULT '',
            student_id TEXT NOT NULL DEFAULT '',
            student_name TEXT NOT NULL DEFAULT '',
            score REAL NOT NULL DEFAULT 0,
            max_score REAL NOT NULL DEFAULT 100,
            status TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '',
            issues_json TEXT NOT NULL DEFAULT '[]',
            checked_at TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE submissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            submission_id TEXT NOT NULL UNIQUE,
            school_name TEXT NOT NULL DEFAULT '',
            assignment_key TEXT NOT NULL DEFAULT '',
            learning_day_key TEXT NOT NULL DEFAULT '',
            student_id TEXT NOT NULL DEFAULT '',
            student_name TEXT NOT NULL DEFAULT '',
            content_sha256 TEXT NOT NULL DEFAULT '',
            version INTEGER NOT NULL DEFAULT 1,
            parent_submission_id TEXT,
            status TEXT NOT NULL DEFAULT 'received',
            upload_id TEXT NOT NULL DEFAULT '',
            review_result_id INTEGER,
            received_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE dashboard_studentgroup (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            school_name TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE dashboard_assignment (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            assignment_id TEXT NOT NULL,
            title TEXT NOT NULL,
            school_name TEXT NOT NULL,
            status TEXT NOT NULL,
            task_version INTEGER NOT NULL DEFAULT 1,
            opens_at TEXT,
            deadline_at TEXT,
            min_learning_seconds INTEGER NOT NULL DEFAULT 0,
            self_check_pass_score INTEGER NOT NULL DEFAULT 70,
            required_videos TEXT NOT NULL DEFAULT '[]',
            fields_schema TEXT NOT NULL DEFAULT '{}',
            rubric TEXT NOT NULL DEFAULT '{}'
        );
        CREATE TABLE dashboard_assignment_target_groups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            assignment_id INTEGER NOT NULL,
            studentgroup_id INTEGER NOT NULL
        );
        CREATE TABLE dashboard_studentgroup_members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            studentgroup_id INTEGER NOT NULL,
            profile_id INTEGER NOT NULL
        );
        CREATE TABLE accounts_profile (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            role TEXT NOT NULL DEFAULT 'student',
            school_name TEXT NOT NULL DEFAULT '',
            student_name TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE dashboard_teacherfeedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            review_record_id INTEGER NOT NULL DEFAULT 0,
            submission_id TEXT NOT NULL DEFAULT '',
            student_id TEXT NOT NULL DEFAULT '',
            assignment_key TEXT NOT NULL DEFAULT '',
            school_name TEXT NOT NULL DEFAULT '',
            student_name TEXT NOT NULL DEFAULT '',
            assignment_name TEXT NOT NULL DEFAULT '',
            decision TEXT NOT NULL,
            comment TEXT NOT NULL DEFAULT '',
            teacher_score REAL,
            ai_weight_percent INTEGER NOT NULL DEFAULT 40,
            final_score REAL,
            reviewer_id INTEGER,
            created_at TEXT NOT NULL,
            redo_allowed INTEGER NOT NULL DEFAULT 0,
            redo_deadline_at TEXT,
            redo_max_attempts INTEGER NOT NULL DEFAULT 1,
            redo_note TEXT NOT NULL DEFAULT ''
        );
        """
    )
    conn.commit()
    conn.close()


@pytest.fixture()
def dbs(tmp_path):
    review_db = tmp_path / "review_results.sqlite3"
    django_db = tmp_path / "accounts.sqlite3"
    learning_db = tmp_path / "learning_sessions.db"
    _schema(review_db)
    _schema(django_db)
    conn = sqlite3.connect(django_db)
    conn.execute(
        "INSERT INTO dashboard_assignment (assignment_id, title, school_name, status, min_learning_seconds, self_check_pass_score) VALUES (?,?,?,?,?,?)",
        (ASSIGNMENT_KEY, "光学作业", SCHOOL, "published", 0, 70),
    )
    conn.execute("INSERT INTO accounts_profile (user_id, school_name, student_name) VALUES (1, ?, ?)", (SCHOOL, STUDENT))
    conn.commit()
    conn.close()
    return {"review": review_db, "django": django_db, "learning": learning_db}


def _insert_review(db, *, score=75.0, max_score=100.0, status="passed", day="day-1", issues="[]"):
    conn = sqlite3.connect(db)
    conn.execute(
        """
        INSERT INTO review_results (school_name, assignment_name, assignment_key, learning_day_key,
            learning_day_label, student_id, student_name, score, max_score, status, issues_json, checked_at, updated_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (SCHOOL, "光学作业", ASSIGNMENT_KEY, day, "第 1 天", SID, STUDENT, score, max_score, status, issues,
         "2026-10-21T09:00:00+00:00", "2026-10-21T09:00:00+00:00"),
    )
    conn.commit()
    conn.close()


def _insert_submission(db, *, submission_id="sub-1", version=1, received="2026-10-21T10:00:00+00:00", day="day-1"):
    conn = sqlite3.connect(db)
    conn.execute(
        """
        INSERT INTO submissions (submission_id, school_name, assignment_key, learning_day_key, student_id,
            student_name, content_sha256, version, status, received_at, created_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)
        """,
        (submission_id, SCHOOL, ASSIGNMENT_KEY, day, SID, STUDENT, "a" * 64, version, "received", received, received),
    )
    conn.commit()
    conn.close()


def _insert_feedback(db, *, decision="returned", comment="改第 2 题", created="2026-10-21T12:00:00+00:00",
                     redo_deadline="2026-10-30T00:00:00+00:00", final_score=None):
    conn = sqlite3.connect(db)
    conn.execute(
        """
        INSERT INTO dashboard_teacherfeedback (review_record_id, submission_id, student_id, assignment_key,
            school_name, student_name, assignment_name, decision, comment, final_score, created_at,
            redo_allowed, redo_deadline_at, redo_note)
        VALUES (1, 'sub-1', ?, ?, ?, ?, '光学作业', ?, ?, ?, ?, ?, ?, ?)
        """,
        (SID, ASSIGNMENT_KEY, SCHOOL, STUDENT, decision, comment, final_score, created,
         1 if decision == "returned" else 0, redo_deadline if decision == "returned" else None, comment),
    )
    conn.commit()
    conn.close()


# ---------------------------------------------------------------- 绝对答题窗口

def test_answer_window_reuses_first_open(dbs):
    first = student_flow.open_answer_window(
        dbs["review"], student_id=SID, assignment_key=ASSIGNMENT_KEY,
        school_name=SCHOOL, learning_day_key="day-1", limit_minutes=20,
        now=datetime(2026, 10, 21, 1, 0, tzinfo=timezone.utc),
    )
    assert first["reused"] is False
    assert first["limit_minutes"] == 20
    assert first["remaining_seconds"] == pytest.approx(1200, abs=1)

    again = student_flow.open_answer_window(
        dbs["review"], student_id=SID, assignment_key=ASSIGNMENT_KEY,
        school_name=SCHOOL, learning_day_key="day-1", limit_minutes=20,
        now=datetime(2026, 10, 21, 1, 15, tzinfo=timezone.utc),
    )
    assert again["reused"] is True
    assert again["started_at"] == first["started_at"]
    assert again["deadline_at"] == first["deadline_at"]
    assert again["remaining_seconds"] == pytest.approx(300, abs=1)


def test_answer_window_expires_and_stays_expired(dbs):
    student_flow.open_answer_window(
        dbs["review"], student_id=SID, assignment_key=ASSIGNMENT_KEY,
        learning_day_key="day-1", limit_minutes=5,
        now=datetime(2026, 10, 21, 1, 0, tzinfo=timezone.utc),
    )
    late = student_flow.open_answer_window(
        dbs["review"], student_id=SID, assignment_key=ASSIGNMENT_KEY,
        learning_day_key="day-1", limit_minutes=5,
        now=datetime(2026, 10, 21, 1, 30, tzinfo=timezone.utc),
    )
    assert late["expired"] is True
    assert late["remaining_seconds"] == 0


def test_answer_window_clamps_duration(dbs):
    window = student_flow.open_answer_window(
        dbs["review"], student_id=SID, assignment_key=ASSIGNMENT_KEY, limit_minutes=999
    )
    assert window["limit_minutes"] == student_flow.MAX_ANSWER_MINUTES


# ---------------------------------------------------------------- D-01 回归

def test_timer_session_reuse_keeps_effective_seconds(dbs):
    first = timer_store.get_or_create_session(
        dbs["learning"], student_id=SID, required_seconds=600, assignment_key=ASSIGNMENT_KEY
    )
    assert first["reused"] is False
    timer_store.apply_heartbeat(
        dbs["learning"], first["session_id"], student_id=SID, foreground=True, playing=True,
        client_timestamp=1000.0, heartbeat_seq=1, now=1000.0,
    )
    timer_store.apply_heartbeat(
        dbs["learning"], first["session_id"], student_id=SID, foreground=True, playing=True,
        client_timestamp=1005.0, heartbeat_seq=2, now=1005.0,
    )
    after = timer_store.get_session(dbs["learning"], first["session_id"], student_id=SID)
    assert after["effective_seconds"] == pytest.approx(5, abs=0.01)

    reopened = timer_store.get_or_create_session(
        dbs["learning"], student_id=SID, required_seconds=600, assignment_key=ASSIGNMENT_KEY
    )
    assert reopened["reused"] is True
    assert reopened["session_id"] == first["session_id"]
    assert reopened["effective_seconds"] == pytest.approx(5, abs=0.01)


def test_timer_reuse_raises_requirement_but_never_lowers(dbs):
    timer_store.get_or_create_session(
        dbs["learning"], student_id=SID, required_seconds=600, assignment_key=ASSIGNMENT_KEY
    )
    higher = timer_store.get_or_create_session(
        dbs["learning"], student_id=SID, required_seconds=900, assignment_key=ASSIGNMENT_KEY
    )
    assert higher["required_seconds"] == 900
    lower = timer_store.get_or_create_session(
        dbs["learning"], student_id=SID, required_seconds=60, assignment_key=ASSIGNMENT_KEY
    )
    assert lower["required_seconds"] == 900


# ---------------------------------------------------------------- 诊断

def test_diagnose_blocks_when_no_self_check(dbs):
    result = student_flow.diagnose(
        review_db=dbs["review"], django_db=dbs["django"], learning_db=dbs["learning"],
        student_id=SID, school_name=SCHOOL, student_name=STUDENT, assignment_key=ASSIGNMENT_KEY,
    )
    codes = {item["code"] for item in result["blockers"]}
    assert result["can_submit"] is False
    assert "SELF_CHECK_NOT_RUN" in codes


def test_diagnose_passes_above_threshold(dbs):
    _insert_review(dbs["review"], score=75)
    result = student_flow.diagnose(
        review_db=dbs["review"], django_db=dbs["django"], learning_db=dbs["learning"],
        student_id=SID, school_name=SCHOOL, student_name=STUDENT, assignment_key=ASSIGNMENT_KEY,
    )
    assert result["can_submit"] is True, result["blockers"]
    assert result["self_check"]["percent"] == 75.0


def test_diagnose_blocks_below_threshold_with_gap(dbs):
    _insert_review(dbs["review"], score=69)
    result = student_flow.diagnose(
        review_db=dbs["review"], django_db=dbs["django"], learning_db=dbs["learning"],
        student_id=SID, school_name=SCHOOL, student_name=STUDENT, assignment_key=ASSIGNMENT_KEY,
    )
    blocker = next(item for item in result["blockers"] if item["code"] == "SELF_CHECK_BELOW_THRESHOLD")
    assert blocker["fix"]["action"] == "revise_answer"
    assert blocker["fix"]["gap"] == pytest.approx(1.0)


def test_diagnose_reports_video_and_window_blockers(dbs):
    _insert_review(dbs["review"], score=80)
    conn = sqlite3.connect(dbs["django"])
    conn.execute("UPDATE dashboard_assignment SET min_learning_seconds = 600")
    conn.commit()
    conn.close()
    student_flow.open_answer_window(
        dbs["review"], student_id=SID, assignment_key=ASSIGNMENT_KEY, learning_day_key="day-1",
        limit_minutes=5, now=datetime(2026, 10, 21, 1, 0, tzinfo=timezone.utc),
    )
    result = student_flow.diagnose(
        review_db=dbs["review"], django_db=dbs["django"], learning_db=dbs["learning"],
        student_id=SID, school_name=SCHOOL, student_name=STUDENT, assignment_key=ASSIGNMENT_KEY,
        learning_day_key="day-1", now=datetime(2026, 10, 21, 3, 0, tzinfo=timezone.utc),
    )
    codes = {item["code"] for item in result["blockers"]}
    assert "MIN_LEARNING_TIME_NOT_MET" in codes
    assert "ANSWER_WINDOW_EXPIRED" in codes
    # v0.8.7：20 分钟作答时间用完只降级为 warn（提示「不能再改」），不再拦提交。
    expired = next(item for item in result["blockers"] if item["code"] == "ANSWER_WINDOW_EXPIRED")
    assert expired["level"] == student_flow.WARN
    # can_submit 仍为 False，但原因只剩「有效学习时长未达标」，不再是窗口过期。
    assert result["can_submit"] is False
    blocking_codes = {item["code"] for item in result["blockers"] if item["level"] == student_flow.BLOCK}
    assert "ANSWER_WINDOW_EXPIRED" not in blocking_codes


def test_diagnose_blocks_returned_until_resubmitted(dbs):
    _insert_review(dbs["review"], score=85)
    _insert_submission(dbs["review"], received="2026-10-21T10:00:00+00:00")
    _insert_feedback(dbs["django"], created="2026-10-21T12:00:00+00:00")
    result = student_flow.diagnose(
        review_db=dbs["review"], django_db=dbs["django"], learning_db=dbs["learning"],
        student_id=SID, school_name=SCHOOL, student_name=STUDENT, assignment_key=ASSIGNMENT_KEY,
        # 固定到「反馈已出、补做未交、截止未过」的时间点；不传 now 会随墙钟漂移，
        # 过了 redo_deadline（2026-10-30）后 TEACHER_RETURNED 就变成 REDO_DEADLINE_PASSED。
        now=datetime(2026, 10, 21, 13, 0, tzinfo=timezone.utc),
    )
    blocker = next(item for item in result["blockers"] if item["code"] == "TEACHER_RETURNED")
    assert blocker["fix"]["action"] == "open_redo"
    assert "改第 2 题" in blocker["detail"]


def test_diagnose_allows_after_resubmission(dbs):
    _insert_review(dbs["review"], score=85)
    _insert_submission(dbs["review"], submission_id="sub-2", version=2, received="2026-10-21T13:00:00+00:00")
    _insert_feedback(dbs["django"], created="2026-10-21T12:00:00+00:00")
    result = student_flow.diagnose(
        review_db=dbs["review"], django_db=dbs["django"], learning_db=dbs["learning"],
        student_id=SID, school_name=SCHOOL, student_name=STUDENT, assignment_key=ASSIGNMENT_KEY,
    )
    assert not any(item["code"] == "TEACHER_RETURNED" for item in result["blockers"])


# ---------------------------------------------------------------- 追踪

def test_tracking_progresses_to_scored(dbs):
    _insert_review(dbs["review"], score=88)
    _insert_submission(dbs["review"], received="2026-10-21T10:00:00+00:00")
    _insert_feedback(dbs["django"], decision="approved", comment="很好", created="2026-10-21T12:00:00+00:00",
                     final_score=90.0)
    result = student_flow.tracking(
        review_db=dbs["review"], django_db=dbs["django"],
        student_id=SID, school_name=SCHOOL, student_name=STUDENT, assignment_key=ASSIGNMENT_KEY,
    )
    states = {step["key"]: step["state"] for step in result["steps"]}
    assert states["server_received"] == "done"
    assert states["self_checked"] == "done"
    assert states["teacher_scored"] == "done"
    assert result["final_score"] == 90.0
    assert result["settled"] is True


def test_tracking_without_submission_waits(dbs):
    result = student_flow.tracking(
        review_db=dbs["review"], django_db=dbs["django"],
        student_id=SID, school_name=SCHOOL, student_name=STUDENT, assignment_key=ASSIGNMENT_KEY,
    )
    states = {step["key"]: step["state"] for step in result["steps"]}
    assert states["server_received"] == "pending"
    assert result["settled"] is False


# ---------------------------------------------------------------- 补做

def test_redo_tasks_lists_returned_assignments(dbs):
    _insert_submission(dbs["review"], received="2026-10-21T10:00:00+00:00")
    _insert_feedback(dbs["django"], created="2026-10-21T12:00:00+00:00")
    result = student_flow.redo_tasks(
        review_db=dbs["review"], django_db=dbs["django"],
        student_id=SID, school_name=SCHOOL, student_name=STUDENT,
        now=datetime(2026, 10, 22, 1, 0, tzinfo=timezone.utc),
    )
    assert result["count"] == 1
    assert result["items"][0]["status"] == "todo"
    assert result["items"][0]["assignment_key"] == ASSIGNMENT_KEY


def test_redo_tasks_marks_resubmitted_and_expired(dbs):
    _insert_submission(dbs["review"], submission_id="sub-9", version=2, received="2026-10-25T10:00:00+00:00")
    _insert_feedback(dbs["django"], created="2026-10-21T12:00:00+00:00",
                     redo_deadline="2026-10-24T00:00:00+00:00")
    result = student_flow.redo_tasks(
        review_db=dbs["review"], django_db=dbs["django"],
        student_id=SID, school_name=SCHOOL, student_name=STUDENT,
        now=datetime(2026, 10, 26, 1, 0, tzinfo=timezone.utc),
    )
    assert result["items"][0]["status"] == "resubmitted"
    assert result["todo_count"] == 0


def test_envelope_shape_is_stable():
    ok = student_flow.envelope({"value": 1})
    assert set(ok) >= {"ok", "data", "error", "request_id", "server_time", "api_version"}
    assert ok["ok"] is True and ok["error"] is None

    bad = student_flow.failure("ANSWER_WINDOW_EXPIRED")
    assert bad["ok"] is False
    assert bad["error"]["code"] == "ANSWER_WINDOW_EXPIRED"
    assert bad["error"]["message"] == student_flow.ERROR_MESSAGES["ANSWER_WINDOW_EXPIRED"]
