import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard.models import TeacherFeedback
from dashboard.tests import add_attachment, add_review, create_review_database


class TeacherSubmissionApiTests(TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.review_database_path = Path(self.temporary_directory.name) / "reviews.sqlite3"
        self.submission_files_dir = Path(self.temporary_directory.name) / "files"
        self.submission_files_dir.mkdir()
        create_review_database(self.review_database_path)
        with closing(sqlite3.connect(self.review_database_path)) as connection:
            connection.execute("ALTER TABLE review_results ADD COLUMN student_id TEXT NOT NULL DEFAULT ''")
            connection.execute(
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
            connection.commit()

        self.v1_record = add_review(
            self.review_database_path,
            summary="第一次提交",
            updated_at="2026-10-10T08:00:00+08:00",
            status="warning",
            issues=[{"level": "warning", "message": "需要补图", "location": "题1"}],
        )
        self.v2_record = add_review(
            self.review_database_path,
            summary="第二次提交",
            updated_at="2026-10-10T09:00:00+08:00",
            status="passed",
        )
        with closing(sqlite3.connect(self.review_database_path)) as connection:
            connection.execute("UPDATE review_results SET student_id = 'stu-001'")
            connection.executemany(
                """
                INSERT INTO submissions (
                    submission_id, version, parent_submission_id, content_sha256,
                    status, received_at, review_result_id, school_name,
                    assignment_key, student_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    ("sub-v1", 1, "", "1" * 64, "received", "2026-10-10T08:00:00+08:00", self.v1_record, "示例学校", "optics-01", "stu-001"),
                    ("sub-v2", 2, "sub-v1", "2" * 64, "received", "2026-10-10T09:00:00+08:00", self.v2_record, "示例学校", "optics-01", "stu-001"),
                ],
            )
            connection.commit()

        self.attachment_id = add_attachment(
            self.review_database_path,
            self.v2_record,
            original_name="作业证据.png",
        )
        self.settings_override = self.settings(
            REVIEW_DATABASE_PATH=self.review_database_path,
            SUBMISSION_FILES_DIR=self.submission_files_dir,
        )
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)

        self.teacher = get_user_model().objects.create_user("api_teacher", password="test-pass")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.student_name = "廖一涵"
        self.teacher.profile.save(update_fields=("role", "student_name"))
        self.admin = get_user_model().objects.create_user("api_admin", password="test-pass", is_staff=True)
        self.student = get_user_model().objects.create_user("api_student", password="test-pass")

    def test_list_is_paginated_filtered_and_uses_stable_submission_id(self):
        self.client.force_login(self.teacher)
        response = self.client.get(
            reverse("teacher-api-submissions"),
            {
                "school": "示例",
                "student": "张",
                "assignment": "光学",
                "learning_day": "第 1 天",
                "status": "passed",
                "page_size": 10,
            },
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["page"], 1)
        self.assertEqual(payload["page_size"], 10)
        self.assertEqual(payload["items"][0]["submission_id"], "sub-v2")
        self.assertEqual(payload["items"][0]["version"], 2)

    def test_detail_contains_attachments_ai_evidence_and_feedback_state(self):
        TeacherFeedback.objects.create(
            review_record_id=self.v2_record,
            submission_id="sub-v2",
            student_id="stu-001",
            assignment_key="optics-01",
            school_name="示例学校",
            student_name="张三",
            assignment_name="光学作业",
            decision="note",
            comment="注意格式",
            reviewer=self.teacher,
        )
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-api-submission-detail", args=("sub-v2",)))
        self.assertEqual(response.status_code, 200)
        submission = response.json()["submission"]
        self.assertEqual(submission["submission_id"], "sub-v2")
        self.assertEqual(submission["ai_evidence"]["status"], "passed")
        self.assertEqual(submission["teacher_status"], "note")
        self.assertEqual(submission["teacher_note"], "注意格式")
        self.assertEqual(submission["teacher_reviewer"], "廖一涵")
        self.assertTrue(submission["teacher_updated_at"])
        self.assertEqual(submission["attachments"][0]["name"], "作业证据.png")
        self.assertIn(str(self.attachment_id), submission["attachments"][0]["url"])

    def test_versions_returns_complete_immutable_chain(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("teacher-api-submission-versions", args=("sub-v2",)))
        self.assertEqual(response.status_code, 200)
        items = response.json()["items"]
        self.assertEqual([item["version"] for item in items], [1, 2])
        self.assertEqual(items[1]["parent_submission_id"], "sub-v1")
        self.assertEqual(items[0]["content_sha256"], "1" * 64)

    def test_feedback_validates_return_comment_and_expected_version(self):
        self.client.force_login(self.teacher)
        url = reverse("teacher-api-submission-feedback", args=("sub-v2",))
        missing_comment = self.client.post(
            url,
            data=json.dumps({"decision": "returned", "comment": "", "expected_version": 2}),
            content_type="application/json",
        )
        self.assertEqual(missing_comment.status_code, 400)
        self.assertEqual(missing_comment.json()["error"], "returned_comment_required")
        conflict = self.client.post(
            url,
            data=json.dumps({"decision": "approved", "expected_version": 1}),
            content_type="application/json",
        )
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()["current_version"], 2)
        accepted = self.client.post(
            url,
            data=json.dumps({"decision": "returned", "comment": "请补充过程", "expected_version": 2}),
            content_type="application/json",
        )
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(accepted.json()["teacher_status"], "returned")
        self.assertEqual(accepted.json()["teacher_note"], "请补充过程")
        self.assertEqual(accepted.json()["teacher_reviewer"], "廖一涵")
        self.assertEqual(accepted.json()["submission_version"], 2)
        feedback = TeacherFeedback.objects.get()
        self.assertEqual(feedback.submission_id, "sub-v2")
        self.assertEqual(feedback.override_status, "returned_for_revision")

    def test_teacher_can_set_absolute_score_without_ai_weight(self):
        self.client.force_login(self.teacher)
        response = self.client.post(
            reverse("teacher-api-submission-feedback", args=("sub-v2",)),
            data=json.dumps({
                "decision": "approved",
                "teacher_score": 93,
                "ai_weight_percent": 0,
                "expected_version": 2,
            }),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["teacher_score"], 93)
        self.assertEqual(payload["ai_weight_percent"], 0)
        self.assertEqual(payload["final_score"], 93)
        feedback = TeacherFeedback.objects.get()
        self.assertEqual(feedback.final_score, 93)

        detail = self.client.get(reverse("teacher-api-submission-detail", args=("sub-v2",)))
        self.assertEqual(detail.status_code, 200)
        submission = detail.json()["submission"]
        self.assertEqual(submission["teacher_score"], 93)
        self.assertEqual(submission["ai_weight_percent"], 0)
        self.assertEqual(submission["final_score"], 93)

    def test_teacher_page_has_weight_presets_and_score_preview(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("submission-detail", args=(self.v2_record,)))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "完全教师评分")
        self.assertContains(response, 'data-weight="0"')
        self.assertContains(response, "teacherScorePreview")

    def test_student_is_forbidden_and_anonymous_is_sent_to_login(self):
        endpoints = [
            reverse("teacher-api-submissions"),
            reverse("teacher-api-submission-detail", args=("sub-v2",)),
            reverse("teacher-api-submission-versions", args=("sub-v2",)),
        ]
        self.client.force_login(self.student)
        for endpoint in endpoints:
            self.assertEqual(self.client.get(endpoint).status_code, 403)
        feedback_url = reverse("teacher-api-submission-feedback", args=("sub-v2",))
        self.assertEqual(
            self.client.post(feedback_url, data="{}", content_type="application/json").status_code,
            403,
        )
        self.client.logout()
        self.assertEqual(self.client.get(endpoints[0]).status_code, 302)

    def test_unknown_submission_is_404(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-api-submission-detail", args=("missing",)))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"], "submission_not_found")
