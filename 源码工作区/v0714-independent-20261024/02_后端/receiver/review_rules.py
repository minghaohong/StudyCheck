"""SC-36 review rules (task-book rule, adopted 2026-12-10).

Task-book rule (任务书 v2 SC-36 / Q16-Q17, user-approved 2026-12-10 19:04):
only submissions that are low AI score, deviate far from the student's own
history, have a low trust score, or fall in the random 10% sample enter
manual review; everything else auto-passes and records the rule version.
Same-episode resubmits get a cooldown and a cap; over the cap needs teacher
approval. The professor's daily-10 (system picks 10 suspicious per day) is
the sampling execution: see pick_daily_sample().

Operating characteristics (defaults are defaults, not teacher-agreed values;
task-book step 2 leaves the numbers to be agreed with teachers):
- low AI score: score_percent < 60. 60 is the pass mark already used across
  the codebase (reports.py LOW_SCORE_LINE / pass rate >= 60).
- history deviation: |current - student's prior mean| > 20 points, needs >= 2
  prior scored submissions. 20 borrows the existing score-gap line
  (reports.py DEVIATION_LINE = 20.0); it is an analogy, not a measured
  threshold.
- trust: SC-32 (trust score) is not built, so there is no trust data source.
  The criterion exists but is inert: trust_score None -> no signal. Never
  invent a trust score.
- random sample: 10% by default, deterministic sha256 draw on the submission
  key, so re-runs agree and tests are stable. Ratio is configurable.
- resubmit cap: 3 versions of the same episode (same student + assignment +
  day); the 4th needs teacher approval. No cooldown by default: the existing
  resubmit test shows an 18-minute redo is legitimate (冯雅诗式 94 -> 90),
  so any cooldown default would contradict it; the cooldown mechanism exists
  and is tested with explicit config, and its value needs teacher agreement.
  The cap default (3) is pending teacher confirmation too.
- scope: the rule only evaluates submissions that claim to pass
  (status "passed"). Already-failed / error / held submissions are decided
  by the grader or an earlier hold; the rule never rewrites those outcomes
  (a real 0 with status "failed" stays 0).
- grader fault / I04 holds keep precedence: the rule never overwrites an
  existing hold reason, it only records its own evaluation alongside.

The engine is pure except for the two conn helpers (read-only queries).
It never writes to any database and never rejects a submission: its only
effect is routing a submission to manual review (score NULL +
needs_manual_review + grade_pending_reason) via the caller, and recording
{"version", "decision", "reasons", "sampled"} for traceability
(task-book acceptance 2: every auto-passed submission must be traceable to
its rule version).
"""
from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

RULE_VERSION = "sc36-v1"

# First reason wins for grade_pending_reason (evaluation order = task-book
# order, resubmit checks between trust and sampling).
REASON_ORDER = (
    "low_ai_score",
    "history_deviation",
    "low_trust",
    "resubmit_over_cap",
    "resubmit_cooldown",
    "random_sample",
)

# Lower = more suspicious, for the daily-10 picker.
REASON_SEVERITY = {
    "grader_fault": 0,
    "burst_full_marks": 1,
    "zero_watch_scored": 1,
    "short_answer_full_mark": 1,
    "low_ai_score": 2,
    "history_deviation": 2,
    "low_trust": 2,
    "resubmit_over_cap": 2,
    "resubmit_cooldown": 3,
    "random_sample": 4,
}


@dataclass(frozen=True)
class ReviewRuleConfig:
    """Thresholds for the SC-36 rule. All configurable; see module docstring."""

    low_score_percent: float = 60.0
    deviation_points: float = 20.0
    min_prior_scores: int = 2
    sample_ratio: float = 0.10
    resubmit_cap: int = 3
    resubmit_cooldown_hours: float | None = None
    trust_low_threshold: float | None = None


DEFAULT_CONFIG = ReviewRuleConfig()


def score_percent(score: Any, max_score: Any) -> float | None:
    """score/max_score as a 0-100 percent; None when there is no usable score."""
    try:
        s = float(score) if score is not None else None
        m = float(max_score) if max_score is not None else None
    except (TypeError, ValueError):
        return None
    if s is None or m is None or m <= 0:
        return None
    return 100.0 * s / m


def is_sampled(submission_key: str, *, sample_ratio: float,
               rule_version: str = RULE_VERSION) -> bool:
    """Deterministic 10%-style draw: sha256(version|key), first 8 hex digits."""
    if sample_ratio <= 0:
        return False
    if sample_ratio >= 1:
        return True
    digest = hashlib.sha256(
        f"{rule_version}|{submission_key}".encode("utf-8")).hexdigest()
    return int(digest[:8], 16) / 0xFFFFFFFF < float(sample_ratio)


def evaluate_review(
    *,
    score: Any = None,
    max_score: Any = None,
    prior_percents: Any = (),
    trust_score: Any = None,
    submission_key: str = "",
    episode_version: int = 1,
    hours_since_previous: float | None = None,
    prior_hold_reason: str = "",
    config: ReviewRuleConfig = DEFAULT_CONFIG,
) -> dict[str, Any]:
    """Decide auto_pass vs manual_review for one submission.

    Pure function. `prior_hold_reason` is a hold already decided upstream
    (grader fault / I04 anti-brush); it is kept and never overwritten.
    Returns decision, reasons (SC-36 reasons in evaluation order), the
    sampled flag, and the inputs behind the decision for audit.
    """
    pct = score_percent(score, max_score)
    reasons: list[str] = []
    priors = [float(p) for p in (prior_percents or [])]
    prior_mean = sum(priors) / len(priors) if priors else None
    if pct is not None and pct < float(config.low_score_percent):
        reasons.append("low_ai_score")
    if (
        pct is not None
        and prior_mean is not None
        and len(priors) >= int(config.min_prior_scores)
        and abs(pct - prior_mean) > float(config.deviation_points)
    ):
        reasons.append("history_deviation")
    if (
        trust_score is not None
        and config.trust_low_threshold is not None
        and float(trust_score) < float(config.trust_low_threshold)
    ):
        reasons.append("low_trust")
    cap = config.resubmit_cap
    if cap is not None and int(cap) > 0 and int(episode_version) > int(cap):
        reasons.append("resubmit_over_cap")
    cooldown = config.resubmit_cooldown_hours
    if (
        cooldown is not None
        and float(cooldown) > 0
        and int(episode_version) > 1
        and hours_since_previous is not None
        and 0 <= float(hours_since_previous) < float(cooldown)
    ):
        reasons.append("resubmit_cooldown")
    sampled = bool(submission_key) and is_sampled(
        submission_key, sample_ratio=float(config.sample_ratio))
    if sampled:
        reasons.append("random_sample")
    ordered = [r for r in REASON_ORDER if r in reasons]
    decision = "manual_review" if (prior_hold_reason or ordered) else "auto_pass"
    return {
        "decision": decision,
        "reasons": ordered,
        "prior_hold_reason": str(prior_hold_reason or ""),
        "sampled": sampled,
        "rule_version": RULE_VERSION,
        "details": {
            "score_percent": pct,
            "prior_mean": prior_mean,
            "prior_count": len(priors),
            "episode_version": int(episode_version),
            "hours_since_previous": hours_since_previous,
            "trust_score": trust_score,
        },
    }


def pick_daily_sample(candidates: Any, *, limit: int = 10) -> list[dict[str, Any]]:
    """Daily-10 sampling execution: the 10 most suspicious pending reviews.

    Input: rows with at least a hold reason ("reason" or
    "grade_pending_reason") and optionally "checked_at". Output: the top
    `limit`, most severe first, oldest first within the same severity
    (clear the backlog in order). Pure; inputs are not mutated.
    """
    rows = list(candidates or [])
    if limit <= 0:
        return []

    def _key(row: dict[str, Any]) -> tuple[int, str]:
        reason = str(row.get("reason") or row.get("grade_pending_reason") or "")
        severity = REASON_SEVERITY.get(reason, 9)
        stamp = str(row.get("checked_at") or row.get("created_at") or "")
        return (severity, stamp)

    return sorted(rows, key=_key)[: int(limit)]


def _parse_ts(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def prior_score_percents(
    conn: sqlite3.Connection,
    *,
    student_id: str,
    school_name: str,
    exclude_assignment_key: str,
    exclude_day_key: str,
) -> list[float]:
    """Student's prior scored percents, excluding the row being written.

    Read-only. Missing table / query failure -> [] (no signal, never blocks).
    """
    try:
        rows = conn.execute(
            "SELECT score, max_score FROM review_results "
            "WHERE student_id = ? AND school_name = ? "
            "AND score IS NOT NULL AND max_score IS NOT NULL AND max_score > 0 "
            "AND NOT (assignment_key = ? AND learning_day_key = ?)",
            (str(student_id), str(school_name),
             str(exclude_assignment_key), str(exclude_day_key)),
        ).fetchall()
    except sqlite3.Error:
        return []
    out: list[float] = []
    for score, max_score in rows:
        pct = score_percent(score, max_score)
        if pct is not None:
            out.append(pct)
    return out


def episode_resubmit_state(
    conn: sqlite3.Connection,
    *,
    school_name: str,
    assignment_key: str,
    student_id: str,
    learning_day_key: str,
    now_text: str = "",
) -> dict[str, Any]:
    """Resubmit state for this episode: next version number + hours since the
    previous version. Read-only; on any failure returns version 1 / None.
    """
    try:
        count = conn.execute(
            "SELECT COUNT(*) FROM submissions "
            "WHERE school_name = ? AND assignment_key = ? AND student_id = ? "
            "AND learning_day_key = ?",
            (str(school_name), str(assignment_key), str(student_id),
             str(learning_day_key)),
        ).fetchone()
        prev = conn.execute(
            "SELECT created_at FROM submissions "
            "WHERE school_name = ? AND assignment_key = ? AND student_id = ? "
            "AND learning_day_key = ? ORDER BY version DESC LIMIT 1",
            (str(school_name), str(assignment_key), str(student_id),
             str(learning_day_key)),
        ).fetchone()
    except sqlite3.Error:
        return {"episode_version": 1, "hours_since_previous": None}
    hours: float | None = None
    now = _parse_ts(now_text)
    prev_ts = _parse_ts(prev[0]) if prev else None
    if now is not None and prev_ts is not None:
        delta = (now - prev_ts).total_seconds() / 3600.0
        hours = delta if delta >= 0 else None
    return {
        "episode_version": int(count[0] or 0) + 1 if count else 1,
        "hours_since_previous": hours,
    }


def evaluate_for_payload(
    conn: sqlite3.Connection,
    *,
    result: dict[str, Any],
    batch: dict[str, Any],
    upload_id: str,
    prior_hold_reason: str = "",
    config: ReviewRuleConfig = DEFAULT_CONFIG,
) -> dict[str, Any]:
    """Gather the rule inputs for one save_payload result and evaluate.

    Read-only queries only. Never raises for missing data: any failed lookup
    degrades to 'no signal' for that criterion.
    """
    school = str(batch.get("school_name") or "")
    assignment = str(batch.get("assignment_key") or "")
    day = str(batch.get("learning_day_key") or "")
    student_id = str(result.get("student_id") or "")
    priors = prior_score_percents(
        conn, student_id=student_id, school_name=school,
        exclude_assignment_key=assignment, exclude_day_key=day)
    state = episode_resubmit_state(
        conn, school_name=school, assignment_key=assignment,
        student_id=student_id, learning_day_key=day,
        now_text=str(batch.get("checked_at") or ""))
    key = f"{upload_id}|{student_id}|{school}|{assignment}|{day}"
    return evaluate_review(
        score=result.get("score"),
        max_score=result.get("max_score"),
        prior_percents=priors,
        trust_score=None,
        submission_key=key,
        episode_version=int(state["episode_version"]),
        hours_since_previous=state["hours_since_previous"],
        prior_hold_reason=prior_hold_reason,
        config=config,
    )
