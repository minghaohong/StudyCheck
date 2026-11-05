"""联动：请假当天没开始的计划项，挪到后面有空的日子；挪不动就如实保留。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tests._layout import client_root


CLIENT_ROOT = client_root()
WORK_ROOT = CLIENT_ROOT.parent
for root in (CLIENT_ROOT, WORK_ROOT / "02_后端" / "homework_web"):
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

from dashboard import plan_store  # noqa: E402


def schedule_payload(extra_entries: list[dict] | None = None) -> dict:
    return {
        "schema_version": "1.0",
        "semester": {"name": "2026 秋", "start_date": "2026-11-02", "weeks": 18},
        "preferences": {"earliest": "08:00", "latest": "22:00", "daily_minutes": 90,
                        "weekend_ok": False},
        "entries": [
            {"course": "高等数学", "weekday": 1, "start": "08:00", "end": "09:40",
             "weeks": {"from": 1, "to": 16, "parity": "all"}},
            *(extra_entries or []),
        ],
        "unavailable": [],
    }


def make_batch(database: Path, items: list[dict], *, student: str = "张三") -> dict:
    batch = plan_store.create_batch(
        database, title="第 1 周任务", week=1, start_date="2026-11-02",
        options={"daily_max_minutes": 90, "max_chunk": 60, "split": True}, created_by="老师",
        plans=[{"student_name": student, "school_name": "示例学校",
                "plan": {"items": items, "unscheduled": []}}],
    )
    plan_store.set_status(database, batch_id=batch["batch_id"], status="published")
    return batch


def item(key: str, day: str, start: str, end: str, status: str = "planned") -> dict:
    return {"item_id": key, "task_id": key, "title": f"任务{key}", "date": day,
            "start": start, "end": end, "minutes": 60, "status": status}


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    database = tmp_path / "review.sqlite3"
    plan_store.init_tables(database)
    return database


def test_planned_items_move_to_next_free_day(db: Path) -> None:
    make_batch(db, [item("a1", "2026-11-03", "10:00", "11:00")])
    result = plan_store.reschedule_leave(
        db, student_name="张三", school_name="示例学校", leave_date="2026-11-03",
        schedule=schedule_payload(), days=4,
    )
    assert result["moved"] == 1
    remaining = plan_store.items_for_student(db, student_name="张三", school_name="示例学校")
    assert all(entry["date"] != "2026-11-03" for entry in remaining)
    assert remaining[0]["task_id"] == "a1"


def test_done_and_skipped_items_stay_put(db: Path) -> None:
    make_batch(db, [
        item("done1", "2026-11-03", "10:00", "11:00", "done"),
        item("skip1", "2026-11-03", "14:00", "15:00", "skipped"),
        item("todo1", "2026-11-03", "16:00", "17:00"),
    ])
    plan_store.reschedule_leave(
        db, student_name="张三", school_name="示例学校", leave_date="2026-11-03",
        schedule=schedule_payload(), days=4,
    )
    items = {entry["task_id"]: entry for entry in
             plan_store.items_for_student(db, student_name="张三", school_name="示例学校")}
    assert items["done1"]["date"] == "2026-11-03"
    assert items["done1"]["status"] == "done"
    assert items["skip1"]["status"] == "skipped"
    assert items["todo1"]["date"] != "2026-11-03"


def test_nothing_to_move_is_reported_not_errored(db: Path) -> None:
    make_batch(db, [item("a1", "2026-11-03", "10:00", "11:00")])
    result = plan_store.reschedule_leave(
        db, student_name="张三", school_name="示例学校", leave_date="2026-11-10",
        schedule=schedule_payload(),
    )
    assert result["ok"] and result["moved"] == 0
    assert result["reason"]


def test_no_capacity_keeps_original_plan(db: Path) -> None:
    """后面几天全被课占满时不能把任务删掉，必须保留原计划并说明原因。"""
    busy = [
        {"course": f"占满{day}", "weekday": day, "start": "08:00", "end": "22:00",
         "weeks": {"from": 1, "to": 18, "parity": "all"}}
        for day in range(1, 8)
    ]
    make_batch(db, [item("a1", "2026-11-03", "10:00", "11:00")])
    result = plan_store.reschedule_leave(
        db, student_name="张三", school_name="示例学校", leave_date="2026-11-03",
        schedule=schedule_payload(busy), days=4,
    )
    assert result["moved"] == 0
    assert result["reason"]
    kept = plan_store.items_for_student(db, student_name="张三", school_name="示例学校")
    assert [(entry["task_id"], entry["date"]) for entry in kept] == [("a1", "2026-11-03")]


def test_invalid_date_is_rejected(db: Path) -> None:
    with pytest.raises(plan_store.PlanError):
        plan_store.reschedule_leave(db, student_name="张三", school_name="示例学校",
                                    leave_date="11/03", schedule=schedule_payload())


def test_other_students_plan_is_untouched(db: Path) -> None:
    make_batch(db, [item("a1", "2026-11-03", "10:00", "11:00")])
    make_batch(db, [item("b1", "2026-11-03", "10:00", "11:00")], student="李四")
    plan_store.reschedule_leave(
        db, student_name="张三", school_name="示例学校", leave_date="2026-11-03",
        schedule=schedule_payload(), days=4,
    )
    li = plan_store.items_for_student(db, student_name="李四", school_name="示例学校")
    assert [(entry["task_id"], entry["date"]) for entry in li] == [("b1", "2026-11-03")]
