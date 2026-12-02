# -*- coding: utf-8 -*-
"""SC-23 学生分母口径回归测试。

分母口径唯一实现是 ``dashboard.selectors.active_students()``。本文件用四个
场景证明两个真实调用点（analytics.build_analytics / reports.build_reports）
拿到的在册学生名单与它完全一致：

1. inactive 学生被排除；
2. 非学生角色（教师/管理员）被排除；
3. 空学校学生仍留在分母里，不被误删；
4. 同名不同校是两个独立学生，不被合并。

测试刻意让评审库不可用，使分母只由 active_students() 决定，不受仓库默认
review 库里的历史数据干扰。
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase

from accounts.models import Profile
from dashboard import analytics, reports, selectors


class _PeopleMixin:
    """师生账号工厂：Profile 由 accounts.signals 自动创建。"""

    def _make_student(self, username, name, school, *, active=True):
        user = get_user_model().objects.create_user(username, password="ExamplePass2026!")
        profile = user.profile
        profile.role = Profile.Role.STUDENT
        profile.school_name = school
        profile.student_name = name
        profile.save()
        if not active:
            user.is_active = False
            user.save(update_fields=("is_active",))
        return user

    def _make_staff(self, username, role, name, school):
        user = get_user_model().objects.create_user(username, password="ExamplePass2026!")
        profile = user.profile
        profile.role = role
        profile.school_name = school
        profile.student_name = name
        profile.save()
        return user


class ActiveStudentsDenominatorTests(_PeopleMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        override = self.settings(
            REVIEW_DATABASE_PATH=str(Path(self.tmp.name) / "review_results.sqlite3")
        )
        override.enable()
        self.addCleanup(override.disable)

    def _unique_identities(self):
        """唯一实现给出的 (学校, 姓名) 名单。"""
        return [(item.school_name, item.student_name) for item in selectors.active_students()]

    def _report_rows(self):
        """reports 调用点实际拿到的分母与总览。"""
        report = reports.build_reports()
        return [(row["school"], row["name"]) for row in report["students"]], report["summary"]

    def _analytics_schools(self):
        """analytics 调用点下拉项（直接派生自它的学生分母）。"""
        return analytics.build_analytics()["options"]["schools"]

    def test_inactive_student_excluded_from_all_denominators(self):
        self._make_student("sc23_active", "张三", "示例学校")
        self._make_student("sc23_inactive", "停用学生", "停用学校", active=False)

        identities = self._unique_identities()
        self.assertIn(("示例学校", "张三"), identities)
        self.assertNotIn(("停用学校", "停用学生"), identities)
        self.assertNotIn("停用学校", self._analytics_schools())

        rows, summary = self._report_rows()
        self.assertEqual(rows, [("示例学校", "张三")])
        self.assertEqual(summary["target_count"], 1)

    def test_non_student_roles_excluded_from_all_denominators(self):
        self._make_student("sc23_student", "学生甲", "学生学校")
        self._make_staff("sc23_teacher", Profile.Role.TEACHER, "老师乙", "教师学校")
        self._make_staff("sc23_admin", Profile.Role.ADMIN, "管理员丙", "管理学校")

        self.assertEqual(self._unique_identities(), [("学生学校", "学生甲")])
        self.assertEqual(self._analytics_schools(), ["学生学校"])

        rows, summary = self._report_rows()
        self.assertEqual(rows, [("学生学校", "学生甲")])
        self.assertEqual(summary["target_count"], 1)

    def test_empty_school_student_kept_in_denominator(self):
        self._make_student("sc23_no_school", "无校学生", "")
        self._make_student("sc23_school", "有校学生", "示例学校")

        self.assertIn(("", "无校学生"), self._unique_identities())
        # 下拉项按既有约定过滤空学校，但主流程不得因空学校丢人或报错。
        self.assertEqual(self._analytics_schools(), ["示例学校"])

        rows, summary = self._report_rows()
        self.assertIn(("", "无校学生"), rows)
        self.assertEqual(summary["target_count"], 2)

    def test_same_name_different_schools_are_distinct(self):
        self._make_student("sc23_same_a", "同名", "甲校")
        self._make_student("sc23_same_b", "同名", "乙校")

        identities = self._unique_identities()
        self.assertIn(("甲校", "同名"), identities)
        self.assertIn(("乙校", "同名"), identities)
        self.assertEqual(len(identities), 2)
        self.assertEqual(self._analytics_schools(), ["乙校", "甲校"])

        rows, summary = self._report_rows()
        self.assertEqual(rows, [("乙校", "同名"), ("甲校", "同名")])
        self.assertEqual(summary["target_count"], 2)
