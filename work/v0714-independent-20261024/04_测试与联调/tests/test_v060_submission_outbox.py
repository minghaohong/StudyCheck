# -*- coding: utf-8 -*-
"""v0.6.0 提交可靠性中心：发件箱状态机测试。

覆盖验收标准：
- 断网自动排队（enqueue 落库即持久）
- 相同内容不重复排队（幂等键）
- 恢复后按退避阶梯补传
- 只有写入回执编号才算 sent
- 超限进入 dead，人工可复活
"""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from tests._layout import client_root

DEBUG_DIR = client_root()
if str(DEBUG_DIR) not in sys.path:
    sys.path.insert(0, str(DEBUG_DIR))

from storage import submission_outbox as outbox  # noqa: E402


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "homework.db"
    outbox.init_db(path)
    return path


def _enqueue(db, *, sid="sub-1", content="hash-a", day="D1"):
    return outbox.enqueue(
        db,
        submission_id=sid,
        student_id="张三@示例学校",
        assignment_key="A-1",
        learning_day_key=day,
        content_sha256=content,
    )


class TestEnqueue:
    def test_first_enqueue_is_queued(self, db):
        row = _enqueue(db)
        assert row["state"] == outbox.STATE_QUEUED
        assert row["attempt_count"] == 0
        assert row["receipt_no"] == ""

    def test_same_content_does_not_create_second_row(self, db):
        _enqueue(db, sid="sub-1")
        _enqueue(db, sid="sub-2")
        items = outbox.list_items(db)
        assert len(items) == 1

    def test_different_day_is_separate_row(self, db):
        _enqueue(db, sid="sub-1", content="hash-a", day="D1")
        _enqueue(db, sid="sub-2", content="hash-b", day="D2")
        assert len(outbox.list_items(db)) == 2

    def test_sent_row_is_not_requeued(self, db):
        row = _enqueue(db)
        claimed = outbox.claim(db, 1)
        outbox.mark_sent(db, claimed[0]["id"], receipt_no="SC-20261022-ABC123")
        # 同一份内容再次提交，应直接复用回执而不是重新排队
        again = _enqueue(db, sid="sub-1")
        assert again["state"] == outbox.STATE_SENT
        assert again["receipt_no"] == "SC-20261022-ABC123"


class TestClaim:
    def test_claim_marks_uploading(self, db):
        _enqueue(db)
        claimed = outbox.claim(db, 5)
        assert len(claimed) == 1
        assert claimed[0]["state"] == outbox.STATE_UPLOADING
        # 已被领取的任务不会被第二次领取
        assert outbox.claim(db, 5) == []

    def test_claim_respects_limit(self, db):
        for index in range(3):
            _enqueue(db, sid=f"sub-{index}", content=f"hash-{index}")
        assert len(outbox.claim(db, 2)) == 2


class TestFailureBackoff:
    def test_first_failure_waits_thirty_seconds(self, db):
        row = _enqueue(db)
        claimed = outbox.claim(db, 1)
        failed = outbox.mark_failed(db, claimed[0]["id"], error="网络中断", retryable=True)
        assert failed["state"] == outbox.STATE_FAILED
        assert failed["attempt_count"] == 1

        next_at = outbox.parse_iso(failed["next_attempt_at"])
        assert next_at is not None
        remaining = (next_at - datetime.now(timezone.utc)).total_seconds()
        assert 0 < remaining <= outbox.BACKOFF_SECONDS[0] + 5

    def test_not_due_until_backoff_elapsed(self, db):
        row = _enqueue(db)
        claimed = outbox.claim(db, 1)
        outbox.mark_failed(db, claimed[0]["id"], error="超时")
        # 退避未到期，不应被领取
        assert outbox.claim(db, 5) == []

    def test_backoff_grows_with_attempts(self, db):
        _enqueue(db)
        delays = []
        for _ in range(3):
            claimed = outbox.claim(db, 1)
            if not claimed:
                # 手动把到期时间提前，模拟时间流逝
                with outbox.sqlite3.connect(db) as conn:
                    conn.execute("UPDATE submission_outbox SET next_attempt_at = ?", (outbox.iso(),))
                    conn.commit()
                claimed = outbox.claim(db, 1)
            failed = outbox.mark_failed(db, claimed[0]["id"], error="失败")
            next_at = outbox.parse_iso(failed["next_attempt_at"])
            delays.append(int((next_at - datetime.now(timezone.utc)).total_seconds()))
        assert delays[0] < delays[1] < delays[2]

    def test_non_retryable_goes_dead_immediately(self, db):
        _enqueue(db)
        claimed = outbox.claim(db, 1)
        failed = outbox.mark_failed(db, claimed[0]["id"], error="凭证无效", retryable=False)
        assert failed["state"] == outbox.STATE_DEAD
        assert failed["next_attempt_at"] == ""

    def test_max_attempts_goes_dead(self, db):
        _enqueue(db)
        outbox.init_db(db)
        with outbox.sqlite3.connect(db) as conn:
            conn.execute("UPDATE submission_outbox SET max_attempts = 1")
            conn.commit()
        claimed = outbox.claim(db, 1)
        failed = outbox.mark_failed(db, claimed[0]["id"], error="最后一次也失败")
        assert failed["state"] == outbox.STATE_DEAD


class TestSent:
    def test_mark_sent_requires_receipt_no_to_be_visible(self, db):
        _enqueue(db)
        claimed = outbox.claim(db, 1)
        sent = outbox.mark_sent(
            db, claimed[0]["id"], receipt_no="SC-20261022-7F3A1B",
            receipt={"submission_id": "sub-1", "received_at": "2026-10-22T01:00:00+00:00"},
        )
        assert sent["state"] == outbox.STATE_SENT
        assert sent["receipt_no"] == "SC-20261022-7F3A1B"
        assert sent["retryable"] is False

    def test_sent_row_is_found_by_submission_id(self, db):
        _enqueue(db, sid="sub-9")
        claimed = outbox.claim(db, 1)
        outbox.mark_sent(db, claimed[0]["id"], receipt_no="SC-20261022-ABCDEF")
        found = outbox.find_by_submission(db, "sub-9")
        assert found is not None
        assert found["receipt_no"] == "SC-20261022-ABCDEF"


class TestStatsAndRevive:
    def test_stats_counts_each_state(self, db):
        _enqueue(db, sid="sub-a", content="h-a")
        _enqueue(db, sid="sub-b", content="h-b")
        outbox.claim(db, 1)
        stats = outbox.stats(db)
        assert stats["uploading"] == 1
        assert stats["pending"] == 2

    def test_reset_dead_requeues(self, db):
        _enqueue(db)
        claimed = outbox.claim(db, 1)
        outbox.mark_failed(db, claimed[0]["id"], error="凭证无效", retryable=False)
        revived = outbox.reset_dead(db, claimed[0]["id"])
        assert revived["state"] == outbox.STATE_QUEUED
        assert revived["attempt_count"] == 0
        assert len(outbox.claim(db, 5)) == 1


class TestIdempotencyKey:
    def test_key_is_stable_for_same_inputs(self):
        first = outbox.idempotency_key(
            student_id="张三", assignment_key="A-1", learning_day_key="D1", content_sha256="h"
        )
        second = outbox.idempotency_key(
            student_id="张三", assignment_key="A-1", learning_day_key="D1", content_sha256="h"
        )
        assert first == second

    def test_key_changes_when_day_changes(self):
        base = dict(student_id="张三", assignment_key="A-1", content_sha256="h")
        assert outbox.idempotency_key(learning_day_key="D1", **base) != outbox.idempotency_key(
            learning_day_key="D2", **base
        )
