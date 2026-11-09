import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard.models import StudentGroup
from dashboard.progress import V11_FREE_FIRST_WEEK_TITLE
from dashboard.tests import add_review, create_review_database


class V11RosterProgressTests(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.review_db = Path(temp.name) / "reviews.db"
        create_review_database(self.review_db)
        override = self.settings(REVIEW_DATABASE_PATH=self.review_db)
        override.enable()
        self.addCleanup(override.disable)
        User = get_user_model()
        self.admin = User.objects.create_user("admin", password="x", is_staff=True)
        self.teacher = User.objects.create_user("teacher", password="x")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.school_name = "示例学校"
        self.teacher.profile.save()
        self.student = User.objects.create_user("student", password="x")
        self.student.profile.student_name = "吴奕枫"
        self.student.profile.school_name = "示例学校"
        self.student.profile.save()
        self.url = reverse("teacher-api-v11-group-progress")

    def _add_cloud(self):
        items = {
            str(number): {
                "video_number": number,
                "completed": number in (5, 7, 122),
                "homework_status": "completed" if number in (5, 7, 122) else "not_started",
                "watch_summary": {"effective_watch_ratio": 1, "max_position_ratio": 1},
            } for number in range(1, 134)
        }
        snapshot = {"progress": {"courses": {"v11": {
            "markdown_path": "C:/course/Codex课程完整实施手册_V11_第1周_自由安排_20261025-b0fb59c373.md",
            "items": items,
        }}}}
        with closing(sqlite3.connect(self.review_db)) as connection:
            connection.execute("CREATE TABLE student_cloud_profiles (student_name TEXT, school_name TEXT, snapshot_json TEXT, updated_at TEXT)")
            connection.execute("INSERT INTO student_cloud_profiles VALUES (?, ?, ?, ?)",
                               ("吴奕枫", "示例学校", json.dumps(snapshot, ensure_ascii=False), "2026-10-26T18:00:00+08:00"))
            connection.commit()

    def test_all_roster_and_missing_data(self):
        self.client.force_login(self.admin)
        result = self.client.get(self.url).json()
        self.assertEqual((result["total"], result["summary"]["unknown_students"]), (14, 14))
        self.assertIsNone(result["summary"]["progress_percent"])
        self.assertEqual(result["items"][0]["roster_number"], 2)
        self.assertEqual(result["items"][0]["submission_status"], "not_submitted")
        self.assertIsNone(result["items"][0]["video"]["completed"])
        self.assertEqual(self.client.get(self.url, {"cohort": "26计科"}).json()["total"], 2)
        self.assertEqual(len(self.client.get(self.url, {"page_size": 3, "page": 2}).json()["items"]), 3)

    def test_synced_cards_and_distinct_submission_attempts(self):
        self._add_cloud()
        add_review(self.review_db, school_name="示例学校", student_name="吴奕枫",
                   assignment_name=V11_FREE_FIRST_WEEK_TITLE, assignment_key="v11")
        with closing(sqlite3.connect(self.review_db)) as connection:
            connection.execute("CREATE TABLE submissions (id INTEGER PRIMARY KEY, school_name TEXT, student_name TEXT, assignment_key TEXT, received_at TEXT, review_result_id INTEGER)")
            for identifier in (1, 2):
                connection.execute("INSERT INTO submissions VALUES (?, ?, ?, ?, ?, NULL)",
                                   (identifier, "示例学校", "吴奕枫", "v11", f"2026-10-26T1{identifier}:00:00+08:00"))
            connection.commit()
        self.client.force_login(self.admin)
        result = self.client.get(self.url).json()
        item = next(row for row in result["items"] if row["student_name"] == "吴奕枫")
        self.assertEqual(item["video"]["completed_card_ids"], ["L005", "L007"])
        self.assertEqual(item["video"]["homework_filled_count"], 2)
        self.assertEqual(item["submission_attempts"], 2)
        self.assertEqual(result["summary"]["submitted_students"], 1)
        self.assertIsNone(result["summary"]["progress_percent"])
        page = self.client.get(reverse("teacher-v11-group-progress"))
        self.assertContains(page, "吴奕枫")
        self.assertContains(page, "L005, L007")

    def test_teacher_scope_and_student_denial(self):
        group = StudentGroup.objects.create(name="我的组", school_name="示例学校", created_by=self.teacher)
        group.members.add(self.student.profile)
        self.client.force_login(self.teacher)
        result = self.client.get(self.url).json()
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["student_name"], "吴奕枫")
        self.assertEqual(self.client.get(self.url, {"cohort": "26计科"}).json()["total"], 0)
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.get(reverse("teacher-v11-group-progress")).status_code, 403)

    def test_invalid_query(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(self.url, {"page_size": "0"}).status_code, 400)
        self.assertEqual(self.client.get(self.url, {"cohort": "不存在"}).status_code, 400)
