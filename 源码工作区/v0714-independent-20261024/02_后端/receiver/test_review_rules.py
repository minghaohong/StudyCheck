# -*- coding: utf-8 -*-
"""SC-36 review rules (task-book rule): engine + receiver wiring tests.

Only stdlib unittest + temp DBs, no production, no network.
Run in 02_后端/receiver:  python test_review_rules.py
(or: python -m pytest test_review_rules.py -q)

Fixture-note: the 10% random sample is deterministic, so the upload_ids
below were checked against review_rules.is_sampled before landing:
up-clean-1/2/4/5, up-rs-1/2/3, up-dev-1, up-low-1 draw clean; up-sample-8
draws sampled. If the sampling key or hash ever changes, re-check these.
"""
from __future__ import annotations

import contextlib
import gc
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import review_rules as rr  # noqa: E402
import receiver_server_current as rsc  # noqa: E402

try:
    import receiver_server as rsl  # noqa: E402
except Exception:  # pragma: no cover - live 模块缺 Django 时跳过镜像断言
    rsl = None


def _payload(*, upload_id, student_id="stu-1", student_name="造数据甲",
             school="示例学校", assignment="视觉学习第一期", day="day01",
             score=90, status="passed", summary="自查通过",
             issues=None, extra=None, checked_at="2026-12-06 18:00:00"):
    result = {
        "student_id": student_id,
        "student_name": student_name,
        "score": score,
        "max_score": 100,
        "status": status,
        "summary": summary,
        "issues": issues or [],
        "extra": extra or {},
    }
    return {
        "upload_id": upload_id,
        "source": "test",
        "schema_version": "1.0",
        "batch": {
            "batch_id": "batch-001",
            "assignment_name": assignment,
            "assignment_id": assignment,
            "checked_at": checked_at,
            "school_name": school,
            "learning_day_key": day,
        },
        "results": [result],
    }


def _row(db_path, sql, params=()):
    with closing(sqlite3.connect(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(sql, params).fetchone()
    return dict(row) if row is not None else None


def _extra(db_path):
    row = _row(db_path, "SELECT extra_json FROM review_results")
    return json.loads(row["extra_json"]) if row else {}


@contextlib.contextmanager
def _tempdir():
    tmp = tempfile.TemporaryDirectory()
    try:
        yield tmp.name
    finally:
        gc.collect()
        tmp.cleanup()


class EngineTests(unittest.TestCase):
    """prof-20261208 SC-36: pure rule evaluation."""

    def test_clean_submission_auto_passes(self):
        out = rr.evaluate_review(score=90, max_score=100,
                                 prior_percents=[88, 92],
                                 submission_key="k-clean")
        self.assertEqual(out["decision"], "auto_pass")
        self.assertEqual(out["reasons"], [])
        self.assertEqual(out["rule_version"], "sc36-v1")

    def test_low_score_and_boundary(self):
        low = rr.evaluate_review(score=59, max_score=100, submission_key="k-low")
        self.assertEqual(low["decision"], "manual_review")
        self.assertEqual(low["reasons"], ["low_ai_score"])
        edge = rr.evaluate_review(score=60, max_score=100, submission_key="k-low")
        self.assertEqual(edge["decision"], "auto_pass")

    def test_history_deviation_needs_two_priors(self):
        dev = rr.evaluate_review(score=65, max_score=100,
                                 prior_percents=[90, 92],
                                 submission_key="k-dev")
        self.assertEqual(dev["reasons"], ["history_deviation"])
        one = rr.evaluate_review(score=65, max_score=100,
                                 prior_percents=[90], submission_key="k-dev")
        self.assertEqual(one["decision"], "auto_pass")
        close = rr.evaluate_review(score=85, max_score=100,
                                   prior_percents=[90, 92],
                                   submission_key="k-dev")
        self.assertEqual(close["decision"], "auto_pass")

    def test_trust_is_inert_without_data(self):
        out = rr.evaluate_review(score=90, max_score=100, trust_score=None,
                                 submission_key="k-trust")
        self.assertNotIn("low_trust", out["reasons"])
        cfg = rr.ReviewRuleConfig(trust_low_threshold=50.0)
        flagged = rr.evaluate_review(score=90, max_score=100, trust_score=30,
                                     submission_key="k-trust", config=cfg)
        self.assertIn("low_trust", flagged["reasons"])

    def test_sampling_is_deterministic_and_about_ten_percent(self):
        key = "some-student|up-1"
        first = rr.is_sampled(key, sample_ratio=0.10)
        self.assertEqual(first, rr.is_sampled(key, sample_ratio=0.10))
        hits = sum(rr.is_sampled(f"k-{i}", sample_ratio=0.10)
                   for i in range(2000))
        self.assertGreaterEqual(hits, 140)
        self.assertLessEqual(hits, 260)

    def test_resubmit_cap_and_cooldown(self):
        over = rr.evaluate_review(score=90, max_score=100,
                                  submission_key="k-cap", episode_version=4)
        self.assertEqual(over["reasons"], ["resubmit_over_cap"])
        under = rr.evaluate_review(score=90, max_score=100,
                                   submission_key="k-cap", episode_version=3)
        self.assertEqual(under["decision"], "auto_pass")
        cfg = rr.ReviewRuleConfig(resubmit_cooldown_hours=1.0)
        fast = rr.evaluate_review(score=90, max_score=100, submission_key="k-cd",
                                  episode_version=2, hours_since_previous=0.3,
                                  config=cfg)
        self.assertIn("resubmit_cooldown", fast["reasons"])
        slow = rr.evaluate_review(score=90, max_score=100, submission_key="k-cd",
                                  episode_version=2, hours_since_previous=2.0,
                                  config=cfg)
        self.assertNotIn("resubmit_cooldown", slow["reasons"])
        first = rr.evaluate_review(score=90, max_score=100, submission_key="k-cd",
                                   episode_version=1, hours_since_previous=0.1,
                                   config=cfg)
        self.assertNotIn("resubmit_cooldown", first["reasons"])

    def test_prior_hold_keeps_precedence(self):
        out = rr.evaluate_review(score=100, max_score=100,
                                 submission_key="k-prior",
                                 prior_hold_reason="burst_full_marks")
        self.assertEqual(out["decision"], "manual_review")
        self.assertEqual(out["prior_hold_reason"], "burst_full_marks")


class DailySampleTests(unittest.TestCase):
    """prof-20261208 SC-36: professor daily-10 = sampling execution."""

    def test_most_suspicious_first_and_limit_ten(self):
        rows = [
            {"reason": "random_sample", "checked_at": "2026-12-06 10:00:00"},
            {"reason": "low_ai_score", "checked_at": "2026-12-06 12:00:00"},
            {"reason": "grader_fault", "checked_at": "2026-12-06 11:00:00"},
            {"reason": "low_ai_score", "checked_at": "2026-12-06 09:00:00"},
        ]
        got = rr.pick_daily_sample(rows, limit=10)
        self.assertEqual([r["reason"] for r in got],
                         ["grader_fault", "low_ai_score", "low_ai_score",
                          "random_sample"])
        self.assertEqual(got[1]["checked_at"], "2026-12-06 09:00:00")
        many = [{"reason": "random_sample", "checked_at": f"2026-12-06 {h:02d}:00:00"}
                for h in range(15)]
        self.assertEqual(len(rr.pick_daily_sample(many, limit=10)), 10)
        self.assertEqual(rr.pick_daily_sample(rows, limit=0), [])


class WiringTests(unittest.TestCase):
    """prof-20261208 SC-36: rule wired into save_payload (current receiver)."""

    def _saved_row(self, review_db):
        return _row(review_db,
                    "SELECT score, status, grade_pending_reason, extra_json "
                    "FROM review_results")

    def test_low_score_held_and_rule_recorded(self):
        with _tempdir() as d:
            review_db = Path(d) / "review_results.db"
            rsc.init_db(review_db)
            rsc.save_payload(review_db, _payload(
                upload_id="up-low-1", score=50, status="passed"))
            row = self._saved_row(review_db)
            self.assertIsNone(row["score"])
            self.assertEqual(row["status"], "needs_manual_review")
            self.assertEqual(row["grade_pending_reason"], "low_ai_score")
            rule = json.loads(row["extra_json"])["review_rule"]
            self.assertEqual(rule["version"], "sc36-v1")
            self.assertEqual(rule["decision"], "manual_review")
            self.assertEqual(rule["reasons"], ["low_ai_score"])

    def test_clean_pass_records_auto_pass_with_version(self):
        with _tempdir() as d:
            review_db = Path(d) / "review_results.db"
            rsc.init_db(review_db)
            rsc.save_payload(review_db, _payload(
                upload_id="up-clean-1", score=90, status="passed"))
            row = self._saved_row(review_db)
            self.assertEqual(row["score"], 90)
            self.assertEqual(row["status"], "passed")
            rule = json.loads(row["extra_json"])["review_rule"]
            self.assertEqual(rule["version"], "sc36-v1")
            self.assertEqual(rule["decision"], "auto_pass")
            self.assertEqual(rule["reasons"], [])

    def test_sampled_submission_held(self):
        with _tempdir() as d:
            review_db = Path(d) / "review_results.db"
            rsc.init_db(review_db)
            rsc.save_payload(review_db, _payload(
                upload_id="up-sample-8", score=90, status="passed"))
            row = self._saved_row(review_db)
            self.assertIsNone(row["score"])
            self.assertEqual(row["grade_pending_reason"], "random_sample")

    def test_history_deviation_held(self):
        with _tempdir() as d:
            review_db = Path(d) / "review_results.db"
            rsc.init_db(review_db)
            for i, up in enumerate(("up-dev-seed-1", "up-dev-seed-2")):
                # NOTE: the two seeds must be different days: same (assignment,
                # day) upserts into one review row, leaving only 1 prior.
                rsc.save_payload(review_db, _payload(
                    upload_id=up, score=90, status="passed",
                    assignment="另一门课", day=f"day0{i + 1}",
                    checked_at=f"2026-12-06 1{i}:00:00"))
            rsc.save_payload(review_db, _payload(
                upload_id="up-dev-1", score=65, status="passed",
                checked_at="2026-12-06 18:00:00"))
            rows = []
            with closing(sqlite3.connect(review_db)) as conn:
                rows = conn.execute(
                    "SELECT score, grade_pending_reason FROM review_results "
                    "ORDER BY id").fetchall()
            self.assertEqual(rows[-1][0], None)
            self.assertEqual(rows[-1][1], "history_deviation")

    def test_fourth_version_of_same_episode_held(self):
        with _tempdir() as d:
            review_db = Path(d) / "review_results.db"
            rsc.init_db(review_db)
            for i, up in enumerate(("up-clean-1", "up-clean-2",
                                    "up-clean-4", "up-clean-5")):
                rsc.save_payload(review_db, _payload(
                    upload_id=up, score=90, status="passed",
                    checked_at=f"2026-12-06 1{i + 1}:00:00"))
                row = self._saved_row(review_db)
                if i < 3:
                    self.assertEqual(row["score"], 90, f"version {i + 1}")
                else:
                    self.assertIsNone(row["score"])
                    self.assertEqual(row["grade_pending_reason"],
                                     "resubmit_over_cap")

    def test_grader_fault_keeps_reason_and_rule_is_recorded(self):
        with _tempdir() as d:
            review_db = Path(d) / "review_results.db"
            rsc.init_db(review_db)
            rsc.save_payload(review_db, _payload(
                upload_id="up-clean-2", score=0, status="error",
                summary="本机 Codex 不可用。",
                issues=[{"type": "runtime_error", "level": "error",
                         "message": "Codex CLI 返回异常。"}],
                extra={"self_check": {"passed": False,
                                      "duration_seconds": 0.0}},
            ))
            row = self._saved_row(review_db)
            self.assertEqual(row["grade_pending_reason"], "grader_fault")
            rule = json.loads(row["extra_json"])["review_rule"]
            self.assertEqual(rule["version"], "sc36-v1")
            # Not a passing submission: the rule records but does not route.
            self.assertEqual(rule["decision"], "not_applicable")
            self.assertEqual(rule["prior_hold_reason"], "grader_fault")

    def test_real_zero_failed_score_is_untouched(self):
        with _tempdir() as d:
            review_db = Path(d) / "review_results.db"
            rsc.init_db(review_db)
            rsc.save_payload(review_db, _payload(
                upload_id="up-clean-4", score=0, status="failed",
                summary="答案与题目要求不符。"))
            row = self._saved_row(review_db)
            self.assertEqual(row["score"], 0)
            self.assertEqual(row["grade_pending_reason"], "")
            rule = json.loads(row["extra_json"])["review_rule"]
            self.assertEqual(rule["decision"], "not_applicable")
            self.assertEqual(rule["reasons"], ["low_ai_score"])


class InboundRoutingTests(unittest.TestCase):
    """SC-36 inbound: HTTP payloads pass require_teacher_confirmation first."""

    def _saved(self, payload):
        with _tempdir() as d:
            db = Path(d) / "review_results.db"
            rsc.init_db(db)
            rsc.save_payload(db, rsc.require_teacher_confirmation(payload))
            return _row(db, "SELECT score, status, grade_pending_reason, "
                            "extra_json FROM review_results")

    def test_inbound_clean_pass_auto_passes(self):
        row = self._saved(_payload(upload_id="up-clean-1", score=90,
                                   status="passed"))
        self.assertEqual(row["score"], 90)
        self.assertEqual(row["status"], "passed")
        self.assertEqual(row["grade_pending_reason"], "")
        rule = json.loads(row["extra_json"])["review_rule"]
        self.assertEqual(rule["decision"], "auto_pass")
        self.assertEqual(rule["version"], "sc36-v1")

    def test_inbound_low_score_stays_manual(self):
        row = self._saved(_payload(upload_id="up-low-1", score=50,
                                   status="passed"))
        self.assertIsNone(row["score"])
        self.assertEqual(row["status"], "needs_manual_review")
        self.assertEqual(row["grade_pending_reason"], "low_ai_score")
        rule = json.loads(row["extra_json"])["review_rule"]
        self.assertEqual(rule["decision"], "manual_review")

    def test_inbound_failed_stays_manual_not_applicable(self):
        row = self._saved(_payload(upload_id="up-clean-4", score=0,
                                   status="failed",
                                   summary="answer mismatch"))
        self.assertEqual(row["score"], 0)
        self.assertEqual(row["status"], "needs_manual_review")
        rule = json.loads(row["extra_json"])["review_rule"]
        self.assertEqual(rule["decision"], "not_applicable")


if __name__ == "__main__":
    unittest.main()
