# -*- coding: utf-8 -*-
"""学习分组管理页测试：建组、拉人、导入、权限范围、删除保护。"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard.models import Assignment, StudentGroup


class GroupAdminTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.teacher = User.objects.create_user("grp_teacher", password="ExamplePass2026!")
        self._profile(self.teacher, Profile.Role.TEACHER, "广州新华学院", "洪老师")

        self.admin = User.objects.create_user("grp_admin", password="ExamplePass2026!", is_staff=True)
        self._profile(self.admin, Profile.Role.ADMIN, "", "管理员")

        self.liang = User.objects.create_user("grp_liang", password="ExamplePass2026!")
        self._profile(self.liang, Profile.Role.STUDENT, "广州新华学院", "梁培杰")
        self.long = User.objects.create_user("grp_long", password="ExamplePass2026!")
        self._profile(self.long, Profile.Role.STUDENT, "广州新华学院", "龙静怡")
        self.other = User.objects.create_user("grp_other", password="ExamplePass2026!")
        self._profile(self.other, Profile.Role.STUDENT, "广州工商学院", "梁培杰")

        self.group = StudentGroup.objects.create(
            name="试运行产品经理组", school_name="广州新华学院", created_by=self.admin
        )
        self.group.members.add(self.liang.profile)

    def _profile(self, user, role, school, name):
        profile = user.profile
        profile.role = role
        profile.school_name = school
        profile.student_name = name
        profile.save(update_fields=("role", "school_name", "student_name"))
        return profile

    # ------------------------------------------------------------ 阅读

    def test_groups_page_lists_group_with_school(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-groups"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8")
        self.assertIn("试运行产品经理组", body)
        self.assertIn("广州新华学院", body)
        # 别的学校的分组不应出现在本科教师的列表里
        StudentGroup.objects.create(name="外校组", school_name="广州工商学院", created_by=self.admin)
        body = self.client.get(reverse("teacher-groups")).content.decode("utf-8")
        self.assertNotIn("外校组", body)

    def test_cross_school_teacher_cannot_open_group(self):
        User = get_user_model()
        outsider = User.objects.create_user("grp_outside", password="ExamplePass2026!")
        self._profile(outsider, Profile.Role.TEACHER, "广州工商学院", "外校老师")
        self.client.force_login(outsider)
        response = self.client.get(reverse("teacher-groups-detail", args=[self.group.pk]))
        self.assertEqual(response.status_code, 404)

    def test_student_cannot_open_group_pages(self):
        self.client.force_login(self.liang)
        self.assertEqual(self.client.get(reverse("teacher-groups")).status_code, 403)

    # ------------------------------------------------------------ 建组

    def test_create_group_in_own_school(self):
        self.client.force_login(self.teacher)
        response = self.client.post(reverse("teacher-groups-create"), {
            "name": "二年级产品组", "school_name": "广州新华学院", "description": "试运行",
        })
        self.assertEqual(response.status_code, 302)
        group = StudentGroup.objects.get(name="二年级产品组", school_name="广州新华学院")
        self.assertEqual(response["Location"], f"/teacher/groups/{group.pk}/")
        # 同校同名再建一次：不新增，跳去已有那条
        before = StudentGroup.objects.count()
        self.client.post(reverse("teacher-groups-create"), {
            "name": "二年级产品组", "school_name": "广州新华学院",
        })
        self.assertEqual(StudentGroup.objects.count(), before)

    def test_create_group_rejects_other_school(self):
        """教师不能给别的学校建组，否则下发范围会越权。"""
        self.client.force_login(self.teacher)
        before = StudentGroup.objects.count()
        self.client.post(reverse("teacher-groups-create"), {
            "name": "越权组", "school_name": "广州工商学院",
        })
        self.assertEqual(StudentGroup.objects.count(), before)
        self.assertFalse(StudentGroup.objects.filter(name="越权组").exists())

    def test_admin_can_create_group_in_any_school(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("teacher-groups-create"), {
            "name": "试运行产品经理组", "school_name": "广州工商学院",
        })
        self.assertTrue(
            StudentGroup.objects.filter(name="试运行产品经理组", school_name="广州工商学院").exists()
        )

    def test_create_group_requires_name_and_school(self):
        self.client.force_login(self.teacher)
        before = StudentGroup.objects.count()
        self.client.post(reverse("teacher-groups-create"), {"name": "", "school_name": "广州新华学院"})
        self.assertEqual(StudentGroup.objects.count(), before)

    # ------------------------------------------------------------ 成员

    def test_add_member_rejects_other_school_same_name(self):
        self.client.force_login(self.teacher)
        self.client.post(reverse("teacher-groups-member-add", args=[self.group.pk]), {
            "profile_id": [str(self.other.profile.pk)],
        })
        self.assertNotIn(self.other.profile, self.group.members.all())
        self.assertEqual([member.pk for member in self.group.members.all()], [self.liang.profile.pk])

    def test_add_member_same_school(self):
        self.client.force_login(self.teacher)
        self.client.post(reverse("teacher-groups-member-add", args=[self.group.pk]), {
            "profile_id": [str(self.long.profile.pk)],
        })
        self.assertIn(self.long.profile, self.group.members.all())

    def test_remove_member_keeps_account(self):
        self.client.force_login(self.teacher)
        self.client.post(reverse("teacher-groups-member-remove", args=[self.group.pk]), {
            "profile_id": str(self.liang.profile.pk),
        })
        self.assertNotIn(self.liang.profile, self.group.members.all())
        self.assertTrue(get_user_model().objects.filter(pk=self.liang.pk).exists())

    # ------------------------------------------------------------ 导入

    def test_import_names_matches_same_school_only(self):
        self.client.force_login(self.teacher)
        response = self.client.post(reverse("teacher-groups-import", args=[self.group.pk]), {
            "names": "龙静怡、许炜昊\n梁培杰",
        }, follow=True)
        names = {profile.student_name for profile in self.group.members.all()}
        self.assertIn("龙静怡", names)
        self.assertEqual(len(names), 2)  # 许炜昊没有账号，梁培杰已在组内
        self.assertIn("许炜昊", response.content.decode("utf-8"))

    def test_import_can_create_placeholder_account(self):
        self.client.force_login(self.teacher)
        self.client.post(reverse("teacher-groups-import", args=[self.group.pk]), {
            "names": "许炜昊", "create_missing": "1",
        })
        profile = Profile.objects.get(student_name="许炜昊", school_name="广州新华学院")
        self.assertFalse(profile.user.has_usable_password())
        self.assertIn(profile, self.group.members.all())

    # ------------------------------------------------------------ 修改与删除

    def test_update_toggles_active(self):
        self.client.force_login(self.teacher)
        self.client.post(reverse("teacher-groups-update", args=[self.group.pk]), {
            "name": "试运行产品经理组A", "description": "改名", "is_active": "0",
        })
        self.group.refresh_from_db()
        self.assertEqual(self.group.name, "试运行产品经理组A")
        self.assertFalse(self.group.is_active)

    def test_delete_blocked_when_assignment_uses_group(self):
        assignment = Assignment.objects.create(
            title="V11 第1周 自由安排", school_name="广州新华学院", created_by=self.teacher
        )
        assignment.target_groups.add(self.group)
        self.client.force_login(self.teacher)
        self.client.post(reverse("teacher-groups-delete", args=[self.group.pk]))
        self.assertTrue(StudentGroup.objects.filter(pk=self.group.pk).exists())

        assignment.target_groups.remove(self.group)
        self.client.post(reverse("teacher-groups-delete", args=[self.group.pk]))
        self.assertFalse(StudentGroup.objects.filter(pk=self.group.pk).exists())

    def test_api_lists_scoped_groups(self):
        self.client.force_login(self.teacher)
        payload = self.client.get(reverse("teacher-api-groups")).json()
        names = [item["name"] for item in payload["groups"]]
        self.assertEqual(names, ["试运行产品经理组"])
        self.assertEqual(payload["groups"][0]["members"], 1)
