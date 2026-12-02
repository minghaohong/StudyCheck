# -*- coding: utf-8 -*-
"""SC-35 学习仪表盘金标准测试（SC-35-1 / SC-35-4）。

固定数据集 + 手算值断言，全部造数据，无真实学生信息。
日期全部按 ``date.today()`` 相对算，避免跑在不同日期时结论漂移。

覆盖的六区块（口径见 ``02_后端/docs/metrics.md``）：

- 完成率：``build_analytics`` 与 ``build_reports`` 同值断言，分母 0 → None，
  停用账号不进分母；
- 按时率：``build_insights`` 三集手算（2 按时 / 3 集 → 0.6667）；
- 有效时长：``timer_store.evaluate_effective_seconds`` 三段手算序列
  （正常 20 秒 / 闲置 0 秒 / 空档 10 秒）＋按时率集的有效秒合计手算；
- 正确率：无逐题落库，仪表盘与报表一律返回 None（不展示），绝不编造；
- 剩余：``summarize_student_lineage`` 20 集手算（已识别 14 → 剩余 6，
  再加一集提交证据 → 剩余 5）；
- 风险：五项规则各一个正例、每人含非空 ``detail``（列入原因），
  仪表盘与报表同一份判定、同一份文案。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import tempfile
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard import analytics, reports
from dashboard.course_lineage import summarize_student_lineage
from dashboard.models import Assignment, TeacherFeedback
from dashboard.on_time_readonly import build_insights
from dashboard.tests import add_review, create_review_database

_RECEIVER_DIR = Path(__file__).resolve().parents[2] / "receiver"
if _RECEIVER_DIR.is_dir() and str(_RECEIVER_DIR) not in sys.path:
    sys.path.insert(0, str(_RECEIVER_DIR))
import timer_store as timer_store  # noqa: E402

SCHOOL = "示例学校"
ASSIGNMENT_KEY = "key-A"
ASSIGNMENT_TITLE = "作业A"
BV_URL = "https://www.bilibili.com/video/BV1sqNb6TEss/?p={number}"


def _stamp(days_ago: int) -> str:
    """相对今天的提交时间串（+08:00），日期部分即当天，不跨日。"""
    moment = date.today() - timedelta(days=days_ago)
    return moment.isoformat() + "T10:00:00+08:00"


def _deadline(days_ago: int):
    moment = date.today() - timedelta(days=days_ago)
    return datetime.combine(moment, time(23, 59), tzinfo=timezone.utc)


def _hb(t, *, fg=True, playing=True, interaction=True, speed=1.0, pos=None):
    """一条手算用心跳（字段齐全且有效，除非关键字关掉某一项）。"""
    row = {
        "timestamp": t,
        "foreground": fg,
        "playing": playing,
        "video_key": "v1",
        "segment_id": "s1",
        "watch_id": "0",
        "student_id": "造数据甲",
        "session_id": "sess-1",
        "heartbeat_seq": int(t),
        "interaction_ok": interaction,
        "speed": speed,
    }
    if pos is not None:
        row["position_seconds"] = pos
    return row


def _risk_map(risks):
    """risks 列表 → {code: [(学校, 姓名, detail), ...]}，便于断言。"""
    return {
        row["code"]: [(item["school"], item["name"], item["detail"]) for item in row["students"]]
        for row in risks
    }


class _PeopleMixin:
    """师生账号工厂：Profile 由 accounts.signals 自动创建。"""

    def _make_student(self, username, name, school=SCHOOL, *, active=True):
        user = get_user_model().objects.create_user(username, password="ExamplePass2026!")
        profile = user.profile
        profile.role = Profile.Role.STUDENT
        profile.school_name = school
        profile.student_name = name
        profile.save()
        if not active:
            user.is_active = False
            user.save(update_fields=("is_active",))
        return user

    def _make_teacher(self, username="sc35_teacher"):
        user = get_user_model().objects.create_user(username, password="ExamplePass2026!")
        profile = user.profile
        profile.role = Profile.Role.TEACHER
        profile.school_name = SCHOOL
        profile.student_name = "教师甲"
        profile.save()
        return user


class GoldenDashboardTests(_PeopleMixin, TestCase):
    """SC-35-1 金标准数据集：5 名在读学生（1 人未交）＋ 1 名停用账号。

    手算总账（作业 A，学校筛选）：
    目标 5 人（停用账号不进分母），已交 4 人，未交 1 人，完成率 80.0%。
    """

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

        self.teacher = self._make_teacher()
        for username, name in (
            ("sc35_zhangsan", "张三"),
            ("sc35_lisi", "李四"),
            ("sc35_wangwu", "王五"),
            ("sc35_zhaoliu", "赵六"),
            ("sc35_qianqi", "钱七"),
        ):
            self._make_student(username, name)
        self._make_student("sc35_inactive", "停用学生", active=False)

        Assignment.objects.create(
            title=ASSIGNMENT_TITLE,
            school_name=SCHOOL,
            assignment_id=ASSIGNMENT_KEY,
            deadline_at=_deadline(1),
            status=Assignment.Status.PUBLISHED,
            created_by=self.teacher,
        )
        # 张三：最近两次 55 / 50（连续低分），最后一次是昨天（不算不活跃）。
        add_review(self.review_db, student_name="张三", assignment_name=ASSIGNMENT_TITLE,
                   assignment_key=ASSIGNMENT_KEY, learning_day_key="day01", learning_day_label="第 1 天",
                   checked_at=_stamp(2), updated_at=_stamp(2), score=55, max_score=100)
        add_review(self.review_db, student_name="张三", assignment_name=ASSIGNMENT_TITLE,
                   assignment_key=ASSIGNMENT_KEY, learning_day_key="day02", learning_day_label="第 2 天",
                   checked_at=_stamp(1), updated_at=_stamp(1), score=50, max_score=100)
        # 李四：一次 90 分，被教师退回（教师 88 分，偏差 2 分，不算背离）。
        add_review(self.review_db, student_name="李四", assignment_name=ASSIGNMENT_TITLE,
                   assignment_key=ASSIGNMENT_KEY, learning_day_key="day01", learning_day_label="第 1 天",
                   checked_at=_stamp(1), updated_at=_stamp(1), score=90, max_score=100)
        # 赵六：30 天前交过一次 80 分（长期不活跃）。
        add_review(self.review_db, student_name="赵六", assignment_name=ASSIGNMENT_TITLE,
                   assignment_key=ASSIGNMENT_KEY, learning_day_key="day01", learning_day_label="第 1 天",
                   checked_at=_stamp(30), updated_at=_stamp(30), score=80, max_score=100)
        # 钱七：一次 90 分，教师只给 60 分（相差 30 分，评分背离）。
        add_review(self.review_db, student_name="钱七", assignment_name=ASSIGNMENT_TITLE,
                   assignment_key=ASSIGNMENT_KEY, learning_day_key="day01", learning_day_label="第 1 天",
                   checked_at=_stamp(1), updated_at=_stamp(1), score=90, max_score=100)
        # 王五：没有任何提交记录（应交未交）。
        TeacherFeedback.objects.create(
            review_record_id=1, school_name=SCHOOL, student_name="李四",
            assignment_name=ASSIGNMENT_TITLE, assignment_key=ASSIGNMENT_KEY,
            decision=TeacherFeedback.Decision.RETURNED, teacher_score=88,
            comment="请重做", reviewer=self.teacher,
        )
        TeacherFeedback.objects.create(
            review_record_id=2, school_name=SCHOOL, student_name="钱七",
            assignment_name=ASSIGNMENT_TITLE, assignment_key=ASSIGNMENT_KEY,
            decision=TeacherFeedback.Decision.APPROVED, teacher_score=60,
            comment="已确认", reviewer=self.teacher,
        )

    def test_completion_rate_golden(self):
        """完成率手算：目标 5 人、已交 4 人 → 80.0%，看板与报表同值。"""
        board = analytics.build_analytics(school_name=SCHOOL)["summary"]
        self.assertEqual(board["target_count"], 5)
        self.assertEqual(board["submitted_count"], 4)
        self.assertEqual(board["missing_count"], 1)
        self.assertEqual(board["completion_rate"], 80.0)

        report = reports.build_reports(school_name=SCHOOL)["summary"]
        self.assertEqual(report["target_count"], 5)
        self.assertEqual(report["submitted_count"], 4)
        self.assertEqual(report["missing_count"], 1)
        self.assertEqual(report["completion_rate"], 80.0)
        self.assertEqual(report["completion_rate"], board["completion_rate"])

    def test_completion_rate_golden_with_assignment_filter(self):
        """按作业筛选时同一批人同一口径：目标 5 人、已交 4 人 → 80.0%。"""
        board = analytics.build_analytics(assignment_key=ASSIGNMENT_KEY)["summary"]
        self.assertEqual(board["target_count"], 5)
        self.assertEqual(board["submitted_count"], 4)
        self.assertEqual(board["completion_rate"], 80.0)

    def test_accuracy_rate_is_none(self):
        """SC-35-1 正确率：逐题对错无落库，看板与报表一律返回 None（不展示）。"""
        board = analytics.build_analytics(school_name=SCHOOL)["summary"]
        report = reports.build_reports(school_name=SCHOOL)["summary"]
        self.assertIsNone(board["accuracy_rate"])
        self.assertIsNone(report["accuracy_rate"])
        # 不是拿分数或及格率冒充：自查均分与及格率另有字段，不等于正确率。
        self.assertIsNotNone(board["average_ai_score"])
        self.assertNotEqual(board["average_ai_score"], board["accuracy_rate"])

    def test_risks_have_reasons_and_match_reports(self):
        """SC-35-4：五项规则各一个正例，每人含非空 detail；看板与报表同一份判定。"""
        board_risks = _risk_map(analytics.build_analytics(assignment_key=ASSIGNMENT_KEY)["risks"])
        report_risks = _risk_map(reports.build_reports(assignment_key=ASSIGNMENT_KEY)["risks"])
        self.assertEqual(board_risks, report_risks)

        last_zhaoliu = (date.today() - timedelta(days=30)).isoformat()
        self.assertEqual(board_risks["not_submitted"], [(SCHOOL, "王五", "还没有任何提交记录")])
        self.assertEqual(board_risks["low_streak"], [(SCHOOL, "张三", "最近两次自查分 55.0 / 50.0，均低于 60")])
        self.assertEqual(board_risks["inactive"], [(SCHOOL, "赵六", f"最后一次提交是 {last_zhaoliu}，已 30 天没有新提交")])
        self.assertEqual(board_risks["returned"], [(SCHOOL, "李四", "教师已标记退回，等待补交")])
        self.assertEqual(board_risks["score_gap"], [(SCHOOL, "钱七", "自查 90.0 分 / 教师 60.0 分，相差 30.0 分")])
        for entries in board_risks.values():
            for _school, _name, detail in entries:
                self.assertIsInstance(detail, str)
                self.assertTrue(detail.strip())

    def test_risks_negative_cases(self):
        """反例：只交一次不算连续低分，昨天交过不算不活跃，偏差 2 分不算背离。"""
        board_risks = _risk_map(analytics.build_analytics(assignment_key=ASSIGNMENT_KEY)["risks"])
        low_streak_names = {name for _school, name, _detail in board_risks["low_streak"]}
        inactive_names = {name for _school, name, _detail in board_risks["inactive"]}
        score_gap_names = {name for _school, name, _detail in board_risks["score_gap"]}
        self.assertNotIn("李四", low_streak_names)
        self.assertNotIn("张三", inactive_names)
        self.assertNotIn("李四", score_gap_names)
        self.assertNotIn("停用学生", {name for entries in board_risks.values() for _s, name, _d in entries})

    def test_on_time_rate_golden(self):
        """按时率手算：3 集里 2 集看完且在截止前收到回执 → 0.6667。

        有效时长手算：600×1.0＋600×1.0＋600×0.0＝1200.0 秒。
        """
        cards = []
        for number, ratio in ((1, 1.0), (2, 1.0), (3, 0.0)):
            cards.append({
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
                    "duration_seconds": 600.0,
                    "effective_watch_seconds": round(600.0 * ratio, 2),
                    "effective_watch_ratio": ratio,
                    "max_position_seconds": round(600.0 * ratio, 2),
                    "max_position_ratio": ratio,
                    "last_event_at": "",
                },
            })
        course = {
            "markdown_path": str(Path(self.tmp.name) / (ASSIGNMENT_TITLE + ".md")),
            "updated_at": _stamp(1),
            "items": {card["id"]: card for card in cards},
        }
        snapshot = {"progress": {"courses": {"course-key": course}}}
        evidence = [
            {
                "video_id": hashlib.sha1(BV_URL.format(number=number).encode("utf-8")).hexdigest()[:10],
                "video_url": BV_URL.format(number=number),
            }
            for number in (1, 2)
        ]
        with closing(sqlite3.connect(self.review_db)) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO student_cloud_profiles "
                "(identity_key, student_name, school_name, recovery_code_hash, snapshot_json, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (f"{SCHOOL}-张三", "张三", SCHOOL, "hash", json.dumps(snapshot, ensure_ascii=False),
                 _stamp(1), _stamp(1)),
            )
            conn.execute(
                """
                INSERT INTO review_results
                (school_name, student_name, assignment_name, assignment_key, learning_day_key,
                 learning_day_label, checked_at, score, max_score, status, summary, issues_json,
                 updated_at, extra_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (SCHOOL, "张三", ASSIGNMENT_TITLE + ".md", ASSIGNMENT_KEY, "day01", "第 1 天",
                 _stamp(1), 90, 100, "passed", "", "[]", _stamp(1),
                 json.dumps({"answer_window_evidence": evidence}, ensure_ascii=False), ""),
            )
            conn.commit()

        payload = build_insights(SCHOOL, ASSIGNMENT_TITLE + ".md", "张三")
        self.assertTrue(payload["ok"])
        student = payload["students"][0]
        self.assertEqual(student["total_episodes"], 3)
        self.assertEqual(student["on_time_count"], 2)
        self.assertEqual(student["on_time_rate"], 0.6667)
        by_key = {episode["key"]: episode for episode in student["episodes"]}
        self.assertEqual(by_key["BV1SQNB6TESS:P1"]["effective_watch_ratio"], 1.0)
        self.assertEqual(by_key["BV1SQNB6TESS:P2"]["effective_watch_ratio"], 1.0)
        self.assertEqual(by_key["BV1SQNB6TESS:P3"]["effective_watch_ratio"], 0.0)
        self.assertTrue(by_key["BV1SQNB6TESS:P1"]["on_time"])
        self.assertTrue(by_key["BV1SQNB6TESS:P2"]["on_time"])
        self.assertFalse(by_key["BV1SQNB6TESS:P3"]["on_time"])
        effective_seconds = sum(
            600.0 * (episode["effective_watch_ratio"] or 0.0) for episode in student["episodes"]
        )
        self.assertEqual(effective_seconds, 1200.0)

    def test_effective_seconds_sequences(self):
        """有效时长手算（SC-33 同款序列）：正常 20 秒、闲置 0 秒、空档 10 秒。"""
        params = timer_store.DEFAULT_DECISION_PARAMS
        normal = timer_store.evaluate_effective_seconds(
            [_hb(t, pos=t) for t in (0, 5, 10, 15, 20)], params=params)
        self.assertEqual(normal.effective_seconds, 20.0)
        idle = timer_store.evaluate_effective_seconds(
            [_hb(t, pos=t, interaction=False) for t in (0, 5, 10, 15, 20)], params=params)
        self.assertEqual(idle.effective_seconds, 0.0)
        gap = timer_store.evaluate_effective_seconds(
            [_hb(t, pos=t) for t in (0, 5, 50, 55)], params=params)
        # 0→5 计 5 秒；5→50 空档 45 秒＞30 秒阈值不计；50→55 计 5 秒。
        self.assertEqual(gap.effective_seconds, 10.0)
        self.assertTrue(any("heartbeat_gap" in reason for s in gap.segments for reason in s.reasons))

    def test_remaining_golden(self):
        """剩余手算：20 集里看完 12 集、作答 2 集 → 已识别 14 集、剩余 6 集。"""
        episodes = [
            {"key": f"BV1TEST0001:P{number}",
             "url": f"https://www.bilibili.com/video/BV1TEST0001/?p={number}"}
            for number in range(1, 21)
        ]
        student = {
            "lineage_id": "L1", "student_id": "S1", "name": "张三", "school": SCHOOL,
            "target_count": 20, "episodes": episodes,
        }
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
        profile = {"progress": {"courses": {"course-key": {"items": items}}}}
        result = summarize_student_lineage(student, profile, [])
        self.assertEqual(result["target_video_count"], 20)
        self.assertEqual(result["measured_watch_count"], 12)
        self.assertEqual(result["filled_count"], 2)
        self.assertEqual(result["recognized_unique_count"], 14)
        self.assertEqual(result["remaining_video_count"], 6)

        # 再加一集提交证据（P15 的回执）：已识别 15 集、剩余 5 集。
        url15 = "https://www.bilibili.com/video/BV1TEST0001/?p=15"
        review = {
            "student_name": "张三", "school_name": SCHOOL,
            "assignment_name": "张三逐集个人作业", "learning_day_key": "day01",
            "extra_json": json.dumps({"answer_window_evidence": [
                {"video_id": hashlib.sha1(url15.encode("utf-8")).hexdigest()[:10], "video_url": url15},
            ]}, ensure_ascii=False),
        }
        result = summarize_student_lineage(student, profile, [review])
        self.assertEqual(result["submitted_video_count"], 1)
        self.assertEqual(result["recognized_unique_count"], 15)
        self.assertEqual(result["remaining_video_count"], 5)

    def test_teacher_api_analytics_includes_risks(self):
        """SC-35-4 API 层：teacher_api_analytics 的 payload 含 risks，每人有 detail。"""
        self.client.force_login(self.teacher)
        response = self.client.get(
            reverse("teacher-api-analytics"), {"school": SCHOOL, "assignment": ASSIGNMENT_KEY})
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        risks = _risk_map(payload["data"]["risks"])
        self.assertEqual(risks["not_submitted"], [(SCHOOL, "王五", "还没有任何提交记录")])
        self.assertEqual(risks["low_streak"], [(SCHOOL, "张三", "最近两次自查分 55.0 / 50.0，均低于 60")])
        self.assertIsNone(payload["data"]["summary"]["accuracy_rate"])

    def test_teacher_analytics_page_renders_risk_reasons(self):
        """SC-35-4 模板层：教师看板渲染出「列入原因」列与王五的列入原因。"""
        self.client.force_login(self.teacher)
        response = self.client.get(
            reverse("teacher-analytics"), {"school": SCHOOL, "assignment": ASSIGNMENT_KEY})
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertIn("为什么被列入", content)
        self.assertIn("列入原因", content)
        self.assertIn("还没有任何提交记录", content)
        self.assertIn("王五", content)


class EmptyDenominatorTests(TestCase):
    """分母为空时完成率是 None（不是 0.0），正确率同样是 None。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.review_db = Path(self.tmp.name) / "review_results.sqlite3"
        create_review_database(self.review_db)
        override = self.settings(REVIEW_DATABASE_PATH=self.review_db)
        override.enable()
        self.addCleanup(override.disable)

    def test_empty_denominator_rate_is_none(self):
        self.assertIsNone(analytics.build_analytics()["summary"]["completion_rate"])
        self.assertIsNone(reports.build_reports()["summary"]["completion_rate"])
        self.assertIsNone(analytics.build_analytics()["summary"]["accuracy_rate"])
        self.assertIsNone(reports.build_reports()["summary"]["accuracy_rate"])
        self.assertEqual(analytics.build_analytics()["risks"], reports.build_reports()["risks"])
