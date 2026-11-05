"""阶段①：课表结构化、校验、冲突、本地确认与云端同步。

规则层用同一批样本约束客户端与服务端，防止两边对「合法课表」定义漂移。
"""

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

from dashboard import schedule_store as cloud_store  # noqa: E402
from services import schedule_model, schedule_service  # noqa: E402
from storage import path_context, schedule_store  # noqa: E402


def sample(**overrides) -> dict:
    payload = {
        "semester": {"name": "2026 秋", "start_date": "2026-09-01", "weeks": 18},
        "preferences": {"daily_minutes": 90, "earliest": "08:30", "latest": "22:00", "weekend_ok": True},
        "entries": [
            {"course": "高等数学", "weekday": 1, "start": "8:00", "end": "9:40", "location": "A101",
             "weeks": {"from": 1, "to": 16, "parity": "all"}, "source": "manual"},
            {"course": "大学英语", "weekday": 3, "start": "14:00", "end": "15:40",
             "weeks": {"from": 1, "to": 16, "parity": "all"}},
        ],
        "unavailable": [{"weekday": 5, "start": "19:00", "end": "21:00", "reason": "社团"}],
    }
    payload.update(overrides)
    return payload


# ---------------------------------------------------------------- 规则层

def test_normalize_is_deterministic_and_fixes_clock_format() -> None:
    first = schedule_model.normalize(sample())
    second = schedule_model.normalize(json.loads(json.dumps(sample())))
    assert first == second
    assert first["entries"][0]["start"] == "08:00"
    assert first["semester"]["timezone"] == schedule_model.DEFAULT_TIMEZONE
    assert schedule_model.fingerprint(sample()) == schedule_model.fingerprint(first)


def test_fingerprint_changes_when_content_changes() -> None:
    base = schedule_model.fingerprint(sample())
    changed = sample()
    changed["entries"][0]["start"] = "10:00"
    changed["entries"][0]["end"] = "11:40"
    assert schedule_model.fingerprint(changed) != base


def test_empty_schedule_blocks_confirmation() -> None:
    issues = schedule_model.issues_for(sample(entries=[]))
    assert [item["code"] for item in issues] == ["EMPTY_SCHEDULE"]
    assert schedule_model.blocking(sample(entries=[]))[0]["level"] == "error"


@pytest.mark.parametrize("patch,code", [
    ({"weekday": 0}, "BAD_WEEKDAY"),
    ({"weekday": 8}, "BAD_WEEKDAY"),
    ({"start": "25:00"}, "BAD_TIME"),
    ({"start": "10:00", "end": "09:00"}, "END_BEFORE_START"),
    ({"course": ""}, "COURSE_REQUIRED"),
])
def test_bad_entries_are_errors(patch: dict, code: str) -> None:
    payload = sample()
    payload["entries"][0].update(patch)
    codes = [item["code"] for item in schedule_model.issues_for(payload) if item["level"] == "error"]
    assert code in codes


def test_overlapping_courses_are_warnings_not_errors() -> None:
    payload = sample()
    payload["entries"].append({"course": "线性代数", "weekday": 1, "start": "09:00", "end": "10:00"})
    issues = schedule_model.issues_for(payload)
    assert [item["code"] for item in issues] == ["TIME_CONFLICT"]
    assert schedule_model.blocking(payload) == []


def test_odd_and_even_classes_on_the_same_slot_do_not_conflict() -> None:
    payload = sample(entries=[
        {"course": "单周课", "weekday": 2, "start": "08:00", "end": "10:00", "weeks": {"from": 1, "to": 16, "parity": "odd"}},
        {"course": "双周课", "weekday": 2, "start": "08:00", "end": "10:00", "weeks": {"from": 1, "to": 16, "parity": "even"}},
    ])
    assert schedule_model.conflict_pairs(payload) == []


def test_week_range_outside_semester_only_warns() -> None:
    payload = sample()
    payload["entries"][0]["weeks"] = {"from": 1, "to": 30, "parity": "all"}
    issues = schedule_model.issues_for(payload)
    assert [item["code"] for item in issues] == ["WEEK_RANGE_OUTSIDE_SEMESTER"]
    assert schedule_model.blocking(payload) == []


def test_busy_blocks_merge_and_respect_week_parity() -> None:
    payload = sample(entries=[
        {"course": "A", "weekday": 1, "start": "08:00", "end": "09:00"},
        {"course": "B", "weekday": 1, "start": "08:30", "end": "10:00"},
        {"course": "单周", "weekday": 1, "start": "10:00", "end": "11:00", "weeks": {"from": 1, "to": 8, "parity": "odd"}},
    ])
    assert schedule_model.busy_blocks(payload, 1, week=1) == [(480, 660)]
    assert schedule_model.busy_blocks(payload, 1, week=2) == [(480, 600)]


def test_free_slots_respect_preferences_and_weekend_switch() -> None:
    payload = sample(preferences={"earliest": "09:00", "latest": "18:00", "weekend_ok": False})
    monday = schedule_model.free_slots(payload, 1)
    assert monday == [(580, 1080)]
    assert schedule_model.free_slots(payload, 6) == []


def test_summary_counts_courses_and_minutes() -> None:
    summary = schedule_model.summarize(sample())
    assert summary["entry_count"] == 2
    assert summary["course_count"] == 2
    assert summary["weekly_minutes"] == 100 + 100


def test_text_fallback_keeps_unparsed_lines() -> None:
    parsed = schedule_model.parse_simple_lines(
        "周一 08:00-09:40 高等数学 A101\n周三 14:00-15:40 大学英语\n这一行是图片里的备注"
    )
    assert [entry["course"] for entry in parsed] == ["高等数学", "大学英语"]
    assert parsed[0]["location"] == "A101"
    result = schedule_service.parse_text(
        "周一 08:00-09:40 高等数学 A101\n这一行是图片里的备注"
    )
    assert result["unparsed"] == ["这一行是图片里的备注"]


def test_csv_export_escapes_commas() -> None:
    payload = sample(entries=[{"course": "数学, 提高班", "weekday": 1, "start": "08:00", "end": "09:40"}])
    csv = schedule_model.course_table_csv(payload)
    assert '"数学, 提高班"' in csv
    assert csv.splitlines()[0].startswith("星期,开始,结束")


# ---------------------------------------------------------------- 本地存储

def _isolate(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(path_context, "DATA_DIR", tmp_path)
    monkeypatch.setattr(path_context, "UI_STATE_PATH", tmp_path / "ui_state.json")


def test_local_draft_confirm_and_upload_flag(tmp_path: Path, monkeypatch) -> None:
    _isolate(tmp_path, monkeypatch)
    schedule_store.save_draft(sample())
    state = schedule_store.status()
    assert state["has_draft"] and not state["has_confirmed"]
    assert state["schedule"]["entries"][0]["course"] == "高等数学"

    schedule_store.confirm(sample())
    state = schedule_store.status()
    assert state["has_confirmed"] and not state["has_draft"]
    assert state["local_revision"] == 1
    assert state["needs_upload"] is True
    assert state["schedule"]["entries"][0]["course"] == "高等数学"

    schedule_store.mark_synced(3, schedule_model.fingerprint(sample()))
    assert schedule_store.status()["needs_upload"] is False


def test_local_http_schedule_flow_requires_session_and_keeps_entries(tmp_path: Path, monkeypatch) -> None:
    """真实本地 HTTP 入口：会话校验、预览、草稿、确认、重开读取。"""
    from http.server import ThreadingHTTPServer
    from web_desktop_app import StudyCheckHandler

    _isolate(tmp_path, monkeypatch)
    server = ThreadingHTTPServer(("127.0.0.1", 0), StudyCheckHandler)
    server.session_token = "isolated-test-session"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def post(action: str, body: dict, token: str = "isolated-test-session") -> dict:
        request = urllib.request.Request(
            base + "/api/schedule/" + action,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-StudyCheck-Session": token},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=3) as response:
            return json.load(response)

    try:
        with pytest.raises(urllib.error.HTTPError) as denied:
            post("status", {}, token="")
        assert denied.value.code == 401
        parsed = post("preview", {"schedule": sample(), "text": ""})
        assert parsed["ok"] and len(parsed["result"]["schedule"]["entries"]) == 2
        assert post("draft", {"schedule": sample()})["result"]["has_draft"]
        confirmed = post("confirm", {"schedule": sample()})
        assert confirmed["result"]["has_confirmed"]
        restored = post("status", {})["result"]
        assert restored["schedule"]["entries"][0]["course"] == "高等数学"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_confirm_rejects_blocking_errors(tmp_path: Path, monkeypatch) -> None:
    _isolate(tmp_path, monkeypatch)
    with pytest.raises(ValueError):
        schedule_store.confirm(sample(entries=[]))
    assert schedule_store.status()["has_confirmed"] is False


def test_adopt_remote_does_not_count_as_local_edit(tmp_path: Path, monkeypatch) -> None:
    _isolate(tmp_path, monkeypatch)
    schedule_store.adopt_remote(sample(), 5, schedule_model.fingerprint(sample()))
    state = schedule_store.status()
    assert state["cloud_revision"] == 5
    assert state["local_revision"] == 0
    assert state["needs_upload"] is False


# ---------------------------------------------------------------- 云端存储

def test_cloud_save_is_revisioned_and_idempotent(tmp_path: Path) -> None:
    database = tmp_path / "review.sqlite3"
    cloud_store.init_tables(database)
    first = cloud_store.save_schedule(database, student_name="张三", school_name="示例学校",
                                      payload=sample(), base_revision=0)
    assert first["revision"] == 1
    same = cloud_store.save_schedule(database, student_name="张三", school_name="示例学校",
                                     payload=sample(), base_revision=1)
    assert same["revision"] == 1 and same["unchanged"] is True

    changed = sample()
    changed["entries"] = changed["entries"][:1]
    second = cloud_store.save_schedule(database, student_name="张三", school_name="示例学校",
                                       payload=changed, base_revision=1)
    assert second["revision"] == 2
    assert len(cloud_store.history(database, student_name="张三", school_name="示例学校")) == 2


def test_cloud_save_rejects_stale_base_revision(tmp_path: Path) -> None:
    database = tmp_path / "review.sqlite3"
    cloud_store.init_tables(database)
    cloud_store.save_schedule(database, student_name="张三", school_name="示例学校",
                              payload=sample(), base_revision=0)
    changed = sample()
    changed["entries"] = changed["entries"][:1]
    with pytest.raises(cloud_store.ScheduleError) as excinfo:
        cloud_store.save_schedule(database, student_name="张三", school_name="示例学校",
                                  payload=changed, base_revision=0)
    assert excinfo.value.code == "REVISION_CONFLICT"
    assert excinfo.value.detail["server_revision"] == 1


@pytest.mark.parametrize("payload,code", [
    ({"schema_version": "1.0", "semester": {"weeks": 18}, "entries": []}, "EMPTY_SCHEDULE"),
    ({"schema_version": "9.9", "semester": {"weeks": 18}, "entries": [{"course": "A"}]}, "SCHEMA_UNSUPPORTED"),
    ({"schema_version": "1.0", "semester": {"weeks": 0}, "entries": [{"course": "A"}]}, "INVALID_SEMESTER"),
    ({"schema_version": "1.0", "semester": {"weeks": 18}, "entries": [{"course": "A", "weekday": 9, "start": "08:00", "end": "09:00"}]}, "INVALID_ENTRY"),
])
def test_cloud_rejects_invalid_payload(tmp_path: Path, payload: dict, code: str) -> None:
    database = tmp_path / "review.sqlite3"
    cloud_store.init_tables(database)
    with pytest.raises(cloud_store.ScheduleError) as excinfo:
        cloud_store.save_schedule(database, student_name="张三", school_name="示例学校", payload=payload)
    assert excinfo.value.code == code


def test_cloud_list_and_identity_isolation(tmp_path: Path) -> None:
    database = tmp_path / "review.sqlite3"
    cloud_store.init_tables(database)
    cloud_store.save_schedule(database, student_name="张三", school_name="示例学校", payload=sample())
    cloud_store.save_schedule(database, student_name="李四", school_name="示例学校", payload=sample())
    assert len(cloud_store.list_schedules(database)) == 2
    assert cloud_store.get_schedule(database, student_name="张三", school_name="别的学校") is None


# ---------------------------------------------------------------- HTTP 端到端

def test_receiver_http_push_fetch_conflict(tmp_path: Path, monkeypatch) -> None:
    from receiver_server import ReceiverConfig, ReceiverHandler, ReceiverHTTPServer, init_db
    from student_profile_store import bind_profile, init_profile_tables

    database = tmp_path / "receiver.sqlite3"
    init_db(database)
    init_profile_tables(database)
    cloud_store.init_tables(database)
    code = bind_profile(database, "张三", "示例学校")["recovery_code"]

    server = ReceiverHTTPServer(("127.0.0.1", 0), ReceiverHandler)
    server.config = ReceiverConfig(
        host="127.0.0.1", port=0, database_path=database,
        api_token="test-token", admin_token="admin-token", auto_close_after_final=False,
        auto_close_time="00:00", auto_close_check_interval_seconds=60,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/api/student-schedule"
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
        pushed = post({**base, "action": "push", "schedule": sample(), "base_revision": 0})["schedule"]
        assert pushed["revision"] == 1
        fetched = post({**base, "action": "fetch"})["schedule"]
        assert fetched["payload"]["entries"][0]["course"] == "高等数学"

        # 内容完全相同视为幂等，不报冲突；内容不同且修订号过期才拒绝。
        assert post({**base, "action": "push", "schedule": sample(), "base_revision": 0})["schedule"]["unchanged"] is True
        stale = sample()
        stale["entries"] = stale["entries"][:1]
        with pytest.raises(urllib.error.HTTPError) as conflict:
            post({**base, "action": "push", "schedule": stale, "base_revision": 0})
        assert conflict.value.code == 400
        body = json.loads(conflict.value.read())
        assert body["error_code"] == "REVISION_CONFLICT"
        assert body["server_revision"] == 1

        changed = sample()
        changed["entries"] = changed["entries"][:1]
        second = post({**base, "action": "push", "schedule": changed, "base_revision": 1})["schedule"]
        assert second["revision"] == 2
        assert post({**base, "action": "history"})["history"][0]["revision"] == 2

        with pytest.raises(urllib.error.HTTPError) as forbidden:
            post({"student_name": "张三", "school_name": "示例学校", "recovery_code": "wrong",
                  "action": "fetch"})
        assert forbidden.value.code == 403
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_client_service_pushes_confirmed_schedule_and_pulls_it_back(tmp_path: Path, monkeypatch) -> None:
    """客户端服务层：确认后上传、第二台设备读回，内容一致。"""
    import threading
    import types

    from receiver_server import ReceiverConfig, ReceiverHandler, ReceiverHTTPServer, init_db
    from student_profile_store import bind_profile, init_profile_tables

    database = tmp_path / "receiver.sqlite3"
    init_db(database)
    init_profile_tables(database)
    cloud_store.init_tables(database)
    code = bind_profile(database, "张三", "示例学校")["recovery_code"]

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
        schedule_service.runtime_context, "load_config",
        lambda: types.SimpleNamespace(
            backend_base_url=f"http://127.0.0.1:{server.server_address[1]}",
            backend_api_token="test-token",
        ),
    )

    try:
        schedule_store.confirm(sample())
        pushed = schedule_service.push()
        assert pushed["schedule"]["revision"] == 1
        assert schedule_store.status()["needs_upload"] is False

        # 模拟另一台机器：清掉本地确认，再从云端读回。
        schedule_store.adopt_remote({}, 0, "")
        schedule_store.discard_cloud_state()
        pulled = schedule_service.pull(adopt=True)
        assert pulled["adopted"] is True
        assert pulled["schedule"]["revision"] == 1
        assert schedule_store.status()["has_confirmed"] is True
        assert schedule_store.status()["needs_upload"] is False
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
