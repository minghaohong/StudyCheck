"""统一定量排期预览页：只算不发布，两个学生拿到同一任务但时段不同。"""

import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard import schedule_store


def schedule_with(course: str, weekday: int, start: str, end: str) -> dict:
    return {
        "schema_version": "1.0",
        "semester": {"name": "2026 秋", "start_date": "2026-11-02", "weeks": 18},
        "preferences": {"daily_minutes": 90, "earliest": "08:00", "latest": "22:00", "weekend_ok": False},
        "entries": [{
            "course": course, "weekday": weekday, "start": start, "end": end,
            "weeks": {"from": 1, "to": 16, "parity": "all"}, "source": "manual",
        }],
        "unavailable": [],
    }


class PlanPreviewTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ledger = Path(self.tmp.name) / "review.sqlite3"
        self.override = self.settings(REVIEW_DATABASE_PATH=self.ledger)
        self.override.enable()
        self.addCleanup(self.override.disable)
        schedule_store.init_tables(self.ledger)

        model = get_user_model()
        self.teacher = model.objects.create_user("plan_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))
        self.student_user = model.objects.create_user("plan_student", password="ExamplePass2026!")

        # 上午有课 vs 下午有课：同一个任务必须落到不同时段。
        schedule_store.save_schedule(self.ledger, student_name="张三", school_name="示例学校",
                                     payload=schedule_with("高等数学", 1, "08:00", "09:40"))
        schedule_store.save_schedule(self.ledger, student_name="李四", school_name="示例学校",
                                     payload=schedule_with("大学英语", 1, "14:00", "15:40"))

    def test_two_students_get_same_task_in_different_slots(self):
        self.client.force_login(self.teacher)
        response = self.client.post(reverse("teacher-plan-preview"), {
            "scope_student": ["示例学校||张三", "示例学校||李四"],
            "tasks_text": "视频一 | 60 | 2026-11-06",
            "start_date": "2026-11-02",
            "days": "2",
            "daily_max_minutes": "90",
            "max_chunk": "60",
            "split": "1",
            "week": "1",
        })
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8")
        self.assertIn("张三", body)
        self.assertIn("李四", body)
        self.assertIn("视频一", body)
        # 上午有课的从 09:40 之后开始，下午有课的从 08:00 开始。
        self.assertIn("09:40–10:40", body)
        self.assertIn("08:00–09:00", body)

    def test_preview_does_not_publish_or_write_student_data(self):
        self.client.force_login(self.teacher)
        before = len(schedule_store.list_schedules(self.ledger))
        self.client.post(reverse("teacher-plan-preview"), {
            "scope_student": ["示例学校||张三", "示例学校||李四"],
            "tasks_text": "视频一 | 60 | ", "start_date": "2026-11-02", "days": "1",
            "daily_max_minutes": "60", "max_chunk": "60", "split": "1", "week": "1",
        })
        self.assertEqual(len(schedule_store.list_schedules(self.ledger)), before)

    def test_missing_tasks_reports_error(self):
        self.client.force_login(self.teacher)
        response = self.client.post(reverse("teacher-plan-preview"),
                                    {"tasks_text": "   ", "scope_student": ["示例学校||张三"]})
        self.assertContains(response, "至少写一个任务")

    def test_student_cannot_preview(self):
        self.client.force_login(self.student_user)
        self.assertEqual(self.client.get(reverse("teacher-plan-preview")).status_code, 403)

    def test_task_line_parser_handles_missing_fields(self):
        from dashboard.views import _parse_task_lines

        tasks = _parse_task_lines("视频一 | 60 | 2026-11-06\n视频二\n# 注释行")
        self.assertEqual([task["title"] for task in tasks], ["视频一", "视频二"])
        self.assertEqual(tasks[0]["minutes"], 60)
        self.assertEqual(tasks[1]["minutes"], 30)
        self.assertEqual(tasks[1]["deadline"], "")


class PlanSaveAndPublishTests(PlanPreviewTests):
    """保存为草稿 → 教师发布 → 学生能看到自己的计划项。"""

    def _save(self) -> dict:
        from dashboard import plan_store

        plan_store.init_tables(self.ledger)
        self.client.force_login(self.teacher)
        response = self.client.post(reverse("teacher-plan-preview"), {
            "scope_student": ["示例学校||张三", "示例学校||李四"],
            "tasks_text": "视频一 | 60 | 2026-11-06",
            "start_date": "2026-11-02",
            "days": "2",
            "daily_max_minutes": "90",
            "max_chunk": "60",
            "split": "1",
            "week": "1",
            "plan_title": "第 1 周任务",
            "action": "save",
        })
        self.assertEqual(response.status_code, 302)
        batches = plan_store.list_batches(self.ledger)
        self.assertEqual(len(batches), 1)
        self.assertEqual(batches[0]["status"], "draft")
        return batches[0]

    def test_saved_plan_is_invisible_until_published(self):
        from dashboard import plan_store

        batch = self._save()
        self.assertEqual(
            plan_store.items_for_student(self.ledger, student_name="张三", school_name="示例学校"), []
        )
        response = self.client.post(
            reverse("teacher-plan-status", args=[batch["batch_id"]]), {"status": "published"}
        )
        self.assertEqual(response.status_code, 302)
        items = plan_store.items_for_student(self.ledger, student_name="张三", school_name="示例学校")
        self.assertTrue(items)
        self.assertEqual(items[0]["title"], "视频一")
        self.assertEqual(plan_store.list_batches(self.ledger)[0]["status"], "published")

    def test_plan_list_page_shows_batch(self):
        batch = self._save()
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-plans"), {"batch": batch["batch_id"]})
        self.assertContains(response, "第 1 周任务")
        self.assertContains(response, "张三")

    def test_student_cannot_publish_plan(self):
        from dashboard import plan_store

        batch = self._save()
        self.client.force_login(self.student_user)
        response = self.client.post(
            reverse("teacher-plan-status", args=[batch["batch_id"]]), {"status": "published"}
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(plan_store.list_batches(self.ledger)[0]["status"], "draft")
