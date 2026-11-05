# -*- coding: utf-8 -*-
"""v0.6.0 新增能力测试：提醒范围、数据看板、退回补做。"""

import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard.analytics import build_analytics
from dashboard.models import Assignment, StudentGroup, StudentNotification, TeacherFeedback
from dashboard.tests import add_review, create_review_database


class _Base(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.review_db = Path(self.tmp.name) / "review_results.sqlite3"
        create_review_database(self.review_db)
        with closing(sqlite3.connect(self.review_db)) as conn:
            conn.execute("ALTER TABLE review_results ADD COLUMN student_id TEXT NOT NULL DEFAULT ''")
            conn.execute(
                """
                CREATE TABLE submissions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    submission_id TEXT NOT NULL UNIQUE,
                    version INTEGER NOT NULL,
                    parent_submission_id TEXT NOT NULL DEFAULT '',
                    content_sha256 TEXT NOT NULL,
                    status TEXT NOT NULL,
                    received_at TEXT NOT NULL,
                    review_result_id INTEGER,
                    school_name TEXT NOT NULL,
                    assignment_key TEXT NOT NULL,
                    student_id TEXT NOT NULL
                )
                """
            )
            conn.commit()
        overrides = self.settings(REVIEW_DATABASE_PATH=self.review_db)
        overrides.enable()
        self.addCleanup(overrides.disable)

        user_model = get_user_model()
        self.teacher = user_model.objects.create_user("v060_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))

        self.student_a = user_model.objects.create_user("v060_stu_a", password="ExamplePass2026!")
        self.student_a.profile.role = Profile.Role.STUDENT
        self.student_a.profile.school_name = "示例学校"
        self.student_a.profile.student_name = "张三"
        self.student_a.profile.save()

        self.student_b = user_model.objects.create_user("v060_stu_b", password="ExamplePass2026!")
        self.student_b.profile.role = Profile.Role.STUDENT
        self.student_b.profile.school_name = "示例学校"
        self.student_b.profile.student_name = "李四"
        self.student_b.profile.save()

        self.foreign = user_model.objects.create_user("v060_stu_foreign", password="ExamplePass2026!")
        self.foreign.profile.role = Profile.Role.STUDENT
        self.foreign.profile.school_name = "外地学校"
        self.foreign.profile.student_name = "王五"
        self.foreign.profile.save()

        self.assignment = Assignment.objects.create(
            title="光学作业",
            school_name="示例学校",
            audience="一班",
            status=Assignment.Status.PUBLISHED,
            created_by=self.teacher,
        )
        add_review(
            self.review_db,
            assignment_key=self.assignment.assignment_id,
            assignment_name=self.assignment.title,
            student_name="张三",
            school_name="示例学校",
        )


class ReminderScopeTests(_Base):
    def test_reminder_never_crosses_schools(self):
        self.client.force_login(self.teacher)
        self.client.post(
            reverse("teacher-reminder-send"),
            data={"assignment": self.assignment.assignment_id, "audience": "all", "message": "请尽快提交"},
        )
        targets = set(StudentNotification.objects.values_list("target_school_name", "target_student_name"))
        self.assertIn(("示例学校", "张三"), targets)
        self.assertIn(("示例学校", "李四"), targets)
        self.assertNotIn(("外地学校", "王五"), targets)
        self.assertEqual(len(targets), 2)

    def test_reminder_respects_target_groups(self):
        group = StudentGroup.objects.create(name="竞赛组", school_name="示例学校", created_by=self.teacher)
        group.members.add(self.student_a.profile)
        self.assignment.target_groups.add(group)

        self.client.force_login(self.teacher)
        self.client.post(
            reverse("teacher-reminder-send"),
            data={"assignment": self.assignment.assignment_id, "audience": "all", "message": "竞赛组提醒"},
        )
        targets = set(StudentNotification.objects.values_list("target_school_name", "target_student_name"))
        self.assertEqual(targets, {("示例学校", "张三")})

    def test_operations_context_reports_scope(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-reminders") + "?assignment=" + self.assignment.assignment_id)
        operations = response.context["operations"]
        self.assertEqual(operations["roster_scope"]["mode"], "school")
        self.assertEqual(operations["roster_total"], 2)


class AnalyticsTests(_Base):
    def test_local_md_assignment_is_selectable_and_counted(self):
        add_review(
            self.review_db, assignment_key="local-course-md",
            assignment_name="本地导入课程", student_name="未建号同学",
            school_name="示例学校",
        )
        payload = build_analytics(assignment_key="local-course-md")
        self.assertIn("local-course-md", {item["key"] for item in payload["options"]["assignments"]})
        self.assertIn("未建号同学", {item["name"] for item in payload["students"]})
        self.assertEqual(payload["summary"]["submitted_count"], 1)
        self.assertTrue(any(item["assignment_key"] == "local-course-md" for item in payload["assignments"]))

    def setUp(self):
        super().setUp()
        self.group = StudentGroup.objects.create(name="一班", school_name="示例学校", created_by=self.teacher)
        self.group.members.add(self.student_a.profile)
        self.assignment.target_groups.add(self.group)

    def test_dashboard_renders_and_requires_teacher_role(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-analytics"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "数据看板")

        self.client.force_login(self.student_a)
        self.assertEqual(self.client.get(reverse("teacher-analytics")).status_code, 403)

    def test_api_filters_by_assignment_and_group(self):
        second = Assignment.objects.create(
            title="力学作业", school_name="示例学校", status=Assignment.Status.PUBLISHED, created_by=self.teacher
        )
        add_review(
            self.review_db,
            assignment_key=second.assignment_id,
            assignment_name=second.title,
            student_name="李四",
            school_name="示例学校",
        )

        self.client.force_login(self.teacher)
        all_data = self.client.get(reverse("teacher-api-analytics")).json()["data"]
        self.assertEqual({row["title"] for row in all_data["assignments"]}, {"光学作业", "力学作业"})

        one = self.client.get(
            reverse("teacher-api-analytics") + "?assignment=" + self.assignment.assignment_id
        ).json()["data"]
        self.assertEqual(one["filters"]["assignment_key"], self.assignment.assignment_id)
        self.assertEqual(one["summary"]["record_count"], 1)
        self.assertEqual({row["name"] for row in one["students"]}, {"张三"})

        grouped = self.client.get(
            reverse("teacher-api-analytics") + "?group=%s" % self.group.pk
        ).json()["data"]
        self.assertEqual(grouped["filters"]["group_id"], str(self.group.pk))
        self.assertEqual({row["name"] for row in grouped["students"]}, {"张三"})

    def test_summary_uses_percent_scale(self):
        payload = build_analytics(assignment_key=self.assignment.assignment_id)
        self.assertEqual(payload["summary"]["target_count"], 1)
        self.assertEqual(payload["summary"]["submitted_count"], 1)
        self.assertEqual(payload["summary"]["completion_rate"], 100.0)


class RedoFeedbackTests(_Base):
    def _seed_submission(self):
        with closing(sqlite3.connect(self.review_db)) as conn:
            conn.execute("UPDATE review_results SET school_name = '示例学校', student_name = '张三', assignment_key = ?",
                         (self.assignment.assignment_id,))
            conn.execute(
                """
                INSERT INTO submissions (
                    submission_id, version, parent_submission_id, content_sha256,
                    status, received_at, review_result_id, school_name, assignment_key, student_id
                ) VALUES (?, 1, '', ?, 'received', ?, 1, '示例学校', ?, '张三@示例学校')
                """,
                ("sub-v060", "a" * 64, "2026-10-21T10:00:00+00:00", self.assignment.assignment_id),
            )
            conn.commit()

    def test_return_sets_redo_window(self):
        self._seed_submission()
        self.client.force_login(self.teacher)
        response = self.client.post(
            reverse("teacher-api-submission-feedback", args=("sub-v060",)),
            data=json.dumps({
                "decision": "returned",
                "comment": "第 2 题结论写反了，改完再交",
                "expected_version": 1,
                "redo_deadline_at": "2026-10-30",
                "redo_max_attempts": 2,
                "redo_note": "重点改第 2 题",
                "answer_window_extra_minutes": 20,
            }),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertTrue(body["redo_allowed"])
        self.assertTrue(body["redo_deadline_at"])
        self.assertEqual(body["redo_max_attempts"], 2)
        self.assertEqual(body["answer_window_extra_minutes"], 20)

        feedback = TeacherFeedback.objects.get()
        self.assertTrue(feedback.redo_allowed)
        self.assertIsNotNone(feedback.redo_deadline_at)
        self.assertEqual(feedback.redo_note, "重点改第 2 题")

    def test_approved_feedback_clears_redo(self):
        self._seed_submission()
        self.client.force_login(self.teacher)
        response = self.client.post(
            reverse("teacher-api-submission-feedback", args=("sub-v060",)),
            data=json.dumps({"decision": "approved", "teacher_score": 92, "ai_weight_percent": 0,
                             "expected_version": 1}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(response.json()["redo_allowed"])
        self.assertEqual(response.json()["final_score"], 92)
