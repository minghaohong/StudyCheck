"""A public client may propose an AI score but cannot declare a final grade."""

from __future__ import annotations

import json
import sqlite3
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from tests._layout import client_root


ROOT = client_root().parent
RECEIVER = ROOT / "02_后端" / "receiver"
if str(RECEIVER) not in sys.path:
    sys.path.insert(0, str(RECEIVER))

from receiver_server import (  # noqa: E402
    PUBLIC_CLIENT_KEY,
    ReceiverConfig,
    ReceiverHandler,
    ReceiverHTTPServer,
    init_db,
    require_teacher_confirmation,
)


def _payload() -> dict:
    return {
        "upload_id": "qa-public-001", "source": "local-codex-reviewer", "schema_version": "1.0",
        "batch": {"batch_id": "qa-batch", "school_name": "QA学校", "assignment_name": "QA作业",
                  "assignment_id": "QA-A1", "learning_day_key": "day05", "checked_at": "2026-10-24T12:00:00+08:00"},
        "results": [{"student_id": "QA-1", "student_name": "联测学生", "score": 99, "max_score": 100,
                     "status": "passed", "issues": [], "extra": {"submission_id": "qa-submission-001", "submission_version": 1}}],
    }


def test_quarantine_preserves_ai_proposal_without_final_approval() -> None:
    original = _payload()
    safe = require_teacher_confirmation(original)
    assert original["results"][0]["status"] == "passed"
    assert safe["results"][0]["status"] == "needs_manual_review"
    assert safe["results"][0]["score"] == 99
    assert safe["results"][0]["extra"]["ai_initial_status"] == "passed"
    assert safe["results"][0]["extra"]["teacher_confirmation_required"] is True


def test_public_client_can_submit_only_for_teacher_confirmation(tmp_path: Path) -> None:
    database = tmp_path / "review.sqlite3"
    init_db(database)
    server = ReceiverHTTPServer(("127.0.0.1", 0), ReceiverHandler)
    server.config = ReceiverConfig(host="127.0.0.1", port=0, database_path=database,
                                   api_token="private-test-token", admin_token="admin-test-token",
                                   auto_close_after_final=False, auto_close_time="00:00",
                                   auto_close_check_interval_seconds=60)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/api/review-results"
    try:
        data = json.dumps(_payload()).encode()
        bad = urllib.request.Request(url, data=data, method="POST", headers={
            "Content-Type": "application/json", "Authorization": "Bearer wrong"})
        with pytest.raises(urllib.error.HTTPError) as denied:
            urllib.request.urlopen(bad, timeout=5)
        assert denied.value.code == 401
        request = urllib.request.Request(url, data=data, method="POST", headers={
            "Content-Type": "application/json", "Authorization": "Bearer " + PUBLIC_CLIENT_KEY})
        with urllib.request.urlopen(request, timeout=5) as response:
            receipt = json.load(response)
        assert receipt["accepted_count"] == 1
        with sqlite3.connect(database) as connection:
            status, score, extra_json = connection.execute(
                "SELECT status, score, extra_json FROM review_results WHERE student_id='QA-1'"
            ).fetchone()
        assert status == "needs_manual_review"
        assert score == 99
        assert json.loads(extra_json)["ai_initial_status"] == "passed"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
