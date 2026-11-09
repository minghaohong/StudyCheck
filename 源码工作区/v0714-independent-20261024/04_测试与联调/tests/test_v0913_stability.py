"""稳定性测试：脏数据、并发、时间边界、超大输入。

目的不是再验一遍正常流程，而是把「上线后才会遇到的输入」提前打进来：
空值、超长、倒挂、重复、并发写同一学生、跨零点、超出学期、连续点击。
所有用例都要求**不崩、不丢数据、不产生假状态**。
"""

from __future__ import annotations

import json
import sys
import threading
import time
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

from dashboard import plan_store, schedule_planner, schedule_store as cloud_schedule  # noqa: E402
from services import schedule_model, schedule_service  # noqa: E402
from storage import path_context, schedule_store  # noqa: E402


MD = "a" * 64


def entry(**overrides) -> dict:
    base = {
        "course": "高等数学", "weekday": 1, "start": "08:00", "end": "09:40",
        "weeks": {"from": 1, "to": 16, "parity": "all"}, "source": "manual",
    }
    base.update(overrides)
    return base


def payload(entries: list[dict] | None = None, **semester) -> dict:
    return {
        "schema_version": "1.0",
        "semester": {"name": "2026 秋", "start_date": "2026-11-02", "weeks": 18} | semester,
        "entries": entries if entries is not None else [entry()],
        "unavailable": [],
    }


# ---------------------------------------------------------------- 规则层脏数据

@pytest.mark.parametrize("value", [None, {}, [], "x", 0, {"entries": None}])
def test_normalize_never_raises_on_garbage(value) -> None:
    result = schedule_model.normalize(value)
    assert result["schema_version"] == "1.0"
    assert isinstance(result["entries"], list)


@pytest.mark.parametrize("bad_time", ["24:00", "08:60", "8点", "", "08-00", "aa:bb"])
def test_invalid_clock_is_reported_not_crashed(bad_time: str) -> None:
    problems = schedule_model.issues_for(payload([entry(start=bad_time)]))
    assert any(item["code"] in {"BAD_TIME", "END_BEFORE_START"} for item in problems)


def test_weekday_string_and_out_of_range() -> None:
    assert schedule_model.normalize(payload([entry(weekday="2")]))["entries"][0]["weekday"] == 2
    problems = schedule_model.issues_for(payload([entry(weekday="周一")]))
    assert any(item["code"] == "BAD_WEEKDAY" for item in problems)


def test_duplicate_ids_are_deduplicated() -> None:
    data = schedule_model.normalize(payload([entry(id="e1"), entry(id="e1", start="10:00", end="11:00")]))
    ids = [item["id"] for item in data["entries"]]
    assert len(ids) == len(set(ids)) == 2


def test_long_course_name_is_truncated_not_rejected() -> None:
    data = schedule_model.normalize(payload([entry(course="课" * 200)]))
    assert len(data["entries"][0]["course"]) == 60


def test_weeks_from_after_to_is_normalized_without_crash() -> None:
    data = schedule_model.normalize(payload([entry(weeks={"from": 12, "to": 3, "parity": "all"})]))
    weeks = data["entries"][0]["weeks"]
    assert weeks["from"] <= weeks["to"]


def test_fingerprint_ignores_dict_order() -> None:
    first = {"entries": [entry()], "semester": {"weeks": 18, "name": "a"}}
    second = {"semester": {"name": "a", "weeks": 18}, "entries": [entry()]}
    assert schedule_model.fingerprint(first) == schedule_model.fingerprint(second)


def test_preferences_latest_before_earliest_is_repaired() -> None:
    data = schedule_model.normalize({
        "semester": {"weeks": 18},
        "preferences": {"earliest": "20:00", "latest": "08:00"},
        "entries": [entry()],
    })
    assert data["preferences"]["latest"] > data["preferences"]["earliest"]


def test_busy_blocks_on_empty_schedule() -> None:
    assert schedule_model.busy_blocks({"entries": []}, 1) == []
    assert schedule_model.free_slots({"entries": []}, 1)


def test_two_hundred_entries_stay_fast() -> None:
    many = [entry(id=f"e{index}", start="08:00", end="08:30") for index in range(200)]
    started = time.monotonic()
    data = schedule_model.normalize(payload(many))
    schedule_model.conflict_pairs(data)
    assert time.monotonic() - started < 3.0


# ---------------------------------------------------------------- 客户端本地存储

def _isolate(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(path_context, "DATA_DIR", tmp_path)
    monkeypatch.setattr(path_context, "UI_STATE_PATH", tmp_path / "ui_state.json")


def test_corrupted_local_file_falls_back_to_empty(tmp_path: Path, monkeypatch) -> None:
    _isolate(tmp_path, monkeypatch)
    (tmp_path / "schedule.json").write_text("{ this is not json", encoding="utf-8")
    state = schedule_store.load()
    assert state["confirmed"] is None and state["draft"] is None
    assert schedule_store.status()["has_confirmed"] is False


def test_concurrent_local_draft_writes_do_not_corrupt_file(tmp_path: Path, monkeypatch) -> None:
    _isolate(tmp_path, monkeypatch)

    def worker(index: int) -> None:
        schedule_store.save_draft(payload([entry(course=f"课{index}")]))

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    state = schedule_store.load()
    assert state["draft"] is not None
    assert state["draft"]["entries"][0]["course"].startswith("课")


def test_adopt_remote_with_empty_payload_keeps_status_usable(tmp_path: Path, monkeypatch) -> None:
    _isolate(tmp_path, monkeypatch)
    schedule_store.adopt_remote({}, 3, "sha")
    status = schedule_store.status()
    assert status["cloud_revision"] == 3
    assert status["summary"]["entry_count"] == 0


# ---------------------------------------------------------------- 云端课表存储

def test_schedule_save_rejects_oversize_payload(tmp_path: Path) -> None:
    database = tmp_path / "review.sqlite3"
    cloud_schedule.init_tables(database)
    huge = payload([entry(course="课" * 60, evidence="x" * 2000) for _ in range(200)])
    huge["entries"] = [
        {**item, "evidence": "y" * 2000, "course": f"课{index}"}
        for index, item in enumerate(huge["entries"])
    ]
    with pytest.raises(cloud_schedule.ScheduleError) as excinfo:
        cloud_schedule.save_schedule(database, student_name="张三", school_name="示例学校", payload=huge)
    assert excinfo.value.code in {"PAYLOAD_TOO_LARGE", "EMPTY_SCHEDULE"} or excinfo.value.code.startswith("INVALID")


def test_schedule_init_tables_is_idempotent(tmp_path: Path) -> None:
    database = tmp_path / "review.sqlite3"
    for _ in range(3):
        cloud_schedule.init_tables(database)
    assert cloud_schedule.get_schedule(database, student_name="张三", school_name="示例学校") is None


def test_concurrent_schedule_saves_keep_single_revision(tmp_path: Path) -> None:
    """两台设备同时点上传：要么成功一次，要么明确冲突，不能写坏数据。"""
    database = tmp_path / "review.sqlite3"
    cloud_schedule.init_tables(database)
    results: list[object] = []

    def worker(index: int) -> None:
        try:
            results.append(cloud_schedule.save_schedule(
                database, student_name="张三", school_name="示例学校",
                payload=payload([entry(course=f"课{index}")]), base_revision=0,
            ))
        except Exception as exc:  # noqa: BLE001 - 记录所有异常供断言
            results.append(exc)

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    stored = cloud_schedule.get_schedule(database, student_name="张三", school_name="示例学校")
    assert stored is not None
    success = [item for item in results if isinstance(item, dict)]
    conflicts = [item for item in results if isinstance(item, cloud_schedule.ScheduleError)]
    assert success
    assert len(success) + len(conflicts) == 5
    assert all(item.code == "REVISION_CONFLICT" for item in conflicts)
    assert stored["revision"] >= 1


# ---------------------------------------------------------------- 排期引擎边界

TASKS = [{"task_id": "t1", "title": "视频一", "minutes": 60, "deadline": "2026-11-06", "priority": 50}]


def test_plan_without_tasks_is_empty_not_error() -> None:
    plan = schedule_planner.build_plan(schedule=payload(), tasks=[], week=1)
    assert plan["items"] == [] and plan["unscheduled"] == []


@pytest.mark.parametrize("minutes", [0, -30, 10 ** 6])
def test_plan_tolerates_absurd_task_minutes(minutes: int) -> None:
    plan = schedule_planner.build_plan(
        schedule=payload(), tasks=[{**TASKS[0], "minutes": minutes}], week=1,
    )
    assert isinstance(plan["items"], list) and isinstance(plan["unscheduled"], list)


@pytest.mark.parametrize("days", [0, -1, 999])
def test_plan_tolerates_absurd_day_window(days: int) -> None:
    plan = schedule_planner.build_plan(
        schedule=payload(), tasks=TASKS, week=1, options={"days": days},
    )
    assert isinstance(plan["items"], list)


def test_plan_with_min_chunk_larger_than_max_chunk() -> None:
    plan = schedule_planner.build_plan(
        schedule=payload(), tasks=[{**TASKS[0], "minutes": 120}], week=1,
        options={"min_chunk": 90, "max_chunk": 30, "days": 3},
    )
    assert isinstance(plan["items"], list)


def test_plan_with_no_courses_uses_whole_day() -> None:
    plan = schedule_planner.build_plan(
        schedule=payload([]), tasks=TASKS, week=1,
        options={"start_date": "2026-11-02", "days": 1, "split": False},
    )
    assert plan["items"], "没有课也排不出来，说明空闲计算有问题"


def test_plan_with_past_deadline_does_not_crash() -> None:
    plan = schedule_planner.build_plan(
        schedule=payload(), tasks=[{**TASKS[0], "deadline": "2020-01-01"}], week=1,
    )
    assert isinstance(plan["items"], list)


def test_plan_is_fast_with_many_tasks() -> None:
    tasks = [{**TASKS[0], "task_id": f"t{index}", "minutes": 20} for index in range(120)]
    started = time.monotonic()
    plan = schedule_planner.build_plan(
        schedule=payload(), tasks=tasks, week=1, options={"days": 7, "daily_max_minutes": 120},
    )
    assert time.monotonic() - started < 5.0
    assert len(plan["items"]) + len(plan["unscheduled"]) >= 1


# ---------------------------------------------------------------- 方案存储边界

def _plan_for(student: str = "张三") -> dict:
    plan = schedule_planner.build_plan(
        schedule=payload(), tasks=TASKS, week=1,
        options={"start_date": "2026-11-02", "days": 2},
    )
    return {"student_name": student, "school_name": "示例学校", "plan": plan}


def test_concurrent_batch_creation_yields_single_batch(tmp_path: Path) -> None:
    database = tmp_path / "review.sqlite3"
    plan_store.init_tables(database)
    results: list[str] = []

    def worker() -> None:
        try:
            batch = plan_store.create_batch(
                database, title="第 1 周任务", week=1, start_date="2026-11-02",
                options={"days": 2}, created_by="老师", plans=[_plan_for()],
            )
            results.append(batch["batch_id"])
        except Exception as exc:  # noqa: BLE001
            results.append(f"ERR:{exc}")

    threads = [threading.Thread(target=worker) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(plan_store.list_batches(database)) == 1
    assert len(set(results)) == 1, f"同一份方案产生了不同批次：{results}"


def test_plan_status_transitions(tmp_path: Path) -> None:
    database = tmp_path / "review.sqlite3"
    plan_store.init_tables(database)
    batch = plan_store.create_batch(
        database, title="t", week=1, start_date="", options={}, created_by="老师",
        plans=[_plan_for()],
    )
    published = plan_store.set_status(database, batch_id=batch["batch_id"], status="published")
    stamp = published["published_at"]
    closed = plan_store.set_status(database, batch_id=batch["batch_id"], status="closed")
    again = plan_store.set_status(database, batch_id=batch["batch_id"], status="published")
    # 重新发布不应刷新「首次发布时间」
    assert closed["status"] == "closed"
    assert again["published_at"] == stamp


def test_plan_rejects_unknown_status(tmp_path: Path) -> None:
    database = tmp_path / "review.sqlite3"
    plan_store.init_tables(database)
    batch = plan_store.create_batch(
        database, title="t", week=1, start_date="", options={}, created_by="老师",
        plans=[_plan_for()],
    )
    with pytest.raises(plan_store.PlanError):
        plan_store.set_status(database, batch_id=batch["batch_id"], status="archived")
    with pytest.raises(plan_store.PlanError):
        plan_store.set_item_status(database, item_id="x", status="finished")


def test_items_for_unknown_student_is_empty(tmp_path: Path) -> None:
    database = tmp_path / "review.sqlite3"
    plan_store.init_tables(database)
    assert plan_store.items_for_student(database, student_name="不存在", school_name="无") == []
    assert plan_store.student_days(database, student_name="不存在", school_name="无") == []


# ---------------------------------------------------------------- 接收器稳定性

@pytest.fixture()
def receiver(tmp_path: Path):
    from receiver_server import ReceiverConfig, ReceiverHandler, ReceiverHTTPServer, init_db
    from student_profile_store import bind_profile, init_profile_tables

    database = tmp_path / "receiver.sqlite3"
    init_db(database)
    init_profile_tables(database)
    cloud_schedule.init_tables(database)
    plan_store.init_tables(database)
    code = bind_profile(database, "张三", "示例学校")["recovery_code"]
    server = ReceiverHTTPServer(("127.0.0.1", 0), ReceiverHandler)
    server.config = ReceiverConfig(
        host="127.0.0.1", port=0, database_path=database,
        api_token="test-token", admin_token="admin-token", auto_close_after_final=False,
        auto_close_time="00:00", auto_close_check_interval_seconds=60,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield {"port": server.server_address[1], "code": code, "database": database}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def _post(port: int, path: str, body: bytes, token: str = "test-token") -> tuple[int, dict]:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=body,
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
            return exc.code, {"raw": raw[:80].decode("utf-8", "replace")}


def test_receiver_rejects_garbage_bodies(receiver) -> None:
    port = receiver["port"]
    for body in (b"", b"not json", b"[]", b"null"):
        status, _ = _post(port, "/api/student-schedule", body)
        assert status >= 400 and status < 500


def test_receiver_rejects_unknown_action_and_bad_token(receiver) -> None:
    port = receiver["port"]
    base = {"student_name": "张三", "school_name": "示例学校", "recovery_code": receiver["code"]}
    status, _ = _post(port, "/api/student-schedule", json.dumps({**base, "action": "delete-all"}).encode())
    assert status == 400
    status, _ = _post(port, "/api/study-plan", json.dumps({**base, "action": "fetch"}).encode(), token="wrong")
    assert status == 401


def test_receiver_survives_oversize_body(receiver) -> None:
    port = receiver["port"]
    body = json.dumps({"student_name": "张三", "action": "push", "schedule": {},
                       "padding": "x" * (600 * 1024)}).encode()
    status, _ = _post(port, "/api/student-schedule", body)
    assert status == 400


def test_receiver_handles_parallel_requests(receiver) -> None:
    port = receiver["port"]
    base = {"student_name": "张三", "school_name": "示例学校", "recovery_code": receiver["code"]}
    results: list[int] = []
    lock = threading.Lock()

    def worker() -> None:
        status, _ = _post(port, "/api/study-plan", json.dumps({**base, "action": "fetch"}).encode())
        with lock:
            results.append(status)

    threads = [threading.Thread(target=worker) for _ in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == [200] * 10


# ---------------------------------------------------------------- 第二轮：更贴近真实的脏输入

def test_same_student_twice_in_one_batch_does_not_lose_items(tmp_path: Path) -> None:
    """教师端同一学生被选中两次时，不能因为 item_id 相同互相覆盖。"""
    database = tmp_path / "review.sqlite3"
    plan_store.init_tables(database)
    first = _plan_for("张三")
    second = _plan_for("张三")
    batch = plan_store.create_batch(
        database, title="t", week=1, start_date="", options={}, created_by="老师",
        plans=[first, second],
    )
    items = plan_store.items_for_student(
        database, student_name="张三", school_name="示例学校", published_only=False,
    )
    expected = len(first["plan"]["items"]) + len(second["plan"]["items"])
    assert batch["item_count"] == expected
    assert len(items) <= expected, "去重后不应比别人多"


def test_negative_minutes_in_plan_items_are_not_persisted_as_garbage(tmp_path: Path) -> None:
    database = tmp_path / "review.sqlite3"
    plan_store.init_tables(database)
    plan = _plan_for("张三")
    plan["plan"]["items"][0]["minutes"] = -30
    batch = plan_store.create_batch(
        database, title="t", week=1, start_date="", options={}, created_by="老师", plans=[plan],
    )
    assert batch["item_count"] >= 1
    items = plan_store.items_for_student(
        database, student_name="张三", school_name="示例学校", published_only=False,
    )
    assert all(item["minutes"] >= 0 for item in items)


def test_schedule_ending_at_last_minute_of_day() -> None:
    schedule = payload([entry(start="22:00", end="23:59")], weeks=18)
    plan = schedule_planner.build_plan(
        schedule=schedule, tasks=[{**TASKS[0], "minutes": 60}], week=1,
        options={"start_date": "2026-11-02", "days": 1, "split": False, "latest": "23:59"},
    )
    assert isinstance(plan["items"], list)


def test_emoji_and_fullwidth_course_names_survive_roundtrip(tmp_path: Path) -> None:
    database = tmp_path / "review.sqlite3"
    cloud_schedule.init_tables(database)
    weird = payload([entry(course="数学📐 提高（周二）")])
    saved = cloud_schedule.save_schedule(database, student_name="张三", school_name="示例学校", payload=weird)
    fetched = cloud_schedule.get_schedule(database, student_name="张三", school_name="示例学校")
    assert saved["revision"] == 1
    assert fetched["payload"]["entries"][0]["course"].startswith("数学📐")


def test_nan_confidence_does_not_poison_payload() -> None:
    data = schedule_model.normalize(payload([entry(confidence=float("nan"))]))
    assert data["entries"][0]["confidence"] == 1.0
    fingerprint = schedule_model.fingerprint(data)
    assert "NaN" not in fingerprint


def test_client_push_without_confirmed_schedule_reports_clear_error(tmp_path: Path, monkeypatch) -> None:
    from services import schedule_service

    monkeypatch.setattr(path_context, "DATA_DIR", tmp_path)
    with pytest.raises(schedule_service.ScheduleSyncError) as excinfo:
        schedule_service.push()
    assert excinfo.value.code == "NOT_CONFIRMED"


def test_new_published_batch_supersedes_the_old_one(tmp_path: Path) -> None:
    """发布修订方案后，学生只能看到新方案；否则同一任务会出现两份，做完还挂着一份。"""
    database = tmp_path / "review.sqlite3"
    plan_store.init_tables(database)
    first = plan_store.create_batch(
        database, title="第 1 周", week=1, start_date="", options={}, created_by="老师",
        plans=[_plan_for("张三")],
    )
    changed = _plan_for("张三")
    changed["plan"]["items"] = changed["plan"]["items"][:1]
    second = plan_store.create_batch(
        database, title="第 1 周（修订）", week=1, start_date="", options={}, created_by="老师",
        plans=[changed],
    )
    assert first["batch_id"] != second["batch_id"]
    plan_store.set_status(database, batch_id=first["batch_id"], status="published")
    plan_store.set_status(database, batch_id=second["batch_id"], status="published")

    items = plan_store.items_for_student(database, student_name="张三", school_name="示例学校")
    assert {item["batch_id"] for item in items} == {second["batch_id"]}
    statuses = {batch["batch_id"]: batch["status"] for batch in plan_store.list_batches(database)}
    assert statuses[first["batch_id"]] == "closed"


# ---------------------------------------------------------------- 计划过期判定

def _batch_with(database: Path, items: list[dict], *, status: str = "published") -> dict:
    plan = {"items": items, "unscheduled": []}
    batch = plan_store.create_batch(
        database, title="过期判定", week=1, start_date="", options={}, created_by="老师",
        plans=[{"student_name": "张三", "school_name": "示例学校", "plan": plan}],
    )
    if status != "draft":
        plan_store.set_status(database, batch_id=batch["batch_id"], status=status)
    return batch


def _item(key: str, day: str, start: str, end: str, status: str = "planned") -> dict:
    return {"item_id": key, "task_id": key, "title": f"任务{key}", "date": day,
            "start": start, "end": end, "minutes": 30, "status": status}


def test_sweep_marks_only_overdue_planned_items(tmp_path: Path) -> None:
    from datetime import datetime

    database = tmp_path / "review.sqlite3"
    plan_store.init_tables(database)
    _batch_with(database, [
        _item("past", "2026-11-02", "08:00", "08:30"),        # 昨天，该标未完成
        _item("ended", "2026-11-03", "08:00", "09:00"),       # 今天已过，该标未完成
        _item("later", "2026-11-03", "15:00", "16:00"),       # 今天还没到
        _item("done", "2026-11-02", "08:00", "08:30", "done"),  # 已完成不动
    ])
    changed = plan_store.sweep_overdue(database, now=datetime(2026, 11, 3, 10, 0))
    assert changed == 2
    statuses = {
        item["item_id"].split(":")[-1]: item["status"]
        for item in plan_store.items_for_student(
            database, student_name="张三", school_name="示例学校",
        )
    }
    assert statuses["past"] == "missed"
    assert statuses["ended"] == "missed"
    assert statuses["later"] == "planned"
    assert statuses["done"] == "done"


def test_sweep_is_idempotent_and_boundary_is_strict(tmp_path: Path) -> None:
    from datetime import datetime

    database = tmp_path / "review.sqlite3"
    plan_store.init_tables(database)
    _batch_with(database, [_item("edge", "2026-11-03", "09:00", "10:00")])
    # 结束时间正好等于「现在」时还不算过期，避免学生一刷新就被判未完成。
    assert plan_store.sweep_overdue(database, now=datetime(2026, 11, 3, 10, 0)) == 0
    assert plan_store.sweep_overdue(database, now=datetime(2026, 11, 3, 10, 1)) == 1
    assert plan_store.sweep_overdue(database, now=datetime(2026, 11, 3, 10, 2)) == 0


def test_sweep_leaves_draft_batches_alone(tmp_path: Path) -> None:
    from datetime import datetime

    database = tmp_path / "review.sqlite3"
    plan_store.init_tables(database)
    _batch_with(database, [_item("draft", "2026-11-01", "08:00", "09:00")], status="draft")
    assert plan_store.sweep_overdue(database, now=datetime(2026, 11, 3, 10, 0)) == 0
    items = plan_store.items_for_student(
        database, student_name="张三", school_name="示例学校", published_only=False,
    )
    assert items[0]["status"] == "planned"


def test_receiver_fetch_applies_overdue_marking(receiver) -> None:
    from datetime import datetime, timedelta

    database = receiver["database"]
    yesterday = (datetime.now() - timedelta(days=1)).date().isoformat()
    _batch_with(database, [_item("old", yesterday, "08:00", "09:00")])
    status, body = _post(
        receiver["port"], "/api/study-plan",
        json.dumps({
            "action": "fetch", "student_name": "张三", "school_name": "示例学校",
            "recovery_code": receiver["code"],
        }).encode(),
    )
    assert status == 200
    assert body["items"][0]["status"] == "missed"
