from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
import sqlite3
from pathlib import Path
from types import ModuleType


def test_local_receiver_to_reporter_flow(
    tmp_path: Path,
    receiver_module: ModuleType,
    reporter_module: ModuleType,
    review_payload: dict[str, object],
) -> None:
    database = tmp_path / "end-to-end" / "review_results.db"
    receiver_module.init_db(database)
    config = receiver_module.ReceiverConfig(
        host="127.0.0.1",
        port=0,
        database_path=database,
        api_token="synthetic-token",
        admin_token="synthetic-admin-token",
        auto_close_after_final=False,
        auto_close_time="10:00",
        auto_close_check_interval_seconds=60,
    )
    server = receiver_module.ReceiverHTTPServer(("127.0.0.1", 0), receiver_module.ReceiverHandler)
    server.config = config
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        body = json.dumps(review_payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/review-results",
            data=body,
            method="POST",
            headers={
                "Authorization": "Bearer synthetic-token",
                "Content-Type": "application/json; charset=utf-8",
            },
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            result = json.loads(response.read().decode("utf-8"))
        assert result["success"] is True
        assert result["accepted_count"] == 1

        with urllib.request.urlopen(request, timeout=5) as response:
            duplicate_result = json.loads(response.read().decode("utf-8"))
        assert duplicate_result["success"] is True
        assert duplicate_result["accepted_count"] == 0
        assert duplicate_result["duplicate_count"] == 1

        rows = reporter_module.list_pending_results(database, 50, "reminded_at")
        assert len(rows) == 1
        summary = reporter_module.build_summary_payload(rows, [])
        assert summary["total_submitted"] == 1
        assert summary["batches"][0]["assignment_name"] == "隔离冒烟作业"
        assert summary["batches"][0]["submitted_count"] == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_http_receiver_returns_clear_deadline_error_without_writing(tmp_path, receiver_module, review_payload):
    database = tmp_path / "deadline" / "review_results.db"
    policy_db = tmp_path / "deadline" / "accounts.sqlite3"
    receiver_module.init_db(database)
    with sqlite3.connect(policy_db) as connection:
        connection.execute(
            """CREATE TABLE dashboard_assignment (
                id INTEGER PRIMARY KEY, assignment_id TEXT, title TEXT, school_name TEXT,
                status TEXT, opens_at TEXT, deadline_at TEXT
            )"""
        )
        connection.execute(
            "INSERT INTO dashboard_assignment VALUES (1, 'smoke-assignment-001', '隔离冒烟作业', '测试学校', 'published', NULL, '2000-01-01T00:00:00+00:00')"
        )
    config = receiver_module.ReceiverConfig(
        host="127.0.0.1", port=0, database_path=database, api_token="token", admin_token="admin",
        auto_close_after_final=False, auto_close_time="10:00", auto_close_check_interval_seconds=60,
        teacher_feedback_db_path=policy_db,
    )
    server = receiver_module.ReceiverHTTPServer(("127.0.0.1", 0), receiver_module.ReceiverHandler)
    server.config = config
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/review-results",
            data=json.dumps(review_payload, ensure_ascii=False).encode("utf-8"), method="POST",
            headers={"Authorization": "Bearer token", "Content-Type": "application/json"},
        )
        try:
            urllib.request.urlopen(request, timeout=5)
            raise AssertionError("expired assignment unexpectedly accepted")
        except urllib.error.HTTPError as exc:
            result = json.loads(exc.read().decode("utf-8"))
            assert exc.code == 410
            assert result["error_code"] == "ASSIGNMENT_DEADLINE_PASSED"
            assert "截止" in result["message"]
        with sqlite3.connect(database) as connection:
            assert connection.execute("SELECT COUNT(*) FROM review_results").fetchone()[0] == 0
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_receiver_accepts_bounded_legacy_token_list(
    tmp_path: Path,
    receiver_module: ModuleType,
    review_payload: dict[str, object],
) -> None:
    database = tmp_path / "legacy-token" / "review_results.db"
    receiver_module.init_db(database)
    config = receiver_module.ReceiverConfig(
        host="127.0.0.1",
        port=0,
        database_path=database,
        api_token="current-token",
        admin_token="admin-token",
        auto_close_after_final=False,
        auto_close_time="10:00",
        auto_close_check_interval_seconds=60,
        api_tokens=("current-token", "legacy-release-token"),
    )
    server = receiver_module.ReceiverHTTPServer(("127.0.0.1", 0), receiver_module.ReceiverHandler)
    server.config = config
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        body = json.dumps(review_payload, ensure_ascii=False).encode("utf-8")

        legacy_request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/review-results",
            data=body,
            method="POST",
            headers={
                "Authorization": "Bearer legacy-release-token",
                "Content-Type": "application/json; charset=utf-8",
            },
        )
        with urllib.request.urlopen(legacy_request, timeout=5) as response:
            result = json.loads(response.read().decode("utf-8"))
        assert response.status == 200
        assert result["success"] is True

        bad_request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/review-results",
            data=body,
            method="POST",
            headers={
                "Authorization": "Bearer unknown-token",
                "Content-Type": "application/json; charset=utf-8",
            },
        )
        try:
            urllib.request.urlopen(bad_request, timeout=5)
            raise AssertionError("unknown token unexpectedly accepted")
        except urllib.error.HTTPError as exc:
            assert exc.code == 401
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
