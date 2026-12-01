# -*- coding: utf-8 -*-
"""SC-35-2 性能测试：200 名学生 × 20 份作业，教师仪表盘 ≤ 2 秒。

计时口径（主控 2026-12-01 已定）：服务端 ``teacher_api_analytics`` JSON
耗时为主断言，页面加载只作参考；合成数据固定种子（20261201）可复现。
超时时测试输出各段耗时分解（看板聚合 / 报表聚合 / 整接口），以便定位。
全部造数据，无真实学生信息。
"""
from __future__ import annotations

import random
import sqlite3
import tempfile
import time
from contextlib import closing
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard import analytics, reports
from dashboard.models import Assignment
from dashboard.tests import create_review_database

SCHOOL = "示例学校"
STUDENT_COUNT = 200
ASSIGNMENT_COUNT = 20
LIMIT_SECONDS = 2.0


class TeacherAnalyticsPerfTests(TestCase):
    """200 学生 × 20 作业合成集：4000 条最新评审记录。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.review_db = Path(self.tmp.name) / "review_results.sqlite3"
        create_review_database(self.review_db)
        override = self.settings(REVIEW_DATABASE_PATH=self.review_db)
        override.enable()
        self.addCleanup(override.disable)

        user_model = get_user_model()
        teacher = user_model.objects.create_user("sc35p_teacher", password="ExamplePass2026!")
        teacher.profile.role = Profile.Role.TEACHER
        teacher.profile.school_name = SCHOOL
        teacher.profile.student_name = "教师甲"
        teacher.profile.save()
        self.teacher = teacher
        for index in range(1, STUDENT_COUNT + 1):
            user = user_model.objects.create_user(
                f"sc35p_s{index:03d}", password="ExamplePass2026!")
            profile = user.profile
            profile.role = Profile.Role.STUDENT
            profile.school_name = SCHOOL
            profile.student_name = f"学生{index:03d}"
            profile.save()
        for index in range(1, ASSIGNMENT_COUNT + 1):
            Assignment.objects.create(
                title=f"作业{index:02d}", school_name=SCHOOL, assignment_id=f"key-{index:02d}",
                status=Assignment.Status.PUBLISHED, created_by=self.teacher,
            )
        rng = random.Random(20261201)
        rows = []
        for student in range(1, STUDENT_COUNT + 1):
            for assignment in range(1, ASSIGNMENT_COUNT + 1):
                rows.append((
                    SCHOOL, f"学生{student:03d}", f"作业{assignment:02d}", f"key-{assignment:02d}",
                    "day01", "第 1 天", "2026-11-30T10:00:00+08:00",
                    rng.randint(50, 100), 100, "passed", "", "[]",
                    "2026-11-30T10:00:00+08:00",
                ))
        with closing(sqlite3.connect(self.review_db)) as conn:
            conn.executemany(
                """
                INSERT INTO review_results
                (school_name, student_name, assignment_name, assignment_key, learning_day_key,
                 learning_day_label, checked_at, score, max_score, status, summary, issues_json,
                 updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            conn.commit()
        self.assertEqual(len(rows), STUDENT_COUNT * ASSIGNMENT_COUNT)

    def test_200x20_teacher_api_analytics_under_2s(self):
        """200×20 下 teacher_api_analytics JSON 耗时 ≤ 2 秒（主断言）。"""
        self.client.force_login(self.teacher)
        url = reverse("teacher-api-analytics")
        warmup = self.client.get(url)
        self.assertEqual(warmup.status_code, 200)
        start = time.perf_counter()
        response = self.client.get(url)
        elapsed = time.perf_counter() - start
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        summary = payload["data"]["summary"]
        self.assertEqual(summary["target_count"], STUDENT_COUNT)
        self.assertEqual(summary["submitted_count"], STUDENT_COUNT)
        self.assertEqual(summary["completion_rate"], 100.0)
        self.assertEqual(len(payload["data"]["students"]), STUDENT_COUNT)
        self.assertEqual(len(payload["data"]["risks"]), 5)
        print(
            f"\n[SC-35-2] teacher_api_analytics 200x20: {elapsed:.3f}s "
            f"(limit {LIMIT_SECONDS:.1f}s, warmup excluded)"
        )
        self.assertLess(
            elapsed, LIMIT_SECONDS,
            f"teacher_api_analytics 200x20 耗时 {elapsed:.3f}s，超过 {LIMIT_SECONDS:.1f}s 上限",
        )

    def test_200x20_stage_breakdown(self):
        """各段耗时分解（只作定位参考，不另设断言，只报数）。"""
        start = time.perf_counter()
        board = analytics.build_analytics()
        board_seconds = time.perf_counter() - start
        start = time.perf_counter()
        reports.build_reports()
        reports_seconds = time.perf_counter() - start
        print(
            f"\n[SC-35-2] breakdown 200x20: build_analytics={board_seconds:.3f}s "
            f"build_reports={reports_seconds:.3f}s"
        )
        self.assertEqual(board["summary"]["target_count"], STUDENT_COUNT)
