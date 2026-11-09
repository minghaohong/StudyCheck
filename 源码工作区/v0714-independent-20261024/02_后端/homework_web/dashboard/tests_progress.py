import json
import tempfile
import sqlite3
from contextlib import closing
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard.models import Assignment, StudentGroup, TeacherFeedback
from dashboard.tests import add_review, create_review_database
from dashboard.progress import V11_FREE_FIRST_WEEK_TITLE, _card_evidence


class ProgressTests(TestCase):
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
        self.other_teacher = User.objects.create_user("other", password="x")
        self.other_teacher.profile.role = Profile.Role.TEACHER
        self.other_teacher.profile.school_name = "示例学校"
        self.other_teacher.profile.save()
        self.students = []
        for index in range(3):
            user = User.objects.create_user(f"student{index}", password="x")
            user.profile.school_name = "示例学校"
            user.profile.student_name = f"学生{index}"
            user.profile.save()
            self.students.append(user.profile)
        self.group = StudentGroup.objects.create(name="一组", school_name="示例学校", created_by=self.teacher)
        self.group.members.add(*self.students[:2])
        self.a = Assignment.objects.create(title="A", school_name="示例学校", created_by=self.teacher,
                                           status=Assignment.Status.PUBLISHED, assignment_id="a")
        self.a.target_groups.add(self.group)
        self.b = Assignment.objects.create(title="B", school_name="示例学校", created_by=self.teacher,
                                           status=Assignment.Status.PUBLISHED, assignment_id="b")
        self.b.target_students.add(self.students[0])
        self.a_record = add_review(self.review_db, school_name="示例学校", student_name="学生0",
                                   assignment_name="A", assignment_key="a", updated_at="2026-10-10T08:00:00+08:00")
        self.current = add_review(self.review_db, school_name="示例学校", student_name="学生0",
                                  assignment_name="A", assignment_key="a", updated_at="2026-10-10T09:00:00+08:00")
        TeacherFeedback.objects.create(review_record_id=self.a_record, school_name="示例学校", student_name="学生0",
                                       assignment_key="a", assignment_name="A", decision="approved", reviewer=self.teacher)
        self.url = reverse("teacher-api-homework-progress")

    def test_multi_assignment_group_and_repeat(self):
        self.client.force_login(self.teacher)
        result = self.client.get(self.url, {"assignment_ids": "{},{}".format(self.a.pk, self.b.pk),
                                            "group_ids": str(self.group.pk)}).json()
        self.assertEqual(result["total"], 2)
        first, second = result["items"]
        self.assertEqual((first["required"], first["submitted"], first["pending_review"]), (2, 1, 1))
        self.assertEqual(first["submission_progress_percent"], 50.0)
        self.assertEqual(first["video"]["status"], "unsupported")
        self.assertEqual((second["required"], second["missing"]), (1, 1))
        self.assertEqual(second["assignments"][1]["status"], "not_applicable")
        self.assertEqual(result["summary"]["submitted"], 1)

    def test_teacher_can_compare_same_course_across_owned_schools(self):
        user = get_user_model().objects.create_user("cross_school_student", password="x")
        user.profile.school_name = "另一学校"
        user.profile.student_name = "跨校学生"
        user.profile.save()
        cross = Assignment.objects.create(
            title="A", school_name="另一学校", created_by=self.teacher,
            status=Assignment.Status.PUBLISHED, assignment_id="a-other-school",
        )
        cross.target_students.add(user.profile)
        add_review(self.review_db, school_name="另一学校", student_name="跨校学生",
                   assignment_name="A", assignment_key="a-other-school")
        self.client.force_login(self.teacher)
        query = {"assignment_ids": [str(self.a.pk), str(cross.pk)]}
        response = self.client.get(self.url, query)
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual({row["school_name"] for row in payload["school_summaries"]},
                         {"示例学校", "另一学校"})
        self.assertEqual(payload["summary"]["submitted"], 2)
        self.assertEqual(payload["summary"]["submitted"],
                         sum(row["submitted"] for row in payload["school_summaries"]))
        page = self.client.get(reverse("teacher-homework-progress"), {"mode": "assigned", **query})
        self.assertContains(page, "跨校学生")
        self.assertContains(page, "另一学校")

        self.client.force_login(self.other_teacher)
        self.assertEqual(self.client.get(self.url, query).status_code, 403)

    def test_imported_progress_keeps_same_name_students_separate_by_school(self):
        user = get_user_model().objects.create_user("same_name_second_school", password="x")
        user.profile.school_name = "另一学校"
        user.profile.student_name = "学生0"
        user.profile.save()
        Assignment.objects.create(title="A", school_name="另一学校", created_by=self.teacher,
                                  status=Assignment.Status.PUBLISHED, assignment_id="a-school-two")
        add_review(self.review_db, school_name="另一学校", student_name="学生0",
                   assignment_name="A", assignment_key="a-school-two")
        add_review(self.review_db, school_name="另一学校", student_name="学生0",
                   assignment_name="另一份作业", assignment_key="a")
        self.client.force_login(self.teacher)
        url = reverse("teacher-api-imported-homework-progress")
        all_schools = self.client.get(url, {"assignment_name": "A"}).json()
        self.assertEqual(all_schools["total"], 2)
        self.assertEqual({item["school_name"] for item in all_schools["items"]},
                         {"示例学校", "另一学校"})
        self.assertEqual(len(all_schools["school_summaries"]), 2)
        self.assertEqual(all_schools["summary"]["submitted"], 2)
        one_school = self.client.get(url, {"assignment_name": "A", "school_name": "另一学校"}).json()
        self.assertEqual(one_school["total"], 1)
        page = self.client.get(reverse("teacher-homework-progress"),
                               {"mode": "imported", "assignment_name": "A"})
        self.assertContains(page, "全部可见学校")
        self.assertContains(page, "另一学校")

    def test_zero_tasks_and_pagination(self):
        self.client.force_login(self.teacher)
        result = self.client.get(self.url, {"assignment_ids": str(self.b.pk),
                                            "student_ids": str(self.students[2].pk), "page_size": "1"}).json()
        self.assertEqual(result["items"][0]["progress_state"], "no_tasks")
        self.assertIsNone(result["items"][0]["submission_progress_percent"])

    def test_received_without_review_is_submitted(self):
        with closing(sqlite3.connect(self.review_db)) as connection:
            connection.execute("CREATE TABLE submissions (id INTEGER PRIMARY KEY, school_name TEXT, "
                               "student_name TEXT, assignment_key TEXT, received_at TEXT, review_result_id INTEGER)")
            connection.execute("INSERT INTO submissions VALUES (1, '示例学校', '学生1', 'a', '2026-10-11T10:00:00+08:00', NULL)")
            connection.execute("INSERT INTO submissions VALUES (2, '示例学校', '学生1', 'a', '2026-10-11T11:00:00+08:00', NULL)")
            connection.commit()
        self.client.force_login(self.teacher)
        result = self.client.get(self.url, {"assignment_ids": str(self.a.pk),
                                            "student_ids": str(self.students[1].pk)}).json()["items"][0]
        self.assertEqual((result["required"], result["submitted"], result["pending_review"]), (1, 1, 1))
        self.assertEqual(result["assignments"][0]["submitted_at"], "2026-10-11T11:00:00+08:00")
        imported = self.client.get(reverse("teacher-api-imported-homework-progress"),
                                   {"assignment_keys": "a", "student_names": "学生1"}).json()
        self.assertEqual(imported["items"][0]["submitted"], 1)
        self.assertEqual(imported["items"][0]["submission_attempts"], 2)

    def test_scope_denied(self):
        self.client.force_login(self.other_teacher)
        self.assertEqual(self.client.get(self.url, {"assignment_ids": str(self.a.pk)}).status_code, 403)
        outsider_group = StudentGroup.objects.create(name="其他组", school_name="示例学校", created_by=self.other_teacher)
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(self.url, {"assignment_ids": str(self.a.pk),
                                                    "group_ids": str(outsider_group.pk)}).status_code, 403)
        self.client.force_login(self.students[0].user)
        self.assertEqual(self.client.get(self.url, {"assignment_ids": str(self.a.pk)}).status_code, 403)

    def test_imported_task_has_unknown_denominator(self):
        imported_url = reverse("teacher-api-imported-homework-progress")
        self.client.force_login(self.teacher)
        result = self.client.get(imported_url, {"assignment_keys": "a,missing"}).json()
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["submitted"], 1)
        self.assertIsNone(result["items"][0]["required"])
        self.assertIsNone(result["summary"]["submission_progress_percent"])
        by_title = self.client.get(imported_url, {"assignment_name": "A"}).json()
        self.assertEqual(by_title["total"], 1)
        self.assertEqual(by_title["items"][0]["submitted"], 1)
        self.assertEqual(self.client.get(imported_url, {"assignment_keys": "a", "school_name": "其他学校"}).status_code, 403)
        add_review(self.review_db, school_name="示例学校", student_name="学生0",
                   assignment_name=V11_FREE_FIRST_WEEK_TITLE, assignment_key="v11-local-import")
        course = self.client.get(imported_url, {"assignment_name": V11_FREE_FIRST_WEEK_TITLE}).json()
        self.assertEqual(course["items"][0]["video"]["total"], 121)
        self.assertIsNone(course["items"][0]["video"]["completed"])
        self.client.force_login(self.students[0].user)
        self.assertEqual(self.client.get(imported_url, {"assignment_keys": "a"}).status_code, 403)

    def test_teacher_page_shows_imported_and_assigned_progress(self):
        url = reverse("teacher-homework-progress")
        self.client.force_login(self.teacher)
        imported = self.client.get(url, {"mode": "imported", "assignment_name": "A"})
        self.assertEqual(imported.status_code, 200)
        self.assertContains(imported, "学生0")
        self.assertContains(imported, "尚无匹配的个人云档案")
        self.assertContains(imported, "作业进度")
        assigned = self.client.get(url, {"mode": "assigned", "assignment_ids": str(self.a.pk),
                                         "student_ids": str(self.students[1].pk)})
        self.assertEqual(assigned.status_code, 200)
        self.assertContains(assigned, "未提交")
        multi = self.client.get(url, {"mode": "assigned", "assignment_ids": [str(self.a.pk), str(self.b.pk)],
                                      "group_ids": str(self.group.pk)})
        self.assertEqual(multi.status_code, 200)
        self.assertContains(multi, "不适用")
        self.client.force_login(self.students[0].user)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_review_card_mentions_are_not_video_completion(self):
        parsed = _card_evidence(json.dumps({"evidence": {"review_evidence": [
            "本次提交视频数量为3。", "L001作业已附文件", "L002有时间戳"
        ]}}, ensure_ascii=False))
        self.assertEqual(parsed["mentioned_card_ids"], ["L001", "L002"])
        self.assertEqual(parsed["declared_video_count"], 3)
