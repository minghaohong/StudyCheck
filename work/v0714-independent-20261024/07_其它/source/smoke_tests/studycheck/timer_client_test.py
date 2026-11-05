"""桌面端 timer_client 对本地真实 receiver 的消费测试。

覆盖：start / heartbeat / finish、重启后用持久化 session_id 恢复、
离线时显示"计时暂停（离线）"且不伪造累计、eligible 以服务端为准、
以及容错（断网、会话不存在）。
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import ModuleType

import pytest

from learning.timer_client import LearningTimerClient, TimerNetworkError


STUDENT_TOKEN = "student-token"
ADMIN_TOKEN = "admin-token"


def _http(base, method, path, *, token=None, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode("utf-8"))
        except json.JSONDecodeError:
            return exc.code, {}


@pytest.fixture
def local_server(receiver_module: ModuleType, tmp_path: Path):
    db = tmp_path / "recv" / "review_results.db"
    receiver_module.init_db(db)
    config = receiver_module.ReceiverConfig(
        host="127.0.0.1", port=0, database_path=db,
        api_token=STUDENT_TOKEN, admin_token=ADMIN_TOKEN,
        auto_close_after_final=False, auto_close_time="10:00",
        auto_close_check_interval_seconds=60,
        heartbeat_gap_threshold_seconds=15.0,
        clock_skew_tolerance_seconds=120.0,
    )
    server = receiver_module.ReceiverHTTPServer(("127.0.0.1", 0), receiver_module.ReceiverHandler)
    server.config = config
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield base
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _client(base: str, tmp_path: Path, student="STD-1") -> LearningTimerClient:
    return LearningTimerClient(
        base_url=base,
        token=STUDENT_TOKEN,
        student_id=student,
        session_store_path=tmp_path / "session.json",
        heartbeat_interval=0.01,
    )


def test_restore_rejects_session_from_another_assignment(tmp_path: Path):
    store = tmp_path / "timer.json"
    store.write_text(
        json.dumps({"session_id": "old", "student_id": "STD-1", "assignment_key": "old-task"}),
        encoding="utf-8",
    )
    client = LearningTimerClient(
        base_url="http://127.0.0.1:1", token=STUDENT_TOKEN, student_id="STD-1",
        assignment_key="new-task", session_store_path=store,
    )
    assert client.restore_session() is None
    assert not store.exists()


def test_start_heartbeat_finish_against_real_server(local_server, tmp_path):
    client = _client(local_server, tmp_path)
    created = client.start_session(required_seconds=100)
    assert created["session_id"]
    assert created["eligible"] is False
    assert client.session_id

    client.heartbeat(foreground=True, playing=True, video_key="v1", position_seconds=0)
    eff_before = client.effective_seconds
    time.sleep(0.05)
    client.heartbeat(foreground=True, playing=True, video_key="v1", position_seconds=1)
    assert client.effective_seconds >= eff_before
    assert client.eligible is False  # server is source of truth

    result = client.finish()
    assert result["status"] == "finished"
    assert client.session_id is None
    assert not (tmp_path / "session.json").exists()


def test_restart_recovery_via_persisted_session_id(local_server, tmp_path):
    client = _client(local_server, tmp_path)
    client.start_session(required_seconds=100)
    sid = client.session_id
    client.heartbeat(foreground=True, playing=True)

    # simulate restart: brand-new client, same store path
    client2 = LearningTimerClient(
        base_url=local_server, token=STUDENT_TOKEN, student_id="STD-1",
        session_store_path=tmp_path / "session.json",
    )
    restored = client2.restore_session()
    assert restored is not None
    assert restored["session_id"] == sid
    assert client2.status == "active"
    # can continue heartbeating on the resumed session
    client2.heartbeat(foreground=True, playing=True)


def test_offline_does_not_fabricate_time(local_server, tmp_path):
    client = _client(local_server, tmp_path)
    client.start_session(required_seconds=100)
    good = client.heartbeat(foreground=True, playing=True)
    baseline = client.effective_seconds

    # point to a dead port -> offline
    dead = LearningTimerClient(base_url="http://127.0.0.1:1", token=STUDENT_TOKEN, student_id="STD-1")
    dead.session_id = "offline-session"
    with pytest.raises(TimerNetworkError):
        dead.heartbeat(foreground=True, playing=True)
    assert dead.online is False
    # offline client never invents effective seconds
    assert dead.effective_seconds == 0

    # original client still sees the server-side value unchanged
    assert client.online is True
    assert client.effective_seconds == baseline


def test_eligible_comes_from_server_not_client(local_server, tmp_path):
    client = _client(local_server, tmp_path)
    # required=0 -> server marks eligible immediately; client must reflect it
    created = client.start_session(required_seconds=0)
    assert created["eligible"] is True
    assert client.eligible is True


def test_faulty_session_id_is_rejected_by_server(local_server, tmp_path):
    client = _client(local_server, tmp_path)
    client.session_id = "bogus-session"
    with pytest.raises(Exception):
        client.heartbeat(foreground=True, playing=True)
