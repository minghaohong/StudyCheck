"""分配范围：教师勾谁，就只给谁排期、只推给谁。"""

import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard import plan_store, schedule_store
from dashboard.models import StudentNotification


def schedule_for(course: str, weekday: int, start: str, end: str) -> dict:
    return {
        "schema_version": "1.0",
        "semester": {"name": "2026 秋", "start_date": "2026-11-02", "weeks": 18},
        "preferences": {"earliest": "08:00", "latest": "22:00", "weekend_ok": False},
        "entries": [{"course": course, "weekday": weekday, "start": start, "end": end,
                     "weeks": {"from": 1, "to": 16, "parity": "all"}}],
        "unavailable": [],
    }


class PlanScopeTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ledger = Path(self.tmp.name) / "review.sqlite3"
        self.override = self.settings(REVIEW_DATABASE_PATH=self.ledger)
        self.override.enable()
        self.addCleanup(self.override.disable)
        plan_store.init_tables(self.ledger)
        schedule_store.init_tables(self.ledger)
        schedule_store.save_schedule(self.ledger, student_name="张三", school_name="示例学校",
                                     payload=schedule_for("高等数学", 1, "08:00", "09:40"))
        schedule_store.save_schedule(self.ledger, student_name="李四", school_name="示例学校",
                                     payload=schedule_for("大学英语", 1, "14:00", "15:40"))
        schedule_store.save_schedule(self.ledger, student_name="王五", school_name="另一学校",
                                     payload=schedule_for("线性代数", 2, "10:00", "11:40"))

        model = get_user_model()
        self.teacher = model.objects.create_user("scope_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))

    def _post(self, scope: list[str], **extra):
        payload = {
            "tasks_text": "视频一 | 60 | 2026-11-06",
            "start_date": "2026-11-02",
            "days": "3",
            "daily_max_minutes": "90",
            "max_chunk": "60",
            "split": "1",
            "week": "1",
        }
        if scope:
            payload["scope_student"] = scope
        payload.update(extra)
        self.client.force_login(self.teacher)
        return self.client.post(reverse("teacher-plan-preview"), payload)

    def test_only_selected_students_get_plans(self):
        response = self._post(["示例学校||张三"])
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8")
        # 勾选名单里当然会列出所有人（老师可能继续勾），但「排期结果」只应有张三。
        plans_section = body.split("生成预览")[-1]
        self.assertIn("示例学校 · 张三", plans_section)
        self.assertNotIn("示例学校 · 李四", plans_section)
        self.assertNotIn("另一学校 · 王五", plans_section)

    def test_saving_keeps_only_scoped_students_and_notifies_them(self):
        self._post(["示例学校||张三"], action="save", plan_title="第 1 周")
        batches = plan_store.list_batches(self.ledger)
        self.assertEqual(len(batches), 1)
        self.assertEqual(batches[0]["student_count"], 1)

        self.client.post(reverse("teacher-plan-status", args=[batches[0]["batch_id"]]),
                         {"status": "published"})
        items = plan_store.items_for_student(self.ledger, student_name="张三", school_name="示例学校")
        self.assertTrue(items)
        self.assertEqual(
            plan_store.items_for_student(self.ledger, student_name="李四", school_name="示例学校"), []
        )
        notices = StudentNotification.objects.filter(assignment_key=batches[0]["batch_id"])
        self.assertEqual([n.target_student_name for n in notices], ["张三"])

    def test_empty_scope_is_rejected(self):
        response = self._post([])
        self.assertContains(response, "请先勾选要分配的学生")
        self.assertEqual(plan_store.list_batches(self.ledger), [])

    def test_school_filter_limits_scope(self):
        # 勾了两个学校的人，但按学校筛选为「另一学校」→ 只排王五。
        self._post(["示例学校||张三", "另一学校||王五"], scope_school="另一学校",
                   action="save", plan_title="另一学校专用")
        batch = plan_store.list_batches(self.ledger)[0]
        self.assertEqual(batch["student_count"], 1)
        # 刚保存还是草稿，学生端看不到，但库里应该有王五的计划项。
        self.assertTrue(plan_store.items_for_student(
            self.ledger, student_name="王五", school_name="另一学校", published_only=False))
        self.assertEqual(plan_store.items_for_student(
            self.ledger, student_name="张三", school_name="示例学校", published_only=False), [])

    def test_batch_records_scope_in_options(self):
        self._post(["示例学校||张三", "示例学校||李四"], action="save")
        batch = plan_store.list_batches(self.ledger)[0]
        students = {(item["school_name"], item["student_name"]) for item in batch["options"]["scope"]["students"]}
        self.assertEqual(students, {("示例学校", "张三"), ("示例学校", "李四")})
        self.assertEqual(batch["options"]["scope"]["requested"], 2)
