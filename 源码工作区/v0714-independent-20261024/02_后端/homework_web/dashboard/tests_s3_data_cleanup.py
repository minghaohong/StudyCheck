# -*- coding: utf-8 -*-
"""S3 数据清理回归测试（2026-12-11，A6 / T3 / SC-26 / I06 收尾）。

覆盖：
  1. 作业归并：视觉一期 4 种写法、32b7642a29 两个名称在教师下拉里只剩一行；
     旧 name:<sha256(原标题)> 键仍能解析（向后兼容）。
  2. 学校别名：评审库里的 "新华" / "广州新华" 写法能对上排除名单；
     学校写成 "1" 的行不算别名（须走数据清理，不靠归一硬认）。
  3. 学习日格式：day_key 在时统一显示「第 N 天」，第1周周一 = 第 1 天。
  4. 作业下拉：去重 + 去掉测试作业；学生下拉不再含已排除的 11 人。
  5. MD 库下发拦截：测试名拦下，正式名（示例课、软件测试技术）放行。
  6. 已完成只认证据：规划进度里的老师表校准数（无单集证据）不进组「已完成」，
     单独记 calibrated_completed；个人完成率同一口径。

运行（MING / staging）：DJANGO_DEBUG=true python -m pytest dashboard/tests_s3_data_cleanup.py -q
"""
from __future__ import annotations

import hashlib
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard import logical_assignment
from dashboard.assignment_names import looks_like_test_name
from dashboard.course_lineage import summarize_student_lineage
from dashboard.exclusions import is_excluded
from dashboard.group_learning_analytics import _summarize_group
from dashboard.models import Assignment, BoardSetting, MarkdownLibraryItem
from dashboard.progress import _imported_options
from dashboard.today_board import display_day_label, is_test_title

VISUAL_VARIANTS = [
    "视觉学习第一期_C__处理一张图_39集逐视频三题-298ab982db",
    "视觉学习第一期_C__处理一张图_39集逐视频三题_3_-298ab982db",
    "视觉学习第一期_C__处理一张图_39集逐视频三题_3__1_-298ab982db",
    "视觉学习第一期_C__处理一张图_39集逐视频三-298ab982db",
]

HASH32_PAIR = [
    "Codex第4周_学生版-32b7642a29",
    "第4周_Codex产品经理逐视频作业_学生版-32b7642a29",
]


def _rec(name, key, school="广州新华学院", student="学生甲"):
    return SimpleNamespace(assignment_name=name, assignment_key=key,
                           school_name=school, student_name=student)


class LogicalAssignmentTests(TestCase):
    def test_visual_four_variants_merge_to_one(self):
        records = [_rec(VISUAL_VARIANTS[1], "k1"),
                   _rec(VISUAL_VARIANTS[1], "k2"),
                   _rec(VISUAL_VARIANTS[1], "k3"),
                   _rec(VISUAL_VARIANTS[0], "k4"),
                   _rec(VISUAL_VARIANTS[2], "k5"),
                   _rec(VISUAL_VARIANTS[3], "k6")]
        labels = logical_assignment.group_by_title(records)
        self.assertEqual(len(labels), 1)
        # Most frequent spelling wins (the _3_ variant is what students use).
        display = next(iter(labels))
        self.assertEqual(display, VISUAL_VARIANTS[1])
        self.assertEqual(len(labels[display]["records"]), 6)

    def test_same_hash_two_names_merge(self):
        records = [_rec(HASH32_PAIR[0], "k1", "广州理工学院"),
                   _rec(HASH32_PAIR[1], "k2", "佛山大学"),
                   _rec(HASH32_PAIR[1], "k3", "广州理工学院")]
        labels = logical_assignment.group_by_title(records)
        self.assertEqual(len(labels), 1)
        display = next(iter(labels))
        self.assertEqual(display, HASH32_PAIR[1])
        self.assertEqual(labels[display]["schools"], {"广州理工学院", "佛山大学"})

    def test_matches_variant_records(self):
        records = [_rec(name, f"k{i}") for i, name in enumerate(VISUAL_VARIANTS)]
        labels = logical_assignment.group_by_title(records)
        display = next(iter(labels))
        key = logical_assignment.logical_key(display, labels[display]["keys"])
        self.assertTrue(key.startswith("name:"))
        for record in records:
            self.assertTrue(logical_assignment.matches(record, key))

    def test_old_raw_title_key_still_resolves(self):
        records = [_rec(name, f"k{i}") for i, name in enumerate(VISUAL_VARIANTS)]
        labels = logical_assignment.group_by_title(records)
        old_key = "name:" + hashlib.sha256(VISUAL_VARIANTS[1].encode("utf-8")).hexdigest()
        resolved = logical_assignment.resolve(labels, old_key)
        self.assertIsNotNone(resolved)
        self.assertEqual(len(resolved[1]["records"]), 4)
        # matches() is per-record: the old key matches the record whose own
        # title minted it; the cross-variant case is resolve()'s job (above).
        self.assertTrue(logical_assignment.matches(records[1], old_key))
        self.assertFalse(logical_assignment.matches(
            _rec("视觉学习第二期_特征匹配与Qt界面_22集逐视频三题-d0001f6ffe", "kx"), old_key))

    def test_different_content_does_not_merge(self):
        records = [_rec("视觉学习第一期_C__处理一张图_39集逐视频三题-298ab982db", "k1"),
                   _rec("视觉学习第二期_特征匹配与Qt界面_22集逐视频三题-d0001f6ffe", "k2")]
        labels = logical_assignment.group_by_title(records)
        self.assertEqual(len(labels), 2)


class SchoolAliasTests(TestCase):
    def test_xinhua_variants_match_excluded(self):
        self.assertTrue(is_excluded("新华", "梁培杰"))
        self.assertTrue(is_excluded("广州新华", "梁培杰"))
        self.assertTrue(is_excluded("广州新华学院、", "梁培杰"))
        self.assertTrue(is_excluded("新华学院", "洪铭浩"))

    def test_school_one_is_not_an_alias(self):
        # 学校写成 "1" 的行不能靠归一硬认，须走数据清理；这里只锁定行为。
        self.assertFalse(is_excluded("1", "洪铭浩"))


class DayLabelTests(TestCase):
    def test_week_label_maps_to_day_number(self):
        self.assertEqual(display_day_label("day01", "第1周周一"), "第 1 天")
        self.assertEqual(display_day_label("day07", "第2周周一"), "第 7 天")
        self.assertEqual(display_day_label("day35", "第 35 天"), "第 35 天")
        self.assertEqual(display_day_label("day02", "第 2 天（自动分配，共 8 天）"), "第 2 天")

    def test_no_day_key_keeps_raw_label(self):
        self.assertEqual(display_day_label("", "第1周周二"), "第1周周二")
        self.assertEqual(display_day_label(None, ""), "")


class TestTitleTests(TestCase):
    def test_board_classifier(self):
        for name in ["111", "哈哈哈", "测试b", "v0.3.9真实无头联调",
                     "v0.5.0前后端联测作业", "B站短视频_两道客观题_测试用"]:
            self.assertTrue(is_test_title(name), name)
        for name in ["视觉学习第一期_C__处理一张图_39集逐视频三题-298ab982db",
                     "Codex课程完整实施手册_V11_第1周_自由安排_20261025-b0fb59c373",
                     "26级电子方向_逐视频作业_SC兼容_100分-55c8952342"]:
            self.assertFalse(is_test_title(name), name)

    def test_publish_gate_blocks_test_names_only(self):
        for name in ["1", "111", "哈哈哈", "测试b", "测试", "任务",
                     "v0.3.9真实无头联调", "v0.5.0前后端联测作业",
                     "StudyCheck_自检任务_导入自查提交_20261024-1d15d25b62"]:
            self.assertTrue(looks_like_test_name(name), name)
        for name in ["示例课", "软件测试技术", "视觉学习第一期_C__处理一张图_39集逐视频三题-298ab982db",
                     "Codex课程完整实施手册_V11_第1周_自由安排_20261025-b0fb59c373"]:
            self.assertFalse(looks_like_test_name(name), name)


class ImportedOptionsTests(TestCase):
    def test_dedups_variants_and_drops_test_titles(self):
        rows = [
            ("广州新华学院", VISUAL_VARIANTS[1], "2026-12-10T10:00:00+08:00"),
            ("广州理工学院", VISUAL_VARIANTS[1], "2026-12-09T10:00:00+08:00"),
            ("广州新华学院", VISUAL_VARIANTS[0], "2026-12-09T09:00:00+08:00"),
            ("广州理工学院", HASH32_PAIR[1], "2026-12-08T10:00:00+08:00"),
            ("佛山大学", HASH32_PAIR[1], "2026-12-08T09:00:00+08:00"),
            ("广州理工学院", HASH32_PAIR[0], "2026-12-07T10:00:00+08:00"),
            ("广州新华学院", "v0.3.9真实无头联调", "2026-12-10T11:00:00+08:00"),
            ("广州新华学院", "111", "2026-12-10T12:00:00+08:00"),
        ]
        options = _imported_options(rows, "", None, set())
        self.assertEqual(options, [VISUAL_VARIANTS[1], HASH32_PAIR[1]])

    def test_archived_test_board_hides_formal_looking_title(self):
        BoardSetting.objects.create(
            board_key="h:298ab982db|day01", board_label="视觉学习第一期",
            kind=BoardSetting.Kind.TEST, archived=True)
        rows = [("广州新华学院", VISUAL_VARIANTS[0], "2026-12-10T10:00:00+08:00")]
        test_norms = {"h:298ab982db"}
        self.assertEqual(_imported_options(rows, "", None, test_norms), [])


class StudentOptionsExclusionTests(TestCase):
    def test_progress_student_dropdown_excludes_exited(self):
        users = get_user_model().objects
        teacher = users.create_user("s3_teacher", password="<redacted>")
        teacher.profile.role = Profile.Role.TEACHER
        teacher.profile.school_name = "广州新华学院"
        teacher.profile.save(update_fields=["role", "school_name"])
        for username, name, school in [
                ("s3_exit1", "梁培杰", "广州新华学院"),
                ("s3_exit2", "盘梓茵", "广州航海学院"),
                ("s3_keep", "学生甲", "广州新华学院")]:
            user = users.create_user(username, password="<redacted>")
            user.profile.role = Profile.Role.STUDENT
            user.profile.student_name = name
            user.profile.school_name = school
            user.profile.save()
        self.client.force_login(teacher)
        response = self.client.get(reverse("teacher-homework-progress"))
        self.assertEqual(response.status_code, 200)
        names = {item.student_name for item in response.context["student_options"]}
        self.assertNotIn("梁培杰", names)
        self.assertNotIn("盘梓茵", names)
        self.assertIn("学生甲", names)


class PublishGateTests(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.teacher = users.create_user("s3_md_teacher", password="<redacted>")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=["role"])
        self.student = users.create_user("s3_md_student", password="<redacted>")
        self.student.profile.role = Profile.Role.STUDENT
        self.student.profile.student_name = "学生甲"
        self.student.profile.school_name = "示例学校"
        self.student.profile.save(update_fields=["role", "student_name", "school_name"])
        self.client.force_login(self.teacher)

    def _approved_item(self, title):
        item = MarkdownLibraryItem.objects.create(
            title=title, source_markdown="# t\n", source_filename="t.md",
            source_sha256="0" * 64, status=MarkdownLibraryItem.Status.APPROVED,
            created_by=self.teacher)
        return item

    def test_publish_blocks_test_title(self):
        item = self._approved_item("111")
        response = self.client.post(
            reverse("teacher-md-library-publish", args=[item.id]),
            {"school_name": "示例学校", "student_ids": [str(self.student.profile.id)]})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Assignment.objects.count(), 0)

    def test_publish_allows_formal_title(self):
        item = self._approved_item("示例课")
        response = self.client.post(
            reverse("teacher-md-library-publish", args=[item.id]),
            {"school_name": "示例学校", "student_ids": [str(self.student.profile.id)]})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Assignment.objects.count(), 1)


def _lineage_student(episodes, baseline_count=0, calibration_count=0):
    return {
        "lineage_id": "26-TEST-001:x", "student_id": "26-TEST-001",
        "name": "学生甲", "school": "广州新华学院", "group": "测试组",
        "target_count": len(episodes), "baseline_count": baseline_count,
        "sheet_baseline_credit": {"count": calibration_count},
        "episodes": episodes, "basis": "test", "review_required": False,
    }


class EvidenceCompletionTests(TestCase):
    def test_calibration_only_counts_as_calibrated_not_completed(self):
        # 3 集目标、校准底数 3、没有任何单集证据：规划进度 3，证据 0。
        student = _lineage_student(
            [{"key": "ep1"}, {"key": "ep2"}, {"key": "ep3"}],
            baseline_count=3, calibration_count=0)
        result = summarize_student_lineage(
            student, {"progress": {"courses": {}}}, [])
        self.assertEqual(result["recognized_unique_count"], 3)
        self.assertEqual(result["evidence_unique_count"], 0)

    def test_episode_baseline_counts_as_evidence(self):
        # ep1 有单集基线来源：证据 1；校准另贴 2 集不进证据。
        student = _lineage_student(
            [{"key": "ep1", "baseline_source": True}, {"key": "ep2"}, {"key": "ep3"}],
            baseline_count=2, calibration_count=2)
        result = summarize_student_lineage(
            student, {"progress": {"courses": {}}}, [])
        self.assertEqual(result["recognized_unique_count"], 2)
        self.assertEqual(result["evidence_unique_count"], 1)

    def test_group_summary_splits_completed_and_calibrated(self):
        rows = [
            {"target_video_count": 10, "recognized_unique_count": 8,
             "evidence_unique_count": 0, "measured_watch_count": 0,
             "filled_count": 0, "submitted_video_count": 0, "pacing": {}},
            {"target_video_count": 10, "recognized_unique_count": 8,
             "evidence_unique_count": 6, "measured_watch_count": 4,
             "filled_count": 0, "submitted_video_count": 2, "pacing": {}},
        ]
        summary = _summarize_group("g1", "测试组", "广州新华学院", rows, 2)
        self.assertEqual(summary["target"], 20)
        self.assertEqual(summary["completed"], 6)
        self.assertEqual(summary["calibrated_completed"], 10)
        self.assertEqual(summary["remaining"], 14)
        self.assertEqual(summary["completion_rate"], 30)
        self.assertEqual(summary["watched"], 4)
        self.assertEqual(summary["submitted"], 2)

    def test_group_summary_falls_back_without_evidence_field(self):
        rows = [{"target_video_count": 5, "recognized_unique_count": 3,
                 "measured_watch_count": 0, "filled_count": 0,
                 "submitted_video_count": 0, "pacing": {}}]
        summary = _summarize_group("g1", "测试组", "广州新华学院", rows, 1)
        self.assertEqual(summary["completed"], 3)
        self.assertEqual(summary["calibrated_completed"], 0)
