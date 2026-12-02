# -*- coding: utf-8 -*-
"""M6(SC-05): 接收端设备令牌测试（单元 + 进程内真服务 E2E）。

任务书验收的接收端部分：
- A 的令牌提交时写 B 的姓名，入库仍归 A；
- 撤销/无效令牌下次请求 401；
- 旧共享令牌路子原样可用（过渡期并存）；
- 计时会话创建时绑定令牌身份，冒名建会话归到令牌本人名下。

跑法（在 02_后端/receiver 目录下）：
    python -m pytest test_device_auth.py -v
"""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

RECEIVER_DIR = Path(__file__).resolve().parent
WEB_DIR = RECEIVER_DIR.parent / "homework_web"
for _path in (str(RECEIVER_DIR), str(WEB_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import device_auth  # noqa: E402
import receiver_server  # noqa: E402
from receiver_server import ReceiverConfig, ReceiverHTTPServer, ReceiverHandler  # noqa: E402

SHARED_TOKEN = "test-shared-token"
IDENTITY_A = {
    "username": "student_a",
    "student_name": "张三",
    "school_name": "示例学校",
    "device_id": "dev-001",
}


def _fake_verifier(raw_token):
    if raw_token == "dev-token-A":
        return dict(IDENTITY_A)
    return None


def _payload(student_id="student_b", student_name="李四", school="示例学校"):
    return {
        "upload_id": "up-001",
        "source": "test",
        "schema_version": "1.0",
        "batch": {
            "batch_id": "batch-001",
            "assignment_name": "第 1 周作业",
            "checked_at": "2026-11-26 18:00:00",
            "school_name": school,
        },
        "results": [
            {
                "student_id": student_id,
                "student_name": student_name,
                "score": 90,
                "max_score": 100,
                "status": "passed",
            }
        ],
    }


@pytest.fixture()
def live_server(tmp_path):
    """起一个进程内真接收端：临时库 + 注入的假核验器（不碰 Django、不碰生产）。

    init 顺序照抄 receiver_server.main()（init_db / profile / 各 store），
    只是库文件全在 tmp_path 里。
    """
    review_db = tmp_path / "review_results.db"
    receiver_server.init_db(review_db)
    receiver_server.init_profile_tables(review_db)
    receiver_server.resubmit_store.init_tables(review_db)
    receiver_server.schedule_store.init_tables(review_db)
    receiver_server.plan_store.init_tables(review_db)
    receiver_server.plan_store.init_absence_tables(review_db)

    config = ReceiverConfig(
        host="127.0.0.1",
        port=0,
        database_path=review_db,
        api_token=SHARED_TOKEN,
        admin_token="test-admin-token",
        auto_close_after_final=False,
        auto_close_time="10:00",
        auto_close_check_interval_seconds=300,
        device_token_verify_url="http://127.0.0.1:9/unused",
    )
    server = ReceiverHTTPServer(("127.0.0.1", 0), ReceiverHandler)
    server.config = config
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    device_auth.DEVICE_TOKEN_VERIFIER = _fake_verifier
    device_auth.clear_device_token_cache()
    try:
        yield f"http://127.0.0.1:{port}", review_db
    finally:
        device_auth.DEVICE_TOKEN_VERIFIER = None
        device_auth.clear_device_token_cache()
        server.shutdown()
        server.server_close()


def _call(base, path, body=None, token=SHARED_TOKEN, device_token=None, method="POST"):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    request = urllib.request.Request(base + path, data=data, method=method)
    request.add_header("Content-Type", "application/json; charset=utf-8")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    if device_token:
        request.add_header("X-Device-Token", device_token)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw or "{}")
        except json.JSONDecodeError:
            return exc.code, {"raw": raw}


def _rows(review_db):
    conn = sqlite3.connect(review_db)
    try:
        return conn.execute(
            "SELECT student_id, student_name, school_name FROM review_results"
        ).fetchall()
    finally:
        conn.close()


def _counts(review_db):
    conn = sqlite3.connect(review_db)
    try:
        return dict(
            conn.execute(
                "SELECT auth_method, submissions FROM device_auth_daily_counts"
            ).fetchall()
        )
    finally:
        conn.close()


# ---- 单元：归属改写与日计数 ----

def test_apply_device_identity_rewrites_body_to_token_owner():
    payload = _payload()
    changed = device_auth.apply_device_identity(payload, IDENTITY_A)
    # batch 学校本来就是“示例学校”不改；改 student_id + student_name 两处。
    assert changed == 2
    assert payload["results"][0]["student_id"] == "student_a"
    assert payload["results"][0]["student_name"] == "张三"


def test_apply_device_identity_counts_school_change():
    payload = _payload(school="另一所学校")
    changed = device_auth.apply_device_identity(payload, IDENTITY_A)
    assert changed == 3
    assert payload["batch"]["school_name"] == "示例学校"


def test_record_auth_submissions_upserts(tmp_path):
    db = tmp_path / "counts.db"
    assert device_auth.record_auth_submissions(db, "legacy", 2) is True
    assert device_auth.record_auth_submissions(db, "legacy", 3) is True
    assert device_auth.record_auth_submissions(db, "device", 1) is True
    assert device_auth.record_auth_submissions(db, "legacy", 0) is False
    conn = sqlite3.connect(db)
    rows = dict(conn.execute("SELECT auth_method, submissions FROM device_auth_daily_counts").fetchall())
    conn.close()
    assert rows == {"legacy": 5, "device": 1}


def test_resolve_device_identity_without_header_is_legacy():
    identity, error = device_auth.resolve_device_identity({}, verifier=_fake_verifier)
    assert identity is None and error is None


def test_resolve_device_identity_bad_token_fails_closed():
    identity, error = device_auth.resolve_device_identity(
        {"X-Device-Token": "no-such-token"}, verifier=_fake_verifier
    )
    assert identity is None and error == "invalid_device_token"


# ---- E2E：真接收端 ----

def test_device_token_submission_is_attributed_to_token_owner(live_server):
    base, review_db = live_server
    status, body = _call(
        base, "/api/review-results", _payload(), device_token="dev-token-A"
    )
    assert status == 200, body
    assert body.get("accepted_count") == 1
    assert _rows(review_db) == [("student_a", "张三", "示例学校")]


def test_invalid_device_token_is_401_and_stores_nothing(live_server):
    base, review_db = live_server
    status, body = _call(
        base, "/api/review-results", _payload(), device_token="dev-token-unknown"
    )
    assert status == 401, body
    assert _rows(review_db) == []


def test_legacy_path_still_works_unchanged(live_server):
    base, review_db = live_server
    status, body = _call(base, "/api/review-results", _payload())
    assert status == 200, body
    assert _rows(review_db) == [("student_b", "李四", "示例学校")]


def test_auth_method_daily_counts(live_server):
    base, review_db = live_server
    _call(base, "/api/review-results", _payload(), device_token="dev-token-A")
    second = _payload()
    second["upload_id"] = "up-002"  # upload_id is the idempotency key
    second["batch"]["batch_id"] = "batch-002"
    # dedup key is (school, assignment, learning day, name): use another
    # learning day or the second one is a duplicate with accepted_count=0.
    second["batch"]["learning_day_key"] = "day-2"
    second["results"][0]["extra"] = {"submission_id": "sub-002"}
    _call(base, "/api/review-results", second)
    assert _counts(review_db) == {"device": 1, "legacy": 1}


def test_timer_session_creation_binds_to_token_owner(live_server):
    base, _review_db = live_server
    status, created = _call(
        base,
        "/api/learning-sessions",
        {"student_id": "李四", "required_seconds": 600, "assignment_key": "A-1"},
        device_token="dev-token-A",
    )
    assert status == 200, created
    session_id = created.get("session_id")
    assert session_id
    assert created.get("student_id") == "student_a"
    # 本人按令牌身份心跳通过；冒名用李四心跳 403（会话归属校验）。
    status, _ = _call(
        base,
        f"/api/learning-sessions/{session_id}/heartbeat",
        {
            "student_id": "student_a",
            "heartbeat_seq": 1,
            "foreground": True,
            "playing": True,
            "position_seconds": 5,
            "client_timestamp": 0,
        },
        device_token="dev-token-A",
    )
    assert status == 200, _
    status, _ = _call(
        base,
        f"/api/learning-sessions/{session_id}/heartbeat",
        {
            "student_id": "李四",
            "heartbeat_seq": 2,
            "foreground": True,
            "playing": True,
            "position_seconds": 6,
            "client_timestamp": 0,
        },
        device_token="dev-token-A",
    )
    assert status == 403, _


def _start_server_with_flag(tmp_path, **overrides):
    """起一个带指定配置的真接收端（只读开关测试用，不复用 live_server）。"""
    review_db = tmp_path / "review_results.db"
    receiver_server.init_db(review_db)
    receiver_server.init_profile_tables(review_db)
    receiver_server.resubmit_store.init_tables(review_db)
    receiver_server.schedule_store.init_tables(review_db)
    receiver_server.plan_store.init_tables(review_db)
    receiver_server.plan_store.init_absence_tables(review_db)
    kwargs = dict(
        host="127.0.0.1",
        port=0,
        database_path=review_db,
        api_token=SHARED_TOKEN,
        admin_token="test-admin-token",
        auto_close_after_final=False,
        auto_close_time="10:00",
        auto_close_check_interval_seconds=300,
        device_token_verify_url="http://127.0.0.1:9/unused",
    )
    kwargs.update(overrides)
    config = ReceiverConfig(**kwargs)
    server = ReceiverHTTPServer(("127.0.0.1", 0), ReceiverHandler)
    server.config = config
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    device_auth.DEVICE_TOKEN_VERIFIER = _fake_verifier
    device_auth.clear_device_token_cache()
    return server, f"http://127.0.0.1:{port}", review_db


def test_legacy_token_read_only_blocks_legacy_but_not_device(tmp_path):
    server, base, review_db = _start_server_with_flag(
        tmp_path, legacy_token_read_only=True
    )
    try:
        # 旧令牌提交新作业 → 403，不入库。
        status, body = _call(base, "/api/review-results", _payload())
        assert status == 403, body
        assert body.get("error_code") == "LEGACY_TOKEN_READ_ONLY"
        assert _rows(review_db) == []
        # 设备令牌提交 → 200，照常入库。
        status, body = _call(
            base, "/api/review-results", _payload(), device_token="dev-token-A"
        )
        assert status == 200, body
        assert _rows(review_db) == [("student_a", "张三", "示例学校")]
        # 旧令牌新建计时会话 → 403；设备令牌新建 → 200。
        status, _ = _call(
            base,
            "/api/learning-sessions",
            {"student_id": "李四", "required_seconds": 600, "assignment_key": "A-1"},
        )
        assert status == 403, _
        status, created = _call(
            base,
            "/api/learning-sessions",
            {"student_id": "李四", "required_seconds": 600, "assignment_key": "A-1"},
            device_token="dev-token-A",
        )
        assert status == 200, created
        assert created.get("student_id") == "student_a"
    finally:
        device_auth.DEVICE_TOKEN_VERIFIER = None
        device_auth.clear_device_token_cache()
        server.shutdown()
        server.server_close()


def test_timer_session_creation_with_bad_device_token_is_401(live_server):
    base, _review_db = live_server
    status, _ = _call(
        base,
        "/api/learning-sessions",
        {"student_id": "李四", "required_seconds": 600, "assignment_key": "A-1"},
        device_token="dev-token-unknown",
    )
    assert status == 401, _
