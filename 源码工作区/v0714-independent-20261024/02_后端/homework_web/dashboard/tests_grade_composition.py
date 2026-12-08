# -*- coding: utf-8 -*-
"""成绩构成公示后端测试（0.15.0 L6 新增）。

覆盖：权重校验（三项和为 100、每项 0~100、非整数拒掉）+ 教师写接口
（新建 / 更新留痕 / 400 与 404 / 学生 403 / 匿名 302）+ 学生端读接口
（权重未配置只给单项分不给总分、配好后加权总分、三项缺失时总分
为 None 及原因、隔离、认领范围）。

学生姓名 / 学校一律用合成值（测试学生甲 / 乙、测试学校），不用真实
学生信息。谱系 manifest 与评审库、云档案快照都在临时目录里现写，
不碰真实数据；分数口径与线上一致：
- 视频完成分 = 谱系 recognized / target（基线 1 集 + 云端看完 1 集 +
  回执 1 集 = 3/4 = 75.0）；
- 作业提交分 = 评审库最新记录逐日平均（day-1 80 分、day-2 90 分，
  day-1 旧行 40 分按最新口径丢弃 = 85.0）；
- 教师终审分 = TeacherFeedback.teacher_score 均值（70 与 90 = 80.0）；
- 权重 50/30/20 时总分 = 75*0.5 + 85*0.3 + 80*0.2 = 79.0。
"""
import hashlib
import json
import sqlite3
import tempfile
from contextlib import closing
from datetime import timedelta
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import DeviceToken, Profile
from dashboard.grade_composition import (
    WeightValidationError,
    upsert_grade_weight,
    validate_weights,
)
from dashboard.models import (
    Assignment,
    ClaimRecord,
    GradeWeight,
    LibraryItem,
    MarkdownLibraryItem,
    TeacherFeedback,
)
from .tests import TemporaryReviewDatabaseMixin

SCHOOL = "测试学校"
STUDENT_A = "测试学生甲"
STUDENT_B = "测试学生乙"
COURSE = "cpp-qt-124"
COURSE_TITLE = "C++Qt 逐集作业"
ASSIGNMENT_KEY = "ASG-L6-001"

EPISODES = [
    "https://www.bilibili.com/video/BV1AAAAAAA1?p=1",
    "https://www.bilibili.com/video/BV1AAAAAAA2?p=1",
    "https://www.bilibili.com/video/BV1AAAAAAA3?p=1",
    "https://www.bilibili.com/video/BV1AAAAAAA4?p=1",
]


def _video_id(url):
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]


def _manifest(student_name=STUDENT_A, school=SCHOOL):
    episodes = []
    for index, url in enumerate(EPISODES):
        key = url.split("/video/")[1].split("?")[0] + ":P1"
        entry = {"key": key, "url": url}
        if index == 0:
            entry["baseline_source"] = "report"
        episodes.append(entry)
    return {
        "schema": 1,
        "students": [
            {
                "lineage_id": "L6-TEST-001",
                "student_id": student_name,
                "name": student_name,
                "school": school,
                "target_count": 4,
                "episodes": episodes,
            }
        ],
    }


def _snapshot_json():
    """云档案快照：第 2 集已看完（合格观看比），其余集无观看记录。"""
    return json.dumps({
        "progress": {
            "courses": {
                "cpp-qt": {
                    "markdown_path": "C++Qt 逐集作业.md",
                    "items": {
                        "v2": {
                            "id": _video_id(EPISODES[1]),
                            "url": EPISODES[1],
                            "completed": True,
                            "watch_summary": {
                                "effective_watch_ratio": 0.9,
                                "max_position_ratio": 0.95,
                            },
                        }
                    },
                }
            }
        }
    }, ensure_ascii=False)


def create_l6_review_database(path: Path) -> None:
    """评审临时库：review_results（含 extra_json）+ 云档案快照表。"""
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(
            """
            CREATE TABLE review_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                school_name TEXT NOT NULL,
                student_name TEXT NOT NULL,
                assignment_name TEXT NOT NULL,
                assignment_key TEXT NOT NULL,
                learning_day_key TEXT NOT NULL,
                learning_day_label TEXT NOT NULL,
                checked_at TEXT NOT NULL,
                score REAL NOT NULL,
                max_score REAL NOT NULL,
                status TEXT NOT NULL,
                summary TEXT,
                issues_json TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                extra_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL DEFAULT ''
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE student_cloud_profiles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                school_name TEXT NOT NULL,
                student_name TEXT NOT NULL,
                snapshot_json TEXT NOT NULL
            )
            """
        )
        conn.commit()


def add_l6_review(path: Path, *, day_key, day_label, score, max_score=100,
                  updated_at, extra_json=None, assignment_key=ASSIGNMENT_KEY):
    with closing(sqlite3.connect(path)) as conn:
        cursor = conn.execute(
            """
            INSERT INTO review_results (
                school_name, student_name, assignment_name, assignment_key,
                learning_day_key, learning_day_label, checked_at, score,
                max_score, status, summary, issues_json, updated_at,
                extra_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                SCHOOL, STUDENT_A, COURSE_TITLE, assignment_key,
                day_key, day_label, updated_at, score,
                max_score, "passed", "自查通过。", "[]", updated_at,
                json.dumps(extra_json or {}, ensure_ascii=False), updated_at,
            ),
        )
        conn.commit()
        return int(cursor.lastrowid)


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


class GradeTestBase(TemporaryReviewDatabaseMixin, TestCase):
    def setUp(self):
        super().setUp()
        # 评审库：不用 tests.py 的 create_review_database（那张表没有
        # extra_json 与云档案表），本轮自己建一张带齐列的临时库。
        self.review_database_path.unlink(missing_ok=True)
        create_l6_review_database(self.review_database_path)
        self.review_settings = self.settings(REVIEW_DATABASE_PATH=self.review_database_path)
        self.review_settings.enable()
        self.addCleanup(self.review_settings.disable)
        # 谱系 manifest：写临时文件，路径用 settings 覆盖。
        self.manifest_path = Path(self.temporary_directory.name) / "personal_episode_lineage.json"
        self.manifest_path.write_text(
            json.dumps(_manifest(), ensure_ascii=False), encoding="utf-8",
        )
        self.manifest_settings = self.settings(
            PERSONAL_LINEAGE_MANIFEST_PATH=self.manifest_path,
        )
        self.manifest_settings.enable()
        self.addCleanup(self.manifest_settings.disable)
        # 云档案快照：第 2 集已看完。
        with closing(sqlite3.connect(self.review_database_path)) as conn:
            conn.execute(
                "INSERT INTO student_cloud_profiles "
                "(school_name, student_name, snapshot_json) VALUES (?, ?, ?)",
                (SCHOOL, STUDENT_A, _snapshot_json()),
            )
            conn.commit()
        # 评审行：第 3 集回执（day-1，80 分）+ day-1 旧行（40 分，应被
        # 最新口径丢弃）+ day-2（90 分）。
        add_l6_review(
            self.review_database_path, day_key="day-1", day_label="第 1 天",
            score=80, updated_at="2026-08-20T09:01:00+08:00",
            extra_json={"answer_window_evidence": [
                {"video_url": EPISODES[2], "video_id": _video_id(EPISODES[2])},
            ]},
        )
        add_l6_review(
            self.review_database_path, day_key="day-1", day_label="第 1 天",
            score=40, updated_at="2026-08-19T09:01:00+08:00",
        )
        add_l6_review(
            self.review_database_path, day_key="day-2", day_label="第 2 天",
            score=90, updated_at="2026-08-21T09:01:00+08:00",
        )
        self.teacher = _make_teacher("grade_teacher")
        self.student_a, self.raw_a = _make_student("grade_student_a", STUDENT_A)
        self.student_b, self.raw_b = _make_student("grade_student_b", STUDENT_B)
        self.md_item = MarkdownLibraryItem.objects.create(
            title=COURSE_TITLE,
            source_filename="cpp-qt.md",
            source_sha256="c" * 64,
            source_markdown="# C++Qt 逐集作业\n",
            validation={"ok": True},
            status=MarkdownLibraryItem.Status.APPROVED,
            created_by=self.teacher,
        )
        self.item = LibraryItem.objects.create(
            library_item_id="LIB-20261206-L6-001",
            source_md=self.md_item,
            title=COURSE_TITLE,
            course_key=COURSE,
            episode_count=124,
            estimated_hours=20.5,
            difficulty="B",
            default_days=14,
            status=LibraryItem.Status.LISTED,
            published_by=self.teacher,
            published_at=timezone.now(),
        )
        self.assignment = Assignment.objects.create(
            assignment_id=ASSIGNMENT_KEY,
            title=COURSE_TITLE,
            school_name=SCHOOL,
            created_by=self.teacher,
            status=Assignment.Status.PUBLISHED,
            deadline_at=timezone.now() + timedelta(days=14),
        )
        now = timezone.now()
        self.claim = ClaimRecord.objects.create(
            claim_id="CLM-20261206-L6-001",
            student_id=STUDENT_A,
            school_name=SCHOOL,
            library_item=self.item,
            assignment=self.assignment,
            status=ClaimRecord.Status.ACTIVE,
            start_at=now,
            deadline_at=now + timedelta(days=14),
        )
        self._feedback(70)
        self._feedback(90)
        self.weights_url = reverse("api-grade-weights")
        self.composition_url = reverse("api-student-grade-composition")

    def _feedback(self, teacher_score):
        return TeacherFeedback.objects.create(
            review_record_id=1000 + TeacherFeedback.objects.count(),
            student_id=STUDENT_A,
            assignment_key=ASSIGNMENT_KEY,
            school_name=SCHOOL,
            student_name=STUDENT_A,
            assignment_name=COURSE_TITLE,
            decision=TeacherFeedback.Decision.APPROVED,
            teacher_score=teacher_score,
            reviewer=self.teacher,
        )

    def _make_item(self, course_key, library_item_id, sha_char):
        md_item = MarkdownLibraryItem.objects.create(
            title="另一门课",
            source_filename="other.md",
            source_sha256=sha_char * 64,
            source_markdown="# 另一门课\n",
            validation={"ok": True},
            status=MarkdownLibraryItem.Status.APPROVED,
            created_by=self.teacher,
        )
        return LibraryItem.objects.create(
            library_item_id=library_item_id,
            source_md=md_item,
            title="另一门课",
            course_key=course_key,
            episode_count=10,
            default_days=14,
            status=LibraryItem.Status.LISTED,
            published_by=self.teacher,
            published_at=timezone.now(),
        )

    def _set_weights(self, video=50, submission=30, teacher=20, course_key=COURSE):
        self.client.force_login(self.teacher)
        response = self.client.post(
            self.weights_url,
            data=json.dumps({
                "course_key": course_key,
                "video_weight": video,
                "submission_weight": submission,
                "teacher_weight": teacher,
            }),
            content_type="application/json",
        )
        self.client.logout()
        return response

    def _composition(self, raw=None, **params):
        return self.client.get(
            self.composition_url, data=params, **_auth(raw or self.raw_a),
        )


class WeightValidationTests(TestCase):
    def test_valid_weights_pass(self):
        self.assertEqual(validate_weights(50, 30, 20), (50, 30, 20))
        self.assertEqual(validate_weights(100, 0, 0), (100, 0, 0))
        self.assertEqual(validate_weights("50", "30", "20"), (50, 30, 20))

    def test_sum_not_100_rejected(self):
        for bad in ((50, 30, 19), (50, 30, 21), (0, 0, 0), (34, 33, 32)):
            with self.subTest(bad=bad):
                with self.assertRaises(WeightValidationError):
                    validate_weights(*bad)

    def test_out_of_range_rejected(self):
        for bad in ((-1, 51, 50), (101, 0, -1), (50, 150, -100)):
            with self.subTest(bad=bad):
                with self.assertRaises(WeightValidationError):
                    validate_weights(*bad)

    def test_non_integer_rejected(self):
        for bad in ((50.5, 30, 19.5), ("一半", 30, 20), (None, 50, 50),
                    (True, 50, 50), ([50], 30, 20)):
            with self.subTest(bad=bad):
                with self.assertRaises(WeightValidationError):
                    validate_weights(*bad)

    def test_model_save_rejects_bad_weights(self):
        item = LibraryItem.objects.create(
            library_item_id="LIB-VAL-001",
            source_md=MarkdownLibraryItem.objects.create(
                title="校验课", source_filename="v.md", source_sha256="d" * 64,
                source_markdown="# 校验课\n", validation={"ok": True},
                status=MarkdownLibraryItem.Status.APPROVED,
                created_by=get_user_model().objects.create_user("val_teacher", password="pw"),
            ),
            title="校验课", course_key="validate-001", episode_count=4,
            default_days=14, status=LibraryItem.Status.LISTED,
        )
        with self.assertRaises(ValidationError):
            GradeWeight.objects.create(
                library_item=item, video_weight=50, submission_weight=30,
                teacher_weight=19,
            )
        self.assertFalse(GradeWeight.objects.filter(library_item=item).exists())


class WeightWriteTests(GradeTestBase):
    def test_create_ok_history_one_create_entry(self):
        response = self._set_weights()
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["created"])
        weights = data["weights"]
        self.assertEqual(weights["course_key"], COURSE)
        self.assertEqual(
            (weights["video_weight"], weights["submission_weight"], weights["teacher_weight"]),
            (50, 30, 20),
        )
        self.assertEqual(weights["updated_by"], "grade_teacher")
        row = GradeWeight.objects.get(library_item=self.item)
        self.assertEqual(len(row.change_history), 1)
        self.assertEqual(row.change_history[0]["action"], "create")
        self.assertEqual(row.change_history[0]["video_weight"], 50)

    def test_update_replaces_and_appends_history(self):
        self._set_weights()
        response = self._set_weights(video=40, submission=40, teacher=20)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["created"])
        row = GradeWeight.objects.get(library_item=self.item)
        self.assertEqual(
            (row.video_weight, row.submission_weight, row.teacher_weight),
            (40, 40, 20),
        )
        self.assertEqual(len(row.change_history), 2)
        self.assertEqual(row.change_history[1]["action"], "update")
        self.assertEqual(row.change_history[0]["video_weight"], 50)
        self.assertEqual(GradeWeight.objects.filter(library_item=self.item).count(), 1)

    def test_upsert_service_rejects_bad_sum(self):
        with self.assertRaises(WeightValidationError):
            upsert_grade_weight(
                library_item=self.item, video_weight=50,
                submission_weight=30, teacher_weight=19, updated_by=self.teacher,
            )
        self.assertFalse(GradeWeight.objects.filter(library_item=self.item).exists())

    def test_post_sum_not_100_400_no_row(self):
        self.client.force_login(self.teacher)
        response = self.client.post(
            self.weights_url,
            data=json.dumps({
                "course_key": COURSE, "video_weight": 50,
                "submission_weight": 30, "teacher_weight": 19,
            }),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "invalid_weights")
        self.assertIn("100", response.json()["error"]["message"])
        self.assertFalse(GradeWeight.objects.filter(library_item=self.item).exists())

    def test_post_bad_values_400(self):
        self.client.force_login(self.teacher)
        for payload in (
            {"course_key": COURSE, "video_weight": -5, "submission_weight": 60, "teacher_weight": 45},
            {"course_key": COURSE, "video_weight": 50.5, "submission_weight": 30, "teacher_weight": 19.5},
            {"course_key": COURSE, "video_weight": 50, "submission_weight": 30},
            {"course_key": COURSE, "submission_weight": 30, "teacher_weight": 70},
        ):
            with self.subTest(payload=payload):
                response = self.client.post(
                    self.weights_url, data=json.dumps(payload),
                    content_type="application/json",
                )
                self.assertEqual(response.status_code, 400)
        self.assertFalse(GradeWeight.objects.filter(library_item=self.item).exists())

    def test_post_unknown_course_404(self):
        self.client.force_login(self.teacher)
        response = self.client.post(
            self.weights_url,
            data=json.dumps({
                "course_key": "no-such-course", "video_weight": 50,
                "submission_weight": 30, "teacher_weight": 20,
            }),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "course_not_found")

    def test_post_missing_course_key_400(self):
        self.client.force_login(self.teacher)
        response = self.client.post(
            self.weights_url,
            data=json.dumps({
                "video_weight": 50, "submission_weight": 30, "teacher_weight": 20,
            }),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_post_student_forbidden(self):
        self.client.force_login(self.student_a)
        response = self.client.post(
            self.weights_url,
            data=json.dumps({
                "course_key": COURSE, "video_weight": 50,
                "submission_weight": 30, "teacher_weight": 20,
            }),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(GradeWeight.objects.filter(library_item=self.item).exists())

    def test_post_anonymous_redirects_to_login(self):
        response = self.client.post(
            self.weights_url,
            data=json.dumps({
                "course_key": COURSE, "video_weight": 50,
                "submission_weight": 30, "teacher_weight": 20,
            }),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 302)

    def test_get_list_and_single(self):
        self._set_weights()
        other = self._make_item("other-10", "LIB-20261206-L6-002", "e")
        upsert_grade_weight(
            library_item=other, video_weight=60, submission_weight=20,
            teacher_weight=20, updated_by=self.teacher,
        )
        self.client.force_login(self.teacher)
        data = self.client.get(self.weights_url).json()
        self.assertEqual(
            [w["course_key"] for w in data["weights"]], [COURSE, "other-10"],
        )
        data = self.client.get(self.weights_url, {"course_key": COURSE}).json()
        self.assertEqual(len(data["weights"]), 1)
        self.assertEqual(data["weights"][0]["video_weight"], 50)
        data = self.client.get(self.weights_url, {"course_key": "no-such"}).json()
        self.assertEqual(data["weights"], [])

    def test_get_student_forbidden(self):
        self.client.force_login(self.student_a)
        self.assertEqual(self.client.get(self.weights_url).status_code, 403)


class StudentGradeCompositionTests(GradeTestBase):
    def test_no_weights_only_components_no_total(self):
        """权重未配置：三项单项分照常给，总分不返回（None + 原因）。"""
        response = self._composition()
        self.assertEqual(response.status_code, 200)
        course = response.json()["courses"][0]
        self.assertEqual(course["course_key"], COURSE)
        self.assertFalse(course["weights_configured"])
        self.assertIsNone(course["weights"])
        self.assertEqual(course["components"]["video"]["score"], 75.0)
        self.assertEqual(course["components"]["video"]["recognized_count"], 3)
        self.assertEqual(course["components"]["video"]["target_count"], 4)
        self.assertEqual(course["components"]["video"]["lineage_id"], "L6-TEST-001")
        self.assertEqual(course["components"]["submission"]["score"], 85.0)
        self.assertEqual(course["components"]["submission"]["record_count"], 2)
        self.assertEqual(course["components"]["teacher"]["score"], 80.0)
        self.assertEqual(course["components"]["teacher"]["feedback_count"], 2)
        self.assertIsNone(course["total_score"])
        self.assertEqual(course["total_unavailable_reason"], "weights_not_configured")

    def test_with_weights_total_weighted(self):
        """权重 50/30/20：总分 = 75*0.5 + 85*0.3 + 80*0.2 = 79.0。"""
        self._set_weights()
        course = self._composition().json()["courses"][0]
        self.assertTrue(course["weights_configured"])
        self.assertEqual(
            (course["weights"]["video_weight"], course["weights"]["submission_weight"],
             course["weights"]["teacher_weight"]),
            (50, 30, 20),
        )
        self.assertEqual(course["total_score"], 79.0)
        self.assertIsNone(course["total_unavailable_reason"])

    def test_filter_by_course_key(self):
        response = self._composition(course_key=COURSE)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["courses"]), 1)

    def test_filter_unclaimed_course_404(self):
        self._make_item("other-10", "LIB-20261206-L6-002", "e")
        response = self._composition(course_key="other-10")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "course_not_claimed")

    def test_no_token_401(self):
        self.assertEqual(self.client.get(self.composition_url).status_code, 401)

    def test_other_student_sees_only_theirs(self):
        """乙没有认领：列表为空；按甲的课查 → 404，不泄露甲的成绩。"""
        data = self._composition(raw=self.raw_b).json()
        self.assertEqual(data["courses"], [])
        response = self._composition(raw=self.raw_b, course_key=COURSE)
        self.assertEqual(response.status_code, 404)

    def test_missing_teacher_feedback_total_none(self):
        TeacherFeedback.objects.all().delete()
        self._set_weights()
        course = self._composition().json()["courses"][0]
        self.assertIsNone(course["components"]["teacher"])
        self.assertIsNone(course["total_score"])
        self.assertEqual(course["total_unavailable_reason"], "component_missing:teacher")
        self.assertEqual(course["components"]["video"]["score"], 75.0)
        self.assertEqual(course["components"]["submission"]["score"], 85.0)

    def test_missing_submission_total_none(self):
        with closing(sqlite3.connect(self.review_database_path)) as conn:
            conn.execute("DELETE FROM review_results")
            conn.commit()
        self._set_weights()
        course = self._composition().json()["courses"][0]
        self.assertIsNone(course["components"]["submission"])
        self.assertIsNone(course["total_score"])
        self.assertIn("submission", course["total_unavailable_reason"])
        # 回执删了，第 3 集不再计入 recognized：基线 1 + 看完 1 = 2/4。
        self.assertEqual(course["components"]["video"]["score"], 50.0)

    def test_lineage_unavailable_video_none(self):
        missing = Path(self.temporary_directory.name) / "no-such-manifest.json"
        with self.settings(PERSONAL_LINEAGE_MANIFEST_PATH=missing):
            self._set_weights()
            course = self._composition().json()["courses"][0]
        self.assertIsNone(course["components"]["video"])
        self.assertIsNone(course["total_score"])
        self.assertIn("video", course["total_unavailable_reason"])
        self.assertEqual(course["components"]["submission"]["score"], 85.0)
        self.assertEqual(course["components"]["teacher"]["score"], 80.0)

    def test_withdrawn_claim_excluded(self):
        other = self._make_item("other-10", "LIB-20261206-L6-002", "e")
        now = timezone.now()
        ClaimRecord.objects.create(
            claim_id="CLM-20261206-L6-002",
            student_id=STUDENT_A,
            school_name=SCHOOL,
            library_item=other,
            assignment=None,
            status=ClaimRecord.Status.WITHDRAWN,
            start_at=now,
            deadline_at=now + timedelta(days=14),
        )
        data = self._composition().json()
        self.assertEqual([c["course_key"] for c in data["courses"]], [COURSE])

    def test_second_course_without_weights_no_total(self):
        other = self._make_item("other-10", "LIB-20261206-L6-002", "e")
        other_assignment = Assignment.objects.create(
            assignment_id="ASG-L6-002",
            title="另一门课",
            school_name=SCHOOL,
            created_by=self.teacher,
            status=Assignment.Status.PUBLISHED,
            deadline_at=timezone.now() + timedelta(days=14),
        )
        now = timezone.now()
        ClaimRecord.objects.create(
            claim_id="CLM-20261206-L6-003",
            student_id=STUDENT_A,
            school_name=SCHOOL,
            library_item=other,
            assignment=other_assignment,
            status=ClaimRecord.Status.ACTIVE,
            start_at=now,
            deadline_at=now + timedelta(days=14),
        )
        self._set_weights()
        data = self._composition().json()
        by_key = {c["course_key"]: c for c in data["courses"]}
        self.assertEqual(by_key[COURSE]["total_score"], 79.0)
        # 另一门课没配权重：只给单项分，不给总分。
        self.assertFalse(by_key["other-10"]["weights_configured"])
        self.assertIsNone(by_key["other-10"]["total_score"])
        self.assertEqual(
            by_key["other-10"]["total_unavailable_reason"], "weights_not_configured",
        )
