# -*- coding: utf-8 -*-
"""教师后台学生搜索 + 详情（学生管理同一入口，2026-12-14）。

覆盖：四源并集（账号/谱系/云档案/评审）、无账号学生可搜（吴彤彤型）、
排除名单与测试身份显示打标且分母不动、姓名/账号/谱系编号/学校别名/
分组名可搜、详情心跳计时（总时长+按作业+近14天）、校准/实测分开、
提交成绩汇总、学生角色 403、顶部搜索回车直达标记。
"""
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard import selectors, student_search
from dashboard.models import StudentGroup, TeacherFeedback
from dashboard.tests import TemporaryReviewDatabaseMixin, add_review


class StudentSearchTests(TemporaryReviewDatabaseMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.tmpdir = Path(self.review_database_path).parent
        # 谱系清单：吴彤彤不在谱系（与生产一致），另放一名谱系学生。
        manifest = {
            "schema": 1,
            "students": [{
                "student_id": "26-XH-004",
                "name": "陈钰莹",
                "school": "广州新华学院",
                "group": "计算机学习小组",
                "lineage_id": "26-XH-004:abcdef123456",
                "target_count": 10,
                "baseline_count": 3,
                "candidate_status": "ready",
                "basis": "sheet_calibration",
                "issues": [],
                "episodes": [
                    {"key": f"BV{i:010d}:P1", "url": f"https://www.bilibili.com/video/BV{i:010d}",
                     "baseline_source": "student_report" if i < 2 else ""}
                    for i in range(10)
                ],
                "sheet_baseline_credit": {"count": 3},
            }],
        }
        manifest_path = self.tmpdir / "personal_episode_lineage.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        override = self.settings(
            REVIEW_DATABASE_PATH=self.review_database_path,
            SUBMISSION_FILES_DIR=self.submission_files_dir,
            PERSONAL_LINEAGE_MANIFEST_PATH=str(manifest_path),
        )
        override.enable()
        self.addCleanup(override.disable)

        self.teacher = get_user_model().objects.create_user(
            "search_teacher", password="Search-pass-090!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.school_name = "广州新华学院"
        self.teacher.profile.save(update_fields=("role", "school_name"))

        # 账号学生（普通）+ 分组
        self.normal = get_user_model().objects.create_user(
            "chenyuying", password="Search-pass-090!")
        self.normal.profile.role = Profile.Role.STUDENT
        self.normal.profile.school_name = "广州新华学院"
        self.normal.profile.student_name = "陈钰莹"
        self.normal.profile.save()
        group = StudentGroup.objects.create(
            name="计算机学习小组", school_name="广州新华学院",
            created_by=self.teacher)
        group.members.add(self.normal.profile)

        # 排除名单学生（有账号）：显示打标，不进分母
        self.excluded = get_user_model().objects.create_user(
            "huang-enqi-acct", password="Search-pass-090!")
        self.excluded.profile.role = Profile.Role.STUDENT
        self.excluded.profile.school_name = "广州新华学院"
        self.excluded.profile.student_name = "黄恩琪"
        self.excluded.profile.save()

        # 测试身份（有账号）
        self.test_user = get_user_model().objects.create_user(
            "test-student-090", password="Search-pass-090!")
        self.test_user.profile.role = Profile.Role.STUDENT
        self.test_user.profile.school_name = "深测大学-090"
        self.test_user.profile.student_name = "测试学生甲"
        self.test_user.profile.save()

        # 云档案：吴彤彤（无账号、无谱系、无评审，与生产一致）
        snapshot = {"progress": {"courses": {
            "fpga-key": {
                "title": "26级电子 FPGA 板载开发学习任务",
                "markdown_path": "fpga.md",
                "updated_at": "2026-12-14 17:34:55",
                "items": {
                    "i1": {"completed": True, "watch_summary": {
                        "effective_watch_ratio": 0.99, "max_position_ratio": 1.0}},
                    "i2": {"completed": True, "watch_summary": {
                        "effective_watch_ratio": 0.5, "max_position_ratio": 0.6}},
                    "i3": {"completed": False, "watch_summary": {}},
                },
            },
        }}}
        with closing(sqlite3.connect(self.review_database_path)) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS student_cloud_profiles ("
                "identity_key TEXT, student_name TEXT, school_name TEXT, "
                "recovery_code_hash TEXT, snapshot_json TEXT, "
                "created_at TEXT, updated_at TEXT)")
            conn.execute(
                "INSERT INTO student_cloud_profiles VALUES (?,?,?,?,?,?,?)",
                ("k1", "吴彤彤", "广州航海学院", "",
                 json.dumps(snapshot, ensure_ascii=False),
                 "2026-12-01T00:00:00+08:00", "2026-12-14T17:44:23+08:00"))
            conn.commit()

        # 评审：陈钰莹一条出分记录 + 教师结论
        self.record_id = add_review(
            self.review_database_path, score=95,
            school_name="广州新华学院", student_name="陈钰莹",
            assignment_name="光学作业")
        TeacherFeedback.objects.create(
            review_record_id=self.record_id,
            school_name="广州新华学院", student_name="陈钰莹",
            assignment_name="光学作业",
            decision=TeacherFeedback.Decision.APPROVED,
            teacher_score=90, ai_weight_percent=40, final_score=92.0,
            reviewer=self.teacher)

        # 心跳计时库：吴彤彤 FPGA 会话 + 近14天已接受心跳
        sessions_path = self.tmpdir / "learning_sessions.db"
        now = datetime.now(timezone.utc)
        with closing(sqlite3.connect(sessions_path)) as conn:
            conn.execute(
                "CREATE TABLE learning_sessions (session_id TEXT, "
                "student_id TEXT, assignment_key TEXT, "
                "effective_seconds REAL, last_heartbeat_at TEXT, "
                "server_started_at TEXT, status TEXT)")
            conn.execute(
                "CREATE TABLE learning_heartbeats (id INTEGER PRIMARY KEY, "
                "session_id TEXT, received_at TEXT, effective_delta REAL, "
                "accepted INTEGER)")
            conn.execute(
                "INSERT INTO learning_sessions VALUES (?,?,?,?,?,?,?)",
                ("sess-wtt", "吴彤彤", "FPGA作业", 489.6,
                 now.isoformat(), now.isoformat(), "active"))
            conn.execute(
                "INSERT INTO learning_heartbeats (session_id, received_at, "
                "effective_delta, accepted) VALUES (?,?,?,?)",
                ("sess-wtt", now.isoformat(), 120.0, 1))
            conn.execute(
                "INSERT INTO learning_heartbeats (session_id, received_at, "
                "effective_delta, accepted) VALUES (?,?,?,?)",
                ("sess-wtt", (now - timedelta(days=20)).isoformat(), 999.0, 1))
            conn.execute(
                "INSERT INTO learning_heartbeats (session_id, received_at, "
                "effective_delta, accepted) VALUES (?,?,?,?)",
                ("sess-wtt", now.isoformat(), 555.0, 0))
            conn.commit()
        self.client.force_login(self.teacher)

    def _entries(self):
        entries, errors = student_search.collect_identities()
        self.assertEqual(errors, [])
        return entries

    def test_four_sources_union_and_no_account_student_found(self):
        entries = self._entries()
        by_name = {e["name"]: e for e in entries}
        self.assertIn("吴彤彤", by_name)
        wtt = by_name["吴彤彤"]
        self.assertEqual(wtt["school"], "广州航海学院")
        self.assertIn("cloud", wtt["sources"])
        self.assertIn("无平台账号", wtt["tags"])
        chen = by_name["陈钰莹"]
        for source in ("account", "lineage", "review"):
            self.assertIn(source, chen["sources"])

    def test_excluded_and_test_shown_tagged_denominator_unchanged(self):
        entries = self._entries()
        by_name = {e["name"]: e for e in entries}
        self.assertTrue(by_name["黄恩琪"]["excluded"])
        self.assertIn("排除名单·不计入统计", by_name["黄恩琪"]["tags"])
        self.assertTrue(by_name["测试学生甲"]["is_test"])
        self.assertIn("测试身份", by_name["测试学生甲"]["tags"])
        active = {(p.school_name, p.student_name)
                  for p in selectors.active_students()}
        self.assertNotIn(("广州新华学院", "黄恩琪"), active)
        self.assertIn(("广州新华学院", "陈钰莹"), active)

    def test_search_by_name_account_lineage_school_alias_group(self):
        entries = self._entries()
        names = lambda q: {e["name"] for e in student_search.search_entries(entries, q)}
        self.assertIn("吴彤彤", names("吴彤"))
        self.assertIn("陈钰莹", names("chenyuying"))
        self.assertIn("陈钰莹", names("26-XH-004"))
        self.assertIn("陈钰莹", names("新华"))  # 学校别名
        self.assertIn("吴彤彤", names("广州航海"))
        self.assertIn("陈钰莹", names("计算机学习小组"))  # 分组名

    def test_search_page_and_detail_wutongtong_timing(self):
        url = reverse("teacher-students")
        response = self.client.get(url, {"q": "吴彤彤"})
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8")
        self.assertIn("吴彤彤", body)
        self.assertIn("广州航海学院", body)
        self.assertIn("无平台账号", body)

        response = self.client.get(
            url, {"school": "广州航海学院", "name": "吴彤彤"})
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8")
        self.assertIn("服务端心跳计时", body)
        self.assertIn("8.2 分钟", body)  # 489.6 秒总时长
        self.assertIn("FPGA作业", body)
        self.assertIn("2.0 分钟", body)  # 近14天只算已接受 120 秒
        self.assertIn("26级电子 FPGA 板载开发学习任务", body)
        self.assertIn("2 / 3", body)  # 云档案完成数

    def test_detail_calibration_vs_measured_and_scores(self):
        url = reverse("teacher-students")
        response = self.client.get(
            url, {"school": "广州新华学院", "name": "陈钰莹"})
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8")
        self.assertIn("实测证据", body)
        self.assertIn("校准基线", body)
        self.assertIn("不算实测完成", body)
        self.assertIn("光学作业", body)
        self.assertIn("92.0", body)  # 复合最终成绩

    def test_excluded_detail_tagged(self):
        url = reverse("teacher-students")
        response = self.client.get(
            url, {"school": "广州新华学院", "name": "黄恩琪"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("排除名单·不计入统计",
                      response.content.decode("utf-8"))

    def test_top_search_enter_target_for_teacher_only(self):
        response = self.client.get(reverse("teacher-dashboard"))
        body = response.content.decode("utf-8")
        self.assertIn('data-student-search-url="', body)
        self.assertIn("回车查学生", body)
        self.client.force_login(self.normal)
        response = self.client.get(reverse("student-dashboard"))
        self.assertNotIn('data-student-search-url="',
                         response.content.decode("utf-8"))

    def test_student_role_forbidden(self):
        self.client.force_login(self.normal)
        response = self.client.get(reverse("teacher-students"),
                                   {"q": "吴彤彤"})
        self.assertEqual(response.status_code, 403)
