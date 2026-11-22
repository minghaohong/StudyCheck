# -*- coding: utf-8 -*-
"""评分量表落地：分项打分。

背景：`Assignment.rubric` 一直是自由 JSON，只在 md_library 校验「分项之和 = 题分」
时被读过，教师打分表单只有 0–100 一个总分。这一组用例守住三件事：
1. 各种历史写法的量表都能被规范成同一形（不认识就回退，不许把打分卡死）；
2. 有量表时 `teacher_score` 由后端按分项重算，改 POST 也改不动；
3. 没量表时行为与旧版完全一致（只需总分）。
"""

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard import rubric
from dashboard.forms import TeacherFeedbackForm
from dashboard.models import Assignment, TeacherFeedback
from dashboard.tests import TemporaryReviewDatabaseMixin, add_review


class RubricNormalizeTests(SimpleTestCase):
    def test_items_shape_is_the_canonical_one(self):
        items = rubric.normalize_rubric(
            {"items": [{"name": "准确性", "max_score": 40}, {"name": "完整性", "max_score": 20}]}
        )
        self.assertEqual([item["name"] for item in items], ["准确性", "完整性"])
        self.assertEqual(rubric.total_max(items), 60)

    def test_dimensions_and_bare_list_are_accepted(self):
        for raw in (
            {"dimensions": [{"title": "格式", "score": 10}]},
            [{"point": "格式", "points": 10}],
            [{"label": "格式", "weight": 10}],
        ):
            items = rubric.normalize_rubric(raw)
            self.assertEqual(len(items), 1, raw)
            self.assertEqual(items[0]["name"], "格式")
            self.assertEqual(items[0]["max_score"], 10)

    def test_legacy_mapping_of_name_to_score_is_accepted(self):
        items = rubric.normalize_rubric({"准确性": 40, "完整性": 20})
        self.assertEqual([(i["name"], i["max_score"]) for i in items], [("准确性", 40), ("完整性", 20)])

    def test_unknown_shapes_fall_back_to_empty_instead_of_raising(self):
        for raw in (None, "", 0, "随便写的一段话", {"note": "没有条目"}, [1, 2, 3]):
            self.assertEqual(rubric.normalize_rubric(raw), [], raw)

    def test_items_without_any_score_do_not_count_as_weights(self):
        items = rubric.normalize_rubric({"items": [{"name": "准确性"}]})
        self.assertEqual(len(items), 1)
        self.assertFalse(rubric.has_weights(items))

    def test_summarize_reads_saved_rows(self):
        text = rubric.summarize(
            [{"name": "准确性", "score": 32, "max_score": 40}, {"name": "完整性", "score": 18, "max_score": 20}]
        )
        self.assertEqual(text, "准确性 32/40 · 完整性 18/20")
        self.assertEqual(rubric.summarize(None), "")


class TeacherFeedbackFormRubricTests(SimpleTestCase):
    ITEMS = [{"name": "准确性", "max_score": 40, "desc": ""}, {"name": "完整性", "max_score": 20, "desc": ""}]

    def test_without_rubric_behaviour_is_unchanged(self):
        form = TeacherFeedbackForm({"decision": "approved", "teacher_score": 88, "ai_weight_percent": 40})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["teacher_score"], 88)
        self.assertEqual(form.cleaned_data["rubric_scores"], [])
        self.assertNotIn("rubric_score_0", form.fields)

    def test_with_rubric_total_is_computed_from_items(self):
        form = TeacherFeedbackForm(
            {"decision": "approved", "rubric_score_0": 32, "rubric_score_1": 18, "teacher_score": 90},
            rubric_items=self.ITEMS,
        )
        self.assertTrue(form.is_valid(), form.errors)
        # 前端传了 90，后端按分项重算成 50——这不是 bug，是不信任前端。
        self.assertEqual(form.cleaned_data["teacher_score"], 50)
        self.assertEqual(
            form.cleaned_data["rubric_scores"],
            [
                {"name": "准确性", "score": 32.0, "max_score": 40.0},
                {"name": "完整性", "score": 18.0, "max_score": 20.0},
            ],
        )

    def test_item_over_its_max_is_rejected(self):
        form = TeacherFeedbackForm(
            {"decision": "approved", "rubric_score_0": 45, "rubric_score_1": 10},
            rubric_items=self.ITEMS,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("rubric_score_0", form.errors)

    def test_blank_items_count_as_zero(self):
        form = TeacherFeedbackForm({"decision": "note"}, rubric_items=self.ITEMS)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["teacher_score"], 0)


class RubricScoringViewTests(TemporaryReviewDatabaseMixin, TestCase):
    def setUp(self):
        super().setUp()
        review_settings = self.settings(
            REVIEW_DATABASE_PATH=self.review_database_path,
            SUBMISSION_FILES_DIR=self.submission_files_dir,
        )
        review_settings.enable()
        self.addCleanup(review_settings.disable)
        self.teacher = get_user_model().objects.create_user("rubric_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))
        self.record_id = add_review(self.review_database_path)
        self.assignment = Assignment.objects.create(
            title="光学作业",
            school_name="示例学校",
            # 评审库里的 assignment_key 就是作业公开编号，见 views/common.py
            assignment_id="optics-01",
            rubric={
                "version": "v1",
                "items": [
                    {"name": "准确性", "max_score": 40},
                    {"name": "完整性", "max_score": 20},
                ],
            },
            created_by=self.teacher,
        )

    def test_detail_page_shows_one_input_per_dimension(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("submission-detail", args=(self.record_id,)))
        self.assertContains(response, "按评分量表打分")
        self.assertContains(response, "rubric_score_0")
        self.assertContains(response, "rubric_score_1")
        self.assertContains(response, "准确性")
        self.assertContains(response, "rubric-total-input")

    def test_post_saves_item_scores_and_stores_the_sum(self):
        self.client.force_login(self.teacher)
        self.client.post(
            reverse("submission-feedback", args=(self.record_id,)),
            {
                "decision": "approved",
                "rubric_score_0": 32,
                "rubric_score_1": 18,
                "teacher_score": 99,  # 前端伪造的总分必须被忽略
                "ai_weight_percent": 0,
                "comment": "思路清楚。",
            },
        )
        feedback = TeacherFeedback.objects.get()
        self.assertEqual(feedback.teacher_score, 50)
        self.assertEqual([row["name"] for row in feedback.rubric_scores], ["准确性", "完整性"])
        self.assertEqual(feedback.final_score, 50)

    def test_over_max_post_is_rejected_and_nothing_is_saved(self):
        self.client.force_login(self.teacher)
        response = self.client.post(
            reverse("submission-feedback", args=(self.record_id,)),
            {"decision": "approved", "rubric_score_0": 60, "rubric_score_1": 10},
            follow=True,
        )
        self.assertContains(response, "反馈未保存")
        self.assertFalse(TeacherFeedback.objects.exists())

    def test_assignment_without_rubric_keeps_the_plain_score_field(self):
        Assignment.objects.filter(pk=self.assignment.pk).update(rubric={})
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("submission-detail", args=(self.record_id,)))
        self.assertNotContains(response, "按评分量表打分")
        self.assertContains(response, "教师评分（0–100）")
