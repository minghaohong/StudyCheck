# -*- coding: utf-8 -*-
"""跨页面人数口径一致性（2026-10-26 教师后台修复）。

老师最容易被"首页 32 人、看板 30 人、报表 28 人"这种数字差搞到不再相信页面。
这里用同一份数据、同一个作业筛选，要求三处给出同一个"应完成人数"。
"""

from django.urls import reverse

from .tests import add_review
from .tests_p1_views import P1ViewsTestBase


class TeacherHeadcountConsistencyTests(P1ViewsTestBase):
    def test_headcount_is_identical_on_dashboard_board_and_report(self):
        self.login_teacher()
        key = self.assignment.assignment_id

        page = self.client.get(
            reverse("teacher-dashboard"), {"overview_assignment": key}
        )
        board = self.client.get(reverse("teacher-analytics"), {"assignment": key})
        report = self.client.get(reverse("teacher-reports"), {"assignment": key})

        self.assertEqual(page.status_code, 200)
        self.assertEqual(board.status_code, 200)
        self.assertEqual(report.status_code, 200)

        dashboard_total = page.context["operations"]["roster_total"]
        board_total = board.context["summary"]["target_count"]
        report_total = report.context["summary"]["target_count"]

        self.assertEqual(dashboard_total, board_total)
        self.assertEqual(dashboard_total, report_total)

    def test_submitter_outside_scope_does_not_change_any_headcount(self):
        """同校但不在发布分组里的学生交了作业，三处人数仍按名单算，不得各说各话。"""
        add_review(
            self.review_db,
            assignment_key=self.assignment.assignment_id,
            assignment_name=self.assignment.title,
            student_name="赵六",
            school_name="示例学校",
        )
        self.login_teacher()
        key = self.assignment.assignment_id

        page = self.client.get(
            reverse("teacher-dashboard"), {"overview_assignment": key}
        )
        board = self.client.get(reverse("teacher-analytics"), {"assignment": key})
        report = self.client.get(reverse("teacher-reports"), {"assignment": key})

        totals = {
            page.context["operations"]["roster_total"],
            board.context["summary"]["target_count"],
            report.context["summary"]["target_count"],
        }
        self.assertEqual(len(totals), 1, f"三处人数不一致：{sorted(totals)}")
