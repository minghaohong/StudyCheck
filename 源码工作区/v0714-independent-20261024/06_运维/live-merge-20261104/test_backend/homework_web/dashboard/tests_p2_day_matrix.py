# -*- coding: utf-8 -*-
"""v0.7.3 教师端「学生 × 学习日」完成矩阵的测试。

背景：v0.7.2 把多天作业改成按天提交后，教师端仍然只有「按天列出谁交过」，
老师看不出「张三第 2 天还没交」。本套测试锁定四条口径：

1. 列顺序按学习日数值排序（day10 不能排到 day2 前面）；
2. 每个学生每一天单独判定，欠交落到对应那一天；
3. 身份比对统一 strip，档案带尾随空格不能被判成未完成（会误发提醒）；
4. 完成率 = 已交格数 / 应交格数，空数据时为 None 而不是 0。
"""

import tempfile
from pathlib import Path
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard import views
from dashboard.models import Assignment, StudentGroup
from dashboard.tests import add_review, create_review_database


def fake_record(**kwargs):
    """构造 _teacher_operations_context 需要的最小记录对象。"""
    base = {
        "school_name": "示例学校",
        "student_name": "张三",
        "assignment_name": "光学作业",
        "assignment_key": "optics-01",
        "learning_day_key": "day01",
        "learning_day_label": "第 1 天",
        "score": 90,
        "max_score": 100,
    }
    base.update(kwargs)
    return SimpleNamespace(**base)


class DayMatrixBase(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.teacher = user_model.objects.create_user("m_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.school_name = "示例学校"
        self.teacher.profile.save()

        self.students = {}
        for index, name in enumerate(("张三", "李四", "王五")):
            user = user_model.objects.create_user(f"m_stu_{index}", password="ExamplePass2026!")
            user.profile.role = Profile.Role.STUDENT
            user.profile.school_name = "示例学校"
            user.profile.student_name = name
            user.profile.save()
            self.students[name] = user.profile

        self.group = StudentGroup.objects.create(
            name="一班", school_name="示例学校", created_by=self.teacher
        )
        self.group.members.add(*[profile.pk for profile in self.students.values()])

        self.assignment = Assignment.objects.create(
            title="光学作业",
            school_name="示例学校",
            status=Assignment.Status.PUBLISHED,
            created_by=self.teacher,
        )
        self.assignment.target_groups.add(self.group)

    def build(self, records, selected_assignment=None):
        return views._teacher_operations_context(
            records,
            selected_assignment=selected_assignment or self.assignment.assignment_id,
        )


class DaySortKeyTests(TestCase):
    """列顺序：纯函数级校验，不碰数据库。"""

    def test_day_keys_sort_numerically(self):
        keys = ["day10", "day2", "day01", "day03"]
        ordered = sorted(keys, key=lambda key: views._day_sort_key(key))
        self.assertEqual(ordered, ["day01", "day2", "day03", "day10"])

    def test_undated_falls_to_the_end(self):
        keys = ["undated", "day02", "day01"]
        ordered = sorted(keys, key=lambda key: views._day_sort_key(key))
        self.assertEqual(ordered, ["day01", "day02", "undated"])

    def test_identity_key_strips_both_sides(self):
        self.assertEqual(views._identity_key(" 示例学校 ", " 张三"), ("示例学校", "张三"))
        self.assertEqual(views._identity_key(None, None), ("", ""))


class DayMatrixTests(DayMatrixBase):
    def test_missing_day_is_attributed_to_that_day(self):
        """张三只交了第 1 天，李四两天都交 —— 欠交必须落在第 2 天且只点张三。"""
        records = [
            fake_record(student_name="张三", learning_day_key="day01", learning_day_label="第 1 天"),
            fake_record(student_name="李四", learning_day_key="day01", learning_day_label="第 1 天"),
            fake_record(student_name="李四", learning_day_key="day02", learning_day_label="第 2 天"),
        ]
        ctx = self.build(records)
        matrix = ctx["day_matrix"]

        self.assertTrue(matrix["multi_day"])
        self.assertEqual([col["label"] for col in matrix["columns"]], ["第 1 天", "第 2 天"])

        zhangsan = next(row for row in matrix["rows"] if row["name"] == "张三")
        self.assertEqual(zhangsan["done_count"], 1)
        self.assertEqual(zhangsan["total_days"], 2)
        self.assertEqual(zhangsan["missing_labels"], ["第 2 天"])
        self.assertEqual(
            [cell["done"] for cell in zhangsan["cells"]], [True, False]
        )

        # 第 2 天欠交的是「只交了第 1 天的张三」+「一天都没交的王五」
        day2 = next(item for item in ctx["missing_by_day"] if item["key"] == "day02")
        self.assertEqual(day2["count"], 2)
        self.assertIn("张三", day2["names"])
        self.assertIn("王五", day2["names"])
        self.assertNotIn("李四", day2["names"])

        day1 = next(item for item in ctx["missing_by_day"] if item["key"] == "day01")
        self.assertEqual(day1["count"], 1)
        self.assertIn("王五", day1["names"])

    def test_student_who_submitted_nothing_has_all_days_missing(self):
        records = [
            fake_record(student_name="张三", learning_day_key="day01", learning_day_label="第 1 天"),
            fake_record(student_name="张三", learning_day_key="day02", learning_day_label="第 2 天"),
        ]
        ctx = self.build(records)
        wangwu = next(row for row in ctx["day_matrix"]["rows"] if row["name"] == "王五")
        self.assertEqual(wangwu["done_count"], 0)
        self.assertEqual(wangwu["missing_labels"], ["第 1 天", "第 2 天"])
        self.assertNotIn(
            wangwu["name"], [row["name"] for row in ctx["completed"]]
        )

    def test_completion_rate_counts_cells_not_students(self):
        """3 个学生 × 2 天 = 6 格，交了 3 格 → 50%。"""
        records = [
            fake_record(student_name="张三", learning_day_key="day01", learning_day_label="第 1 天"),
            fake_record(student_name="李四", learning_day_key="day01", learning_day_label="第 1 天"),
            fake_record(student_name="李四", learning_day_key="day02", learning_day_label="第 2 天"),
        ]
        matrix = self.build(records)["day_matrix"]
        self.assertEqual(matrix["cells_total"], 6)
        self.assertEqual(matrix["cells_done"], 3)
        self.assertAlmostEqual(matrix["completion_rate"], 50.0, places=4)

    def test_single_day_assignment_is_not_flagged_multi_day(self):
        records = [
            fake_record(student_name="张三", learning_day_key="day01", learning_day_label="第 1 天"),
        ]
        matrix = self.build(records)["day_matrix"]
        self.assertFalse(matrix["multi_day"])
        self.assertEqual(len(matrix["columns"]), 1)

    def test_empty_records_yield_no_matrix_and_no_zero_rate(self):
        ctx = self.build([])
        self.assertEqual(ctx["day_matrix"]["columns"], [])
        self.assertIsNone(ctx["day_matrix"]["completion_rate"])
        self.assertEqual(ctx["missing_by_day"], [])

    def test_profile_with_trailing_space_still_counts_as_completed(self):
        """档案里姓名带空格时，旧逻辑会把他算进「待完成」并误发提醒。"""
        profile = self.students["张三"]
        profile.student_name = " 张三 "
        profile.school_name = "示例学校 "
        profile.save()
        records = [
            fake_record(student_name="张三", learning_day_key="day01", learning_day_label="第 1 天"),
        ]
        ctx = self.build(records)
        row = next(item for item in ctx["completed"] if item["name"] == "张三")
        self.assertEqual(row["name"], "张三")
        self.assertNotIn("张三", [item["name"] for item in ctx["missing"]])

        matrix_row = next(item for item in ctx["day_matrix"]["rows"] if item["name"] == "张三")
        self.assertEqual(matrix_row["done_count"], 1)

    def test_incomplete_rows_only_lists_students_with_gaps(self):
        records = [
            fake_record(student_name="张三", learning_day_key="day01", learning_day_label="第 1 天"),
            fake_record(student_name="李四", learning_day_key="day01", learning_day_label="第 1 天"),
            fake_record(student_name="李四", learning_day_key="day02", learning_day_label="第 2 天"),
        ]
        matrix = self.build(records)["day_matrix"]
        names = [row["name"] for row in matrix["incomplete_rows"]]
        self.assertNotIn("李四", names)
        self.assertIn("张三", names)
        self.assertIn("王五", names)
        self.assertEqual(matrix["incomplete_count"], len(names))


class DayMatrixPageTests(DayMatrixBase):
    """页面级：矩阵区块要真的渲染出来，不能只是上下文里有数据。"""

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.review_db = Path(self.tmp.name) / "review_results.sqlite3"
        create_review_database(self.review_db)
        overrides = self.settings(REVIEW_DATABASE_PATH=self.review_db)
        overrides.enable()
        self.addCleanup(overrides.disable)

        key = self.assignment.assignment_id
        add_review(
            self.review_db, student_name="张三", assignment_key=key,
            learning_day_key="day01", learning_day_label="第 1 天",
        )
        add_review(
            self.review_db, student_name="李四", assignment_key=key,
            learning_day_key="day01", learning_day_label="第 1 天",
        )
        add_review(
            self.review_db, student_name="李四", assignment_key=key,
            learning_day_key="day02", learning_day_label="第 2 天",
        )

    def test_dashboard_renders_day_matrix_table(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-dashboard"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")
        self.assertIn("按学习日完成情况", html)
        self.assertIn("day-matrix", html)
        self.assertIn("第 2 天", html)
        # 第 2 天欠交的是张三（只交了第 1 天）和王五（一天没交）
        self.assertIn("欠交 2 人", html)
        self.assertIn("张三", html)
