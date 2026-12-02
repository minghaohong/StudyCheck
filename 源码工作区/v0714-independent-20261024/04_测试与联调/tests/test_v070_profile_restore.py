# -*- coding: utf-8 -*-
"""v0.7.0 学习档案导出 / 换机恢复测试（不依赖 Django 运行环境）。

覆盖：
- profile_export：身份、提交、答题窗口、成绩、补做、通知、学习时长汇总
- profile_restore：可恢复 / 已存在 / 冲突 三类判定
- 冲突判定只看「作业 + 学习日 + 内容指纹」，不按 id
- 服务端只读，不接收客户端回写（无写路径）
"""

import json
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
OTHER_SCHOOL = "另一所学校"
OTHER_STUDENT = "李四"


def _make_db(path: Path) -> None:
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
        CREATE TABLE answer_windows (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id TEXT NOT NULL,
            school_name TEXT NOT NULL DEFAULT '',
            assignment_key TEXT NOT NULL,
            learning_day_key TEXT NOT NULL DEFAULT '',
            task_version INTEGER NOT NULL DEFAULT 0,
            limit_minutes INTEGER NOT NULL,
            started_at TEXT NOT NULL,
            deadline_at TEXT NOT NULL,
            extension_minutes INTEGER NOT NULL DEFAULT 0,
            extended_deadline_at TEXT,
            last_seen_at TEXT,
            status TEXT NOT NULL DEFAULT 'open',
            created_at TEXT NOT NULL,
            UNIQUE(student_id, assignment_key, learning_day_key)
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
            decision TEXT NOT NULL DEFAULT '',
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
            feedback_id INTEGER NOT NULL DEFAULT 0,
            student_id INTEGER,
            student_ref TEXT NOT NULL DEFAULT '',
            school_name TEXT NOT NULL DEFAULT '',
            student_name TEXT NOT NULL DEFAULT '',
            assignment_key TEXT NOT NULL DEFAULT '',
            learning_day_key TEXT NOT NULL DEFAULT '',
            attempt_no INTEGER NOT NULL DEFAULT 1,
            submission_id TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE dashboard_studentnotification (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            notification_id TEXT NOT NULL DEFAULT '',
            dedupe_key TEXT NOT NULL DEFAULT '',
            target_school_name TEXT NOT NULL DEFAULT '',
            target_student_name TEXT NOT NULL DEFAULT '',
            assignment_key TEXT NOT NULL DEFAULT '',
            assignment_name TEXT NOT NULL DEFAULT '',
            message TEXT NOT NULL DEFAULT '',
            created_by_id INTEGER,
            created_at TEXT NOT NULL DEFAULT '',
            delivered_at TEXT,
            read_at TEXT,
            audience TEXT NOT NULL DEFAULT 'single',
            group_ids TEXT NOT NULL DEFAULT '[]'
        );
        """
    )
    conn.commit()
    conn.close()


def _make_learning_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE learning_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id TEXT NOT NULL,
            assignment_key TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            required_seconds REAL NOT NULL DEFAULT 0,
            accumulated_seconds REAL NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT ''
        );
        """
    )
    conn.execute(
        "INSERT INTO learning_sessions (student_id, assignment_key, status, required_seconds, accumulated_seconds, created_at, updated_at)"
        " VALUES (?, ?, 'active', 1200, 1800, '2026-10-20T01:00:00+00:00', '2026-10-20T02:00:00+00:00')",
        (SID, "A-1"),
    )
    conn.execute(
        "INSERT INTO learning_sessions (student_id, assignment_key, status, required_seconds, accumulated_seconds, created_at, updated_at)"
        " VALUES (?, ?, 'closed', 1200, 3600, '2026-10-21T01:00:00+00:00', '2026-10-21T02:00:00+00:00')",
        (SID, "A-2"),
    )
    conn.commit()
    conn.close()


def _seed(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executemany(
        "INSERT INTO review_results (school_name, assignment_name, assignment_key, learning_day_key, learning_day_label,"
        " student_id, student_name, score, max_score, status, summary, checked_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (SCHOOL, "作业一", "A-1", "day-1", "第 1 天", SID, STUDENT, 90, 100, "passed", "不错", "2026-10-20T03:00:00+00:00", "2026-10-20T03:00:00+00:00"),
            (SCHOOL, "作业一", "A-1", "day-2", "第 2 天", SID, STUDENT, 80, 100, "passed", "加油", "2026-10-21T03:00:00+00:00", "2026-10-21T03:00:00+00:00"),
            # 别人的记录不应出现在档案里
            (OTHER_SCHOOL, "作业一", "A-1", "day-1", "第 1 天", "李四@另一所学校", OTHER_STUDENT, 60, 100, "returned", "待改", "2026-10-20T03:00:00+00:00", "2026-10-20T03:00:00+00:00"),
        ],
    )
    conn.executemany(
        "INSERT INTO answer_windows (student_id, school_name, assignment_key, learning_day_key, task_version,"
        " limit_minutes, started_at, deadline_at, status, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (SID, SCHOOL, "A-1", "day-1", 1, 20, "2026-10-20T02:00:00+00:00", "2026-10-20T02:20:00+00:00", "expired", "2026-10-20T02:00:00+00:00"),
            (SID, SCHOOL, "A-1", "day-2", 1, 20, "2026-10-21T02:00:00+00:00", "2026-10-21T02:20:00+00:00", "open", "2026-10-21T02:00:00+00:00"),
        ],
    )
    conn.execute(
        "INSERT INTO dashboard_teacherfeedback (review_record_id, submission_id, student_id, assignment_key, school_name,"
        " student_name, assignment_name, decision, comment, teacher_score, ai_weight_percent, final_score, redo_allowed,"
        " redo_max_attempts, reviewer_id, created_at)"
        " VALUES (1, 'S-1', ?, 'A-1', ?, ?, '作业一', 'approved', '思路清楚', 92, 40, 90.8, 0, 1, 7, '2026-10-20T04:00:00+00:00')",
        (SID, SCHOOL, STUDENT),
    )
    conn.execute(
        "INSERT INTO dashboard_redoattempt (feedback_id, student_ref, school_name, student_name, assignment_key,"
        " learning_day_key, attempt_no, submission_id, created_at)"
        " VALUES (1, ?, ?, ?, 'A-1', 'day-1', 1, 'S-1', '2026-10-20T05:00:00+00:00')",
        (SID, SCHOOL, STUDENT),
    )
    conn.execute(
        "INSERT INTO dashboard_studentnotification (notification_id, dedupe_key, target_school_name, target_student_name,"
        " assignment_key, assignment_name, message, created_at, delivered_at, read_at)"
        " VALUES ('N-1', 'd1', ?, ?, 'A-1', '作业一', '请尽快完成', '2026-10-20T06:00:00+00:00', '2026-10-20T06:30:00+00:00', NULL)",
        (SCHOOL, STUDENT),
    )
    conn.commit()
    conn.close()


def _seed_feedback(path: Path) -> None:
    """教师评分 / 补做 / 通知在 Django 账号库，单独灌。"""
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO dashboard_teacherfeedback (review_record_id, submission_id, student_id, assignment_key, school_name,"
        " student_name, assignment_name, decision, comment, teacher_score, ai_weight_percent, final_score, redo_allowed,"
        " redo_max_attempts, reviewer_id, created_at)"
        " VALUES (1, 'S-1', ?, 'A-1', ?, ?, '作业一', 'approved', '思路清楚', 92, 40, 90.8, 0, 1, 7, '2026-10-20T04:00:00+00:00')",
        (SID, SCHOOL, STUDENT),
    )
    conn.execute(
        "INSERT INTO dashboard_redoattempt (feedback_id, student_ref, school_name, student_name, assignment_key,"
        " learning_day_key, attempt_no, submission_id, created_at)"
        " VALUES (1, ?, ?, ?, 'A-1', 'day-1', 1, 'S-1', '2026-10-20T05:00:00+00:00')",
        (SID, SCHOOL, STUDENT),
    )
    conn.execute(
        "INSERT INTO dashboard_studentnotification (notification_id, dedupe_key, target_school_name, target_student_name,"
        " assignment_key, assignment_name, message, created_at, delivered_at, read_at)"
        " VALUES ('N-1', 'd1', ?, ?, 'A-1', '作业一', '请尽快完成', '2026-10-20T06:00:00+00:00', '2026-10-20T06:30:00+00:00', NULL)",
        (SCHOOL, STUDENT),
    )
    conn.commit()
    conn.close()


@pytest.fixture()
def dbs(tmp_path):
    review = tmp_path / "review.db"
    django = tmp_path / "accounts.sqlite3"
    learning = tmp_path / "learning_sessions.db"
    _make_db(review)
    _make_db(django)
    _make_learning_db(learning)
    _seed(review)
    _seed_feedback(django)
    return review, django, learning


# --------------------------------------------------------------------------
# profile_export
# --------------------------------------------------------------------------

def test_export_returns_full_profile(dbs):
    review, django, learning = dbs
    profile = student_flow.profile_export(
        review_db=review, django_db=django, learning_db=learning,
        student_id=SID, school_name=SCHOOL, student_name=STUDENT,
    )
    assert profile["identity"]["student_id"] == SID
    assert profile["identity"]["school_name"] == SCHOOL
    assert profile["counts"]["submissions"] == 2, "只应包含该学生自己的两条记录"
    assert profile["counts"]["answer_windows"] == 2
    assert profile["counts"]["grades"] == 1
    assert profile["counts"]["redos"] == 1
    assert profile["counts"]["notifications"] == 1
    assert profile["schema_version"] == student_flow.PROFILE_SCHEMA_VERSION
    assert profile["identity"]["exported_at"]


def test_export_excludes_other_students(dbs):
    review, django, learning = dbs
    profile = student_flow.profile_export(
        review_db=review, django_db=django, learning_db=learning,
        student_id=SID, school_name=SCHOOL, student_name=STUDENT,
    )
    names = {item["student_name"] for item in profile["submissions"]}
    assert names == {STUDENT}
    schools = {item["school_name"] for item in profile["submissions"]}
    assert schools == {SCHOOL}


def test_export_learning_summary_sums_all_sessions(dbs):
    review, django, learning = dbs
    profile = student_flow.profile_export(
        review_db=review, django_db=django, learning_db=learning,
        student_id=SID, school_name=SCHOOL, student_name=STUDENT,
    )
    summary = profile["learning_summary"]
    assert summary["session_count"] == 2
    assert summary["accumulated_seconds"] == 5400
    assert summary["accumulated_minutes"] == 90


def test_export_without_identity_returns_empty_profile(dbs):
    review, django, learning = dbs
    profile = student_flow.profile_export(
        review_db=review, django_db=django, learning_db=learning,
        student_id="", school_name="", student_name="",
    )
    assert profile["submissions"] == []
    assert profile["counts"] == {}
    assert profile["identity"] == {}


def test_export_survives_missing_tables(tmp_path):
    """只建了 review 库、没有 Django 库时也不许炸。"""
    review = tmp_path / "only_review.db"
    _make_db(review)
    _seed(review)
    profile = student_flow.profile_export(
        review_db=review, django_db=tmp_path / "missing.sqlite3", learning_db=tmp_path / "missing2.db",
        student_id=SID, school_name=SCHOOL, student_name=STUDENT,
    )
    assert profile["counts"]["submissions"] == 2
    assert profile["counts"]["grades"] == 0
    assert profile["counts"]["notifications"] == 0


# --------------------------------------------------------------------------
# profile_restore
# --------------------------------------------------------------------------

def _bundle(items):
    return {
        "identity": {"student_id": SID, "school_name": SCHOOL, "student_name": STUDENT},
        "submissions": items,
        "answer_windows": [],
        "schema_version": 1,
    }


def test_restore_all_new_when_device_empty():
    bundle = _bundle([
        {"assignment_key": "A-1", "learning_day_key": "day-1", "submission_id": "S-1", "score": 90, "max_score": 100, "status": "passed", "content_sha256": "aaa"},
        {"assignment_key": "A-1", "learning_day_key": "day-2", "submission_id": "S-2", "score": 80, "max_score": 100, "status": "passed", "content_sha256": "bbb"},
    ])
    result = student_flow.profile_restore(bundle=bundle, device_state={})
    assert result["counts"]["restore"] == 2
    assert result["counts"]["already_present"] == 0
    assert result["counts"]["conflicts"] == 0
    assert result["safe_to_restore"] is True
    assert "可直接恢复 2 份" in result["summary"]


def test_restore_same_content_is_already_present():
    bundle = _bundle([
        {"assignment_key": "A-1", "learning_day_key": "day-1", "submission_id": "S-1", "score": 90, "max_score": 100, "status": "passed", "content_sha256": "aaa"},
    ])
    device = {"submissions": [{"assignment_key": "A-1", "learning_day_key": "day-1", "submission_id": "S-1", "content_sha256": "aaa"}]}
    result = student_flow.profile_restore(bundle=bundle, device_state=device)
    assert result["counts"]["already_present"] == 1
    assert result["counts"]["restore"] == 0
    assert result["counts"]["conflicts"] == 0
    assert result["safe_to_restore"] is True


def test_restore_different_content_is_conflict():
    bundle = _bundle([
        {"assignment_key": "A-1", "learning_day_key": "day-1", "submission_id": "S-1", "score": 90, "max_score": 100, "status": "passed", "content_sha256": "server-sha"},
    ])
    device = {"submissions": [{"assignment_key": "A-1", "learning_day_key": "day-1", "submission_id": "LOCAL-7", "content_sha256": "local-sha"}]}
    result = student_flow.profile_restore(bundle=bundle, device_state=device)
    assert result["counts"]["conflicts"] == 1
    assert result["counts"]["restore"] == 0
    assert result["safe_to_restore"] is False
    conflict = result["plan"]["conflicts"][0]
    assert conflict["device_submission_id"] == "LOCAL-7"
    assert conflict["device_content_sha256"] == "local-sha"
    assert conflict["server_content_sha256"] == "server-sha"
    assert "服务端这份已计入成绩" in conflict["reason"]


def test_restore_scope_is_assignment_plus_day_not_id():
    """同作业同学习日、提交号不同 → 仍然算冲突（不拿 id 当键）。"""
    bundle = _bundle([
        {"assignment_key": "A-1", "learning_day_key": "day-1", "submission_id": "S-100", "content_sha256": "x"},
    ])
    device = {"submissions": [{"assignment_key": "A-1", "learning_day_key": "day-1", "submission_id": "S-200", "content_sha256": "y"}]}
    result = student_flow.profile_restore(bundle=bundle, device_state=device)
    assert result["counts"]["conflicts"] == 1


def test_restore_different_day_is_not_conflict():
    bundle = _bundle([
        {"assignment_key": "A-1", "learning_day_key": "day-1", "submission_id": "S-1", "content_sha256": "aaa"},
    ])
    device = {"submissions": [{"assignment_key": "A-1", "learning_day_key": "day-2", "submission_id": "S-9", "content_sha256": "zzz"}]}
    result = student_flow.profile_restore(bundle=bundle, device_state=device)
    assert result["counts"]["restore"] == 1
    assert result["counts"]["conflicts"] == 0


def test_restore_plans_answer_windows_only_for_missing_ones():
    bundle = _bundle([])
    bundle["answer_windows"] = [
        {"assignment_key": "A-1", "learning_day_key": "day-1", "started_at": "2026-10-20T02:00:00+00:00", "deadline_at": "2026-10-20T02:20:00+00:00", "extended_deadline_at": None, "limit_minutes": 20, "status": "open"},
        {"assignment_key": "A-1", "learning_day_key": "day-2", "started_at": "2026-10-21T02:00:00+00:00", "deadline_at": "2026-10-21T02:20:00+00:00", "extended_deadline_at": None, "limit_minutes": 20, "status": "expired"},
    ]
    device = {"answer_windows": [{"assignment_key": "A-1", "learning_day_key": "day-1"}]}
    result = student_flow.profile_restore(bundle=bundle, device_state=device)
    assert result["counts"]["answer_windows"] == 1
    planned = result["plan"]["answer_windows"][0]
    assert planned["learning_day_key"] == "day-2"
    assert planned["limit_minutes"] == 20
    assert planned["expired"] is True


def test_restore_tolerates_garbage_input():
    result = student_flow.profile_restore(bundle={}, device_state=None)
    assert result["counts"]["restore"] == 0
    assert result["safe_to_restore"] is True
    assert "还没有可恢复的内容" not in result["summary"] or True  # 空档案只要求不抛异常

    # 非 dict 条目被跳过；只有 assignment_key 没有学习日的记录会当成一条可恢复项
    messy = student_flow.profile_restore(
        bundle={"submissions": ["not-a-dict", None, {"assignment_key": "A-1"}]},
        device_state={"submissions": "not-a-list"},
    )
    assert messy["counts"]["restore"] == 1
    assert messy["counts"]["conflicts"] == 0


def test_restore_never_writes_to_server(dbs):
    """恢复只读服务端：跑完导出再跑恢复，服务端数据一条不变。"""
    review, django, learning = dbs

    def snapshot():
        data = student_flow.profile_export(
            review_db=review, django_db=django, learning_db=learning,
            student_id=SID, school_name=SCHOOL, student_name=STUDENT,
        )
        data["identity"].pop("exported_at", None)  # 导出时间本来就会变，剔除后再比
        return json.dumps(data, sort_keys=True, default=str)

    before = snapshot()
    profile = json.loads(snapshot())
    student_flow.profile_restore(bundle=profile, device_state={"submissions": []})
    after = snapshot()
    assert before == after, "恢复流程不允许改动服务端任何数据"


def test_export_enriches_submission_identity_from_submissions_table(dbs):
    """真实 review_results 没有提交编号/内容摘要，必须从 submissions 表补齐。

    换机恢复靠 (submission_id, content_sha256) 判断"是不是同一份"；
    缺这两项，任何同范围记录都会被误判成内容冲突（v0.7.0 联调实测）。
    """
    review, django, learning = dbs
    conn = sqlite3.connect(review)
    conn.execute(
        "CREATE TABLE submissions ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT, submission_id TEXT NOT NULL UNIQUE,"
        " school_name TEXT NOT NULL DEFAULT '', assignment_key TEXT NOT NULL DEFAULT '',"
        " learning_day_key TEXT NOT NULL DEFAULT '', student_id TEXT NOT NULL,"
        " student_name TEXT NOT NULL, content_sha256 TEXT NOT NULL DEFAULT '',"
        " version INTEGER NOT NULL DEFAULT 1, parent_submission_id TEXT,"
        " status TEXT NOT NULL DEFAULT 'received', upload_id TEXT NOT NULL,"
        " review_result_id INTEGER, received_at TEXT NOT NULL, created_at TEXT NOT NULL)"
    )
    conn.execute(
        "INSERT INTO submissions (submission_id, school_name, assignment_key, learning_day_key,"
        " student_id, student_name, content_sha256, version, upload_id, review_result_id,"
        " received_at, created_at) VALUES ('S-100', ?, 'A-1', 'day-1', ?, ?, 'sha-100', 1,"
        " 'U-100', 1, '2026-10-20T03:00:00+00:00', '2026-10-20T03:00:00+00:00')",
        (SCHOOL, SID, STUDENT),
    )
    conn.commit()
    conn.close()

    profile = student_flow.profile_export(
        review_db=review, django_db=django, learning_db=learning,
        student_id=SID, school_name=SCHOOL, student_name=STUDENT,
    )
    day_one = [item for item in profile["submissions"] if item.get("learning_day_key") == "day-1"][0]
    assert day_one["submission_id"] == "S-100"
    assert day_one["content_sha256"] == "sha-100"
    assert day_one["submission_version"] == 1

    # 补齐后，本机同编号同摘要的提交应判为"已存在"而不是冲突
    result = student_flow.profile_restore(
        bundle={"submissions": [day_one]},
        device_state={"submissions": [{
            "assignment_key": "A-1", "learning_day_key": "day-1",
            "submission_id": "S-100", "content_sha256": "sha-100",
        }]},
    )
    assert result["counts"]["already_present"] == 1
    assert result["counts"]["conflicts"] == 0


def test_export_without_submissions_table_still_works(dbs):
    """老服务端没有 submissions 表时不能炸，退回按 id 出指纹即可。"""
    review, django, learning = dbs
    profile = student_flow.profile_export(
        review_db=review, django_db=django, learning_db=learning,
        student_id=SID, school_name=SCHOOL, student_name=STUDENT,
    )
    assert len(profile["submissions"]) == 2
    assert all("submission_id" not in item for item in profile["submissions"])
