"""教师端课表汇总页：上传率、未确认名单、空闲矩阵、详情与导出。"""

import csv
import io
import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard import schedule_board, schedule_store


def demo_schedule(course: str = "高等数学", weekday: int = 1, start: str = "08:00", end: str = "09:40") -> dict:
    return {
        "schema_version": "1.0",
        "semester": {"name": "2026 秋", "start_date": "2026-09-01", "weeks": 18},
        "preferences": {"daily_minutes": 90, "earliest": "08:30", "latest": "22:00", "weekend_ok": True},
        "entries": [{
            "course": course, "weekday": weekday, "start": start, "end": end,
            "weeks": {"from": 1, "to": 16, "parity": "all"}, "location": "A101", "source": "manual",
        }],
        "unavailable": [],
    }


class ScheduleBoardUnitTests(TestCase):
    def test_overview_counts_only_roster_students_in_rate(self):
        roster = [
            {"student_name": "张三", "school_name": "示例学校", "board_count": 2},
            {"student_name": "李四", "school_name": "示例学校", "board_count": 1},
            {"student_name": "张三", "school_name": "示例学校", "board_count": 1},
        ]
        schedules = [
            {"student_name": "张三", "school_name": "示例学校", "revision": 2,
             "confirmed_at": "2026-10-29T00:00:00+00:00", "payload": demo_schedule()},
            {"student_name": "外人", "school_name": "别的学校", "revision": 1,
             "confirmed_at": "", "payload": demo_schedule("离散数学", 3)},
        ]
        overview = schedule_board.build_overview(roster, schedules, week=1)
        assert overview["total"] == 2          # 张三去重后只算一次
        assert overview["uploaded"] == 1
        assert overview["rate"] == 50.0
        assert [item["student_name"] for item in overview["unconfirmed"]] == ["李四"]
        assert [item["student_name"] for item in overview["extras"]] == ["外人"]

    def test_matrix_marks_busy_hours(self):
        roster = [{"student_name": "张三", "school_name": "示例学校"}]
        schedules = [{"student_name": "张三", "school_name": "示例学校", "revision": 1,
                      "confirmed_at": "", "payload": demo_schedule()}]
        overview = schedule_board.build_overview(roster, schedules, week=1)
        monday = next(row for row in overview["matrix"] if row["weekday"] == 1)
        eight = next(hour for hour in monday["hours"] if hour["hour"] == 8)
        ten = next(hour for hour in monday["hours"] if hour["hour"] == 10)
        assert eight["busy"] == 1 and eight["ratio"] == 1.0
        assert ten["busy"] == 0

    def test_matrix_respects_week_parity(self):
        roster = [{"student_name": "张三", "school_name": "示例学校"}]
        payload = demo_schedule()
        payload["entries"][0]["weeks"] = {"from": 1, "to": 8, "parity": "odd"}
        overview = schedule_board.build_overview(
            roster, [{"student_name": "张三", "school_name": "示例学校", "revision": 1,
                      "confirmed_at": "", "payload": payload}], week=2,
        )
        monday = next(row for row in overview["matrix"] if row["weekday"] == 1)
        assert all(hour["busy"] == 0 for hour in monday["hours"])


class TeacherSchedulePageTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ledger = Path(self.tmp.name) / "review.sqlite3"
        self.override = self.settings(REVIEW_DATABASE_PATH=self.ledger)
        self.override.enable()
        self.addCleanup(self.override.disable)
        schedule_store.init_tables(self.ledger)

        model = get_user_model()
        self.teacher = model.objects.create_user("schedule_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))
        self.student = model.objects.create_user("schedule_student", password="ExamplePass2026!")

        from dashboard.models import BoardStudent

        BoardStudent.objects.create(board_key="board-a", student_name="张三", school_name="示例学校")
        BoardStudent.objects.create(board_key="board-b", student_name="张三", school_name="示例学校")
        BoardStudent.objects.create(board_key="board-a", student_name="李四", school_name="示例学校")
        schedule_store.save_schedule(self.ledger, student_name="张三", school_name="示例学校",
                                     payload=demo_schedule())

    def test_teacher_sees_rate_and_unconfirmed(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-schedules"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8")
        self.assertIn("50.0%", body)
        self.assertIn("李四", body)
        self.assertIn("已确认（1）", body)

    def test_student_cannot_open_summary(self):
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(reverse("teacher-schedules")).status_code, 403)

    def test_detail_shows_entries_for_selected_student(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-schedules"), {"student": "张三", "week": 3})
        body = response.content.decode("utf-8")
        self.assertIn("第 1–16 周", body)
        self.assertIn("A101", body)
        self.assertIn("第 3 周", body)

    def test_csv_export_has_header_and_rows(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-schedules"), {"format": "csv"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response["Content-Type"])
        rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
        self.assertEqual(rows[0][:3], ["学校", "姓名", "修订"])
        self.assertEqual(rows[1][0], "示例学校")
        self.assertEqual(rows[1][1], "张三")


class TeacherSeesAbsenceTests(TeacherSchedulePageTests):
    """学生自助报备后，老师必须能在课表页看到——否则请假在老师那边等于没发生。"""

    def _report(self, student: str = "张三", day: str = "2099-01-05") -> None:
        from dashboard import plan_store

        plan_store.init_tables(self.ledger)
        plan_store.init_absence_tables(self.ledger)
        plan_store.report_absence(
            self.ledger, student_name=student, school_name="示例学校",
            dates=[day], reason="回家", schedule=demo_schedule(),
        )

    def test_absence_shows_up_in_confirmed_list(self):
        self._report()
        self.client.force_login(self.teacher)
        body = self.client.get(reverse("teacher-schedules")).content.decode("utf-8")
        self.assertIn("已报备（学生自助，无需审批）", body)
        self.assertIn("2099-01-05", body)
        self.assertIn("回家", body)

    def test_absence_shows_up_even_without_schedule(self):
        """没确认课表的学生也可能报备，不能因为没课表就把这条信息藏了。"""
        self._report(student="李四")
        self.client.force_login(self.teacher)
        body = self.client.get(reverse("teacher-schedules")).content.decode("utf-8")
        self.assertIn("报备 1 天", body)

    def test_past_absences_do_not_clutter_the_page(self):
        """已经过去的日子没必要一直挂着，老师关心的是「接下来谁不在」。"""
        self._report(day="2000-01-03")
        self.client.force_login(self.teacher)
        body = self.client.get(reverse("teacher-schedules")).content.decode("utf-8")
        self.assertNotIn("2000-01-03", body)
