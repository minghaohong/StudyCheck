# -*- coding: utf-8 -*-
"""v0.6.0 教师评分完整回流测试。

验收标准：学生能看到 AI 分、教师分、权重、最终分、教师姓名、评语和更新时间。
"""

import sqlite3
import sys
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
AKEY = "A-grade-1"


def _schema(review_db: Path, django_db: Path) -> None:
    conn = sqlite3.connect(review_db)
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
        """
    )
    conn.commit()
    conn.close()

    conn = sqlite3.connect(django_db)
    conn.executescript(
        """
        CREATE TABLE auth_user (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            first_name TEXT NOT NULL DEFAULT '',
            last_name TEXT NOT NULL DEFAULT ''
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
        INSERT INTO auth_user (id, username, first_name, last_name) VALUES (7, 'teacher_li', '晓明', '李');
        """
    )
    conn.commit()
    conn.close()


@pytest.fixture()
def dbs(tmp_path):
    review_db = tmp_path / "review_results.sqlite3"
    django_db = tmp_path / "accounts.sqlite3"
    _schema(review_db, django_db)
    return review_db, django_db


def _add_ai(review_db: Path, score: float, max_score: float = 100.0, day: str = "D1") -> None:
    conn = sqlite3.connect(review_db)
    conn.execute(
        """
        INSERT INTO review_results
            (school_name, assignment_name, assignment_key, learning_day_key, student_id, student_name,
             score, max_score, status, summary, issues_json, checked_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'passed', '结构完整', '[]', '2026-10-22T01:00:00+00:00', '2026-10-22T01:00:00+00:00')
        """,
        (SCHOOL, "第一次作业", AKEY, day, SID, STUDENT, score, max_score),
    )
    conn.commit()
    conn.close()


def _add_submission(review_db: Path, submission_id: str = "sub-100", day: str = "D1") -> None:
    conn = sqlite3.connect(review_db)
    conn.execute(
        """
        INSERT INTO submissions
            (submission_id, school_name, assignment_key, learning_day_key, student_id, student_name,
             content_sha256, version, status, received_at, created_at)
        VALUES (?, ?, ?, ?, ?, ?, 'abc', 1, 'received', '2026-10-22T02:00:00+00:00', '2026-10-22T02:00:00+00:00')
        """,
        (submission_id, SCHOOL, AKEY, day, SID, STUDENT),
    )
    conn.commit()
    conn.close()


def _add_feedback(
    django_db: Path,
    *,
    decision: str = "approved",
    teacher_score: float | None = 90.0,
    ai_weight: int = 40,
    final_score: float | None = 86.0,
    comment: str = "步骤清楚，继续保持。",
    reviewer_id: int | None = 7,
    redo_note: str = "",
) -> None:
    conn = sqlite3.connect(django_db)
    conn.execute(
        """
        INSERT INTO dashboard_teacherfeedback
            (assignment_key, school_name, student_name, student_id, assignment_name, decision, comment,
             teacher_score, ai_weight_percent, final_score, reviewer_id, created_at, redo_note)
        VALUES (?, ?, ?, ?, '第一次作业', ?, ?, ?, ?, ?, ?, '2026-10-22T03:00:00+00:00', ?)
        """,
        (AKEY, SCHOOL, STUDENT, SID, decision, comment, teacher_score, ai_weight, final_score, reviewer_id, redo_note),
    )
    conn.commit()
    conn.close()


def _grade(review_db: Path, django_db: Path, day: str = "D1") -> dict:
    return student_flow.grade(
        review_db=review_db,
        django_db=django_db,
        student_id=SID,
        school_name=SCHOOL,
        student_name=STUDENT,
        assignment_key=AKEY,
        learning_day_key=day,
    )


class TestGradeReturn:
    def test_returns_all_five_score_parts(self, dbs):
        review_db, django_db = dbs
        _add_ai(review_db, 80)
        _add_submission(review_db)
        _add_feedback(django_db, teacher_score=90.0, ai_weight=40, final_score=86.0)

        result = _grade(review_db, django_db)

        assert result["ai"]["percent"] == 80.0
        assert result["teacher"]["score"] == 90.0
        assert result["weights"]["ai_percent"] == 40
        assert result["weights"]["teacher_percent"] == 60
        assert result["final_score"] == 86.0
        assert result["final_score_source"] == "teacher_final"

    def test_teacher_name_comes_from_auth_user(self, dbs):
        review_db, django_db = dbs
        _add_ai(review_db, 80)
        _add_feedback(django_db)
        result = _grade(review_db, django_db)
        assert result["teacher"]["name"] == "李晓明"

    def test_comment_and_updated_at_are_returned(self, dbs):
        review_db, django_db = dbs
        _add_ai(review_db, 80)
        _add_feedback(django_db, comment="第三题思路要再清楚一点。")
        result = _grade(review_db, django_db)
        assert result["teacher"]["comment"] == "第三题思路要再清楚一点。"
        assert result["teacher"]["updated_at"].startswith("2026-10-22T03:00")

    def test_receipt_no_comes_from_submission(self, dbs):
        review_db, django_db = dbs
        _add_ai(review_db, 80)
        _add_submission(review_db, submission_id="SC-LOCAL-1")
        result = _grade(review_db, django_db)
        assert result["receipt_no"] == "SC-LOCAL-1"

    def test_decision_and_redo_flag(self, dbs):
        review_db, django_db = dbs
        _add_ai(review_db, 60)
        _add_feedback(django_db, decision="returned", teacher_score=None, final_score=None,
                      redo_note="第 2 天答案需要补充。")
        result = _grade(review_db, django_db)
        assert result["teacher"]["decision"] == "returned"
        assert result["returned_for_redo"] is True
        assert result["redo"]["reason"] == "第 2 天答案需要补充。"


class TestGradeFallbacks:
    def test_final_score_is_computed_when_teacher_left_it_blank(self, dbs):
        review_db, django_db = dbs
        _add_ai(review_db, 80)
        _add_feedback(django_db, teacher_score=90.0, ai_weight=40, final_score=None)
        result = _grade(review_db, django_db)
        # 80*0.4 + 90*0.6 = 32 + 54 = 86
        assert result["final_score"] == 86.0
        assert result["final_score_source"] == "computed"

    def test_no_feedback_marks_undecided(self, dbs):
        review_db, django_db = dbs
        _add_ai(review_db, 75)
        result = _grade(review_db, django_db)
        assert result["teacher"]["decided"] is False
        assert result["teacher"]["score"] is None
        assert result["final_score"] is None
        assert result["ai"]["percent"] == 75.0

    def test_missing_ai_does_not_crash(self, dbs):
        review_db, django_db = dbs
        _add_feedback(django_db, teacher_score=88.0, final_score=None)
        result = _grade(review_db, django_db)
        assert result["ai"]["percent"] is None
        assert result["teacher"]["score"] == 88.0

    def test_unknown_reviewer_falls_back_to_username_or_blank(self, dbs):
        review_db, django_db = dbs
        _add_ai(review_db, 80)
        _add_feedback(django_db, reviewer_id=999)
        result = _grade(review_db, django_db)
        assert result["teacher"]["name"] == ""

    def test_weight_is_clamped_for_bad_data(self, dbs):
        review_db, django_db = dbs
        _add_ai(review_db, 80)
        _add_feedback(django_db, ai_weight=150, final_score=None)
        result = _grade(review_db, django_db)
        assert result["weights"]["ai_percent"] == 100
        assert result["weights"]["teacher_percent"] == 0

    def test_day_key_scopes_ai_result(self, dbs):
        review_db, django_db = dbs
        _add_ai(review_db, 50, day="D1")
        _add_ai(review_db, 95, day="D2")
        result = _grade(review_db, django_db, day="D2")
        assert result["ai"]["percent"] == 95.0
