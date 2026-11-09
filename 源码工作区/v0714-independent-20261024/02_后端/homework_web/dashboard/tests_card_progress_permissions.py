# -*- coding: utf-8 -*-
"""逐卡进度的权限矩阵（2026-11-04，测试小组 T1）。

三个入口（页面 / JSON / CSV）必须给出同一套可见范围：
- 教师只能看自己学校的档案；
- 指定别校 school_name 直接 403，不能靠改参数越权；
- 学生角色一律进不来（302 或 403）。
"""

import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard.tests import create_review_database

ASSIGNMENT = "光学作业_20261104.md"
SCHOOL_A = "示例学校A"
SCHOOL_B = "示例学校B"


def _snapshot(cards):
    course = {
        "markdown_path": f"C:/courses/{ASSIGNMENT}",
        "updated_at": "2026-11-04 12:00:00",
        "items": {card["id"]: card for card in cards},
    }
    return {"progress": {"courses": {"course-key": course}}}


def _card(number: int) -> dict:
    return {
        "id": f"video-{number:04d}",
        "video_number": number,
        "title": f"第 {number} 张卡",
        "day_key": "day01",
        "day_label": "第 1 天",
        "active": True,
        "completed": False,
        "homework_status": "not_started",
    }


class CardProgressPermissionTest(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.review_db = Path(self.tmp.name) / "review.sqlite3"
        create_review_database(self.review_db)
        with closing(sqlite3.connect(self.review_db)) as conn:
            conn.execute("ALTER TABLE review_results ADD COLUMN extra_json TEXT NOT NULL DEFAULT '{}'")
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
        overrides = self.settings(REVIEW_DATABASE_PATH=self.review_db)
        overrides.enable()
        self.addCleanup(overrides.disable)

        user_model = get_user_model()
        self.teacher_a = user_model.objects.create_user("perm_teacher_a", password="ExamplePass2026!")
        self.teacher_a.profile.role = Profile.Role.TEACHER
        self.teacher_a.profile.school_name = SCHOOL_A
        self.teacher_a.profile.save()

        self.student = user_model.objects.create_user("perm_student", password="ExamplePass2026!")
        self.student.profile.role = Profile.Role.STUDENT
        self.student.profile.school_name = SCHOOL_A
        self.student.profile.student_name = "张三"
        self.student.profile.save()

        self._write_profile("a-key", "张三", SCHOOL_A)
        self._write_profile("b-key", "李四", SCHOOL_B)

    def _write_profile(self, key: str, name: str, school: str) -> None:
        cards = [_card(1), _card(2)]
        with closing(sqlite3.connect(self.review_db)) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO student_cloud_profiles "
                "(identity_key, student_name, school_name, recovery_code_hash, snapshot_json, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (key, name, school, "hash", json.dumps(_snapshot(cards), ensure_ascii=False),
                 "2026-11-04 10:00:00", "2026-11-04 12:00:00"),
            )
            conn.commit()

    def _urls(self):
        return (
            reverse("teacher-card-progress"),
            reverse("teacher-api-card-progress"),
            reverse("teacher-card-progress-csv"),
        )

    def test_teacher_only_sees_own_school(self):
        self.client.force_login(self.teacher_a)
        payload = self.client.get(
            reverse("teacher-api-card-progress"),
            {"assignment_name": ASSIGNMENT},
        ).json()

        schools = {item["school_name"] for item in payload["students"]}
        assert schools == {SCHOOL_A}, f"越权看到了别校数据：{schools}"

    def test_requesting_other_school_is_forbidden_on_every_entry(self):
        self.client.force_login(self.teacher_a)
        for url in self._urls():
            response = self.client.get(url, {"school_name": SCHOOL_B, "assignment_name": ASSIGNMENT})
            assert response.status_code == 403, f"{url} 没有拦住跨校查询：{response.status_code}"

    def test_student_role_is_rejected_on_every_entry(self):
        self.client.force_login(self.student)
        for url in self._urls():
            response = self.client.get(url)
            assert response.status_code in (302, 403), f"{url} 居然允许学生访问：{response.status_code}"

    def test_anonymous_is_rejected_on_every_entry(self):
        for url in self._urls():
            response = self.client.get(url)
            assert response.status_code in (302, 403), f"{url} 允许匿名访问"

    def test_csv_scope_matches_json_scope(self):
        self.client.force_login(self.teacher_a)
        payload = self.client.get(
            reverse("teacher-api-card-progress"), {"assignment_name": ASSIGNMENT}
        ).json()
        csv_response = self.client.get(
            reverse("teacher-card-progress-csv"), {"assignment_name": ASSIGNMENT}
        )

        body = csv_response.content.decode("utf-8-sig")
        assert "张三" in body
        assert "李四" not in body, "CSV 泄露了别校学生"
        assert len(payload["students"]) == 1

    def test_overlong_parameters_are_rejected(self):
        """超长参数不能直接落到 SQL 与模板里，统一按非法请求处理。"""
        self.client.force_login(self.teacher_a)
        cases = (
            {"school_name": "A" * 200},
            {"assignment_name": "B" * 300},
            {"student_name": "C" * 80},
        )
        for params in cases:
            for url in (reverse("teacher-api-card-progress"), reverse("teacher-card-progress-csv")):
                response = self.client.get(url, params)
                assert response.status_code == 400, f"{url} 未拒绝超长参数 {list(params)[0]}"

    def test_unknown_assignment_returns_empty_not_error(self):
        """查一个不存在的任务名：空结果，而不是 500 或别人的数据。"""
        self.client.force_login(self.teacher_a)
        response = self.client.get(
            reverse("teacher-api-card-progress"),
            {"school_name": SCHOOL_A, "assignment_name": "不存在的任务.md"},
        )
        assert response.status_code == 200
        assert response.json()["students"] == []
