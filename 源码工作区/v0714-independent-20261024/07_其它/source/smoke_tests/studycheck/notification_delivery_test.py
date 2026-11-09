from __future__ import annotations

import sqlite3
from pathlib import Path
from types import ModuleType


def _create_accounts_database(path: Path) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute(
            """
            CREATE TABLE dashboard_studentnotification (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                notification_id TEXT UNIQUE NOT NULL,
                target_school_name TEXT NOT NULL,
                target_student_name TEXT NOT NULL,
                assignment_key TEXT NOT NULL,
                assignment_name TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at TEXT NOT NULL,
                delivered_at TEXT,
                read_at TEXT
            )
            """
        )
        conn.execute(
            """
            INSERT INTO dashboard_studentnotification (
                notification_id, target_school_name, target_student_name,
                assignment_key, assignment_name, message, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            ("N-1", "示例学校", "张三", "A-1", "第一课", "老师提醒：请完成第一课。", "2026-10-12T00:00:00+00:00"),
        )


def test_teacher_notification_is_delivered_and_acknowledged_by_school_and_name(
    receiver_module: ModuleType,
    tmp_path: Path,
):
    review_db = tmp_path / "review.sqlite3"
    accounts_db = tmp_path / "accounts.sqlite3"
    receiver_module.init_db(review_db)
    _create_accounts_database(accounts_db)

    result = receiver_module.list_daily_reminders(
        review_db,
        "127.0.0.1",
        accounts_database_path=accounts_db,
        student_name="张三",
        school_name="示例学校",
    )
    assert result["unread_count"] == 1
    assert result["notifications"][0]["notification_id"] == "N-1"

    updated = receiver_module.acknowledge_student_notifications(
        accounts_db,
        "张三",
        "示例学校",
        ["N-1"],
    )
    assert updated == 1
    second = receiver_module.list_daily_reminders(
        review_db,
        "127.0.0.1",
        accounts_database_path=accounts_db,
        student_name="张三",
        school_name="示例学校",
    )
    assert second["notifications"] == []


def test_notification_cannot_be_read_by_same_name_in_another_school(receiver_module: ModuleType, tmp_path: Path):
    review_db = tmp_path / "review.sqlite3"
    accounts_db = tmp_path / "accounts.sqlite3"
    receiver_module.init_db(review_db)
    _create_accounts_database(accounts_db)

    result = receiver_module.list_daily_reminders(
        review_db,
        "127.0.0.1",
        accounts_database_path=accounts_db,
        student_name="张三",
        school_name="另一所学校",
    )
    assert result["notifications"] == []
