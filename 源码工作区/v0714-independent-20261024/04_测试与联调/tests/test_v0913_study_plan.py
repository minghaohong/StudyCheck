"""课表分配出来的学习任务：方案存库、发布、学生按天读取。"""

from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from tests._layout import client_root


CLIENT_ROOT = client_root()
WORK_ROOT = CLIENT_ROOT.parent
WEB_ROOT = WORK_ROOT / "02_后端" / "homework_web"
RECEIVER_ROOT = WORK_ROOT / "02_后端" / "receiver"
for root in (CLIENT_ROOT, WEB_ROOT, RECEIVER_ROOT):
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

from dashboard import plan_store, schedule_planner  # noqa: E402


SCHEDULE = {
    "schema_version": "1.0",
    "semester": {"name": "2026 秋", "start_date": "2026-11-02", "weeks": 18},
    "preferences": {"earliest": "08:00", "latest": "22:00", "daily_minutes": 90, "weekend_ok": False},
    "entries": [
        {"course": "高等数学", "weekday": 1, "start": "08:00", "end": "09:40",
         "weeks": {"from": 1, "to": 16, "parity": "all"}},
    ],
    "unavailable": [],
}

TASKS = [
    {"task_id": "t1", "title": "视频一", "minutes": 60, "deadline": "2026-11-06", "priority": 50},
]


def plan_for(student: str, school: str = "示例学校") -> dict:
    plan = schedule_planner.build_plan(
        schedule=SCHEDULE, tasks=TASKS, week=1,
        options={"start_date": "2026-11-02", "days": 2, "daily_max_minutes": 90, "split": True},
    )
    return {"student_name": student, "school_name": school, "plan": plan}


def _database(tmp_path: Path) -> Path:
    database = tmp_path / "review.sqlite3"
    plan_store.init_tables(database)
    return database


def test_plan_batch_is_draft_until_published(tmp_path: Path) -> None:
    database = _database(tmp_path)
    batch = plan_store.create_batch(
        database, title="第 1 周任务", week=1, start_date="2026-11-02",
        options={"days": 2}, created_by="老师", plans=[plan_for("张三")],
    )
    assert batch["status"] == "draft"
    assert batch["item_count"] >= 1
    # 草稿对学生不可见。
    assert plan_store.items_for_student(database, student_name="张三", school_name="示例学校") == []

    plan_store.set_status(database, batch_id=batch["batch_id"], status="published")
    items = plan_store.items_for_student(database, student_name="张三", school_name="示例学校")
    assert items and all(item["title"] == "视频一" for item in items)
    days = plan_store.student_days(database, student_name="张三", school_name="示例学校")
    assert days[0]["date"] == items[0]["date"]
    assert days[0]["minutes"] == sum(item["minutes"] for item in items)


def test_same_plan_content_is_not_saved_twice(tmp_path: Path) -> None:
    database = _database(tmp_path)
    first = plan_store.create_batch(
        database, title="第 1 周任务", week=1, start_date="2026-11-02",
        options={"days": 2}, created_by="老师", plans=[plan_for("张三")],
    )
    again = plan_store.create_batch(
        database, title="第 1 周任务", week=1, start_date="2026-11-02",
        options={"days": 2}, created_by="老师", plans=[plan_for("张三")],
    )
    assert again["batch_id"] == first["batch_id"]
    assert again.get("reused") is True
    assert len(plan_store.list_batches(database)) == 1


def test_empty_plan_is_rejected(tmp_path: Path) -> None:
    database = _database(tmp_path)
    with pytest.raises(plan_store.PlanError) as excinfo:
        plan_store.create_batch(database, title="空方案", week=1, start_date="",
                                options={}, created_by="老师", plans=[])
    assert excinfo.value.code == "EMPTY_PLAN"


def test_student_only_sees_own_items(tmp_path: Path) -> None:
    database = _database(tmp_path)
    batch = plan_store.create_batch(
        database, title="第 1 周任务", week=1, start_date="2026-11-02",
        options={"days": 2}, created_by="老师", plans=[plan_for("张三"), plan_for("李四")],
    )
    plan_store.set_status(database, batch_id=batch["batch_id"], status="published")
    zhang = plan_store.items_for_student(database, student_name="张三", school_name="示例学校")
    li = plan_store.items_for_student(database, student_name="李四", school_name="示例学校")
    assert zhang and li
    assert {item["item_id"] for item in zhang}.isdisjoint({item["item_id"] for item in li})


def test_receiver_http_serves_published_plan_and_accepts_status(tmp_path: Path) -> None:
    from receiver_server import ReceiverConfig, ReceiverHandler, ReceiverHTTPServer, init_db
    from student_profile_store import bind_profile, init_profile_tables

    database = tmp_path / "receiver.sqlite3"
    init_db(database)
    init_profile_tables(database)
    plan_store.init_tables(database)
    code = bind_profile(database, "张三", "示例学校")["recovery_code"]
    batch = plan_store.create_batch(
        database, title="第 1 周任务", week=1, start_date="2026-11-02",
        options={"days": 2}, created_by="老师", plans=[plan_for("张三")],
    )

    server = ReceiverHTTPServer(("127.0.0.1", 0), ReceiverHandler)
    server.config = ReceiverConfig(
        host="127.0.0.1", port=0, database_path=database,
        api_token="test-token", admin_token="admin-token", auto_close_after_final=False,
        auto_close_time="00:00", auto_close_check_interval_seconds=60,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/api/study-plan"
    base = {"student_name": "张三", "school_name": "示例学校", "recovery_code": code}

    def post(payload: dict) -> dict:
        request = urllib.request.Request(
            url, data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer test-token"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read())

    try:
        draft = post({**base, "action": "fetch"})
        assert draft["items"] == []   # 草稿不可见

        plan_store.set_status(database, batch_id=batch["batch_id"], status="published")
        published = post({**base, "action": "fetch"})
        assert published["items"]
        assert published["days"][0]["date"] == published["items"][0]["date"]

        item_id = published["items"][0]["item_id"]
        done = post({**base, "action": "item-status", "item_id": item_id, "status": "done"})
        assert done["item"]["status"] == "done"

        # 别人的计划项不能改
        with pytest.raises(urllib.error.HTTPError) as not_mine:
            post({**base, "action": "item-status", "item_id": "it_not_exists", "status": "done"})
        assert not_mine.value.code == 400

        with pytest.raises(urllib.error.HTTPError) as forbidden:
            post({"student_name": "张三", "school_name": "示例学校", "recovery_code": "wrong",
                  "action": "fetch"})
        assert forbidden.value.code == 403
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
