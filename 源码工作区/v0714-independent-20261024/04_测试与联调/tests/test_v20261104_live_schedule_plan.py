"""2026-11-04 真实联动：课表上传/拉取 + 课程时间安排（学习计划）云端↔本地往返。

对应用户提出的第三点：「课表上传和课程时间安排不会返回云端和本地」。
本测试起**真实 receiver 进程**（临时库、随机端口），用前端生产代码
（services.schedule_service / services.study_plan_service）走真实 HTTP：

  课表：push 上传 → 云端落库 → pull 拉回 → 本地 schedule_store 与云端一致；
  计划：老师侧（dashboard.plan_store，同一份库）发布 → 学生 sync 拉到并写本地缓存
        → mark_item 回写云端 → 本地缓存与云端状态一致。

不碰真实 user_data：所有前端路径都指到 tmp 沙箱。
"""
from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
import urllib.request
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
WORK_ROOT = CLIENT_ROOT.parent
RECEIVER_ROOT = WORK_ROOT / "02_后端" / "receiver"
WEB_ROOT = WORK_ROOT / "02_后端" / "homework_web"
for root in (CLIENT_ROOT, WEB_ROOT, RECEIVER_ROOT):
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

from services import schedule_service, study_plan_service  # noqa: E402
from storage import path_context  # noqa: E402
from workflows import runtime_context  # noqa: E402

TOKEN = "live-schedule-plan-token"
STUDENT = "王测试"
SCHOOL = "示例学校"


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _wait_healthy(port: int, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    last_error = ""
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as response:
                if response.status == 200:
                    return
        except Exception as exc:  # noqa: BLE001
            last_error = str(exc)
        time.sleep(0.15)
    raise AssertionError(f"后端未在 {timeout}s 内就绪：{last_error}")


@pytest.fixture()
def live_receiver(tmp_path):
    port = _free_port()
    database = tmp_path / "plan.db"
    config = tmp_path / "receiver_config.json"
    config.write_text(json.dumps({
        "host": "127.0.0.1",
        "port": port,
        "database_path": str(database),
        "api_token": TOKEN,
        "admin_token": TOKEN,
        "submission_files_dir": str(tmp_path / "submission_files"),
    }, ensure_ascii=False), encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, "receiver_server.py", "--config", str(config)],
        cwd=str(RECEIVER_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        _wait_healthy(port)
        yield {"port": port, "database": database, "base": f"http://127.0.0.1:{port}"}
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


@pytest.fixture()
def client_sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, live_receiver) -> Path:
    """把前端所有运行路径指到 tmp，并写好云端地址与身份。"""
    user_data = tmp_path / "user_data"
    data_dir = user_data / "data"
    config_dir = user_data / "config"
    for directory in (data_dir, config_dir, user_data / "downloads", user_data / "reports", user_data / "logs"):
        directory.mkdir(parents=True, exist_ok=True)
    (config_dir / "settings.json").write_text(json.dumps({
        "backend_base_url": live_receiver["base"],
        "backend_api_token": TOKEN,
    }, ensure_ascii=False), encoding="utf-8")
    (config_dir / "ui_state.json").write_text(json.dumps({
        "student_name": STUDENT,
        "school_name": SCHOOL,
    }, ensure_ascii=False), encoding="utf-8")

    monkeypatch.setattr(path_context, "USER_DATA_DIR", user_data)
    monkeypatch.setattr(path_context, "DATA_DIR", data_dir)
    monkeypatch.setattr(path_context, "CONFIG_DIR", config_dir)
    monkeypatch.setattr(path_context, "DOWNLOADS_DIR", user_data / "downloads")
    monkeypatch.setattr(path_context, "REPORTS_DIR", user_data / "reports")
    monkeypatch.setattr(path_context, "LOGS_DIR", user_data / "logs")
    monkeypatch.setattr(path_context, "USER_RUNTIME_DIR", user_data / "runtime")
    monkeypatch.setattr(path_context, "IMPORTS_DIR", user_data / "imports")
    monkeypatch.setattr(path_context, "LEARNING_TASK_CONFIG_DIR", data_dir / "learning_task_configs")
    monkeypatch.setattr(path_context, "CONFIG_PATH", config_dir / "settings.json")
    monkeypatch.setattr(path_context, "CLIENT_CONFIG_PATH", config_dir / "client_settings.json")
    monkeypatch.setattr(path_context, "SYSTEM_CONFIG_PATH", tmp_path / "system" / "settings.json")
    monkeypatch.setattr(path_context, "UI_STATE_PATH", config_dir / "ui_state.json")
    for name, value in {
        "USER_DATA_DIR": user_data,
        "DATA_DIR": data_dir,
        "CONFIG_DIR": config_dir,
        "DOWNLOADS_DIR": user_data / "downloads",
        "REPORTS_DIR": user_data / "reports",
        "LOGS_DIR": user_data / "logs",
        "USER_RUNTIME_DIR": user_data / "runtime",
        "CONFIG_PATH": config_dir / "settings.json",
        "CLIENT_CONFIG_PATH": config_dir / "client_settings.json",
        "SYSTEM_CONFIG_PATH": tmp_path / "system" / "settings.json",
        "UI_STATE_PATH": config_dir / "ui_state.json",
    }.items():
        monkeypatch.setattr(runtime_context, name, value, raising=False)
    # 本地代理设置会干扰 127.0.0.1 直连。
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")

    # 真实学生第一步：完成云端身份同步（建档），拿到恢复码存进本地状态。
    # 少了这一步，云端档案不存在，带恢复码的请求会被判 IDENTITY_NOT_FOUND(403)。
    from services import resubmit_gate
    from workflows import cloud_profile

    bound = cloud_profile.bind_and_sync(STUDENT, SCHOOL)
    code = str(bound.get("recovery_code") or "").strip()
    assert code, bound
    resubmit_gate.remember_recovery_code(code)
    return user_data


def test_schedule_push_and_pull_round_trip(client_sandbox: Path, live_receiver) -> None:
    """课表：上传到云端 → 重新拉回 → 本地与云端一致。"""
    from storage import schedule_store

    schedule = {
        "schema_version": "1.0",
        "semester": {"name": "2026 秋", "start_date": "2026-09-01", "weeks": 18},
        "preferences": {"earliest": "08:00", "latest": "22:00", "daily_minutes": 90, "weekend_ok": False},
        "entries": [
            {"id": "e1", "course": "STM32 复习", "weekday": 1, "start": "19:00", "end": "20:30"},
            {"id": "e2", "course": "C 语言复习", "weekday": 3, "start": "19:00", "end": "20:30"},
        ],
        "unavailable": [],
    }
    schedule_store.confirm(schedule)

    pushed = schedule_service.push()
    assert pushed["ok"] is True
    assert pushed["schedule"].get("revision", 0) >= 1, pushed

    # 云端确实收到了：直接问后端一次。
    remote = schedule_service.pull()
    assert remote["ok"] is True
    assert remote["schedule"], "云端没有返回课表"
    entries = remote["schedule"].get("payload", {}).get("entries") or []
    assert len(entries) == 2, entries

    # 本地状态：已同步、无待上传改动。
    status = schedule_store.status()
    assert status["needs_upload"] is False, status
    assert int(status.get("cloud_revision") or 0) >= 1, status


def test_study_plan_sync_and_mark_round_trip(client_sandbox: Path, live_receiver) -> None:
    """课程时间安排：老师发布 → 学生拉到并写本地缓存 → 回写状态到云端。"""
    from dashboard import plan_store, schedule_planner

    database = live_receiver["database"]
    today = date.today()
    # 起点固定到「下一个周一」，不用「明天」：下面 preferences 是 weekend_ok=False，
    # 若今天是周四/周五，明天起的两天窗口就只剩周末，planner 会正确地给出
    # 「排期窗口内没有可排日期」，于是这条测同步链路的用例在周末附近必红。
    # 测的是「发布→同步→回写」，不该由"今天是周几"决定红绿。
    start = today + timedelta(days=(7 - today.weekday()) % 7 or 7)
    schedule = {
        "schema_version": "1.0",
        "semester": {"name": "2026 秋", "start_date": start.isoformat(), "weeks": 18},
        "preferences": {"earliest": "08:00", "latest": "22:00", "daily_minutes": 90, "weekend_ok": False},
        "entries": [],
        "unavailable": [],
    }
    tasks = [{"task_id": "t1", "title": "铁头山羊 P26", "minutes": 60, "deadline": (start + timedelta(days=2)).isoformat(), "priority": 50}]
    plan = schedule_planner.build_plan(
        schedule=schedule, tasks=tasks, week=1,
        options={"start_date": start.isoformat(), "days": 2, "daily_max_minutes": 90, "split": True},
    )
    assert plan.get("items"), plan
    batch = plan_store.create_batch(
        database, title="第 1 周任务", week=1, start_date=start.isoformat(),
        options={"days": 2}, created_by="老师",
        plans=[{"student_name": STUDENT, "school_name": SCHOOL, "plan": plan}],
    )
    plan_store.set_status(database, batch_id=batch["batch_id"], status="published")

    synced = study_plan_service.sync()
    assert synced["ok"] is True
    assert synced["items"], "学生端没有拉到任何计划项"
    assert synced["new_batches"], "没有识别到老师新发布的方案"

    # 本地缓存已写入。
    cached = study_plan_service.load_cache()
    assert cached["items"], "本地计划缓存为空"
    assert cached["synced_at"], "本地缓存没有记录同步时间"

    # 今日/未来计划可读（课程时间安排落到本地）。
    upcoming = study_plan_service.upcoming(days=7)
    assert upcoming, "未来计划为空"

    # 回写完成状态 → 云端确实变成 done，本地缓存也跟着变。
    item_id = str(cached["items"][0]["item_id"])
    marked = study_plan_service.mark_item(item_id, "done")
    assert marked["ok"] is True
    cloud_items = plan_store.items_for_student(database, student_name=STUDENT, school_name=SCHOOL)
    cloud_item = next(item for item in cloud_items if str(item["item_id"]) == item_id)
    assert cloud_item["status"] == "done", cloud_item
    local_item = next(item for item in study_plan_service.load_cache()["items"] if str(item["item_id"]) == item_id)
    assert local_item["status"] == "done", local_item


def test_cloud_without_profile_self_heals(client_sandbox: Path, live_receiver) -> None:
    """云端没有这个人的档案（换机/后端重建）→ 自动按首次建档重建，不卡死。

    对冲阻断修复（2026-11-04）：以前带码请求一律被拒，界面只提示「回首页重新
    同步身份」，而首页带的还是同一个被拒的码 → 课表/计划/补交/进度全不可用。
    """
    from storage import path_context

    # 换成云端完全没有档案的新学生；本地还带着上一版的旧恢复码。
    state = json.loads(path_context.UI_STATE_PATH.read_text(encoding="utf-8"))
    state["student_name"] = "新学生"
    state["cloud_recovery_code"] = "OLDCODE99"
    path_context.UI_STATE_PATH.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")

    synced = study_plan_service.sync()
    assert synced["ok"] is True, synced
    assert isinstance(synced.get("items"), list)
    # 自愈后本地应换成云端新发的恢复码。
    state = json.loads(path_context.UI_STATE_PATH.read_text(encoding="utf-8"))
    assert state.get("cloud_recovery_code") != "OLDCODE99", state
    assert str(state.get("cloud_recovery_code") or "").strip(), state


def test_wrong_recovery_code_points_to_teacher(client_sandbox: Path, live_receiver) -> None:
    """云端有档案但恢复码不对 → 不自作聪明重建，而是明确指引学生找老师要码。"""
    from storage import path_context

    state = json.loads(path_context.UI_STATE_PATH.read_text(encoding="utf-8"))
    state["cloud_recovery_code"] = "WRONGCODE"
    path_context.UI_STATE_PATH.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(study_plan_service.PlanSyncError) as excinfo:
        study_plan_service.sync()
    assert excinfo.value.code == "CLOUD_AUTH_REQUIRED", excinfo.value.code
    assert "老师" in str(excinfo.value), str(excinfo.value)
