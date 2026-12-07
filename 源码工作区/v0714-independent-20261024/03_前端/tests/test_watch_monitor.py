# -*- coding: utf-8 -*-
"""摄像头监测客户端（C1 + C4）测试。

    python -m pytest tests/test_watch_monitor.py -q

全部用注入的假时钟/假摄像头/假检测器跑状态机，不依赖真摄像头；
JPEG 下采样与编码用真实 cv2（4.10，回归 venv 已装；缺 cv2 时跳过）。
"""
from __future__ import annotations

import base64
import sys
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve().parent
_FRONTEND = _HERE.parent
if str(_FRONTEND) not in sys.path:
    sys.path.insert(0, str(_FRONTEND))

from learning.watch_monitor import (  # noqa: E402
    CONSENT_TEXT,
    ConsentStore,
    HomeworkFocusTracker,
    WatchMonitor,
    durations_summary,
    format_duration,
)

try:
    import cv2  # noqa: F401
    import numpy as np
    HAS_CV2 = True
except ImportError:
    HAS_CV2 = False


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeCamera:
    """假摄像头：grab 返回固定帧；encode 返回固定 JPEG；可模拟打不开。"""

    def __init__(self, *, opens: bool = True, frames_ok: bool = True) -> None:
        self.opens = opens
        self.frames_ok = frames_ok
        self.opened = False
        self.closed = False
        self.captures = 0
        self.error = "" if opens else "摄像头打不开"

    def open(self) -> bool:
        self.opened = True
        return self.opens

    def grab_frame(self):
        if not self.frames_ok:
            return None
        self.captures += 1
        return object()

    def encode_jpeg(self, frame):
        return b"\xff\xd8\xff\xe0fake-jpeg"

    def close(self) -> None:
        self.closed = True


class FakeDetector:
    """假检测器：按预设序列返回面孔数；None 表示检测器不可用（弱模式）。"""

    def __init__(self, faces: int | None = 1) -> None:
        self.faces = faces

    def count_faces(self, frame):
        return self.faces


def _monitor(**kwargs) -> tuple[WatchMonitor, FakeClock, FakeCamera, list]:
    clock = FakeClock()
    camera = FakeCamera()
    events: list = []
    monitor = WatchMonitor(camera=camera, detector=FakeDetector(1), clock=clock,
                           capture_interval=600, capture_warning=3,
                           presence_check_interval=30, absence_grace=120,
                           on_event=events.append, **kwargs)
    return monitor, clock, camera, events


# -- 同意 ---------------------------------------------------------------

def test_consent_store_grant_revoke_roundtrip(tmp_path):
    store = ConsentStore(tmp_path / "watch_consent.json")
    assert store.granted is False
    record = store.save(True)
    assert record["granted"] is True
    assert record["text_version"] == "2026-12-07-v1"
    assert ConsentStore(tmp_path / "watch_consent.json").granted is True
    record = store.save(False)
    assert record["granted"] is False
    assert record["revoked_at"] != ""
    assert store.granted is False


def test_consent_store_corrupt_file_means_not_granted(tmp_path):
    path = tmp_path / "watch_consent.json"
    path.write_text("{not json", encoding="utf-8")
    assert ConsentStore(path).granted is False


def test_consent_text_covers_required_points():
    for needle in ("10 分钟", "暂停", "答题", "90 天", "教师", "撤回", "弱证据"):
        assert needle in CONSENT_TEXT


# -- 状态机：拍照节奏 ---------------------------------------------------

def test_monitor_captures_every_10_minutes_only_while_playing():
    monitor, clock, camera, events = _monitor()
    assert monitor.start(session_id="s1", consented=True) == "monitoring"
    clock.advance(596)
    assert monitor.tick() == []
    clock.advance(1)  # t=597：进入拍照前 3 秒警告窗口
    assert [e["type"] for e in monitor.tick()] == ["warn_capture"]
    clock.advance(3)  # t=600：拍照
    tick_events = monitor.tick()
    assert [e["type"] for e in tick_events] == ["captured"]
    assert tick_events[0]["face_present"] is True
    assert tick_events[0]["jpeg_bytes"].startswith(b"\xff\xd8")
    # 暂停后不再拍照、停累计
    counted_before = monitor.counted_watch_seconds
    monitor.set_playing(False)
    clock.advance(600)
    assert monitor.tick() == []
    assert monitor.counted_watch_seconds == counted_before
    # 恢复后继续拍（一次 tick 跨过警告窗口与拍照点时两事件同出）
    monitor.set_playing(True)
    clock.advance(600)
    assert [e["type"] for e in monitor.tick()] == ["warn_capture", "captured"]


def test_monitor_warns_3_seconds_before_capture():
    monitor, clock, camera, events = _monitor()
    monitor.start(session_id="s1", consented=True)
    clock.advance(596)
    assert monitor.tick() == []
    clock.advance(1)  # t=597：进入拍照前 3 秒警告窗口
    warned = monitor.tick()
    assert [e["type"] for e in warned] == ["warn_capture"]
    clock.advance(3)  # t=600：拍照
    assert [e["type"] for e in monitor.tick()] == ["captured"]


def test_monitor_stops_on_answer_page():
    monitor, clock, camera, events = _monitor()
    monitor.start(session_id="s1", consented=True)
    monitor.set_page("answer")  # 切到答题页
    clock.advance(600)
    assert monitor.tick() == []
    assert monitor.counted_watch_seconds == 0
    monitor.set_page("playback")
    clock.advance(600)
    assert [e["type"] for e in monitor.tick()] == ["warn_capture", "captured"]


def test_monitor_no_consent_does_not_open_camera():
    monitor, clock, camera, events = _monitor()
    assert monitor.start(session_id="s1", consented=False) == "no_consent"
    assert camera.opened is False
    assert monitor.counted() is False
    assert monitor.monitoring_state() == "no_consent"
    clock.advance(600)
    assert monitor.tick() == []


def test_monitor_no_camera_reports_unavailable_without_crash():
    clock = FakeClock()
    camera = FakeCamera(opens=False)
    events: list = []
    monitor = WatchMonitor(camera=camera, detector=FakeDetector(1), clock=clock,
                           on_event=events.append)
    assert monitor.start(session_id="s1", consented=True) == "camera_unavailable"
    assert monitor.counted() is False
    assert monitor.monitoring_state() == "camera_unavailable"
    clock.advance(600)
    assert monitor.tick() == []
    assert events[0]["type"] == "camera_unavailable"


def test_monitor_camera_frame_failure_mid_session():
    monitor, clock, camera, events = _monitor()
    monitor.start(session_id="s1", consented=True)
    camera.frames_ok = False  # 播放中摄像头突然取不到帧
    clock.advance(30)
    tick_events = monitor.tick()
    assert monitor.state == "camera_unavailable"
    assert monitor.counted() is False
    assert any(e["type"] == "camera_unavailable" for e in tick_events)


# -- 在场提醒 -----------------------------------------------------------

def test_absence_alert_after_2_minutes_without_face_and_resume():
    clock = FakeClock()
    camera = FakeCamera()
    detector = FakeDetector(1)
    events: list = []
    monitor = WatchMonitor(camera=camera, detector=detector, clock=clock,
                           capture_interval=600, presence_check_interval=30,
                           absence_grace=120, on_event=events.append)
    monitor.start(session_id="s1", consented=True)
    assert monitor.counted() is True
    detector.faces = 0  # 人离开
    clock.advance(30)
    assert monitor.tick() == []
    assert monitor.counted() is True  # 宽限期内仍计
    clock.advance(90)  # 累计无面孔 120 秒
    tick_events = monitor.tick()
    assert [e["type"] for e in tick_events] == ["absence_alert"]
    assert tick_events[0]["message"] == "请回到屏幕前"
    assert monitor.counted() is False
    assert monitor.monitoring_state() == "absent"
    counted_before = monitor.counted_watch_seconds
    clock.advance(60)
    monitor.tick()
    assert monitor.counted_watch_seconds == counted_before  # 不在时停累计
    detector.faces = 1  # 人回来
    clock.advance(30)
    tick_events = monitor.tick()
    assert [e["type"] for e in tick_events] == ["presence_restored"]
    assert monitor.counted() is True


def test_weak_mode_when_detector_unavailable():
    clock = FakeClock()
    camera = FakeCamera()
    events: list = []
    monitor = WatchMonitor(camera=camera, detector=FakeDetector(None), clock=clock,
                           on_event=events.append)
    assert monitor.start(session_id="s1", consented=True) == "monitoring"
    assert monitor.status()["weak_mode"] is True
    assert monitor.counted() is True  # 帧正常即算在场信号（弱提醒）
    clock.advance(600)
    tick_events = monitor.tick()
    assert [e["type"] for e in tick_events] == ["warn_capture", "captured"]
    assert tick_events[-1]["face_present"] is True


def test_monitor_stop_closes_camera():
    monitor, clock, camera, events = _monitor()
    monitor.start(session_id="s1", consented=True)
    monitor.stop()
    assert monitor.state == "idle"
    assert camera.closed is True
    assert monitor.monitoring_state() == "monitoring_off"


# -- 真实 cv2：下采样 + JPEG 编码 ---------------------------------------

@pytest.mark.skipif(not HAS_CV2, reason="回归环境无 cv2")
def test_opencv_camera_downscales_and_encodes_jpeg():
    from learning.watch_monitor import OpenCVCamera
    camera = OpenCVCamera()
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    frame[200:500, 400:800] = (200, 180, 160)
    jpeg = camera.encode_jpeg(frame)
    assert jpeg is not None and jpeg[:2] == b"\xff\xd8"
    decoded = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
    assert decoded.shape[1] == 640  # 下采样到 640px 宽
    assert len(jpeg) < 100 * 1024  # 单张约 50–100KB 量级


@pytest.mark.skipif(not HAS_CV2, reason="回归环境无 cv2")
def test_haar_detector_available_and_blank_frame_has_no_face():
    from learning.watch_monitor import HaarFaceDetector
    detector = HaarFaceDetector()
    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    assert detector.count_faces(frame) == 0


@pytest.mark.skipif(not HAS_CV2, reason="回归环境无 cv2")
def test_opencv_camera_reports_unavailable_without_camera():
    from learning.watch_monitor import camera_available
    assert camera_available() is False


# -- 时长显示 -----------------------------------------------------------

def test_format_duration():
    assert format_duration(45) == "45秒"
    assert format_duration(754) == "12分34秒"
    assert format_duration(7380) == "2小时3分"
    assert format_duration(0) == "0秒"


def test_durations_summary_two_rows():
    summary = durations_summary(3661, 754, required_seconds=3600)
    assert summary["watch_text"] == "1小时1分"
    assert summary["homework_text"] == "12分34秒"
    assert summary["watch_met"] is True
    assert durations_summary(10, 0, required_seconds=3600)["watch_met"] is False


def test_homework_focus_tracker_only_counts_focused_time():
    clock = FakeClock()
    tracker = HomeworkFocusTracker(clock=clock)
    tracker.start()
    clock.advance(100)
    tracker.set_focused(False)  # 失焦 50 秒
    clock.advance(50)
    tracker.set_focused(True)
    clock.advance(100)
    assert tracker.stop() == pytest.approx(200.0)
