# -*- coding: utf-8 -*-
"""学习日历 / 截止总览后端测试（0.15.0 第一批 O4）。

只测新增的两个只读聚合接口，不动现有接口：
- GET /api/student/calendar/（学生端，只返回自己的截止）
- GET /api/teacher/calendar/（教师端，全班截止分布）

学生姓名/学校一律用合成值（测试学生甲/乙/丙、测试学校/另一学校），
不用真实学生信息。学生口径与 tests_library.py 的 LibraryTestBase 同款
（Profile + DeviceToken），本文件自带一份最小 setup，不跨文件 import
测试基类（tests_library.py 的基类随 0.14.0 演进，跨文件复用会脆弱）。
"""
import json
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import DeviceToken, Profile
from dashboard.models import Assignment, ClaimRecord, LibraryItem, MarkdownLibraryItem
from .tests import TemporaryReviewDatabaseMixin

SCHOOL = "测试学校"
OTHER_SCHOOL = "另一学校"
STUDENT_A = "测试学生甲"
STUDENT_B = "测试学生乙"
STUDENT_C = "测试学生丙"

STUDENT_MD = """# C++Qt 逐集作业

- P001 第一集｜00:10:00｜https://www.bilibili.com/video/BV1test001
- P002 第二集｜00:12:00｜https://www.bilibili.com/video/BV1test002

## 参考答案
SECRET_TEACHER_ANSWER_LINE

- 答案：SECRET_INLINE_ANSWER
"""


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


def _local_date(moment):
    return timezone.localtime(moment).date().isoformat()


class CalendarTestBase(TemporaryReviewDatabaseMixin, TestCase):
    # 退回接口先读评审库确认有无提交（评审库不可用时 503、不放行），
    # 本轮有退回用例，所以像 tests_library.py 的 WithdrawTests 一样
    # 提供临时评审库，否则 REVIEW_DATABASE_PATH 指向不存在的临时路径时
    # 退回调用报 503（0.14.0 后端落盘时踩过的坑）。
    def setUp(self):
        super().setUp()
        self.review_settings = self.settings(REVIEW_DATABASE_PATH=self.review_database_path)
        self.review_settings.enable()
        self.addCleanup(self.review_settings.disable)
        self.teacher = _make_teacher("cal_teacher")
        self.student_a, self.raw_a = _make_student("cal_student_a", STUDENT_A)
        self.student_b, self.raw_b = _make_student("cal_student_b", STUDENT_B)
        self.student_c, self.raw_c = _make_student(
            "cal_student_c", STUDENT_C, school=OTHER_SCHOOL)
        self.profile_a = self.student_a.profile
        self.md_item = MarkdownLibraryItem.objects.create(
            title="C++Qt 逐集作业",
            source_filename="cpp-qt.md",
            source_sha256="b" * 64,
            source_markdown=STUDENT_MD,
            validation={"ok": True, "cards": 2, "format": "single_card"},
            status=MarkdownLibraryItem.Status.APPROVED,
            review_note="抽查 P001/P002 结构通过。",
            created_by=self.teacher,
        )
        self.item = LibraryItem.objects.create(
            library_item_id="LIB-20261204-001",
            source_md=self.md_item,
            title="C++Qt 逐集作业",
            course_key="cpp-qt-124",
            episode_count=124,
            estimated_hours=20.5,
            difficulty="B",
            audience_text="计科学生",
            default_days=14,
            status=LibraryItem.Status.LISTED,
            published_by=self.teacher,
            published_at=timezone.now(),
        )
        self.student_url = reverse("api-student-calendar")
        self.teacher_url = reverse("api-teacher-calendar")

    def _params(self, student=STUDENT_A, school=SCHOOL):
        return {"student_id": student, "school_name": school}

    def _claim(self, raw=None, days=14):
        return self.client.post(
            reverse("api-library-claim", kwargs={"library_item_id": self.item.library_item_id}),
            data=json.dumps({"days": days}),
            content_type="application/json",
            **_auth(raw or self.raw_a),
        )

    def _student_calendar(self, **params):
        return self.client.get(self.student_url, self._params(**params))

    def _make_assigned(self, title, deadline_at, *, school=SCHOOL,
                       target_profiles=(), opens_at=None):
        assignment = Assignment.objects.create(
            title=title,
            school_name=school,
            created_by=self.teacher,
            status=Assignment.Status.PUBLISHED,
            opens_at=opens_at,
            deadline_at=deadline_at,
        )
        if target_profiles:
            assignment.target_students.set(list(target_profiles))
        return assignment

    @staticmethod
    def _entries_by_date(payload):
        return {day["date"]: day["entries"] for day in payload["days"]}


class StudentCalendarTests(CalendarTestBase):
    def test_groups_by_deadline_date_sorted(self):
        now = timezone.now()
        first = self._make_assigned("必修甲", now + timedelta(days=5))
        second = self._make_assigned("必修乙", now + timedelta(days=2))
        response = self._student_calendar()
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["student_id"], STUDENT_A)
        self.assertEqual(payload["total"], 2)
        dates = [day["date"] for day in payload["days"]]
        self.assertEqual(dates, sorted(dates))
        self.assertEqual(dates, [_local_date(second.deadline_at), _local_date(first.deadline_at)])
        by_date = self._entries_by_date(payload)
        self.assertEqual([item["title"] for item in by_date[_local_date(second.deadline_at)]], ["必修乙"])
        self.assertEqual(by_date[_local_date(first.deadline_at)][0]["source"], "assigned")

    def test_claim_and_assignment_dedupe_single_entry(self):
        response = self._claim(days=14)
        self.assertEqual(response.status_code, 201)
        claim = ClaimRecord.objects.get(claim_id=response.json()["claim_id"])
        payload = self._student_calendar().json()
        self.assertEqual(payload["total"], 1)
        entry = payload["days"][0]["entries"][0]
        self.assertEqual(entry["source"], "claim")
        self.assertEqual(entry["claim_id"], claim.claim_id)
        self.assertEqual(entry["assignment_id"], claim.assignment.assignment_id)
        # 展示截止以 Assignment.deadline_at 为准，两处延期同步后一致。
        self.assertEqual(entry["deadline_at"], claim.assignment.deadline_at.isoformat())
        self.assertEqual(entry["claim_deadline_at"], claim.deadline_at.isoformat())

    def test_extend_moves_deadline_to_new_date(self):
        response = self._claim(days=14)
        claim_id = response.json()["claim_id"]
        old_deadline = ClaimRecord.objects.get(claim_id=claim_id).deadline_at
        extend = self.client.post(
            reverse("api-library-claim-extend", kwargs={"claim_id": claim_id}),
            data=json.dumps({}),
            content_type="application/json",
            **_auth(self.raw_a),
        )
        self.assertEqual(extend.status_code, 200)
        claim = ClaimRecord.objects.get(claim_id=claim_id)
        self.assertEqual(claim.deadline_at - old_deadline, timedelta(days=7))
        claim.assignment.refresh_from_db()
        self.assertEqual(claim.assignment.deadline_at, claim.deadline_at)
        payload = self._student_calendar().json()
        self.assertEqual(payload["total"], 1)
        dates = [day["date"] for day in payload["days"]]
        self.assertNotIn(_local_date(old_deadline), dates)
        self.assertIn(_local_date(claim.deadline_at), dates)

    def test_withdrawn_claim_hidden(self):
        claim_id = self._claim(days=14).json()["claim_id"]
        withdraw = self.client.post(
            reverse("api-library-claim-withdraw", kwargs={"claim_id": claim_id}),
            data=json.dumps({}),
            content_type="application/json",
            **_auth(self.raw_a),
        )
        self.assertEqual(withdraw.status_code, 200)
        payload = self._student_calendar().json()
        self.assertEqual(payload["total"], 0)
        self.assertEqual(payload["days"], [])

    def test_completed_and_abandoned_claims_hidden(self):
        claim_id = self._claim(days=14).json()["claim_id"]
        claim = ClaimRecord.objects.get(claim_id=claim_id)
        claim.status = ClaimRecord.Status.COMPLETED
        claim.save(update_fields=["status"])
        self.assertEqual(self._student_calendar().json()["total"], 0)
        claim.status = ClaimRecord.Status.ABANDONED
        claim.save(update_fields=["status"])
        self.assertEqual(self._student_calendar().json()["total"], 0)

    def test_overdue_mandatory_assignment_shown(self):
        # 决定性用例：GET /api/assignments/ 会把已过期的必修任务过滤掉
        # （_assignment_is_open），日历必须把它列出来并标已逾期。
        now = timezone.now()
        overdue = self._make_assigned("过期必修", now - timedelta(days=1))
        payload = self._student_calendar().json()
        self.assertEqual(payload["total"], 1)
        entry = payload["days"][0]["entries"][0]
        self.assertEqual(entry["deadline_date"], _local_date(overdue.deadline_at))
        self.assertTrue(entry["is_overdue"])
        self.assertFalse(entry["is_soon"])
        self.assertEqual(entry["days_until"], -1)
        self.assertEqual(payload["days"][0]["overdue_count"], 1)

    def test_soon_window_three_days(self):
        now = timezone.now()
        self._make_assigned("今天截止", now + timedelta(hours=5))
        self._make_assigned("三天后", now + timedelta(days=3))
        self._make_assigned("四天后", now + timedelta(days=4))
        payload = self._student_calendar().json()
        by_date = self._entries_by_date(payload)
        self.assertTrue(by_date[_local_date(now + timedelta(hours=5))][0]["is_soon"])
        self.assertTrue(by_date[_local_date(now + timedelta(days=3))][0]["is_soon"])
        self.assertFalse(by_date[_local_date(now + timedelta(days=4))][0]["is_soon"])
        self.assertEqual(by_date[_local_date(now + timedelta(days=3))][0]["days_until"], 3)

    def test_privacy_only_own_claims(self):
        self._claim(days=14)
        self._make_assigned("全校必修", timezone.now() + timedelta(days=6))
        mine = self._student_calendar().json()
        self.assertEqual(mine["total"], 2)
        others = self._student_calendar(student=STUDENT_B).json()
        self.assertEqual(others["total"], 1)
        self.assertEqual(others["days"][0]["entries"][0]["title"], "全校必修")
        self.assertEqual(others["days"][0]["entries"][0]["source"], "assigned")
        self.assertNotIn("C++Qt 逐集作业", [item["title"] for day in others["days"] for item in day["entries"]])

    def test_unknown_student_empty_and_missing_student_id_400(self):
        payload = self._student_calendar(student="不存在的学生").json()
        self.assertEqual(payload["total"], 0)
        self.assertEqual(payload["days"], [])
        response = self.client.get(self.student_url, {"school_name": SCHOOL})
        self.assertEqual(response.status_code, 400)

    def test_no_deadline_assignment_excluded(self):
        self._make_assigned("无截止必修", None)
        self._make_assigned("有截止必修", timezone.now() + timedelta(days=2))
        payload = self._student_calendar().json()
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["days"][0]["entries"][0]["title"], "有截止必修")

    def test_upcoming_assignment_included(self):
        now = timezone.now()
        upcoming = self._make_assigned(
            "未开放必修", now + timedelta(days=10), opens_at=now + timedelta(days=1))
        payload = self._student_calendar().json()
        self.assertEqual(payload["total"], 1)
        entry = payload["days"][0]["entries"][0]
        self.assertTrue(entry["is_upcoming"])
        self.assertFalse(entry["is_overdue"])
        self.assertEqual(entry["deadline_date"], _local_date(upcoming.deadline_at))

    def test_pending_claim_without_assignment_shown(self):
        now = timezone.now()
        claim = ClaimRecord.objects.create(
            claim_id="CLM-20261204-0001",
            student_id=STUDENT_A,
            school_name=SCHOOL,
            library_item=self.item,
            assignment=None,
            status=ClaimRecord.Status.ACTIVE,
            start_at=now,
            deadline_at=now + timedelta(days=6),
        )
        payload = self._student_calendar().json()
        self.assertEqual(payload["total"], 1)
        entry = payload["days"][0]["entries"][0]
        self.assertIsNone(entry["assignment_id"])
        self.assertEqual(entry["claim_id"], claim.claim_id)
        self.assertEqual(entry["deadline_at"], claim.deadline_at.isoformat())
        self.assertEqual(entry["claim_deadline_at"], claim.deadline_at.isoformat())

    def test_overdue_claim_shown(self):
        claim_id = self._claim(days=14).json()["claim_id"]
        claim = ClaimRecord.objects.get(claim_id=claim_id)
        claim.status = ClaimRecord.Status.OVERDUE
        claim.save(update_fields=["status"])
        payload = self._student_calendar().json()
        self.assertEqual(payload["total"], 1)
        entry = payload["days"][0]["entries"][0]
        self.assertEqual(entry["status"], "overdue")
        self.assertEqual(entry["status_label"], "已逾期")

    def test_closed_assignment_hidden(self):
        assignment = self._make_assigned("已关必修", timezone.now() + timedelta(days=2))
        assignment.status = Assignment.Status.CLOSED
        assignment.save(update_fields=["status"])
        self.assertEqual(self._student_calendar().json()["total"], 0)


class TeacherCalendarTests(CalendarTestBase):
    def test_teacher_sees_both_students_claims(self):
        self._claim(days=14)
        self._claim(raw=self.raw_b, days=7)
        self.client.force_login(self.teacher)
        response = self.client.get(self.teacher_url)
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["total"], 2)
        students = sorted(
            item["student_id"] for day in payload["days"] for item in day["entries"])
        self.assertEqual(students, sorted([STUDENT_A, STUDENT_B]))

    def test_student_forbidden(self):
        self.client.force_login(self.student_a)
        self.assertEqual(self.client.get(self.teacher_url).status_code, 403)

    def test_school_filter(self):
        self._claim(days=14)
        self._claim(raw=self.raw_c, days=14)
        self.client.force_login(self.teacher)
        payload = self.client.get(self.teacher_url, {"school_name": SCHOOL}).json()
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["days"][0]["entries"][0]["student_id"], STUDENT_A)
        payload = self.client.get(self.teacher_url, {"school_name": OTHER_SCHOOL}).json()
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["days"][0]["entries"][0]["student_id"], STUDENT_C)

    def test_teacher_day_counts_split_claim_and_assigned(self):
        now = timezone.now()
        self._claim(days=14)
        claim = ClaimRecord.objects.get(student_id=STUDENT_A)
        self._make_assigned("同天必修", claim.deadline_at)
        self.client.force_login(self.teacher)
        payload = self.client.get(self.teacher_url).json()
        self.assertEqual(payload["total"], 2)
        self.assertEqual(len(payload["days"]), 1)
        day = payload["days"][0]
        self.assertEqual(day["date"], _local_date(claim.deadline_at))
        self.assertEqual(day["claim_count"], 1)
        self.assertEqual(day["assigned_count"], 1)
