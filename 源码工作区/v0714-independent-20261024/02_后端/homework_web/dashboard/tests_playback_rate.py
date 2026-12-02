# -*- coding: utf-8 -*-
"""SC-44 视频可播放率测试（分类逻辑 + 每周 Top3 + 缺口判定）。

跑法（任选其一，均不需数据库、不碰生产）：
    cd 02_后端/homework_web
    D:\\Dev\\StudyCheck\\.venv-studycheck\\Scripts\\python.exe -m pytest dashboard/tests_playback_rate.py -q
    D:\\Dev\\StudyCheck\\.venv-studycheck\\Scripts\\python.exe manage.py test dashboard.tests_playback_rate -v 1

覆盖：
1. 三值原因码经 failure_reason / reason_code / reason 三键兜底归类，
   优先级 failure_reason > reason_code > reason（与 repair_queue 一致）；
2. 原因码缺失/不在枚举 → video_error_unknown_reason；
3. crash → client_crash，log 不计入分类，error → other_error（预留类）；
4. classify_counts 总量/占比/受影响学生去重/版本过滤/空输入；
5. weekly_top3：ISO 周一切分（周一为始）、Top3 排序与并列稳定、limit；
6. week_over_week_delta：两周齐全出 delta，缺一周 reason=missing_week；
7. first_playable_rate：当前事件形态恒为 rate=None + 缺口原因；
8. 回归：h2_error_fixture.json（234 条造数据）分类数精确值；
   h2_error_fixture_negative.json（3 条非法原因码）全进 unknown 类。
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from dashboard import playback_rate
from dashboard.playback_rate import (
    classify_counts,
    classify_event,
    first_playable_rate,
    week_over_week_delta,
    weekly_top3,
)

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "h2_error_fixture.json"
NEGATIVE_FIXTURE = (
    Path(__file__).resolve().parent.parent / "fixtures" / "h2_error_fixture_negative.json"
)


def _event(event_type, *, reason=None, reason_key="failure_reason", **extra):
    payload = {}
    if reason is not None:
        payload[reason_key] = reason
    event = {
        "event_type": event_type,
        "student_id": extra.pop("student_id", "stu-001"),
        "app_version": extra.pop("app_version", "0.12.1"),
        "payload": payload,
        "created_at": extra.pop("created_at", "2026-11-23T10:00:00+08:00"),
    }
    event.update(extra)
    return event


def _load_fixture(path):
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    return data["events"] if isinstance(data, dict) else data


def _class_count(result, cls):
    for item in result["classes"]:
        if item["class"] == cls:
            return item["count"]
    raise AssertionError(f"missing class {cls}")


class ClassifyEventTests(unittest.TestCase):
    def test_three_reason_codes(self):
        self.assertEqual(
            classify_event(_event("video_error", reason="video_unavailable")),
            "video_unavailable",
        )
        self.assertEqual(
            classify_event(_event("video_error", reason="non_video_direct_link")),
            "non_video_direct_link",
        )
        self.assertEqual(
            classify_event(_event("video_error", reason="invalid_video_link")),
            "invalid_video_link",
        )

    def test_reason_key_fallback_order(self):
        # 只有 reason_code 时兜底用它；只有 reason 时兜底用它。
        self.assertEqual(
            classify_event(_event("video_error", reason="video_unavailable", reason_key="reason_code")),
            "video_unavailable",
        )
        self.assertEqual(
            classify_event(_event("video_error", reason="invalid_video_link", reason_key="reason")),
            "invalid_video_link",
        )
        # failure_reason 优先于 reason_code（与 repair_queue 同顺序）。
        event = _event("video_error", reason="video_unavailable")
        event["payload"]["reason_code"] = "invalid_video_link"
        self.assertEqual(classify_event(event), "video_unavailable")

    def test_unknown_or_missing_reason(self):
        self.assertEqual(
            classify_event(_event("video_error", reason="not_a_real_code")),
            "video_error_unknown_reason",
        )
        self.assertEqual(
            classify_event(_event("video_error")), "video_error_unknown_reason"
        )
        self.assertEqual(
            classify_event(_event("video_error", reason="")),
            "video_error_unknown_reason",
        )

    def test_crash_log_error(self):
        self.assertEqual(classify_event(_event("crash")), "client_crash")
        self.assertIsNone(classify_event(_event("log")))
        self.assertEqual(classify_event(_event("error")), "other_error")
        self.assertIsNone(classify_event(_event("weird_type")))


class ClassifyCountsTests(unittest.TestCase):
    def test_totals_shares_and_students(self):
        events = [
            _event("video_error", reason="invalid_video_link", student_id="s1"),
            _event("video_error", reason="invalid_video_link", student_id="s1"),
            _event("video_error", reason="invalid_video_link", student_id="s2"),
            _event("video_error", reason="video_unavailable", student_id="s2"),
            _event("video_error", reason="bogus", student_id=""),
            _event("crash", student_id="s3"),
            _event("crash", student_id="s3"),
            _event("log", student_id="s9"),
            _event("weird_type", student_id="s9"),
        ]
        result = classify_counts(events)
        self.assertEqual(result["total_events"], 9)
        self.assertEqual(result["total_failures"], 7)
        self.assertEqual(result["excluded_log_events"], 1)
        self.assertEqual(result["excluded_unknown_type_events"], 1)
        self.assertEqual(_class_count(result, "invalid_video_link"), 3)
        self.assertEqual(_class_count(result, "video_unavailable"), 1)
        self.assertEqual(_class_count(result, "video_error_unknown_reason"), 1)
        self.assertEqual(_class_count(result, "client_crash"), 2)
        self.assertEqual(_class_count(result, "non_video_direct_link"), 0)
        self.assertEqual(_class_count(result, "other_error"), 0)
        by_class = {item["class"]: item for item in result["classes"]}
        # 占比：3/7=42.86，1/7=14.29，2/7=28.57。
        self.assertEqual(by_class["invalid_video_link"]["share_pct"], 42.86)
        self.assertEqual(by_class["client_crash"]["share_pct"], 28.57)
        # 受影响学生去重：invalid_video_link s1+s2=2，空白不计。
        self.assertEqual(by_class["invalid_video_link"]["affected_students"], 2)
        self.assertEqual(by_class["video_error_unknown_reason"]["affected_students"], 0)

    def test_empty_input(self):
        result = classify_counts([])
        self.assertEqual(result["total_events"], 0)
        self.assertEqual(result["total_failures"], 0)
        for item in result["classes"]:
            self.assertEqual(item["count"], 0)
            self.assertIsNone(item["share_pct"])

    def test_version_filter(self):
        events = [
            _event("video_error", reason="invalid_video_link", app_version="0.12.1"),
            _event("video_error", reason="video_unavailable", app_version="0.11.9"),
        ]
        result = classify_counts(events, version="0.12.1")
        self.assertEqual(result["total_events"], 1)
        self.assertEqual(_class_count(result, "invalid_video_link"), 1)
        self.assertEqual(_class_count(result, "video_unavailable"), 0)


class WeeklyTop3Tests(unittest.TestCase):
    def test_iso_week_split(self):
        # 2026-11-22 是周日（属 11-16 周），11-23 是周一（新一周）。
        events = [
            _event("video_error", reason="invalid_video_link", created_at="2026-11-22T23:00:00+08:00"),
            _event("video_error", reason="video_unavailable", created_at="2026-11-23T00:30:00+08:00"),
        ]
        weeks = weekly_top3(events)
        self.assertEqual([w["week_start"] for w in weeks], ["2026-11-16", "2026-11-23"])
        self.assertEqual(weeks[0]["week_end"], "2026-11-22")
        self.assertEqual(weeks[1]["week_end"], "2026-11-29")
        self.assertEqual(weeks[0]["top"][0]["class"], "invalid_video_link")
        self.assertEqual(weeks[1]["top"][0]["class"], "video_unavailable")

    def test_top3_order_and_tiebreak(self):
        events = (
            [_event("video_error", reason="invalid_video_link") for _ in range(5)]
            + [_event("video_error", reason="video_unavailable") for _ in range(3)]
            + [_event("video_error", reason="non_video_direct_link") for _ in range(3)]
            + [_event("crash") for _ in range(1)]
        )
        weeks = weekly_top3(events)
        self.assertEqual(len(weeks), 1)
        top = weeks[0]["top"]
        self.assertEqual(len(top), 3)
        self.assertEqual(top[0]["class"], "invalid_video_link")
        # 并列 3 条：按 class 键升序，non_video_direct_link 在 video_unavailable 之前。
        self.assertEqual(top[1]["class"], "non_video_direct_link")
        self.assertEqual(top[2]["class"], "video_unavailable")
        self.assertEqual(weeks[0]["total_failures"], 12)
        self.assertEqual(weeks[0]["classes_observed"], 4)
        self.assertEqual(top[0]["share_pct"], 41.67)

    def test_empty_and_limit(self):
        self.assertEqual(weekly_top3([]), [])
        self.assertEqual(weekly_top3([_event("video_error", reason="invalid_video_link")], limit=0), [])
        events = [_event("video_error", reason="invalid_video_link")]
        self.assertEqual(len(weekly_top3(events, limit=1)[0]["top"]), 1)


class WeekOverWeekTests(unittest.TestCase):
    def test_delta_and_direction(self):
        weekly = [
            {"week_start": "2026-11-16", "total_failures": 10},
            {"week_start": "2026-11-23", "total_failures": 6},
        ]
        result = week_over_week_delta(weekly, "2026-11-16", "2026-11-23")
        self.assertEqual(result["delta"], -4)
        self.assertEqual(result["direction"], "down")
        self.assertIsNone(result["reason"])
        flat = week_over_week_delta(weekly, "2026-11-16", "2026-11-16")
        self.assertEqual(flat["delta"], 0)
        self.assertEqual(flat["direction"], "flat")

    def test_missing_week(self):
        weekly = [{"week_start": "2026-11-16", "total_failures": 10}]
        result = week_over_week_delta(weekly, "2026-11-16", "2026-11-23")
        self.assertIsNone(result["delta"])
        self.assertIsNone(result["direction"])
        self.assertEqual(result["reason"], "missing_week")


class FirstPlayableRateTests(unittest.TestCase):
    def test_no_attempt_events_means_no_rate(self):
        events = _load_fixture(FIXTURE)
        result = first_playable_rate(events)
        self.assertIsNone(result["rate"])
        self.assertEqual(result["reason"], "no_playback_attempt_events")
        self.assertEqual(result["attempts"], 0)
        self.assertTrue(result["unlock"])

    def test_empty_input(self):
        result = first_playable_rate([])
        self.assertIsNone(result["rate"])
        self.assertEqual(result["reason"], "no_playback_attempt_events")


class FixtureRegressionTests(unittest.TestCase):
    def test_h2_fixture_exact_counts(self):
        # h2_error_fixture.json：234 条造数据 = 64 视频 + 170 crash。
        events = _load_fixture(FIXTURE)
        result = classify_counts(events)
        self.assertEqual(result["total_events"], 234)
        self.assertEqual(result["total_failures"], 234)
        self.assertEqual(_class_count(result, "invalid_video_link"), 31)
        self.assertEqual(_class_count(result, "video_unavailable"), 17)
        self.assertEqual(_class_count(result, "non_video_direct_link"), 16)
        self.assertEqual(_class_count(result, "video_error_unknown_reason"), 0)
        self.assertEqual(_class_count(result, "client_crash"), 170)
        self.assertEqual(_class_count(result, "other_error"), 0)
        self.assertEqual(result["excluded_log_events"], 0)

    def test_h2_fixture_three_weeks(self):
        events = _load_fixture(FIXTURE)
        weeks = weekly_top3(events)
        self.assertEqual(
            [w["week_start"] for w in weeks],
            ["2026-11-16", "2026-11-23", "2026-11-30"],
        )
        self.assertEqual(
            sum(w["total_failures"] for w in weeks), 234
        )
        # 首周 Top1 应为 client_crash（crash 占大头），且每周 Top 不超过 3 条。
        for week in weeks:
            self.assertLessEqual(len(week["top"]), 3)
            self.assertEqual(week["top"][0]["class"], "client_crash")

    def test_negative_fixture_all_unknown(self):
        events = _load_fixture(NEGATIVE_FIXTURE)
        self.assertEqual(len(events), 3)
        result = classify_counts(events)
        self.assertEqual(_class_count(result, "video_error_unknown_reason"), 3)
        self.assertEqual(result["total_failures"], 3)


if __name__ == "__main__":
    unittest.main()
