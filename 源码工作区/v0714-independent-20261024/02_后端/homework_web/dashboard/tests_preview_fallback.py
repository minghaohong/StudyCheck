# -*- coding: utf-8 -*-
"""教师结论页「预计最终成绩」预览回落已保存教师分。

现象：正式结论复合最终成绩 92.0（AI 初评 95×40% + 教师 90×60%）正确，
但下方预计分只显示 38.0（95×40%）——教师评分输入框为空，预览 JS 用
Number('') 把空框当 0 分，已保存教师分 90 没参与预览。

修法（模板 submission_detail.html）：预览优先输入框值，框空回落已保存
教师分与权重（data-saved-*）；都无时提示填写教师分后预览，不显示预计分。
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard.models import TeacherFeedback
from dashboard.tests import TemporaryReviewDatabaseMixin, add_review


class ScorePreviewFallbackTests(TemporaryReviewDatabaseMixin, TestCase):
    def setUp(self):
        super().setUp()
        review_settings = self.settings(
            REVIEW_DATABASE_PATH=self.review_database_path,
            SUBMISSION_FILES_DIR=self.submission_files_dir,
        )
        review_settings.enable()
        self.addCleanup(review_settings.disable)
        self.teacher = get_user_model().objects.create_user(
            "preview_teacher", password="Preview-pass-089!"
        )
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))
        # AI 初评 95，与现象一致。
        self.record_id = add_review(self.review_database_path, score=95)
        self.client.force_login(self.teacher)

    def _detail(self):
        response = self.client.get(reverse("submission-detail", args=(self.record_id,)))
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")

    def _feedback(self, teacher_score, ai_weight_percent=40, final_score=92.0):
        return TeacherFeedback.objects.create(
            review_record_id=self.record_id,
            school_name="示例学校",
            student_name="张三",
            assignment_name="光学作业",
            decision=TeacherFeedback.Decision.APPROVED,
            teacher_score=teacher_score,
            ai_weight_percent=ai_weight_percent,
            final_score=final_score,
            reviewer=self.teacher,
        )

    def test_saved_teacher_score_and_weight_are_exposed_for_preview(self):
        self._feedback(teacher_score=90)
        body = self._detail()
        # 正式结论仍是 92.0，预览数据源带上已保存的 90 / 40%。
        self.assertIn("复合最终成绩：92.0", body)
        self.assertIn('data-saved-teacher-score="90.0"', body)
        self.assertIn('data-saved-ai-weight="40"', body)
        self.assertIn('data-ai-score="95.0"', body)

    def test_preview_js_falls_back_instead_of_treating_blank_as_zero(self):
        self._feedback(teacher_score=90)
        body = self._detail()
        # 空框回落已保存值；旧的裸 Number(teacherScore?.value) 把空框算 0 分。
        self.assertIn("savedTeacherScore", body)
        self.assertIn("usingSaved", body)
        self.assertNotIn("const score = Number(teacherScore?.value);", body)

    def test_no_saved_score_leaves_fallback_empty_and_prompts(self):
        body = self._detail()
        self.assertIn('data-saved-teacher-score=""', body)
        self.assertIn('data-saved-ai-weight=""', body)
        self.assertIn("填写教师评分后显示预计最终成绩", body)

    def test_feedback_without_teacher_score_does_not_fall_back(self):
        self._feedback(teacher_score=None, final_score=None)
        body = self._detail()
        self.assertIn('data-saved-teacher-score=""', body)
        self.assertIn('data-saved-ai-weight=""', body)
