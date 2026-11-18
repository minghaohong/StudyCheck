"""An expired, unclaimed grant must not block a fresh teacher request."""

from pathlib import Path

from services import resubmit_gate


def test_expired_pickup_is_saved_without_becoming_active(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(resubmit_gate, "_path", lambda: tmp_path / "grants.json")
    monkeypatch.setattr(resubmit_gate, "_target", lambda record: ("a" * 64, "L001", "Day01"))
    context = {"student_name": "张三", "school_name": "示例学校", "recovery_code": "12345678"}
    record = {"video_id": "L001", "day_key": "Day01"}
    expired = {
        "request_id": "rq_old", "status": "approved", "grant_state": "expired",
        "pickup_expired": True, "needs_activation": False,
        "grant_started_at": 0, "grant_expires_at": 0, "window_seconds": 1200,
        "requested_at": "2026-11-12T12:00:00+00:00",
    }
    result = resubmit_gate._remember(record, context, {"request": expired})
    assert result["request"]["pickup_expired"] is True
    assert resubmit_gate.latest_request(record, context)["request_id"] == "rq_old"
    assert resubmit_gate.active_grant(record, context) is None


def test_expired_pickup_can_send_fresh_request(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(resubmit_gate, "_path", lambda: tmp_path / "grants.json")
    monkeypatch.setattr(resubmit_gate, "_target", lambda record: ("a" * 64, "L001", "Day01"))
    context = {"student_name": "张三", "school_name": "示例学校", "recovery_code": "12345678"}
    record = {"video_id": "L001", "day_key": "Day01", "markdown_path": str(tmp_path / "task.md")}
    resubmit_gate._remember(record, context, {"request": {
        "request_id": "rq_old", "status": "approved", "grant_state": "expired",
        "needs_activation": False, "grant_started_at": 0, "grant_expires_at": 0,
        "window_seconds": 1200, "requested_at": "2026-11-12T12:00:00+00:00",
    }})
    from workflows import cloud_profile
    from learning import progress_store
    monkeypatch.setattr(cloud_profile, "push_answer_windows", lambda *args: None)
    monkeypatch.setattr(progress_store, "load_video_homework", lambda *args: {"answers": {}})
    sent = []

    def fake_cloud(payload):
        sent.append(payload)
        return {"request": {"request_id": "rq_new", "status": "pending",
                            "requested_at": "2026-11-13T12:00:00+00:00"}}

    monkeypatch.setattr(resubmit_gate, "_request_cloud", fake_cloud)
    result = resubmit_gate.open_request(record, context, requested_minutes=50)
    assert result["request"]["request_id"] == "rq_new"
    assert sent[0]["action"] == "create"
    assert sent[0]["requested_window_seconds"] == 3000
