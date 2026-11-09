"""v0.9.10 深度测试 R3 发现的两个 outbox 真实缺陷的回归测试。

缺陷 1（影子行）：`retry()` 从 submissions 表重建 submission 时丢失
`learning_day_key`（该表没有这一列），`_enqueue` 的幂等键随之改变 →
同一次提交多出一行 outbox 记录：旧行永远滞留重试循环直至死信。

缺陷 2（卡死 uploading）：`claim()` 把行标成 uploading 后若进程崩溃，
该行永远不会被再次认领——没有过期回收机制，自动补传能力静默丢失。

修复：retry() 把出队行携带的字段盖回重建对象；claim() 先回收超过
STALE_UPLOAD_SECONDS 的 uploading 行（服务端内容级去重保证重发不重复）。
"""

from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from storage import submission_outbox, submission_store  # noqa: E402
from workflows import runtime_context, submission_bus  # noqa: E402

TS = "2026-10-29 10:00:00"


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch) -> Path:
    db = tmp_path / "data" / "homework.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(runtime_context, "DB_PATH", db)
    submission_store.init_db(db, lambda: None)
    submission_outbox.init_db(db)
    return db


class _FakeSender:
    """有状态的假发送器：第 1 次模拟断网（结果不确定），第 2 次成功。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def __call__(self, submission: dict) -> dict:
        self.calls.append(dict(submission))
        if len(self.calls) == 1:
            return {"ok": False, "error": "模拟断网", "retryable": True}
        return {"ok": True, "receipt_no": "SC-20261029-TEST01",
                "receipts": [{"submission_id": submission.get("id"),
                              "receipt_no": "SC-20261029-TEST01"}]}


def _insert_submission(db: Path, submission_id: str, content_hash: str) -> None:
    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT INTO submissions (id, student_name, student_id, class_name, school_name,"
            " assignment_name, source_path, zip_path, shared_path, package_size, package_sha256,"
            " content_sha256, status, self_check_json, teacher_check_json, teacher_note,"
            " created_at, updated_at, review_upload_json_path, cloud_receipt_json, cloud_status,"
            " cloud_submitted_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (submission_id, "E2E学生", "E2E-R3", "E2E班", "E2E学校", "E2E作业",
             "", "", "", 0, "", content_hash, "self_check_passed",
             "{}", "{}", "", TS, TS, "", "", "", ""),
        )


def _submission(submission_id: str, content_hash: str) -> dict:
    return {
        "id": submission_id, "student_id": "E2E-R3", "student_name": "E2E学生",
        "class_name": "E2E班", "school_name": "E2E学校", "assignment_name": "E2E作业",
        "assignment_key": "E2E-R3", "learning_day_key": "day01",
        "content_sha256": content_hash, "self_check_json": "{}",
    }


def test_retry_reuses_the_same_outbox_row(db_path: Path, monkeypatch) -> None:
    """retry 后必须复用原 outbox 行（同一幂等键），不得产生影子行。"""
    submission_id = "abc123:E2E-R3"
    content_hash = "a" * 64
    _insert_submission(db_path, submission_id, content_hash)

    fake = _FakeSender()
    monkeypatch.setattr(submission_bus.cloud_submit, "submit_review_result", fake)

    submission_bus.deliver(_submission(submission_id, content_hash))
    rows = submission_outbox.list_items(db_path, limit=10)
    mine = [r for r in rows if r.get("submission_id") == submission_id]
    assert len(mine) == 1, f"首次失败后应只有一行，实际 {len(mine)}"
    original_key = mine[0]["idempotency_key"]
    original_id = mine[0]["id"]

    # 退避到期后（真实 UI 的「重试云端提交」按钮）
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE submission_outbox SET next_attempt_at = '' WHERE submission_id = ?",
                     (submission_id,))
    submission_bus.retry(submission_id)

    rows = submission_outbox.list_items(db_path, limit=10)
    mine = [r for r in rows if r.get("submission_id") == submission_id]
    assert len(mine) == 1, (
        f"retry 后必须复用同一行，不得留下影子行（实际 {len(mine)} 行，"
        f"键 {[r.get('idempotency_key') for r in mine]}，原键 {original_key}）"
    )
    assert mine[0]["id"] == original_id, "应当是原来那一行，而不是新行"
    assert mine[0]["state"] == submission_outbox.STATE_SENT
    assert "SC-20261029-TEST01" in str(mine[0].get("receipt_no") or "")
    assert len(fake.calls) == 2, "发送器应恰好被调用两次（失败一次 + 重试一次）"


def test_stale_uploading_row_is_requeued_and_sent(db_path: Path, monkeypatch) -> None:
    """进程崩溃留下的 uploading 行，超过阈值后必须被 claim 回收并发送。"""
    submission_id = "deadbeef:E2E-R3"
    content_hash = "b" * 64
    _insert_submission(db_path, submission_id, content_hash)

    submission_outbox.enqueue(
        db_path, submission_id=submission_id, student_id="E2E-R3",
        assignment_key="E2E-R3", learning_day_key="day01", content_sha256=content_hash,
    )
    stale = submission_outbox.list_items(db_path, limit=10)[0]
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE submission_outbox SET state = ?, updated_at = ? WHERE id = ?",
            (submission_outbox.STATE_UPLOADING,
             submission_outbox.iso(datetime.now(timezone.utc) - timedelta(minutes=31)),
             stale["id"]),
        )

    # 这个场景里发送应该一次成功（行早已入队，只是被崩溃卡在 uploading）
    monkeypatch.setattr(
        submission_bus.cloud_submit, "submit_review_result",
        lambda sub: {"ok": True, "receipt_no": "SC-20261029-TEST01",
                     "receipts": [{"submission_id": sub.get("id"),
                                   "receipt_no": "SC-20261029-TEST01"}]},
    )

    claimed = submission_outbox.claim(db_path, limit=5)
    assert any(r["id"] == stale["id"] for r in claimed), (
        "超过阈值的 uploading 行必须被回收认领，而不是永远卡死"
    )
    submission = submission_store.get_submission(db_path, submission_id)
    assert submission is not None
    for row in claimed:
        if row["id"] == stale["id"]:
            outcome = submission_bus._send_one(submission, row)
            assert outcome.get("ok") is True, outcome
            assert outcome.get("receipt_no") == "SC-20261029-TEST01"

    rows = submission_outbox.list_items(db_path, limit=10)
    mine = [r for r in rows if r.get("submission_id") == submission_id]
    assert mine and mine[0]["state"] == submission_outbox.STATE_SENT, (
        f"回收后应成功发送（实际状态 {[r.get('state') for r in mine]}）"
    )


def test_fresh_uploading_row_is_not_stolen(db_path: Path) -> None:
    """刚被认领（还在正常上传中）的行不能被回收——避免并发重复发送。"""
    submission_id = "fresh:E2E-R3"
    submission_outbox.enqueue(
        db_path, submission_id=submission_id, student_id="E2E-R3",
        assignment_key="E2E-R3", learning_day_key="day01", content_sha256="c" * 64,
    )
    claimed = submission_outbox.claim(db_path, limit=5)
    assert len(claimed) == 1 and claimed[0]["state"] == submission_outbox.STATE_UPLOADING
    again = submission_outbox.claim(db_path, limit=5)
    assert all(r["id"] != claimed[0]["id"] for r in again), (
        "上传中的行不能被第二次 claim，否则会并发重复发送"
    )
