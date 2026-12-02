from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile

from .tests import TemporaryReviewDatabaseMixin, add_review


class TeacherConsoleRepairTests(TemporaryReviewDatabaseMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.review_settings = self.settings(
            REVIEW_DATABASE_PATH=self.review_database_path,
            SUBMISSION_FILES_DIR=self.submission_files_dir,
        )
        self.review_settings.enable()
        self.addCleanup(self.review_settings.disable)

        self.teacher = get_user_model().objects.create_user(
            "console_teacher", password="ExamplePass2026!"
        )
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))

        add_review(
            self.review_database_path,
            assignment_name="Python 入门",
            assignment_key="python-01",
            student_name="张三",
            score=90,
        )
        add_review(
            self.review_database_path,
            assignment_name="Python 入门",
            assignment_key="python-01",
            student_name="李四",
            score=70,
            status="warning",
            updated_at="2026-08-21T09:01:00+08:00",
        )
        self.client.force_login(self.teacher)

    def test_dashboard_and_live_fragment_share_one_snapshot_contract(self):
        page = self.client.get(reverse("teacher-dashboard"), {"overview_assignment": "python-01"})
        fragment = self.client.get(
            reverse("teacher-dashboard-live"), {"overview_assignment": "python-01"}
        )

        self.assertEqual(page.status_code, 200)
        self.assertEqual(fragment.status_code, 200)
        self.assertEqual(page.context["overview_metrics"], fragment.context["overview_metrics"])
        self.assertEqual(page.context["operations"]["selected_key"], "python-01")
        self.assertEqual(fragment.context["operations"]["selected_key"], "python-01")
        self.assertContains(fragment, 'id="teacher-live-region"')
        self.assertContains(fragment, "最近同步")
        self.assertIn("no-store", fragment.headers.get("Cache-Control", ""))

    def test_student_cannot_read_teacher_live_fragment(self):
        student = get_user_model().objects.create_user(
            "console_student", password="ExamplePass2026!"
        )
        self.client.force_login(student)

        response = self.client.get(reverse("teacher-dashboard-live"))

        self.assertEqual(response.status_code, 403)

    def test_teacher_navigation_has_five_primary_destinations_and_secondary_menu(self):
        response = self.client.get(reverse("teacher-dashboard"))

        self.assertContains(response, 'class="app-nav__primary"')
        self.assertContains(response, 'href="%s"' % reverse("teacher-dashboard"))
        self.assertContains(response, 'href="%s"' % reverse("teacher-assignments"))
        self.assertContains(response, 'href="%s"' % reverse("teacher-grading"))
        self.assertContains(response, 'href="%s"' % reverse("teacher-students"))
        self.assertContains(response, 'href="%s"' % reverse("teacher-notifications"))
        self.assertContains(response, "更多管理")
        self.assertContains(response, "作业发布")
        self.assertContains(response, "完成跟踪")
        self.assertContains(response, "提交与批阅")
        self.assertContains(response, "学生管理")

    def test_live_fragment_keeps_rankings_and_learning_day_matrix(self):
        response = self.client.get(
            reverse("teacher-dashboard-live"), {"overview_assignment": "python-01"}
        )

        self.assertContains(response, "总体 / 校内排名")
        self.assertContains(response, "按学习日完成情况")

    def test_dashboard_uses_fragment_refresh_instead_of_full_page_reload(self):
        response = self.client.get(reverse("teacher-dashboard"))
        body = response.content.decode("utf-8")

        self.assertIn("teacher-live-refresh", body)
        self.assertIn(
            'const endpoint = "%s"' % reverse("teacher-dashboard-live"), body
        )
        self.assertNotIn("window.location.reload", body)
        self.assertNotIn("location.reload", body)
        self.assertNotIn("15 秒后刷新", body)

    def test_live_refresh_yields_to_teacher_input_and_pending_post(self):
        response = self.client.get(reverse("teacher-dashboard"))
        body = response.content.decode("utf-8")

        # 自动刷新必须让位给正在输入的位置和正在提交的表单。
        self.assertIn("pendingPost", body)
        self.assertIn("regionHasFocus", body)
        # 切换作业后地址栏参数与页面选择保持一致。
        self.assertIn("history.replaceState", body)
