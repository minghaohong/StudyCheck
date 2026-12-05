# -*- coding: utf-8 -*-
"""只读按时率洞察端点（M4 SC-04a）。

验证七条口径在新端点上的落地：
1. 端点存在且不被 ``api/assignments/<assignment_id>/`` 影子路由吞掉；
2. 字段齐全：episodes[].key（BV:Pn）、effective_watch_ratio、
   max_position_ratio、received_at（checked_at → updated_at → created_at）；
3. 空分母返回「未设置」而不是 0%（无带键视频、无截止时间两种）；
4. 同名不同校返回 needs_manual_match，不合并；
5. 同一作业名对应多份课程档案时返回 needs_manual_match；
6. 作业关联精确匹配，改名/写法不一致就对不上；
7. 停用账号排除；学生角色拒绝。
"""

import hashlib
import json
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime, timezone as dt_timezone
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard.models import Assignment
from dashboard.tests import create_review_database

ASSIGNMENT = "Codex课程完整实施手册_V11_第1周_自由安排_20261025.md"
TITLE_NO_SUFFIX = "Codex课程完整实施手册_V11_第1周_自由安排_20261025"
SCHOOL = "示例学校"
OTHER_SCHOOL = "另一学校"
STUDENT = "张三"
BV_URL = "https://www.bilibili.com/video/BV1sqNb6TEss/?p={number}"
DEADLINE = datetime(2026, 11, 10, 23, 59, tzinfo=dt_timezone.utc)


def _card(number, *, ratio=0.0, duration=600.0):
    effective = round(duration * ratio, 2)
    return {
        "id": f"video-{number:04d}",
        "url": BV_URL.format(number=number),
        "video_number": number,
        "index": number,
        "title": f"第 {number} 张卡",
        "day_key": "day01",
        "day_label": "第 1 天",
        "active": True,
        "completed": ratio >= 1.0,
        "homework_status": "not_started",
        "watch_summary": {
            "duration_seconds": duration,
            "effective_watch_seconds": effective,
            "effective_watch_ratio": ratio,
            "max_position_seconds": effective,
            "max_position_ratio": ratio,
            "last_event_at": "",
        },
    }


def _evidence(*numbers):
    return [
        {
            "video_id": hashlib.sha1(BV_URL.format(number=number).encode("utf-8")).hexdigest()[:10],
            "video_url": BV_URL.format(number=number),
        }
        for number in numbers
    ]


class AssignmentInsightsTest(TestCase):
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
        overrides = self.settings(REVIEW_DATABASE_PATH=self.review_db)
        overrides.enable()
        self.addCleanup(overrides.disable)

        user_model = get_user_model()
        self.teacher = user_model.objects.create_user("insights_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.school_name = SCHOOL
        self.teacher.profile.save()

        self.url = reverse("api-assignments-insights")

    def _write_snapshot(self, cards, student=STUDENT, school=SCHOOL, assignment=ASSIGNMENT, extra_courses=None):
        course = {
            "markdown_path": str(Path(self.tmp.name) / assignment),
            "updated_at": "2026-11-04 12:00:00",
            "items": {card["id"]: card for card in cards},
        }
        courses = {"course-key": course}
        if extra_courses:
            courses.update(extra_courses)
        snapshot = {"progress": {"courses": courses}}
        with closing(sqlite3.connect(self.review_db)) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO student_cloud_profiles "
                "(identity_key, student_name, school_name, recovery_code_hash, snapshot_json, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (f"{school}-{student}", student, school, "hash", json.dumps(snapshot, ensure_ascii=False),
                 "2026-11-04 10:00:00", "2026-11-04 12:00:00"),
            )
            conn.commit()

    def _write_review(self, student=STUDENT, school=SCHOOL, assignment=ASSIGNMENT,
                      checked_at="2026-11-04 12:00:00", updated_at="2026-11-04 12:00:00",
                      created_at="", evidence=None):
        extra = {"answer_window_evidence": _evidence(*evidence)} if evidence else {}
        with closing(sqlite3.connect(self.review_db)) as conn:
            conn.execute(
                """
                INSERT INTO review_results
                (school_name, student_name, assignment_name, assignment_key, learning_day_key,
                 learning_day_label, checked_at, score, max_score, status, summary, issues_json,
                 updated_at, extra_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (school, student, assignment, "key-1", "day01", "第 1 天", checked_at,
                 90, 100, "passed", "", "[]", updated_at, json.dumps(extra, ensure_ascii=False), created_at),
            )
            conn.commit()

    def _create_assignment(self, title=TITLE_NO_SUFFIX, school=SCHOOL, deadline=DEADLINE):
        return Assignment.objects.create(
            title=title, school_name=school, deadline_at=deadline,
            status=Assignment.Status.PUBLISHED, created_by=self.teacher,
        )

    def _get(self, **params):
        self.client.force_login(self.teacher)
        query = {"school_name": SCHOOL, "assignment_title": ASSIGNMENT}
        query.update(params)
        return self.client.get(self.url, query)

    def test_returns_episodes_with_keys_ratios_and_received_at(self):
        """字段齐全：key 是 BV:Pn，比例与回执时间都在，截止前收到的算按时。"""
        cards = [_card(1, ratio=1.0), _card(2, ratio=1.0), _card(3, ratio=0.0)]
        self._write_snapshot(cards)
        self._write_review(evidence=[1, 2])
        self._create_assignment()

        payload = self._get().json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["metric"], "on_time_insights")
        student = payload["students"][0]
        self.assertEqual(student["student_name"], STUDENT)
        self.assertEqual(student["school_name"], SCHOOL)
        self.assertEqual(student["assignment_title"], ASSIGNMENT)
        self.assertEqual(student["received_at"], "2026-11-04 12:00:00")
        self.assertEqual(student["total_episodes"], 3)
        self.assertEqual(student["on_time_count"], 2)
        self.assertEqual(student["on_time_rate"], 0.6667)
        by_key = {episode["key"]: episode for episode in student["episodes"]}
        self.assertEqual(by_key["BV1SQNB6TESS:P1"]["effective_watch_ratio"], 1.0)
        self.assertEqual(by_key["BV1SQNB6TESS:P1"]["max_position_ratio"], 1.0)
        self.assertEqual(by_key["BV1SQNB6TESS:P1"]["received_at"], "2026-11-04 12:00:00")
        self.assertTrue(by_key["BV1SQNB6TESS:P1"]["on_time"])
        self.assertTrue(by_key["BV1SQNB6TESS:P2"]["on_time"])
        self.assertFalse(by_key["BV1SQNB6TESS:P3"]["on_time"])
        self.assertIsNone(by_key["BV1SQNB6TESS:P3"]["received_at"])

    def test_received_at_falls_back_to_updated_at_then_created_at(self):
        """received_at 回退链：checked_at 为空取 updated_at，再空取 created_at。"""
        self._write_snapshot([_card(1)], student="李四")
        self._write_review(student="李四", checked_at="", updated_at="2026-11-05 10:00:00")
        self._write_snapshot([_card(1)], student="王五")
        self._write_review(student="王五", checked_at="", updated_at="", created_at="2026-11-06 10:00:00")
        self._create_assignment()

        payload = self._get().json()
        by_name = {student["student_name"]: student for student in payload["students"]}
        self.assertEqual(by_name["李四"]["received_at"], "2026-11-05 10:00:00")
        self.assertEqual(by_name["王五"]["received_at"], "2026-11-06 10:00:00")

    def test_empty_denominator_returns_unset_not_zero(self):
        """课程里一张带 BV 键的视频都没有：分母为空，按时率是「未设置」不是 0。"""
        card = _card(1)
        del card["url"]
        self._write_snapshot([card])
        self._create_assignment()

        student = self._get().json()["students"][0]
        self.assertEqual(student["total_episodes"], 0)
        self.assertEqual(student["unkeyed_items"], 1)
        self.assertEqual(student["on_time_rate"], "未设置")

    def test_no_deadline_returns_unset(self):
        """作业没有截止时间：无法判定按时，按时率是「未设置」，每集 on_time 为空。"""
        self._write_snapshot([_card(1, ratio=1.0)])
        self._write_review(evidence=[1])

        student = self._get().json()["students"][0]
        self.assertIsNone(student["effective_deadline"])
        self.assertEqual(student["on_time_rate"], "未设置")
        self.assertIsNone(student["episodes"][0]["on_time"])

    def test_same_student_name_across_schools_needs_manual_match(self):
        """同名不同校：只给姓名没给学校时撞车，返回 needs_manual_match，不合并。"""
        self._write_snapshot([_card(1)], school=SCHOOL)
        self._write_snapshot([_card(1)], school=OTHER_SCHOOL)
        self._create_assignment()

        payload = self._get(school_name="", student_name=STUDENT).json()
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"], "needs_manual_match")
        self.assertEqual(payload["reason"], "student_name_in_multiple_schools")
        self.assertEqual(payload["candidates"], [OTHER_SCHOOL, SCHOOL])
        self.assertNotIn("students", payload)

    def test_same_assignment_title_two_courses_needs_manual_match(self):
        """同一作业名对应两份课程档案：该学生标 needs_manual_match，不合并。"""
        other_course = {
            "markdown_path": str(Path(self.tmp.name) / "other" / ASSIGNMENT),
            "updated_at": "2026-11-04 12:00:00",
            "items": {"video-0001": _card(1)},
        }
        self._write_snapshot([_card(1)], extra_courses={"course-key-2": other_course})
        self._create_assignment()

        student = self._get().json()["students"][0]
        self.assertEqual(student["episodes"], [])
        self.assertIsNotNone(student["needs_manual_match"])
        self.assertEqual(
            student["needs_manual_match"]["reason"], "assignment_title_matches_multiple_courses"
        )
        self.assertEqual(len(student["needs_manual_match"]["candidates"]), 2)

    def test_assignment_match_is_exact_no_compatibility(self):
        """精确匹配：去掉 .md 后缀的标题对不上，不做兼容。"""
        self._write_snapshot([_card(1)])
        self._create_assignment()

        payload = self._get(assignment_title=TITLE_NO_SUFFIX).json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["students"], [])

    def test_inactive_account_excluded(self):
        """停用账号（is_active=False）排除，不出现在学生列表里。"""
        user_model = get_user_model()
        inactive = user_model.objects.create_user("inactive_stu", password="ExamplePass2026!", is_active=False)
        inactive.profile.role = Profile.Role.STUDENT
        inactive.profile.school_name = SCHOOL
        inactive.profile.student_name = "停用学生"
        inactive.profile.save()
        self._write_snapshot([_card(1)], student="停用学生")
        self._write_snapshot([_card(1)], student=STUDENT)
        self._create_assignment()

        names = [student["student_name"] for student in self._get().json()["students"]]
        self.assertEqual(names, [STUDENT])

    def test_student_role_forbidden(self):
        user_model = get_user_model()
        student = user_model.objects.create_user("insights_student", password="ExamplePass2026!")
        student.profile.role = Profile.Role.STUDENT
        student.profile.school_name = SCHOOL
        student.profile.student_name = STUDENT
        student.profile.save()

        self.client.force_login(student)
        response = self.client.get(self.url, {"school_name": SCHOOL, "assignment_title": ASSIGNMENT})
        self.assertIn(response.status_code, (302, 403))

    def test_missing_assignment_title_is_400(self):
        self.client.force_login(self.teacher)
        response = self.client.get(self.url, {"school_name": SCHOOL})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "missing_assignment_title")

    def test_unauthenticated_request_is_rejected_before_data_access(self):
        """会话门禁（冯版 401 用例思想的 Django 落点）：未登录调洞察端点 →
        在数据层之前被拒绝。即使数据源不存在也不返回 503，只返回登录重定向，
        且响应里不含任何学生数据——匿名请求碰不到 review store。"""
        missing = Path(self.tmp.name) / "no-such-review.sqlite3"
        with self.settings(REVIEW_DATABASE_PATH=missing):
            response = self.client.get(self.url, {"school_name": SCHOOL, "assignment_title": ASSIGNMENT})
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response.get("Location", ""))
        self.assertNotIn(STUDENT.encode(), response.content)
        self.assertNotIn(b"students", response.content)

    def _write_grant(self, student=STUDENT, school=SCHOOL,
                     start="2026-11-11 00:00:00", expires="2026-11-15 00:00:00",
                     status="approved", state="active", request_id="req-1"):
        """往 review 库写一条 grant 窗口（epoch 秒，与生产 schema 一致）。"""
        with closing(sqlite3.connect(self.review_db)) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS answer_window_requests ("
                "request_id TEXT, student_name TEXT, school_name TEXT, "
                "status TEXT, grant_state TEXT, "
                "grant_started_at REAL, grant_expires_at REAL)"
            )
            start_ts = datetime.fromisoformat(start).replace(tzinfo=dt_timezone.utc).timestamp()
            expires_ts = datetime.fromisoformat(expires).replace(tzinfo=dt_timezone.utc).timestamp()
            conn.execute(
                "INSERT INTO answer_window_requests VALUES (?,?,?,?,?,?,?)",
                (request_id, student, school, status, state, start_ts, expires_ts),
            )
            conn.commit()

    def test_grant_window_inside_counts_on_time(self):
        """窗口内提交算按时：回执在截止时间之后、批准窗口之内，grant 生效。"""
        self._write_snapshot([_card(1, ratio=1.0)])
        self._write_review(evidence=[1], checked_at="2026-11-12 12:00:00")
        self._write_grant()
        self._create_assignment()

        student = self._get().json()["students"][0]
        self.assertEqual(student["effective_deadline"], "2026-11-10T23:59:00Z")
        self.assertEqual(student["on_time_count"], 1)
        self.assertEqual(student["on_time_rate"], 1.0)
        episode = student["episodes"][0]
        self.assertTrue(episode["on_time"])
        self.assertTrue(episode["grant_applied"])
        self.assertEqual(student["on_time_note"], "其中 1 集经批准延期窗口计入按时")

    def test_grant_window_expired_does_not_count(self):
        """窗口外提交不算按时：回执在窗口到期之后，grant 不生效。"""
        self._write_snapshot([_card(1, ratio=1.0)])
        self._write_review(evidence=[1], checked_at="2026-11-16 12:00:00")
        self._write_grant()
        self._create_assignment()

        student = self._get().json()["students"][0]
        episode = student["episodes"][0]
        self.assertFalse(episode["on_time"])
        self.assertFalse(episode["grant_applied"])
        self.assertEqual(student["on_time_count"], 0)
        self.assertEqual(student["on_time_rate"], 0.0)

    def test_grant_pending_does_not_count(self):
        """未批准的 grant 不生效：status=pending 的窗口不算延期。"""
        self._write_snapshot([_card(1, ratio=1.0)])
        self._write_review(evidence=[1], checked_at="2026-11-12 12:00:00")
        self._write_grant(status="pending")
        self._create_assignment()

        student = self._get().json()["students"][0]
        self.assertFalse(student["episodes"][0]["on_time"])
        self.assertFalse(student["episodes"][0]["grant_applied"])

    def test_receipt_before_grant_start_does_not_count(self):
        """回执在窗口开始之前不算按时：窗口只覆盖窗口内的提交时刻。"""
        self._write_snapshot([_card(1, ratio=1.0)])
        self._write_review(evidence=[1], checked_at="2026-11-12 12:00:00")
        self._write_grant(start="2026-11-13 00:00:00")
        self._create_assignment()

        student = self._get().json()["students"][0]
        self.assertFalse(student["episodes"][0]["on_time"])
        self.assertFalse(student["episodes"][0]["grant_applied"])

    def test_grant_covering_receipt_before_deadline_is_not_flagged(self):
        """回执本来就在截止时间之前：grant 没改变判定结果，不标 grant_applied。"""
        self._write_snapshot([_card(1, ratio=1.0)])
        self._write_review(evidence=[1], checked_at="2026-11-04 12:00:00")
        self._write_grant(start="2026-11-01 00:00:00")
        self._create_assignment()

        student = self._get().json()["students"][0]
        self.assertTrue(student["episodes"][0]["on_time"])
        self.assertFalse(student["episodes"][0]["grant_applied"])
        self.assertEqual(student["on_time_note"], "")

    def test_grant_mixed_episodes(self):
        """两集混合：一集窗口内算按时、一集窗口外不算，按集分别判定。"""
        self._write_snapshot([_card(1, ratio=1.0), _card(2, ratio=1.0)])
        self._write_review(evidence=[1], checked_at="2026-11-12 12:00:00")
        self._write_review(evidence=[2], checked_at="2026-11-16 12:00:00")
        self._write_grant()
        self._create_assignment()

        student = self._get().json()["students"][0]
        by_key = {episode["key"]: episode for episode in student["episodes"]}
        self.assertTrue(by_key["BV1SQNB6TESS:P1"]["on_time"])
        self.assertTrue(by_key["BV1SQNB6TESS:P1"]["grant_applied"])
        self.assertFalse(by_key["BV1SQNB6TESS:P2"]["on_time"])
        self.assertFalse(by_key["BV1SQNB6TESS:P2"]["grant_applied"])
        self.assertEqual(student["on_time_count"], 1)
        self.assertEqual(student["on_time_rate"], 0.5)
        self.assertEqual(student["on_time_note"], "其中 1 集经批准延期窗口计入按时")

    def test_review_store_unavailable_returns_503_without_fake_numbers(self):
        """远端 503 透传（冯版用例思想）：数据源不可用 → 503 + 可操作错误，
        不编假数：ok 为 False、无 students、无按时率数字。"""
        missing = Path(self.tmp.name) / "no-such-review.sqlite3"
        with self.settings(REVIEW_DATABASE_PATH=missing):
            self.client.force_login(self.teacher)
            response = self.client.get(self.url, {"school_name": SCHOOL, "assignment_title": ASSIGNMENT})
        self.assertEqual(response.status_code, 503)
        payload = response.json()
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"], "review_store_unavailable")
        self.assertNotIn("students", payload)
        self.assertNotIn("on_time_rate", json.dumps(payload, ensure_ascii=False))
