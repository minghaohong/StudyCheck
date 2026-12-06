# -*- coding: utf-8 -*-
"""课表分析 + 智能排档后端测试（0.15.0）。

只测新增内容，不动现有接口：
- 分析单测：空闲区间、冲突（单双周）、每周学时、周次推算、防御性空课表。
- 估算单测：认领/下发任务三档时长估算与依据文案。
- 接口测试：GET /api/student/timetable/、POST /api/student/timetable/import/、
  GET /api/student/smart-plan/（未导入、导入、冲突、鉴权、隐私、排档落位）。

学生姓名/学校一律用合成值（测试学生甲/乙、测试学校），不用真实学生信息。
周一夹具按他第 14 周周一的真实形状构造（大学外语 08:20–09:50、体育 10:10–11:40、
线性代数 14:20–16:50、程序设计实验 19:00–21:20；来源
~/workspace/timetable-weeks-14-18.md，企业微信逐周核对），
学期开始日 2026-08-31 只是夹具的数学假设（该日 +13 周 = 11 月 30 日第 14 周），
不是对真实开学日的断言。
"""

import json
from datetime import date, timedelta
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import DeviceToken, Profile
from dashboard import schedule_store, timetable_analysis
from dashboard.models import Assignment, ClaimRecord, LibraryItem, MarkdownLibraryItem
from dashboard.views.timetable_api import _assignment_minutes, _claim_minutes
from .tests import TemporaryReviewDatabaseMixin

SCHOOL = "测试学校"
STUDENT_A = "测试学生甲"
STUDENT_B = "测试学生乙"

# 2026-11-30 是周一；夹具里它是第 14 周周一。
SEMESTER_START = "2026-08-31"


def _entry(course, weekday, start, end, location="", weeks=None):
    return {
        "course": course, "weekday": weekday, "start": start, "end": end,
        "weeks": weeks or {"from": 1, "to": 18, "parity": "all"},
        "location": location, "source": "manual",
    }


def monday_payload(**overrides):
    """第 14 周周一真实形状 + 缺省偏好（每日 90 分钟、08:00–22:30、周末可排）。"""
    payload = {
        "schema_version": "1.0",
        "semester": {"name": "2026 秋", "start_date": SEMESTER_START, "weeks": 18},
        "preferences": {"daily_minutes": 90, "earliest": "08:00",
                        "latest": "22:30", "weekend_ok": True},
        "entries": [
            _entry("大学外语 I", 1, "08:20", "09:50", "定静 A207"),
            _entry("体育（一）", 1, "10:10", "11:40", "网球场"),
            _entry("线性代数", 1, "14:20", "16:50", "定静 508"),
            _entry("计算机程序设计实验", 1, "19:00", "21:20", "格物 506-1"),
        ],
        "unavailable": [],
    }
    payload.update(overrides)
    return payload


def _auth(raw_token):
    return {"HTTP_AUTHORIZATION": "Bearer " + raw_token}


def _make_student(username, student_name, school=SCHOOL):
    user = get_user_model().objects.create_user(username, password="test-pass")
    user.profile.school_name = school
    user.profile.student_name = student_name
    user.profile.save(update_fields=("school_name", "student_name"))
    _token, raw = DeviceToken.issue(
        user=user, device_id="dev-" + username, auth_mode=DeviceToken.AuthMode.PASSWORD,
    )
    return user, raw


def _make_teacher(username):
    user = get_user_model().objects.create_user(username, password="test-pass")
    user.profile.role = Profile.Role.TEACHER
    user.profile.save(update_fields=("role",))
    return user


class AnalysisTests(SimpleTestCase):
    def test_week14_monday_free_intervals_match_real_shape(self):
        result = timetable_analysis.analyze_timetable(monday_payload(), week=14)
        monday = result["days"][0]
        self.assertEqual(monday["weekday"], 1)
        self.assertEqual(monday["busy_minutes"], 90 + 90 + 150 + 140)
        self.assertEqual([(slot["start"], slot["end"]) for slot in monday["free"]], [
            ("08:00", "08:20"), ("09:50", "10:10"), ("11:40", "14:20"),
            ("16:50", "19:00"), ("21:20", "22:30"),
        ])
        self.assertEqual(monday["free_minutes"], 20 + 20 + 160 + 130 + 70)

    def test_conflict_only_when_weeks_overlap(self):
        payload = monday_payload(entries=[
            _entry("单周课", 1, "08:00", "09:00",
                   weeks={"from": 1, "to": 18, "parity": "odd"}),
            _entry("双周课", 1, "08:30", "09:30",
                   weeks={"from": 1, "to": 18, "parity": "even"}),
        ])
        self.assertEqual(timetable_analysis.analyze_timetable(payload, week=14)["conflicts"], [])
        payload["entries"][1]["weeks"] = {"from": 1, "to": 18, "parity": "all"}
        conflicts = timetable_analysis.analyze_timetable(payload, week=14)["conflicts"]
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["course_a"], "单周课")
        self.assertEqual(conflicts[0]["course_b"], "双周课")
        self.assertEqual((conflicts[0]["start"], conflicts[0]["end"]), ("08:30", "09:00"))

    def test_parity_weekly_minutes(self):
        payload = monday_payload()
        payload["entries"].append(
            _entry("实用外语口语", 3, "10:10", "12:30",
                   weeks={"from": 1, "to": 18, "parity": "odd"}))
        even = timetable_analysis.analyze_timetable(payload, week=14)
        self.assertEqual(even["weekly_class_minutes"], 470)
        self.assertEqual([c["course"] for c in even["courses"]], ["体育（一）", "大学外语 I", "线性代数", "计算机程序设计实验"])
        odd = timetable_analysis.analyze_timetable(payload, week=15)
        self.assertEqual(odd["weekly_class_minutes"], 470 + 140)
        spoken = next(c for c in odd["courses"] if c["course"] == "实用外语口语")
        self.assertEqual(spoken["weekly_minutes"], 140)

    def test_weekend_ok_false_leaves_no_free_time(self):
        payload = monday_payload()
        payload["preferences"]["weekend_ok"] = False
        result = timetable_analysis.analyze_timetable(payload, week=14)
        self.assertEqual(result["days"][5]["free"], [])
        self.assertEqual(result["days"][6]["free"], [])
        self.assertEqual(result["days"][5]["free_minutes"], 0)

    def test_semester_week_index(self):
        payload = monday_payload()
        self.assertEqual(timetable_analysis.semester_week_index(payload, date(2026, 8, 31)), 1)
        self.assertEqual(timetable_analysis.semester_week_index(payload, date(2026, 9, 6)), 1)
        self.assertEqual(timetable_analysis.semester_week_index(payload, date(2026, 9, 7)), 2)
        self.assertEqual(timetable_analysis.semester_week_index(payload, date(2026, 11, 30)), 14)
        self.assertEqual(timetable_analysis.semester_week_index(payload, date(2026, 8, 30)), 1)
        self.assertEqual(timetable_analysis.semester_week_index({"semester": {}}, date(2026, 11, 30)), 1)

    def test_empty_payload_is_defensive_not_500(self):
        result = timetable_analysis.analyze_timetable({})
        self.assertEqual(result["week"], 1)
        self.assertEqual(len(result["days"]), 7)
        self.assertEqual(result["conflicts"], [])
        self.assertEqual(result["free_minutes_total"], 870 * 7)


class EstimateTests(SimpleTestCase):
    def test_claim_prefers_estimated_hours(self):
        minutes, basis = _claim_minutes(SimpleNamespace(estimated_hours=2.0, episode_count=124))
        self.assertEqual((minutes, basis), (120, "条目预计时长 2 小时"))
        minutes, basis = _claim_minutes(SimpleNamespace(estimated_hours=1.5, episode_count=0))
        self.assertEqual((minutes, basis), (90, "条目预计时长 1.5 小时"))

    def test_claim_falls_back_to_episode_count(self):
        minutes, basis = _claim_minutes(SimpleNamespace(estimated_hours=0, episode_count=124))
        self.assertEqual((minutes, basis), (124 * 20, "共 124 集 × 每集约 20 分钟"))

    def test_claim_without_any_info_defaults_sixty(self):
        minutes, basis = _claim_minutes(SimpleNamespace(estimated_hours=0, episode_count=0))
        self.assertEqual((minutes, basis), (60, "无时长信息，按 60 分钟估算"))

    def test_assignment_prefers_min_learning_seconds(self):
        minutes, basis = _assignment_minutes(
            SimpleNamespace(min_learning_seconds=1800, required_videos=[]))
        self.assertEqual((minutes, basis), (30, "作业最低学习时长 30 分钟"))

    def test_assignment_falls_back_to_required_videos(self):
        minutes, basis = _assignment_minutes(
            SimpleNamespace(min_learning_seconds=0, required_videos=["v1", "v2", "v3"]))
        self.assertEqual((minutes, basis), (60, "共 3 个必看视频 × 每集约 20 分钟"))

    def test_assignment_without_any_info_defaults_sixty(self):
        minutes, basis = _assignment_minutes(
            SimpleNamespace(min_learning_seconds=0, required_videos=[]))
        self.assertEqual((minutes, basis), (60, "无时长信息，按 60 分钟估算"))


class TimetableApiTests(TemporaryReviewDatabaseMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.review_settings = self.settings(REVIEW_DATABASE_PATH=self.review_database_path)
        self.review_settings.enable()
        self.addCleanup(self.review_settings.disable)
        schedule_store.init_tables(self.review_database_path)
        self.teacher = _make_teacher("tt_teacher")
        self.student_a, self.raw_a = _make_student("tt_student_a", STUDENT_A)
        self.student_b, self.raw_b = _make_student("tt_student_b", STUDENT_B)
        self.md_item = MarkdownLibraryItem.objects.create(
            title="C++Qt 逐集作业",
            source_filename="cpp-qt.md",
            source_sha256="c" * 64,
            source_markdown="# C++Qt 逐集作业",
            validation={"ok": True},
            status=MarkdownLibraryItem.Status.APPROVED,
            created_by=self.teacher,
        )
        self.item = LibraryItem.objects.create(
            library_item_id="LIB-TEST-001",
            source_md=self.md_item,
            title="C++Qt 逐集作业",
            course_key="cpp-qt-test",
            episode_count=124,
            estimated_hours=2.0,
            status=LibraryItem.Status.LISTED,
            published_by=self.teacher,
            published_at=timezone.now(),
        )

    def _params(self, student=STUDENT_A, school=SCHOOL):
        return {"student_id": student, "school_name": school}

    def _import(self, payload, base_revision=0, raw=None):
        return self.client.post(
            reverse("api-student-timetable-import"),
            data=json.dumps({"payload": payload, "base_revision": base_revision}),
            content_type="application/json",
            **(_auth(raw or self.raw_a) if raw is not False else {}),
        )

    def _make_claim(self, *, days=3, claim_id="CLM-TEST-001", student=STUDENT_A):
        now = timezone.now()
        return ClaimRecord.objects.create(
            claim_id=claim_id,
            student_id=student,
            school_name=SCHOOL,
            library_item=self.item,
            assignment=None,
            status=ClaimRecord.Status.ACTIVE,
            start_at=now,
            deadline_at=now + timedelta(days=days),
        )

    def _make_assigned(self, title, deadline_at, **kwargs):
        return Assignment.objects.create(
            title=title,
            school_name=SCHOOL,
            created_by=self.teacher,
            status=Assignment.Status.PUBLISHED,
            deadline_at=deadline_at,
            **kwargs,
        )

    def test_get_without_timetable_returns_not_imported(self):
        resp = self.client.get(reverse("api-student-timetable"), self._params())
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertFalse(data["has_timetable"])
        self.assertEqual(data["message"], "未导入课表")
        self.assertIsNone(data["analysis"])

    def test_import_then_get_returns_analysis(self):
        resp = self._import(monday_payload())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["revision"], 1)
        resp = self.client.get(reverse("api-student-timetable"),
                               {**self._params(), "week": 14})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["has_timetable"])
        self.assertEqual(data["week"], 14)
        monday = data["analysis"]["days"][0]
        self.assertEqual(monday["free_minutes"], 400)
        self.assertEqual(data["analysis"]["weekly_class_minutes"], 470)

    def test_import_same_payload_is_unchanged(self):
        self.assertEqual(self._import(monday_payload()).status_code, 200)
        resp = self._import(monday_payload())
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["unchanged"])
        self.assertEqual(resp.json()["revision"], 1)

    def test_import_empty_schedule_400(self):
        payload = monday_payload(entries=[])
        resp = self._import(payload)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"]["code"], "EMPTY_SCHEDULE")

    def test_import_revision_conflict_409(self):
        self.assertEqual(self._import(monday_payload()).status_code, 200)
        changed = monday_payload()
        changed["entries"][0]["course"] = "大学外语 I（改）"
        resp = self._import(changed, base_revision=0)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error"]["code"], "REVISION_CONFLICT")

    def test_import_without_token_401(self):
        resp = self._import(monday_payload(), raw=False)
        self.assertEqual(resp.status_code, 401)

    def test_other_student_cannot_see_my_timetable(self):
        self.assertEqual(self._import(monday_payload()).status_code, 200)
        resp = self.client.get(reverse("api-student-timetable"), self._params(student=STUDENT_B))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.json()["has_timetable"])

    def test_smart_plan_without_timetable_is_empty(self):
        resp = self.client.get(reverse("api-student-smart-plan"), self._params())
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertFalse(data["has_timetable"])
        self.assertEqual(data["message"], "未导入课表")
        self.assertEqual(data["plan"]["items"], [])
        self.assertEqual(data["plan"]["unscheduled"], [])

    def test_smart_plan_schedules_tasks_in_free_time(self):
        self.assertEqual(self._import(monday_payload()).status_code, 200)
        self._make_claim(days=3)
        self._make_assigned("必修甲", timezone.now() + timedelta(days=5),
                            min_learning_seconds=1800)
        resp = self.client.get(reverse("api-student-smart-plan"), self._params())
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["has_timetable"])
        self.assertEqual(data["analysis"]["days"][0]["free_minutes"], 400)
        by_id = {task["task_id"]: task for task in data["tasks"]}
        self.assertEqual(by_id["claim:CLM-TEST-001"]["minutes"], 120)
        self.assertEqual(by_id["claim:CLM-TEST-001"]["estimate_basis"], "条目预计时长 2 小时")
        assigned = next(t for t in data["tasks"] if t["source"] == "assigned")
        self.assertEqual(assigned["minutes"], 30)
        self.assertEqual(assigned["estimate_basis"], "作业最低学习时长 30 分钟")
        plan = data["plan"]
        self.assertEqual(plan["totals"]["planned_minutes"], 150)
        self.assertEqual(plan["unscheduled"], [])
        today = timezone.localtime(timezone.now()).date()
        for item in plan["items"]:
            day = date.fromisoformat(item["date"])
            self.assertGreaterEqual(day, today)
            self.assertLessEqual(day, today + timedelta(days=6))
            self.assertNotEqual(day.weekday(), 6)  # 周日默认不排
            self.assertGreaterEqual(item["start"], "08:00")
            self.assertLessEqual(item["end"], "22:30")

    def test_smart_plan_overdue_task_first(self):
        self.assertEqual(self._import(monday_payload()).status_code, 200)
        self._make_assigned("已逾期必修", timezone.now() - timedelta(days=1),
                            min_learning_seconds=600)
        self._make_claim(days=5)
        resp = self.client.get(reverse("api-student-smart-plan"), self._params())
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["tasks"][0]["is_overdue"])
        self.assertEqual(data["tasks"][0]["source"], "assigned")
        placed = {item["task_id"] for item in data["plan"]["items"]}
        self.assertIn(data["tasks"][0]["task_id"], placed)
