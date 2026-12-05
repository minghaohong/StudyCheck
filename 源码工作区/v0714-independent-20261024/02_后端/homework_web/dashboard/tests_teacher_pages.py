# -*- coding: utf-8 -*-
"""O2 徽章教师页 + O4 日历教师页测试（0.15.0 第一批新增）。

覆盖：两页教师能打开、内容对、筛选对、权限对；O2 手动颁发 POST：
COMPLETED 状态认领可颁发、无完成不颁发、学生 POST 403。

学生姓名/学校一律用合成值（测试学生甲/乙、测试学校/另一学校），不用
真实学生信息。评审库用 TemporaryReviewDatabaseMixin 的临时库，不碰
真实数据。基类自带最小 setup，不跨文件 import 测试基类。
"""
import json
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import DeviceToken, Profile
from dashboard.badges import ensure_default_definitions
from dashboard.models import (
    Assignment,
    BadgeDefinition,
    ClaimRecord,
    LibraryItem,
    MarkdownLibraryItem,
    StudentBadge,
)
from .tests import TemporaryReviewDatabaseMixin

SCHOOL = "测试学校"
OTHER_SCHOOL = "另一学校"
STUDENT_A = "测试学生甲"
STUDENT_B = "测试学生乙"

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
    user = get_user_model().objects.create_user(username, password="<redacted>")
    user.profile.school_name = school
    user.profile.student_name = student_name
    user.profile.save(update_fields=("school_name", "student_name"))
    _token, raw = DeviceToken.issue(
        user=user, device_id="dev-" + username, auth_mode=DeviceToken.AuthMode.PASSWORD,
    )
    return user, raw


def _make_teacher(username):
    user = get_user_model().objects.create_user(username, password="<redacted>")
    user.profile.role = Profile.Role.TEACHER
    user.profile.save(update_fields=("role",))
    return user


def _local_date(moment):
    return timezone.localtime(moment).date().isoformat()


class TeacherPagesTestBase(TemporaryReviewDatabaseMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.review_settings = self.settings(REVIEW_DATABASE_PATH=self.review_database_path)
        self.review_settings.enable()
        self.addCleanup(self.review_settings.disable)
        self.teacher = _make_teacher("tp_teacher")
        self.student_a, self.raw_a = _make_student("tp_student_a", STUDENT_A)
        self.student_b, self.raw_b = _make_student("tp_student_b", STUDENT_B, school=OTHER_SCHOOL)
        self.md_item = MarkdownLibraryItem.objects.create(
            title="C++Qt 逐集作业",
            source_filename="cpp-qt.md",
            source_sha256="c" * 64,
            source_markdown=STUDENT_MD,
            validation={"ok": True, "cards": 2, "format": "single_card"},
            status=MarkdownLibraryItem.Status.APPROVED,
            review_note="抽查 P001/P002 结构通过。",
            created_by=self.teacher,
        )
        self.item = LibraryItem.objects.create(
            library_item_id="LIB-20261204-002",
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
        self.badges_url = reverse("teacher-library-badges")
        self.calendar_url = reverse("teacher-library-calendar")

    def _claim(self, raw=None, days=14):
        return self.client.post(
            reverse("api-library-claim", kwargs={"library_item_id": self.item.library_item_id}),
            data=json.dumps({"days": days}),
            content_type="application/json",
            **_auth(raw or self.raw_a),
        )

    def _make_assigned(self, title, deadline_at, *, school=SCHOOL):
        return Assignment.objects.create(
            title=title,
            school_name=school,
            created_by=self.teacher,
            status=Assignment.Status.PUBLISHED,
            deadline_at=deadline_at,
        )


class BadgesPageTests(TeacherPagesTestBase):
    def _seed_definitions_and_records(self):
        definitions = ensure_default_definitions()
        course = StudentBadge.objects.create(
            badge=definitions["course-complete"],
            student_id=STUDENT_A,
            school_name=SCHOOL,
            library_item=self.item,
            scope_key="cpp-qt-124",
            source="sweep",
        )
        milestone = StudentBadge.objects.create(
            badge=definitions["perfect-score"],
            student_id=STUDENT_B,
            school_name=OTHER_SCHOOL,
            library_item=None,
            scope_key="perfect-score",
            source="backfill",
        )
        return definitions, course, milestone

    def test_teacher_can_open_and_sees_definitions(self):
        ensure_default_definitions()
        self.client.force_login(self.teacher)
        response = self.client.get(self.badges_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "徽章管理")
        self.assertContains(response, "课程完成")
        self.assertContains(response, "满分通过")
        self.assertContains(response, "course-complete")
        self.assertContains(response, "perfect-score")
        # 规则只写 badges.py 已有的：课程完成按 SC-31 口径，里程碑满分每人一枚。
        self.assertContains(response, "完成一门课程")
        self.assertContains(response, "单份作业满分、每人最多一枚")
        self.assertContains(response, "全部课程")

    def test_records_and_filters(self):
        _definitions, course, milestone = self._seed_definitions_and_records()
        self.client.force_login(self.teacher)
        response = self.client.get(self.badges_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, STUDENT_A)
        self.assertContains(response, STUDENT_B)
        self.assertContains(response, "日常颁发")
        self.assertContains(response, "历史补发")
        # 里程碑无关联课程时写“—”。
        self.assertContains(response, "关联课程：—")
        # 按课程筛选：只剩课程徽章。
        response = self.client.get(self.badges_url, {"course": "cpp-qt-124"})
        self.assertContains(response, STUDENT_A)
        self.assertNotContains(response, STUDENT_B)
        # 里程碑选项：只剩里程碑。
        response = self.client.get(self.badges_url, {"course": "__milestone__"})
        self.assertContains(response, STUDENT_B)
        self.assertNotContains(response, STUDENT_A)
        # 按学生 / 学校筛选。
        response = self.client.get(self.badges_url, {"student": STUDENT_A})
        self.assertContains(response, STUDENT_A)
        self.assertNotContains(response, STUDENT_B)
        response = self.client.get(self.badges_url, {"school": OTHER_SCHOOL})
        self.assertContains(response, STUDENT_B)
        self.assertNotContains(response, STUDENT_A)

    def test_award_completed_claim(self):
        response = self._claim(days=14)
        self.assertEqual(response.status_code, 201)
        claim = ClaimRecord.objects.get(claim_id=response.json()["claim_id"])
        claim.status = ClaimRecord.Status.COMPLETED
        claim.save(update_fields=("status",))
        self.client.force_login(self.teacher)
        response = self.client.post(
            self.badges_url,
            {"action": "award", "student_id": STUDENT_A, "school_name": SCHOOL},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "已颁发 1 枚课程徽章、0 枚里程碑徽章")
        self.assertEqual(
            StudentBadge.objects.filter(student_id=STUDENT_A, school_name=SCHOOL).count(), 1,
        )
        record = StudentBadge.objects.get(student_id=STUDENT_A, school_name=SCHOOL)
        self.assertEqual(record.badge.code, "course-complete")
        self.assertEqual(record.library_item, self.item)

    def test_award_without_completion_awards_nothing(self):
        response = self._claim(days=14)
        self.assertEqual(response.status_code, 201)
        self.client.force_login(self.teacher)
        response = self.client.post(
            self.badges_url,
            {"action": "award", "student_id": STUDENT_A, "school_name": SCHOOL},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "没有可颁发的徽章")
        self.assertEqual(
            StudentBadge.objects.filter(student_id=STUDENT_A, school_name=SCHOOL).count(), 0,
        )

    def test_award_requires_student_and_school(self):
        self.client.force_login(self.teacher)
        response = self.client.post(
            self.badges_url,
            {"action": "award", "student_id": "", "school_name": SCHOOL},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "学生标识与学校必填")
        self.assertEqual(StudentBadge.objects.count(), 0)


class CalendarPageTests(TeacherPagesTestBase):
    def test_teacher_can_open_and_sees_entries(self):
        now = timezone.now()
        assigned = self._make_assigned("必修乙", now + timedelta(days=2))
        claim_response = self._claim(days=14)
        self.assertEqual(claim_response.status_code, 201)
        claim = ClaimRecord.objects.get(claim_id=claim_response.json()["claim_id"])
        self.client.force_login(self.teacher)
        response = self.client.get(self.calendar_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "学习日历")
        self.assertContains(response, "共 2 个截止")
        self.assertContains(response, "必修乙")
        # 默认选中最近一个非全逾期日（+2 天那天），详情区已渲染当天条目。
        self.assertContains(response, _local_date(assigned.deadline_at))
        self.assertContains(response, "还有 2 天")
        # 点认领那天：详情区渲染认领条目（学生姓名与学校）。
        response = self.client.get(
            self.calendar_url, {"day": _local_date(claim.deadline_at)},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "C++Qt 逐集作业")
        self.assertContains(response, STUDENT_A)

    def test_overdue_day_marked_and_selectable(self):
        now = timezone.now()
        overdue = self._make_assigned("已逾期必修", now - timedelta(days=2))
        self._make_assigned("临近必修", now + timedelta(days=2))
        self.client.force_login(self.teacher)
        response = self.client.get(self.calendar_url)
        self.assertEqual(response.status_code, 200)
        # 红标只用接口返回的 overdue_count：逾期格子带 overdue 类。
        self.assertContains(response, "cal-day-overdue")
        self.assertContains(response, "cal-day-soon")
        # 点某天：服务端渲染当天条目，文案用接口的 days_until。
        response = self.client.get(
            self.calendar_url, {"day": _local_date(overdue.deadline_at)},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "已逾期必修")
        self.assertContains(response, "已逾期 2 天")

    def test_month_param_and_school_filter(self):
        now = timezone.now()
        assigned = self._make_assigned("必修乙", now + timedelta(days=2))
        self.client.force_login(self.teacher)
        month_key = _local_date(assigned.deadline_at)[:7]
        response = self.client.get(self.calendar_url, {"month": month_key})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "必修乙")
        # 非法 month 回落到当月，不 500。
        response = self.client.get(self.calendar_url, {"month": "2026-13"})
        self.assertEqual(response.status_code, 200)
        # 学校过滤透传给接口：另一学校看不到测试学校的数据。
        response = self.client.get(self.calendar_url, {"school_name": OTHER_SCHOOL})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "共 0 个截止")
        self.assertNotContains(response, "必修乙")

    def test_claim_entry_shows_student(self):
        self._claim(days=14)
        self.client.force_login(self.teacher)
        response = self.client.get(self.calendar_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, STUDENT_A)
        self.assertContains(response, SCHOOL)


class BadgesPageFollowupTests(TeacherPagesTestBase):
    """VERIFICATION §5 两项后续：GET 自动建默认定义 + 颁发记录分页。

    继承 TeacherPagesTestBase（教师用户 + 一门已上架课程 cpp-qt-124）。
    不继承 BadgesPageTests，避免父类的 5 个测试在子类里重复跑一遍。
    """

    def _seed_records(self, count, school=SCHOOL):
        """造 count 条颁发记录（学生标识 分页学生00..，同一枚课程徽章）。"""
        ensure_default_definitions()
        course_badge = BadgeDefinition.objects.get(code="course-complete")
        StudentBadge.objects.bulk_create([
            StudentBadge(
                badge=course_badge,
                student_id="分页学生%02d" % i,
                school_name=school,
                library_item=self.item,
                scope_key=self.item.course_key,
                source="sweep",
            )
            for i in range(count)
        ])

    def test_first_visit_creates_default_definitions(self):
        self.assertEqual(BadgeDefinition.objects.count(), 0)
        self.client.force_login(self.teacher)
        response = self.client.get(self.badges_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(BadgeDefinition.objects.count(), 2)
        self.assertContains(response, "course-complete")
        self.assertContains(response, "课程完成")
        response = self.client.get(self.badges_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(BadgeDefinition.objects.count(), 2)

    def test_get_does_not_modify_existing_definitions(self):
        # 本项是回归防护：GET 只建缺失的定义，已有的一行不改。
        # 未改代码时它也通过（GET 本来就不写），fail-before 只看其余 8 项。
        ensure_default_definitions()
        definition = BadgeDefinition.objects.get(code="course-complete")
        definition.name = "改名测试"
        definition.save()
        self.client.force_login(self.teacher)
        response = self.client.get(self.badges_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(BadgeDefinition.objects.count(), 2)
        self.assertContains(response, "改名测试")
        self.assertEqual(
            BadgeDefinition.objects.get(code="course-complete").name, "改名测试"
        )

    def test_records_paginated_default_50(self):
        self._seed_records(55)
        self.client.force_login(self.teacher)
        response = self.client.get(self.badges_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["records"]), 50)
        self.assertEqual(response.context["records_total_pages"], 2)
        self.assertEqual(response.context["records_page"], 1)
        self.assertEqual(response.context["records_page_size"], 50)
        self.assertEqual(response.context["records_total"], 55)
        self.assertContains(response, "第 1 / 2 页")

    def test_records_second_page(self):
        self._seed_records(55)
        self.client.force_login(self.teacher)
        response = self.client.get(self.badges_url, {"page": 2})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["records"]), 5)
        self.assertContains(response, "第 2 / 2 页")
        self.assertContains(response, "分页学生00")
        self.assertNotContains(response, "分页学生54")

    def test_records_page_size_param(self):
        self._seed_records(55)
        self.client.force_login(self.teacher)
        response = self.client.get(self.badges_url, {"page_size": 10})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["records"]), 10)
        self.assertEqual(response.context["records_total_pages"], 6)

    def test_records_invalid_page_params(self):
        self._seed_records(55)
        self.client.force_login(self.teacher)
        response = self.client.get(self.badges_url, {"page": "abc"})
        self.assertEqual(response.context["records_page"], 1)
        response = self.client.get(self.badges_url, {"page": "0"})
        self.assertEqual(response.context["records_page"], 1)
        response = self.client.get(self.badges_url, {"page_size": "0"})
        self.assertEqual(response.context["records_page_size"], 1)
        self.assertEqual(response.context["records_total_pages"], 55)
        response = self.client.get(self.badges_url, {"page_size": "500"})
        self.assertEqual(response.context["records_page_size"], 100)
        self.assertEqual(len(response.context["records"]), 55)
        self.assertEqual(response.context["records_total_pages"], 1)

    def test_page_beyond_last_shows_empty_state(self):
        self._seed_records(55)
        self.client.force_login(self.teacher)
        response = self.client.get(self.badges_url, {"page": 999})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "当前没有符合条件的颁发记录")

    def test_pagination_preserves_filters(self):
        self._seed_records(55)
        self.client.force_login(self.teacher)
        response = self.client.get(self.badges_url, {"school": SCHOOL, "page": 2})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "第 2 / 2 页")
        self.assertContains(response, "school=")

    def test_pager_hidden_on_single_page(self):
        self._seed_records(2)
        self.client.force_login(self.teacher)
        response = self.client.get(self.badges_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["records_total_pages"], 1)
        self.assertNotContains(response, "pagination-nav")


class TeacherPagesPermissionTests(TeacherPagesTestBase):
    def test_student_forbidden_on_both_pages(self):
        self.client.force_login(self.student_a)
        self.assertEqual(self.client.get(self.badges_url).status_code, 403)
        self.assertEqual(self.client.get(self.calendar_url).status_code, 403)
        response = self.client.post(
            self.badges_url,
            {"action": "award", "student_id": STUDENT_A, "school_name": SCHOOL},
        )
        self.assertEqual(response.status_code, 403)

    def test_anonymous_redirects_to_login(self):
        response = self.client.get(self.badges_url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"].lower())
        response = self.client.get(self.calendar_url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"].lower())
