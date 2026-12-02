# -*- coding: utf-8 -*-
"""v0.7.1 P2 教师端教学报表（reports.py + 四个视图）的测试。

覆盖三类东西：

1. **口径**：完成率必须按发布范围算、同一作业多次提交只算最新一次；
2. **判定规则**：常见错误聚合、自查与教师分偏差、五条异常学生规则；
3. **行为边界**：导出格式、按薄弱点补发的安全约束（不能越过候选名单乱发）。
"""

import json
import tempfile
from datetime import date, timedelta
from pathlib import Path
from unittest import mock
from urllib.parse import unquote

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard import reports as teaching_reports
from dashboard.models import Assignment, AssignmentVersion, StudentGroup, TeacherFeedback
from dashboard.tests import add_review, create_review_database


def _iso(days_ago: int, hour: int = 9) -> str:
    moment = date.today() - timedelta(days=days_ago)
    return f"{moment.isoformat()}T{hour:02d}:00:00+08:00"


class P2Base(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.review_db = Path(self.tmp.name) / "review_results.sqlite3"
        create_review_database(self.review_db)
        overrides = self.settings(REVIEW_DATABASE_PATH=self.review_db)
        overrides.enable()
        self.addCleanup(overrides.disable)

        user_model = get_user_model()
        self.teacher = user_model.objects.create_user("p2_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))

        self.students = {}
        for index, name in enumerate(("张三", "李四", "王五")):
            user = user_model.objects.create_user(f"p2_stu_{index}", password="ExamplePass2026!")
            user.profile.role = Profile.Role.STUDENT
            user.profile.school_name = "示例学校"
            user.profile.student_name = name
            user.profile.save()
            self.students[name] = user.profile

        self.group = StudentGroup.objects.create(name="一班", school_name="示例学校", created_by=self.teacher)
        self.group.members.add(self.students["张三"].pk, self.students["李四"].pk)

        self.assignment = Assignment.objects.create(
            title="光学作业",
            school_name="示例学校",
            status=Assignment.Status.PUBLISHED,
            created_by=self.teacher,
        )
        self.assignment.target_groups.add(self.group)

    def seed(self, **kwargs):
        return add_review(self.review_db, **kwargs)

    def build(self, **kwargs):
        return teaching_reports.build_reports(**kwargs)


# ---------------------------------------------------------------------------
# 口径：完成率 / 平均分 / 去重
# ---------------------------------------------------------------------------


class ReportScopeTests(P2Base):
    def test_completion_rate_uses_publish_scope_not_submitters(self):
        """三个人里只有张三在分组内，李四也提交了但不在分组 —— 完成率应按 2 人算。"""
        self.seed(student_name="张三", assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", checked_at=_iso(3), updated_at=_iso(3))
        self.seed(student_name="李四", assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", checked_at=_iso(3), updated_at=_iso(3))
        self.seed(student_name="王五", assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", checked_at=_iso(3), updated_at=_iso(3))

        report = self.build(assignment_key=self.assignment.assignment_id)
        self.assertEqual(report["summary"]["target_count"], 2)
        self.assertEqual(report["summary"]["submitted_count"], 2)
        self.assertEqual(report["summary"]["completion_rate"], 100.0)

    def test_excluded_student_is_not_a_target(self):
        self.assignment.excluded_students.add(self.students["李四"].pk)
        self.seed(student_name="张三", assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", checked_at=_iso(2), updated_at=_iso(2))
        report = self.build(assignment_key=self.assignment.assignment_id)
        self.assertEqual(report["summary"]["target_count"], 1)
        self.assertEqual(report["summary"]["missing_count"], 0)

    def test_missing_students_counted_and_flagged(self):
        self.seed(student_name="张三", assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", checked_at=_iso(1), updated_at=_iso(1))
        report = self.build(assignment_key=self.assignment.assignment_id)
        self.assertEqual(report["summary"]["missing_count"], 1)
        not_submitted = next(item for item in report["risks"] if item["code"] == "not_submitted")
        self.assertEqual([item["name"] for item in not_submitted["students"]], ["李四"])

    def test_duplicate_submission_keeps_only_latest(self):
        """同一天交两次，只有 updated_at 更新的那条参与统计。"""
        self.seed(student_name="张三", assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", learning_day_key="day-1",
                  score=40, updated_at=_iso(2, 9))
        self.seed(student_name="张三", assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", learning_day_key="day-1",
                  score=90, updated_at=_iso(2, 11))
        report = self.build(assignment_key=self.assignment.assignment_id)
        zhangsan = next(item for item in report["students"] if item["name"] == "张三")
        self.assertEqual(zhangsan["submit_count"], 1)
        self.assertEqual(zhangsan["ai_score"], 90.0)

    def test_scores_are_normalised_to_percent(self):
        self.seed(student_name="张三", assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", score=8, max_score=10,
                  updated_at=_iso(1), checked_at=_iso(1))
        report = self.build(assignment_key=self.assignment.assignment_id)
        self.assertEqual(report["summary"]["average_ai_score"], 80.0)

    def test_zero_max_score_does_not_crash(self):
        self.seed(student_name="张三", assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", score=0, max_score=0,
                  updated_at=_iso(1), checked_at=_iso(1))
        report = self.build(assignment_key=self.assignment.assignment_id)
        self.assertEqual(report["summary"]["average_ai_score"], 0.0)

    def test_missing_database_reports_data_error(self):
        Path(self.review_db).unlink()
        report = self.build()
        self.assertTrue(report["data_error"])
        self.assertEqual(report["summary"]["record_count"], 0)


# ---------------------------------------------------------------------------
# 常见错误聚合
# ---------------------------------------------------------------------------


class CommonErrorTests(P2Base):
    def _seed_with_issues(self, name, issues, day="day-1", score=70):
        self.seed(student_name=name, assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", learning_day_key=day, learning_day_label=day,
                  score=score, issues=issues, checked_at=_iso(1), updated_at=_iso(1))

    def test_same_issue_with_trailing_punctuation_is_merged(self):
        self._seed_with_issues("张三", [{"level": "warn", "message": "标点符号错误。", "location": "第1题"}])
        self._seed_with_issues("李四", [{"level": "warn", "message": "标点符号错误", "location": "第2题"}])
        report = self.build(assignment_key=self.assignment.assignment_id)
        errors = report["common_errors"]
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["count"], 2)
        self.assertEqual(errors[0]["student_count"], 2)
        self.assertEqual(errors[0]["assignment_count"], 1)
        self.assertEqual(sorted(errors[0]["locations"]), ["第1题", "第2题"])

    def test_issue_without_message_uses_location(self):
        self._seed_with_issues("张三", [{"level": "warn", "location": "第三段"}])
        report = self.build(assignment_key=self.assignment.assignment_id)
        self.assertEqual(report["common_errors"][0]["text"], "第三段")

    def test_error_share_relative_to_submitted(self):
        """占比的分母是"已提交人数"，不是目标人数 —— 只在交了的人里算有多普遍。"""
        self._seed_with_issues("张三", [{"level": "error", "message": "单位缺失"}])
        report = self.build(assignment_key=self.assignment.assignment_id)
        self.assertEqual(report["common_errors"][0]["share"], 100.0)

    def test_error_limit_is_respected(self):
        issues = [{"level": "warn", "message": f"问题{i}"} for i in range(5)]
        self._seed_with_issues("张三", issues)
        report = self.build(assignment_key=self.assignment.assignment_id, error_limit=2)
        self.assertEqual(len(report["common_errors"]), 2)


# ---------------------------------------------------------------------------
# 自查与教师评分偏差
# ---------------------------------------------------------------------------


class DeviationTests(P2Base):
    def _feedback(self, name, teacher_score, decision=TeacherFeedback.Decision.APPROVED, final=None):
        return TeacherFeedback.objects.create(
            review_record_id=1,
            school_name="示例学校",
            student_name=name,
            assignment_name="光学作业",
            assignment_key=self.assignment.assignment_id,
            decision=decision,
            teacher_score=teacher_score,
            final_score=final,
            reviewer=self.teacher,
        )

    def test_delta_sign_and_threshold(self):
        self.seed(student_name="张三", assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", score=90, updated_at=_iso(1), checked_at=_iso(1))
        self.seed(student_name="李四", assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", score=50, updated_at=_iso(1), checked_at=_iso(1))
        self._feedback("张三", 60)
        self._feedback("李四", 90)

        report = self.build(assignment_key=self.assignment.assignment_id)
        by_name = {item["name"]: item for item in report["deviations"]}
        self.assertEqual(by_name["张三"]["delta"], -30.0)
        self.assertEqual(by_name["张三"]["direction"], "教师更低")
        self.assertEqual(by_name["张三"]["tone"], "warn")
        self.assertEqual(by_name["李四"]["delta"], 40.0)
        self.assertEqual(by_name["李四"]["direction"], "教师更高")

    def test_small_deviation_not_flagged(self):
        self.seed(student_name="张三", assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", score=80, updated_at=_iso(1), checked_at=_iso(1))
        self._feedback("张三", 82)
        report = self.build(assignment_key=self.assignment.assignment_id)
        self.assertEqual(report["deviations"][0]["tone"], "ok")
        self.assertEqual(report["summary"]["deviation"]["consistent"], 1)

    def test_students_without_teacher_score_are_skipped(self):
        self.seed(student_name="张三", assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", score=80, updated_at=_iso(1), checked_at=_iso(1))
        report = self.build(assignment_key=self.assignment.assignment_id)
        self.assertEqual(report["summary"]["deviation"]["compared"], 0)
        self.assertEqual(report["deviations"], [])

    def test_deviation_threshold_creates_risk(self):
        self.seed(student_name="张三", assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", score=95, updated_at=_iso(1), checked_at=_iso(1))
        self._feedback("张三", 55)
        report = self.build(assignment_key=self.assignment.assignment_id)
        gap = next(item for item in report["risks"] if item["code"] == "score_gap")
        self.assertEqual([item["name"] for item in gap["students"]], ["张三"])


# ---------------------------------------------------------------------------
# 异常学生
# ---------------------------------------------------------------------------


class RiskTests(P2Base):
    def test_low_streak_needs_two_low_scores(self):
        for index, score in enumerate((55, 58)):
            self.seed(student_name="张三", assignment_key=self.assignment.assignment_id,
                      assignment_name="光学作业", learning_day_key=f"day-{index}",
                      learning_day_label=f"第{index}天", score=score,
                      checked_at=_iso(2 - index), updated_at=_iso(2 - index))
        report = self.build(assignment_key=self.assignment.assignment_id)
        streak = next(item for item in report["risks"] if item["code"] == "low_streak")
        self.assertEqual([item["name"] for item in streak["students"]], ["张三"])

    def test_single_low_score_is_not_a_streak(self):
        self.seed(student_name="张三", assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", learning_day_key="day-0", score=40,
                  checked_at=_iso(1), updated_at=_iso(1))
        report = self.build(assignment_key=self.assignment.assignment_id)
        streak = next(item for item in report["risks"] if item["code"] == "low_streak")
        self.assertEqual(streak["students"], [])

    def test_inactive_student_flagged(self):
        self.seed(student_name="张三", assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", checked_at=_iso(30), updated_at=_iso(30))
        report = self.build(assignment_key=self.assignment.assignment_id)
        inactive = next(item for item in report["risks"] if item["code"] == "inactive")
        self.assertEqual([item["name"] for item in inactive["students"]], ["张三"])

    def test_recent_student_not_flagged_inactive(self):
        self.seed(student_name="张三", assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", checked_at=_iso(1), updated_at=_iso(1))
        report = self.build(assignment_key=self.assignment.assignment_id)
        inactive = next(item for item in report["risks"] if item["code"] == "inactive")
        self.assertEqual(inactive["students"], [])

    def test_returned_feedback_flagged(self):
        self.seed(student_name="张三", assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", checked_at=_iso(1), updated_at=_iso(1))
        TeacherFeedback.objects.create(
            review_record_id=1, school_name="示例学校", student_name="张三",
            assignment_name="光学作业", assignment_key=self.assignment.assignment_id,
            decision=TeacherFeedback.Decision.RETURNED, reviewer=self.teacher,
        )
        report = self.build(assignment_key=self.assignment.assignment_id)
        returned = next(item for item in report["risks"] if item["code"] == "returned")
        self.assertEqual([item["name"] for item in returned["students"]], ["张三"])
        self.assertEqual(returned["level"], "high")


# ---------------------------------------------------------------------------
# 按薄弱点补发候选
# ---------------------------------------------------------------------------


class ReassignCandidateTests(P2Base):
    def _seed_pair(self, message="单位缺失", punctuation=False):
        for name in ("张三", "李四"):
            self.seed(student_name=name, assignment_key=self.assignment.assignment_id,
                      assignment_name="光学作业", issues=[{"level": "error", "message": message}],
                      checked_at=_iso(1), updated_at=_iso(1))

    def test_candidate_needs_at_least_two_students(self):
        self.seed(student_name="张三", assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", issues=[{"level": "error", "message": "单位缺失"}],
                  checked_at=_iso(1), updated_at=_iso(1))
        report = self.build(assignment_key=self.assignment.assignment_id)
        self.assertEqual(report["reassign"], [])

    def test_candidate_lists_only_target_students(self):
        self._seed_pair()
        report = self.build(assignment_key=self.assignment.assignment_id)
        self.assertEqual(len(report["reassign"]), 1)
        names = [item["name"] for item in report["reassign"][0]["students"]]
        self.assertEqual(sorted(names), ["张三", "李四"])
        self.assertEqual(report["reassign"][0]["student_count"], 2)

    def test_candidate_has_suggested_title_and_instructions(self):
        self._seed_pair()
        report = self.build(assignment_key=self.assignment.assignment_id)
        candidate = report["reassign"][0]
        self.assertIn("单位缺失", candidate["suggested_title"])
        self.assertIn("单位缺失", candidate["suggested_instructions"])


# ---------------------------------------------------------------------------
# 维度对比
# ---------------------------------------------------------------------------


class DimensionTests(P2Base):
    def test_group_row_counts_members_and_submissions(self):
        self.seed(student_name="张三", assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", checked_at=_iso(1), updated_at=_iso(1))
        report = self.build()
        row = next(item for item in report["groups"] if item["name"] == "一班")
        self.assertEqual(row["member_count"], 2)
        self.assertEqual(row["submitted_count"], 1)
        self.assertEqual(row["completion_rate"], 50.0)

    def test_assignment_row_uses_publish_scope(self):
        self.seed(student_name="张三", assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", checked_at=_iso(1), updated_at=_iso(1))
        report = self.build()
        row = next(item for item in report["assignments"] if item["assignment_key"] == self.assignment.assignment_id)
        self.assertEqual(row["target_count"], 2)
        self.assertEqual(row["submitted_count"], 1)


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------


class ExportTests(P2Base):
    def test_workbook_is_real_xlsx(self):
        self.seed(student_name="张三", assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", issues=[{"level": "warn", "message": "单位缺失"}],
                  checked_at=_iso(1), updated_at=_iso(1))
        content, content_type, suffix = teaching_reports.export_workbook(
            self.build(assignment_key=self.assignment.assignment_id)
        )
        self.assertTrue(content.startswith(b"PK\x03\x04"))
        self.assertIn("spreadsheetml", content_type)
        self.assertTrue(suffix.endswith(".xlsx"))

    def test_workbook_falls_back_to_csv_without_openpyxl(self):
        real_import = __import__

        def fake_import(name, *args, **kwargs):
            if name.startswith("openpyxl"):
                raise ImportError("no openpyxl")
            return real_import(name, *args, **kwargs)

        with mock.patch("builtins.__import__", side_effect=fake_import):
            content, content_type, suffix = teaching_reports.export_workbook(self.build())
        self.assertTrue(content.startswith(b"\xef\xbb\xbf"))
        self.assertIn("text/csv", content_type)
        self.assertTrue(suffix.endswith(".csv"))


# ---------------------------------------------------------------------------
# 视图
# ---------------------------------------------------------------------------


class ReportViewTests(P2Base):
    def setUp(self):
        super().setUp()
        self.seed(student_name="张三", assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", issues=[{"level": "error", "message": "单位缺失"}],
                  checked_at=_iso(1), updated_at=_iso(1))
        self.seed(student_name="李四", assignment_key=self.assignment.assignment_id,
                  assignment_name="光学作业", issues=[{"level": "error", "message": "单位缺失"}],
                  checked_at=_iso(1), updated_at=_iso(1))
        self.client.force_login(self.teacher)

    def test_reports_page_renders(self):
        response = self.client.get(reverse("teacher-reports"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("教学报表", response.content.decode("utf-8"))

    def test_student_cannot_open_reports(self):
        self.client.force_login(self.students["张三"].user)
        response = self.client.get(reverse("teacher-reports"))
        self.assertIn(response.status_code, (302, 403))

    def test_api_returns_payload(self):
        response = self.client.get(reverse("teacher-api-reports"), {"assignment": self.assignment.assignment_id})
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["data"]["summary"]["target_count"], 2)

    def test_export_sets_utf8_filename(self):
        response = self.client.get(reverse("teacher-reports-export"))
        self.assertEqual(response.status_code, 200)
        disposition = response["Content-Disposition"]
        self.assertIn("filename*=UTF-8''", disposition)
        self.assertIn(".xlsx", unquote(disposition))


class ReassignViewTests(P2Base):
    def setUp(self):
        super().setUp()
        for name in ("张三", "李四"):
            self.seed(student_name=name, assignment_key=self.assignment.assignment_id,
                      assignment_name="光学作业", issues=[{"level": "error", "message": "单位缺失"}],
                      checked_at=_iso(1), updated_at=_iso(1))
        self.client.force_login(self.teacher)
        self.url = reverse("teacher-api-reports-reassign")

    def _post(self, **body):
        payload = {
            "topic": "单位缺失",
            "assignment": self.assignment.assignment_id,
            "school_name": "示例学校",
            "publish": False,
        }
        payload.update(body)
        return self.client.post(self.url, data=json.dumps(payload), content_type="application/json")

    def test_reassign_creates_draft_assignment(self):
        response = self._post()
        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertEqual(data["target_count"], 2)
        created = Assignment.objects.get(assignment_id=data["assignment_key"])
        self.assertEqual(created.status, Assignment.Status.DRAFT)
        self.assertEqual(
            sorted(created.target_students.values_list("student_name", flat=True)),
            ["张三", "李四"],
        )

    def test_reassign_can_publish_and_freezes_snapshot(self):
        response = self._post(publish=True)
        self.assertEqual(response.status_code, 200)
        created = Assignment.objects.get(assignment_id=response.json()["data"]["assignment_key"])
        self.assertEqual(created.status, Assignment.Status.PUBLISHED)
        self.assertTrue(AssignmentVersion.objects.filter(assignment=created).exists())

    def test_reassign_rejects_unknown_topic(self):
        response = self._post(topic="不存在的薄弱点")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "TOPIC_NOT_FOUND")

    def test_reassign_filters_students_outside_candidate_list(self):
        """请求里塞一个不在候选范围内的学生，应被整体拒绝而不是照发。"""
        response = self._post(student_keys=["示例学校|||王五"])
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "NO_TARGET")

    def test_reassign_respects_partial_selection(self):
        response = self._post(student_keys=["示例学校|||张三"])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["target_count"], 1)

    def test_reassign_requires_topic(self):
        response = self._post(topic="")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "INVALID_PAYLOAD")

    def test_reassign_infers_school_from_candidate_students(self):
        """请求没带学校时，用候选学生自己的学校，而不是拒绝或发错学校。"""
        response = self._post(school_name="")
        self.assertEqual(response.status_code, 200)
        created = Assignment.objects.get(assignment_id=response.json()["data"]["assignment_key"])
        self.assertEqual(created.school_name, "示例学校")
