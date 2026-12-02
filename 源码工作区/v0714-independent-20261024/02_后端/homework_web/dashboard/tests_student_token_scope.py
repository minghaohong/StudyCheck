# -*- coding: utf-8 -*-
"""SC-35-3 学生令牌仪表盘隔离测试。

新端点 ``GET /api/student/learning-dashboard``（路由见
``plans/REQ-SC35-ROUTE.md``，红级 ``dashboard/urls.py`` 由主控落盘）。
测试用临时 urlconf 验同一路由形态：本模块即 urlconf，只挂这一个端点。

- A 令牌取 A 数据 200，且只含 A 的行；
- A 令牌取 B 数据 403；
- 撤销后 A 令牌 401；无令牌 401；伪造令牌 401；
- 教师令牌 403；不存在的作业 404；
- 正确率一律 None；剩余有谱系时给数、无谱系时 None。
全部造数据，无真实学生信息。
"""
from __future__ import annotations

import json
import sqlite3
import tempfile
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import path

from accounts.models import DeviceToken, Profile
from dashboard.learning_dashboard_views import student_learning_dashboard
from dashboard.models import Assignment
from dashboard.tests import add_review, create_review_database

# 临时 urlconf：只挂新端点，验与 REQ-SC35-ROUTE 同一路由形态。
urlpatterns = [
    path("api/student/learning-dashboard", student_learning_dashboard,
         name="student-learning-dashboard"),
]

SCHOOL = "示例学校"


def _stamp(days_ago: int) -> str:
    moment = date.today() - timedelta(days=days_ago)
    return moment.isoformat() + "T10:00:00+08:00"


@override_settings(ROOT_URLCONF="dashboard.tests_student_token_scope")
class StudentTokenScopeTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.review_db = Path(self.tmp.name) / "review_results.sqlite3"
        create_review_database(self.review_db)
        with closing(sqlite3.connect(self.review_db)) as conn:
            conn.execute("ALTER TABLE review_results ADD COLUMN extra_json TEXT NOT NULL DEFAULT '{}'")
            conn.execute("ALTER TABLE review_results ADD COLUMN created_at TEXT NOT NULL DEFAULT ''")
            conn.execute(
                """
                CREATE TABLE student_cloud_profiles (
                    identity_key TEXT PRIMARY KEY,
                    student_name TEXT NOT NULL,
                    school_name TEXT NOT NULL,
                    recovery_code_hash TEXT NOT NULL,
                    snapshot_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.commit()
        override = self.settings(REVIEW_DATABASE_PATH=self.review_db)
        override.enable()
        self.addCleanup(override.disable)

        user_model = get_user_model()
        self.teacher = user_model.objects.create_user("sc35t_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.school_name = SCHOOL
        self.teacher.profile.student_name = "教师甲"
        self.teacher.profile.save()

        self.user_a = user_model.objects.create_user("sc35t_a", password="ExamplePass2026!")
        self.user_a.profile.role = Profile.Role.STUDENT
        self.user_a.profile.school_name = SCHOOL
        self.user_a.profile.student_name = "张三"
        self.user_a.profile.save()
        self.user_b = user_model.objects.create_user("sc35t_b", password="ExamplePass2026!")
        self.user_b.profile.role = Profile.Role.STUDENT
        self.user_b.profile.school_name = SCHOOL
        self.user_b.profile.student_name = "李四"
        self.user_b.profile.save()

        self.token_a, self.raw_a = DeviceToken.issue(
            user=self.user_a, device_id="dev-a", auth_mode=DeviceToken.AuthMode.PASSWORD)
        self.token_b, self.raw_b = DeviceToken.issue(
            user=self.user_b, device_id="dev-b", auth_mode=DeviceToken.AuthMode.PASSWORD)
        _token_t, self.raw_teacher = DeviceToken.issue(
            user=self.teacher, device_id="dev-t", auth_mode=DeviceToken.AuthMode.PASSWORD)

        for key, title in (("key-A", "作业A"), ("key-B", "作业B")):
            Assignment.objects.create(
                title=title, school_name=SCHOOL, assignment_id=key,
                status=Assignment.Status.PUBLISHED, created_by=self.teacher,
            )
        # 张三：作业 A 两次 55 / 50（连续低分）；李四：作业 A 90 分、作业 B 80 分。
        add_review(self.review_db, student_name="张三", assignment_name="作业A",
                   assignment_key="key-A", learning_day_key="day01", learning_day_label="第 1 天",
                   checked_at=_stamp(2), updated_at=_stamp(2), score=55, max_score=100)
        add_review(self.review_db, student_name="张三", assignment_name="作业A",
                   assignment_key="key-A", learning_day_key="day02", learning_day_label="第 2 天",
                   checked_at=_stamp(1), updated_at=_stamp(1), score=50, max_score=100)
        add_review(self.review_db, student_name="李四", assignment_name="作业A",
                   assignment_key="key-A", learning_day_key="day01", learning_day_label="第 1 天",
                   checked_at=_stamp(1), updated_at=_stamp(1), score=90, max_score=100)
        add_review(self.review_db, student_name="李四", assignment_name="作业B",
                   assignment_key="key-B", learning_day_key="day01", learning_day_label="第 1 天",
                   checked_at=_stamp(1), updated_at=_stamp(1), score=80, max_score=100)

        self.url = "/api/student/learning-dashboard"

    def _get(self, raw=None, **params):
        extra = {}
        if raw is not None:
            extra["HTTP_AUTHORIZATION"] = f"Bearer {raw}"
        return self.client.get(self.url, params, **extra)

    def test_a_token_gets_only_a_data(self):
        """A 令牌取 A 数据 200，只含 A 的行：2 条记录、完成率 50.0%、有低分风险。"""
        payload = self._get(self.raw_a).json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["student"], {"school": SCHOOL, "name": "张三"})
        self.assertEqual(payload["summary"]["submitted_count"], 2)
        self.assertEqual(payload["summary"]["target_assignment_count"], 2)
        self.assertEqual(payload["summary"]["completed_assignment_count"], 1)
        self.assertEqual(payload["summary"]["completion_rate"], 50.0)
        self.assertIsNone(payload["summary"]["accuracy_rate"])
        self.assertIsNone(payload["summary"]["remaining_video_count"])
        self.assertNotIn("李四", json.dumps(payload, ensure_ascii=False))
        self.assertEqual(len(payload["records"]), 2)
        self.assertTrue(all(record["assignment_key"] == "key-A" for record in payload["records"]))
        self.assertEqual(
            [(risk["code"], risk["detail"]) for risk in payload["risks"]],
            [("low_streak", "最近两次自查分 55.0 / 50.0，均低于 60")],
        )

    def test_b_token_gets_only_b_data(self):
        """B 令牌取 B 数据 200：2 条记录、完成率 100.0%、无风险。"""
        payload = self._get(self.raw_b).json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["student"], {"school": SCHOOL, "name": "李四"})
        self.assertEqual(payload["summary"]["submitted_count"], 2)
        self.assertEqual(payload["summary"]["completion_rate"], 100.0)
        self.assertEqual(payload["risks"], [])
        self.assertNotIn("张三", json.dumps(payload, ensure_ascii=False))

    def test_a_token_requesting_b_data_is_403(self):
        """SC-35-3：A 令牌请求 B 的数据返回 403（姓名与学校参数都测）。"""
        response = self._get(self.raw_a, student_name="李四")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["error"], "forbidden")
        response = self._get(self.raw_a, school_name=SCHOOL, student_name="李四")
        self.assertEqual(response.status_code, 403)
        # 请求自己的名字仍是 200，不误伤。
        self.assertEqual(self._get(self.raw_a, student_name="张三").status_code, 200)

    def test_revoked_token_is_401(self):
        """撤销后 A 令牌 401。"""
        self.token_a.revoke()
        response = self._get(self.raw_a)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"], "invalid_token")

    def test_missing_token_is_401(self):
        """无令牌 401；空 Bearer 401。"""
        self.assertEqual(self._get().status_code, 401)
        self.assertEqual(self._get().json()["error"], "missing_token")
        response = self.client.get(self.url, HTTP_AUTHORIZATION="Bearer ")
        self.assertEqual(response.status_code, 401)

    def test_forged_token_is_401(self):
        """伪造令牌 401。"""
        response = self._get("forged-token-not-in-db")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"], "invalid_token")

    def test_teacher_token_is_403(self):
        """教师令牌不是学生身份，403。"""
        response = self._get(self.raw_teacher)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["error"], "not_a_student")

    def test_assignment_scope(self):
        """指定作业时只返回该作业：A 取 key-A 完成率 100%，取 key-B 0%，未知作业 404。"""
        payload = self._get(self.raw_a, assignment="key-A").json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["summary"]["completion_rate"], 100.0)
        self.assertEqual(len(payload["records"]), 2)
        payload = self._get(self.raw_a, assignment="key-B").json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["summary"]["completion_rate"], 0.0)
        self.assertEqual(payload["records"], [])
        response = self._get(self.raw_a, assignment="key-UNKNOWN")
        self.assertEqual(response.status_code, 404)

    def test_remaining_with_lineage(self):
        """有谱系时剩余给数：20 集里看完 12 集、作答 2 集 → 剩余 6 集。"""
        episodes = [
            {"key": f"BV1TEST0001:P{number}",
             "url": f"https://www.bilibili.com/video/BV1TEST0001/?p={number}"}
            for number in range(1, 21)
        ]
        manifest = {"schema": 1, "students": [{
            "lineage_id": "L1", "student_id": "S1", "name": "张三", "school": SCHOOL,
            "group": "计算机学习小组", "candidate_status": "", "issues": [],
            "target_count": 20, "episodes": episodes,
        }]}
        manifest_path = Path(self.tmp.name) / "personal_episode_lineage.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        items = {}
        for number in range(1, 21):
            item = {
                "id": f"video-{number:04d}",
                "url": f"https://www.bilibili.com/video/BV1TEST0001/?p={number}",
                "video_number": number,
            }
            if number <= 12:
                item["completed"] = True
                item["watch_summary"] = {"effective_watch_ratio": 1.0, "max_position_ratio": 1.0}
            elif number <= 14:
                item["homework_status"] = "completed"
            items[f"video-{number:04d}"] = item
        snapshot = {"progress": {"courses": {"course-key": {"items": items}}}}
        with closing(sqlite3.connect(self.review_db)) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO student_cloud_profiles "
                "(identity_key, student_name, school_name, recovery_code_hash, snapshot_json, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (f"{SCHOOL}-张三", "张三", SCHOOL, "hash", json.dumps(snapshot, ensure_ascii=False),
                 _stamp(1), _stamp(1)),
            )
            conn.commit()
        with self.settings(PERSONAL_LINEAGE_MANIFEST_PATH=manifest_path):
            payload = self._get(self.raw_a).json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["summary"]["remaining_video_count"], 6)
