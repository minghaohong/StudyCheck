from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import Profile


class RegistrationTests(TestCase):
    def test_student_registration_creates_profile_and_logs_in(self):
        response = self.client.post(
            reverse("register"),
            {
                "school_name": "示例学校",
                "student_name": "张三",
                "username": "zhangsan",
                "password1": "ExamplePass2026!",
                "password2": "ExamplePass2026!",
            },
        )

        user = get_user_model().objects.get(username="zhangsan")
        self.assertRedirects(response, reverse("student-dashboard"))
        self.assertEqual(user.profile.role, Profile.Role.STUDENT)
        self.assertEqual(user.profile.school_name, "示例学校")
        self.assertEqual(user.profile.student_name, "张三")
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)

    def test_same_school_and_student_name_cannot_register_twice(self):
        first = get_user_model().objects.create_user("first", password="ExamplePass2026!")
        first.profile.school_name = "示例学校"
        first.profile.student_name = "张三"
        first.profile.save()

        response = self.client.post(
            reverse("register"),
            {
                "school_name": " 示例学校 ",
                "student_name": " 张三 ",
                "username": "second",
                "password1": "ExamplePass2026!",
                "password2": "ExamplePass2026!",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "该学校和姓名已被注册")
        self.assertFalse(get_user_model().objects.filter(username="second").exists())


class LoginRoutingTests(TestCase):
    def test_student_login_redirects_to_student_dashboard(self):
        get_user_model().objects.create_user("student", password="ExamplePass2026!")

        response = self.client.post(
            reverse("login"),
            {"username": "student", "password": "ExamplePass2026!"},
            follow=True,
        )

        self.assertRedirects(response, reverse("student-dashboard"))

    def test_teacher_login_redirects_to_teacher_dashboard(self):
        teacher = get_user_model().objects.create_user("teacher", password="ExamplePass2026!")
        teacher.profile.role = Profile.Role.TEACHER
        teacher.profile.save(update_fields=("role",))

        response = self.client.post(
            reverse("login"),
            {"username": "teacher", "password": "ExamplePass2026!"},
            follow=True,
        )

        self.assertRedirects(response, reverse("teacher-dashboard"))


class AccountManagementTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser("admin", password="ExamplePass2026!")
        self.client.force_login(self.admin)

    def test_account_management_page_is_available_to_admin(self):
        response = self.client.get(reverse("account-manage"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "账号管理")
        self.assertContains(response, "新建账号")

    def test_student_requires_school_and_name(self):
        response = self.client.post(
            reverse("account-manage"),
            {
                "username": "student1",
                "role": Profile.Role.STUDENT,
                "school_name": "",
                "student_name": "",
                "is_active": "on",
                "password1": "ExamplePass2026!",
                "password2": "ExamplePass2026!",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "学生必须填写学校")
        self.assertContains(response, "学生必须填写姓名")
        self.assertFalse(get_user_model().objects.filter(username="student1").exists())

    def test_teacher_creation_clears_student_fields(self):
        response = self.client.post(
            reverse("account-manage"),
            {
                "username": "teacher1",
                "role": Profile.Role.TEACHER,
                "school_name": "不应保存",
                "student_name": "不应保存",
                "is_active": "on",
                "password1": "ExamplePass2026!",
                "password2": "ExamplePass2026!",
            },
        )

        teacher = get_user_model().objects.get(username="teacher1")
        self.assertRedirects(response, reverse("account-manage"))
        self.assertEqual(teacher.profile.role, Profile.Role.TEACHER)
        self.assertEqual(teacher.profile.school_name, "")
        self.assertEqual(teacher.profile.student_name, "")

    def test_non_staff_cannot_open_account_management(self):
        self.client.force_login(get_user_model().objects.create_user("student", password="ExamplePass2026!"))

        response = self.client.get(reverse("account-manage"))

        self.assertEqual(response.status_code, 302)
        self.assertIn("/admin/login/", response["Location"])
