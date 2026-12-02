"""Teacher approval UI only: receiver/API ledger contract is tested separately."""

import tempfile
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard import resubmit_store


class TeacherResubmitTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ledger = Path(self.tmp.name) / "review.sqlite3"
        self.override = self.settings(REVIEW_DATABASE_PATH=self.ledger)
        self.override.enable()
        self.addCleanup(self.override.disable)
        resubmit_store.init_tables(self.ledger)
        model = get_user_model()
        self.teacher = model.objects.create_user("resubmit_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))
        self.student = model.objects.create_user("resubmit_student", password="ExamplePass2026!")
        self.request = resubmit_store.create_request(
            self.ledger, student_name="张三", school_name="示例学校",
            markdown_sha256="a" * 64, video_id="L001", day_key="Day01",
            assignment_key="A-1", window_seconds=1200, reason="超过时限",
            client_request_id="client-one",
            answer_snapshot={"answers": {"q1": "原先保存的答案"}, "attachments": {}, "saved_at": "2026-10-28"},
        )

    def test_teacher_can_approve_and_student_cannot(self):
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(reverse("teacher-resubmit-requests")).status_code, 403)
        self.client.force_login(self.teacher)
        page = self.client.get(reverse("teacher-resubmit-requests"))
        self.assertContains(page, "张三")
        self.assertContains(page, "超过时限")
        self.assertContains(page, "原先保存的答案")
        decision_url = reverse("teacher-resubmit-decide", args=[self.request["request_id"]])
        self.assertEqual(self.client.post(decision_url, {"decision": "approved", "teacher_note": "允许补做"}).status_code, 302)
        approved = resubmit_store.student_status(self.ledger, student_name="张三", school_name="示例学校",
                                                 markdown_sha256="a" * 64, video_id="L001", day_key="Day01")
        self.assertEqual(approved["status"], "approved")
        self.assertEqual(approved["window_index"], 2)
        self.assertGreater(approved["grant_expires_at"], approved["grant_started_at"])

    def test_teacher_sees_later_submission_difference(self):
        with closing(sqlite3.connect(self.ledger)) as conn:
            conn.execute("""CREATE TABLE review_results (
                school_name TEXT, student_name TEXT, learning_day_key TEXT,
                updated_at TEXT, checked_at TEXT, score REAL, extra_json TEXT)""")
            conn.execute("INSERT INTO review_results VALUES (?, ?, ?, ?, ?, ?, ?)", (
                "示例学校", "张三", "Day01", "2026-10-28T12:00:00", "2026-10-28T12:00:00", 82,
                json.dumps({"answer_window_evidence": [{
                    "video_id": "L001", "markdown_sha256": "a" * 64,
                    "timing_status": "teacher_approved", "changed_fields": ["q1"],
                    "before_field_count": 1, "after_field_count": 2,
                }]}),
            ))
            conn.commit()
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-resubmit-requests"))
        self.assertContains(response, "修改的题目")
        self.assertContains(response, "q1")
        self.assertContains(response, "82")
