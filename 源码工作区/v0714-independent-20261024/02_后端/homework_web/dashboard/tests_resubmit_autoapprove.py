"""Owner policy for answer-window (补时) auto-approval, restored from 069.

2026-10-31: auto-approval is permanent, not gated by the env deadline.
2026-11-04: an unpicked (pending_pickup) grant never blocks a new request;
    only a truly ACTIVE, unexpired grant raises WINDOW_ACTIVE.
2026-11-05: no pickup step; grants are active immediately on approval.
"""

import os
import sqlite3
import tempfile
import time
from contextlib import closing
from pathlib import Path
from unittest import mock

from django.test import TestCase

from dashboard import resubmit_store

ENV_KEY = resubmit_store.AUTO_APPROVE_UNTIL_ENV


def _row(ledger, request_id):
    # Explicit close: on Windows an open handle blocks TemporaryDirectory cleanup.
    with closing(sqlite3.connect(ledger)) as conn:
        conn.row_factory = sqlite3.Row
        found = conn.execute(
            "SELECT * FROM answer_window_requests WHERE request_id=?",
            (request_id,)).fetchone()
        return dict(found)


def _insert_legacy_row(ledger, *, request_id, client_request_id, grant_state,
                       grant_started_at=0, grant_expires_at=0,
                       pickup_expires_at=0, status="approved",
                       client_api_version=2, window_seconds=1200,
                       video_id="L001", day_key="Day01"):
    """A row as written by the 070 code, for pre-upgrade data scenarios."""
    # Explicit close: on Windows an open handle blocks TemporaryDirectory cleanup.
    with closing(sqlite3.connect(ledger)) as conn:
        conn.execute("""
            INSERT INTO answer_window_requests
            (request_id, client_request_id, identity_key, student_name, school_name,
             markdown_sha256, video_id, day_key, assignment_key, window_seconds,
             reason, status, requested_at, decided_at, teacher_note, decided_by,
             window_index, grant_started_at, grant_expires_at, answer_snapshot_json,
             grant_state, grant_pickup_expires_at, client_api_version)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (request_id, client_request_id,
              resubmit_store.identity_key("张三", "示例学校"), "张三", "示例学校",
              "a" * 64, video_id, day_key, "A-1", window_seconds,
              "超过时限", status, "2026-12-06T12:00:00+00:00",
              "2026-12-06T12:00:00+00:00", "", "洪铭浩", 2,
              grant_started_at, grant_expires_at, "{}",
              grant_state, pickup_expires_at, client_api_version))
        conn.commit()


class AutoApprovePolicyTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ledger = Path(self.tmp.name) / "review.sqlite3"
        resubmit_store.init_tables(self.ledger)
        # Never let the machine environment decide: tests set the env explicitly.
        self._env = mock.patch.dict(os.environ, {}, clear=False)
        self._env.start()
        self.addCleanup(self._env.stop)
        os.environ.pop(ENV_KEY, None)

    def _create(self, client_request_id, video_id="L001", day_key="Day01",
                client_api_version=resubmit_store.CLIENT_API_LEGACY,
                window_seconds=1200):
        return resubmit_store.create_request(
            self.ledger, student_name="张三", school_name="示例学校",
            markdown_sha256="a" * 64, video_id=video_id, day_key=day_key,
            assignment_key="A-1", window_seconds=window_seconds, reason="超过时限",
            client_request_id=client_request_id,
            client_api_version=client_api_version,
        )

    def test_expired_or_missing_env_deadline_still_auto_approves(self):
        cases = [
            ("expired", "2026-10-31T00:00:00+00:00", "L001"),
            ("missing", None, "L002"),
            ("garbage", "not-a-date", "L003"),
        ]
        for label, env_value, video in cases:
            with self.subTest(env=label):
                if env_value is None:
                    os.environ.pop(ENV_KEY, None)
                else:
                    os.environ[ENV_KEY] = env_value
                before = time.time()
                out = self._create("client-env-" + label, video_id=video)
                self.assertEqual(out["status"], "approved")
                self.assertEqual(out["grant_state"], resubmit_store.GRANT_ACTIVE)
                self.assertFalse(out["needs_activation"])
                self.assertGreater(out["grant_started_at"], 0)
                self.assertGreaterEqual(out["grant_started_at"], before)
                self.assertEqual(out["grant_expires_at"],
                                 out["grant_started_at"] + 1200)
                # Kept 070 behaviour: the first grant takes window_index 2.
                self.assertEqual(out["window_index"], 2)
                row = _row(self.ledger, out["request_id"])
                self.assertEqual(row["decided_by"],
                                 resubmit_store.AUTO_APPROVER_NAME)

    def test_pending_pickup_grant_does_not_block_new_request(self):
        # Legacy row from the 070 era: approved but never picked up.
        now = time.time()
        _insert_legacy_row(
            self.ledger, request_id="rq_legacy_pending",
            client_request_id="client-legacy",
            grant_state=resubmit_store.GRANT_PENDING,
            pickup_expires_at=now + 3600,
        )
        out = self._create("client-after-pickup",
                           client_api_version=resubmit_store.CLIENT_API_PICKUP)
        self.assertEqual(out["status"], "approved")
        self.assertEqual(out["grant_state"], resubmit_store.GRANT_ACTIVE)
        self.assertFalse(out["needs_activation"])
        self.assertGreater(out["grant_started_at"], 0)

    def test_decide_request_approves_pending_v2_request_immediately(self):
        # A pending v2 row (created while auto-approval was off) must come out
        # active at once when a teacher approves it: no pickup step.
        with mock.patch.object(resubmit_store, "_auto_approve_active",
                               return_value=False):
            pending = self._create(
                "client-pending-v2",
                client_api_version=resubmit_store.CLIENT_API_PICKUP)
        self.assertEqual(pending["status"], "pending")
        out = resubmit_store.decide_request(
            self.ledger, request_id=pending["request_id"], decision="approved",
            teacher_name="洪铭浩", teacher_note="允许补做",
        )
        self.assertEqual(out["status"], "approved")
        self.assertEqual(out["grant_state"], resubmit_store.GRANT_ACTIVE)
        self.assertFalse(out["needs_activation"])
        self.assertGreater(out["grant_started_at"], 0)
        self.assertEqual(out["grant_expires_at"],
                         out["grant_started_at"] + 1200)
        row = _row(self.ledger, pending["request_id"])
        self.assertEqual(row["decided_by"], "洪铭浩")

    def test_active_unexpired_grant_still_blocks_new_request(self):
        # Guard for the kept behaviour: a truly live window still blocks.
        now = time.time()
        _insert_legacy_row(
            self.ledger, request_id="rq_legacy_active",
            client_request_id="client-legacy-active",
            grant_state=resubmit_store.GRANT_ACTIVE,
            grant_started_at=now - 60, grant_expires_at=now + 1140,
        )
        with self.assertRaises(resubmit_store.ResubmitError) as ctx:
            self._create("client-second")
        self.assertEqual(ctx.exception.code, "WINDOW_ACTIVE")
