"""联动：老师发布方案 → 学生端拉取时能识别「新计划」，且只提示一次。"""

from __future__ import annotations

import json
import sys
import threading
import types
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

from dashboard import plan_store  # noqa: E402
from services import study_plan_service  # noqa: E402
from storage import path_context  # noqa: E402


def make_batch(database: Path, *, title: str, key: str, date: str, start: str) -> dict:
    batch = plan_store.create_batch(
        database, title=title, week=1, start_date="2026-11-02", options={}, created_by="老师",
        plans=[{"student_name": "张三", "school_name": "示例学校", "plan": {"items": [
            {"item_id": key, "task_id": key, "title": f"任务{key}", "date": date,
             "start": start, "end": "23:00", "minutes": 30},
        ], "unscheduled": []}}],
    )
    plan_store.set_status(database, batch_id=batch["batch_id"], status="published")
    return batch


@pytest.fixture()
def cloud(tmp_path: Path, monkeypatch):
    from receiver_server import ReceiverConfig, ReceiverHandler, ReceiverHTTPServer, init_db
    from student_profile_store import bind_profile, init_profile_tables

    database = tmp_path / "receiver.sqlite3"
    init_db(database)
    init_profile_tables(database)
    plan_store.init_tables(database)
    code = bind_profile(database, "张三", "示例学校")["recovery_code"]
    first = make_batch(database, title="第 1 周任务", key="a1", date="2026-11-03", start="10:00")

    server = ReceiverHTTPServer(("127.0.0.1", 0), ReceiverHandler)
    server.config = ReceiverConfig(
        host="127.0.0.1", port=0, database_path=database,
        api_token="test-token", admin_token="admin-token", auto_close_after_final=False,
        auto_close_time="00:00", auto_close_check_interval_seconds=60,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    monkeypatch.setattr(path_context, "DATA_DIR", tmp_path)
    monkeypatch.setattr(path_context, "UI_STATE_PATH", tmp_path / "ui_state.json")
    (tmp_path / "ui_state.json").write_text(json.dumps({
        "student_name": "张三", "school_name": "示例学校", "cloud_recovery_code": code,
    }), encoding="utf-8")
    monkeypatch.setattr(
        study_plan_service.runtime_context, "load_config",
        lambda: types.SimpleNamespace(
            backend_base_url=f"http://127.0.0.1:{server.server_address[1]}",
            backend_api_token="test-token",
        ),
    )
    try:
        yield {"database": database, "first": first}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_first_sync_reports_the_new_batch_once(cloud) -> None:
    first = study_plan_service.sync()
    assert len(first["batches"]) == 1
    assert [batch["batch_id"] for batch in first["new_batches"]] == [cloud["first"]["batch_id"]]

    again = study_plan_service.sync()
    assert again["new_batches"] == [], "同一份方案不该每次都提示是新的"
    assert study_plan_service.summary()["batch_count"] == 1


def test_second_publish_is_reported_as_new(cloud) -> None:
    study_plan_service.sync()
    second = make_batch(cloud["database"], title="第 1 周任务（修订）", key="a2",
                        date="2026-11-04", start="09:00")
    after = study_plan_service.sync()
    assert [batch["batch_id"] for batch in after["new_batches"]] == [second["batch_id"]]
    # 新方案发布后旧方案自动结束，学生只看到新方案的计划项。
    assert {item["batch_id"] for item in after["items"]} == {second["batch_id"]}
    assert after["batches"][0]["title"] == "第 1 周任务（修订）"


def test_closed_batch_disappears_from_student_view(cloud) -> None:
    study_plan_service.sync()
    plan_store.set_status(cloud["database"], batch_id=cloud["first"]["batch_id"], status="closed")
    after = study_plan_service.sync()
    assert after["items"] == []
    assert after["batches"] == []


def test_batch_meta_has_item_count_and_title(cloud) -> None:
    result = study_plan_service.sync()
    batch = result["batches"][0]
    assert batch["title"] == "第 1 周任务"
    assert batch["item_count"] == 1
    assert batch["minutes"] == 30
    assert batch["published_at"]
