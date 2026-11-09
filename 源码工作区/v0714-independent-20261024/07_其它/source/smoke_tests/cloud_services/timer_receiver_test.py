"""服务端权威学习计时（authoritative_timer）Receiver 接口测试。

用真实本地 HTTP（127.0.0.1，loopback 允许）验证：
建会话 / 心跳累计 / 重放幂等 / 暂停不累计 / 心跳中断不累计 /
时间跳跃倒流拒绝 / 达标 / finish / 旧客户端兼容 / 越权 403 / admin 只读 /
参数错误 400 / 404。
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

STUDENT_TOKEN = "student-token"
ADMIN_TOKEN = "admin-token"


def _request(base: str, method: str, path: str, *, token: str | None = None, payload=None):
    url = base + path
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8")
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            parsed = {}
        return exc.code, parsed


class _Server:
    def __init__(self, base, server, thread):
        self.base = base
        self.server = server
        self.thread = thread

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def _start_server(receiver_module: ModuleType, tmp_path: Path, *, gap=15.0, skew=120.0) -> _Server:
    db = tmp_path / "srv" / "review_results.db"
    receiver_module.init_db(db)
    config = receiver_module.ReceiverConfig(
        host="127.0.0.1",
        port=0,
        database_path=db,
        api_token=STUDENT_TOKEN,
        admin_token=ADMIN_TOKEN,
        auto_close_after_final=False,
        auto_close_time="10:00",
        auto_close_check_interval_seconds=60,
        heartbeat_gap_threshold_seconds=gap,
        clock_skew_tolerance_seconds=skew,
    )
    server = receiver_module.ReceiverHTTPServer(("127.0.0.1", 0), receiver_module.ReceiverHandler)
    server.config = config
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    return _Server(base, server, thread)


@pytest.fixture
def server(receiver_module: ModuleType, tmp_path: Path):
    srv = _start_server(receiver_module, tmp_path)
    try:
        yield srv
    finally:
        srv.stop()


def _new_session(server: _Server, student="A", required=100):
    status, body = _request(server.base, "POST", "/api/learning-sessions", token=STUDENT_TOKEN,
                            payload={"student_id": student, "required_seconds": required})
    assert status == 200, body
    return body


def test_create_session_returns_stable_id_and_zero_effective(server: _Server):
    body = _new_session(server)
    assert body["success"] is True
    assert body["session_id"]
    assert body["status"] == "active"
    assert body["effective_seconds"] == 0
    assert body["eligible"] is False
    assert body["required_seconds"] == 100
    assert body["server_started_at"]


def test_heartbeat_accumulates_and_replay_is_idempotent(server: _Server):
    sess = _new_session(server)
    sid = sess["session_id"]
    now = time.time()
    # hb1: session start -> 0
    s1, b1 = _request(server.base, "POST", f"/api/learning-sessions/{sid}/heartbeat",
                     token=STUDENT_TOKEN, payload={"student_id": "A", "video_key": "v1",
                                                    "position_seconds": 0, "foreground": True,
                                                    "playing": True, "client_timestamp": now,
                                                    "heartbeat_seq": 1})
    assert s1 == 200 and b1["effective_seconds"] == 0
    time.sleep(0.05)
    # hb2: active -> accumulate real small gap
    s2, b2 = _request(server.base, "POST", f"/api/learning-sessions/{sid}/heartbeat",
                     token=STUDENT_TOKEN, payload={"student_id": "A", "video_key": "v1",
                                                    "position_seconds": 1, "foreground": True,
                                                    "playing": True, "client_timestamp": time.time(),
                                                    "heartbeat_seq": 2})
    assert s2 == 200
    assert b2["effective_seconds"] > 0
    after_two = b2["effective_seconds"]
    time.sleep(0.05)
    # replay same seq=2 -> must NOT accumulate again
    s3, b3 = _request(server.base, "POST", f"/api/learning-sessions/{sid}/heartbeat",
                     token=STUDENT_TOKEN, payload={"student_id": "A", "video_key": "v1",
                                                    "position_seconds": 1, "foreground": True,
                                                    "playing": True, "client_timestamp": now,
                                                    "heartbeat_seq": 2})
    assert s3 == 200
    assert b3["effective_seconds"] == after_two  # unchanged


def test_paused_heartbeat_does_not_accumulate(server: _Server):
    sess = _new_session(server)
    sid = sess["session_id"]
    now = time.time()
    _request(server.base, "POST", f"/api/learning-sessions/{sid}/heartbeat", token=STUDENT_TOKEN,
             payload={"student_id": "A", "foreground": True, "playing": True,
                      "client_timestamp": now, "heartbeat_seq": 1})
    # pause: playing=False
    _request(server.base, "POST", f"/api/learning-sessions/{sid}/heartbeat", token=STUDENT_TOKEN,
             payload={"student_id": "A", "foreground": True, "playing": False,
                      "client_timestamp": now + 0.01, "heartbeat_seq": 2})
    # resume: prev was paused -> interval not credited
    s3, b3 = _request(server.base, "POST", f"/api/learning-sessions/{sid}/heartbeat", token=STUDENT_TOKEN,
                      payload={"student_id": "A", "foreground": True, "playing": True,
                               "client_timestamp": now + 0.02, "heartbeat_seq": 3})
    assert s3 == 200
    assert b3["effective_seconds"] == 0


def test_heartbeat_gap_interruption_not_counted(receiver_module, tmp_path):
    # small gap threshold so a short real pause trips the interruption rule
    srv = _start_server(receiver_module, tmp_path, gap=0.5)
    try:
        body = _new_session(srv)
        sid = body["session_id"]
        now = time.time()
        _request(srv.base, "POST", f"/api/learning-sessions/{sid}/heartbeat", token=STUDENT_TOKEN,
                 payload={"student_id": "A", "foreground": True, "playing": True,
                          "client_timestamp": now, "heartbeat_seq": 1})
        time.sleep(0.7)  # gap > 0.5s -> interruption
        s2, b2 = _request(srv.base, "POST", f"/api/learning-sessions/{sid}/heartbeat", token=STUDENT_TOKEN,
                          payload={"student_id": "A", "foreground": True, "playing": True,
                                   "client_timestamp": time.time(), "heartbeat_seq": 2})
        assert s2 == 200
        assert b2["effective_seconds"] == 0  # the 0.7s gap was NOT credited
        # immediate next active heartbeat -> only tiny real gap credited
        s3, b3 = _request(srv.base, "POST", f"/api/learning-sessions/{sid}/heartbeat", token=STUDENT_TOKEN,
                          payload={"student_id": "A", "foreground": True, "playing": True,
                                   "client_timestamp": time.time(), "heartbeat_seq": 3})
        assert s3 == 200
        assert 0 < b3["effective_seconds"] < 0.5
    finally:
        srv.stop()


def test_clock_skew_and_rejection_not_counted(server: _Server):
    sess = _new_session(server, required=100)
    sid = sess["session_id"]
    now = time.time()
    _request(server.base, "POST", f"/api/learning-sessions/{sid}/heartbeat", token=STUDENT_TOKEN,
             payload={"student_id": "A", "foreground": True, "playing": True,
                      "client_timestamp": now, "heartbeat_seq": 1})
    # client clock jumped far ahead (within seconds but vs server now it's 5000s off) -> rejected
    s2, b2 = _request(server.base, "POST", f"/api/learning-sessions/{sid}/heartbeat", token=STUDENT_TOKEN,
                      payload={"student_id": "A", "foreground": True, "playing": True,
                               "client_timestamp": now + 5000, "heartbeat_seq": 2})
    assert s2 == 200
    assert b2["effective_seconds"] == 0
    # client timestamp reversed (below previous) -> rejected
    s3, b3 = _request(server.base, "POST", f"/api/learning-sessions/{sid}/heartbeat", token=STUDENT_TOKEN,
                      payload={"student_id": "A", "foreground": True, "playing": True,
                               "client_timestamp": now - 1000, "heartbeat_seq": 3})
    assert s3 == 200
    assert b3["effective_seconds"] == 0


def test_eligible_true_when_required_seconds_reached(server: _Server):
    # required=0 -> server derives eligible=true immediately (authoritative)
    status, body = _request(server.base, "POST", "/api/learning-sessions", token=STUDENT_TOKEN,
                            payload={"student_id": "A", "required_seconds": 0})
    assert status == 200
    assert body["eligible"] is True
    assert body["effective_seconds"] >= 0


def test_finish_sets_status_and_locks_effective(server: _Server):
    sess = _new_session(server)
    sid = sess["session_id"]
    now = time.time()
    _request(server.base, "POST", f"/api/learning-sessions/{sid}/heartbeat", token=STUDENT_TOKEN,
             payload={"student_id": "A", "foreground": True, "playing": True,
                      "client_timestamp": now, "heartbeat_seq": 1})
    time.sleep(0.05)
    _request(server.base, "POST", f"/api/learning-sessions/{sid}/heartbeat", token=STUDENT_TOKEN,
             payload={"student_id": "A", "foreground": True, "playing": True,
                      "client_timestamp": time.time(), "heartbeat_seq": 2})
    sf, bf = _request(server.base, "POST", f"/api/learning-sessions/{sid}/finish", token=STUDENT_TOKEN,
                      payload={"student_id": "A"})
    assert sf == 200
    assert bf["status"] == "finished"
    after_finish = bf["effective_seconds"]
    # heartbeat after finish -> no further accumulation
    s4, b4 = _request(server.base, "POST", f"/api/learning-sessions/{sid}/heartbeat", token=STUDENT_TOKEN,
                      payload={"student_id": "A", "foreground": True, "playing": True,
                               "client_timestamp": time.time(), "heartbeat_seq": 99})
    assert s4 == 200
    assert b4["status"] == "finished"
    assert b4["effective_seconds"] == after_finish


def test_legacy_client_without_session_id_gets_compat_not_500(server: _Server):
    s, b = _request(server.base, "POST", "/api/learning-sessions/heartbeat", token=STUDENT_TOKEN,
                    payload={"student_id": "A"})
    assert s == 200
    assert b["compatible"] is True
    assert b["legacy_mode"] == "no_session"
    assert b["eligible_unverified"] is False
    # GET without id also degrades gracefully
    sg, bg = _request(server.base, "GET", "/api/learning-sessions", token=STUDENT_TOKEN)
    assert sg == 200 and bg["compatible"] is True


def test_student_cannot_access_others_session(server: _Server):
    sess = _new_session(server, student="A")
    sid = sess["session_id"]
    # student B heartbeats into A's session -> 403
    s, b = _request(server.base, "POST", f"/api/learning-sessions/{sid}/heartbeat", token=STUDENT_TOKEN,
                    payload={"student_id": "B", "foreground": True, "playing": True,
                             "client_timestamp": time.time(), "heartbeat_seq": 1})
    assert s == 403, b
    # student B queries A's session -> 403
    sg, bg = _request(server.base, "GET", f"/api/learning-sessions/{sid}?student_id=B", token=STUDENT_TOKEN)
    assert sg == 403, bg


def test_admin_can_read_but_not_write_session(server: _Server):
    sess = _new_session(server, student="A")
    sid = sess["session_id"]
    # admin GET (read-only) -> 200
    sg, bg = _request(server.base, "GET", f"/api/learning-sessions/{sid}", token=ADMIN_TOKEN)
    assert sg == 200, bg
    assert bg["session_id"] == sid
    # admin POST heartbeat -> 403 (admin is not the owning student)
    sp, bp = _request(server.base, "POST", f"/api/learning-sessions/{sid}/heartbeat", token=ADMIN_TOKEN,
                      payload={"student_id": "admin", "foreground": True, "playing": True,
                               "client_timestamp": time.time(), "heartbeat_seq": 1})
    assert sp == 403, bp


def test_missing_params_return_400_and_not_found_404(server: _Server):
    # create without student_id -> 400
    s, b = _request(server.base, "POST", "/api/learning-sessions", token=STUDENT_TOKEN,
                    payload={"required_seconds": 60})
    assert s == 400, b
    # non-numeric required_seconds -> 422
    s2, b2 = _request(server.base, "POST", "/api/learning-sessions", token=STUDENT_TOKEN,
                      payload={"student_id": "A", "required_seconds": "abc"})
    assert s2 == 422, b2
    # heartbeat to unknown session -> 404
    s3, b3 = _request(server.base, "POST", "/api/learning-sessions/nope/heartbeat", token=STUDENT_TOKEN,
                     payload={"student_id": "A", "heartbeat_seq": 1})
    assert s3 == 404, b3
    # heartbeat without heartbeat_seq -> 400
    sess = _new_session(server)
    s4, b4 = _request(server.base, "POST", f"/api/learning-sessions/{sess['session_id']}/heartbeat",
                     token=STUDENT_TOKEN, payload={"student_id": "A", "foreground": True, "playing": True})
    assert s4 == 400, b4
