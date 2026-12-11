# -*- coding: utf-8 -*-
"""SC-01b：只读教师角色 + 管理员操作日志的测试。

覆盖：
- 只读教师能看教师页（工作台、评分队列、操作日志页），横幅提示只读模式；
- 只读教师的写操作一律 403（批量评分、发通知、发提醒、开除、账号管理），
  且不产生业务数据；拦截本身记一条日志；登出仍可走；
- 教师的批量评分 / 发通知 / 发提醒、管理员的账号修改、开除执行，
  成功后都在 AdminActionLog 留一条（操作人、时间、对象、原因齐全）；
- 学生仍进不去教师页；管理命令可建只读账号、用完可停用。
"""
import json
import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard import assignment_names, today_board
from dashboard.admin_audit import log_admin_action
from dashboard.models import (
    AdminActionLog,
    Assignment,
    BoardSetting,
    BoardStudent,
    StudentNotification,
    StudentPurgeLog,
    TeacherFeedback,
)
from dashboard.student_purge import purge_student
from dashboard.tests import add_review, create_review_database
from dashboard.tests_today_board import (
    ASSIGNMENT as BOARD_ASSIGNMENT,
)
from dashboard.tests_today_board import (
    DAY_KEY as BOARD_DAY_KEY,
)
from dashboard.tests_today_board import (
    SCHOOL as BOARD_SCHOOL,
)
from dashboard.tests_today_board import (
    _create_review_db as _create_board_review_db,
)

PASSWORD = "StrongPass123"
SCHOOL = "示例学校"
STUDENT = "张三"
ASSIGNMENT_KEY = "optics-01"


def make_user(username, role, password=PASSWORD, staff=False, superuser=False):
    user_model = get_user_model()
    user = user_model.objects.create_user(
        username, password=password, is_staff=staff, is_superuser=superuser
    )
    if not (staff or superuser):
        user.profile.role = role
        user.profile.save()
    return user


class ReadonlyTeacherTest(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.review_db = Path(self.tmp.name) / "review.sqlite3"
        create_review_database(self.review_db)
        add_review(
            self.review_db,
            school_name=SCHOOL,
            student_name=STUDENT,
            assignment_name="光学作业",
            assignment_key=ASSIGNMENT_KEY,
        )
        overrides = self.settings(REVIEW_DATABASE_PATH=self.review_db)
        overrides.enable()
        self.addCleanup(overrides.disable)

        self.teacher = make_user("ro_teacher", Profile.Role.TEACHER)
        self.readonly = make_user("ro_readonly", Profile.Role.READONLY_TEACHER)
        self.admin = make_user("ro_admin", Profile.Role.ADMIN, staff=True, superuser=True)
        self.student = make_user("ro_student", Profile.Role.STUDENT)
        self.student.profile.school_name = SCHOOL
        self.student.profile.student_name = STUDENT
        self.student.profile.save()
        self.assignment = Assignment.objects.create(
            title="光学作业",
            school_name=SCHOOL,
            assignment_id="A-sc01b-0001",
            status=Assignment.Status.PUBLISHED,
            created_by=self.teacher,
        )

    # -- 读权限 ---------------------------------------------------------

    def test_readonly_can_view_teacher_pages(self):
        self.client.force_login(self.readonly)
        response = self.client.get(reverse("teacher-dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "只读模式")
        response = self.client.get(reverse("teacher-admin-action-log"))
        self.assertEqual(response.status_code, 200)
        response = self.client.get(reverse("teacher-api-grading-queue"))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(json.loads(response.content)["ok"])

    def test_student_still_denied_teacher_pages(self):
        self.client.force_login(self.student)
        response = self.client.get(reverse("teacher-dashboard"))
        self.assertEqual(response.status_code, 403)

    def test_purge_buttons_hidden_for_readonly(self):
        """只读教师打开今日看板详情看不到“开除”按钮，普通教师看得到。"""
        # 看板按教师可见学校过滤行：两个账号都要能看到该校，否则页面无行、断言空过。
        for _user in (self.readonly, self.teacher):
            _user.profile.school_name = BOARD_SCHOOL
            _user.profile.save()
        board_db = Path(self.tmp.name) / "board-review.sqlite3"
        _create_board_review_db(
            board_db,
            reviews=[
                {
                    "id": 1,
                    "student": "张三",
                    "score": 90,
                    "max_score": 100,
                    "checked_at": "2026-10-28T21:20:00+08:00",
                }
            ],
        )
        board_key = (
            f"{assignment_names.normalize_assignment_name(BOARD_ASSIGNMENT)}|{BOARD_DAY_KEY}"
        )
        BoardStudent.objects.create(
            board_key=board_key, student_name="张三", school_name=BOARD_SCHOOL
        )
        BoardSetting.objects.create(
            board_key=board_key, board_label="V11 自由安排", kind=BoardSetting.Kind.FORMAL
        )
        with self.settings(REVIEW_DATABASE_PATH=board_db):
            boards, _dates, _fallback = today_board.collect_boards()
            board = next(b for b in boards if "V11" in b.title or "V11" in b.key)
            detail_url = reverse("teacher-today-detail", args=[board.board_id])
            self.client.force_login(self.readonly)
            response = self.client.get(detail_url)
            self.assertEqual(response.status_code, 200)
            self.assertNotContains(response, "开除")
            self.client.force_login(self.teacher)
            response = self.client.get(detail_url)
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "开除")

    # -- 写拦截 ---------------------------------------------------------

    def test_readonly_write_blocked_everywhere(self):
        self.client.force_login(self.readonly)
        batch_url = reverse("teacher-api-grading-batch")
        response = self.client.post(
            batch_url,
            data=json.dumps(
                {
                    "submission_ids": ["1"],
                    "decision": "approved",
                    "expected_version": 1,
                    "teacher_score": 90,
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(json.loads(response.content)["error"], "readonly_forbidden")
        self.assertEqual(TeacherFeedback.objects.count(), 0)

        notify_url = reverse("teacher-api-notifications-send")
        response = self.client.post(
            notify_url,
            data=json.dumps(
                {
                    "assignment": "A-sc01b-0001",
                    "message": "只读账号发通知",
                    "audience_type": "all",
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(StudentNotification.objects.count(), 0)

        response = self.client.post(
            reverse("teacher-reminder-send"),
            {"assignment": ASSIGNMENT_KEY, "audience": "all", "message": "只读账号发提醒"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(StudentNotification.objects.count(), 0)

        response = self.client.post(
            reverse(
                "teacher-today-purge",
                kwargs={"board_id": "no-such-board", "student_name": STUDENT},
            ),
            {"confirm": STUDENT, "reason": "只读账号开除"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertTrue(
            get_user_model().objects.filter(username="ro_student", is_active=True).exists()
        )

        response = self.client.post(
            reverse("account-manage"),
            {"username": "x", "role": "teacher", "password1": "", "password2": ""},
        )
        self.assertEqual(response.status_code, 403)

        denied = AdminActionLog.objects.filter(action="readonly_write_denied")
        self.assertGreaterEqual(denied.count(), 5)
        self.assertTrue(all(row.operator == self.readonly for row in denied))

        # 登出必须能走
        response = self.client.post(reverse("logout"))
        self.assertEqual(response.status_code, 302)

    # -- 高危操作记日志 ---------------------------------------------------

    def test_teacher_batch_grading_logs(self):
        self.client.force_login(self.teacher)
        response = self.client.post(
            reverse("teacher-api-grading-batch"),
            data=json.dumps(
                {
                    "submission_ids": ["1"],
                    "decision": "approved",
                    "expected_version": 1,
                    "teacher_score": 90,
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(json.loads(response.content)["ok"])
        self.assertEqual(TeacherFeedback.objects.count(), 1)
        row = AdminActionLog.objects.filter(action="batch_grading").first()
        self.assertIsNotNone(row)
        self.assertEqual(row.operator, self.teacher)
        self.assertIn("批量评分", row.target_label)
        self.assertEqual(row.detail.get("succeeded"), 1)

    def test_teacher_notifications_send_logs(self):
        self.client.force_login(self.teacher)
        response = self.client.post(
            reverse("teacher-api-notifications-send"),
            data=json.dumps(
                {
                    "assignment": "A-sc01b-0001",
                    "message": "测试通知",
                    "audience_type": "all",
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(json.loads(response.content)["ok"])
        self.assertGreaterEqual(StudentNotification.objects.count(), 1)
        row = AdminActionLog.objects.filter(action="send_notification").first()
        self.assertIsNotNone(row)
        self.assertEqual(row.operator, self.teacher)
        self.assertEqual(row.detail.get("created"), StudentNotification.objects.count())

    def test_teacher_reminder_send_logs(self):
        self.client.force_login(self.teacher)
        response = self.client.post(
            reverse("teacher-reminder-send"),
            {"assignment": ASSIGNMENT_KEY, "audience": "all", "message": ""},
        )
        self.assertEqual(response.status_code, 302)
        self.assertGreaterEqual(StudentNotification.objects.count(), 1)
        row = AdminActionLog.objects.filter(action="reminder_send").first()
        self.assertIsNotNone(row)
        self.assertEqual(row.operator, self.teacher)
        self.assertEqual(row.detail.get("created"), StudentNotification.objects.count())

    def test_account_change_logs(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("account-manage"),
            {
                "username": "new_teacher_x",
                "role": "teacher",
                "school_name": "",
                "student_name": "",
                "is_active": "on",
                "password1": PASSWORD,
                "password2": PASSWORD,
            },
        )
        self.assertEqual(response.status_code, 302)
        created = get_user_model().objects.get(username="new_teacher_x")
        self.assertEqual(created.profile.role, Profile.Role.TEACHER)
        row = AdminActionLog.objects.filter(action="account_change").first()
        self.assertIsNotNone(row)
        self.assertEqual(row.operator, self.admin)
        self.assertIn("new_teacher_x", row.target_label)

    def test_account_manage_can_create_readonly_teacher(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("account-manage"),
            {
                "username": "demo_readonly",
                "role": "readonly_teacher",
                "school_name": "",
                "student_name": "",
                "is_active": "on",
                "password1": PASSWORD,
                "password2": PASSWORD,
            },
        )
        self.assertEqual(response.status_code, 302)
        created = get_user_model().objects.get(username="demo_readonly")
        self.assertEqual(created.profile.role, Profile.Role.READONLY_TEACHER)
        self.assertFalse(created.is_staff)
        self.client.force_login(created)
        response = self.client.get(reverse("teacher-dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "只读模式")

    def test_purge_logs(self):
        plan, backup = purge_student(STUDENT, SCHOOL, operator=self.teacher, reason="测试开除")
        self.assertGreater(plan.total, 0)
        self.assertIsNotNone(backup)
        self.assertTrue(Path(backup).is_file())
        self.assertEqual(StudentPurgeLog.objects.count(), 1)
        row = AdminActionLog.objects.filter(action="purge_student").first()
        self.assertIsNotNone(row)
        self.assertEqual(row.operator, self.teacher)
        self.assertIn(STUDENT, row.target_label)
        self.assertEqual(row.reason, "测试开除")
        self.assertFalse(
            get_user_model().objects.filter(username="ro_student", is_active=True).exists()
        )

    def test_admin_action_log_page_filter(self):
        log_admin_action(
            operator=self.teacher,
            action="purge_student",
            target_label="学生：甲",
            reason="原因甲",
        )
        log_admin_action(
            operator=self.teacher,
            action="batch_grading",
            target_label="批量评分：3 份提交",
        )
        self.client.force_login(self.readonly)
        response = self.client.get(reverse("teacher-admin-action-log") + "?action=purge_student")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "学生：甲")
        self.assertNotContains(response, "批量评分：3 份提交")

    def test_log_helper_never_breaks_main_flow(self):
        # 操作人为空、明细不可序列化时也不抛异常
        log_admin_action(operator=None, action="batch_grading", target_label="x", detail=None)
        self.assertEqual(AdminActionLog.objects.filter(action="batch_grading").count(), 1)


class CreateReadonlyTeacherCommandTest(TestCase):
    def test_create_and_deactivate(self):
        call_command(
            "create_readonly_teacher", username="demo_ro", password=PASSWORD
        )
        user = get_user_model().objects.get(username="demo_ro")
        self.assertEqual(user.profile.role, Profile.Role.READONLY_TEACHER)
        self.assertTrue(user.is_active)
        call_command("create_readonly_teacher", username="demo_ro", deactivate=True)
        user.refresh_from_db()
        self.assertFalse(user.is_active)

    def test_refuses_staff_account(self):
        make_user("ro_staff", Profile.Role.ADMIN, staff=True, superuser=True)
        with self.assertRaises(Exception):
            call_command("create_readonly_teacher", username="ro_staff", password=PASSWORD)
