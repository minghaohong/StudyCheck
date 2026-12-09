# -*- coding: utf-8 -*-
"""I03 口径统一模块测试（dashboard/caliber.py）。

只用合成摘要 dict 断言，不读库、不碰生产数据、不发消息。
覆盖：口径表等式、完成率分子分母、已完成分栏、有动态>=有心跳、
0.0h 解释、自检通过/失败、突发满分检出、认领级按时率缺口。
"""

from django.test import SimpleTestCase

from dashboard import caliber


def _row(name, **kw):
    row = {
        "name": name,
        "has_hb_day": False,
        "has_sub_day": False,
        "has_rev_day": False,
        "eff_sec_day_hb_delta": 0,
        "eff_hours_day": 0.0,
        "eff_sec_total": 0,
        "basis": "",
    }
    row.update(kw)
    return row


def _summary():
    # 总人数 10 = 应学 7 + 已完成 3 + 暂停/退出 0；风险分组 2+3+5=10
    done_rows = [
        _row("甲实测", has_hb_day=True, has_rev_day=True,
             eff_sec_day_hb_delta=7200, eff_sec_total=36000),
        _row("乙实测", has_hb_day=True, has_sub_day=True,
             eff_sec_day_hb_delta=3600, eff_sec_total=18000),
        _row("丙补满", basis="manual_fill_2026-11-13",
             has_hb_day=True, eff_sec_day_hb_delta=1800, eff_sec_total=9000),
    ]
    remaining_rows = [
        _row("丁", has_hb_day=True, eff_sec_day_hb_delta=90),
        _row("戊", has_hb_day=True, has_sub_day=True, eff_sec_day_hb_delta=5400),
        _row("己"),
        _row("庚", has_hb_day=True, eff_sec_day_hb_delta=60),
        _row("辛"),
        _row("壬", has_rev_day=True),
        _row("癸"),
    ]
    return {
        "day": "2026-12-07",
        "lineage_rows_kept": 10,
        "done_count": 3,
        "remaining_gt0_count": 7,
        "done_rows": done_rows,
        "remaining_rows": remaining_rows,
        "active_today_count": 3,  # 旧口径：只计未完成者
        "hb_day": {"heartbeats_cst_day_count": 6},
        "sc31": {
            "completion_rate": {"done": 3, "total": 10, "pct": 30.0},
            "learning_risk_rate_only": {
                "high": {"names": ["丁", "戊"]},
                "medium": {"names": ["己", "庚", "辛"]},
                "low": {"names": ["壬", "癸", "甲实测", "乙实测", "丙补满"]},
            },
        },
        "claims": {"by_student": {}},
        "rev_day_detail": [
            {"student": "丁", "score": 100, "max_score": 100,
             "checked_at": "2026-12-07T14:43:17+08:00"},
            {"student": "丁", "score": 100, "max_score": 100,
             "checked_at": "2026-12-07T14:43:40+08:00"},
            {"student": "丁", "score": 100, "max_score": 100,
             "checked_at": "2026-12-07T14:44:05+08:00"},
            {"student": "丁", "score": 100, "max_score": 100,
             "checked_at": "2026-12-07T14:44:52+08:00"},
            {"student": "戊", "score": 90, "max_score": 100,
             "checked_at": "2026-12-07T15:00:00+08:00"},
        ],
    }


class CaliberTableTests(SimpleTestCase):
    def test_equation_and_unified_denominator(self):
        s = _summary()
        c = caliber.build_caliber_table(s)
        self.assertTrue(c["equation_holds"])
        self.assertEqual((c["total"], c["studying"], c["done"], c["paused_exited"]),
                         (10, 7, 3, 0))
        self.assertEqual(c["completion"], {"done": 3, "total": 10, "pct": 30.0,
                                           "note": c["completion"]["note"]})
        self.assertEqual(c["risk_total"], 10)
        self.assertEqual(c["completion"]["total"], c["risk_total"])

    def test_done_split_measured_vs_manual(self):
        s = _summary()
        c = caliber.build_caliber_table(s)
        self.assertEqual(c["done_split"]["measured_count"], 2)
        self.assertEqual(c["done_split"]["manual_count"], 1)
        self.assertEqual(c["done_split"]["measured_names"], ["乙实测", "甲实测"])
        self.assertEqual(c["done_split"]["manual_names"], ["丙补满"])

    def test_active_unified_covers_completed(self):
        # 有心跳 6 人（甲乙丙丁戊庚）；有动态 7 人（再加有出分的壬）>= 6
        s = _summary()
        c = caliber.build_caliber_table(s)
        self.assertEqual(c["hb"]["lineage_count"], 6)
        self.assertEqual(c["hb"]["active_unified_count"], 7)
        self.assertGreaterEqual(c["hb"]["active_unified_count"],
                                c["hb"]["lineage_count"])
        self.assertEqual(c["hb"]["active_remaining_only_old"], 3)

    def test_zero_hour_names_have_explanation(self):
        # 丁（90 秒）、庚（60 秒）有心跳、当天无提交无出分、增量舍入 0.0h
        s = _summary()
        c = caliber.build_caliber_table(s)
        self.assertEqual([z["name"] for z in c["hb_zero_hour"]], ["丁", "庚"])
        self.assertTrue(c["hb_zero_hour_note"].strip())

    def test_selfcheck_passes_on_good_summary(self):
        s = _summary()
        s["caliber"] = caliber.build_caliber_table(s)
        self.assertEqual(caliber.validate_consistency(s), [])

    def test_selfcheck_fails_when_equation_breaks(self):
        s = _summary()
        s["caliber"] = caliber.build_caliber_table(s)
        s["caliber"]["done"] = 4  # 分子被改，等式与分栏同时破
        errors = caliber.validate_consistency(s)
        self.assertTrue(any("等式" in e or "分栏" in e for e in errors))

    def test_selfcheck_fails_when_active_below_heartbeat(self):
        s = _summary()
        c = caliber.build_caliber_table(s)
        c["hb"]["active_unified_count"] = 1
        s["caliber"] = c
        errors = caliber.validate_consistency(s)
        self.assertTrue(any("有动态" in e for e in errors))

    def test_selfcheck_fails_without_caliber_table(self):
        self.assertTrue(caliber.validate_consistency({}))


class AnomalyTests(SimpleTestCase):
    def test_burst_detected_at_four_in_ten_minutes(self):
        s = _summary()
        out = caliber.detect_anomalies(s)
        self.assertEqual(out["full_marks_day"], 4)
        self.assertEqual(len(out["burst"]), 1)
        self.assertEqual(out["burst"][0]["student"], "丁")
        self.assertEqual(out["burst"][0]["count_in_window"], 4)

    def test_zero_watch_lists_scored_without_heartbeat_delta(self):
        # 壬当天出分（rev_day_detail 无壬，改用 has_rev_day 的行补一条）
        s = _summary()
        s["rev_day_detail"] = list(s["rev_day_detail"]) + [
            {"student": "壬", "score": 88, "max_score": 100,
             "checked_at": "2026-12-07T16:00:00+08:00"},
        ]
        out = caliber.detect_anomalies(s)
        # 丁（4 个满分、增量 90 秒→0.0h）和壬（出分、增量 0 秒）都在列
        self.assertEqual([z["student"] for z in out["zero_watch"]], ["丁", "壬"])

    def test_claim_on_time_rate_unavailable_without_due_claims(self):
        s = _summary()
        out = caliber.claim_on_time_rate(s)
        self.assertFalse(out["available"])
        self.assertIsNone(out["pct"])

    def test_render_lines_mention_unified_denominator(self):
        s = _summary()
        s["caliber"] = caliber.build_caliber_table(s)
        lines = caliber.render_caliber_lines(s)
        self.assertTrue(any("10" in line and "30.0%" in line for line in lines))
        self.assertTrue(any("自检" in line for line in lines))
