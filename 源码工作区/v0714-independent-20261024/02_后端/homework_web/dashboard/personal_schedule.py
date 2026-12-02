"""Two-week course pacing set by teachers, separate from original MD dates."""

from __future__ import annotations

import math
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path


def _connect(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=5)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout=5000")
    connection.execute("""CREATE TABLE IF NOT EXISTS personal_course_schedule (
        student_id TEXT PRIMARY KEY, start_date TEXT NOT NULL, due_date TEXT NOT NULL,
        baseline_at_start INTEGER NOT NULL, updated_by TEXT NOT NULL, updated_at TEXT NOT NULL
    )""")
    return connection


def load_plans(path: Path) -> dict[str, dict]:
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        return {row["student_id"]: dict(row) for row in connection.execute("SELECT * FROM personal_course_schedule")}


def set_plan(path: Path, student_id: str, start: date, due: date, baseline: int, operator: str) -> dict:
    if not student_id or not operator:
        raise ValueError("student_id and operator required")
    if due < start or due > start + timedelta(days=13):
        raise ValueError("截止日期必须在布置日起14天内")
    if baseline < 0:
        raise ValueError("baseline cannot be negative")
    from datetime import datetime
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    with closing(_connect(path)) as connection:
        existing = connection.execute("SELECT start_date, baseline_at_start FROM personal_course_schedule WHERE student_id=?", (student_id,)).fetchone()
        if existing:
            if existing["start_date"] != start.isoformat():
                raise ValueError("已启用的布置日不能改动；可调整截止日期")
            baseline = existing["baseline_at_start"]
        connection.execute("""INSERT INTO personal_course_schedule
            (student_id,start_date,due_date,baseline_at_start,updated_by,updated_at)
            VALUES (?,?,?,?,?,?) ON CONFLICT(student_id) DO UPDATE SET
            due_date=excluded.due_date, updated_by=excluded.updated_by, updated_at=excluded.updated_at""",
            (student_id, start.isoformat(), due.isoformat(), baseline, operator, now))
        connection.commit()
    return {"student_id": student_id, "start_date": start.isoformat(), "due_date": due.isoformat(), "baseline_at_start": baseline}


def pacing(plan: dict | None, target: int, recognized: int, today: date) -> dict:
    if not plan:
        return {"active": False, "today_suggested": None, "tomorrow_suggested": None,
                "ahead_count": None, "behind_count": None, "due_date": None}
    start = date.fromisoformat(plan["start_date"])
    due = date.fromisoformat(plan["due_date"])
    days = (due - start).days + 1
    pending = max(target - int(plan["baseline_at_start"]), 0)

    def cumulative(day_index: int) -> int:
        return math.ceil(pending * min(max(day_index, 0), days) / days)

    index = (today - start).days
    today_suggested = cumulative(index + 1) - cumulative(index) if 0 <= index < days else 0
    tomorrow_suggested = cumulative(index + 2) - cumulative(index + 1) if 0 <= index + 1 < days else 0
    planned = cumulative(index + 1)
    actual = max(recognized - int(plan["baseline_at_start"]), 0)
    difference = actual - planned
    return {"active": True, "start_date": start.isoformat(), "due_date": due.isoformat(),
            "today_suggested": today_suggested, "tomorrow_suggested": tomorrow_suggested,
            "ahead_count": max(difference, 0), "behind_count": max(-difference, 0),
            "planned_cumulative": planned, "actual_since_start": actual, "days_remaining": max((due - today).days + 1, 0)}
