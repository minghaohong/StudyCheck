# -*- coding: utf-8 -*-
"""学校写法不一致 / 作业标识分裂导致「交了但看不到」的回归测试。

背景：张智文称已交作业，教师端查不到。生产库里正式提交为 0 条，但学习档案
有两份、分属「广州工商学院」与「广州工商学院三水校区」。这组测试把当时的
几类断点固定下来，防止后续改动再把记录弄丢。
"""

import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard import school_identity
from dashboard.models import Assignment
from dashboard.progress import V11_FREE_FIRST_WEEK_MARKDOWN, V11_FREE_FIRST_WEEK_TITLE
from dashboard.tests import add_review, create_review_database


class SchoolNameNormalizationTests(SimpleTestCase):
    """归一化只处理无争议差异，不能把独立学院并进母体。"""

    def test_campus_spelling_is_treated_as_same_school(self):
        self.assertEqual(school_identity.match_strength("广州工商学院", "广州工商学院三水校区"), "prefix")
        self.assertEqual(school_identity.match_strength("广州工商学院", "广州工商学院（三水校区）"), "normalized")
        self.assertEqual(school_identity.match_strength("广州工商学院 ", "广州工商学院"), "exact")

    def test_independent_college_is_not_merged(self):
        self.assertIsNone(school_identity.match_strength("广州工商学院", "广州工商学院天河学院"))
        self.assertIsNone(school_identity.match_strength("广州工商学院", "广州工商学院附属实验学校"))

    def test_unrelated_schools_are_not_merged(self):
        self.assertIsNone(school_identity.match_strength("示例学校", "另一学校"))
        self.assertIsNone(school_identity.match_strength("", "另一学校"))

    def test_assignment_alias_drops_ambiguous_values(self):
        first = Assignment(pk=1, title="同名课程", assignment_id="a-1", source_filename="同名课程.md")
        second = Assignment(pk=2, title="同名课程", assignment_id="a-2", source_filename="另一份.md")
        aliases = school_identity.assignment_key_aliases([first, second], {"同名课程", "a-1", "a-2"})
        self.assertEqual(aliases[1][0], "a-1")
        self.assertNotIn("同名课程", aliases[1])
        self.assertEqual(aliases[2][0], "a-2")


class SchoolAliasProgressTests(TestCase):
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

        self.students = []
        for index in range(3):
            user = User.objects.create_user(f"student{index}", password="x")
            user.profile.school_name = "示例学校"
            user.profile.student_name = f"学生{index}"
            user.profile.save()
            self.students.append(user.profile)

        self.assignment = Assignment.objects.create(
            title="A", school_name="示例学校", created_by=self.teacher,
            status=Assignment.Status.PUBLISHED, assignment_id="a",
        )
        self.assigned_url = reverse("teacher-api-homework-progress")
        self.imported_url = reverse("teacher-api-imported-homework-progress")

    def _submission(self, school_name, student_name, assignment_key):
        with closing(sqlite3.connect(self.review_db)) as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS submissions (id INTEGER PRIMARY KEY, school_name TEXT, "
                "student_name TEXT, assignment_key TEXT, received_at TEXT, review_result_id INTEGER)"
            )
            connection.execute(
                "INSERT INTO submissions (school_name, student_name, assignment_key, received_at, review_result_id) "
                "VALUES (?, ?, ?, ?, NULL)",
                (school_name, student_name, assignment_key, "2026-10-27T09:00:00+08:00"),
            )
            connection.commit()

    def _detail(self, assignment_pk, student_name="学生0"):
        payload = self.client.get(self.assigned_url, {"assignment_ids": str(assignment_pk)}).json()
        student = next(item for item in payload["items"] if item["student_name"] == student_name)
        return next(item for item in student["assignments"] if item["assignment_id"] == assignment_pk), payload

    def test_submission_under_school_variant_is_visible_and_labelled(self):
        """账号写「示例学校」，记录落在「示例学校东校区」——以前显示未提交。"""
        self._submission("示例学校东校区", "学生0", "a")
        self.client.force_login(self.teacher)
        detail, payload = self._detail(self.assignment.pk)

        self.assertEqual(detail["status"], "pending_review")
        self.assertEqual(detail["matched_by"], "prefix")
        self.assertEqual(detail["matched_school_name"], "示例学校东校区")
        self.assertEqual(payload["summary"]["submitted"], 1)

    def test_independent_college_submission_stays_out(self):
        """独立学院不是同一所学校，不能因为同名就并进来。"""
        self._submission("示例学校附属实验学校", "学生0", "a")
        self.client.force_login(self.teacher)
        detail, payload = self._detail(self.assignment.pk)

        self.assertEqual(detail["status"], "not_submitted")
        self.assertIsNone(detail["matched_by"])
        self.assertEqual(len(payload["out_of_roster"]), 1)
        self.assertEqual(payload["out_of_roster"][0]["match_strength"], "none")

    def test_submission_under_source_filename_key_is_visible(self):
        """提交挂在 md 文件名而不是公开编号下时，不能算作未提交。"""
        self.assignment.source_filename = "课程A手册.md"
        self.assignment.save()
        self._submission("示例学校", "学生0", "课程A手册")
        self.client.force_login(self.teacher)
        detail, _ = self._detail(self.assignment.pk)

        self.assertEqual(detail["status"], "pending_review")
        self.assertEqual(detail["assignment_key"], "课程A手册")

    def test_exact_key_still_wins_over_alias(self):
        """两条记录同时存在时只认一条，不能把提交次数翻倍。"""
        self.assignment.source_filename = "课程A手册.md"
        self.assignment.save()
        self._submission("示例学校", "学生0", "a")
        self._submission("示例学校", "学生0", "课程A手册")
        self.client.force_login(self.teacher)
        detail, payload = self._detail(self.assignment.pk)

        self.assertEqual(detail["assignment_key"], "a")
        self.assertEqual(payload["summary"]["submitted"], 1)

    def test_imported_view_accepts_school_variant_filter(self):
        """按「示例学校」筛选时，也要能看到登记在「示例学校东校区」的同一批提交。"""
        add_review(self.review_db, school_name="示例学校东校区", student_name="学生0",
                   assignment_name="A", assignment_key="a")
        self.client.force_login(self.teacher)

        payload = self.client.get(self.imported_url,
                                  {"assignment_name": "A", "school_name": "示例学校"}).json()
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["items"][0]["school_name"], "示例学校东校区")

    def test_school_variant_does_not_break_scope_check(self):
        """学校写法扩展只覆盖同一所学校，别的学校仍然必须 403。"""
        self.client.force_login(self.teacher)
        blocked = self.client.get(self.imported_url,
                                  {"assignment_name": "A", "school_name": "另一学校"})
        self.assertEqual(blocked.status_code, 403)


class V11ProfileVisibilityTests(TestCase):
    """学习档案相关的可看见性：这是「我交了」申诉里最常见的一类。"""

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

        self.students = []
        for index in range(3):
            user = User.objects.create_user(f"student{index}", password="x")
            user.profile.school_name = "示例学校"
            user.profile.student_name = f"学生{index}"
            user.profile.save()
            self.students.append(user.profile)

        self.imported_url = reverse("teacher-api-imported-homework-progress")

    def _snapshot(self, completed_numbers, homework_numbers=()):
        items = {}
        for number in range(1, 134):
            items[str(number)] = {
                "video_number": number,
                "completed": number in completed_numbers,
                "homework_status": "completed" if number in homework_numbers else "not_started",
                "watch_summary": {
                    "effective_watch_ratio": 1.0, "max_position_ratio": 1.0,
                    "last_event_at": "2026-10-26 18:00:00" if number in completed_numbers else "",
                },
            }
        return {"progress": {"courses": {"c": {
            "markdown_path": f"C:/student/{V11_FREE_FIRST_WEEK_MARKDOWN}", "items": items,
        }}}}

    def _profile(self, school_name, student_name, snapshot, updated_at):
        with closing(sqlite3.connect(self.review_db)) as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS student_cloud_profiles "
                "(student_name TEXT, school_name TEXT, snapshot_json TEXT, updated_at TEXT)"
            )
            connection.execute("INSERT INTO student_cloud_profiles VALUES (?, ?, ?, ?)",
                               (student_name, school_name, json.dumps(snapshot, ensure_ascii=False), updated_at))
            connection.commit()

    def test_student_with_profile_but_no_submission_is_listed(self):
        """张智文场景：有档案、服务端没有任何正式提交。以前他完全不出现在页面上。"""
        add_review(self.review_db, school_name="示例学校", student_name="学生2",
                   assignment_name=V11_FREE_FIRST_WEEK_TITLE, assignment_key="v11-import")
        self._profile("示例学校", "学生0", self._snapshot({5, 7, 9}, {5, 7}), "2026-10-27T17:15:48+08:00")
        self.client.force_login(self.teacher)

        payload = self.client.get(self.imported_url, {"assignment_name": V11_FREE_FIRST_WEEK_TITLE}).json()

        # 同一张表里两种人都在：已提交的学生2，和只有实时进度、没提交的学生0。
        self.assertEqual(payload["total"], 2)
        self.assertEqual(payload["summary"]["submitted_students"], 1)
        self.assertEqual(payload["summary"]["progress_only_students"], 1)
        self.assertEqual(payload["summary"]["profile_without_submission"], 1)
        only = payload["profile_only"][0]
        self.assertEqual((only["student_name"], only["completed"]), ("学生0", 3))
        self.assertEqual(only["homework_filled_count"], 2)
        # 学生0 在 items 里也能直接看到：提交 0、实时完成 3。
        row = next(item for item in payload["items"] if item["student_name"] == "学生0")
        self.assertEqual(row["submitted"], 0)
        self.assertEqual(row["video"]["completed"], 3)
        # 两个进度条必须分开：学生端看到 3/121，服务端实收 0。
        self.assertEqual(row["progress_seen"]["percent"], round(100 * 3 / 121, 1))
        self.assertEqual(row["progress_submitted"]["percent"], 0.0)
        self.assertEqual(row["progress_submitted"]["done"], 0)
        submitted_row = next(item for item in payload["items"] if item["student_name"] == "学生2")
        self.assertEqual(submitted_row["progress_submitted"]["percent"], 100.0)
        self.assertEqual(submitted_row["progress_seen"]["percent"], None)   # 没有档案就是无数据，不是 0%

    def test_newer_variant_profile_is_used_when_two_spellings_exist(self):
        """两份档案分属两种学校写法时取更完整的一份，并注明档案写在哪个写法下。"""
        add_review(self.review_db, school_name="示例学校", student_name="学生0",
                   assignment_name=V11_FREE_FIRST_WEEK_TITLE, assignment_key="v11-import")
        self._profile("示例学校", "学生0", self._snapshot({1, 2}), "2026-10-26T23:27:55+08:00")
        self._profile("示例学校东校区", "学生0",
                      self._snapshot({1, 2, 3, 4, 5}, {1, 2, 3}), "2026-10-27T17:15:48+08:00")
        self.client.force_login(self.teacher)

        payload = self.client.get(self.imported_url, {"assignment_name": V11_FREE_FIRST_WEEK_TITLE}).json()
        video = payload["items"][0]["video"]

        self.assertEqual(video["status"], "synced")
        self.assertEqual(video["completed"], 5)
        self.assertEqual(video["profile_school_name"], "示例学校东校区")

    def test_same_student_two_school_spellings_is_one_row(self):
        """同一个人的两份档案分属同校两种写法时，只应出现一行。"""
        add_review(self.review_db, school_name="示例学校", student_name="学生2",
                   assignment_name=V11_FREE_FIRST_WEEK_TITLE, assignment_key="v11-import")
        self._profile("示例学校", "学生0", self._snapshot({1, 2}), "2026-10-26T23:27:55+08:00")
        self._profile("示例学校东校区", "学生0", self._snapshot({1, 2, 3}), "2026-10-27T17:15:48+08:00")
        self.client.force_login(self.teacher)

        payload = self.client.get(self.imported_url, {"assignment_name": V11_FREE_FIRST_WEEK_TITLE}).json()
        rows = [item for item in payload["items"] if item["student_name"] == "学生0"]

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["video"]["completed"], 3)          # 取更完整的那份
        self.assertEqual(len(rows[0]["school_aliases"]), 2)
        self.assertEqual(payload["summary"]["profile_without_submission"], 1)

    def test_profile_of_other_school_is_not_exposed(self):
        """档案可看见性仍受学校范围限制，不能因为同名就跨校看到。"""
        add_review(self.review_db, school_name="示例学校", student_name="学生0",
                   assignment_name=V11_FREE_FIRST_WEEK_TITLE, assignment_key="v11-import")
        self._profile("另一学校", "学生1", self._snapshot({1, 2, 3}), "2026-10-27T17:15:48+08:00")
        self.client.force_login(self.teacher)

        payload = self.client.get(self.imported_url, {"assignment_name": V11_FREE_FIRST_WEEK_TITLE}).json()
        self.assertEqual(payload["summary"]["profile_without_submission"], 0)
        self.assertEqual(payload["profile_only"], [])
