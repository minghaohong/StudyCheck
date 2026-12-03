# -*- coding: utf-8 -*-
"""学习库后端测试（0.14.0 Phase 1 新增）。

覆盖计划 §2.8 的清单：7 个接口的正常/异常分支、上限 3 门（含必做）、
重复认领幂等、下架不可领、退回 24 小时分界、延期首次自动/二次须批、
逾期扫描两条分支、教师版答案不下发。

学生姓名/学校一律用合成值（测试学生甲/乙、测试学校），不用真实学生信息。
评审库用 ``TemporaryReviewDatabaseMixin`` 的临时库，不碰真实数据。
"""
import json
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import IntegrityError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import DeviceToken, Profile
from dashboard.library_claims import (
    count_active_claims,
    next_claim_id,
    overdue_sweep,
    student_claim_summary,
)
from dashboard.models import Assignment, ClaimRecord, LibraryItem, MarkdownLibraryItem
from .tests import TemporaryReviewDatabaseMixin, add_review

SCHOOL = "测试学校"
STUDENT_A = "测试学生甲"
STUDENT_B = "测试学生乙"

STUDENT_MD = """# C++Qt 逐集作业

- P001 第一集｜00:10:00｜https://www.bilibili.com/video/BV1test001
- P002 第二集｜00:12:00｜https://www.bilibili.com/video/BV1test002

## 参考答案
SECRET_TEACHER_ANSWER_LINE

- 答案：SECRET_INLINE_ANSWER
"""


def _auth(raw_token):
    return {"HTTP_AUTHORIZATION": "Bearer " + raw_token}


def _make_student(username, student_name, school=SCHOOL):
    user = get_user_model().objects.create_user(username, password="test-pass")
    user.profile.school_name = school
    user.profile.student_name = student_name
    user.profile.save(update_fields=("school_name", "student_name"))
    _token, raw = DeviceToken.issue(
        user=user, device_id="dev-" + username, auth_mode=DeviceToken.AuthMode.PASSWORD,
    )
    return user, raw


def _make_teacher(username):
    user = get_user_model().objects.create_user(username, password="test-pass")
    user.profile.role = Profile.Role.TEACHER
    user.profile.save(update_fields=("role",))
    return user


class LibraryTestBase(TestCase):
    def setUp(self):
        self.teacher = _make_teacher("lib_teacher")
        self.student_a, self.raw_a = _make_student("lib_student_a", STUDENT_A)
        self.student_b, self.raw_b = _make_student("lib_student_b", STUDENT_B)
        self.md_item = MarkdownLibraryItem.objects.create(
            title="C++Qt 逐集作业",
            source_filename="cpp-qt.md",
            source_sha256="a" * 64,
            source_markdown=STUDENT_MD,
            validation={"ok": True, "cards": 2, "format": "single_card"},
            status=MarkdownLibraryItem.Status.APPROVED,
            review_note="抽查 P001/P002 结构通过。",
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
        self.list_url = reverse("api-library-list")
        self.detail_url = reverse(
            "api-library-detail", kwargs={"library_item_id": self.item.library_item_id},
        )
        self.claim_url = reverse(
            "api-library-claim", kwargs={"library_item_id": self.item.library_item_id},
        )
        self.my_claims_url = reverse("api-library-my-claims")

    def _claim(self, raw=None, **payload):
        return self.client.post(
            self.claim_url,
            data=json.dumps(payload),
            content_type="application/json",
            **_auth(raw or self.raw_a),
        )

    def _read_params(self):
        return {"student_id": STUDENT_A, "school_name": SCHOOL}


class LibraryListTests(LibraryTestBase):
    def test_list_returns_only_listed_items(self):
        LibraryItem.objects.create(
            library_item_id="LIB-20261203-002",
            source_md=self.md_item,
            title="已下架的包",
            course_key="delisted-1",
            status=LibraryItem.Status.DELISTED,
        )
        response = self.client.get(self.list_url, self._read_params())
        self.assertEqual(response.status_code, 200)
        titles = [item["title"] for item in response.json()["items"]]
        self.assertIn("C++Qt 逐集作业", titles)
        self.assertNotIn("已下架的包", titles)

    def test_list_filters_by_difficulty_and_keyword(self):
        response = self.client.get(
            self.list_url, {**self._read_params(), "difficulty": "A"},
        )
        self.assertEqual(response.json()["total"], 0)
        response = self.client.get(
            self.list_url, {**self._read_params(), "difficulty": "B", "q": "C++Qt"},
        )
        self.assertEqual(response.json()["total"], 1)
        response = self.client.get(
            self.list_url, {**self._read_params(), "q": "不存在的课"},
        )
        self.assertEqual(response.json()["total"], 0)

    def test_list_hides_other_school_items(self):
        self.item.visibility_school = "另一所学校"
        self.item.save(update_fields=["visibility_school"])
        response = self.client.get(self.list_url, self._read_params())
        self.assertEqual(response.json()["total"], 0)

    def test_list_pagination_caps_page_size(self):
        for number in range(2, 6):
            LibraryItem.objects.create(
                library_item_id="LIB-20261203-%03d" % number,
                source_md=self.md_item,
                title="包 %d" % number,
                course_key="pack-%d" % number,
                status=LibraryItem.Status.LISTED,
            )
        response = self.client.get(
            self.list_url, {**self._read_params(), "page_size": 500},
        )
        payload = response.json()
        self.assertEqual(payload["page_size"], 100)
        self.assertEqual(payload["total"], 5)
        response = self.client.get(
            self.list_url, {**self._read_params(), "page": 2, "page_size": 2},
        )
        self.assertEqual(len(response.json()["items"]), 2)

    def test_list_requires_student_id(self):
        response = self.client.get(self.list_url, {"school_name": SCHOOL})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "missing_student_id")


class LibraryDetailTests(LibraryTestBase):
    def test_detail_returns_student_markdown_without_teacher_answers(self):
        response = self.client.get(self.detail_url, self._read_params())
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertIn("P001 第一集", payload["source_markdown"])
        self.assertNotIn("SECRET_TEACHER_ANSWER_LINE", response.content.decode())
        self.assertNotIn("SECRET_INLINE_ANSWER", response.content.decode())
        self.assertNotIn("reference_answer", response.content.decode())
        self.assertNotIn("source_sha256", response.content.decode())
        self.assertEqual(payload["days_choices"], [7, 14, 21, 28])

    def test_detail_404_for_delisted_and_unknown(self):
        self.item.status = LibraryItem.Status.DELISTED
        self.item.save(update_fields=["status"])
        response = self.client.get(self.detail_url, self._read_params())
        self.assertEqual(response.status_code, 404)
        unknown = reverse("api-library-detail", kwargs={"library_item_id": "LIB-20261203-999"})
        response = self.client.get(unknown, self._read_params())
        self.assertEqual(response.status_code, 404)


class LibraryClaimTests(LibraryTestBase):
    def test_claim_success_creates_claim_and_assignment_visible_only_to_claimer(self):
        response = self._claim(days=14)
        self.assertEqual(response.status_code, 201)
        payload = response.json()
        self.assertTrue(payload["claim_id"].startswith("CLM-"))
        self.assertIsNotNone(payload["assignment_id"])
        self.assertEqual(payload["status"], "active")
        claim = ClaimRecord.objects.get(claim_id=payload["claim_id"])
        self.assertEqual(claim.assignment.title, "C++Qt 逐集作业")
        self.assertIsNotNone(claim.assignment.deadline_at)
        self.assertEqual(claim.assignment.target_students.count(), 1)
        mine = self.client.get(
            reverse("api-assignment-list"),
            {"student_id": STUDENT_A, "school_name": SCHOOL},
        ).json()["assignments"]
        self.assertIn(payload["assignment_id"], [item["assignment_id"] for item in mine])
        others = self.client.get(
            reverse("api-assignment-list"),
            {"student_id": STUDENT_B, "school_name": SCHOOL},
        ).json()["assignments"]
        self.assertNotIn(payload["assignment_id"], [item["assignment_id"] for item in others])

    def test_claim_idempotent_returns_existing_claim(self):
        first = self._claim(days=14).json()
        second = self._claim(days=21)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json()["claim_id"], first["claim_id"])
        self.assertTrue(second.json()["already_claimed"])
        self.assertEqual(
            ClaimRecord.objects.filter(student_id=STUDENT_A, library_item=self.item).count(), 1,
        )

    def test_claim_limit_three_including_mandatory(self):
        for index in range(2):
            Assignment.objects.create(
                title="必做作业 %d" % index,
                school_name=SCHOOL,
                created_by=self.teacher,
                status=Assignment.Status.PUBLISHED,
            )
        self.assertEqual(count_active_claims(student_id=STUDENT_A, school_name=SCHOOL), 2)
        self.assertEqual(self._claim(days=14).status_code, 201)
        self.assertEqual(count_active_claims(student_id=STUDENT_A, school_name=SCHOOL), 3)
        second_item = LibraryItem.objects.create(
            library_item_id="LIB-20261203-002",
            source_md=self.md_item,
            title="第二包",
            course_key="pack-2",
            status=LibraryItem.Status.LISTED,
        )
        response = self.client.post(
            reverse("api-library-claim", kwargs={"library_item_id": second_item.library_item_id}),
            data=json.dumps({"days": 14}),
            content_type="application/json",
            **_auth(self.raw_a),
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"]["code"], "claim_limit_reached")

    def test_claim_delisted_item_returns_404(self):
        self.item.status = LibraryItem.Status.DELISTED
        self.item.save(update_fields=["status"])
        response = self._claim(days=14)
        self.assertEqual(response.status_code, 404)

    def test_claim_invalid_days_returns_400(self):
        response = self._claim(days=35)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "invalid_days")

    def test_claim_start_too_far_returns_400(self):
        start = (timezone.now() + timedelta(days=8)).isoformat()
        response = self._claim(days=14, start_at=start)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "invalid_start_at")

    def test_claim_without_token_returns_401(self):
        response = self.client.post(
            self.claim_url, data=json.dumps({"days": 14}), content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)

    def test_claim_for_other_student_returns_403(self):
        response = self._claim(raw=self.raw_b, student_id=STUDENT_A, school_name=SCHOOL)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["error"]["code"], "forbidden")

    def test_claim_without_profile_creates_pending_claim_only(self):
        user = get_user_model().objects.create_user("lib_no_profile", password="test-pass")
        _token, raw = DeviceToken.issue(
            user=user, device_id="dev-no-profile", auth_mode=DeviceToken.AuthMode.PASSWORD,
        )
        response = self.client.post(
            self.claim_url,
            data=json.dumps({"days": 14, "student_id": STUDENT_A, "school_name": SCHOOL}),
            content_type="application/json",
            **_auth(raw),
        )
        self.assertEqual(response.status_code, 201)
        payload = response.json()
        self.assertTrue(payload["pending_identity"])
        self.assertIsNone(payload["assignment_id"])
        self.assertIn("待教师确认身份", payload["message"])
        claim = ClaimRecord.objects.get(claim_id=payload["claim_id"])
        self.assertIsNone(claim.assignment)

    def test_claim_fixed_deadline_used(self):
        fixed = timezone.now() + timedelta(days=3)
        self.item.fixed_deadline = fixed
        self.item.save(update_fields=["fixed_deadline"])
        response = self._claim(days=28)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["deadline_at"], fixed.isoformat())


class MyClaimsTests(LibraryTestBase):
    def test_my_claims_lists_own_only(self):
        self._claim(days=14)
        mine = self.client.get(self.my_claims_url, self._read_params())
        self.assertEqual(len(mine.json()["claims"]), 1)
        others = self.client.get(
            self.my_claims_url, {"student_id": STUDENT_B, "school_name": SCHOOL},
        )
        self.assertEqual(others.json()["claims"], [])

    def test_claim_detail_404_for_other_student(self):
        claim_id = self._claim(days=14).json()["claim_id"]
        url = reverse("api-library-claim-detail", kwargs={"claim_id": claim_id})
        response = self.client.get(url, {"student_id": STUDENT_B, "school_name": SCHOOL})
        self.assertEqual(response.status_code, 404)
        response = self.client.get(url, self._read_params())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["claim_id"], claim_id)


class WithdrawTests(TemporaryReviewDatabaseMixin, LibraryTestBase):
    # 退回接口先读评审库确认有无提交（评审库不可用时 503、不放行），所以
    # 本类也要像 WithdrawSubmissionTests 一样提供临时评审库，否则
    # REVIEW_DATABASE_PATH 指向不存在的临时路径时全部退回调用都报 503。
    def setUp(self):
        super().setUp()
        self.review_settings = self.settings(REVIEW_DATABASE_PATH=self.review_database_path)
        self.review_settings.enable()
        self.addCleanup(self.review_settings.disable)

    def _withdraw(self, claim_id, raw=None, **payload):
        return self.client.post(
            reverse("api-library-claim-withdraw", kwargs={"claim_id": claim_id}),
            data=json.dumps(payload),
            content_type="application/json",
            **_auth(raw or self.raw_a),
        )

    def test_withdraw_within_24h_marks_withdrawn(self):
        claim_id = self._claim(days=14).json()["claim_id"]
        response = self._withdraw(claim_id, reason="不想学了")
        self.assertEqual(response.status_code, 200)
        claim = ClaimRecord.objects.get(claim_id=claim_id)
        self.assertEqual(claim.status, ClaimRecord.Status.WITHDRAWN)
        self.assertIn("24小时内退回", claim.withdraw_reason)
        self.assertIsNotNone(claim.withdrawn_at)
        # 0.14.0 退回关作业：认领建的 Assignment 只改状态为 CLOSED、不删除；
        # 学生任务列表只列 PUBLISHED，退回后该任务不再出现。
        assignment = Assignment.objects.get(pk=claim.assignment_id)
        self.assertEqual(assignment.status, Assignment.Status.CLOSED)
        visible = self.client.get(reverse("api-assignment-list"), self._read_params()).json()["assignments"]
        self.assertEqual(visible, [])
        self.assertEqual(count_active_claims(student_id=STUDENT_A, school_name=SCHOOL), 0)

    def test_withdraw_after_24h_marks_abandoned(self):
        claim_id = self._claim(days=14).json()["claim_id"]
        claim = ClaimRecord.objects.get(claim_id=claim_id)
        ClaimRecord.objects.filter(pk=claim.pk).update(
            claimed_at=timezone.now() - timedelta(hours=25),
        )
        response = self._withdraw(claim_id)
        self.assertEqual(response.status_code, 200)
        claim.refresh_from_db()
        self.assertEqual(claim.status, ClaimRecord.Status.ABANDONED)
        self.assertIn("中途退出", claim.withdraw_reason)
        # 0.14.0 退回关作业：超 24 小时记“中途退出”同样关闭认领建的 Assignment。
        assignment = Assignment.objects.get(pk=claim.assignment_id)
        self.assertEqual(assignment.status, Assignment.Status.CLOSED)

    def test_withdraw_by_other_student_returns_404(self):
        claim_id = self._claim(days=14).json()["claim_id"]
        response = self._withdraw(claim_id, raw=self.raw_b)
        self.assertEqual(response.status_code, 404)

    def test_withdraw_non_active_returns_409(self):
        claim_id = self._claim(days=14).json()["claim_id"]
        self._withdraw(claim_id)
        response = self._withdraw(claim_id)
        self.assertEqual(response.status_code, 409)


class WithdrawSubmissionTests(TemporaryReviewDatabaseMixin, LibraryTestBase):
    def setUp(self):
        super().setUp()
        self.review_settings = self.settings(REVIEW_DATABASE_PATH=self.review_database_path)
        self.review_settings.enable()
        self.addCleanup(self.review_settings.disable)

    def test_withdraw_with_submission_refused(self):
        payload = self._claim(days=14).json()
        add_review(
            self.review_database_path,
            school_name=SCHOOL,
            student_name=STUDENT_A,
            assignment_name="C++Qt 逐集作业",
            assignment_key=payload["assignment_id"],
        )
        response = self.client.post(
            reverse("api-library-claim-withdraw", kwargs={"claim_id": payload["claim_id"]}),
            data=json.dumps({}),
            content_type="application/json",
            **_auth(self.raw_a),
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"]["code"], "has_submission")


class ExtendTests(TemporaryReviewDatabaseMixin, LibraryTestBase):
    # test_extend_non_active_returns_409 先调一次退回接口建非进行中状态，
    # 退回要读评审库（见 WithdrawTests 的注释），所以本类同样提供临时评审库。
    def setUp(self):
        super().setUp()
        self.review_settings = self.settings(REVIEW_DATABASE_PATH=self.review_database_path)
        self.review_settings.enable()
        self.addCleanup(self.review_settings.disable)

    def _extend(self, claim_id, raw=None, **payload):
        return self.client.post(
            reverse("api-library-claim-extend", kwargs={"claim_id": claim_id}),
            data=json.dumps(payload),
            content_type="application/json",
            **_auth(raw or self.raw_a),
        )

    def test_extend_first_auto_approves_seven_days(self):
        payload = self._claim(days=14).json()
        old_deadline = payload["deadline_at"]
        response = self._extend(payload["claim_id"])
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["extended"])
        self.assertEqual(data["extended_times"], 1)
        self.assertEqual(data["status"], "extended")
        old = timezone.datetime.fromisoformat(old_deadline)
        new = timezone.datetime.fromisoformat(data["deadline_at"])
        self.assertEqual(new - old, timedelta(days=7))
        # 延期同步认领建的 Assignment：截止与认领一致；原截止过后任务
        # 仍在学生任务列表里（只改 ClaimRecord 就会在原截止后消失）。
        assignment = Assignment.objects.get(assignment_id=payload["assignment_id"])
        self.assertEqual(assignment.deadline_at, new)
        visible = self.client.get(reverse("api-assignment-list"), self._read_params()).json()["assignments"]
        self.assertIn(payload["assignment_id"], [item["assignment_id"] for item in visible])
        with mock.patch(
            "dashboard.views.api.timezone_now",
            return_value=old + timedelta(days=1),
        ):
            visible = self.client.get(reverse("api-assignment-list"), self._read_params()).json()["assignments"]
        self.assertIn(payload["assignment_id"], [item["assignment_id"] for item in visible])

    def test_extend_second_goes_to_approval_queue(self):
        payload = self._claim(days=14).json()
        first = self._extend(payload["claim_id"]).json()
        response = self._extend(payload["claim_id"], reason="还想再学一周")
        self.assertEqual(response.status_code, 202)
        data = response.json()
        self.assertFalse(data["extended"])
        self.assertEqual(data["deadline_at"], first["deadline_at"])
        claim = ClaimRecord.objects.get(claim_id=payload["claim_id"])
        pending = (claim.progress_snapshot or {}).get("pending_extend_request")
        self.assertIsNotNone(pending)
        self.assertEqual(pending["reason"], "还想再学一周")

    def test_extend_second_repeat_is_idempotent(self):
        payload = self._claim(days=14).json()
        self._extend(payload["claim_id"])
        self._extend(payload["claim_id"], reason="第一次申请")
        response = self._extend(payload["claim_id"], reason="重复申请")
        self.assertEqual(response.status_code, 202)
        claim = ClaimRecord.objects.get(claim_id=payload["claim_id"])
        pending = (claim.progress_snapshot or {}).get("pending_extend_request")
        self.assertEqual(pending["reason"], "第一次申请")

    def test_extend_non_active_returns_409(self):
        payload = self._claim(days=14).json()
        self.client.post(
            reverse("api-library-claim-withdraw", kwargs={"claim_id": payload["claim_id"]}),
            data=json.dumps({}),
            content_type="application/json",
            **_auth(self.raw_a),
        )
        response = self._extend(payload["claim_id"])
        self.assertEqual(response.status_code, 409)


class CsrfEnforcedTests(TemporaryReviewDatabaseMixin, LibraryTestBase):
    """真实 HTTP 客户端会走 CsrfViewMiddleware；Django 测试客户端默认不校验
    CSRF，所以这里用 enforce_csrf_checks=True 的客户端回归：三个写接口必须
    @csrf_exempt（与 device_token_views 等既有令牌接口同一口径），否则真机
    认领/退回/延期一律 403。退回要读评审库，同样挂临时评审库。"""

    def setUp(self):
        super().setUp()
        self.review_settings = self.settings(REVIEW_DATABASE_PATH=self.review_database_path)
        self.review_settings.enable()
        self.addCleanup(self.review_settings.disable)

    def test_write_endpoints_work_without_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post(
            self.claim_url,
            data=json.dumps({"days": 14}),
            content_type="application/json",
            **_auth(self.raw_a),
        )
        self.assertEqual(response.status_code, 201)
        claim_id = response.json()["claim_id"]
        response = client.post(
            reverse("api-library-claim-extend", kwargs={"claim_id": claim_id}),
            data=json.dumps({}),
            content_type="application/json",
            **_auth(self.raw_a),
        )
        self.assertEqual(response.status_code, 200)
        response = client.post(
            reverse("api-library-claim-withdraw", kwargs={"claim_id": claim_id}),
            data=json.dumps({}),
            content_type="application/json",
            **_auth(self.raw_a),
        )
        self.assertEqual(response.status_code, 200)


class SweepTests(LibraryTestBase):
    def _expired_claim(self, item=None, **overrides):
        claim = ClaimRecord.objects.create(
            claim_id=next_claim_id(),
            student_id=STUDENT_A,
            school_name=SCHOOL,
            library_item=item or self.item,
            status=ClaimRecord.Status.ACTIVE,
            start_at=timezone.now() - timedelta(days=20),
            deadline_at=timezone.now() - timedelta(days=1),
            **overrides,
        )
        return claim

    def test_sweep_marks_completed_when_sc31_met(self):
        claim = self._expired_claim()
        result = overdue_sweep(now=timezone.now(), completion_check=lambda _c: True)
        self.assertEqual(result, {"checked": 1, "completed": 1, "overdue": 0, "errors": []})
        claim.refresh_from_db()
        self.assertEqual(claim.status, ClaimRecord.Status.COMPLETED)
        self.assertTrue((claim.progress_snapshot or {}).get("completed_late"))

    def test_sweep_marks_overdue_when_sc31_not_met(self):
        claim = self._expired_claim()
        result = overdue_sweep(now=timezone.now(), completion_check=lambda _c: False)
        self.assertEqual(result["overdue"], 1)
        claim.refresh_from_db()
        self.assertEqual(claim.status, ClaimRecord.Status.OVERDUE)

    def test_sweep_skips_non_expired_and_leaves_assignment(self):
        other_item = LibraryItem.objects.create(
            library_item_id="LIB-20261203-002",
            source_md=self.md_item,
            title="第二包",
            course_key="pack-2",
            status=LibraryItem.Status.LISTED,
        )
        expired = self._expired_claim(item=other_item)
        live = self._claim(days=14).json()
        result = overdue_sweep(now=timezone.now(), completion_check=lambda _c: False)
        self.assertEqual(result["checked"], 1)
        self.assertIsNone(expired.assignment)
        live_claim = ClaimRecord.objects.get(claim_id=live["claim_id"])
        self.assertEqual(live_claim.status, ClaimRecord.Status.ACTIVE)
        assignment = Assignment.objects.get(assignment_id=live["assignment_id"])
        self.assertEqual(assignment.status, Assignment.Status.PUBLISHED)

    def test_sweep_command_runs_and_dry_run_writes_nothing(self):
        claim = self._expired_claim()
        call_command("library_overdue_sweep", "--dry-run")
        claim.refresh_from_db()
        self.assertEqual(claim.status, ClaimRecord.Status.ACTIVE)
        call_command("library_overdue_sweep")
        claim.refresh_from_db()
        self.assertEqual(claim.status, ClaimRecord.Status.OVERDUE)


class AdminTests(LibraryTestBase):
    def test_student_cannot_open_teacher_library(self):
        self.client.force_login(self.student_a)
        self.assertEqual(self.client.get(reverse("teacher-library")).status_code, 403)

    def test_teacher_pages_render(self):
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(reverse("teacher-library-claims")).status_code, 200)
        self.assertEqual(
            self.client.get(reverse("teacher-library-extend-requests")).status_code, 200,
        )
        self._claim(days=14)
        response = self.client.get(reverse("teacher-library-claims"))
        self.assertContains(response, STUDENT_A)

    def test_teacher_can_create_and_toggle_item(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-library"))
        self.assertEqual(response.status_code, 200)
        response = self.client.post(reverse("teacher-library"), {
            "action": "create",
            "source_md_id": str(self.md_item.pk),
            "title": "光学路线 B",
            "course_key": "optics-b-92",
            "episode_count": "92",
            "estimated_hours": "15",
            "difficulty": "A",
            "audience_text": "光学方向",
            "default_days": "14",
            "max_active_claims": "3",
        })
        self.assertEqual(response.status_code, 302)
        item = LibraryItem.objects.get(course_key="optics-b-92")
        self.assertEqual(item.status, LibraryItem.Status.LISTED)
        response = self.client.post(reverse("teacher-library"), {
            "action": "toggle",
            "item_id": str(item.pk),
        })
        self.assertEqual(response.status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.status, LibraryItem.Status.DELISTED)

    def _pending_second_extend(self):
        payload = self._claim(days=14).json()
        self.client.post(
            reverse("api-library-claim-extend", kwargs={"claim_id": payload["claim_id"]}),
            data=json.dumps({}),
            content_type="application/json",
            **_auth(self.raw_a),
        )
        self.client.post(
            reverse("api-library-claim-extend", kwargs={"claim_id": payload["claim_id"]}),
            data=json.dumps({"reason": "再给一周"}),
            content_type="application/json",
            **_auth(self.raw_a),
        )
        return payload["claim_id"]

    def test_teacher_approves_second_extend(self):
        claim_id = self._pending_second_extend()
        claim = ClaimRecord.objects.get(claim_id=claim_id)
        old_deadline = claim.deadline_at
        self.client.force_login(self.teacher)
        response = self.client.post(
            reverse("teacher-library-extend-decide", kwargs={"claim_id": claim_id}),
            {"decision": "approved", "teacher_note": "同意"},
        )
        self.assertEqual(response.status_code, 302)
        claim.refresh_from_db()
        self.assertEqual(claim.deadline_at - old_deadline, timedelta(days=7))
        self.assertEqual(claim.extended_times, 2)
        self.assertEqual(claim.status, ClaimRecord.Status.EXTENDED)
        self.assertNotIn(
            "pending_extend_request", claim.progress_snapshot or {},
        )
        # 审批通过同步认领建的 Assignment 截止。
        assignment = Assignment.objects.get(pk=claim.assignment_id)
        self.assertEqual(assignment.deadline_at, claim.deadline_at)

    def test_teacher_rejects_second_extend(self):
        claim_id = self._pending_second_extend()
        claim = ClaimRecord.objects.get(claim_id=claim_id)
        old_deadline = claim.deadline_at
        self.client.force_login(self.teacher)
        response = self.client.post(
            reverse("teacher-library-extend-decide", kwargs={"claim_id": claim_id}),
            {"decision": "rejected", "teacher_note": "不同意"},
        )
        self.assertEqual(response.status_code, 302)
        claim.refresh_from_db()
        self.assertEqual(claim.deadline_at, old_deadline)
        self.assertEqual(claim.extended_times, 1)
        self.assertNotIn(
            "pending_extend_request", claim.progress_snapshot or {},
        )


class ModelTests(LibraryTestBase):
    def test_default_days_must_be_a_tier(self):
        with self.assertRaises(ValueError):
            LibraryItem.objects.create(
                library_item_id="LIB-20261203-099",
                source_md=self.md_item,
                title="坏档位",
                course_key="bad-tier",
                default_days=35,
            )

    def test_active_claim_unique_per_student_item(self):
        ClaimRecord.objects.create(
            claim_id="CLM-20261203-0001",
            student_id=STUDENT_A,
            school_name=SCHOOL,
            library_item=self.item,
            status=ClaimRecord.Status.ACTIVE,
            start_at=timezone.now(),
            deadline_at=timezone.now() + timedelta(days=14),
        )
        with self.assertRaises(IntegrityError):
            ClaimRecord.objects.create(
                claim_id="CLM-20261203-0002",
                student_id=STUDENT_A,
                school_name=SCHOOL,
                library_item=self.item,
                status=ClaimRecord.Status.ACTIVE,
                start_at=timezone.now(),
                deadline_at=timezone.now() + timedelta(days=14),
            )

    def test_student_claim_summary_counts(self):
        self._claim(days=14)
        summary = student_claim_summary(student_id=STUDENT_A, school_name=SCHOOL)
        self.assertEqual(summary["counts"]["active"], 1)
        self.assertEqual(summary["total"], 1)
        self.assertEqual(summary["claims"][0]["title"], "C++Qt 逐集作业")
