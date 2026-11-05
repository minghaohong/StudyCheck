"""发布联动的教师侧：方案发布后要给每个学生记一条通知，且不能重复刷屏。"""

import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard import plan_store
from dashboard.models import StudentNotification


def plan_items(*keys: str) -> dict:
    return {"items": [
        {"item_id": key, "task_id": key, "title": f"任务{key}", "date": "2026-11-03",
         "start": f"{10 + index:02d}:00", "end": f"{11 + index:02d}:00", "minutes": 60}
        for index, key in enumerate(keys)
    ], "unscheduled": []}


class PlanPublishNotificationTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ledger = Path(self.tmp.name) / "review.sqlite3"
        self.override = self.settings(REVIEW_DATABASE_PATH=self.ledger)
        self.override.enable()
        self.addCleanup(self.override.disable)
        plan_store.init_tables(self.ledger)

        model = get_user_model()
        self.teacher = model.objects.create_user("notify_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))

        self.batch = plan_store.create_batch(
            self.ledger, title="第 1 周任务", week=1, start_date="2026-11-02",
            options={}, created_by="老师",
            plans=[
                {"student_name": "张三", "school_name": "示例学校", "plan": plan_items("a1", "a2")},
                {"student_name": "李四", "school_name": "示例学校", "plan": plan_items("b1")},
            ],
        )

    def _publish(self):
        self.client.force_login(self.teacher)
        return self.client.post(
            reverse("teacher-plan-status", args=[self.batch["batch_id"]]), {"status": "published"},
        )

    def test_publish_creates_one_notification_per_student(self):
        self.assertEqual(self._publish().status_code, 302)
        notices = StudentNotification.objects.filter(assignment_key=self.batch["batch_id"])
        self.assertEqual(notices.count(), 2)
        self.assertEqual(
            sorted(notices.values_list("target_student_name", flat=True)), ["张三", "李四"]
        )
        self.assertIn("第 1 周任务", notices.first().message)
        self.assertIn("3 个学习时段", notices.first().message)

    def test_republish_does_not_duplicate_notifications(self):
        self._publish()
        # 结束再发布：同一批内容不应该再刷一波通知。
        self.client.post(reverse("teacher-plan-status", args=[self.batch["batch_id"]]), {"status": "closed"})
        self._publish()
        self.assertEqual(
            StudentNotification.objects.filter(assignment_key=self.batch["batch_id"]).count(), 2
        )

    def test_draft_does_not_notify(self):
        self.client.force_login(self.teacher)
        self.client.post(reverse("teacher-plan-status", args=[self.batch["batch_id"]]), {"status": "closed"})
        self.assertEqual(
            StudentNotification.objects.filter(assignment_key=self.batch["batch_id"]).count(), 0
        )

    def test_notification_targets_match_batch_students(self):
        self._publish()
        targets = set(
            StudentNotification.objects.filter(assignment_key=self.batch["batch_id"])
            .values_list("target_school_name", "target_student_name")
        )
        self.assertEqual(targets, {("示例学校", "张三"), ("示例学校", "李四")})
