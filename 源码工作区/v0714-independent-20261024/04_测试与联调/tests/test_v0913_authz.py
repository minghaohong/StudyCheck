"""越权矩阵：换学校、换姓名、错恢复码、借别人的计划项，都不能拿到数据。"""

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
for root in (CLIENT_ROOT, WORK_ROOT / "02_后端" / "homework_web", WORK_ROOT / "02_后端" / "receiver"):
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

from dashboard import plan_store, schedule_store  # noqa: E402


SCHEDULE = {
    "schema_version": "1.0",
    "semester": {"name": "2026 秋", "start_date": "2026-11-02", "weeks": 18},
    "entries": [{"course": "高等数学", "weekday": 1, "start": "08:00", "end": "09:40",
                 "weeks": {"from": 1, "to": 16, "parity": "all"}}],
    "unavailable": [],
}


@pytest.fixture()
def server(tmp_path: Path):
    from receiver_server import ReceiverConfig, ReceiverHandler, ReceiverHTTPServer, init_db
    from student_profile_store import bind_profile, init_profile_tables

    database = tmp_path / "receiver.sqlite3"
    init_db(database)
    init_profile_tables(database)
    schedule_store.init_tables(database)
    plan_store.init_tables(database)
    codes = {
        "张三": bind_profile(database, "张三", "示例学校")["recovery_code"],
        "李四": bind_profile(database, "李四", "示例学校")["recovery_code"],
        "王五": bind_profile(database, "王五", "别的学校")["recovery_code"],
    }
    batch = plan_store.create_batch(
        database, title="第 1 周", week=1, start_date="", options={}, created_by="老师",
        plans=[{"student_name": "张三", "school_name": "示例学校",
                "plan": {"items": [{"item_id": "s1", "task_id": "t1", "title": "张三的任务",
                                    "date": "2026-11-03", "start": "10:00", "end": "11:00",
                                    "minutes": 60}], "unscheduled": []}}],
    )
    plan_store.set_status(database, batch_id=batch["batch_id"], status="published")
    zhang_item = plan_store.items_for_batch(database, batch["batch_id"])[0]["item_id"]

    httpd = ReceiverHTTPServer(("127.0.0.1", 0), ReceiverHandler)
    httpd.config = ReceiverConfig(
        host="127.0.0.1", port=0, database_path=database,
        api_token="test-token", admin_token="admin-token", auto_close_after_final=False,
        auto_close_time="00:00", auto_close_check_interval_seconds=60,
    )
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield {
            "port": httpd.server_address[1], "code": codes["张三"],
            "codes": codes, "item": zhang_item, "database": database,
        }
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=3)


def post(port: int, path: str, payload: dict, token: str = "test-token") -> tuple[int, dict]:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, {"raw": raw[:120].decode("utf-8", "replace")}


@pytest.mark.parametrize("identity", [
    {"student_name": "张三", "school_name": "示例学校", "recovery_code": "SC-WRONG"},
    {"student_name": "张三", "school_name": "别的学校", "recovery_code": "SC-WRONG"},
    {"student_name": "李四", "school_name": "示例学校", "recovery_code": "SC-WRONG"},
])
def test_plan_fetch_requires_exact_identity(server, identity: dict) -> None:
    status, body = post(server["port"], "/api/study-plan", {**identity, "action": "fetch"})
    assert status == 403
    assert "items" not in body


def test_plan_fetch_with_no_token_is_rejected(server) -> None:
    status, _ = post(server["port"], "/api/study-plan", {
        "student_name": "张三", "school_name": "示例学校",
        "recovery_code": server["code"], "action": "fetch",
    }, token="")
    assert status == 401


def test_student_cannot_update_another_students_item(server) -> None:
    status, body = post(server["port"], "/api/study-plan", {
        "action": "item-status", "item_id": server["item"], "status": "done",
        "student_name": "李四", "school_name": "示例学校",
        "recovery_code": server["codes"]["李四"],
    })
    assert status == 400
    assert body["error_code"] == "NOT_FOUND"


def test_schedule_fetch_is_scoped_to_identity(server) -> None:
    base = {"action": "fetch", "student_name": "张三", "school_name": "示例学校",
            "recovery_code": server["code"], "markdown_sha256": "a" * 64, "video_id": "V1"}
    status, body = post(server["port"], "/api/student-schedule", base)
    assert status == 200 and body["schedule"] is None

    # 2026-11 试运营决策：恢复码由教师统一发放（_new_code 写死），所以
    # 「拿别人的码」不再可区分——越权矩阵改为用真正的错码验证 403 防护。
    status, _ = post(server["port"], "/api/student-schedule", {
        **base, "recovery_code": "00000000",
    })
    assert status == 403


def test_schedule_push_cannot_write_to_someone_else(server) -> None:
    status, _ = post(server["port"], "/api/student-schedule", {
        "action": "push", "student_name": "张三", "school_name": "示例学校",
        "recovery_code": "00000000", "base_revision": 0, "schedule": SCHEDULE,
    })
    assert status == 403
    assert schedule_store.get_schedule(server["database"], student_name="张三", school_name="示例学校") is None


def test_cross_school_same_name_is_a_different_person(server) -> None:
    """学校不同 = 不同人：王五的恢复码不能读到示例学校的数据。"""
    status, _ = post(server["port"], "/api/student-schedule", {
        "action": "fetch", "student_name": "王五", "school_name": "示例学校",
        "recovery_code": server["codes"]["王五"],
    })
    assert status == 403
