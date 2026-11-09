# -*- coding: utf-8 -*-
"""v0.7.2（P2）分数口径归一测试。

背景：``review_results.score`` 是原始得分，满分是 ``max_score``（可能是
50 分卷、10 分卷），而教师分固定是 0-100 的百分制。加权前若不做归一，
50 分卷的 40 分（=80%）会和 80 分的教师分直接相加，最终分被系统性压低。

本模块锁住三件事：
1. ``percent_of`` 的折算与兜底（满分缺失/非法按 100 处理，不抛异常）；
2. ``_composite`` 归一后加权 —— 50 分卷与 100 分卷同百分比必须同分；
3. 满分为 100 时结果与改造前完全一致（回归保险），以及两个写库入口
   （单份评分 API / 批量评分）都真的走了归一。
"""

import json
import sqlite3
import tempfile
from contextlib import closing
from io import StringIO
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard import grading
from dashboard.models import TeacherFeedback
from dashboard.tests import add_review, create_review_database


# ---------------------------------------------------------------------------
# 纯函数：percent_of
# ---------------------------------------------------------------------------


class PercentOfTests(TestCase):
    """percent_of：原始分 → 百分制。"""

    def test_partial_credit_paper(self):
        self.assertEqual(grading.percent_of(40, 50), 80.0)
        self.assertEqual(grading.percent_of(8, 10), 80.0)
        self.assertEqual(grading.percent_of(0, 20), 0.0)

    def test_hundred_point_paper_is_identity(self):
        self.assertEqual(grading.percent_of(86, 100), 86.0)

    def test_missing_max_score_falls_back_to_100(self):
        self.assertEqual(grading.percent_of(40, None), 40.0)

    def test_illegal_max_score_falls_back_to_100(self):
        for bad in (0, -5, "", "abc", [], {}):
            with self.subTest(max_score=bad):
                self.assertEqual(grading.percent_of(40, bad), 40.0)

    def test_illegal_score_returns_none(self):
        for bad in (None, "", "abc", []):
            with self.subTest(score=bad):
                self.assertIsNone(grading.percent_of(bad, 50))

    def test_not_rounded_and_not_clamped(self):
        """折算只做量纲换算，四舍五入与上下限裁剪留给 _clamp_score。"""
        self.assertAlmostEqual(grading.percent_of(1, 3), 33.3333333, places=6)
        self.assertEqual(grading.percent_of(120, 100), 120.0)


# ---------------------------------------------------------------------------
# 纯函数：_composite 归一后加权
# ---------------------------------------------------------------------------


class CompositeScaleTests(TestCase):
    """_composite 的核心口径：AI 分先归一成百分制再加权。"""

    def test_same_percentage_scores_the_same_on_any_paper(self):
        """50 分卷的 40 分与 100 分卷的 80 分是同一水平，最终分必须相同。"""
        self.assertEqual(grading._composite(40, 80, 40, max_score=50), 80.0)
        self.assertEqual(grading._composite(80, 80, 40, max_score=100), 80.0)

    def test_regression_without_max_score(self):
        """不传 max_score 时行为与 v0.7.2 之前完全一致（老调用不炸）。"""
        self.assertEqual(grading._composite(80, 60, 40), 68.0)
        self.assertEqual(grading._composite(40, 80, 40), 64.0)

    def test_regression_when_max_score_is_100(self):
        """满分 100 时归一前后结果必须逐位相同。"""
        cases = [
            ((86, 90, 40), 88.4),
            ((80, 60, 40), 68.0),
            ((80, 60, 0), 60.0),
            ((80, 60, 100), 80.0),
            ((0, None, 40), 0.0),
            ((None, 0, 40), 0.0),
            ((120, 60, 40), 76.0),
        ]
        for (ai, teacher, weight), expected in cases:
            with self.subTest(ai=ai, teacher=teacher, weight=weight):
                self.assertEqual(
                    grading._composite(ai, teacher, weight, max_score=100),
                    expected,
                )

    def test_weight_extremes_on_partial_credit_paper(self):
        # ai_weight=0 → 完全按教师分
        self.assertEqual(grading._composite(40, 80, 0, max_score=50), 80.0)
        # ai_weight=100 → 完全按 AI 百分制分
        self.assertEqual(grading._composite(40, 80, 100, max_score=50), 80.0)
        # 教师分留空 → 取 AI 百分制分
        self.assertEqual(grading._composite(40, None, 40, max_score=50), 80.0)
        # AI 分缺失 → 取教师分
        self.assertEqual(grading._composite(None, 80, 40, max_score=50), 80.0)
        # 两边都缺失 → None（未评分，不偷偷按 0 分算）
        self.assertIsNone(grading._composite(None, None, 40, max_score=50))

    def test_illegal_max_score_never_raises(self):
        for bad in (None, 0, -5, "abc", "", []):
            with self.subTest(max_score=bad):
                self.assertEqual(grading._composite(40, 80, 40, max_score=bad), 64.0)

    def test_teacher_score_is_clamped_to_0_100(self):
        """教师分越界在合成层被夹紧（越界拦截另由 API 层负责）。"""
        self.assertEqual(grading._composite(40, 120, 0, max_score=50), 100.0)
        self.assertEqual(grading._composite(40, -20, 0, max_score=50), 0.0)

    def test_ai_percent_above_100_is_clamped(self):
        """得分超过满分（加分题等）折算后仍夹到 100，与改造前一致。"""
        self.assertEqual(grading._composite(60, 0, 100, max_score=50), 100.0)


# ---------------------------------------------------------------------------
# 端到端：两个写库入口 + 两个读接口
# ---------------------------------------------------------------------------


class _ScaleBase(TestCase):
    """一份可指定 score / max_score 的评审记录 + 对应提交台账。"""

    score = 40
    max_score = 50
    student_name = "张三"
    school_name = "示例学校"
    assignment_name = "光学作业"
    submission_id = "sub-p2"
    student_id = "stu-p2"

    def setUp(self):
        super().setUp()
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

        self.record_id = add_review(
            self.review_db,
            school_name=self.school_name,
            student_name=self.student_name,
            assignment_name=self.assignment_name,
            assignment_key="optics-01",
            score=self.score,
            max_score=self.max_score,
            status="passed",
            updated_at="2026-10-21T09:00:00+08:00",
        )
        with closing(sqlite3.connect(self.review_db)) as conn:
            conn.execute(
                "UPDATE review_results SET student_id = ? WHERE id = ?",
                (self.student_id, self.record_id),
            )
            conn.execute(
                """
                INSERT INTO submissions (
                    submission_id, version, parent_submission_id, content_sha256,
                    status, received_at, review_result_id, school_name,
                    assignment_key, student_id
                ) VALUES (?, 1, '', ?, 'received', ?, ?, ?, ?, ?)
                """,
                (
                    self.submission_id,
                    "a" * 64,
                    "2026-10-21T08:00:00+00:00",
                    self.record_id,
                    self.school_name,
                    "optics-01",
                    self.student_id,
                ),
            )
            conn.commit()

        self.teacher = get_user_model().objects.create_user("p2_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.school_name = self.school_name
        self.teacher.profile.student_name = "廖一涵"
        self.teacher.profile.save()

    def _post_feedback(self, **payload):
        body = {
            "decision": "approved",
            "comment": "完成质量不错",
            "teacher_score": 80,
            "ai_weight_percent": 40,
            "expected_version": 1,
        }
        body.update(payload)
        self.client.force_login(self.teacher)
        return self.client.post(
            reverse("teacher-api-submission-feedback", args=(self.submission_id,)),
            data=json.dumps(body),
            content_type="application/json",
        )


class PartialCreditFeedbackTests(_ScaleBase):
    """50 分卷：旧实现会算出 64，正确结果是 80。"""

    def test_single_feedback_api_normalises_final_score(self):
        response = self._post_feedback(teacher_score=80, ai_weight_percent=40)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["final_score"], 80.0)
        feedback = TeacherFeedback.objects.get(review_record_id=self.record_id)
        self.assertEqual(feedback.final_score, 80.0)
        self.assertEqual(feedback.teacher_score, 80)

    def test_batch_decide_normalises_final_score(self):
        result = grading.batch_decide(
            submission_ids=[self.submission_id],
            payload={
                "decision": "approved",
                "expected_version": 1,
                "teacher_score": 80,
                "ai_weight_percent": 40,
            },
            user=self.teacher,
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["succeeded"], 1)
        feedback = TeacherFeedback.objects.get(review_record_id=self.record_id)
        self.assertEqual(feedback.final_score, 80.0)
        self.assertEqual(result["items"][0]["final_score"], 80.0)

    def test_teacher_score_out_of_range_is_rejected(self):
        for bad in (120, -1, "abc"):
            with self.subTest(teacher_score=bad):
                response = self._post_feedback(teacher_score=bad)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"], "invalid_score")
        self.assertFalse(TeacherFeedback.objects.filter(review_record_id=self.record_id).exists())

    def test_submissions_api_exposes_percent_and_keeps_raw(self):
        self.client.force_login(self.teacher)
        payload = self.client.get(reverse("teacher-api-submissions")).json()
        item = payload["items"][0]
        # 原始分原样保留（老前端还在读 score / max_score）
        self.assertEqual(item["score"], 40)
        self.assertEqual(item["max_score"], 50)
        # 新增百分制字段
        self.assertEqual(item["score_percent"], 80.0)

    def test_build_queue_exposes_percent_and_keeps_raw(self):
        queue = grading.build_queue(assignment_key="optics-01")
        self.assertTrue(queue["ok"])
        item = queue["items"][0]
        self.assertEqual(item["raw_score"], 40)
        self.assertEqual(item["max_score"], 50)
        self.assertEqual(item["ai_score"], 80.0)
        self.assertEqual(item["score_percent"], 80.0)


class FullCreditFeedbackTests(_ScaleBase):
    """满分 100 的回归保险：改造前后逐位一致。"""

    score = 86
    max_score = 100

    def test_final_score_matches_legacy_value(self):
        response = self._post_feedback(teacher_score=90, ai_weight_percent=40)
        self.assertEqual(response.status_code, 200)
        # 86 * 0.4 + 90 * 0.6 = 88.4
        self.assertAlmostEqual(response.json()["final_score"], 88.4, places=2)
        feedback = TeacherFeedback.objects.get(review_record_id=self.record_id)
        self.assertAlmostEqual(feedback.final_score, 88.4, places=2)

    def test_ai_only_and_teacher_only_paths(self):
        self.assertEqual(self._post_feedback(teacher_score="", ai_weight_percent=40).json()["final_score"], 86)
        self.assertEqual(self._post_feedback(teacher_score=92, ai_weight_percent=0).json()["final_score"], 92)


# ---------------------------------------------------------------------------
# 历史脏数据重算命令（recompute_final_scores）
# ---------------------------------------------------------------------------


class RecomputeFinalScoresCommandTests(TestCase):
    """默认 dry-run、--apply 才写库、跳过满分 100 / 0 的行、--school 过滤。"""

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.review_db = Path(self.tmp.name) / "review_results.sqlite3"
        create_review_database(self.review_db)
        overrides = self.settings(REVIEW_DATABASE_PATH=self.review_db)
        overrides.enable()
        self.addCleanup(overrides.disable)

        self.teacher = get_user_model().objects.create_user("p2_recompute", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save()

        # 50 分卷：旧实现 40*0.4+80*0.6=64，正确 80
        self.partial = self._add_row("示例学校", "张三", score=40, max_score=50, teacher_score=80, final=64.0)
        # 100 分卷：重算结果必然相同，应被跳过
        self.full = self._add_row("示例学校", "李四", score=86, max_score=100, teacher_score=90, final=88.4)
        # 满分脏数据：无口径可折算，应被跳过
        self.zero = self._add_row("示例学校", "王五", score=0, max_score=0, teacher_score=70, final=28.0)
        # 另一所学校的 50 分卷：60*0.4+90*0.6=78
        self.other = self._add_row("外地学校", "赵六", score=30, max_score=50, teacher_score=90, final=72.0)

    def _add_row(self, school, name, *, score, max_score, teacher_score, final):
        record_id = add_review(
            self.review_db,
            school_name=school,
            student_name=name,
            assignment_name="光学作业",
            assignment_key="optics-01",
            score=score,
            max_score=max_score,
            status="passed",
            updated_at="2026-10-21T09:00:00+08:00",
        )
        return TeacherFeedback.objects.create(
            review_record_id=record_id,
            school_name=school,
            student_name=name,
            assignment_name="光学作业",
            assignment_key="optics-01",
            decision=TeacherFeedback.Decision.APPROVED,
            teacher_score=teacher_score,
            ai_weight_percent=40,
            final_score=final,
            reviewer=self.teacher,
        )

    def _run(self, **options):
        out = StringIO()
        call_command("recompute_final_scores", stdout=out, **options)
        return out.getvalue()

    def test_dry_run_reports_but_writes_nothing(self):
        output = self._run()
        self.assertIn("[预览]", output)
        self.assertIn("旧 64.0 -> 新 80.0", output)
        self.assertIn("这是预览，未写任何数据", output)
        for row, expected in ((self.partial, 64.0), (self.full, 88.4), (self.zero, 28.0), (self.other, 72.0)):
            row.refresh_from_db()
            self.assertEqual(row.final_score, expected)

    def test_apply_rewrites_only_partial_credit_rows(self):
        output = self._run(apply=True)
        self.assertIn("[写入]", output)
        self.assertIn("已写入 2 行", output)
        expected = {self.partial.pk: 80.0, self.other.pk: 78.0, self.full.pk: 88.4, self.zero.pk: 28.0}
        for pk, value in expected.items():
            self.assertEqual(TeacherFeedback.objects.get(pk=pk).final_score, value)

    def test_full_credit_and_bad_max_score_are_skipped_and_counted(self):
        output = self._run(apply=True)
        self.assertIn("跳过 满分100 1 行", output)
        self.assertIn("满分无效 1 行", output)

    def test_school_filter_limits_scope(self):
        output = self._run(school="外地学校", apply=True)
        self.assertIn("扫描 1 行：待改 1 行", output)
        self.other.refresh_from_db()
        self.partial.refresh_from_db()
        self.assertEqual(self.other.final_score, 78.0)
        self.assertEqual(self.partial.final_score, 64.0)

    def test_recompute_matches_composite_helper(self):
        """命令必须与 grading._composite 同口径，而不是另写一份公式。"""
        self._run(apply=True)
        self.partial.refresh_from_db()
        self.assertEqual(
            self.partial.final_score,
            grading._composite(40, 80, 40, max_score=50),
        )
