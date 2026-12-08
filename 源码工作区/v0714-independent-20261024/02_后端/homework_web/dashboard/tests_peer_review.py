# -*- coding: utf-8 -*-
"""生生互评后端测试（0.15.0 L5 新增）。

覆盖：教师设配置 / 截止后分配（同组循环、未提交者无资格、幂等）/
我的互评（匿名、只见自己的）/ 提交互评（按量表分项折百分制、无量表
回退总分、重复提交拦）/ 放水标旗（提交时标、终审后到再读视图刷新）/
教师参考视图（真名 + 终审分 + 标旗）/ 权限（未登录 302、学生 403、
无令牌 401、教师令牌 403）。

学生姓名 / 学校一律用合成值（测试学生甲～庚、测试学校），不用真实
学生信息。提交名单读评审库临时库（TemporaryReviewDatabaseMixin），
不碰真实评审数据。
"""
import json

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import DeviceToken, Profile
from dashboard.models import (
    Assignment,
    PeerReviewAssignment,
    PeerReviewConfig,
    StudentGroup,
    TeacherFeedback,
)
from dashboard.peer_review import allocate_reviews
from .tests import TemporaryReviewDatabaseMixin, add_review

SCHOOL = "测试学校"
RUBRIC = {"items": [{"name": "准确性", "max_score": 40}, {"name": "完整性", "max_score": 20}]}
NAMES = ["测试学生甲", "测试学生乙", "测试学生丙", "测试学生丁", "测试学生戊", "测试学生己", "测试学生庚"]


def _auth(raw_token):
    return {"HTTP_AUTHORIZATION": "Bearer " + raw_token}


def _make_student(username, student_name, school=SCHOOL):
    user = get_user_model().objects.create_user(username, password="pw123456")
    user.profile.school_name = school
    user.profile.student_name = student_name
    user.profile.save(update_fields=("school_name", "student_name"))
    _token, raw = DeviceToken.issue(
        user=user, device_id="dev-" + username, auth_mode=DeviceToken.AuthMode.PASSWORD,
    )
    return user, raw


def _make_teacher(username):
    user = get_user_model().objects.create_user(username, password="pw123456")
    user.profile.role = Profile.Role.TEACHER
    user.profile.save(update_fields=("role",))
    _token, raw = DeviceToken.issue(
        user=user, device_id="dev-" + username, auth_mode=DeviceToken.AuthMode.PASSWORD,
    )
    return user, raw


def _make_assignment(teacher, title, *, deadline, rubric=None):
    return Assignment.objects.create(
        title=title,
        school_name=SCHOOL,
        created_by=teacher,
        status=Assignment.Status.PUBLISHED,
        deadline_at=deadline,
        rubric=rubric if rubric is not None else {},
    )


def _make_feedback(teacher, assignment, review_record_id, student_name, teacher_score):
    return TeacherFeedback.objects.create(
        review_record_id=review_record_id,
        submission_id="",
        student_id=student_name,
        assignment_key=assignment.assignment_id,
        school_name=SCHOOL,
        student_name=student_name,
        assignment_name=assignment.title,
        decision=TeacherFeedback.Decision.APPROVED,
        teacher_score=teacher_score,
        reviewer=teacher,
    )


class PeerReviewConfigTests(TestCase):
    def setUp(self):
        self.teacher, self.raw_teacher = _make_teacher("pr_teacher")
        self.student, self.raw_student = _make_student("pr_student", NAMES[0])
        self.assignment = _make_assignment(
            self.teacher, "互评作业一", deadline=timezone.now() - timedelta(days=1), rubric=RUBRIC,
        )
        self.url = reverse("api-teacher-peer-review-config")

    def _post(self, payload, login_user=None):
        if login_user is not None:
            self.client.force_login(login_user)
        return self.client.post(
            self.url, data=json.dumps(payload), content_type="application/json",
        )

    def test_teacher_can_create_config_with_defaults(self):
        response = self._post(
            {"assignment_id": self.assignment.assignment_id}, login_user=self.teacher,
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["enabled"])
        self.assertEqual(data["reviews_per_student"], 2)
        self.assertEqual(data["flag_threshold"], 30)
        self.assertEqual(PeerReviewConfig.objects.count(), 1)

    def test_config_update_reuses_same_row(self):
        self._post({"assignment_id": self.assignment.assignment_id}, login_user=self.teacher)
        response = self._post(
            {"assignment_id": self.assignment.assignment_id, "enabled": False,
             "reviews_per_student": 3, "flag_threshold": 25},
            login_user=self.teacher,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(PeerReviewConfig.objects.count(), 1)
        config = PeerReviewConfig.objects.get()
        self.assertFalse(config.enabled)
        self.assertEqual(config.reviews_per_student, 3)
        self.assertEqual(config.flag_threshold, 25)

    def test_config_invalid_reviews_per_student(self):
        for bad in (0, 11, "三"):
            response = self._post(
                {"assignment_id": self.assignment.assignment_id, "reviews_per_student": bad},
                login_user=self.teacher,
            )
            self.assertEqual(response.status_code, 400, bad)

    def test_config_invalid_threshold(self):
        for bad in (-1, 101, "高"):
            response = self._post(
                {"assignment_id": self.assignment.assignment_id, "flag_threshold": bad},
                login_user=self.teacher,
            )
            self.assertEqual(response.status_code, 400, bad)

    def test_config_unknown_assignment_404(self):
        response = self._post({"assignment_id": "A-不存在"}, login_user=self.teacher)
        self.assertEqual(response.status_code, 404)

    def test_config_anonymous_redirects(self):
        response = self._post({"assignment_id": self.assignment.assignment_id})
        self.assertEqual(response.status_code, 302)

    def test_config_student_forbidden(self):
        response = self._post(
            {"assignment_id": self.assignment.assignment_id}, login_user=self.student,
        )
        self.assertEqual(response.status_code, 403)


class PeerReviewReviewDbBase(TemporaryReviewDatabaseMixin, TestCase):
    """已提交名单场景：甲乙丙同组、丁戊同组、己未分组、庚未提交。

    每人评 2 份时：甲组 3 人互评 6 份、丁戊组 2 人互评 2 份、己 0 份，
    共 8 条分配。另有一份无量表作业（只甲乙提交），供总分回退测试。
    """

    def setUp(self):
        super().setUp()
        self.review_settings = self.settings(REVIEW_DATABASE_PATH=self.review_database_path)
        self.review_settings.enable()
        self.addCleanup(self.review_settings.disable)
        self.teacher, self.raw_teacher = _make_teacher("pr_db_teacher")
        self.users = {}
        self.raws = {}
        for index, name in enumerate(NAMES):
            user, raw = _make_student("pr_db_s%d" % index, name)
            self.users[name] = user
            self.raws[name] = raw
        group_a = StudentGroup.objects.create(name="甲组", school_name=SCHOOL, created_by=self.teacher)
        group_a.members.set([self.users[name].profile for name in NAMES[0:3]])
        group_b = StudentGroup.objects.create(name="乙组", school_name=SCHOOL, created_by=self.teacher)
        group_b.members.set([self.users[name].profile for name in NAMES[3:5]])
        past = timezone.now() - timedelta(days=1)
        self.assignment = _make_assignment(self.teacher, "互评作业一", deadline=past, rubric=RUBRIC)
        self.config = PeerReviewConfig.objects.create(assignment=self.assignment)
        for name in NAMES[0:6]:
            add_review(
                self.review_database_path, school_name=SCHOOL, student_name=name,
                assignment_key=self.assignment.assignment_id,
            )
        # 甲多一条旧提交：分配只认最新一条，不重复算人。
        add_review(
            self.review_database_path, school_name=SCHOOL, student_name=NAMES[0],
            assignment_key=self.assignment.assignment_id,
            summary="甲的旧提交", updated_at="2026-08-19T09:01:00+08:00",
        )
        self.plain_assignment = _make_assignment(self.teacher, "无量表作业", deadline=past)
        self.plain_config = PeerReviewConfig.objects.create(assignment=self.plain_assignment)
        for name in NAMES[0:2]:
            add_review(
                self.review_database_path, school_name=SCHOOL, student_name=name,
                assignment_key=self.plain_assignment.assignment_id,
            )
        self.allocate_url = reverse("api-teacher-peer-review-allocate")
        self.my_url = reverse("api-peer-review-my-reviews")

    def _allocate(self):
        return allocate_reviews(config=self.config, user=self.teacher)

    def _rows_for(self, name, config=None):
        return PeerReviewAssignment.objects.filter(
            config=config or self.config,
            reviewer_student_id=name, reviewer_school_name=SCHOOL,
        ).select_related("config")

    def _submit_url(self, row):
        return reverse("api-peer-review-submit", kwargs={"review_id": row.id})

    def _reference_url(self, assignment):
        return reverse(
            "api-teacher-peer-review-reference",
            kwargs={"assignment_id": assignment.assignment_id},
        )


class PeerReviewAllocateTests(PeerReviewReviewDbBase):
    def test_allocate_round_robin_within_group(self):
        self.client.force_login(self.teacher)
        response = self.client.post(
            self.allocate_url,
            data=json.dumps({"assignment_id": self.assignment.assignment_id}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data["already_allocated"])
        self.assertEqual(data["submitters"], 6)
        self.assertEqual(data["assignments_created"], 8)
        # 甲组：每人评另外两人，不评自己。
        for name in NAMES[0:3]:
            rows = self._rows_for(name)
            self.assertEqual(rows.count(), 2, name)
            targets = {row.target_student_id for row in rows}
            self.assertEqual(targets, set(NAMES[0:3]) - {name})
        # 丁戊组：每人只评对方 1 份。
        for name in NAMES[3:5]:
            rows = self._rows_for(name)
            self.assertEqual(rows.count(), 1, name)
            self.assertEqual(
                rows[0].target_student_id, NAMES[4] if name == NAMES[3] else NAMES[3],
            )
        # 未分组的己：池子只有 1 人，分到 0 份。
        self.assertEqual(self._rows_for(NAMES[5]).count(), 0)
        # 未提交的庚：既没分到份，也没被分给别人评。
        self.assertEqual(self._rows_for(NAMES[6]).count(), 0)
        self.assertFalse(
            PeerReviewAssignment.objects.filter(target_student_id=NAMES[6]).exists(),
        )

    def test_allocate_idempotent(self):
        first = self._allocate()
        self.assertFalse(first["already_allocated"])
        self.assertEqual(first["assignments_created"], 8)
        second = self._allocate()
        self.assertTrue(second["already_allocated"])
        self.assertEqual(second["assignments_created"], 0)
        self.assertEqual(PeerReviewAssignment.objects.count(), 8)

    def test_allocate_before_deadline_409(self):
        future = _make_assignment(
            self.teacher, "未截止作业",
            deadline=timezone.now() + timedelta(days=1), rubric=RUBRIC,
        )
        PeerReviewConfig.objects.create(assignment=future)
        self.client.force_login(self.teacher)
        response = self.client.post(
            self.allocate_url,
            data=json.dumps({"assignment_id": future.assignment_id}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"]["code"], "deadline_not_reached")

    def test_allocate_no_deadline_409(self):
        no_deadline = _make_assignment(self.teacher, "无截止作业", deadline=None, rubric=RUBRIC)
        PeerReviewConfig.objects.create(assignment=no_deadline)
        self.client.force_login(self.teacher)
        response = self.client.post(
            self.allocate_url,
            data=json.dumps({"assignment_id": no_deadline.assignment_id}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"]["code"], "missing_deadline")

    def test_allocate_not_configured_404(self):
        other = _make_assignment(
            self.teacher, "没配互评的作业",
            deadline=timezone.now() - timedelta(days=1), rubric=RUBRIC,
        )
        self.client.force_login(self.teacher)
        response = self.client.post(
            self.allocate_url,
            data=json.dumps({"assignment_id": other.assignment_id}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 404)

    def test_allocate_disabled_409(self):
        self.config.enabled = False
        self.config.save(update_fields=["enabled"])
        self.client.force_login(self.teacher)
        response = self.client.post(
            self.allocate_url,
            data=json.dumps({"assignment_id": self.assignment.assignment_id}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 409)

    def test_allocate_single_submitter_gets_nothing(self):
        solo = _make_assignment(
            self.teacher, "只有一人交的作业",
            deadline=timezone.now() - timedelta(days=1), rubric=RUBRIC,
        )
        PeerReviewConfig.objects.create(assignment=solo)
        add_review(
            self.review_database_path, school_name=SCHOOL, student_name=NAMES[0],
            assignment_key=solo.assignment_id,
        )
        self.client.force_login(self.teacher)
        response = self.client.post(
            self.allocate_url,
            data=json.dumps({"assignment_id": solo.assignment_id}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["assignments_created"], 0)

    def test_allocate_anonymous_and_student_blocked(self):
        response = self.client.post(
            self.allocate_url,
            data=json.dumps({"assignment_id": self.assignment.assignment_id}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 302)
        self.client.force_login(self.users[NAMES[0]])
        response = self.client.post(
            self.allocate_url,
            data=json.dumps({"assignment_id": self.assignment.assignment_id}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)


class PeerReviewMyReviewsTests(PeerReviewReviewDbBase):
    def setUp(self):
        super().setUp()
        self._allocate()

    def test_my_reviews_only_mine_and_anonymous(self):
        response = self.client.get(self.my_url, **_auth(self.raws[NAMES[0]]))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(len(data["reviews"]), 2)
        text = response.content.decode("utf-8")
        self.assertNotIn("target_student_id", text)
        for other in NAMES[1:3]:
            self.assertNotIn(other, text)
        review = data["reviews"][0]
        self.assertEqual(review["assignment_title"], "互评作业一")
        self.assertEqual(
            [item["name"] for item in review["rubric"]], ["准确性", "完整性"],
        )
        self.assertEqual(review["status"], "pending")

    def test_my_reviews_status_filter(self):
        row = self._rows_for(NAMES[0]).first()
        self.client.post(
            self._submit_url(row),
            data=json.dumps({
                "rubric_scores": [{"name": "准确性", "score": 32}, {"name": "完整性", "score": 18}],
                "comment": "写得清楚，个别步骤可再细一点。",
            }),
            content_type="application/json",
            **_auth(self.raws[NAMES[0]]),
        )
        response = self.client.get(
            self.my_url, data={"status": "submitted"}, **_auth(self.raws[NAMES[0]]),
        )
        self.assertEqual(len(response.json()["reviews"]), 1)
        response = self.client.get(
            self.my_url, data={"status": "pending"}, **_auth(self.raws[NAMES[0]]),
        )
        self.assertEqual(len(response.json()["reviews"]), 1)

    def test_my_reviews_no_token_401(self):
        response = self.client.get(self.my_url)
        self.assertEqual(response.status_code, 401)

    def test_my_reviews_teacher_token_403(self):
        response = self.client.get(self.my_url, **_auth(self.raw_teacher))
        self.assertEqual(response.status_code, 403)


class PeerReviewSubmitTests(PeerReviewReviewDbBase):
    def setUp(self):
        super().setUp()
        self._allocate()
        allocate_reviews(config=self.plain_config, user=self.teacher)

    def _submit(self, row, payload, raw):
        return self.client.post(
            self._submit_url(row),
            data=json.dumps(payload),
            content_type="application/json",
            **_auth(raw),
        )

    def test_submit_ok_rubric_percent(self):
        row = self._rows_for(NAMES[0]).first()
        response = self._submit(row, {
            "rubric_scores": [{"name": "准确性", "score": 32}, {"name": "完整性", "score": 18}],
            "comment": "写得清楚，个别步骤可再细一点。",
        }, self.raws[NAMES[0]])
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["status"], "submitted")
        self.assertAlmostEqual(data["peer_score_percent"], 83.33, places=2)
        self.assertEqual(
            data["rubric_scores"],
            [{"name": "准确性", "score": 32.0, "max_score": 40.0},
             {"name": "完整性", "score": 18.0, "max_score": 20.0}],
        )
        row.refresh_from_db()
        self.assertEqual(row.peer_score_percent, 83.33)
        self.assertIsNotNone(row.submitted_at)

    def test_submit_twice_409(self):
        row = self._rows_for(NAMES[0]).first()
        payload = {
            "rubric_scores": [{"name": "准确性", "score": 30}, {"name": "完整性", "score": 15}],
            "comment": "第一次评语。",
        }
        self.assertEqual(self._submit(row, payload, self.raws[NAMES[0]]).status_code, 200)
        response = self._submit(row, payload, self.raws[NAMES[0]])
        self.assertEqual(response.status_code, 409)

    def test_submit_other_students_row_404(self):
        row = self._rows_for(NAMES[1]).first()
        response = self._submit(row, {
            "rubric_scores": [{"name": "准确性", "score": 30}, {"name": "完整性", "score": 15}],
            "comment": "想评别人的。",
        }, self.raws[NAMES[0]])
        self.assertEqual(response.status_code, 404)

    def test_submit_invalid_rubric(self):
        row = self._rows_for(NAMES[0]).first()
        cases = [
            {"rubric_scores": [{"name": "准确性", "score": 30}], "comment": "缺项。"},
            {"rubric_scores": [{"name": "准确性", "score": 41}, {"name": "完整性", "score": 15}], "comment": "超满分。"},
            {"rubric_scores": [{"name": "准确性", "score": 30}, {"name": "不存在的项", "score": 15}], "comment": "多项。"},
            {"rubric_scores": "不是列表", "comment": "类型错。"},
        ]
        for payload in cases:
            response = self._submit(row, payload, self.raws[NAMES[0]])
            self.assertEqual(response.status_code, 400, payload)
        self.assertEqual(self._rows_for(NAMES[0]).filter(status="submitted").count(), 0)

    def test_submit_empty_and_too_long_comment(self):
        row = self._rows_for(NAMES[0]).first()
        payload = {
            "rubric_scores": [{"name": "准确性", "score": 30}, {"name": "完整性", "score": 15}],
            "comment": "",
        }
        self.assertEqual(self._submit(row, payload, self.raws[NAMES[0]]).status_code, 400)
        payload["comment"] = "评" * 2001
        self.assertEqual(self._submit(row, payload, self.raws[NAMES[0]]).status_code, 400)

    def test_submit_no_rubric_falls_back_to_total_score(self):
        row = PeerReviewAssignment.objects.filter(
            config=self.plain_config, reviewer_student_id=NAMES[0],
        ).first()
        self.assertIsNotNone(row)
        response = self._submit(row, {"score": 88, "comment": "无量表，直接打总分。"}, self.raws[NAMES[0]])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["peer_score_percent"], 88.0)
        row.refresh_from_db()
        self.assertEqual(row.rubric_scores, [])

    def test_submit_no_rubric_without_score_400(self):
        row = PeerReviewAssignment.objects.filter(
            config=self.plain_config, reviewer_student_id=NAMES[1],
        ).first()
        response = self._submit(
            row, {"comment": "没给分。"}, self.raws[NAMES[1]],
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "missing_score")

    def test_submit_no_token_401(self):
        row = self._rows_for(NAMES[0]).first()
        response = self.client.post(
            self._submit_url(row),
            data=json.dumps({
                "rubric_scores": [{"name": "准确性", "score": 30}, {"name": "完整性", "score": 15}],
                "comment": "没带令牌。",
            }),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)


class PeerReviewFlagTests(PeerReviewReviewDbBase):
    def setUp(self):
        super().setUp()
        self._allocate()

    def _submit_first_row(self, name, accuracy=32, completeness=18):
        row = self._rows_for(name).first()
        response = self.client.post(
            self._submit_url(row),
            data=json.dumps({
                "rubric_scores": [{"name": "准确性", "score": accuracy},
                                  {"name": "完整性", "score": completeness}],
                "comment": "按量表打分。",
            }),
            content_type="application/json",
            **_auth(self.raws[name]),
        )
        self.assertEqual(response.status_code, 200)
        row.refresh_from_db()
        return row

    def test_submit_flags_when_teacher_score_far(self):
        row = self._rows_for(NAMES[0]).first()
        _make_feedback(
            self.teacher, self.assignment, row.target_review_record_id,
            row.target_student_id, teacher_score=40,
        )
        row = self._submit_first_row(NAMES[0])
        self.assertTrue(row.flagged)
        self.assertIn("43.33", row.flag_reason)

    def test_submit_no_flag_when_teacher_score_close(self):
        row = self._rows_for(NAMES[0]).first()
        _make_feedback(
            self.teacher, self.assignment, row.target_review_record_id,
            row.target_student_id, teacher_score=80,
        )
        row = self._submit_first_row(NAMES[0])
        self.assertFalse(row.flagged)
        self.assertEqual(row.flag_reason, "")

    def test_reference_refreshes_flag_after_late_feedback(self):
        row = self._submit_first_row(NAMES[0])
        self.assertFalse(row.flagged)
        _make_feedback(
            self.teacher, self.assignment, row.target_review_record_id,
            row.target_student_id, teacher_score=40,
        )
        self.client.force_login(self.teacher)
        response = self.client.get(self._reference_url(self.assignment))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["flagged_reviews"], 1)
        row.refresh_from_db()
        self.assertTrue(row.flagged)
        self.assertIn("43.33", row.flag_reason)

    def test_reference_shows_real_names_and_teacher_score(self):
        row = self._submit_first_row(NAMES[0])
        _make_feedback(
            self.teacher, self.assignment, row.target_review_record_id,
            row.target_student_id, teacher_score=80,
        )
        self.client.force_login(self.teacher)
        response = self.client.get(self._reference_url(self.assignment))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["total_submitters"], 6)
        self.assertEqual(data["reviewed_submitters"], 1)
        self.assertEqual(data["flagged_reviews"], 0)
        target = next(
            item for item in data["submissions"]
            if item["review_record_id"] == row.target_review_record_id
        )
        self.assertEqual(target["student_id"], row.target_student_id)
        self.assertEqual(target["teacher_score"], 80)
        peer = target["peer_reviews"][0]
        self.assertEqual(peer["reviewer_student_id"], NAMES[0])
        self.assertAlmostEqual(peer["peer_score_percent"], 83.33, places=2)
        self.assertIn("准确性 32/40", peer["rubric_summary"])

    def test_reference_forbidden_and_unknown(self):
        self.client.force_login(self.users[NAMES[0]])
        response = self.client.get(self._reference_url(self.assignment))
        self.assertEqual(response.status_code, 403)
        self.client.logout()
        response = self.client.get(self._reference_url(self.assignment))
        self.assertEqual(response.status_code, 302)
        self.client.force_login(self.teacher)
        response = self.client.get(
            reverse("api-teacher-peer-review-reference", kwargs={"assignment_id": "A-不存在"}),
        )
        self.assertEqual(response.status_code, 404)
