# -*- coding: utf-8 -*-
"""SC-33 有效秒数判定 + FL-02 三行对照 + D4 幂等断言。

只依赖标准库 unittest，直接用：
    python -m unittest receiver.test_timer_decision_sc33 -v
或在 receiver 目录内：
    python -m unittest test_timer_decision_sc33 -v

全部为造数据，无真实学生信息。
"""

from __future__ import annotations

import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
# D4 幂等断言要挂 front-end 的 _build_course_view；后端专项测试缺它时其余用例仍可跑。
_FRONTEND = _HERE.parents[1] / "03_前端"
if _FRONTEND.is_dir():
    sys.path.insert(0, str(_FRONTEND))

import timer_store as ts  # noqa: E402


def hb(t, *, fg=True, playing=True, interaction=True, speed=1.0,
       vkey="v1", seg="s1", pos=None, student="造数据甲", window="", seek=False,
       session="sess-1", seq=None, last_interaction=None, watch="0"):
    """造一条心跳。默认字段齐全且有效；用关键字关掉某一项来构造场景。"""
    row = {
        "timestamp": t,
        "foreground": fg,
        "playing": playing,
        "video_key": vkey,
        "segment_id": seg,
        "watch_id": watch,
        "student_id": student,
        "session_id": session,
        "heartbeat_seq": seq if seq is not None else int(t),
    }
    if window:
        row["window_id"] = window
    if pos is not None:
        row["position_seconds"] = pos
    if seek:
        row["seek"] = True
    if interaction is not None:
        if isinstance(interaction, bool):
            row["interaction_ok"] = interaction
        else:
            row["last_interaction_at"] = interaction
    if speed is not None:
        row["speed"] = speed
    return row


class SC33SequenceTests(unittest.TestCase):
    """任务书 8 种心跳序列，期望值均为手算。"""

    def setUp(self):
        self.p = ts.DEFAULT_DECISION_PARAMS

    def test_01_normal_watching(self):
        rows = [hb(t, pos=t) for t in (0, 5, 10, 15, 20)]
        r = ts.evaluate_effective_seconds(rows, params=self.p)
        self.assertEqual(r.effective_seconds, 20.0)      # (20-0)=20
        self.assertFalse(r.low_confidence)
        self.assertTrue(all(s.counted for s in r.segments))

    def test_02_idle_foreground_no_interaction(self):
        rows = [hb(t, pos=t, interaction=False) for t in (0, 5, 10, 15, 20)]
        r = ts.evaluate_effective_seconds(rows, params=self.p)
        self.assertEqual(r.effective_seconds, 0.0)       # 交互条件不满足，全 0
        self.assertFalse(r.low_confidence)
        for s in r.segments:
            self.assertFalse(s.counted)
            self.assertTrue(any("idle" in x for x in s.reasons))

    def test_03_background_playback(self):
        rows = [hb(t, pos=t, fg=False) for t in (0, 5, 10, 15, 20)]
        r = ts.evaluate_effective_seconds(rows, params=self.p)
        self.assertEqual(r.effective_seconds, 0.0)       # 前台条件不满足
        for s in r.segments:
            self.assertTrue(any("background" in x for x in s.reasons))

    def test_04_fast_playback(self):
        rows = [hb(t, pos=t, speed=3.0) for t in (0, 5, 10, 15, 20)]
        r = ts.evaluate_effective_seconds(rows, params=self.p)
        self.assertEqual(r.effective_seconds, 0.0)       # 倍速超限
        for s in r.segments:
            self.assertTrue(any("fast_playback" in x for x in s.reasons))

    def test_05_seek_forward(self):
        rows = [hb(0, pos=0), hb(5, pos=5), hb(10, pos=10, seek=True), hb(15, pos=6), hb(20, pos=20)]
        r = ts.evaluate_effective_seconds(rows, params=self.p)
        self.assertEqual(r.effective_seconds, 10.0)      # 5 + 5
        self.assertFalse(r.segments[1].counted)
        self.assertFalse(r.segments[2].counted)
        self.assertTrue(any("seek" in x for x in r.segments[1].reasons))
        self.assertTrue(any("seek_backward" in x for x in r.segments[2].reasons))

    def test_06_offline_replay_by_timestamp(self):
        rows = [hb(0, pos=0), hb(5, pos=5), hb(50, pos=50), hb(45, pos=45)]
        r = ts.evaluate_effective_seconds(rows, params=self.p)
        self.assertEqual(r.effective_seconds, 10.0)      # 5 + 5，补传不开后门
        self.assertTrue(any("heartbeat_gap" in x for s in r.segments for x in s.reasons))

    def test_07_repeat_watch_limit(self):
        rows = [
            hb(0, pos=0, seg="s1", watch="1"), hb(5, pos=5, seg="s1", watch="1"),
            hb(10, pos=10, seg="s1", watch="2"), hb(15, pos=15, seg="s1", watch="3"),
        ]
        r = ts.evaluate_effective_seconds(rows, params=self.p)
        self.assertEqual(r.effective_seconds, 10.0)      # 上限 2 轮
        self.assertTrue(any("repeat_limit" in s.reasons for s in r.segments))

    def test_08_dual_window_no_double_count(self):
        rows = []
        for t in (0, 5, 10, 15, 20):
            rows.append(hb(t, pos=t, window="a", seq=t * 2))
            rows.append(hb(t, pos=t, window="b", seq=t * 2 + 1, playing=False))
        r = ts.evaluate_effective_seconds(rows, params=self.p)
        self.assertEqual(r.effective_seconds, 20.0)      # 不翻倍
        self.assertTrue(any("duplicate_window" in s.reasons for s in r.segments))


class SC33MissingFieldAndConfigTests(unittest.TestCase):
    """缺字段策略、参数后台可配与审计。"""

    def test_missing_field_low_confidence_no_crash(self):
        rows = [
            {"timestamp": 0, "foreground": True, "playing": True, "video_key": "v1", "segment_id": "s1", "student_id": "造数据乙"},
            {"timestamp": 5, "foreground": True, "playing": True, "video_key": "v1", "segment_id": "s1", "student_id": "造数据乙"},
        ]
        r = ts.evaluate_effective_seconds(rows)
        self.assertTrue(r.low_confidence)
        self.assertEqual(r.effective_seconds, 0.0)
        self.assertTrue(any("missing:interaction" in x for x in r.segments[0].reasons))
        self.assertTrue(any("missing:speed" in x for x in r.segments[0].reasons))

    def test_lenient_policy_counts_with_low_confidence(self):
        p = ts.DecisionParams(missing_field_policy="lenient")
        rows = [
            {"timestamp": 0, "foreground": True, "playing": True, "video_key": "v1", "segment_id": "s1", "student_id": "造数据丙"},
            {"timestamp": 5, "foreground": True, "playing": True, "video_key": "v1", "segment_id": "s1", "student_id": "造数据丙"},
        ]
        r = ts.evaluate_effective_seconds(rows, params=p)
        self.assertTrue(r.low_confidence)
        self.assertEqual(r.effective_seconds, 5.0)

    def test_server_time_vs_client_timestamp(self):
        rows = [hb(0, pos=0), hb(5, pos=5), hb(45, pos=45), hb(50, pos=50)]
        for row in rows:
            row["client_timestamp"] = row["timestamp"] + 100
        r = ts.evaluate_effective_seconds(rows)
        self.assertEqual(r.effective_seconds, 10.0)

    def test_config_update_and_audit(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "timer_decision_config.json"
            p1 = ts.update_decision_params(cfg, {"gap_seconds": 25.0}, actor="黄恩琪", reason="调空档")
            self.assertEqual(p1.gap_seconds, 25.0)
            self.assertEqual(ts.load_decision_params(cfg).gap_seconds, 25.0)
            ts.update_decision_params(cfg, {"max_speed": 1.5}, actor="管理员", reason="收紧倍速")
            audit = (cfg.with_suffix(".audit.jsonl")).read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(audit), 2)
            rec1 = ts._json.loads(audit[0])
            self.assertEqual(rec1["actor"], "黄恩琪")
            self.assertEqual(rec1["changes"]["gap_seconds"]["from"], 30.0)
            self.assertEqual(rec1["changes"]["gap_seconds"]["to"], 25.0)
            self.assertIn("changed_at", rec1)

    def test_invalid_param_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "c.json"
            with self.assertRaises(ValueError):
                ts.update_decision_params(cfg, {"max_speed": -1}, actor="x")
            with self.assertRaises(ValueError):
                ts.update_decision_params(cfg, {"unknown": 1}, actor="x")


class D1D2D3Tests(unittest.TestCase):
    """D1 禁兜底 / D2 required-duration 拆分 / D3 低监管 position 归零。"""

    def test_d1_priority_and_no_guess(self):
        self.assertEqual(ts.resolve_duration_seconds(configured_duration=41).duration_seconds, 41.0)
        self.assertEqual(ts.resolve_duration_seconds(configured_duration=0, video_duration=4609).duration_seconds, 4609.0)
        self.assertEqual(ts.resolve_duration_seconds(video_duration=0, platform_duration=88).duration_seconds, 88.0)
        unknown = ts.resolve_duration_seconds(required_seconds=90)
        self.assertTrue(unknown.duration_unknown)
        self.assertEqual(unknown.duration_seconds, 0.0)
        self.assertEqual(unknown.required_seconds, 90.0)  # required 独立，绝不当分母

    def test_d2_unknown_never_persists_zero(self):
        """拍板口径：未知只写 duration_unknown=true；库里 duration 留 NULL，绝不写 0。"""
        dbdir = tempfile.mkdtemp(prefix="sc33_d2_")
        try:
            db = str(Path(dbdir) / "t.db")
            s = ts.create_session(
                db, student_id="造数据戊", required_seconds=90,
                configured_duration=0, video_duration=0, platform_duration=0,
            )
            self.assertTrue(s["duration_unknown"])
            self.assertEqual(s["duration_seconds"], 0.0)  # D1：对外返回 0
            conn = sqlite3.connect(db)
            try:
                stored = conn.execute(
                    "SELECT duration_seconds, duration_unknown FROM learning_sessions"
                ).fetchone()
            finally:
                conn.close()
            self.assertIsNone(stored[0])  # D2：库里绝不写 0
            self.assertEqual(stored[1], 1)

            # 心跳侧再次确认：未知时只更新 unknown 标志，不写 0。
            ts.apply_heartbeat(
                db, s["session_id"], student_id="造数据戊",
                foreground=True, playing=True, heartbeat_seq=1, now=1000.0,
                configured_duration=0, video_duration=0, platform_duration=0,
            )
            conn = sqlite3.connect(db)
            try:
                stored = conn.execute(
                    "SELECT duration_seconds, duration_unknown FROM learning_sessions"
                ).fetchone()
            finally:
                conn.close()
            self.assertIsNone(stored[0])
            self.assertEqual(stored[1], 1)
        finally:
            shutil.rmtree(dbdir, ignore_errors=True)

    def test_d3_low_supervision_position_zero(self):
        self.assertEqual(ts.normalize_position_seconds(701, "official_page_low"), 0.0)
        self.assertEqual(ts.normalize_position_seconds(30, "standard"), 30.0)


class FL02ThreeCaseTests(unittest.TestCase):
    """FL-02 三行对照：41 秒卡 / 4609 秒卡 / duration=0，实跑无一行兜底。"""

    def test_three_lines_raw_output(self):
        try:
            from workflows import course_view
        except Exception as exc:  # pragma: no cover - 环境缺依赖时给出明确失败
            self.skipTest(f"front-end course_view 不可用：{exc}")
        cases = [
            ("41s卡", dict(configured_duration=41, required_seconds=90.0),
             {"url": "http://example.test/v41", "video_duration_seconds": 41}, {"http://example.test/v41": 41}),
            ("4609s卡", dict(configured_duration=4609, required_seconds=90.0),
             {"url": "http://example.test/v4609", "video_duration_seconds": 4609}, {"http://example.test/v4609": 4609}),
            ("duration=0", dict(required_seconds=90.0),
             {"url": "http://example.test/v0", "video_duration_seconds": 0, "watch_required_seconds": 90}, {}),
        ]
        lines = []
        for name, backend_kwargs, item, by_url in cases:
            backend = ts.resolve_duration_seconds(**backend_kwargs)
            front_declared, front_unknown, front_source = course_view._d1_duration_resolution(item, by_url)
            self.assertFalse(backend.duration_seconds == 0 and not backend.duration_unknown)
            if backend.duration_unknown:
                self.assertTrue(front_unknown)
            else:
                self.assertEqual(backend.duration_seconds, front_declared)
            line = (
                f"case={name:<12} backend.denominator={backend.duration_seconds:>8g}s "
                f"front.declared={front_declared:>8}s source={front_source:<9} "
                f"duration_unknown={str(backend.duration_unknown):<5} "
                f"required_is_separate={backend.required_seconds:g}s"
            )
            self.assertNotIn("1200", line)
            lines.append(line)
        for line in lines:
            print(line)
        self.assertEqual(len(lines), 3)


class CourseViewIdempotencyTests(unittest.TestCase):
    """V4：连续调用 _build_course_view 两次，第二次不产生额外写库。"""

    def test_second_call_does_not_write_again(self):
        try:
            from workflows import course_view
            from learning import repair_durations
        except Exception as exc:  # pragma: no cover
            self.skipTest(f"front-end 依赖不可用：{exc}")
        with tempfile.TemporaryDirectory() as d:
            progress_path = Path(d) / "learning_progress.json"
            original = course_view.LEARNING_PROGRESS_PATH
            course_view.LEARNING_PROGRESS_PATH = progress_path
            calls = {"n": 0}
            original_patch = repair_durations.patch_course_changes
            repair_durations.patch_course_changes = lambda *a, **kw: (
                calls.__setitem__("n", calls["n"] + 1) or original_patch(*a, **kw)
            )
            try:
                item = {
                    "active": True,
                    "url": "http://example.test/v41",
                    "title": "造数据卡",
                    "index": 1,
                    "files": [],
                    "asset_files": [],
                    "watch_sessions": {
                        "s1": {
                            "duration_seconds": float(41 * 29),  # 脏分母
                            "max_position_seconds": 700.0,
                            "last_position_seconds": 700.0,
                            "watched_seconds": 999.0,
                            "supervision_mode": "standard",
                        }
                    },
                }
                from learning import progress_store
                item["watch_summary"] = progress_store.watch_summary(item)
                course = {"items": {"v1": item}}
                task_config = {"video_tasks": [{"url": item["url"], "video_duration_seconds": 41}]}
                markdown = Path(d) / "course.md"
                markdown.write_text("# 造数据课程\n", encoding="utf-8")
                course_view._build_course_view(markdown, course, "course-key", task_config)
                self.assertEqual(calls["n"], 1)
                course_view._build_course_view(markdown, course, "course-key", task_config)
                self.assertEqual(calls["n"], 1)  # 第二次没有额外回写
            finally:
                repair_durations.patch_course_changes = original_patch
                course_view.LEARNING_PROGRESS_PATH = original


if __name__ == "__main__":
    unittest.main(verbosity=2)
