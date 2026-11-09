"""教师逐条微调计划项：不重叠、不撞课、越权与脏输入都要拦住。"""

import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard import plan_store, schedule_store


def schedule_monday_morning() -> dict:
    return {
        "schema_version": "1.0",
        "semester": {"name": "2026 秋", "start_date": "2026-11-02", "weeks": 18},
        "preferences": {"earliest": "08:00", "latest": "22:00", "weekend_ok": False},
        "entries": [{
            "course": "高等数学", "weekday": 1, "start": "08:00", "end": "09:40",
            "weeks": {"from": 1, "to": 16, "parity": "all"}, "source": "manual",
        }],
        "unavailable": [],
    }


class PlanItemEditTests(TestCase):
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
                                     payload=schedule_monday_morning())

        model = get_user_model()
        self.teacher = model.objects.create_user("edit_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))
        self.student_user = model.objects.create_user("edit_student", password="ExamplePass2026!")

        self.batch = plan_store.create_batch(
            self.ledger, title="第 1 周任务", week=1, start_date="2026-11-02",
            options={}, created_by="老师",
            plans=[{
                "student_name": "张三", "school_name": "示例学校",
                "plan": {"items": [
                    {"item_id": "a1", "task_id": "t1", "title": "视频一",
                     "date": "2026-11-03", "start": "10:00", "end": "11:00", "minutes": 60},
                    {"item_id": "a2", "task_id": "t2", "title": "视频二",
                     "date": "2026-11-03", "start": "14:00", "end": "15:00", "minutes": 60},
                ], "unscheduled": []},
            }],
        )
        self.items = {item["task_id"]: item for item in plan_store.items_for_batch(self.ledger, self.batch["batch_id"])}

    def _post(self, item: dict, date: str, start: str, end: str):
        return self.client.post(
            reverse("teacher-plan-item-update", args=[self.batch["batch_id"], item["item_id"]]),
            {"plan_date": date, "start": start, "end": end},
        )

    def test_teacher_can_move_item_to_free_slot(self):
        self.client.force_login(self.teacher)
        response = self._post(self.items["t1"], "2026-11-04", "16:00", "17:30")
        self.assertEqual(response.status_code, 302)
        updated = next(item for item in plan_store.items_for_batch(self.ledger, self.batch["batch_id"])
                       if item["item_id"] == self.items["t1"]["item_id"])
        self.assertEqual((updated["date"], updated["start"], updated["end"]), ("2026-11-04", "16:00", "17:30"))
        self.assertEqual(updated["minutes"], 90)

    def test_overlap_with_same_student_is_rejected(self):
        self.client.force_login(self.teacher)
        self._post(self.items["t1"], "2026-11-03", "14:30", "15:30")   # 撞上视频二
        updated = next(item for item in plan_store.items_for_batch(self.ledger, self.batch["batch_id"])
                       if item["item_id"] == self.items["t1"]["item_id"])
        self.assertEqual(updated["start"], "10:00", "冲突时不应该改动原计划")
        self.assertEqual(updated["date"], "2026-11-03")

    def test_conflict_with_course_is_rejected(self):
        self.client.force_login(self.teacher)
        self._post(self.items["t1"], "2026-11-02", "08:30", "09:00")   # 周一早上有课
        updated = next(item for item in plan_store.items_for_batch(self.ledger, self.batch["batch_id"])
                       if item["item_id"] == self.items["t1"]["item_id"])
        self.assertEqual(updated["date"], "2026-11-03")

    def test_invalid_time_and_date_are_rejected(self):
        self.client.force_login(self.teacher)
        for date, start, end in [
            ("2026-11-03", "10:00", "09:00"),
            ("2026-11-03", "25:00", "26:00"),
            ("not-a-date", "10:00", "11:00"),
        ]:
            self._post(self.items["t1"], date, start, end)
        updated = next(item for item in plan_store.items_for_batch(self.ledger, self.batch["batch_id"])
                       if item["item_id"] == self.items["t1"]["item_id"])
        self.assertEqual((updated["date"], updated["start"]), ("2026-11-03", "10:00"))

    def test_item_from_other_batch_is_not_editable(self):
        other = plan_store.create_batch(
            self.ledger, title="另一个方案", week=1, start_date="2026-11-02", options={}, created_by="老师",
            plans=[{"student_name": "李四", "school_name": "示例学校",
                    "plan": {"items": [{"item_id": "b1", "task_id": "t9", "title": "别人的任务",
                                        "date": "2026-11-03", "start": "09:00", "end": "10:00",
                                        "minutes": 60}], "unscheduled": []}}],
        )
        foreign = plan_store.items_for_batch(self.ledger, other["batch_id"])[0]
        self.client.force_login(self.teacher)
        response = self.client.post(
            reverse("teacher-plan-item-update", args=[self.batch["batch_id"], foreign["item_id"]]),
            {"plan_date": "2026-11-04", "start": "16:00", "end": "17:00"},
        )
        self.assertEqual(response.status_code, 302)
        unchanged = plan_store.items_for_batch(self.ledger, other["batch_id"])[0]
        self.assertEqual(unchanged["start"], "09:00")

    def test_student_cannot_edit_items(self):
        self.client.force_login(self.student_user)
        response = self._post(self.items["t1"], "2026-11-04", "16:00", "17:00")
        self.assertEqual(response.status_code, 403)


class PublishSupersedesTests(TestCase):
    """发布新方案后，覆盖同一批学生的旧方案必须自动结束，否则学生看到两份计划。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ledger = Path(self.tmp.name) / "review.sqlite3"
        plan_store.init_tables(self.ledger)

    def _batch(self, title: str, items: list[dict], student: str = "张三") -> dict:
        return plan_store.create_batch(
            self.ledger, title=title, week=1, start_date="", options={}, created_by="老师",
            plans=[{"student_name": student, "school_name": "示例学校",
                    "plan": {"items": items, "unscheduled": []}}],
        )

    def test_publishing_new_batch_closes_old_one(self):
        first = self._batch("第 1 周", [{"item_id": "a", "task_id": "t1", "title": "视频一",
                                        "date": "2026-11-03", "start": "10:00", "end": "11:00", "minutes": 60}])
        second = self._batch("第 1 周（改）", [{"item_id": "b", "task_id": "t1", "title": "视频一",
                                              "date": "2026-11-04", "start": "10:00", "end": "11:00", "minutes": 60}])
        plan_store.set_status(self.ledger, batch_id=first["batch_id"], status="published")
        plan_store.set_status(self.ledger, batch_id=second["batch_id"], status="published")

        items = plan_store.items_for_student(self.ledger, student_name="张三", school_name="示例学校")
        self.assertEqual({item["batch_id"] for item in items}, {second["batch_id"]})

    def test_publishing_does_not_touch_other_students_batches(self):
        first = self._batch("给张三", [{"item_id": "a", "task_id": "t1", "title": "视频一",
                                       "date": "2026-11-03", "start": "10:00", "end": "11:00", "minutes": 60}])
        other = self._batch("给李四", [{"item_id": "b", "task_id": "t2", "title": "视频二",
                                       "date": "2026-11-03", "start": "10:00", "end": "11:00", "minutes": 60}],
                            student="李四")
        plan_store.set_status(self.ledger, batch_id=first["batch_id"], status="published")
        plan_store.set_status(self.ledger, batch_id=other["batch_id"], status="published")

        self.assertTrue(plan_store.items_for_student(self.ledger, student_name="张三", school_name="示例学校"))
        self.assertTrue(plan_store.items_for_student(self.ledger, student_name="李四", school_name="示例学校"))


class LeaveRescheduleLinkTests(TestCase):
    """请假登记 → 当天未开始的计划项自动挪到之后的空闲日。"""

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
                                     payload=schedule_monday_morning())
        self.batch = plan_store.create_batch(
            self.ledger, title="第 1 周任务", week=1, start_date="2026-11-02",
            options={"daily_max_minutes": 90, "split": True}, created_by="老师",
            plans=[{"student_name": "张三", "school_name": "示例学校", "plan": {"items": [
                {"item_id": "a1", "task_id": "t1", "title": "视频一", "date": "2026-11-03",
                 "start": "10:00", "end": "11:00", "minutes": 60},
                {"item_id": "a2", "task_id": "t2", "title": "视频二", "date": "2026-11-03",
                 "start": "14:00", "end": "15:00", "minutes": 60},
            ], "unscheduled": []}}],
        )
        plan_store.set_status(self.ledger, batch_id=self.batch["batch_id"], status="published")

    def _items(self):
        return {item["task_id"]: item for item in
                plan_store.items_for_student(self.ledger, student_name="张三", school_name="示例学校")}

    def test_leave_moves_the_days_plan(self):
        from datetime import date

        from dashboard.today_board import reschedule_after_leave

        moved, unscheduled = reschedule_after_leave(
            ["张三"], {"张三": "示例学校"}, date(2026, 11, 3), days=4,
        )
        self.assertEqual(moved, 2)
        self.assertEqual(unscheduled, 0)
        items = self._items()
        self.assertTrue(all(item["date"] != "2026-11-03" for item in items.values()))

    def test_leave_for_unknown_student_does_nothing(self):
        from datetime import date

        from dashboard.today_board import reschedule_after_leave

        moved, unscheduled = reschedule_after_leave(["查无此人"], {"查无此人": ""}, date(2026, 11, 3))
        self.assertEqual((moved, unscheduled), (0, 0))
        self.assertEqual(len(self._items()), 2)
