# -*- coding: utf-8 -*-
"""课程完成徽章后端测试（0.15.0 第一批 O2 新增）。

覆盖：完成→颁发、未完成→不颁发、重复跑不重复发奖、补发只插记录不改
旧数据、学生只能查到自己的徽章、满分里程碑、干跑不写库、管理命令。

学生姓名/学校一律用合成值（测试学生甲/乙、测试学校），不用真实学生信息。
评审库用 ``TemporaryReviewDatabaseMixin`` 的临时库，不碰真实数据。
完成判定用注入的 ``completion_check``（不依赖云档案快照）；默认判定
（``_sc31_completed``）本身已由逾期扫描的 SweepTests 覆盖，这里只测
“复用它、不另写规则”的接线：COMPLETED 状态的认领不再调判定。
"""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import Profile
from dashboard.badges import (
    award_badges_for_all,
    award_badges_for_student,
    count_would_award_course,
    count_would_award_milestone,
)
from dashboard.models import (
    Assignment,
    BadgeDefinition,
    ClaimRecord,
    LibraryItem,
    MarkdownLibraryItem,
    StudentBadge,
)
from .tests import TemporaryReviewDatabaseMixin, add_review

SCHOOL = "测试学校"
STUDENT_A = "测试学生甲"
STUDENT_B = "测试学生乙"


def _make_student(username, student_name, school=SCHOOL):
    user = get_user_model().objects.create_user(username, password="test-pass")
    user.profile.school_name = school
    user.profile.student_name = student_name
    user.profile.save(update_fields=("school_name", "student_name"))
    return user


def _make_teacher(username):
    user = get_user_model().objects.create_user(username, password="test-pass")
    user.profile.role = Profile.Role.TEACHER
    user.profile.save(update_fields=("role",))
    return user


class BadgeTestBase(TestCase):
    def setUp(self):
        self.teacher = _make_teacher("badge_teacher")
        self.student_a = _make_student("badge_student_a", STUDENT_A)
        self.student_b = _make_student("badge_student_b", STUDENT_B)
        self.md_item = MarkdownLibraryItem.objects.create(
            title="C++Qt 逐集作业",
            source_filename="cpp-qt.md",
            source_sha256="b" * 64,
            source_markdown="# C++Qt 逐集作业\n\n- P001 第一集",
            validation={"ok": True, "cards": 1, "format": "single_card"},
            status=MarkdownLibraryItem.Status.APPROVED,
            review_note="抽查通过。",
            created_by=self.teacher,
        )
        self.item = LibraryItem.objects.create(
            library_item_id="LIB-20261203-001",
            source_md=self.md_item,
            title="C++Qt 逐集作业",
            course_key="cpp-qt-124",
            episode_count=124,
            estimated_hours=20.5,
            difficulty="B",
            audience_text="计科学生",
            default_days=14,
            status=LibraryItem.Status.LISTED,
            published_by=self.teacher,
            published_at=timezone.now(),
        )
        self.assignment = Assignment.objects.create(
            title="C++Qt 逐集作业",
            school_name=SCHOOL,
            created_by=self.teacher,
            status=Assignment.Status.PUBLISHED,
            source_markdown="# C++Qt 逐集作业",
            source_filename="cpp-qt.md",
            source_sha256="b" * 64,
        )
        self.badges_url = reverse("api-student-badges")

    def _claim(self, status=ClaimRecord.Status.ACTIVE, assignment="__default__", **overrides):
        values = {
            "claim_id": "CLM-20261203-%04d" % (ClaimRecord.objects.count() + 1),
            "student_id": STUDENT_A,
            "school_name": SCHOOL,
            "library_item": self.item,
            "status": status,
            "start_at": timezone.now() - timedelta(days=20),
            "deadline_at": timezone.now() - timedelta(days=1),
        }
        values["assignment"] = self.assignment if assignment == "__default__" else assignment
        values.update(overrides)
        return ClaimRecord.objects.create(**values)

    def _params(self, student=STUDENT_A):
        return {"student_id": student, "school_name": SCHOOL}


class CourseBadgeTests(BadgeTestBase):
    def test_completed_claim_gets_course_badge(self):
        claim = self._claim(status=ClaimRecord.Status.COMPLETED)
        result = award_badges_for_student(
            student_id=STUDENT_A, school_name=SCHOOL,
            completion_check=lambda _c: (_ for _ in ()).throw(AssertionError("COMPLETED 不应再调判定")),
        )
        self.assertEqual(result["course_awarded"], 1)
        badge = StudentBadge.objects.get(student_id=STUDENT_A)
        self.assertEqual(badge.badge.code, "course-complete")
        self.assertEqual(badge.scope_key, "cpp-qt-124")
        self.assertEqual(badge.library_item, self.item)
        self.assertEqual(badge.source, "sweep")
        self.assertEqual(badge.detail["claim_id"], claim.claim_id)

    def test_active_claim_awarded_early_when_check_true(self):
        self._claim(status=ClaimRecord.Status.ACTIVE)
        result = award_badges_for_student(
            student_id=STUDENT_A, school_name=SCHOOL,
            completion_check=lambda _c: True,
        )
        self.assertEqual(result["course_awarded"], 1)

    def test_active_claim_gets_no_badge_when_check_false(self):
        self._claim(status=ClaimRecord.Status.ACTIVE)
        result = award_badges_for_student(
            student_id=STUDENT_A, school_name=SCHOOL,
            completion_check=lambda _c: False,
        )
        self.assertEqual(result["course_awarded"], 0)
        self.assertEqual(StudentBadge.objects.count(), 0)

    def test_claim_without_assignment_gets_no_badge(self):
        self._claim(status=ClaimRecord.Status.ACTIVE, assignment=None)
        result = award_badges_for_student(
            student_id=STUDENT_A, school_name=SCHOOL,
            completion_check=lambda _c: True,
        )
        self.assertEqual(result["course_awarded"], 0)

    def test_completed_claim_without_assignment_gets_course_badge(self):
        # 已完成的课无作业行也应发徽章：COMPLETED 状态本身即结论，
        # 不要求 assignment 在场（作业行被删 / 历史数据无作业行）。
        self._claim(status=ClaimRecord.Status.COMPLETED, assignment=None)
        result = award_badges_for_student(
            student_id=STUDENT_A, school_name=SCHOOL,
            completion_check=lambda _c: (_ for _ in ()).throw(AssertionError("COMPLETED 不应再调判定")),
        )
        self.assertEqual(result["course_awarded"], 1)
        badge = StudentBadge.objects.get(student_id=STUDENT_A)
        self.assertEqual(badge.badge.code, "course-complete")
        self.assertEqual(badge.scope_key, "cpp-qt-124")

    def test_completed_claim_without_assignment_is_idempotent(self):
        self._claim(status=ClaimRecord.Status.COMPLETED, assignment=None)
        first = award_badges_for_student(student_id=STUDENT_A, school_name=SCHOOL)
        second = award_badges_for_student(student_id=STUDENT_A, school_name=SCHOOL)
        self.assertEqual(first["course_awarded"], 1)
        self.assertEqual(second["course_awarded"], 0)
        self.assertEqual(StudentBadge.objects.count(), 1)

    def test_completed_claim_without_assignment_dry_run_counts(self):
        self._claim(status=ClaimRecord.Status.COMPLETED, assignment=None)
        self.assertEqual(
            count_would_award_course(student_id=STUDENT_A, school_name=SCHOOL), 1,
        )
        result = award_badges_for_student(
            student_id=STUDENT_A, school_name=SCHOOL, dry_run=True,
        )
        self.assertEqual(result["course_awarded"], 1)
        self.assertEqual(StudentBadge.objects.count(), 0)

    def test_award_is_idempotent_on_repeat_runs(self):
        self._claim(status=ClaimRecord.Status.COMPLETED)
        first = award_badges_for_student(student_id=STUDENT_A, school_name=SCHOOL)
        second = award_badges_for_student(student_id=STUDENT_A, school_name=SCHOOL)
        self.assertEqual(first["course_awarded"], 1)
        self.assertEqual(second["course_awarded"], 0)
        self.assertEqual(StudentBadge.objects.count(), 1)

    def test_backfill_shares_logic_and_marks_source(self):
        self._claim(status=ClaimRecord.Status.COMPLETED)
        result = award_badges_for_student(
            student_id=STUDENT_A, school_name=SCHOOL, source="backfill",
        )
        self.assertEqual(result["course_awarded"], 1)
        badge = StudentBadge.objects.get(student_id=STUDENT_A)
        self.assertEqual(badge.source, "backfill")
        # 日常颁发再跑一遍：不重复插，来源标记也不被改写。
        again = award_badges_for_student(student_id=STUDENT_A, school_name=SCHOOL)
        self.assertEqual(again["course_awarded"], 0)
        badge.refresh_from_db()
        self.assertEqual(badge.source, "backfill")
        self.assertEqual(StudentBadge.objects.count(), 1)

    def test_backfill_leaves_old_rows_untouched(self):
        claim = self._claim(
            status=ClaimRecord.Status.COMPLETED,
            progress_snapshot={"completed_late": True},
        )
        assignment_before = (
            self.assignment.status,
            self.assignment.title,
            self.assignment.deadline_at,
        )
        award_badges_for_student(
            student_id=STUDENT_A, school_name=SCHOOL, source="backfill",
        )
        claim.refresh_from_db()
        self.assertEqual(claim.status, ClaimRecord.Status.COMPLETED)
        self.assertEqual(claim.progress_snapshot, {"completed_late": True})
        self.assignment.refresh_from_db()
        self.assertEqual(
            (self.assignment.status, self.assignment.title, self.assignment.deadline_at),
            assignment_before,
        )

    def test_dry_run_counts_but_writes_nothing(self):
        self._claim(status=ClaimRecord.Status.COMPLETED)
        self.assertEqual(
            count_would_award_course(student_id=STUDENT_A, school_name=SCHOOL), 1,
        )
        result = award_badges_for_student(
            student_id=STUDENT_A, school_name=SCHOOL, dry_run=True,
        )
        self.assertEqual(result["course_awarded"], 1)
        self.assertEqual(StudentBadge.objects.count(), 0)


class MilestoneBadgeTests(TemporaryReviewDatabaseMixin, BadgeTestBase):
    def setUp(self):
        super().setUp()
        self.review_settings = self.settings(REVIEW_DATABASE_PATH=self.review_database_path)
        self.review_settings.enable()
        self.addCleanup(self.review_settings.disable)

    def _perfect(self, student=STUDENT_A, checked_at="2026-12-01T10:00:00+08:00", **overrides):
        values = {
            "school_name": SCHOOL,
            "student_name": student,
            "assignment_name": "C++Qt 第一集",
            "assignment_key": "cpp-qt-124-P001",
            "checked_at": checked_at,
            "score": 100,
            "max_score": 100,
        }
        values.update(overrides)
        return add_review(self.review_database_path, **values)

    def test_perfect_score_milestone_awarded(self):
        self._perfect()
        result = award_badges_for_student(student_id=STUDENT_A, school_name=SCHOOL)
        self.assertEqual(result["milestone_awarded"], 1)
        badge = StudentBadge.objects.get(badge__code="perfect-score")
        self.assertIsNone(badge.library_item)
        self.assertEqual(badge.scope_key, "perfect-score")
        self.assertEqual(badge.detail["assignment_key"], "cpp-qt-124-P001")
        self.assertEqual(badge.detail["assignment_name"], "C++Qt 第一集")

    def test_no_milestone_without_perfect_score(self):
        add_review(
            self.review_database_path, school_name=SCHOOL, student_name=STUDENT_A,
            assignment_name="C++Qt 第一集", assignment_key="cpp-qt-124-P001",
            score=86, max_score=100,
        )
        result = award_badges_for_student(student_id=STUDENT_A, school_name=SCHOOL)
        self.assertEqual(result["milestone_awarded"], 0)
        self.assertEqual(StudentBadge.objects.count(), 0)

    def test_milestone_awarded_only_once_earliest_detail_kept(self):
        self._perfect(checked_at="2026-12-02T10:00:00+08:00", assignment_key="cpp-qt-124-P002")
        self._perfect(checked_at="2026-12-01T10:00:00+08:00", assignment_key="cpp-qt-124-P001")
        award_badges_for_student(student_id=STUDENT_A, school_name=SCHOOL)
        award_badges_for_student(student_id=STUDENT_A, school_name=SCHOOL)
        self.assertEqual(StudentBadge.objects.filter(badge__code="perfect-score").count(), 1)
        badge = StudentBadge.objects.get(badge__code="perfect-score")
        self.assertEqual(badge.detail["assignment_key"], "cpp-qt-124-P001")

    def test_perfect_score_of_other_student_not_awarded(self):
        self._perfect(student=STUDENT_B)
        result = award_badges_for_student(student_id=STUDENT_A, school_name=SCHOOL)
        self.assertEqual(result["milestone_awarded"], 0)
        self.assertEqual(
            count_would_award_milestone(student_id=STUDENT_A, school_name=SCHOOL), 0,
        )

    def test_milestone_dry_run_counts_but_writes_nothing(self):
        self._perfect()
        self.assertEqual(
            count_would_award_milestone(student_id=STUDENT_A, school_name=SCHOOL), 1,
        )
        result = award_badges_for_student(
            student_id=STUDENT_A, school_name=SCHOOL, dry_run=True,
        )
        self.assertEqual(result["milestone_awarded"], 1)
        self.assertEqual(StudentBadge.objects.count(), 0)


class BadgeCommandTests(BadgeTestBase):
    def test_command_awards_and_backfill_source(self):
        self._claim(status=ClaimRecord.Status.COMPLETED)
        call_command(
            "award_badges", "--student", STUDENT_A, "--school", SCHOOL,
            "--source", "backfill",
        )
        badge = StudentBadge.objects.get(student_id=STUDENT_A)
        self.assertEqual(badge.source, "backfill")

    def test_command_dry_run_writes_nothing(self):
        self._claim(status=ClaimRecord.Status.COMPLETED)
        call_command(
            "award_badges", "--student", STUDENT_A, "--school", SCHOOL,
            "--dry-run",
        )
        self.assertEqual(StudentBadge.objects.count(), 0)

    def test_command_all_covers_claim_students(self):
        self._claim(status=ClaimRecord.Status.COMPLETED)
        result = award_badges_for_all()
        self.assertEqual(result["students"], 1)
        self.assertEqual(result["course_awarded"], 1)


class BadgeApiTests(BadgeTestBase):
    def test_api_returns_own_badges_only(self):
        self._claim(status=ClaimRecord.Status.COMPLETED)
        award_badges_for_student(student_id=STUDENT_A, school_name=SCHOOL)
        response = self.client.get(self.badges_url, self._params(STUDENT_A))
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(len(payload["badges"]), 1)
        badge = payload["badges"][0]
        self.assertEqual(badge["badge_code"], "course-complete")
        self.assertEqual(badge["name"], "课程完成")
        self.assertEqual(badge["icon"], "🎓")
        self.assertEqual(badge["kind"], "course")
        self.assertEqual(badge["course_key"], "cpp-qt-124")
        self.assertEqual(badge["course_title"], "C++Qt 逐集作业")
        self.assertIn("awarded_at", badge)
        # 乙查不到甲的徽章。
        other = self.client.get(self.badges_url, self._params(STUDENT_B))
        self.assertEqual(other.status_code, 200)
        self.assertEqual(other.json()["badges"], [])

    def test_api_requires_student_id(self):
        response = self.client.get(self.badges_url, {"school_name": SCHOOL})
        self.assertEqual(response.status_code, 400)

    def test_api_unknown_student_returns_empty(self):
        response = self.client.get(self.badges_url, self._params("陌生学生"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["badges"], [])

    def test_api_lists_definitions_even_before_any_award(self):
        # 定义表平时由颁发函数建；接口本身只读获奖记录，没有也不报错。
        response = self.client.get(self.badges_url, self._params(STUDENT_A))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["badges"], [])
        self.assertEqual(BadgeDefinition.objects.count(), 0)
