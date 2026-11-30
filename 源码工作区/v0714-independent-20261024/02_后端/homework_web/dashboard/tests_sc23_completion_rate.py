# -*- coding: utf-8 -*-
"""SC-23 完成率单一实现回归测试。

完成率的唯一实现是 ``dashboard.selectors.completion_rate(done, total)``：
``done`` / ``total`` 既可以是集合（按长度计）也可以直接是数字；分母为 0
返回 ``None``，不返回 0.0；结果保留 1 位小数。本文件证明：

1. 纯函数行为：分母 0 → None；正常四舍五入；集合与数字两种入参一致；
2. 日矩阵调用点：inactive 学生与非学生角色不进分母（分母只来自
   ``selectors.active_students()``），完成率按收敛后的函数算；
3. 看板与报表调用点：分母为空时总览完成率是 None（旧写法是 0.0），
   有学生无提交时是 0.0，分母只含在册学生。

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


class CompletionRateFunctionTests(TestCase):
    def test_zero_denominator_returns_none(self):
        self.assertIsNone(selectors.completion_rate(set(), set()))
        self.assertIsNone(selectors.completion_rate(0, 0))
        self.assertIsNone(selectors.completion_rate(5, 0))
        self.assertIsNone(selectors.completion_rate(set(), 0))

    def test_rounding_to_one_decimal(self):
        self.assertEqual(selectors.completion_rate(1, 3), 33.3)
        self.assertEqual(selectors.completion_rate(2, 3), 66.7)
        self.assertEqual(selectors.completion_rate(1, 6), 16.7)
        self.assertEqual(selectors.completion_rate(1, 8), 12.5)
        self.assertEqual(selectors.completion_rate(0, 5), 0.0)
        self.assertEqual(selectors.completion_rate(3, 3), 100.0)

    def test_set_and_int_inputs_agree(self):
        done = {"a", "b"}
        total = {"a", "b", "c", "d"}
        self.assertEqual(selectors.completion_rate(done, total), 50.0)
        self.assertEqual(selectors.completion_rate(done, total), selectors.completion_rate(2, 4))
        self.assertEqual(selectors.completion_rate(done, total), selectors.completion_rate(done, 4))
        self.assertEqual(selectors.completion_rate(2, total), 50.0)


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


class DayMatrixDenominatorTests(_PeopleMixin, TestCase):
    """日矩阵完成率：分母 = 在册学生 × 学习日，inactive 与非学生角色不计。"""

    def _matrix(self, submitted_identities):
        students = selectors.active_students()
        roster = selectors.build_roster(students, set(submitted_identities), {"mode": "none"}, None)
        day_columns = [{"key": "day01", "label": "第 1 天"}]
        submitted_by_student = {
            identity: {"day01"} for identity in submitted_identities
        }
        matrix, _ = selectors.build_day_matrix(roster, day_columns, submitted_by_student)
        return matrix

    def test_inactive_student_not_in_denominator(self):
        self._make_student("sc23r_active", "张三", "示例学校")
        self._make_student("sc23r_inactive", "停用学生", "停用学校", active=False)

        matrix = self._matrix([("示例学校", "张三")])
        self.assertEqual(matrix["cells_total"], 1)
        self.assertEqual(matrix["cells_done"], 1)
        self.assertEqual(matrix["completion_rate"], 100.0)

    def test_non_student_roles_not_in_denominator(self):
        self._make_student("sc23r_student", "学生甲", "学生学校")
        self._make_staff("sc23r_teacher", Profile.Role.TEACHER, "老师乙", "教师学校")
        self._make_staff("sc23r_admin", Profile.Role.ADMIN, "管理员丙", "管理学校")

        matrix = self._matrix([("学生学校", "学生甲")])
        self.assertEqual(matrix["cells_total"], 1)
        self.assertEqual(matrix["cells_done"], 1)
        self.assertEqual(matrix["completion_rate"], 100.0)

    def test_half_done_matrix_rate(self):
        self._make_student("sc23r_done", "已交", "示例学校")
        self._make_student("sc23r_missing", "未交", "示例学校")

        matrix = self._matrix([("示例学校", "已交")])
        self.assertEqual(matrix["cells_total"], 2)
        self.assertEqual(matrix["cells_done"], 1)
        self.assertEqual(matrix["completion_rate"], 50.0)

    def test_no_active_students_rate_is_none(self):
        self._make_student("sc23r_only_inactive", "停用学生", "停用学校", active=False)

        matrix = self._matrix([])
        self.assertEqual(matrix["cells_total"], 0)
        self.assertIsNone(matrix["completion_rate"])


class BoardSummaryDenominatorTests(_PeopleMixin, TestCase):
    """看板与报表总览：分母为空时完成率是 None，不再是旧写法的 0.0。"""

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        override = self.settings(
            REVIEW_DATABASE_PATH=str(Path(self.tmp.name) / "review_results.sqlite3")
        )
        override.enable()
        self.addCleanup(override.disable)

    def test_analytics_summary_rate_is_none_without_targets(self):
        self.assertIsNone(analytics.build_analytics()["summary"]["completion_rate"])

    def test_reports_summary_rate_is_zero_with_students_no_submissions(self):
        self._make_student("sc23r_rep_a", "学生甲", "学生学校")
        self._make_student("sc23r_rep_b", "学生乙", "学生学校")
        self._make_student("sc23r_rep_off", "停用学生", "停用学校", active=False)
        self._make_staff("sc23r_rep_t", Profile.Role.TEACHER, "老师乙", "教师学校")

        summary = reports.build_reports()["summary"]
        self.assertEqual(summary["target_count"], 2)
        self.assertEqual(summary["submitted_count"], 0)
        self.assertEqual(summary["completion_rate"], 0.0)
