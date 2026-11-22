"""学生端「今日计划」：从云端拉已发布计划、本地缓存、按天显示、回写状态。"""

from __future__ import annotations

import json
import sys
import threading
import types
import urllib.error
from datetime import date as _date, timedelta as _timedelta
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

from dashboard import plan_store, schedule_planner, schedule_store  # noqa: E402
from services import study_plan_service  # noqa: E402
from storage import path_context  # noqa: E402


def _monday_of_this_week() -> _date:
    today = _date.today()
    return today - _timedelta(days=today.isoweekday() - 1)


# 计划一律从「明天」起排，且窗口放宽到 5 天：学生端每次 sync 都会在服务端触发
# sweep_overdue（plan_date < 今天 或 当天 end 已过 → status='missed'），
# 写死的旧日期（2026-11-02）过了那天必挂，报备时也没有 planned 项可挪。
PLAN_START = (_date.today() + _timedelta(days=1)).isoformat()
SEMESTER_START = _monday_of_this_week().isoformat()

SCHEDULE = {
    "schema_version": "1.0",
    "semester": {"name": "2026 秋", "start_date": SEMESTER_START, "weeks": 18},
    "preferences": {"earliest": "08:00", "latest": "22:00", "daily_minutes": 90, "weekend_ok": False},
    "entries": [],
    "unavailable": [],
}
TASKS = [{"task_id": "t1", "title": "视频一", "minutes": 60,
          "deadline": (_date.today() + _timedelta(days=7)).isoformat(), "priority": 50}]


def _published_batch(database: Path) -> dict:
    plan_store.init_tables(database)
    plan = schedule_planner.build_plan(
        schedule=SCHEDULE, tasks=TASKS, week=1,
        options={"start_date": PLAN_START, "days": 5, "daily_max_minutes": 90, "split": True},
    )
    batch = plan_store.create_batch(
        database, title="第 1 周任务", week=1, start_date=PLAN_START,
        options={"days": 5}, created_by="老师",
        plans=[{"student_name": "张三", "school_name": "示例学校", "plan": plan}],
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
    code = bind_profile(database, "张三", "示例学校")["recovery_code"]
    # 报备重排要读课表；补上表与一份空课表，避免「没课表 → 没有空闲」的假路径。
    schedule_store.init_tables(database)
    schedule_store.save_schedule(database, student_name="张三", school_name="示例学校",
                                 payload={**SCHEDULE, "entries": [
                                     {"course": "高等数学", "weekday": 1,
                                      "start": "08:00", "end": "09:40",
                                      "weeks": {"from": 1, "to": 16, "parity": "all"}},
                                 ]})
    _published_batch(database)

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
    config = types.SimpleNamespace(
        backend_base_url=f"http://127.0.0.1:{server.server_address[1]}",
        backend_api_token="test-token",
    )
    monkeypatch.setattr(study_plan_service.runtime_context, "load_config", lambda: config)
    try:
        yield {"database": database, "config": config}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_today_is_empty_before_sync(tmp_path: Path) -> None:
    assert study_plan_service.today("2026-11-02")["items"] == []
    assert study_plan_service.summary()["has_plan"] is False


def test_sync_then_today_and_upcoming(cloud) -> None:
    result = study_plan_service.sync()
    assert result["items"]
    day = result["items"][0]["date"]

    today = study_plan_service.today(day)
    assert today["items"] and today["minutes"] > 0
    assert study_plan_service.today("2020-01-01")["items"] == []

    week = study_plan_service.upcoming(7, day)
    assert week and week[0]["date"] == day
    assert week[0]["items"][0]["start"] <= week[0]["items"][-1]["start"]

    summary = study_plan_service.summary()
    assert summary["has_plan"] and summary["item_count"] == len(result["items"])


def test_mark_item_updates_cloud_and_cache(cloud) -> None:
    study_plan_service.sync()
    item = study_plan_service.load_cache()["items"][0]
    study_plan_service.mark_item(item["item_id"], "done")

    cached = study_plan_service.load_cache()["items"]
    assert next(entry for entry in cached if entry["item_id"] == item["item_id"])["status"] == "done"
    stored = plan_store.items_for_student(cloud["database"], student_name="张三", school_name="示例学校")
    assert next(entry for entry in stored if entry["item_id"] == item["item_id"])["status"] == "done"


def test_mark_item_rejects_unknown_status(cloud) -> None:
    with pytest.raises(study_plan_service.PlanSyncError) as excinfo:
        study_plan_service.mark_item("whatever", "finished")
    assert excinfo.value.code == "INVALID_STATUS"


def test_offline_sync_keeps_cache(cloud, monkeypatch) -> None:
    study_plan_service.sync()
    before = study_plan_service.load_cache()

    def _offline(*args, **kwargs):
        raise urllib.error.URLError("network down")

    monkeypatch.setattr(study_plan_service, "compat_urlopen", _offline)
    with pytest.raises(study_plan_service.PlanSyncError) as excinfo:
        study_plan_service.sync()
    assert excinfo.value.code == "CLOUD_OFFLINE"
    after = study_plan_service.load_cache()
    assert [item["item_id"] for item in after["items"]] == [item["item_id"] for item in before["items"]]


# --------------------------------------------------------------------------- #
# 报备与周日补课（客户端）
# --------------------------------------------------------------------------- #

def test_client_reports_absence_and_refreshes_cache(cloud, monkeypatch) -> None:
    monkeypatch.setattr(path_context, "DATA_DIR", path_context.DATA_DIR)
    before = study_plan_service.sync()
    assert before["items"], "先要有计划可挪"
    # 报备学生实际有计划项的那一天（动态日期，见 PLAN_START 说明）。
    leave_day = before["items"][0]["date"]
    assert all(item["date"] > _date.today().isoformat() for item in before["items"]), \
        "fixture 必须把计划排在还没被清扫成 missed 的日子里"
    result = study_plan_service.report_absence([leave_day], "发烧回家")
    assert result["moved"] == 1
    assert result["absences"][0]["date"] == leave_day
    # 缓存要跟着更新，否则界面还显示旧的那天。
    cached = study_plan_service.load_cache()
    assert all(item["date"] != leave_day for item in cached["items"])


def test_client_absence_requires_dates(cloud) -> None:
    with pytest.raises(study_plan_service.PlanSyncError) as excinfo:
        study_plan_service.report_absence([])
    assert excinfo.value.code == "EMPTY_DATES"


def test_client_absence_offline_does_not_pretend_success(cloud, monkeypatch) -> None:
    """离线时不能本地记一笔就当报备成功：云端那天的任务还挂着。"""
    study_plan_service.sync()
    before = study_plan_service.load_cache()

    def _offline(*args, **kwargs):
        raise urllib.error.URLError("network down")

    monkeypatch.setattr(study_plan_service, "compat_urlopen", _offline)
    with pytest.raises(study_plan_service.PlanSyncError) as excinfo:
        study_plan_service.report_absence(["2026-11-02"], "离线")
    assert excinfo.value.code == "CLOUD_OFFLINE"
    assert study_plan_service.load_cache()["items"] == before["items"]


def _sunday_after_plan_window() -> str:
    """计划窗口结束之后的第一个周日。

    `fill_sunday` 只挪 `plan_date < 目标周日` 且未完成的项；窗口是从「明天」起 5 天，
    所以目标日必须晚于窗口末尾，否则一条都挪不动（moved=0）。这里写死过
    "2026-11-08"，过了那天用例必红——和上面 PLAN_START 注释里记录的是同一个坑。
    """
    base = _date.today() + _timedelta(days=7)
    return (base + _timedelta(days=(7 - base.isoweekday()) % 7 or 7)).isoformat()


def test_client_fill_sunday(cloud) -> None:
    sunday = _sunday_after_plan_window()
    study_plan_service.sync()
    result = study_plan_service.fill_sunday(sunday)
    assert result["ok"] is True, result
    assert result["moved"] >= 1, result
    assert all(item["date"] == sunday for item in study_plan_service.load_cache()["items"])


def test_client_fill_sunday_rejects_weekday(cloud) -> None:
    study_plan_service.sync()
    weekday = (_date.fromisoformat(_sunday_after_plan_window()) - _timedelta(days=1)).isoformat()
    with pytest.raises(study_plan_service.PlanSyncError) as excinfo:
        study_plan_service.fill_sunday(weekday)
    assert excinfo.value.code == "NOT_SUNDAY"


def test_client_lists_absences(cloud) -> None:
    study_plan_service.sync()
    study_plan_service.report_absence(["2026-11-02"], "回家")
    records = study_plan_service.absences()
    assert [item["date"] for item in records] == ["2026-11-02"]
