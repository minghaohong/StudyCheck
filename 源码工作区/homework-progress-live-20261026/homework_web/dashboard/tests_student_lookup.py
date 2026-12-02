# -*- coding: utf-8 -*-
"""按学生反查提交的回归测试。

场景来自线上（2026-10-27）：梁文铨说交了 V11 自由安排作业，教师端找不到。
实际数据是——他在「自检任务」下有 2 次正式提交，V11 只有本地档案
（133 张卡、完成 40 张、填了 7 个作业），服务端没有任何 V11 提交。
按作业筛选的页面永远找不到他，只能从人找起。
"""

import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard.progress import V11_FREE_FIRST_WEEK_MARKDOWN
from dashboard.tests import add_review, create_review_database

SELF_CHECK = "StudyCheck_自检任务_导入自查提交_20261024-1d15d25b62"


class StudentLookupTests(TestCase):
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
        self.teacher.profile.school_name = "广州工商学院"
        self.teacher.profile.save()

        self.student = User.objects.create_user("student", password="x")
        self.student.profile.school_name = "广州工商学院"
        self.student.profile.student_name = "梁文铨"
        self.student.profile.save()

        self.url = reverse("teacher-api-student-submissions")

    def _submissions_table(self):
        with closing(sqlite3.connect(self.review_db)) as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS submissions (id INTEGER PRIMARY KEY, school_name TEXT, "
                "student_name TEXT, assignment_key TEXT, received_at TEXT, review_result_id INTEGER)"
            )
            connection.commit()

    def _profile(self, snapshot, updated_at="2026-10-27T22:15:25+08:00"):
        with closing(sqlite3.connect(self.review_db)) as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS student_cloud_profiles "
                "(student_name TEXT, school_name TEXT, snapshot_json TEXT, updated_at TEXT)"
            )
            connection.execute("INSERT INTO student_cloud_profiles VALUES (?, ?, ?, ?)",
                               ("梁文铨", "广州工商学院", json.dumps(snapshot, ensure_ascii=False), updated_at))
            connection.commit()

    def _v11_snapshot(self, total_items=133, completed=(), filled=()):
        items = {}
        for number in range(1, total_items + 1):
            items[str(number)] = {
                "video_number": number,
                "completed": number in completed,
                "homework_status": "completed" if number in filled else "not_started",
                "watch_summary": {
                    "effective_watch_ratio": 1.0 if number in completed else 0.0,
                    "max_position_ratio": 1.0 if number in completed else 0.0,
                    "last_event_at": "2026-10-26 21:42:54" if number in completed else "",
                },
            }
        return {"progress": {"courses": {"c": {
            "markdown_path": f"D:/StudyCheck/user_data/imports/{V11_FREE_FIRST_WEEK_MARKDOWN}",
            "items": items,
        }}}}

    def test_student_with_submission_is_found_by_name(self):
        self._submissions_table()
        add_review(self.review_db, school_name="广州工商学院", student_name="梁文铨",
                   assignment_name=SELF_CHECK, assignment_key="096328e187")
        with closing(sqlite3.connect(self.review_db)) as connection:
            connection.execute(
                "INSERT INTO submissions (school_name, student_name, assignment_key, received_at, review_result_id) "
                "VALUES ('广州工商学院', '梁文铨', '096328e187', '2026-10-24T15:47:51+08:00', 1)"
            )
            connection.commit()

        self.client.force_login(self.teacher)
        payload = self.client.get(self.url, {"student_names": "梁文铨"}).json()

        self.assertEqual(payload["total"], 1)
        item = payload["items"][0]
        self.assertEqual(item["student_name"], "梁文铨")
        self.assertEqual(item["submission_count"], 1)
        self.assertEqual(item["assignments"][0]["assignment_name"], SELF_CHECK)
        self.assertEqual(item["assignments"][0]["assignment_keys"], ["096328e187"])

    def test_v11_progress_without_submission_is_visible(self):
        """梁文铨的真实形态：V11 做了 40 张、填了 7 个作业，但没有正式提交。"""
        add_review(self.review_db, school_name="广州工商学院", student_name="梁文铨",
                   assignment_name=SELF_CHECK, assignment_key="096328e187")
        self._profile(self._v11_snapshot(total_items=133, completed=range(1, 41), filled=(1, 2, 3, 4, 5, 6, 7)))

        self.client.force_login(self.teacher)
        payload = self.client.get(self.url, {"student_names": "梁文铨"}).json()
        video = payload["items"][0]["video"]

        self.assertEqual(video["status"], "synced")
        self.assertEqual((video["total"], video["completed"]), (121, 40))
        self.assertEqual(video["homework_filled_count"], 7)
        # 提交清单里只有自检任务，没有 V11 —— 正是「我交了」与「服务器没有」的差别。
        names = {detail["assignment_name"] for detail in payload["items"][0]["assignments"]}
        self.assertEqual(names, {SELF_CHECK})

    def test_partial_profile_is_not_discarded(self):
        """刚开始做的学生只有少量卡片，不能被当成无效档案丢掉。"""
        add_review(self.review_db, school_name="广州工商学院", student_name="梁文铨",
                   assignment_name=SELF_CHECK, assignment_key="096328e187")
        self._profile(self._v11_snapshot(total_items=3, completed=(1, 2), filled=(1,)))

        self.client.force_login(self.teacher)
        payload = self.client.get(self.url, {"student_names": "梁文铨"}).json()
        video = payload["items"][0]["video"]

        self.assertEqual(video["status"], "partial")
        self.assertEqual((video["total"], video["completed"]), (3, 2))

    def test_lookup_without_name_lists_everyone_in_scope(self):
        add_review(self.review_db, school_name="广州工商学院", student_name="梁文铨",
                   assignment_name=SELF_CHECK, assignment_key="096328e187")
        user = get_user_model().objects.create_user("other", password="x")
        user.profile.school_name = "广州工商学院"
        user.profile.student_name = "另一学生"
        user.profile.save()
        add_review(self.review_db, school_name="广州工商学院", student_name="另一学生",
                   assignment_name=SELF_CHECK, assignment_key="aabbccddee")

        self.client.force_login(self.teacher)
        payload = self.client.get(self.url).json()

        self.assertEqual(payload["total"], 2)
        self.assertEqual(payload["summary"]["school_count"], 1)
        self.assertEqual({item["student_name"] for item in payload["items"]}, {"梁文铨", "另一学生"})

    def test_other_school_is_still_hidden(self):
        outsider = get_user_model().objects.create_user("outsider", password="x")
        outsider.profile.school_name = "别的高校"
        outsider.profile.student_name = "外校学生"
        outsider.profile.save()
        add_review(self.review_db, school_name="别的高校", student_name="外校学生",
                   assignment_name=SELF_CHECK, assignment_key="ffffffffff")

        self.client.force_login(self.teacher)
        payload = self.client.get(self.url, {"student_names": "外校学生"}).json()
        self.assertEqual(payload["total"], 0)

        blocked = self.client.get(self.url, {"school_name": "别的高校"})
        self.assertEqual(blocked.status_code, 403)
