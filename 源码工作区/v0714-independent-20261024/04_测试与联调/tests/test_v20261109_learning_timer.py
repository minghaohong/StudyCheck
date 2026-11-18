"""回归：服务端权威计时客户端 + 卡内声明观看门槛（2026-11-09）。

对应改动：
- `learning/timer_client.py`（新）：会话建立/恢复、心跳、结束，断网不得伪造时长；
- `desktop/playback_controller.resolve_required_seconds`：返回 `(required, duration, source)`，
  云端规则只作上限（只许往下压，不许把短片门槛抬高），避免短片继承不可能的 1200 秒门槛；
  卡内既无门槛也无片长之外的兜底为 0.85 倍片长，防止本地卡在进度门槛上永远过不去。

不联网、不依赖 Codex CLI：用本机 ThreadingHTTPServer 扮演 receiver。
"""
from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from desktop.playback_controller import resolve_required_seconds  # noqa: E402
from learning import timer_client as timer_mod  # noqa: E402


class _ServerState:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str, dict, dict]] = []
        self.effective = 0.0
        self.seq = 0
        self.status = "active"
        self.lock = threading.Lock()


@pytest.fixture()
def fake_receiver():
    state = _ServerState()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # noqa: D401 - 静音
            return

        def _send(self, payload: dict, code: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler 协议
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
            state.requests.append(("POST", self.path, payload, dict(self.headers)))
            if self.path == "/api/learning-sessions":
                state.status = "active"
                state.effective = 0.0
                self._send(
                    {
                        "session_id": "s-1",
                        "required_seconds": payload.get("required_seconds", 0),
                        "effective_seconds": 0.0,
                        "eligible": False,
                        "status": "active",
                        "last_heartbeat_seq": 0,
                    }
                )
            elif self.path.endswith("/heartbeat"):
                with state.lock:
                    state.seq = int(payload.get("heartbeat_seq") or 0)
                    if payload.get("playing") and payload.get("foreground"):
                        state.effective += 5.0
                self._send(
                    {
                        "session_id": "s-1",
                        "required_seconds": 41,
                        "effective_seconds": state.effective,
                        "eligible": state.effective >= 41,
                        "status": "active",
                        "last_heartbeat_seq": state.seq,
                    }
                )
            elif self.path.endswith("/finish"):
                state.status = "finished"
                self._send(
                    {
                        "session_id": "s-1",
                        "required_seconds": 41,
                        "effective_seconds": state.effective,
                        "eligible": state.effective >= 41,
                        "status": "finished",
                    }
                )
            else:
                self._send({"error": "not found"}, 404)

        def do_GET(self):  # noqa: N802
            state.requests.append(("GET", self.path, None, dict(self.headers)))
            self._send(
                {
                    "session_id": "s-1",
                    "required_seconds": 41,
                    "effective_seconds": state.effective,
                    "eligible": state.effective >= 41,
                    "status": state.status,
                    "last_heartbeat_seq": state.seq,
                }
            )

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", state
    finally:
        server.shutdown()
        server.server_close()


def _client(base_url: str, store: Path, *, assignment_key: str = "L001") -> timer_mod.LearningTimerClient:
    return timer_mod.LearningTimerClient(
        base_url,
        "token-abc",
        "26-DEMO-001",
        assignment_key=assignment_key,
        session_store_path=store,
        heartbeat_interval=0.01,
        timeout=5,
    )


def test_start_session_persists_and_sends_token(fake_receiver, tmp_path: Path) -> None:
    base_url, state = fake_receiver
    store = tmp_path / "timer.json"
    client = _client(base_url, store)

    view = client.start_session(41)

    assert view["session_id"] == "s-1"
    assert client.session_id == "s-1"
    assert client.required_seconds == 41
    method, path, payload, headers = state.requests[0]
    assert (method, path) == ("POST", "/api/learning-sessions")
    assert payload["student_id"] == "26-DEMO-001"
    assert payload["required_seconds"] == 41.0
    assert payload["assignment_key"] == "L001"
    assert headers.get("X-Homework-Token") == "token-abc"

    saved = json.loads(store.read_text(encoding="utf-8"))
    assert saved["session_id"] == "s-1"
    assert saved["assignment_key"] == "L001"


def test_heartbeat_counts_only_playing_and_foreground(fake_receiver, tmp_path: Path) -> None:
    base_url, state = fake_receiver
    client = _client(base_url, tmp_path / "timer.json")
    client.start_session(41)

    first = client.heartbeat(foreground=True, playing=True, position_seconds=3.0)
    second = client.heartbeat(playing=False)
    third = client.heartbeat(playing=True, foreground=False)

    assert first["effective_seconds"] == 5.0
    assert second["effective_seconds"] == 5.0
    assert third["effective_seconds"] == 5.0
    seqs = [p["heartbeat_seq"] for (method, path, p, _h) in state.requests if path.endswith("/heartbeat")]
    assert seqs == [1, 2, 3]
    flags = [(p["foreground"], p["playing"]) for (method, path, p, _h) in state.requests if path.endswith("/heartbeat")]
    assert flags == [(True, True), (True, False), (False, True)]


def test_restore_refuses_other_assignment(fake_receiver, tmp_path: Path) -> None:
    base_url, _state = fake_receiver
    store = tmp_path / "timer.json"
    store.write_text(
        json.dumps(
            {
                "session_id": "s-1",
                "student_id": "26-DEMO-001",
                "assignment_key": "L999",
                "required_seconds": 41,
            }
        ),
        encoding="utf-8",
    )
    client = _client(base_url, store, assignment_key="L001")

    assert client.restore_session() is None
    assert client.session_id is None
    assert not store.exists()


def test_restore_after_restart_uses_server_status(fake_receiver, tmp_path: Path) -> None:
    base_url, state = fake_receiver
    store = tmp_path / "timer.json"
    first = _client(base_url, store)
    first.start_session(41)
    first.heartbeat(playing=True)

    state.seq = 1
    second = _client(base_url, store)
    result = second.restore_session()

    assert result is not None
    assert second.session_id == "s-1"
    assert second.required_seconds == 41
    # 服务端已知最大 seq 必须跳过，避免心跳被当成重放
    second.heartbeat(playing=True)
    last = [p for (m, path, p, _h) in state.requests if path.endswith("/heartbeat")][-1]
    assert last["heartbeat_seq"] == 2


def test_finish_clears_session(fake_receiver, tmp_path: Path) -> None:
    base_url, state = fake_receiver
    store = tmp_path / "timer.json"
    client = _client(base_url, store)
    client.start_session(41)

    result = client.finish()

    assert result["status"] == "finished"
    assert client.session_id is None
    assert not store.exists()
    assert state.status == "finished"


def test_offline_never_fakes_time(tmp_path: Path) -> None:
    client = _client("", tmp_path / "timer.json")
    with pytest.raises(timer_mod.TimerNetworkError):
        client.start_session(41)
    assert client.effective_seconds == 0.0
    assert client.eligible is False


@pytest.mark.parametrize(
    ("item", "rule", "expected"),
    [
        # 41 秒短片不能被 1200 秒云端规则卡死（云端只能往下压，门槛也不得超过片长）
        ({"watch_required_seconds": 41, "video_duration_seconds": 41}, {"min_learning_seconds": 1200}, (41, 41, "declared")),
        # 云端比卡内宽松时保留云端
        ({"watch_required_seconds": 1800, "video_duration_seconds": 1800}, {"min_learning_seconds": 300}, (300, 1800, "declared")),
        # 卡内没声明时用云端
        ({}, {"min_learning_seconds": 600}, (600, 0, "course_floor")),
        # 没有门槛但有片长 → 0.85 倍兜底（不再直接给 0，否则本地卡在进度门槛上永远过不去）
        ({"video_duration_seconds": 90}, {}, (76, 90, "duration_ratio")),
        # 只声明 watch_required 时直接用声明门槛；片长未知记 0
        ({"watch_required_seconds": 240}, None, (240, 0, "declared")),
        # 三者皆无 → 全 0，交给下游「跳过闸门」
        ({}, None, (0, 0, "unknown")),
    ],
)
def test_resolve_required_seconds(item: dict, rule: dict | None, expected: tuple[int, int, str]) -> None:
    """0.11.4 起返回 ``(required, duration, source)``：多一个来源标记，且缺门槛时用 0.85 片长兜底。"""
    assert resolve_required_seconds(item, rule) == expected
