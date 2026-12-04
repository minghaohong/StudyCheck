# -*- coding: utf-8 -*-
"""H1 完成率口径统一的金标准测试。

覆盖三件事：
1. 单一实现：空名单不返回 0/100，而是 None（页面显示「未设置」）；
2. 按时率口径：延期按顺延后新截止时间、视频完成用与看板一致的双条件
   （effective≥0.85 且 position≥0.90）、提交时间取服务端、停用账号不进分母；
3. 五个页面同源：看板与报表对同一份数据给出同一个数，导出与页面一致。
"""
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime, timezone as dt_timezone
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard.analytics import build_analytics
from dashboard.models import Assignment
from dashboard.reports import _sheet_rows, build_reports
from dashboard.selectors import (
    build_day_matrix,
    completion,
    completion_rate,
    completion_rate_text,
    effective_deadline,
    is_on_time,
    is_video_completed,
    on_time_rate,
)
from dashboard.tests import add_review, create_review_database


class CompletionRatePureTests(TestCase):
    def test_normal_rate_uses_one_decimal(self):
        self.assertEqual(completion_rate(done=2, total=3, scope="summary", window="a"), 66.7)

    def test_empty_roster_is_unset_not_100_percent(self):
        # 旧代码 total=0 时退化成 done/len(done)，这里必须返回 None。
        self.assertIsNone(completion_rate(done=1, total=set(), scope="summary"))
        self.assertIsNone(completion_rate(done=0, total=0, scope="summary"))
        self.assertEqual(completion_rate_text(None), "未设置")
        self.assertEqual(completion_rate_text(66.7), "66.7%")

    def test_identities_are_intersected_and_deduped(self):
        done = {("示例学校", "张三"), ("示例学校", "张三"), ("外地学校", "张三")}
        total = {("示例学校", "张三"), ("示例学校", "李四")}
        self.assertEqual(completion_rate(done=done, total=total, scope="assignment"), 50.0)

    def test_done_count_is_clipped_to_total(self):
        self.assertEqual(completion_rate(done=5, total=3, scope="group"), 100.0)

    def test_scope_and_window_are_labels_only(self):
        first = completion_rate(done=1, total=2, scope="a", window="x")
        second = completion_rate(done=1, total=2, scope="b", window="y")
        self.assertEqual(first, second)
        self.assertEqual(first, 50.0)

    def test_completion_alias_keeps_old_name(self):
        self.assertIs(completion, completion_rate)

    def test_zero_percent_is_distinct_from_unset(self):
        # 真·0%（有人但没交）必须显示 0.0%，不能和空名单的「未设置」混为一谈。
        self.assertEqual(completion_rate(done=0, total=3, scope="summary"), 0.0)
        self.assertEqual(completion_rate_text(0.0), "0.0%")

    def test_list_inputs_are_deduped_and_intersected(self):
        done = [("示例学校", "张三"), ("示例学校", "张三"), ("外地学校", "张三")]
        total = [("示例学校", "张三"), ("示例学校", "李四")]
        self.assertEqual(completion_rate(done=done, total=total, scope="list-input"), 50.0)

    def test_day_matrix_rate_goes_through_unified_function(self):
        # 格子完成率分母是"学生×学习日"，不与学生完成率混算，但空值与精度同源。
        roster = [
            {"school": "示例学校", "school_key": "示例学校", "name": "张三"},
            {"school": "示例学校", "school_key": "示例学校", "name": "李四"},
        ]
        columns = [
            {"key": "day01", "label": "第 1 天"},
            {"key": "day02", "label": "第 2 天"},
        ]
        submitted = {("示例学校", "张三"): {"day01", "day02"}}
        matrix, _ = build_day_matrix(roster, columns, submitted)
        self.assertEqual(matrix["cells_total"], 4)
        self.assertEqual(matrix["cells_done"], 2)
        self.assertEqual(matrix["completion_rate"], completion_rate(done=2, total=4, scope="day-matrix:cells"))
        self.assertEqual(matrix["completion_rate"], 50.0)


class DeadlineTests(TestCase):
    @staticmethod
    def _at(day, hour=12):
        return datetime(2026, 12, day, hour, tzinfo=dt_timezone.utc)

    def test_effective_deadline_prefers_extension(self):
        original = self._at(1)
        extended = self._at(5)
        self.assertEqual(effective_deadline(original), original)
        self.assertEqual(effective_deadline(original, extension=extended), extended)
        self.assertEqual(effective_deadline(original, extension={"deadline_at": extended}), extended)
        self.assertEqual(effective_deadline(original, extension={}), original)

    def test_before_and_exactly_at_deadline_are_on_time(self):
        due = self._at(3)
        self.assertTrue(is_on_time(self._at(2), due))
        self.assertTrue(is_on_time(due, due))

    def test_extended_deadline_makes_late_submission_on_time(self):
        original = self._at(3)
        extended = self._at(6)
        submitted = self._at(5)
        self.assertFalse(is_on_time(submitted, original))
        self.assertTrue(is_on_time(submitted, original, extension=extended))

    def test_video_must_also_be_completed(self):
        due = self._at(3)
        self.assertFalse(is_on_time(self._at(2), due, video_completed=False))
        self.assertTrue(is_on_time(self._at(2), due, video_completed=True))

    def test_missing_deadline_or_submission(self):
        self.assertIsNone(is_on_time(self._at(2), None))
        self.assertFalse(is_on_time(None, self._at(3)))

    # --- 视频完成判定：与看板一致的双条件（口径 3）---
    def test_video_completed_requires_both_conditions(self):
        # effective_watch_ratio≥0.85 且 max_position_ratio≥0.90，缺一不可。
        self.assertFalse(is_video_completed(0.80, position_progress=0.95))  # 有效观看不足
        self.assertFalse(is_video_completed(0.95, position_progress=0.80))  # 播放位置不足
        self.assertTrue(is_video_completed(0.86, position_progress=0.91))    # 两条都满足

    def test_video_completed_exact_thresholds_count_as_done(self):
        # 恰好卡在 0.85 / 0.90 算完成（>= 而非 >）。
        self.assertTrue(is_video_completed(0.85, position_progress=0.90))

    def test_video_completed_just_below_thresholds_fails(self):
        self.assertFalse(is_video_completed(0.849, position_progress=0.90))
        self.assertFalse(is_video_completed(0.85, position_progress=0.899))

    def test_video_completed_accepts_watch_summary_dict(self):
        # 直接传服务端 watch_summary 结构，自动取两个字段。
        summary = {"effective_watch_ratio": 0.92, "max_position_ratio": 0.95}
        self.assertTrue(is_video_completed(summary))
        self.assertFalse(is_video_completed({"effective_watch_ratio": 0.92, "max_position_ratio": 0.80}))
        self.assertFalse(is_video_completed({"effective_watch_ratio": 0.50, "max_position_ratio": 0.95}))

    def test_video_completed_accepts_ratio_or_percent(self):
        # 0-1 比例与 0-100 百分数都认。
        self.assertTrue(is_video_completed(85, position_progress=90))    # 百分数
        self.assertTrue(is_video_completed(0.85, position_progress=0.90))
        self.assertFalse(is_video_completed(84, position_progress=90))

    def test_video_completed_bad_values_are_not_completed(self):
        # 缺 position、脏值、负值为未完成。
        self.assertFalse(is_video_completed(0.95))  # 缺 position_progress
        for value in (None, "", "n/a", -0.1):
            self.assertFalse(is_video_completed(value, position_progress=0.95))

    def test_on_time_uses_video_progress_when_supplied(self):
        due = self._at(3)
        summary_ok = {"effective_watch_ratio": 0.90, "max_position_ratio": 0.95}
        summary_bad = {"effective_watch_ratio": 0.90, "max_position_ratio": 0.80}
        # 提交及时但只满足其中一个视频条件 → 不算按时；双条件都满足 → 算按时。
        self.assertFalse(is_on_time(self._at(2), due, video_progress=summary_bad, video_completed=True))
        self.assertTrue(is_on_time(self._at(2), due, video_progress=summary_ok, video_completed=False))

    # --- 延期 vs 个人迟交（口径 2）---
    def test_extension_must_be_a_forward_shift(self):
        original = self._at(3)
        earlier = self._at(1)
        same = self._at(3)
        later = self._at(6)
        # 只有顺延（新值更晚）才被采用；提前/不变不是延期，回退原值。
        self.assertEqual(effective_deadline(original, extension=earlier), original)
        self.assertEqual(effective_deadline(original, extension=same), original)
        self.assertEqual(effective_deadline(original, extension=later), later)

    def test_personal_late_submission_does_not_count_as_extension(self):
        # 学生 day5 才交（超过原截止 day3），但截止时间没顺延 → 仍未按时。
        # 个人迟交时间是 submitted_at，不是 extension，不能拿它当新截止时间。
        self.assertFalse(is_on_time(
            self._at(5), self._at(3),
            video_progress={"effective_watch_ratio": 1.0, "max_position_ratio": 1.0},
        ))

    # --- 服务端时间口径（口径 4）---
    def test_iso_string_timestamps_are_server_side_and_comparable(self):
        # 服务端落库是 ISO 字符串（Z 结尾 UTC），要能直接比较。
        watched = {"effective_watch_ratio": 0.95, "max_position_ratio": 0.98}
        self.assertTrue(is_on_time(
            "2026-12-02T10:00:00Z", "2026-12-03T23:59:59Z", video_progress=watched
        ))
        self.assertFalse(is_on_time(
            "2026-12-05T10:00:00Z", "2026-12-03T23:59:59Z", video_progress=watched
        ))


class OnTimeRateTests(TestCase):
    """按时率：分子=按时人数，分母=在用账号应交人数（排除停用）。"""

    def test_on_time_rate_excludes_inactive_and_counts_only_on_time(self):
        # 在用名单 3 人，其中 2 人按时 → 66.7%；第 4 人停用不进分母。
        eligible = {("示例学校", "张三"), ("示例学校", "李四"), ("示例学校", "赵六")}
        on_time = {("示例学校", "张三"), ("示例学校", "李四")}
        self.assertEqual(on_time_rate(on_time=on_time, eligible=eligible), 66.7)

    def test_inactive_student_in_eligible_is_callers_error(self):
        # 函数信任调用方传入的名单已排除停用；若误把停用账号算进分母会稀释比率。
        eligible_with_inactive = {
            ("示例学校", "张三"), ("示例学校", "李四"),
            ("示例学校", "赵六"), ("示例学校", "王五停用"),
        }
        on_time = {("示例学校", "张三"), ("示例学校", "李四")}
        self.assertEqual(on_time_rate(on_time=on_time, eligible=eligible_with_inactive), 50.0)

    def test_empty_eligible_is_unset(self):
        self.assertIsNone(on_time_rate(on_time=set(), eligible=set()))

    def test_on_time_outside_eligible_is_not_counted(self):
        # 分子与分母取交集，名单外的人不会被算进来抬高分母外的比率。
        eligible = {("示例学校", "张三"), ("示例学校", "李四")}
        on_time = {("示例学校", "张三"), ("外地学校", "路人")}
        self.assertEqual(on_time_rate(on_time=on_time, eligible=eligible), 50.0)


class DashboardConsistencyTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.review_db = Path(self.tmp.name) / "review_results.sqlite3"
        create_review_database(self.review_db)
        with closing(sqlite3.connect(self.review_db)) as conn:
            conn.execute("ALTER TABLE review_results ADD COLUMN student_id TEXT NOT NULL DEFAULT ''")
            conn.execute(
                """
                CREATE TABLE submissions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    submission_id TEXT NOT NULL UNIQUE,
                    version INTEGER NOT NULL,
                    parent_submission_id TEXT NOT NULL DEFAULT '',
                    content_sha256 TEXT NOT NULL,
                    status TEXT NOT NULL,
                    received_at TEXT NOT NULL,
                    review_result_id INTEGER,
                    school_name TEXT NOT NULL,
                    assignment_key TEXT NOT NULL,
                    student_id TEXT NOT NULL
                )
                """
            )
            conn.commit()
        overrides = self.settings(REVIEW_DATABASE_PATH=self.review_db)
        overrides.enable()
        self.addCleanup(overrides.disable)

        users = get_user_model()
        self.teacher = users.objects.create_user("h1_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))

        for username, name in (("h1_a", "张三"), ("h1_b", "李四")):
            user = users.objects.create_user(username, password="ExamplePass2026!")
            user.profile.role = Profile.Role.STUDENT
            user.profile.school_name = "示例学校"
            user.profile.student_name = name
            user.profile.save()

        inactive = users.objects.create_user("h1_inactive", password="ExamplePass2026!")
        inactive.profile.role = Profile.Role.STUDENT
        inactive.profile.school_name = "示例学校"
        inactive.profile.student_name = "王五"
        inactive.profile.save()
        inactive.is_active = False
        inactive.save(update_fields=("is_active",))

    def _assignment(self, title="H1 作业", school="示例学校"):
        return Assignment.objects.create(
            title=title, school_name=school, status=Assignment.Status.PUBLISHED, created_by=self.teacher
        )

    def test_analytics_and_reports_agree_and_exclude_inactive(self):
        assignment = self._assignment()
        add_review(
            self.review_db,
            assignment_key=assignment.assignment_id,
            assignment_name=assignment.title,
            student_name="张三",
            school_name="示例学校",
        )

        board = build_analytics(assignment_key=assignment.assignment_id)
        report = build_reports(assignment_key=assignment.assignment_id)

        self.assertEqual(board["summary"]["target_count"], 2)
        self.assertEqual(report["summary"]["target_count"], 2)
        self.assertEqual(board["summary"]["completion_rate"], 50.0)
        self.assertEqual(report["summary"]["completion_rate"], 50.0)
        self.assertEqual(board["summary"]["completion_rate_display"], "50.0%")
        self.assertEqual(report["summary"]["completion_rate_display"], "50.0%")
        board_row = next(row for row in board["assignments"] if row["assignment_key"] == assignment.assignment_id)
        report_row = next(row for row in report["assignments"] if row["assignment_key"] == assignment.assignment_id)
        self.assertEqual(board_row["completion_rate"], board["summary"]["completion_rate"])
        self.assertEqual(report_row["completion_rate"], report["summary"]["completion_rate"])

    def test_empty_roster_is_unset_on_both_pages(self):
        assignment = self._assignment(title="空名单作业", school="没有学生的学校")

        board = build_analytics(assignment_key=assignment.assignment_id)
        report = build_reports(assignment_key=assignment.assignment_id)

        self.assertIsNone(board["summary"]["completion_rate"])
        self.assertIsNone(report["summary"]["completion_rate"])
        self.assertEqual(board["summary"]["completion_rate_display"], "未设置")
        self.assertEqual(report["summary"]["completion_rate_display"], "未设置")

        self.client.force_login(self.teacher)
        for url_name in ("teacher-analytics", "teacher-reports"):
            response = self.client.get(reverse(url_name))
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "未设置")
            self.assertNotContains(response, "None%")

    def test_export_sheets_share_the_same_completion_rate(self):
        """导出的完成率必须和看板/报表同源，不能导出时又算一遍。"""
        assignment = self._assignment(title="导出核验")
        add_review(
            self.review_db,
            assignment_key=assignment.assignment_id,
            assignment_name=assignment.title,
            student_name="张三",
            school_name="示例学校",
        )
        report = build_reports(assignment_key=assignment.assignment_id)
        sheets = {name: (headers, rows) for name, headers, rows in _sheet_rows(report)}

        overview = dict((row[0], row[1]) for row in sheets["总览"][1])
        self.assertEqual(overview["完成率(%)"], report["summary"]["completion_rate_display"])
        self.assertEqual(overview["完成率(%)"], "50.0%")

        group_headers, group_rows = sheets["作业对比"]
        rate_index = group_headers.index("完成率(%)")
        export_row = next(row for row in group_rows if row[0] == assignment.title)
        self.assertEqual(export_row[rate_index], "50.0%")

    def test_empty_roster_export_is_unset_not_100_percent(self):
        assignment = self._assignment(title="空名单导出", school="没有学生的学校")
        report = build_reports(assignment_key=assignment.assignment_id)
        sheets = {name: rows for name, _, rows in _sheet_rows(report)}
        overview = dict((row[0], row[1]) for row in sheets["总览"])
        self.assertEqual(overview["完成率(%)"], "未设置")
        self.assertNotIn("100.0%", str(sheets["总览"]))
