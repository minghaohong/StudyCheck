"""补时「批准待领取」状态机：批准不开始计时，学生领取才计时。

覆盖文档 §D 的 P0：旧客户端仍按原语义立即拿到窗口，新客户端拿到待领取，
激活幂等，领取期限过期后必须重新申请；不重发历史已过期窗口。
"""

from __future__ import annotations

import json
import sqlite3
import sys
import time
from pathlib import Path

import pytest

from tests._layout import client_root


CLIENT_ROOT = client_root()
WORK_ROOT = CLIENT_ROOT.parent
WEB_ROOT = WORK_ROOT / "02_后端" / "homework_web"
for root in (CLIENT_ROOT, WEB_ROOT):
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

from dashboard import resubmit_store  # noqa: E402
from services import playback_service, resubmit_gate  # noqa: E402
from storage import path_context  # noqa: E402


MD = "a" * 64


def _create(database: Path, *, api: int = 2, client_id: str = "c-1", student: str = "张三") -> dict:
    return resubmit_store.create_request(
        database, student_name=student, school_name="示例学校", markdown_sha256=MD,
        video_id="V1", day_key="Day01", assignment_key="A-1", window_seconds=1200,
        reason="超时", client_request_id=client_id, client_api_version=api,
    )


def _auto_approve_on(monkeypatch) -> None:
    monkeypatch.setenv(resubmit_store.AUTO_APPROVE_UNTIL_ENV, "2999-01-01T00:00:00Z")


def test_auto_approval_of_v2_client_does_not_start_the_clock(tmp_path: Path, monkeypatch) -> None:
    database = tmp_path / "review.sqlite3"
    resubmit_store.init_tables(database)
    _auto_approve_on(monkeypatch)

    approved = _create(database)
    assert approved["status"] == "approved"
    assert approved["grant_state"] == "pending_pickup"
    assert approved["needs_activation"] is True
    # 关键：批准那一刻不写起止时间，所以不会「学生回来时已经过期」。
    assert approved["grant_started_at"] == 0
    assert approved["grant_expires_at"] == 0
    assert approved["grant_pickup_expires_at"] > time.time()


def test_activation_starts_the_clock_once_and_stays_idempotent(tmp_path: Path, monkeypatch) -> None:
    database = tmp_path / "review.sqlite3"
    resubmit_store.init_tables(database)
    _auto_approve_on(monkeypatch)
    approved = _create(database)

    activated = resubmit_store.activate_grant(
        database, request_id=approved["request_id"], student_name="张三", school_name="示例学校",
        markdown_sha256=MD, video_id="V1", day_key="Day01",
    )
    assert activated["grant_state"] == "active"
    assert activated["needs_activation"] is False
    assert 1199 <= activated["grant_expires_at"] - activated["grant_started_at"] <= 1201

    # 重复点「开始补时」不能延长，也不能重置。
    again = resubmit_store.activate_grant(
        database, request_id=approved["request_id"], student_name="张三", school_name="示例学校",
        markdown_sha256=MD, video_id="V1", day_key="Day01",
    )
    assert again["grant_started_at"] == activated["grant_started_at"]
    assert again["grant_expires_at"] == activated["grant_expires_at"]


def test_teacher_approval_of_v2_request_also_waits_for_pickup(tmp_path: Path) -> None:
    database = tmp_path / "review.sqlite3"
    resubmit_store.init_tables(database)
    created = _create(database)  # 没有自动审批 → pending
    assert created["status"] == "pending"
    decided = resubmit_store.decide_request(
        database, request_id=created["request_id"], decision="approved", teacher_name="李老师",
    )
    assert decided["status"] == "approved"
    assert decided["grant_state"] == "pending_pickup"
    assert decided["grant_started_at"] == 0


def test_legacy_client_keeps_the_old_immediate_window(tmp_path: Path, monkeypatch) -> None:
    database = tmp_path / "review.sqlite3"
    resubmit_store.init_tables(database)
    _auto_approve_on(monkeypatch)
    legacy = _create(database, api=1, client_id="c-legacy")
    # 0.9.11 及更早的客户端不会调 activate，必须仍能拿到立即可用的窗口。
    assert legacy["grant_state"] == "active"
    assert legacy["needs_activation"] is False
    assert 1199 <= legacy["grant_expires_at"] - legacy["grant_started_at"] <= 1201


def test_pending_pickup_blocks_duplicate_requests(tmp_path: Path, monkeypatch) -> None:
    database = tmp_path / "review.sqlite3"
    resubmit_store.init_tables(database)
    _auto_approve_on(monkeypatch)
    _create(database)
    with pytest.raises(resubmit_store.ResubmitError) as excinfo:
        _create(database, client_id="c-2")
    assert excinfo.value.code == "GRANT_PENDING_PICKUP"


def test_expired_pickup_must_be_requested_again(tmp_path: Path, monkeypatch) -> None:
    database = tmp_path / "review.sqlite3"
    resubmit_store.init_tables(database)
    _auto_approve_on(monkeypatch)
    approved = _create(database)

    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE answer_window_requests SET grant_pickup_expires_at=? WHERE request_id=?",
            (time.time() - 60, approved["request_id"]),
        )
    with pytest.raises(resubmit_store.ResubmitError) as excinfo:
        resubmit_store.activate_grant(
            database, request_id=approved["request_id"], student_name="张三", school_name="示例学校",
            markdown_sha256=MD, video_id="V1", day_key="Day01",
        )
    assert excinfo.value.code == "PICKUP_EXPIRED"
    status = resubmit_store.student_status(
        database, student_name="张三", school_name="示例学校", markdown_sha256=MD,
        video_id="V1", day_key="Day01",
    )
    assert status["grant_state"] == "expired"
    # 领取过期后允许重新申请，而不是把学生永久锁死。
    fresh = _create(database, client_id="c-retry")
    assert fresh["request_id"] != approved["request_id"]


def test_history_rows_are_marked_but_never_reissued(tmp_path: Path) -> None:
    database = tmp_path / "review.sqlite3"
    resubmit_store.init_tables(database)
    past = time.time() - 7200
    with sqlite3.connect(database) as conn:
        conn.execute("""
            INSERT INTO answer_window_requests
            (request_id, client_request_id, identity_key, student_name, school_name,
             markdown_sha256, video_id, day_key, assignment_key, window_seconds,
             reason, status, requested_at, decided_at, window_index,
             grant_started_at, grant_expires_at)
            VALUES ('rq_old','c_old',?,'张三','示例学校',?,'V1','Day01','A-1',1200,
                    '旧申请','approved','2026-10-29T00:00:00+00:00','2026-10-29T00:00:00+00:00',3,?,?)
        """, (resubmit_store.identity_key("张三", "示例学校"), MD, past, past + 1200))
    # 重新初始化会补状态列，但不会给历史窗口续命。
    resubmit_store.init_tables(database)
    row = resubmit_store.student_status(
        database, student_name="张三", school_name="示例学校", markdown_sha256=MD,
        video_id="V1", day_key="Day01",
    )
    assert row["grant_state"] == "expired"
    assert row["grant_expires_at"] == pytest.approx(past + 1200)


def _client_env(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(path_context, "DATA_DIR", tmp_path)
    monkeypatch.setattr(path_context, "UI_STATE_PATH", tmp_path / "ui_state.json")
    (tmp_path / "ui_state.json").write_text(json.dumps({
        "student_name": "张三", "school_name": "示例学校", "cloud_recovery_code": "SC-1234",
    }), encoding="utf-8")


def test_client_does_not_unlock_on_pending_grant(tmp_path: Path, monkeypatch) -> None:
    _client_env(tmp_path, monkeypatch)
    md = tmp_path / "lesson.md"
    md.write_text("# 学习任务", encoding="utf-8")
    sessions = tmp_path / "playback_sessions.json"
    sessions.write_text(json.dumps({"sessions": {"s1": {
        "markdown_path": str(md), "day_key": "Day01", "video_id": "V1",
        "learning_session_started_at": time.time() - 2000,
        "learning_session_expires_at": time.time() - 800,
        "learning_session_duration_seconds": 1200,
    }}}), encoding="utf-8")
    record = {"markdown_path": str(md), "video_id": "V1", "day_key": "Day01"}
    context = resubmit_gate.current_context()

    pending = {
        "request_id": "rq_new", "status": "approved", "window_seconds": 1200,
        "window_index": 4, "grant_state": "pending_pickup", "needs_activation": True,
        "grant_started_at": 0, "grant_expires_at": 0,
        "grant_pickup_expires_at": time.time() + 3600,
    }
    resubmit_gate._remember(record, context, {"request": pending})
    gate = resubmit_gate.active_grant(record, context)
    state = playback_service.answer_window_state(sessions, md, "Day01", video_id="V1")
    # 已批准但没领取：绝不能当成已放行。
    assert gate is None
    assert state["granted"] is not True
    assert state["frozen"] is True
    assert state["needs_activation"] is True

    activated = dict(pending, grant_state="active", needs_activation=False,
                     grant_started_at=time.time() - 10, grant_expires_at=time.time() + 1190)
    resubmit_gate._remember(record, context, {"request": activated})
    assert resubmit_gate.active_grant(record, context) is not None
    after = playback_service.answer_window_state(sessions, md, "Day01", video_id="V1")
    assert after["granted"] is True
    assert after["frozen"] is False


def test_receiver_http_pickup_flow_end_to_end(tmp_path: Path, monkeypatch) -> None:
    """真实 HTTP：申请 → 老师批 → 待领取 → 学生激活 → 客户端拿到可用的窗口。"""
    import threading
    import urllib.request

    receiver_root = str(CLIENT_ROOT.parent / "02_后端" / "receiver")
    if receiver_root not in sys.path:
        sys.path.insert(0, receiver_root)
    from receiver_server import ReceiverConfig, ReceiverHandler, ReceiverHTTPServer, init_db
    from student_profile_store import bind_profile, init_profile_tables, save_snapshot

    monkeypatch.delenv(resubmit_store.AUTO_APPROVE_UNTIL_ENV, raising=False)
    database = tmp_path / "receiver.sqlite3"
    init_db(database)
    init_profile_tables(database)
    resubmit_store.init_tables(database)
    code = bind_profile(database, "张三", "示例学校")["recovery_code"]
    save_snapshot(database, "张三", "示例学校", code, {"progress": {}})

    server = ReceiverHTTPServer(("127.0.0.1", 0), ReceiverHandler)
    server.config = ReceiverConfig(
        host="127.0.0.1", port=0, database_path=database,
        api_token="test-token", admin_token="admin-token", auto_close_after_final=False,
        auto_close_time="00:00", auto_close_check_interval_seconds=60,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]

    def post(path: str, payload: dict) -> dict:
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}", data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer test-token"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read())

    base = {"student_name": "张三", "school_name": "示例学校", "recovery_code": code,
            "markdown_sha256": MD, "video_id": "V1", "day_key": "Day01"}
    try:
        post("/api/student-profile", {**base, "action": "sync-windows", "answer_windows": [
            {"markdown_sha256": MD, "video_id": "V1", "started_at": 1000, "expires_at": 2200},
        ]})
        created = post("/api/resubmit-request", {
            **base, "action": "create", "client_request_id": "cr-1", "client_api_version": 2,
        })["request"]
        assert created["status"] == "pending"

        resubmit_store.decide_request(database, request_id=created["request_id"],
                                      decision="approved", teacher_name="老师")
        approved = post("/api/resubmit-request", {**base, "action": "status"})["request"]
        assert approved["needs_activation"] is True
        assert approved["grant_started_at"] == 0

        activated = post("/api/resubmit-request", {
            **base, "action": "activate", "request_id": created["request_id"],
        })["request"]
        assert activated["grant_state"] == "active"
        assert 1199 <= activated["grant_expires_at"] - activated["grant_started_at"] <= 1201

        repeat = post("/api/resubmit-request", {
            **base, "action": "activate", "request_id": created["request_id"],
        })["request"]
        assert repeat["grant_started_at"] == activated["grant_started_at"]

        # 客户端拿到这条记录后应当能正常解锁，且不早于激活时刻。
        monkeypatch.setattr(path_context, "DATA_DIR", tmp_path)
        monkeypatch.setattr(path_context, "UI_STATE_PATH", tmp_path / "ui_state.json")
        (tmp_path / "ui_state.json").write_text(json.dumps({
            "student_name": "张三", "school_name": "示例学校", "cloud_recovery_code": code,
        }), encoding="utf-8")
        md = tmp_path / "lesson.md"
        md.write_text("# 学习任务", encoding="utf-8")
        sessions = tmp_path / "playback_sessions.json"
        sessions.write_text(json.dumps({"sessions": {"s": {
            "markdown_path": str(md), "day_key": "Day01", "video_id": "V1",
            "learning_session_started_at": 1000, "learning_session_expires_at": 2200,
            "learning_session_duration_seconds": 1200,
        }}}), encoding="utf-8")
        record = {"markdown_path": str(md), "video_id": "V1", "day_key": "Day01"}
        resubmit_gate._remember(record, resubmit_gate.current_context(), {"request": activated})
        state = playback_service.answer_window_state(sessions, md, "Day01", video_id="V1")
        assert state["granted"] is True
        assert state["frozen"] is False
        assert state["needs_activation"] is False
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
