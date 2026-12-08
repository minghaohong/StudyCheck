"""Teacher resubmit page under the owner policy: no pickup step.

2026-11-05 owner policy: grants are active immediately on approval, for
every client version. A v2 request is therefore auto-approved at once and
the teacher page shows it as counting down, never as waiting for pickup.
"""

import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard import resubmit_store


class TeacherResubmitPickupTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ledger = Path(self.tmp.name) / "review.sqlite3"
        self.override = self.settings(REVIEW_DATABASE_PATH=self.ledger)
        self.override.enable()
        self.addCleanup(self.override.disable)
        resubmit_store.init_tables(self.ledger)
        model = get_user_model()
        self.teacher = model.objects.create_user("pickup_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))
        self.request = resubmit_store.create_request(
            self.ledger, student_name="张三", school_name="示例学校",
            markdown_sha256="a" * 64, video_id="L001", day_key="Day01",
            assignment_key="A-1", window_seconds=1200, reason="超过时限",
            client_request_id="client-pickup",
            client_api_version=resubmit_store.CLIENT_API_PICKUP,
        )

    def test_v2_request_is_approved_and_counting_immediately(self):
        # No pickup step: the v2 request is already approved with a live window.
        self.assertEqual(self.request["status"], "approved")
        self.assertEqual(self.request["grant_state"], resubmit_store.GRANT_ACTIVE)
        self.assertFalse(self.request["needs_activation"])
        self.assertGreater(self.request["grant_started_at"], 0)
        self.assertGreater(self.request["grant_expires_at"],
                           self.request["grant_started_at"])

        self.client.force_login(self.teacher)
        page = self.client.get(reverse("teacher-resubmit-requests"), {"state": "approved"})
        self.assertContains(page, "已批准·计时中")
        self.assertNotContains(page, "已批准·待学生领取")

        # A second decide on the same request changes nothing (the view swallows
        # ALREADY_DECIDED and redirects); the window is not reset or doubled.
        decision_url = reverse("teacher-resubmit-decide", args=[self.request["request_id"]])
        self.assertEqual(
            self.client.post(decision_url, {"decision": "approved", "teacher_note": "允许补做"}).status_code, 302
        )
        approved = resubmit_store.student_status(
            self.ledger, student_name="张三", school_name="示例学校",
            markdown_sha256="a" * 64, video_id="L001", day_key="Day01",
        )
        self.assertEqual(approved["grant_state"], resubmit_store.GRANT_ACTIVE)
        self.assertEqual(approved["grant_started_at"], self.request["grant_started_at"])
        self.assertEqual(approved["grant_expires_at"], self.request["grant_expires_at"])

        # Activating an already-active grant is idempotent: same window back.
        resubmit_store.activate_grant(
            self.ledger, request_id=self.request["request_id"], student_name="张三",
            school_name="示例学校", markdown_sha256="a" * 64, video_id="L001", day_key="Day01",
        )
        page = self.client.get(reverse("teacher-resubmit-requests"), {"state": "approved"})
        self.assertContains(page, "已批准·计时中")
