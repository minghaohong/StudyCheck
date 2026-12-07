"""P0-2 服务端计时饿死 + P1-2 视频死链与卡顿（v0.12.1 修复，2026-11-21）。

覆盖：
- 心跳循环：TimerClientError / state_provider 异常后继续循环，不退出；
- 工作流：on_learning_start 建会话后真正启用后台心跳循环，退出时停掉；
- record_progress：heartbeat_only 纯心跳不写盘，只走服务端计时；
- complete_video：required_gate = round(片长 × 0.85)，与页面 completionReady 对齐；
- stream_remote_video：403/410 时用原始链接重解析一次再重试；单次读超时掐断；
- 播放页渲染：完成按钮移出 #onlinePanel、本地 5 秒心跳、在线源错误文案、
  stall 到 3 次自动重试（node 复现，不用点重试按钮）。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
import urllib.error
from pathlib import Path

import pytest

from learning import timer_client as timer_client_mod
from learning.timer_client import HeartbeatLoop, TimerClientError
from workflows import learning_timer as learning_timer_mod


# ---------------------------------------------------------------------------
# P0-2：心跳循环
# ---------------------------------------------------------------------------
class _FlakyClient:
    """heartbeat 前 fail_times 次抛 TimerClientError，之后成功。"""

    def __init__(self, fail_times: int = 2) -> None:
        self.heartbeat_interval = 0.05
        self.session_id = "s-1"
        self.calls = 0
        self._fail_times = fail_times

    def heartbeat(self, **kwargs) -> dict:
        self.calls += 1
        if self.calls <= self._fail_times:
            raise TimerClientError("模拟服务端 500")
        return {"ok": True, "effective_seconds": 10}


def _wait_until(predicate, timeout: float = 5.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def test_heartbeat_loop_survives_timer_client_error() -> None:
    client = _FlakyClient(fail_times=2)
    loop = HeartbeatLoop(
        client,
        lambda: {"foreground": True, "playing": True, "video_key": "P001", "position_seconds": 5},
    )
    loop.start()
    try:
        assert _wait_until(lambda: client.calls >= 3), "心跳循环在 TimerClientError 后退出，没有继续"
    finally:
        loop.stop()


def test_heartbeat_loop_survives_state_provider_error() -> None:
    seen = {"n": 0}

    def bad_state() -> dict:
        seen["n"] += 1
        if seen["n"] <= 2:
            raise RuntimeError("模拟取状态失败")
        return {"foreground": True, "playing": True, "video_key": "P001", "position_seconds": 5}

    client = _FlakyClient(fail_times=0)
    loop = HeartbeatLoop(client, bad_state)
    loop.start()
    try:
        assert _wait_until(lambda: client.calls >= 1), "state_provider 异常杀死了心跳循环"
    finally:
        loop.stop()


class _FakeTimerClient:
    """workflows.learning_timer 的替身：只记循环启停，不联网。"""

    def __init__(self) -> None:
        self.heartbeat_interval = 5.0
        self.session_id = None
        self.status = "active"
        self.loops_started = 0
        self.loop = None

    def restore_session(self) -> None:
        return None

    def start_session(self, required_seconds: float, **kwargs) -> dict:
        # prof-batch2 附 B：真实 LearningTimerClient.start_session 新增
        # video_key/video_title/video_url/video_duration_seconds/learning_day_key
        # 关键字参数；测试替身须接受同一接口。
        self.session_id = "s-new"
        self.status = "active"
        return {"session_id": "s-new", "status": "active", "effective_seconds": 0, "eligible": False}

    def finish(self) -> dict:
        self.session_id = None
        return {"status": "finished"}

    def heartbeat(self, **kwargs) -> dict:
        return {"ok": True, "effective_seconds": 0}

    def run_heartbeat_loop(self, state_provider, *, on_tick=None):
        self.loops_started += 1
        loop = timer_client_mod.HeartbeatLoop(self, state_provider, on_tick=on_tick)
        loop.start()
        self.loop = loop
        return loop


def test_on_learning_start_enables_heartbeat_loop(monkeypatch) -> None:
    fake = _FakeTimerClient()
    learning_timer_mod._stop_heartbeat_loop()
    monkeypatch.setattr(learning_timer_mod, "build_client", lambda *a, **k: fake)
    monkeypatch.setattr(learning_timer_mod, "_client", None)
    result = learning_timer_mod.on_learning_start("stu-1", 100, assignment_key="A1")
    try:
        assert result["ok"] is True
        assert fake.loops_started == 1, "建会话后没有启用后台心跳循环"
        assert fake.loop is not None
        assert fake.loop._thread is not None and fake.loop._thread.is_alive()
        # 事件进来后，循环用的状态要跟着走（位置/播放态不准时宁可少算）。
        learning_timer_mod.on_learning_event(
            "stu-1", event="progress", video_key="P001", position_seconds=42, assignment_key="A1"
        )
        assert learning_timer_mod._last_event_state["position_seconds"] == 42
        assert learning_timer_mod._last_event_state["playing"] is True
        learning_timer_mod.on_learning_event(
            "stu-1", event="pause", video_key="P001", position_seconds=42, assignment_key="A1"
        )
        assert learning_timer_mod._last_event_state["playing"] is False
    finally:
        learning_timer_mod.on_learning_exit("stu-1")
    assert learning_timer_mod._heartbeat_loop is None, "退出学习后心跳循环没有停掉"


# ---------------------------------------------------------------------------
# P0-2：纯心跳不写盘 + 0.85 闸门
# ---------------------------------------------------------------------------
def _make_controller(tmp_path: Path):
    from desktop.playback_controller import PlaybackController

    return PlaybackController(
        sessions_path=tmp_path / "sessions.json",
        log_callback=lambda _: None,
        run_on_ui=lambda f, *a: f(*a),
        refresh_learning_list=lambda: None,
    )


def test_record_progress_heartbeat_only_skips_disk_write(tmp_path, monkeypatch) -> None:
    from workflows import learning_progress

    calls = {}

    def _must_not_write(*args, **kwargs):
        calls["watch"] = calls.get("watch", 0) + 1
        raise AssertionError("纯心跳不应调 record_video_watch 写盘")

    monkeypatch.setattr(learning_progress, "record_video_watch", _must_not_write)
    monkeypatch.setattr(
        learning_timer_mod,
        "on_learning_event",
        lambda *a, **k: {"ok": True, "effective_seconds": 30, "eligible": False},
    )
    controller = _make_controller(tmp_path)
    record = {
        "markdown_path": str(tmp_path / "lesson.md"),
        "video_id": "P001",
        "student_id": "stu-1",
        "assignment_key": "A1",
    }
    result = controller.record_progress(
        record, {"event": "progress", "position_seconds": 42, "heartbeat_only": True}
    )
    assert result["heartbeat_only"] is True
    assert result["authoritative_timer"]["effective_seconds"] == 30
    assert "watch" not in calls


def test_record_progress_normal_still_writes(tmp_path, monkeypatch) -> None:
    from workflows import learning_progress

    calls = {}

    def _fake_watch(*args, **kwargs):
        calls["watch"] = calls.get("watch", 0) + 1
        return {"ok": True}

    monkeypatch.setattr(learning_progress, "record_video_watch", _fake_watch)
    monkeypatch.setattr(
        learning_timer_mod,
        "on_learning_event",
        lambda *a, **k: {"ok": True, "effective_seconds": 30, "eligible": False},
    )
    controller = _make_controller(tmp_path)
    record = {
        "markdown_path": str(tmp_path / "lesson.md"),
        "video_id": "P001",
        "student_id": "stu-1",
        "assignment_key": "A1",
    }
    controller.record_progress(record, {"event": "progress", "position_seconds": 5})
    assert calls.get("watch") == 1, "普通进度上报必须照常落盘"


def test_complete_video_gate_is_85_percent_of_duration(tmp_path, monkeypatch) -> None:
    from workflows import learning_progress

    controller = _make_controller(tmp_path)
    monkeypatch.setattr(
        learning_progress, "set_video_completed", lambda *a, **k: {"ok": True}
    )
    monkeypatch.setattr(controller, "answer_window", lambda record: {"enabled": False})

    def _run(effective: int, watch_duration: int):
        monkeypatch.setattr(
            controller,
            "record_progress",
            lambda record, payload: {
                "ok": True,
                "authoritative_timer": {"effective_seconds": effective, "eligible": False},
            },
        )
        record = {
            "markdown_path": str(tmp_path / "lesson.md"),
            "video_id": "P001",
            "required_seconds": 100,
            "watch_duration_seconds": watch_duration,
        }
        return controller.complete_video(record, {"event": "complete", "position_seconds": 95})

    # 100 秒的片：85 秒必须放行（旧口径要 100 秒，255 秒看完仍被拦就是这么来的）。
    assert _run(85, 100)["ok"] is True
    # 84 秒仍拦住，报错里写明 85 秒门槛。
    with pytest.raises(ValueError, match="85"):
        _run(84, 100)
    # 片长未知时整道闸跳过，不拦人。
    assert _run(0, 0)["ok"] is True


# ---------------------------------------------------------------------------
# P1-2：403/410 刷新重试 + 单次读超时
# ---------------------------------------------------------------------------
from services import douyin_online  # noqa: E402


class _FakeResponse:
    def __init__(self, status: int = 200, body: bytes = b"", headers: dict | None = None) -> None:
        self.status = status
        self._body = body
        self.headers = headers or {}
        self._pos = 0

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            size = len(self._body) - self._pos
        chunk = self._body[self._pos : self._pos + size]
        self._pos += len(chunk)
        return chunk

    def close(self) -> None:
        pass


class _FakeHandler:
    def __init__(self) -> None:
        self.headers: dict = {}
        self.status = None
        self.sent: dict = {}
        self.body = bytearray()
        self.command = "GET"
        self.close_connection = False

    def send_response(self, status: int) -> None:
        self.status = status

    def send_header(self, key: str, value: str) -> None:
        self.sent[key] = value

    def end_headers(self) -> None:
        pass

    @property
    def wfile(self):
        return self

    def write(self, data: bytes) -> None:
        self.body += data


class _FakeOpener:
    def __init__(self, actions) -> None:
        self.actions = list(actions)
        self.requests: list[str] = []

    def open(self, request, timeout=None):
        self.requests.append(request.full_url)
        action = self.actions.pop(0)
        if isinstance(action, Exception):
            raise action
        return action


def test_stream_refresh_on_403_then_retry(monkeypatch) -> None:
    old_url = "https://cdn.example/old.mp4"
    new_url = "https://cdn.example/new.mp4"
    resp = _FakeResponse(
        status=200, body=b"0123456789",
        headers={"Content-Type": "video/mp4", "Content-Length": "10"},
    )
    opener = _FakeOpener(
        [urllib.error.HTTPError(old_url, 403, "Forbidden", {}, None), resp]
    )
    monkeypatch.setattr(douyin_online, "_DIRECT_OPENER", opener)
    monkeypatch.setattr(
        douyin_online,
        "resolve_online_stream",
        lambda url: {"ok": True, "stream_url": new_url, "source": "official_page"}
        if url == "https://www.douyin.com/video/123"
        else {"ok": False},
    )
    handler = _FakeHandler()
    douyin_online.stream_remote_video(
        handler, old_url, source_url="https://www.douyin.com/video/123"
    )
    assert handler.status == 200
    assert bytes(handler.body) == b"0123456789"
    assert opener.requests == [old_url, new_url], "403 后没有用新直链重试"


def test_stream_403_without_source_url_returns_502(monkeypatch) -> None:
    old_url = "https://cdn.example/old.mp4"
    opener = _FakeOpener([urllib.error.HTTPError(old_url, 410, "Gone", {}, None)])
    monkeypatch.setattr(douyin_online, "_DIRECT_OPENER", opener)
    handler = _FakeHandler()
    douyin_online.stream_remote_video(handler, old_url)
    assert handler.status == 502
    assert json.loads(bytes(handler.body))["ok"] is False
    assert opener.requests == [old_url], "没给原始链接时不应尝试刷新"


def test_stream_refresh_failure_returns_502(monkeypatch) -> None:
    old_url = "https://cdn.example/old.mp4"
    opener = _FakeOpener([urllib.error.HTTPError(old_url, 403, "Forbidden", {}, None)])
    monkeypatch.setattr(douyin_online, "_DIRECT_OPENER", opener)
    monkeypatch.setattr(douyin_online, "resolve_online_stream", lambda url: {"ok": False})
    handler = _FakeHandler()
    douyin_online.stream_remote_video(
        handler, old_url, source_url="https://www.douyin.com/video/123"
    )
    assert handler.status == 502
    assert opener.requests == [old_url], "重解析失败时不应拿空直链再试"


def test_stream_read_timeout_cuts_connection(monkeypatch) -> None:
    monkeypatch.setattr(douyin_online, "_READ_CHUNK_TIMEOUT_SECONDS", 0.2)

    class _SlowResponse(_FakeResponse):
        def read(self, size: int = -1) -> bytes:
            time.sleep(1.0)
            return b"x"

    resp = _SlowResponse(
        status=200, headers={"Content-Type": "video/mp4", "Content-Length": "100"}
    )
    opener = _FakeOpener([resp])
    monkeypatch.setattr(douyin_online, "_DIRECT_OPENER", opener)
    handler = _FakeHandler()
    douyin_online.stream_remote_video(handler, "https://cdn.example/slow.mp4")
    assert handler.status == 200, "响应头已发出，不应再改状态码"
    assert handler.close_connection is True, "单次读超时后没有掐断连接"


# ---------------------------------------------------------------------------
# 播放页渲染：按钮位置 / 心跳 / 错误文案 / stall 自动重试
# ---------------------------------------------------------------------------
def _rendered_page_and_script():
    from services.playback_page_service import render_player_page

    inputs = json.loads(
        (Path(__file__).parent / "js" / "fixtures" / "render_inputs.json").read_text(
            encoding="utf-8"
        )
    )
    page = render_player_page(inputs)
    match = re.search(r"<script[^>]*>(.*?)</script>", page, re.S)
    assert match, "渲染结果里没有 script"
    return page, match.group(1)


def test_complete_button_rendered_outside_online_panel() -> None:
    page, _ = _rendered_page_and_script()
    assert page.count('id="completeOnlineButton"') == 1, "完成按钮只能出现一次"
    panel_start = page.find('id="onlinePanel"')
    button = page.find('id="completeOnlineButton"')
    assert panel_start >= 0 and button >= 0
    panel_close = page.find("</div>", page.find("online-timer"))
    assert button > panel_close, "完成按钮还在 #onlinePanel 里面，本地模式看不到"


def test_local_heartbeat_and_error_copy_markers() -> None:
    _, script = _rendered_page_and_script()
    assert (
        "sendEvidence(video.paused || video.ended ? 'pause' : 'progress', false, { heartbeat_only: true })"
        in script
    ), "本地模式没有 5 秒独立纯心跳"
    assert "refreshCompleteButtonFromTimer" in script, "按钮没有接 authoritative_timer 回显"
    assert "在线视频源暂时不可用（直链失效/限速）" in script, "在线源错误还在写本地文件文案"
    assert "本地视频文件不存在" in script, "纯本地文件分支的文案不应被删掉"
    assert "stallCount >= 3" in script and "retryVideoPlayback()" in script
    assert "立即重试" in script


_STALL_AUTO_CJS = r"""
const fs = require('fs'), vm = require('vm'), assert = require('assert/strict');
const fixed = fs.readFileSync(require('path').join(__dirname, 'player.js'), 'utf8');
function harness(source) {
  let clock = 0, next = 1, timers = new Map(), events = new Map(), button, notes = [], hide = 0, loads = 0, plays = 0;
  const video = {currentTime: 16, duration: 289, paused: false, ended: false, seeking: false, readyState: 2,
    addEventListener(n, f) { if (!events.has(n)) events.set(n, new Set()); events.get(n).add(f); },
    removeEventListener(n, f) { events.get(n)?.delete(f); },
    load() { loads++; }, play() { plays++; return Promise.resolve(); }};
  const statusBox = { textContent: '', className: '' };
  const context = {video, statusBox, onlineMode: false, stallTimer: null, stallCount: 0, durationMismatchNotified: false, degradedPlayback: false,
    retryPlaybackButton: {addEventListener(n, f) { button = f; }}, markDegradedPlayback() {},
    showPlaybackHelp(...args) { notes.push(args); }, hidePlaybackHelp() { hide++; },
    setTimeout(f, ms) { const id = next++; timers.set(id, {at: clock + ms, f}); return id; }, clearTimeout(id) { timers.delete(id); }};
  vm.createContext(context);
  const a = source.indexOf('    function beginStallWatch() {');
  const newStart = source.indexOf('    let stallHelpVisible = false;');
  const end = source.indexOf('    if (openExternalButton) openExternalButton.addEventListener', a);
  vm.runInContext(source.slice(newStart >= 0 && newStart < a ? newStart : a, end), context);
  return {video, notes, events, statusBox,
    get hide() { return hide; }, get loads() { return loads; }, get plays() { return plays; },
    event(n) { for (const f of [...(events.get(n) || [])]) f(); },
    retry() { button(); },
    advance(ms) { clock += ms; for (const [id, t] of [...timers]) if (t.at <= clock) { timers.delete(id); t.f(); } }};
}
function stallOnce(h) { h.event('waiting'); h.advance(4000); }
let count = 0; const results = [];
function test(name, f) { f(); count++; results.push(name); }
test('3rd stall auto-retries without clicking', () => {
  const h = harness(fixed);
  stallOnce(h); stallOnce(h);
  assert.equal(h.loads, 0);
  stallOnce(h);
  assert.equal(h.loads, 1);
  assert.equal(h.notes.length, 3);
});
test('no second auto-retry in the same stall episode', () => {
  const h = harness(fixed);
  stallOnce(h); stallOnce(h); stallOnce(h); stallOnce(h);
  assert.equal(h.loads, 1);
});
test('recovery resets the auto-retry budget', () => {
  const h = harness(fixed);
  stallOnce(h); stallOnce(h); stallOnce(h);
  assert.equal(h.loads, 1);
  h.video.currentTime = 17; h.event('timeupdate');
  stallOnce(h); stallOnce(h); stallOnce(h);
  assert.equal(h.loads, 2);
});
console.log(JSON.stringify({passed: count, failed: 0, results}, null, 2));
"""


def test_stall_count_3_auto_retries_in_node(tmp_path) -> None:
    """node 复现：连续 3 次 stall → 自动 video.load()，不用点重试按钮。"""
    node = shutil.which("node")
    if not node:
        pytest.skip("本机没有 node，跳过 stall 自动重试复现")
    _, script = _rendered_page_and_script()
    (tmp_path / "player.js").write_text(script, encoding="utf-8")
    (tmp_path / "stall_auto.cjs").write_text(_STALL_AUTO_CJS, encoding="utf-8")
    completed = subprocess.run(
        [node, str(tmp_path / "stall_auto.cjs")],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert completed.returncode == 0, f"stall 自动重试复现失败：{(completed.stderr or completed.stdout)[-1200:]}"
    result = json.loads(completed.stdout)
    assert result["passed"] == 3, result
