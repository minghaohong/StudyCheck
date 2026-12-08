"""Teacher-approved answer-window renewal: idempotency and client gate."""

from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

from tests._layout import client_root


CLIENT_ROOT = client_root()
WORK_ROOT = CLIENT_ROOT.parent
WEB_ROOT = WORK_ROOT / "02_后端" / "homework_web"
RECEIVER_ROOT = WORK_ROOT / "02_后端" / "receiver"
for root in (CLIENT_ROOT, WEB_ROOT, RECEIVER_ROOT):
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

from dashboard import resubmit_store  # noqa: E402
from services import playback_service, resubmit_gate  # noqa: E402
from storage import path_context  # noqa: E402
from receiver_server import ReceiverConfig, ReceiverHandler, ReceiverHTTPServer, init_db  # noqa: E402
from student_profile_store import bind_profile, init_profile_tables, save_snapshot, save_answer_windows  # noqa: E402


def test_timer_only_sync_keeps_cloud_progress(tmp_path: Path) -> None:
    database = tmp_path / "review.sqlite3"
    init_profile_tables(database)
    code = bind_profile(database, "张三", "示例学校")["recovery_code"]
    save_snapshot(database, "张三", "示例学校", code, {"progress": {"courses": {"math": {"days": 3}}}})
    result = save_answer_windows(database, "张三", "示例学校", code, [{
        "markdown_sha256": "a" * 64, "video_id": "L001", "started_at": 1000, "expires_at": 2200,
    }])
    assert result["snapshot"]["progress"]["courses"]["math"]["days"] == 3
    assert result["snapshot"]["answer_windows"][0]["video_id"] == "L001"


def test_cloud_request_is_idempotent_and_grant_has_absolute_deadline(tmp_path: Path, monkeypatch) -> None:
    database = tmp_path / "review.sqlite3"
    resubmit_store.init_tables(database)
    values = dict(
        student_name="张三", school_name="示例学校", markdown_sha256="a" * 64,
        video_id="L001", day_key="Day01", assignment_key="A-1", window_seconds=1200,
        reason="超时", client_request_id="client-one",
    )
    first = resubmit_store.create_request(database, **values)
    again = resubmit_store.create_request(database, **values)
    assert first["request_id"] == again["request_id"]
    # Option A：申请当场即批，待审批列表为空；已批准列表里恰好一条。
    assert len(resubmit_store.list_requests(database)) == 0
    assert len(resubmit_store.list_requests(database, status="approved")) == 1
    approved = first
    assert approved["window_index"] == 2
    assert 1199 <= approved["grant_expires_at"] - approved["grant_started_at"] <= 1201
    assert resubmit_store.student_status(database, student_name="张三", school_name="示例学校",
                                         markdown_sha256="a" * 64, video_id="L001", day_key="Day01")["status"] == "approved"

    second = resubmit_store.create_request(
        database, student_name="李四", school_name="示例学校", markdown_sha256="b" * 64,
        video_id="L002", day_key="Day01", assignment_key="A-1", window_seconds=2400,
        reason="希望补写40分钟", client_request_id="client-two",
        answer_snapshot={"answers": {"q1": "原窗口答案"}, "attachments": {}, "saved_at": "2026-10-28"},
    )
    assert second["answer_snapshot"]["answers"]["q1"] == "原窗口答案"
    assert second["window_seconds"] == 2400
    assert resubmit_store.create_request(database, student_name="李四", school_name="示例学校",
        markdown_sha256="b" * 64, video_id="L002", day_key="Day01", assignment_key="A-1",
        window_seconds=2400, reason="再次点击", client_request_id="client-two",
        answer_snapshot={"answers": {"q1": "后来改写"}})["answer_snapshot"]["answers"]["q1"] == "原窗口答案"

    monkeypatch.setattr(path_context, "DATA_DIR", tmp_path)
    monkeypatch.setattr(path_context, "UI_STATE_PATH", tmp_path / "ui_state.json")
    (tmp_path / "ui_state.json").write_text(json.dumps({
        "student_name": "张三", "school_name": "示例学校", "cloud_recovery_code": "SC-1234",
    }), encoding="utf-8")
    md = tmp_path / "lesson.md"
    md.write_text("# 学习任务", encoding="utf-8")
    sessions = tmp_path / "playback_sessions.json"
    sessions.write_text(json.dumps({"sessions": {"original": {
        "markdown_path": str(md), "day_key": "Day01", "video_id": "L001",
        "learning_session_started_at": 1000, "learning_session_expires_at": 2200,
        "learning_session_duration_seconds": 1200,
    }}}), encoding="utf-8")
    record = {"markdown_path": str(md), "day_key": "Day01", "video_id": "L001"}
    context = {"student_name": "张三", "school_name": "示例学校", "recovery_code": "SC-1234"}
    resubmit_gate._remember(record, context, {"request": approved})
    middle = approved["grant_started_at"] + 30
    state = playback_service.answer_window_state(sessions, md, "Day01", video_id="L001", now=middle)
    assert state["enabled"] and not state["frozen"] and state["granted"]
    assert state["window_index"] == 2
    expired = playback_service.answer_window_state(sessions, md, "Day01", video_id="L001",
                                                   now=approved["grant_expires_at"] + 1)
    assert expired["frozen"] and expired["can_request_again"]


def test_rejected_request_never_grants(tmp_path: Path, monkeypatch) -> None:
    database = tmp_path / "review.sqlite3"
    resubmit_store.init_tables(database)
    # 关掉自动审批，造出待审批的申请，老师才能驳回（自动审批下申请当场即批，无待驳回状态）。
    monkeypatch.setattr(resubmit_store, "_auto_approve_active", lambda now=None: False)
    request = resubmit_store.create_request(
        database, student_name="张三", school_name="示例学校", markdown_sha256="b" * 64,
        video_id="L001", day_key="Day01", assignment_key="A-1", window_seconds=1200,
        reason="超时", client_request_id="client-reject",
    )
    rejected = resubmit_store.decide_request(database, request_id=request["request_id"], decision="rejected", teacher_name="老师", teacher_note="先补齐材料")
    assert rejected["grant_expires_at"] == 0
    assert rejected["teacher_note"] == "先补齐材料"


def test_two_videos_on_same_day_have_separate_twenty_minute_windows(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(path_context, "DATA_DIR", tmp_path)
    monkeypatch.setattr(path_context, "UI_STATE_PATH", tmp_path / "ui_state.json")
    (tmp_path / "ui_state.json").write_text("{}", encoding="utf-8")
    md = tmp_path / "lesson.md"
    md.write_text("# 两个视频\n作答时限：20分钟", encoding="utf-8")
    assert playback_service.answer_window_seconds(md) == 1200
    sessions = tmp_path / "sessions.json"
    sessions.write_text(json.dumps({"sessions": {
        "video-a": {"markdown_path": str(md), "day_key": "Day01", "video_id": "L001",
                    "learning_session_started_at": 1000, "learning_session_expires_at": 2200,
                    "learning_session_duration_seconds": 1200},
        "video-b": {"markdown_path": str(md), "day_key": "Day01", "video_id": "L002",
                    "learning_session_started_at": 2000, "learning_session_expires_at": 3200,
                    "learning_session_duration_seconds": 1200},
    }}), encoding="utf-8")
    first = playback_service.answer_window_state(sessions, md, "Day01", video_id="L001", now=2300)
    second = playback_service.answer_window_state(sessions, md, "Day01", video_id="L002", now=2300)
    assert first["frozen"] and first["expires_at"] == 2200
    assert not second["frozen"] and second["expires_at"] == 3200


def test_receiver_http_requires_identity_and_teacher_approval(tmp_path: Path) -> None:
    database = tmp_path / "receiver.sqlite3"
    init_db(database)
    init_profile_tables(database)
    resubmit_store.init_tables(database)
    bound = bind_profile(database, "张三", "示例学校")
    code = bound["recovery_code"]
    save_snapshot(database, "张三", "示例学校", code, {"progress": {"courses": {"math": {"days": 3}}}})
    server = ReceiverHTTPServer(("127.0.0.1", 0), ReceiverHandler)
    server.config = ReceiverConfig(
        host="127.0.0.1", port=0, database_path=database,
        api_token="test-token", admin_token="admin-token", auto_close_after_final=False,
        auto_close_time="00:00", auto_close_check_interval_seconds=60,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/api/resubmit-request"
    base = {"student_name": "张三", "school_name": "示例学校", "recovery_code": code,
            "markdown_sha256": "a" * 64, "video_id": "L001", "day_key": "Day01"}

    def post(payload: dict, token: str = "test-token") -> dict:
        req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
                                     method="POST")
        with urllib.request.urlopen(req, timeout=5) as response:
            return json.loads(response.read())

    try:
        profile_url = f"http://127.0.0.1:{server.server_address[1]}/api/student-profile"
        profile_request = urllib.request.Request(profile_url, data=json.dumps({
            "action": "sync-windows", "student_name": "张三", "school_name": "示例学校",
            "recovery_code": code, "answer_windows": [{
                "markdown_sha256": "a" * 64, "video_id": "L001", "started_at": 1000, "expires_at": 2200,
            }],
        }).encode(), headers={"Content-Type": "application/json", "Authorization": "Bearer test-token"}, method="POST")
        with urllib.request.urlopen(profile_request, timeout=5) as response:
            synced = json.loads(response.read())
        assert synced["snapshot"]["progress"]["courses"]["math"]["days"] == 3
        with __import__("pytest").raises(urllib.error.HTTPError) as unauthorized:
            post({**base, "action": "status"}, token="wrong")
        assert unauthorized.value.code == 401
        first = post({**base, "action": "create", "client_request_id": "client-1"})["request"]
        # Option A：HTTP 申请当场即批、立即计时，不再有待审批状态。
        assert first["status"] == "approved"
        assert first["window_index"] == 2
        assert post({**base, "action": "create", "client_request_id": "client-1"})["request"]["request_id"] == first["request_id"]
        approved = post({**base, "action": "status"})["request"]
        assert approved["status"] == "approved"
        assert approved["window_index"] == 2
        other = {**base, "video_id": "L002"}
        second_sync = urllib.request.Request(profile_url, data=json.dumps({
            "action": "sync-windows", "student_name": "张三", "school_name": "示例学校",
            "recovery_code": code, "answer_windows": [{
                "markdown_sha256": "a" * 64, "video_id": "L002", "started_at": 1000, "expires_at": 2200,
            }],
        }).encode(), headers={"Content-Type": "application/json", "Authorization": "Bearer test-token"}, method="POST")
        with urllib.request.urlopen(second_sync, timeout=5):
            pass
        new_request = post({**other, "action": "create", "client_request_id": "client-2",
                            "requested_window_seconds": 2400,
                            "answer_snapshot": {"answers": {"q1": "20分钟内答案"}, "attachments": {}}})["request"]
        assert new_request["window_seconds"] == 2400
        assert new_request["answer_snapshot"]["answers"]["q1"] == "20分钟内答案"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
