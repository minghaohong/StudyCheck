# -*- coding: utf-8 -*-
"""PlaybackController 摄像头监测接线测试（C1 接线 + C4 时长显示）。

不打开真实播放器：直接调 _start_watch_monitor / _feed_watch_monitor /
_watch_status，验证：
- 开关关 → 不建 monitor、不碰摄像头；
- 开关开 + 未同意 + 拒绝弹窗 → 不启动、record 打上 needs_consent；
- 开关开 + 同意 + 无摄像头 → 状态 camera_unavailable、时长不计入；
- 有 monitor 时 record_progress 心跳回包里带 watch_monitor（含两行时长），
  pause/close 事件停拍、close 停掉 monitor。
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

import pytest

_HERE = Path(__file__).resolve().parent
_FRONTEND = _HERE.parent
if str(_FRONTEND) not in sys.path:
    sys.path.insert(0, str(_FRONTEND))

from desktop.playback_controller import PlaybackController  # noqa: E402
from learning import watch_monitor as wm  # noqa: E402


class FakeWatchClient:
    def __init__(self, *args, **kwargs):
        self.status_payload = {"enabled": True, "consented": False}
        self.reported: list = []
        self.consents: list = []
        self.uploads: list = []

    def fetch_status(self, course_key=""):
        return dict(self.status_payload)

    def send_consent(self, granted, *, text_version=""):
        self.consents.append(granted)
        return {"granted": granted}

    def report_state(self, session_id, monitoring_state, detail=""):
        self.reported.append((session_id, monitoring_state, detail))
        return {"monitoring_state": monitoring_state}

    def upload_evidence(self, **kwargs):
        self.uploads.append(kwargs)
        return {"id": 1}


class FakeConfig:
    backend_base_url = "http://127.0.0.1:9"
    device_token = "tok"


@pytest.fixture()
def controller(tmp_path):
    ctrl = PlaybackController(
        sessions_path=tmp_path / "sessions.json",
        log_callback=lambda _msg: None,
        run_on_ui=lambda fn, *a, **k: fn(*a, **k),
        refresh_learning_list=lambda: None,
        consent_prompt=lambda _text: True,
    )
    return ctrl


def _record():
    return {
        "session_id": "player-sess-1",
        "student_id": "造数据甲",
        "video_id": "v1",
        "assignment_key": "a1",
        "required_seconds": 600,
        "authoritative_timer": {"session_id": "sess-1", "effective_seconds": 120.0},
    }


def test_switch_off_does_not_start_monitor(controller, tmp_path, monkeypatch):
    monkeypatch.setattr("learning.watch_client.WatchClient", FakeWatchClient)
    monkeypatch.setattr("workflows.runtime_context.load_config", lambda: FakeConfig())
    monkeypatch.setattr("workflows.runtime_context.DATA_DIR", tmp_path)
    client = FakeWatchClient()
    client.status_payload = {"enabled": False, "consented": False}
    monkeypatch.setattr("learning.watch_client.WatchClient", lambda *a, **k: client)
    record = _record()
    controller._start_watch_monitor(record)
    assert controller._watch_monitors == {}
    assert "watch_monitor_needs_consent" not in record


def test_no_consent_and_prompt_declined_does_not_start(controller, tmp_path, monkeypatch):
    monkeypatch.setattr("learning.watch_client.WatchClient", lambda *a, **k: FakeWatchClient())
    monkeypatch.setattr("workflows.runtime_context.load_config", lambda: FakeConfig())
    monkeypatch.setattr("workflows.runtime_context.DATA_DIR", tmp_path)
    controller.consent_prompt = lambda _text: False
    record = _record()
    controller._start_watch_monitor(record)
    assert controller._watch_monitors == {}
    assert record["watch_monitor_needs_consent"] is True


def test_no_camera_reports_unavailable(controller, tmp_path, monkeypatch):
    monkeypatch.setattr("learning.watch_client.WatchClient", lambda *a, **k: FakeWatchClient())
    monkeypatch.setattr("workflows.runtime_context.load_config", lambda: FakeConfig())
    monkeypatch.setattr("workflows.runtime_context.DATA_DIR", tmp_path)
    record = _record()
    controller._start_watch_monitor(record)
    monitor = controller._watch_monitors["player-sess-1"]
    assert monitor.state == "camera_unavailable"
    assert monitor.monitoring_state() == "camera_unavailable"
    assert monitor.counted() is False


class FakeMonitor:
    """已启动的 monitor：拍得到、人在、计时正常。"""

    def __init__(self, *args, **kwargs):
        self.state = "monitoring"
        self.set_playing_calls: list = []
        self.set_page_calls: list = []
        self.stopped = False

    def start(self, **kwargs):
        return "monitoring"

    def stop(self):
        self.stopped = True

    def set_playing(self, playing, position=None):
        self.set_playing_calls.append((playing, position))

    def set_page(self, page):
        self.set_page_calls.append(page)

    def counted(self, now=None):
        return True

    def monitoring_state(self, now=None):
        return "ok"

    def status(self, now=None):
        return {"monitoring": True, "state": "monitoring", "counted": True,
                "counted_watch_seconds": 120.0, "weak_mode": False,
                "absence_seconds": 0, "next_capture_in": 500, "camera_error": ""}


def _inject_monitor(controller, tmp_path, monkeypatch):
    monkeypatch.setattr("learning.watch_client.WatchClient", lambda *a, **k: FakeWatchClient())
    monkeypatch.setattr("workflows.runtime_context.load_config", lambda: FakeConfig())
    monkeypatch.setattr("workflows.runtime_context.DATA_DIR", tmp_path)
    monkeypatch.setattr(wm, "WatchMonitor", FakeMonitor)
    record = _record()
    controller._start_watch_monitor(record)
    assert "player-sess-1" in controller._watch_monitors
    tracker = wm.HomeworkFocusTracker()
    tracker.start()
    controller._homework_trackers["player-sess-1"] = tracker
    return record


def test_watch_status_carries_two_duration_rows(controller, tmp_path, monkeypatch):
    record = _inject_monitor(controller, tmp_path, monkeypatch)
    status = controller._watch_status(record)
    assert status["monitoring"] is True
    assert status["durations"]["watch_seconds"] == 120.0
    assert status["durations"]["watch_text"] == "2分0秒"
    assert "homework_text" in status["durations"]


def test_record_progress_carries_watch_status_and_pause_stops(controller, tmp_path, monkeypatch):
    record = _inject_monitor(controller, tmp_path, monkeypatch)
    monitor = controller._watch_monitors["player-sess-1"]
    with mock.patch("workflows.learning_timer.on_learning_event",
                    return_value={"ok": True, "effective_seconds": 130.0}):
        result = controller.record_progress(
            record, {"heartbeat_only": True, "event": "progress", "position_seconds": 10.0})
    assert result["watch_monitor"]["monitoring"] is True
    assert monitor.set_playing_calls[-1][0] is True
    with mock.patch("workflows.learning_timer.on_learning_event",
                    return_value={"ok": True, "effective_seconds": 130.0}):
        controller.record_progress(
            record, {"heartbeat_only": True, "event": "pause", "position_seconds": 10.0})
    assert monitor.set_playing_calls[-1][0] is False
    with mock.patch("workflows.learning_timer.on_learning_event",
                    return_value={"ok": True, "effective_seconds": 130.0}):
        controller.record_progress(
            record, {"heartbeat_only": True, "event": "close", "position_seconds": 10.0})
    assert monitor.stopped is True
    assert "player-sess-1" not in controller._watch_monitors
