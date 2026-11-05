# -*- coding: utf-8 -*-
"""作业名归并与跨校跟进的回归测试。

线上实测（2026-10-27）：
  自检任务 A：16 人 / 6 校
  自检任务 A_1_：4 人 / 2 校〈同一份作业的副本写法〉

教师按其中一个名字查只能看到一半人。这组测试把归并规则和跨校聚合固定下来。
"""

import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard import assignment_names
from dashboard.models import Assignment
from dashboard.tests import add_review, create_review_database

# 线上真实存在的几组名字
SELF_CHECK = "StudyCheck_自检任务_导入自查提交_20261024-1d15d25b62"
SELF_CHECK_COPY = "StudyCheck_自检任务_导入自查提交_20261024_1_-1d15d25b62"
CODEX_ENTRY = "StudyCheck_03_Codex快速入门学习任务-dd2af61ca3"
CODEX_ENTRY_COPY = "StudyCheck_03_Codex快速入门学习任务_1_-dd2af61ca3"
V11_WEEK1 = "Codex课程完整实施手册_V11_第1周_自由安排_20261025-b0fb59c373"


class AssignmentNameNormalizationTests(SimpleTestCase):
    def test_copy_variants_of_same_content_are_merged(self):
        self.assertEqual(assignment_names.normalize_assignment_name(SELF_CHECK),
                         assignment_names.normalize_assignment_name(SELF_CHECK_COPY))
        self.assertEqual(assignment_names.normalize_assignment_name(CODEX_ENTRY),
                         assignment_names.normalize_assignment_name(CODEX_ENTRY_COPY))

    def test_different_content_is_never_merged(self):
        """hash 不同就是不同作业，哪怕标题一模一样。"""
        a = "StudyCheck_02_英语基本句型学习任务-ce8d0e7bbe"
        b = "StudyCheck_02_英语基本句型学习任务-1111111111"
        self.assertNotEqual(assignment_names.normalize_assignment_name(a),
                            assignment_names.normalize_assignment_name(b))

    def test_variant_list_contains_both_spellings(self):
        pool = [SELF_CHECK, SELF_CHECK_COPY, CODEX_ENTRY]
        variants = assignment_names.variants_for(SELF_CHECK, pool)
        self.assertEqual(set(variants), {SELF_CHECK, SELF_CHECK_COPY})

    def test_variant_list_always_contains_input_name(self):
        variants = assignment_names.variants_for("从未出现过的作业-abcdef1234", [SELF_CHECK])
        self.assertEqual(variants, ["从未出现过的作业-abcdef1234"])


class CrossSchoolFollowUpTests(TestCase):
    """同一份作业跨多所学校时，选一个作业名要把所有学校和所有副本都带出来。"""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.review_db = Path(temp.name) / "reviews.db"
        create_review_database(self.review_db)
        override = self.settings(REVIEW_DATABASE_PATH=self.review_db)
        override.enable()
        self.addCleanup(override.disable)

        User = get_user_model()
        self.admin = User.objects.create_user("admin", password="x")
        self.admin.profile.role = Profile.Role.ADMIN
        self.admin.profile.school_name = ""
        self.admin.profile.save()

        self.teacher = User.objects.create_user("teacher", password="x")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.school_name = "甲学院"
        self.teacher.profile.save()

        for index, (school, name) in enumerate([
            ("甲学院", "学生甲"), ("甲学院", "学生乙"), ("甲学院", "学生丙"),
            ("乙学院", "学生丁"), ("乙学院", "学生戊"),
        ]):
            user = User.objects.create_user(f"student{index}", password="x")
            user.profile.school_name = school
            user.profile.student_name = name
            user.profile.save()

        # 甲学院 3 人在主名字下，乙学院 2 人在副本名字下——正是线上的拆分形态。
        for name in ("学生甲", "学生乙", "学生丙"):
            add_review(self.review_db, school_name="甲学院", student_name=name,
                       assignment_name=SELF_CHECK, assignment_key=f"k-{name}")
        for name in ("学生丁", "学生戊"):
            add_review(self.review_db, school_name="乙学院", student_name=name,
                       assignment_name=SELF_CHECK_COPY, assignment_key=f"k-{name}")

        self.url = reverse("teacher-api-imported-homework-progress")

    def test_one_name_brings_in_copies_and_all_schools(self):
        self.client.force_login(self.admin)
        payload = self.client.get(self.url, {"assignment_name": SELF_CHECK}).json()

        self.assertEqual(payload["total"], 5)
        self.assertEqual(payload["summary"]["school_count"], 2)
        self.assertEqual(payload["summary"]["merged_name_count"], 2)
        self.assertEqual({row["school_name"] for row in payload["school_summaries"]}, {"甲学院", "乙学院"})
        self.assertEqual(payload["summary"]["submitted"], 5)
        self.assertEqual(set(payload["name_variants"]), {SELF_CHECK, SELF_CHECK_COPY})

    def test_teacher_still_only_sees_own_school(self):
        """跨校合并不等于放开权限：普通教师仍看不到别的学校。"""
        self.client.force_login(self.teacher)
        payload = self.client.get(self.url, {"assignment_name": SELF_CHECK}).json()
        self.assertEqual(payload["total"], 3)
        self.assertEqual({row["school_name"] for row in payload["school_summaries"]}, {"甲学院"})

    def test_teacher_cannot_read_other_school_by_param(self):
        self.client.force_login(self.teacher)
        blocked = self.client.get(self.url, {"assignment_name": SELF_CHECK, "school_name": "乙学院"})
        self.assertEqual(blocked.status_code, 403)


class PublishedAssignmentNameJoinTests(TestCase):
    """已发布作业要靠「下发给客户端的作业名」接上提交，而不是作业公开编号。"""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.review_db = Path(temp.name) / "reviews.db"
        create_review_database(self.review_db)
        override = self.settings(REVIEW_DATABASE_PATH=self.review_db)
        override.enable()
        self.addCleanup(override.disable)

        User = get_user_model()
        self.teacher = User.objects.create_user("teacher", password="x")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.school_name = "示例学校"
        self.teacher.profile.save()

        self.student = User.objects.create_user("student", password="x")
        self.student.profile.school_name = "示例学校"
        self.student.profile.student_name = "学生甲"
        self.student.profile.save()

        self.assignment = Assignment.objects.create(
            title="第一周课程作业", school_name="示例学校", created_by=self.teacher,
            status=Assignment.Status.PUBLISHED, assignment_id="A-111122223333",
            source_filename="Codex课程完整实施手册_V11_第1周.md",
        )
        self.url = reverse("teacher-api-homework-progress")

    def test_submission_is_matched_by_source_filename(self):
        # 学生端上报的 key 是本机 hash，与公开编号无关。
        add_review(self.review_db, school_name="示例学校", student_name="学生甲",
                   assignment_name="Codex课程完整实施手册_V11_第1周",
                   assignment_key="58ae7858d5")
        self.client.force_login(self.teacher)
        payload = self.client.get(self.url, {"assignment_ids": str(self.assignment.pk)}).json()
        item = payload["items"][0]

        self.assertEqual(item["submitted"], 1)
        self.assertEqual(item["assignments"][0]["status"], "pending_review")

    def test_public_assignment_json_is_not_ascii_escaped(self):
        """中文正文不能转义成 \\uXXXX：那会让 25 万字的作业膨胀一倍多，弱网直接超时。"""
        self.assignment.source_markdown = "第一周课程正文" * 200
        self.assignment.save()
        response = self.client.get("/api/assignments/",
                                   {"student_id": "学生甲", "school_name": "示例学校"})
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8")
        self.assertIn("第一周课程正文", body)
        self.assertNotIn("\\u7b2c", body)

    def test_unrelated_assignment_name_does_not_match(self):
        add_review(self.review_db, school_name="示例学校", student_name="学生甲",
                   assignment_name="完全不相干的作业-9999999999", assignment_key="58ae7858d5")
        self.client.force_login(self.teacher)
        payload = self.client.get(self.url, {"assignment_ids": str(self.assignment.pk)}).json()
        item = payload["items"][0]

        self.assertEqual(item["submitted"], 0)
        self.assertEqual(item["assignments"][0]["status"], "not_submitted")

    def test_ambiguous_title_is_not_used_to_join(self):
        """两份作业同名时不能用名字接提交，否则会串数据。"""
        other = Assignment.objects.create(
            title="第一周Codex课程作业", school_name="示例学校", created_by=self.teacher,
            status=Assignment.Status.PUBLISHED, assignment_id="A-444455556666",
            source_filename="另一份材料.md",
        )
        self.assignment.title = "第一周Codex课程作业"
        self.assignment.save()
        add_review(self.review_db, school_name="示例学校", student_name="学生甲",
                   assignment_name="第一周Codex课程作业", assignment_key="58ae7858d5")
        self.client.force_login(self.teacher)
        payload = self.client.get(self.url, {"assignment_ids": f"{self.assignment.pk},{other.pk}"}).json()

        for item in payload["items"]:
            for detail in item["assignments"]:
                self.assertEqual(detail["status"], "not_submitted")
        # 记录不该凭空消失，而是出现在「有提交但没归到这份作业」的提示里。
        # 两份同名作业共用一个提示，附上候选作业，避免同一件事报两遍。
        self.assertEqual(len(payload["out_of_roster"]), 1)
        self.assertEqual(len(payload["out_of_roster"][0]["assignment_ids"]), 2)
        self.assertTrue(payload["out_of_roster"][0]["matched_by_name_only"])
