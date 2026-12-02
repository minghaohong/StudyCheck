# -*- coding: utf-8 -*-
"""v0.7.1 学生端复盘中心测试（不依赖 Django 运行环境）。

覆盖四张表：错题本 / 薄弱点 / 学习日历 / 成绩趋势。

重点验证的是"口径"而不是渲染：
- 同一作业同一天只算最新一条，改两次不会把错题数量翻倍；
- 「标点符号错误。」和「标点符号错误」必须归成同一类问题；
- 趋势参照点是最近一条记录的日期，不是今天（否则旧数据会被判成"已改善"）；
- 库缺表 / 字段缺失 / JSON 损坏时退化成空结果 + data_error，不抛异常。
"""

import json
import sqlite3
import sys
from datetime import date
from pathlib import Path

import pytest
from tests._layout import backend_root

RECEIVER_DIR = backend_root() / "receiver"
if str(RECEIVER_DIR) not in sys.path:
    sys.path.insert(0, str(RECEIVER_DIR))

import review_hub  # noqa: E402


SCHOOL = "示例学校"
STUDENT = "张三"
SID = "张三@示例学校"


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


def _make_review_db(path: Path, *, with_student_id: bool = True) -> None:
    student_id_column = "student_id TEXT NOT NULL DEFAULT ''," if with_student_id else ""
    conn = sqlite3.connect(path)
    conn.executescript(
        f"""
        CREATE TABLE review_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_name TEXT NOT NULL DEFAULT '',
            student_name TEXT NOT NULL DEFAULT '',
            {student_id_column}
            assignment_name TEXT NOT NULL DEFAULT '',
            assignment_key TEXT NOT NULL DEFAULT '',
            learning_day_key TEXT NOT NULL DEFAULT '',
            learning_day_label TEXT NOT NULL DEFAULT '',
            checked_at TEXT NOT NULL DEFAULT '',
            score REAL NOT NULL DEFAULT 0,
            max_score REAL NOT NULL DEFAULT 100,
            status TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '',
            issues_json TEXT NOT NULL DEFAULT '[]',
            updated_at TEXT NOT NULL DEFAULT ''
        );
        """
    )
    conn.commit()
    conn.close()


def _insert(path: Path, *, with_student_id: bool = True, **kwargs) -> None:
    values = {
        "school_name": SCHOOL,
        "student_name": STUDENT,
        "student_id": SID,
        "assignment_name": "光学作业",
        "assignment_key": "A-1",
        "learning_day_key": "day-1",
        "learning_day_label": "第 1 天",
        "checked_at": "2026-10-01T09:00:00+08:00",
        "score": 80,
        "max_score": 100,
        "status": "passed",
        "summary": "",
        "updated_at": "2026-10-01T09:00:00+08:00",
    }
    values.update(kwargs)
    issues = values.pop("issues", [])
    values["issues_json"] = issues if isinstance(issues, str) else json.dumps(issues, ensure_ascii=False)
    columns = list(values)
    if not with_student_id and "student_id" in columns:
        columns.remove("student_id")
    sql = f"INSERT INTO review_results ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})"
    conn = sqlite3.connect(path)
    conn.execute(sql, [values[column] for column in columns])
    conn.commit()
    conn.close()


def _make_learning_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE learning_sessions (
            session_id TEXT PRIMARY KEY,
            student_id TEXT NOT NULL DEFAULT '',
            assignment_key TEXT NOT NULL DEFAULT '',
            required_seconds REAL NOT NULL DEFAULT 0,
            server_started_at TEXT NOT NULL DEFAULT '',
            effective_seconds REAL NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT ''
        );
        """
    )
    conn.commit()
    conn.close()


def _insert_session(path: Path, *, student_id: str = SID, started_at: str, seconds: float) -> None:
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO learning_sessions (session_id, student_id, server_started_at, effective_seconds, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (f"s-{student_id}-{started_at}-{seconds}", student_id, started_at, seconds, started_at),
    )
    conn.commit()
    conn.close()


def _make_django_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE dashboard_teacherfeedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            school_name TEXT NOT NULL DEFAULT '',
            student_name TEXT NOT NULL DEFAULT '',
            assignment_key TEXT NOT NULL DEFAULT '',
            teacher_score REAL,
            final_score REAL,
            ai_weight_percent INTEGER NOT NULL DEFAULT 40,
            decision TEXT NOT NULL DEFAULT 'approved',
            created_at TEXT NOT NULL DEFAULT ''
        );
        """
    )
    conn.commit()
    conn.close()


def _insert_feedback(path: Path, *, teacher_score, final_score=None, assignment_key="A-1", name=STUDENT) -> None:
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO dashboard_teacherfeedback "
        "(school_name, student_name, assignment_key, teacher_score, final_score, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (SCHOOL, name, assignment_key, teacher_score, final_score, "2026-10-02T09:00:00"),
    )
    conn.commit()
    conn.close()


@pytest.fixture()
def review_db(tmp_path: Path) -> Path:
    path = tmp_path / "review_results.db"
    _make_review_db(path)
    return path


# ---------------------------------------------------------------------------
# 错题本
# ---------------------------------------------------------------------------


class TestWrongBook:
    def test_only_returns_target_student(self, review_db):
        _insert(review_db, issues=[{"level": "error", "message": "单位缺失"}])
        _insert(review_db, school_name="另一所学校", student_name="李四", student_id="lisi",
                issues=[{"level": "error", "message": "别人的问题"}])

        data = review_hub.wrong_book(review_db=review_db, student_id=SID, school_name=SCHOOL, student_name=STUDENT)
        assert [item["message"] for item in data["items"]] == ["单位缺失"]

    def test_duplicate_day_keeps_latest_only(self, review_db):
        _insert(review_db, score=40, updated_at="2026-10-01T09:00:00+08:00",
                issues=[{"level": "error", "message": "旧问题"}])
        _insert(review_db, score=90, updated_at="2026-10-01T11:00:00+08:00",
                issues=[{"level": "error", "message": "新问题"}])

        data = review_hub.wrong_book(review_db=review_db, student_id=SID)
        assert [item["message"] for item in data["items"]] == ["新问题"]
        assert data["counts"]["items"] == 1

    def test_punctuation_variants_share_one_topic(self, review_db):
        _insert(review_db, learning_day_key="d1", checked_at="2026-10-01T09:00:00+08:00",
                updated_at="2026-10-01T09:00:00+08:00",
                issues=[{"level": "warn", "message": "标点符号错误。"}])
        _insert(review_db, learning_day_key="d2", checked_at="2026-10-05T09:00:00+08:00",
                updated_at="2026-10-05T09:00:00+08:00",
                issues=[{"level": "warn", "message": "标点符号错误"}])

        data = review_hub.wrong_book(review_db=review_db, student_id=SID)
        assert data["counts"]["topics"] == 1
        assert data["counts"]["repeat"] == 2
        assert data["topics"][0]["count"] == 2
        assert data["items"][0]["appearances"] == 2

    def test_severity_mapping(self, review_db):
        _insert(review_db, issues=[
            {"level": "error", "message": "严重问题"},
            {"level": "info", "message": "轻微提示"},
            {"level": "warn", "message": "需要注意"},
        ])
        data = review_hub.wrong_book(review_db=review_db, student_id=SID)
        by_message = {item["message"]: item["severity"] for item in data["items"]}
        assert by_message == {"严重问题": "high", "轻微提示": "low", "需要注意": "medium"}

    def test_location_used_when_message_missing(self, review_db):
        _insert(review_db, issues=[{"level": "warn", "location": "第三段"}])
        data = review_hub.wrong_book(review_db=review_db, student_id=SID)
        assert data["items"][0]["topic"] == "第三段"

    def test_limit_truncates_but_counts_stay_total(self, review_db):
        _insert(review_db, issues=[{"level": "warn", "message": f"问题{i}"} for i in range(5)])
        data = review_hub.wrong_book(review_db=review_db, student_id=SID, limit=2)
        assert len(data["items"]) == 2
        assert data["counts"]["items"] == 5
        assert data["counts"]["shown"] == 2

    def test_missing_database_returns_data_error(self, tmp_path):
        data = review_hub.wrong_book(review_db=tmp_path / "nope.db", student_id=SID)
        assert data["items"] == []
        assert data["data_error"]

    def test_broken_issues_json_does_not_raise(self, review_db):
        _insert(review_db, issues="{not json")
        data = review_hub.wrong_book(review_db=review_db, student_id=SID)
        assert data["items"] == []
        assert data["data_error"] == ""

    def test_falls_back_to_name_when_student_id_column_missing(self, tmp_path):
        path = tmp_path / "old.db"
        _make_review_db(path, with_student_id=False)
        _insert(path, with_student_id=False, issues=[{"level": "error", "message": "老库问题"}])
        data = review_hub.wrong_book(review_db=path, school_name=SCHOOL, student_name=STUDENT)
        assert [item["message"] for item in data["items"]] == ["老库问题"]

    def test_empty_identity_returns_nothing(self, review_db):
        _insert(review_db, issues=[{"level": "error", "message": "单位缺失"}])
        data = review_hub.wrong_book(review_db=review_db)
        assert data["items"] == []


# ---------------------------------------------------------------------------
# 薄弱点
# ---------------------------------------------------------------------------


class TestWeakPoints:
    def test_worsening_and_improving(self, review_db):
        # 最近一窗口内出现 2 次，之前窗口 0 次 → worsening
        _insert(review_db, learning_day_key="d1", checked_at="2026-10-18T09:00:00+08:00",
                updated_at="2026-10-18T09:00:00+08:00",
                issues=[{"level": "warn", "message": "单位缺失"}])
        _insert(review_db, learning_day_key="d2", checked_at="2026-10-20T09:00:00+08:00",
                updated_at="2026-10-20T09:00:00+08:00",
                issues=[{"level": "warn", "message": "单位缺失"}])
        # 只在早期出现一次 → improving
        _insert(review_db, learning_day_key="d3", checked_at="2026-10-02T09:00:00+08:00",
                updated_at="2026-10-02T09:00:00+08:00",
                issues=[{"level": "warn", "message": "格式混乱"}])

        data = review_hub.weak_points(review_db=review_db, student_id=SID)
        trends = {item["topic"]: item["trend"] for item in data["topics"]}
        assert trends["单位缺失"] == "worsening"
        assert trends["格式混乱"] == "improving"
        assert data["summary"]["worsening"] == 1
        assert data["summary"]["improving"] == 1

    def test_reference_date_is_latest_record_not_today(self, review_db):
        _insert(review_db, checked_at="2024-01-01T09:00:00+08:00", updated_at="2024-01-01T09:00:00+08:00",
                issues=[{"level": "warn", "message": "单位缺失"}])
        data = review_hub.weak_points(review_db=review_db, student_id=SID)
        assert data["summary"]["reference_date"] == "2024-01-01"

    def test_window_is_configurable(self, review_db):
        _insert(review_db, learning_day_key="d1", checked_at="2026-10-20T09:00:00+08:00",
                updated_at="2026-10-20T09:00:00+08:00",
                issues=[{"level": "warn", "message": "单位缺失"}])
        narrow = review_hub.weak_points(review_db=review_db, student_id=SID, window_days=1)
        wide = review_hub.weak_points(review_db=review_db, student_id=SID, window_days=30)
        assert narrow["summary"]["window_days"] == 1
        assert wide["summary"]["window_days"] == 30

    def test_assignments_are_deduplicated(self, review_db):
        _insert(review_db, learning_day_key="d1", checked_at="2026-10-01T09:00:00+08:00",
                updated_at="2026-10-01T09:00:00+08:00",
                issues=[{"level": "warn", "message": "单位缺失"}])
        _insert(review_db, learning_day_key="d2", checked_at="2026-10-02T09:00:00+08:00",
                updated_at="2026-10-02T09:00:00+08:00",
                issues=[{"level": "warn", "message": "单位缺失"}])
        data = review_hub.weak_points(review_db=review_db, student_id=SID)
        assert data["topics"][0]["assignment_count"] == 1

    def test_missing_database_returns_data_error(self, tmp_path):
        data = review_hub.weak_points(review_db=tmp_path / "nope.db", student_id=SID)
        assert data["topics"] == []
        assert data["data_error"]


# ---------------------------------------------------------------------------
# 学习日历
# ---------------------------------------------------------------------------


class TestCalendar:
    def test_groups_by_day_with_minutes(self, tmp_path):
        review_db = tmp_path / "review_results.db"
        learning_db = tmp_path / "learning_sessions.db"
        _make_review_db(review_db)
        _make_learning_db(learning_db)
        _insert(review_db, learning_day_key="d1", checked_at="2026-10-01T09:00:00+08:00",
                updated_at="2026-10-01T09:00:00+08:00")
        _insert(review_db, learning_day_key="d2", checked_at="2026-10-03T09:00:00+08:00",
                updated_at="2026-10-03T09:00:00+08:00", score=60)
        _insert_session(learning_db, started_at="2026-10-01T09:00:00+08:00", seconds=600)
        _insert_session(learning_db, started_at="2026-10-01T10:00:00+08:00", seconds=600)

        data = review_hub.calendar(review_db=review_db, learning_db=learning_db, student_id=SID, month="2026-10")
        assert data["month"] == "2026-10"
        assert len(data["days"]) == 31
        first = data["days"][0]
        assert first["date"] == "2026-10-01"
        assert first["submissions"] == 1
        assert first["minutes"] == 20.0
        assert first["level"] == 2
        assert data["summary"]["active_days"] == 2
        assert data["summary"]["total_minutes"] == 20.0

    def test_other_students_sessions_excluded(self, tmp_path):
        review_db = tmp_path / "review_results.db"
        learning_db = tmp_path / "learning_sessions.db"
        _make_review_db(review_db)
        _make_learning_db(learning_db)
        _insert_session(learning_db, student_id="别人", started_at="2026-10-01T09:00:00+08:00", seconds=3600)

        data = review_hub.calendar(review_db=review_db, learning_db=learning_db, student_id=SID, month="2026-10")
        assert data["summary"]["total_minutes"] == 0.0
        assert data["summary"]["active_days"] == 0

    def test_december_bounds_do_not_overflow(self, review_db):
        _insert(review_db, checked_at="2026-12-05T09:00:00+08:00", updated_at="2026-12-05T09:00:00+08:00")
        data = review_hub.calendar(review_db=review_db, student_id=SID, month="2026-12")
        assert len(data["days"]) == 31
        assert data["days"][-1]["date"] == "2026-12-31"

    def test_invalid_month_falls_back_to_latest_data_month(self, review_db):
        _insert(review_db, checked_at="2026-07-05T09:00:00+08:00", updated_at="2026-07-05T09:00:00+08:00")
        data = review_hub.calendar(review_db=review_db, student_id=SID, month="不是月份")
        assert data["month"] == "2026-07"

    def test_streak_counts_consecutive_days(self, review_db):
        for day in ("01", "02", "03", "06"):
            _insert(review_db, learning_day_key=f"d{day}",
                    checked_at=f"2026-10-{day}T09:00:00+08:00",
                    updated_at=f"2026-10-{day}T09:00:00+08:00")
        data = review_hub.calendar(review_db=review_db, student_id=SID, month="2026-10")
        assert data["streak"]["longest"] == 3
        assert data["streak"]["current"] == 1
        assert data["streak"]["last_active"] == "2026-10-06"

    def test_heat_level_thresholds(self):
        assert review_hub._heat_level(0, 0) == 0
        assert review_hub._heat_level(1, 0) == 1
        assert review_hub._heat_level(15, 0) == 2
        assert review_hub._heat_level(45, 0) == 3
        assert review_hub._heat_level(90, 0) == 4
        assert review_hub._heat_level(0, 3) == 4


# ---------------------------------------------------------------------------
# 成绩趋势
# ---------------------------------------------------------------------------


class TestScoreTrend:
    def test_points_are_in_chronological_order(self, review_db):
        _insert(review_db, learning_day_key="d1", checked_at="2026-10-05T09:00:00+08:00",
                updated_at="2026-10-05T09:00:00+08:00", score=70)
        _insert(review_db, learning_day_key="d2", checked_at="2026-10-01T09:00:00+08:00",
                updated_at="2026-10-01T09:00:00+08:00", score=50)
        data = review_hub.score_trend(review_db=review_db, student_id=SID)
        assert [point["percent"] for point in data["points"]] == [50.0, 70.0]
        assert data["summary"]["trend"] == "up"

    def test_teacher_score_merged_and_composited(self, tmp_path):
        review_db = tmp_path / "review_results.db"
        django_db = tmp_path / "accounts.sqlite3"
        _make_review_db(review_db)
        _make_django_db(django_db)
        _insert(review_db, score=90)
        _insert_feedback(django_db, teacher_score=100, final_score=None)

        data = review_hub.score_trend(review_db=review_db, django_db=django_db,
                                      student_id=SID, school_name=SCHOOL, student_name=STUDENT)
        point = data["points"][0]
        assert point["teacher_percent"] == 100.0
        # 默认 AI 权重 40%：90*0.4 + 100*0.6 = 96
        assert point["final_percent"] == 96.0
        assert data["summary"]["average_teacher_percent"] == 100.0

    def test_published_final_score_wins(self, tmp_path):
        review_db = tmp_path / "review_results.db"
        django_db = tmp_path / "accounts.sqlite3"
        _make_review_db(review_db)
        _make_django_db(django_db)
        _insert(review_db, score=90)
        _insert_feedback(django_db, teacher_score=100, final_score=88)

        data = review_hub.score_trend(review_db=review_db, django_db=django_db,
                                      student_id=SID, school_name=SCHOOL, student_name=STUDENT)
        assert data["points"][0]["final_percent"] == 88.0

    def test_moving_average_window(self, review_db):
        for index, score in enumerate((10, 20, 30, 40)):
            _insert(review_db, learning_day_key=f"d{index}",
                    checked_at=f"2026-10-0{index + 1}T09:00:00+08:00",
                    updated_at=f"2026-10-0{index + 1}T09:00:00+08:00", score=score)
        data = review_hub.score_trend(review_db=review_db, student_id=SID, ma_window=2)
        values = [item["value"] for item in data["moving_average"]]
        assert values == [10.0, 15.0, 25.0, 35.0]

    def test_trend_down_and_flat(self, review_db):
        _insert(review_db, learning_day_key="d1", checked_at="2026-10-01T09:00:00+08:00",
                updated_at="2026-10-01T09:00:00+08:00", score=90)
        _insert(review_db, learning_day_key="d2", checked_at="2026-10-02T09:00:00+08:00",
                updated_at="2026-10-02T09:00:00+08:00", score=60)
        data = review_hub.score_trend(review_db=review_db, student_id=SID)
        assert data["summary"]["trend"] == "down"
        assert data["summary"]["delta"] == -30.0

    def test_missing_teacher_score_leaves_field_empty(self, review_db):
        _insert(review_db, score=80)
        data = review_hub.score_trend(review_db=review_db, student_id=SID)
        assert data["points"][0]["teacher_percent"] is None
        assert data["summary"]["average_teacher_percent"] is None

    def test_missing_database_returns_data_error(self, tmp_path):
        data = review_hub.score_trend(review_db=tmp_path / "nope.db", student_id=SID)
        assert data["points"] == []
        assert data["data_error"]


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------


def test_percent_handles_zero_max():
    assert review_hub._percent(0, 0) == 0.0
    assert review_hub._percent(8, 10) == 80.0
    assert review_hub._percent("bad", 10) == 0.0


def test_topic_key_normalises_whitespace_and_punctuation():
    assert review_hub._topic_key("  标点 符号错误。 ") == "标点符号错误"
    assert review_hub._topic_key("ABC") == review_hub._topic_key("abc")


def test_month_bounds_rejects_bad_input():
    assert review_hub._month_bounds("2026-10") == (date(2026, 10, 1), date(2026, 11, 1))
    assert review_hub._month_bounds("2026-12") == (date(2026, 12, 1), date(2027, 1, 1))
    assert review_hub._month_bounds("2026-13") is None
    assert review_hub._month_bounds("") is None
