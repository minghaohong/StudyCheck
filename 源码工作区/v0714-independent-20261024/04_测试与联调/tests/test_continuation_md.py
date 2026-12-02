from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path

import pytest


BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from build_continuation_md import (SOURCE_ZIP, course_labels, explicit_selection, merge_baseline,
                                   parse_old_md, reorder_courses, render_continuation, video_key)


_SKIP_NO_ZIP = "个人作业 MD 汇总 zip 不在：真实学生作业数据，仅本机有；CI 跳过，本地有数据时照常跑"


def source_student(name: str):
    if not SOURCE_ZIP.exists():
        pytest.skip(_SKIP_NO_ZIP)
    with zipfile.ZipFile(SOURCE_ZIP) as archive:
        path = next(path for path in archive.namelist() if name in path)
        text = archive.read(path).decode("utf-8-sig")
    items = parse_old_md(text)
    return items, course_labels(text, items)


class ContinuationDecisionTest(unittest.TestCase):
    def test_compound_course_removes_each_author_own_episodes(self):
        items, labels = source_student("王志丹")
        selected, issues = explicit_selection("已完成叶江航p1和铁头山羊p1-p8", items, labels)
        self.assertEqual(len(selected), 9)
        self.assertFalse(issues)

    def test_partial_day_not_assumed_complete(self):
        items, labels = source_student("曾岳阳")
        selected, issues = explicit_selection("it程序员看到第四天（就是第15个小时了）", items, labels)
        self.assertFalse(selected)
        self.assertTrue(issues)

    def test_two_days_exact_total(self):
        items, labels = source_student("利佳瑜")
        selected, issues = explicit_selection("已完成第一，二天的八个视频", items, labels)
        self.assertEqual(len(selected), 8)
        self.assertFalse(issues)

    def test_unqualified_three_of_fifteen_is_not_guessed(self):
        items, labels = source_student("郑熙悦")
        selected, issues = explicit_selection("已完成第一天的三个视频", items, labels)
        self.assertFalse(selected)
        self.assertTrue(issues)

    def test_episode_key_ignores_share_query(self):
        self.assertEqual(video_key("https://www.bilibili.com/video/BV1uTnP62Eu1/?p=8&share=1"), "BV1UTNP62EU1:P8")

    def test_chinese_numeral_above_ten_counts_from_the_front(self):
        items, labels = source_student("黄晓滨")
        selected, issues = explicit_selection("已看完前二十个视频", items, labels)
        self.assertEqual(len(selected), 20)
        self.assertEqual(selected, {item["key"] for item in items[:20]})
        self.assertFalse(issues)

    def test_section_milestone_takes_episodes_strictly_before_the_marker(self):
        items, labels = source_student("吕沁瑶")
        selected, issues = explicit_selection("已完成江协科大5-2之前的视频", items, labels)
        marker = next(i for i, item in enumerate(items) if "[5-2]" in item["title"])
        self.assertEqual(marker, 11)
        self.assertEqual(selected, {item["key"] for item in items[:marker]})
        self.assertFalse(issues)

    def test_day_ordinal_with_noun_before_numeral(self):
        items, labels = source_student("龙浩")
        selected, issues = explicit_selection("已完成第二天视频第五个", items, labels)
        day_two = [item for item in items if item["day"] == "day02"]
        self.assertEqual(selected, {day_two[4]["key"]})
        self.assertFalse(issues)

    def test_bare_ordinal_names_one_video_in_a_single_course(self):
        items, labels = source_student("肖静怡")
        selected, issues = explicit_selection("已完成硬件光阴第一视频", items, labels)
        self.assertEqual(selected, {items[0]["key"]})
        self.assertFalse(issues)

    def test_milestone_gloss_does_not_shrink_an_explicit_p_range(self):
        items, labels = source_student("段东林")
        selected, issues = explicit_selection("已完成P1到P22的学习，即7-2之前的视频已完成", items, labels)
        self.assertEqual(len(selected), 22)
        self.assertEqual(selected, {item["key"] for item in items[:22]})
        self.assertFalse(issues)


class MergeBaselineTest(unittest.TestCase):
    def test_located_episodes_from_either_source_survive(self):
        selected, label, per_episode = merge_baseline({"A:P1"}, {"A:P1", "A:P2", "A:P3"})
        self.assertEqual(selected, {"A:P1", "A:P2", "A:P3"})
        self.assertEqual(label, "student_report+cloud_completed")
        self.assertEqual(per_episode["A:P1"], "student_report")
        self.assertEqual(per_episode["A:P2"], "cloud_completed")

    def test_cloud_only_student_keeps_cloud_baseline(self):
        selected, label, per_episode = merge_baseline(set(), {"A:P1", "A:P2"})
        self.assertEqual(selected, {"A:P1", "A:P2"})
        self.assertEqual(label, "cloud_completed")
        self.assertEqual(set(per_episode.values()), {"cloud_completed"})

    def test_report_only_student_keeps_report_baseline(self):
        selected, label, per_episode = merge_baseline({"A:P1"}, set())
        self.assertEqual(selected, {"A:P1"})
        self.assertEqual(label, "student_report")
        self.assertEqual(set(per_episode.values()), {"student_report"})

    def test_neither_source_yields_none(self):
        selected, label, _ = merge_baseline(set(), set())
        self.assertEqual(selected, set())
        self.assertEqual(label, "none")


class LineageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = BASE.parents[0] / "02_后端" / "homework_web" / "dashboard" / "course_lineage.py"
        spec = importlib.util.spec_from_file_location("course_lineage", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        cls.module = module

    def test_old_new_same_video_counts_once_and_submission_is_separate(self):
        first = "https://www.bilibili.com/video/BV1uTnP62Eu1/?p=1"
        second = "https://www.bilibili.com/video/BV1uTnP62Eu1/?p=2"
        student = {"lineage_id": "S:1", "student_id": "26-XH-010", "name": "王志丹", "school": "广州新华学院",
                   "basis": "student_report", "episodes": [
                       {"key": self.module.episode_key(first), "baseline_source": "student_report"},
                       {"key": self.module.episode_key(second), "baseline_source": ""}]}
        item = {"url": first, "completed": True, "homework_status": "completed",
                "watch_summary": {"effective_watch_ratio": 0.9, "max_position_ratio": 0.95}}
        profile = {"progress": {"courses": {"old_逐集个人作业": {"items": {"a": item}},
                                             "new_逐集个人作业": {"items": {"a": item}}}}}
        reviews = [{"student_name": "王志丹", "school_name": "广州新华学院",
                    "assignment_name": "26-XH-010_王志丹_逐集个人作业_续学版", "learning_day_key": "day02", "submission_id": "receipt-1"}]
        summary = self.module.summarize_student_lineage(student, profile, reviews)
        self.assertEqual(summary["target_video_count"], 2)
        self.assertEqual(summary["recognized_unique_count"], 1)
        self.assertEqual(summary["measured_watch_count"], 1)
        self.assertEqual(summary["filled_count"], 1)
        self.assertEqual(summary["remaining_video_count"], 1)
        self.assertEqual(summary["receipt_count"], 1)
        self.assertEqual(summary["submitted_day_keys"], ["day02"])

    def test_precise_baseline_survives_hold_on_md_publication(self):
        student = {"lineage_id": "S:2", "student_id": "S", "name": "测试", "school": "测试学校",
                   "candidate_status": "review_required", "episodes": [
                       {"key": "BV1UTNP62EU1:P1", "baseline_source": "student_report"},
                       {"key": "BV1UTNP62EU1:P2", "baseline_source": ""}]}
        result = self.module.summarize_student_lineage(student, {}, [])
        self.assertEqual(result["student_report_or_cloud_baseline_count"], 1)
        self.assertEqual(result["remaining_video_count"], 1)


class PacingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = BASE.parents[0] / "02_后端" / "homework_web" / "dashboard" / "personal_schedule.py"
        spec = importlib.util.spec_from_file_location("personal_schedule", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        cls.module = module

    def test_two_week_suggestion_and_early_completion(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "schedule.sqlite3"
            self.module.set_plan(path, "26-XH-010", date(2026, 11, 1), date(2026, 11, 14), 9, "teacher")
            plan = self.module.load_plans(path)["26-XH-010"]
            day_one = self.module.pacing(plan, 73, 9, date(2026, 11, 1))
            self.assertEqual(day_one["today_suggested"], 5)
            self.assertEqual(day_one["tomorrow_suggested"], 5)
            early = self.module.pacing(plan, 73, 20, date(2026, 11, 1))
            self.assertEqual(early["ahead_count"], 6)
            self.assertEqual(early["behind_count"], 0)
            tomorrow = self.module.pacing(plan, 73, 11, date(2026, 11, 2))
            self.assertEqual(tomorrow["behind_count"], 8)

    def test_deadline_cannot_exceed_fourteen_days(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                self.module.set_plan(Path(folder) / "schedule.sqlite3", "S1", date(2026, 11, 1),
                                     date(2026, 11, 15), 0, "teacher")


class CourseOverrideTest(unittest.TestCase):
    """A reported course change rebuilds the MD on the replacement collection."""

    @classmethod
    def setUpClass(cls):
        if not SOURCE_ZIP.exists():
            pytest.skip(_SKIP_NO_ZIP)
        from build_continuation_md import COURSE_OVERRIDES, synth_override_md
        cls.override = COURSE_OVERRIDES["26-GH-009"]
        with zipfile.ZipFile(SOURCE_ZIP) as archive:
            path = next(p for p in archive.namelist() if "黄晓滨" in p)
            cls.old_text = archive.read(path).decode("utf-8-sig")
        cls.new_text = synth_override_md(cls.old_text, cls.override)
        cls.items = parse_old_md(cls.new_text)

    def test_override_items_cover_replacement_course(self):
        keys = [item["key"] for item in self.items]
        self.assertEqual(len(keys), 200)
        self.assertEqual(keys[0], "BV1Y84Y1L7NN:P1")
        self.assertEqual(keys[-1], "BV1Y84Y1L7NN:P200")
        self.assertEqual(len(set(keys)), 200)

    def test_front_count_resolves_on_replacement_course(self):
        selected, issues = explicit_selection("已看完前二十个视频", self.items,
                                              course_labels(self.new_text, self.items))
        self.assertEqual(selected, {f"BV1Y84Y1L7NN:P{n}" for n in range(1, 21)})
        self.assertFalse(issues)

    def test_empty_remark_keeps_everything(self):
        selected, issues = explicit_selection("无", self.items, course_labels(self.new_text, self.items))
        self.assertFalse(selected)
        self.assertFalse(issues)

    def test_replacement_course_supersedes_retired_entries(self):
        self.assertNotIn("BV1834Y1676P:P1", {item["key"] for item in self.items})
        candidate = render_continuation(self.new_text, set(), "无")
        self.assertEqual(len(parse_old_md(candidate)), 200)
        self.assertIn("换课依据", candidate)


class CourseOrderOverrideTest(unittest.TestCase):
    """Documented course-order requests reorder blocks, never the episode set."""

    @classmethod
    def setUpClass(cls):
        _, cls.items = source_student("张宸豪")
        with zipfile.ZipFile(SOURCE_ZIP) as archive:
            path = next(p for p in archive.namelist() if "张宸豪" in p)
            cls.old_text = archive.read(path).decode("utf-8-sig")
        cls.original_keys = [item["key"] for item in parse_old_md(cls.old_text)]
        cls.new_text = reorder_courses(cls.old_text, ["BV1ET411B73Z", "BV1G4411H78N"],
                                       "测试：黑马调到QT前")
        cls.new_keys = [item["key"] for item in parse_old_md(cls.new_text)]

    def test_episode_set_unchanged(self):
        self.assertEqual(sorted(self.new_keys), sorted(self.original_keys))

    def test_course_blocks_swapped(self):
        first_qt = self.original_keys.index("BV1G4411H78N:P1")
        first_cpp = self.original_keys.index("BV1ET411B73Z:P84")
        self.assertLess(first_qt, first_cpp)          # before: QT first
        self.assertLess(self.new_keys.index("BV1ET411B73Z:P84"),
                        self.new_keys.index("BV1G4411H78N:P1"))  # after: C++ first

    def test_within_course_page_order_preserved(self):
        cpp = [k for k in self.new_keys if k.startswith("BV1ET411B73Z:")]
        self.assertEqual(cpp, sorted(cpp, key=lambda k: int(k.split(":P")[1])))

    def test_display_numbers_keep_original_page_values(self):
        self.assertEqual(self.new_keys, [k for k in self.original_keys
                                         if k.startswith("BV1ET411B73Z:")] +
                         [k for k in self.original_keys if k.startswith("BV1G4411H78N:")])

    def test_evidence_and_url_budget(self):
        self.assertIn("课程顺序调整", self.new_text)
        total = len(self.original_keys)
        self.assertEqual(len(parse_old_md(self.new_text)), total)
        import re as _re
        self.assertEqual(len(_re.findall(r"https?://", self.new_text)), total)

    def test_survives_continuation_render(self):
        candidate = render_continuation(self.new_text, set(), "无")
        self.assertEqual(len(parse_old_md(candidate)), len(self.original_keys))

    def test_unknown_course_rejected(self):
        with self.assertRaises(ValueError):
            reorder_courses(self.old_text, ["BV1ZZZZZZZZZ"], "测试")


class TwoCourseRebuildTest(unittest.TestCase):
    """麦冰莹 26-GH-020：微信报备换课，按同方向同学模板双课重建。"""

    def _synth(self):
        if not SOURCE_ZIP.exists():
            pytest.skip(_SKIP_NO_ZIP)
        import build_continuation_md as B
        rule = B.TWO_COURSE_REBUILDS["26-GH-020"]
        with zipfile.ZipFile(SOURCE_ZIP) as archive:
            student = archive.read("01_学生个人MD/26-GH-020_麦冰莹_逐集个人作业.md").decode("utf-8-sig")
            template = archive.read("01_学生个人MD/26-GH-002_张宸豪_逐集个人作业.md").decode("utf-8-sig")
        return B.synth_two_course_md(student, template, rule)

    def test_rebuilt_episode_universe(self):
        items = parse_old_md(self._synth())
        self.assertEqual(len(items), 126)
        bvs = {key.split(":")[0] for key in (i["key"] for i in items)}
        self.assertEqual(bvs, {"BV1G4411H78N", "BV1ET411B73Z"})
        self.assertEqual(items[0]["key"], "BV1G4411H78N:P1")   # QT 在前
        self.assertEqual(items[-1]["key"], "BV1ET411B73Z:P146")  # 黑马 P84–P146

    def test_student_identity_survives_without_template_leak(self):
        text = self._synth()
        self.assertIn("学员编号：26-GH-020", text)
        self.assertIn("麦冰莹", text.splitlines()[0])
        self.assertNotIn("张宸豪", text)
        self.assertNotIn("26-GH-002", text)

    def test_evidence_urls_not_counted_as_tasks(self):
        import re
        text = self._synth()
        self.assertEqual(len(re.findall(r"https?://", text)), len(parse_old_md(text)))

    def test_retired_courses_absent_from_schedule(self):
        schedule = self._synth().split("## 两周学习安排")[1].split("## 作业填写项")[0]
        self.assertNotIn("BV1N34y1H7x7", schedule)
        self.assertNotIn("BV1ZH4y137ws", schedule)

    def test_reported_progress_on_retired_course_is_discarded(self):
        import build_continuation_md as B
        items = parse_old_md(self._synth())
        valid = {i["key"] for i in items}
        old_items, labels = source_student("麦冰莹")
        selected, _ = explicit_selection("已完成第一天的第一个视频", old_items, labels)
        self.assertTrue(selected)
        self.assertEqual(selected & valid, set())  # 换课后旧进度全部作废

    def test_survives_continuation_render(self):
        text = self._synth()
        candidate = render_continuation(text, set(), "已完成第一天的第一个视频")
        self.assertEqual(len(parse_old_md(candidate)), 126)
        self.assertIn("向老师报备的课程更换", candidate)  # EXTRA_NOTES 教师处理说明


class LineageBaselineContractTest(unittest.TestCase):
    """教师基线页两列的口径契约（11-19 修：v2.4.1 把两列改成了同一个数）。

    `student_report_or_cloud_baseline_count` 名字说的是「按集核对过的基线」，
    `report_calibration_count` 说的是「统计表校准了几集」。v2.4.1 把前者改成
    校准底数后，页面上「已核对基线」与「统计表校准」永远同值，等于告诉老师
    "表上写着"就是"我们核对过"。这里把两列钉回各自语义，并锁住"保守度不减"：
    规划用的 `recognized_unique_count` 仍取证据与校准的较大值。
    """

    @classmethod
    def setUpClass(cls):
        path = BASE.parents[0] / "02_后端" / "homework_web" / "dashboard" / "course_lineage.py"
        spec = importlib.util.spec_from_file_location("course_lineage", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        cls.module = module

    @staticmethod
    def _student(**extra):
        student = {"lineage_id": "S:9", "student_id": "S", "name": "测试", "school": "测试学校",
                   "episodes": [{"key": f"BV1UTNP62EU1:P{i}", "baseline_source": ""} for i in range(1, 6)]}
        student.update(extra)
        return student

    def test_evidence_and_calibration_are_reported_separately(self):
        student = self._student(baseline_count=3)
        student["episodes"][0]["baseline_source"] = "student_report"
        student["episodes"][1]["baseline_source"] = "cloud"
        result = self.module.summarize_student_lineage(student, {}, [])
        self.assertEqual(result["student_report_or_cloud_baseline_count"], 2)  # 真的按集核对过 2 集
        self.assertEqual(result["report_calibration_count"], 0)  # 没有 sheet_baseline_credit
        self.assertEqual(result["calibrated_baseline_count"], 3)  # 老师表上校准 3 集

    def test_calibration_floor_never_lowers_planning_progress(self):
        """校准值大于证据时，仍未认定按校准算——保守度不能因为修显示而变松。"""
        student = self._student(baseline_count=4)
        result = self.module.summarize_student_lineage(student, {}, [])
        self.assertEqual(result["student_report_or_cloud_baseline_count"], 0)
        self.assertEqual(result["recognized_unique_count"], 4)
        self.assertEqual(result["remaining_video_count"], 1)

    def test_calibration_is_clamped_to_target_and_ignores_garbage(self):
        for raw, expected in ((99, 5), (-3, 0), ("x", 0), (None, 0)):
            with self.subTest(raw=raw):
                result = self.module.summarize_student_lineage(self._student(baseline_count=raw), {}, [])
                self.assertEqual(result["calibrated_baseline_count"], expected)
                self.assertLessEqual(result["remaining_video_count"], result["target_video_count"])


if __name__ == "__main__":
    unittest.main()
