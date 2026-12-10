# -*- coding: utf-8 -*-
"""prof-batch2 第二批 A 轨测试。

- 第 4 项：score NULL 待复核不进最低分/平均分（NULL + 63 → 最低 63、待复核 1）。
- 第 6 项：提醒三人 fixture（0 集 / 20 天未动 / 正常）+ 关闭 24 小时抑制 + 令牌隔离。
- 第 3 项：重算 fixture（黄深濠实测远低于 179 仍 manual_fill；林嘉轩 153.4h
  心跳实测仍低；陈钰莹已出分保持完成）。
- 第 7 项：24/33 名单比对 fixture（离群/未登记/提醒候选三张表，同名不同校区分）。
- 附 A/附 B：review_history / lookup_video_key 命令只读查询。
全部造数据，无真实学生信息。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import path

from accounts.models import DeviceToken, Profile
from dashboard.analytics import percent_of
from dashboard.grading import _score_of
from dashboard.models import GroupRoster, ReminderDismissal
from dashboard.reminders import compute_reminders
from dashboard.review_repository import list_latest_records, pending_review_count
from dashboard.tests import add_review, create_review_database
from dashboard.views.reminder_views import dismiss_reminder, student_reminders

urlpatterns = [
    path("api/student/reminders", student_reminders, name="student-reminders"),
    path("api/student/reminders/dismiss", dismiss_reminder, name="student-reminders-dismiss"),
]

SCHOOL = "示例学校"


def _stamp(days_ago: int) -> str:
    return (date.today() - timedelta(days=days_ago)).isoformat() + " 10:00:00"


def _manifest_student(*, name, school=SCHOOL, student_id, target, baseline_keys=(), group="产品经理学习小组"):
    return {
        "lineage_id": f"L-{student_id}",
        "student_id": student_id,
        "school": school,
        "name": name,
        "group": group,
        "target_count": target,
        "basis": "manual_fill_20261113" if baseline_keys else "none",
        "baseline_count": len(baseline_keys),
        "episodes": [
            {"key": key, "url": f"https://www.bilibili.com/video/BV1test{idx}?p=1",
             "baseline_source": "report" if key in baseline_keys else None}
            for idx, key in enumerate([f"BV1test{i}:P1" for i in range(target)], start=1)
        ],
    }


def _make_null_review_db(path: Path) -> None:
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
                score REAL,
                max_score REAL NOT NULL,
                status TEXT NOT NULL,
                summary TEXT,
                issues_json TEXT NOT NULL,
                extra_json TEXT NOT NULL DEFAULT '{}',
                grade_pending_reason TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "INSERT INTO review_results (school_name, student_name, assignment_name, assignment_key,"
            " learning_day_key, learning_day_label, checked_at, score, max_score, status, summary,"
            " issues_json, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (SCHOOL, "贡磊", "视觉学习第一期", "visual-01", "day01", "第 1 天",
             _stamp(1), None, 100, "needs_manual_review", "本机 Codex 不可用，已跳过 AI 自查提交，等待老师人工复核。",
             json.dumps([{"type": "runtime_error", "message": "Codex CLI 返回异常。"}], ensure_ascii=False),
             _stamp(1)),
        )
        conn.execute(
            "INSERT INTO review_results (school_name, student_name, assignment_name, assignment_key,"
            " learning_day_key, learning_day_label, checked_at, score, max_score, status, summary,"
            " issues_json, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (SCHOOL, "陈文轩", "视觉学习第一期", "visual-01", "day01", "第 1 天",
             _stamp(1), 0, 100, "failed", "内容未完成。", "[]", _stamp(1)),
        )
        conn.execute(
            "INSERT INTO review_results (school_name, student_name, assignment_name, assignment_key,"
            " learning_day_key, learning_day_label, checked_at, score, max_score, status, summary,"
            " issues_json, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (SCHOOL, "陈钰莹", "视觉学习第一期", "visual-01", "day01", "第 1 天",
             _stamp(1), 63, 100, "passed", "完成较好。", "[]", _stamp(1)),
        )
        conn.commit()


class NullScoreTests(TestCase):
    def test_null_score_excluded_from_min_and_counted_pending(self):
        """NULL + 0 + 63：最低分 63（不是 0），待复核 1 条（贡磊故障行）。"""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = Path(tmp.name) / "review_results.db"
        _make_null_review_db(db)
        records = list_latest_records(db)
        by_name = {record.student_name: record for record in records}
        self.assertIsNone(by_name["贡磊"].score)
        self.assertEqual(by_name["贡磊"].grade_pending_reason, "")
        self.assertEqual(by_name["陈文轩"].score, 0)
        percents = [percent_of(record.score, record.max_score) for record in records]
        scored = [value for value in percents if value is not None]
        self.assertEqual(sorted(scored), [0.0, 63.0])
        self.assertEqual(min(scored), 0.0)  # 真实 0 分仍在聚合里
        self.assertEqual(pending_review_count(db), 1)
        self.assertIsNone(percent_of(None, 100))
        self.assertIsNone(_score_of(by_name["贡磊"]))


class RemindersComputeTests(TestCase):
    def test_three_person_fixture(self):
        """0 集 / 20 天未动 / 正常：前两者进提醒，正常的不进；五人排除名单生效。"""
        students = [
            _manifest_student(name="甲零集", student_id="s-zero", target=44),
            _manifest_student(name="乙久未动", student_id="s-stale", target=133,
                              baseline_keys=["BV1test0:P1"]),
            _manifest_student(name="丙正常", student_id="s-ok", target=44,
                              baseline_keys=["BV1test0:P1"]),
            _manifest_student(name="洪铭浩", student_id="s-owner", target=44),
        ]
        reviews = [
            {"student_name": "乙久未动", "school_name": SCHOOL, "assignment_name": "作业",
             "learning_day_key": "day01", "checked_at": _stamp(20), "updated_at": _stamp(20),
             "created_at": _stamp(20), "extra_json": "{}"},
            {"student_name": "丙正常", "school_name": SCHOOL, "assignment_name": "作业",
             "learning_day_key": "day01", "checked_at": _stamp(1), "updated_at": _stamp(1),
             "created_at": _stamp(1), "extra_json": "{}"},
            {"student_name": "洪铭浩", "school_name": SCHOOL, "assignment_name": "作业",
             "learning_day_key": "day01", "checked_at": _stamp(30), "updated_at": _stamp(30),
             "created_at": _stamp(30), "extra_json": "{}"},
        ]
        result = compute_reminders(students, reviews, {}, date.today())
        names = [item["name"] for item in result]
        self.assertIn("甲零集", names)
        self.assertIn("乙久未动", names)
        self.assertNotIn("丙正常", names)
        self.assertNotIn("洪铭浩", names)
        zero = next(item for item in result if item["name"] == "甲零集")
        self.assertEqual(zero["kind"], "no_baseline")
        self.assertIn("今天", zero["message"])
        self.assertIn("21:30 以前的数据", zero["message"])
        self.assertIn("已经发给老师了", zero["message"])
        self.assertNotIn("乙久未动", zero["message"])
        stale = next(item for item in result if item["name"] == "乙久未动")
        self.assertEqual(stale["kind"], "inactive")
        self.assertEqual(stale["days_inactive"], 20)


class RemindersMixedTimezoneTests(TestCase):
    """混合时区回归（2026-12-10 生产提醒接口 500）。

    生产 review_results：checked_at 1828/1828 带时区后缀（+08:00 与 +00:00
    混用），updated_at/created_at 0/1828 带时区。旧代码在 last_activity_for
    里 max() 混用 naive/aware 直接抛 TypeError；自带 fixture 全是统一
    无时区串，所以 179 个测试全过也没拦住。
    """

    def _mixed_student(self, name="混合时区", student_id="s-mixed"):
        return _manifest_student(name=name, student_id=student_id, target=44,
                                 baseline_keys=["BV1test0:P1"])

    def _mixed_review(self, *, name="混合时区", checked_at, updated_at, created_at=None):
        return {"student_name": name, "school_name": SCHOOL, "assignment_name": "作业",
                "learning_day_key": "day01", "checked_at": checked_at,
                "updated_at": updated_at,
                "created_at": updated_at if created_at is None else created_at,
                "extra_json": "{}"}

    def test_mixed_aware_checked_at_and_naive_updated_at(self):
        """checked_at +08:00、updated_at/created_at 无时区：不崩，正常算出 20 天未动。"""
        students = [self._mixed_student()]
        reviews = [self._mixed_review(
            checked_at=_stamp(20).replace(" ", "T") + "+08:00",
            updated_at=_stamp(20))]
        result = compute_reminders(students, reviews, {}, date.today())
        self.assertEqual([item["name"] for item in result], ["混合时区"])
        self.assertEqual(result[0]["kind"], "inactive")
        self.assertEqual(result[0]["days_inactive"], 20)

    def test_utc_offset_converted_to_shanghai_not_stripped(self):
        """+00:00 的 20:00 = 北京时间次日 04:00；只 strip 会把最后动态
        算早 8 小时、days_inactive 多算一天（20 而不是 19）。"""
        day20 = date.today() - timedelta(days=20)
        day19 = date.today() - timedelta(days=19)
        students = [self._mixed_student()]
        reviews = [self._mixed_review(
            checked_at=day20.isoformat() + "T20:00:00+00:00",
            updated_at=day20.isoformat() + " 10:00:00")]
        result = compute_reminders(students, reviews, {}, date.today())
        self.assertEqual(result[0]["days_inactive"], 19)
        self.assertTrue(result[0]["last_activity"].startswith(day19.isoformat()))

    def test_aware_heartbeat_mixed_with_naive_reviews(self):
        """心跳是 aware（+00:00）、评审行是 naive：不崩，且心跳换算后取最晚。"""
        from datetime import datetime, timezone as dt_timezone

        day20 = date.today() - timedelta(days=20)
        day19 = date.today() - timedelta(days=19)
        students = [self._mixed_student()]
        reviews = [self._mixed_review(
            checked_at=_stamp(20), updated_at=_stamp(20))]
        heartbeat = {"s-mixed": datetime(
            day19.year, day19.month, day19.day, 4, 0, 0, tzinfo=dt_timezone.utc)}
        result = compute_reminders(students, reviews, heartbeat, date.today())
        self.assertEqual(result[0]["days_inactive"], 19)
        self.assertTrue(result[0]["last_activity"].startswith(day19.isoformat()))


@override_settings(ROOT_URLCONF="dashboard.tests_prof_batch2")
class RemindersEndpointTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.review_db = Path(self.tmp.name) / "review_results.sqlite3"
        create_review_database(self.review_db)
        with closing(sqlite3.connect(self.review_db)) as conn:
            conn.execute("ALTER TABLE review_results ADD COLUMN extra_json TEXT NOT NULL DEFAULT '{}'")
            conn.execute("ALTER TABLE review_results ADD COLUMN created_at TEXT NOT NULL DEFAULT ''")
            conn.commit()
        self.manifest = Path(self.tmp.name) / "personal_episode_lineage.json"
        students = [_manifest_student(name="张三", student_id="s-zhang", target=44)]
        self.manifest.write_text(json.dumps(
            {"schema": 1, "students": students}, ensure_ascii=False), encoding="utf-8")
        override = self.settings(
            REVIEW_DATABASE_PATH=self.review_db,
            PERSONAL_LINEAGE_MANIFEST_PATH=self.manifest,
        )
        override.enable()
        self.addCleanup(override.disable)
        user_model = get_user_model()
        self.user_a = user_model.objects.create_user("pb2_a", password="ExamplePass2026!")
        self.user_a.profile.role = Profile.Role.STUDENT
        self.user_a.profile.school_name = SCHOOL
        self.user_a.profile.student_name = "张三"
        self.user_a.profile.save()
        self.user_b = user_model.objects.create_user("pb2_b", password="ExamplePass2026!")
        self.user_b.profile.role = Profile.Role.STUDENT
        self.user_b.profile.school_name = SCHOOL
        self.user_b.profile.student_name = "李四"
        self.user_b.profile.save()
        _, self.raw_a = DeviceToken.issue(
            user=self.user_a, device_id="dev-a", auth_mode=DeviceToken.AuthMode.PASSWORD)
        _, self.raw_b = DeviceToken.issue(
            user=self.user_b, device_id="dev-b", auth_mode=DeviceToken.AuthMode.PASSWORD)

    def test_own_reminder_only_and_dismiss_suppresses_24h(self):
        resp = self.client.get("/api/student/reminders", HTTP_AUTHORIZATION=f"Bearer {self.raw_a}")
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        self.assertTrue(payload["ok"])
        self.assertIsNotNone(payload["reminder"])
        self.assertEqual(payload["reminder"]["name"], "张三")
        self.assertNotIn("李四", json.dumps(payload, ensure_ascii=False))
        # 李四不在谱系里：没有提醒，也不泄露张三的数据。
        resp_b = self.client.get("/api/student/reminders", HTTP_AUTHORIZATION=f"Bearer {self.raw_b}")
        self.assertIsNone(resp_b.json()["reminder"])
        # 关闭后 24 小时内不再弹。
        dismiss = self.client.post(
            "/api/student/reminders/dismiss",
            data=json.dumps({"kind": payload["reminder"]["kind"]}),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {self.raw_a}",
        )
        self.assertEqual(dismiss.status_code, 200)
        self.assertTrue(ReminderDismissal.objects.filter(
            school_name=SCHOOL, student_name="张三").exists())
        resp2 = self.client.get("/api/student/reminders", HTTP_AUTHORIZATION=f"Bearer {self.raw_a}")
        self.assertIsNone(resp2.json()["reminder"])
        self.assertTrue(resp2.json().get("suppressed"))

    def test_mixed_timezone_review_rows_return_200(self):
        """生产混合格式回归：checked_at +08:00、updated_at 无时区，旧代码 500。"""
        add_review(self.review_db, student_name="张三",
                   checked_at=_stamp(20).replace(" ", "T") + "+08:00",
                   updated_at=_stamp(20))
        resp = self.client.get("/api/student/reminders", HTTP_AUTHORIZATION=f"Bearer {self.raw_a}")
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        self.assertTrue(payload["ok"])
        self.assertIsNotNone(payload["reminder"])
        self.assertEqual(payload["reminder"]["name"], "张三")
        self.assertEqual(payload["reminder"]["days_inactive"], 20)

    def test_no_token_401(self):
        self.assertEqual(self.client.get("/api/student/reminders").status_code, 401)


class RecomputeLineageTests(TestCase):
    def test_measured_counts(self):
        """黄深濠：基线 179（manual_fill）但实测只有 1 集；林嘉轩 153.4h
        心跳但有效观看未达要求集仍是 0；陈钰莹已出分保持完成。"""
        from dashboard.management.commands.recompute_lineage import (
            _required_seconds, _scored_episodes, _watched_seconds,
        )

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        review_db = base / "review_results.db"
        learning_db = base / "learning_sessions.db"
        create_review_database(review_db)
        with closing(sqlite3.connect(review_db)) as conn:
            conn.execute("ALTER TABLE review_results ADD COLUMN extra_json TEXT NOT NULL DEFAULT '{}'")
            conn.execute("ALTER TABLE review_results ADD COLUMN created_at TEXT NOT NULL DEFAULT ''")
            conn.commit()
        url_yuying = "https://www.bilibili.com/video/BV1test1?p=1"
        key_yuying = hashlib.sha1(url_yuying.encode()).hexdigest()[:10]
        add_review(review_db, student_name="陈钰莹", assignment_name="视觉学习第一期",
                   assignment_key="visual-01", learning_day_key="day01",
                   checked_at=_stamp(1), updated_at=_stamp(1), score=90, max_score=100)
        with closing(sqlite3.connect(review_db)) as conn:
            conn.execute(
                "UPDATE review_results SET extra_json = ? WHERE student_name = '陈钰莹'",
                (json.dumps({"answer_window_evidence": [
                    {"video_id": key_yuying, "video_url": url_yuying}]}, ensure_ascii=False),),
            )
            conn.commit()
        with closing(sqlite3.connect(learning_db)) as conn:
            conn.execute(
                "CREATE TABLE learning_sessions (session_id TEXT PRIMARY KEY, student_id TEXT NOT NULL,"
                " assignment_key TEXT NOT NULL DEFAULT '', required_seconds REAL NOT NULL,"
                " server_started_at TEXT NOT NULL, effective_seconds REAL NOT NULL DEFAULT 0,"
                " last_heartbeat_at TEXT, last_heartbeat_seq INTEGER, status TEXT NOT NULL DEFAULT 'active',"
                " last_server_epoch REAL, last_client_epoch REAL, last_foreground INTEGER,"
                " last_playing INTEGER, created_at TEXT NOT NULL)")
            conn.execute(
                "CREATE TABLE learning_heartbeats (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " session_id TEXT NOT NULL, received_at TEXT NOT NULL, server_epoch REAL NOT NULL,"
                " client_timestamp REAL NOT NULL, heartbeat_seq INTEGER NOT NULL,"
                " video_key TEXT NOT NULL DEFAULT '', position_seconds REAL NOT NULL DEFAULT 0,"
                " foreground INTEGER NOT NULL, playing INTEGER NOT NULL, accepted INTEGER NOT NULL,"
                " reason TEXT NOT NULL DEFAULT '', effective_delta REAL NOT NULL DEFAULT 0,"
                " UNIQUE(session_id, heartbeat_seq))")
            conn.execute(
                "CREATE TABLE video_key_map (video_key TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '',"
                " url TEXT NOT NULL DEFAULT '', required_seconds REAL, assignment_key TEXT NOT NULL DEFAULT '',"
                " learning_day_key TEXT NOT NULL DEFAULT '', first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL)")
            # 林嘉轩：153.4h 心跳，但全是 frozen 位置（accepted=0），有效 0。
            conn.execute(
                "INSERT INTO learning_sessions VALUES ('sess-ljx', 's-linjiaxuan', 'visual-01', 1505,"
                " '2026-12-03 00:00:00', 0, '2026-12-03 19:48:00', 100, 'active', 0, 0, 1, 1, '2026-12-03 00:00:00')")
            conn.executemany(
                "INSERT INTO learning_heartbeats (session_id, received_at, server_epoch, client_timestamp,"
                " heartbeat_seq, video_key, position_seconds, foreground, playing, accepted, reason,"
                " effective_delta) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                [("sess-ljx", "2026-12-03 10:00:00", 1000 + i * 5, 1000 + i * 5, i,
                  key_yuying, 1263.304807, 1, 1, 0, "position_frozen", 0) for i in range(10)],
            )
            conn.commit()
        students = [
            _manifest_student(name="黄深濠", student_id="s-huangshenhao", target=179,
                              baseline_keys=[f"BV1test{i}:P1" for i in range(179)]),
            _manifest_student(name="林嘉轩", student_id="s-linjiaxuan", target=73),
            _manifest_student(name="陈钰莹", student_id="s-chenyuying", target=44,
                              baseline_keys=["BV1test0:P1"]),
        ]
        reviews = []
        with closing(sqlite3.connect(review_db)) as conn:
            conn.row_factory = sqlite3.Row
            reviews = [dict(row) for row in conn.execute(
                "SELECT school_name, student_name, assignment_name, learning_day_key, extra_json FROM review_results"
            ).fetchall()]
        scored_yuying = _scored_episodes(students[2], reviews)
        self.assertEqual(len(scored_yuying), 1)
        watched = _watched_seconds(learning_db)
        self.assertEqual(watched["s-linjiaxuan"][key_yuying], 0.0)
        # 命令干跑 + 落盘到新文件：黄深濠 measured 0（基线保留在 basis 里），
        # 陈钰莹 measured 1，林嘉轩 measured 0。
        manifest = base / "personal_episode_lineage.json"
        manifest.write_text(json.dumps({"schema": 1, "students": students}, ensure_ascii=False), encoding="utf-8")
        out_path = base / "personal_episode_lineage_recomputed.json"
        with override_settings(REVIEW_DATABASE_PATH=review_db, PERSONAL_LINEAGE_MANIFEST_PATH=manifest):
            call_command("recompute_lineage", "--output", str(out_path))
        data = json.loads(out_path.read_text(encoding="utf-8"))
        by_name = {row["name"]: row for row in data["students"]}
        self.assertEqual(by_name["黄深濠"]["measured_completed"], 0)
        self.assertEqual(by_name["黄深濠"]["basis"], "manual_fill_20261113")
        self.assertEqual(by_name["林嘉轩"]["measured_completed"], 0)
        self.assertEqual(by_name["陈钰莹"]["measured_completed"], 1)
        self.assertFalse((base / "personal_episode_lineage.json").read_text(encoding="utf-8") == out_path.read_text(encoding="utf-8"))

    def test_watch_join_by_name(self):
        """I01-20261210：观看按谱系 name 精确匹配计时 student_id；
        谱系编码（26-XH-004）与杂码（A）都不产生观看；unmapped 只记
        已达要求时长却对不上谱系的集。"""
        from dashboard.management.commands.recompute_lineage import (
            _watched_seconds,
        )

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        review_db = base / "review_results.db"
        learning_db = base / "learning_sessions.db"
        create_review_database(review_db)
        with closing(sqlite3.connect(review_db)) as conn:
            conn.execute("ALTER TABLE review_results ADD COLUMN extra_json TEXT NOT NULL DEFAULT '{}'")
            conn.execute("ALTER TABLE review_results ADD COLUMN created_at TEXT NOT NULL DEFAULT ''")
            conn.commit()

        def vkey(idx):
            url = f"https://www.bilibili.com/video/BV1test{idx}?p=1"
            return hashlib.sha1(url.encode()).hexdigest()[:10]

        other_key = hashlib.sha1(b"https://www.bilibili.com/video/BV1other?p=1").hexdigest()[:10]
        other_key2 = hashlib.sha1(b"https://www.bilibili.com/video/BV1other2?p=1").hexdigest()[:10]
        with closing(sqlite3.connect(learning_db)) as conn:
            conn.execute(
                "CREATE TABLE learning_sessions (session_id TEXT PRIMARY KEY, student_id TEXT NOT NULL,"
                " assignment_key TEXT NOT NULL DEFAULT '', required_seconds REAL NOT NULL,"
                " server_started_at TEXT NOT NULL, effective_seconds REAL NOT NULL DEFAULT 0,"
                " last_heartbeat_at TEXT, last_heartbeat_seq INTEGER, status TEXT NOT NULL DEFAULT 'active',"
                " last_server_epoch REAL, last_client_epoch REAL, last_foreground INTEGER,"
                " last_playing INTEGER, created_at TEXT NOT NULL)")
            conn.execute(
                "CREATE TABLE learning_heartbeats (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " session_id TEXT NOT NULL, received_at TEXT NOT NULL, server_epoch REAL NOT NULL,"
                " client_timestamp REAL NOT NULL, heartbeat_seq INTEGER NOT NULL,"
                " video_key TEXT NOT NULL DEFAULT '', position_seconds REAL NOT NULL DEFAULT 0,"
                " foreground INTEGER NOT NULL, playing INTEGER NOT NULL, accepted INTEGER NOT NULL,"
                " reason TEXT NOT NULL DEFAULT '', effective_delta REAL NOT NULL DEFAULT 0,"
                " UNIQUE(session_id, heartbeat_seq))")
            conn.execute(
                "CREATE TABLE video_key_map (video_key TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '',"
                " url TEXT NOT NULL DEFAULT '', required_seconds REAL, assignment_key TEXT NOT NULL DEFAULT '',"
                " learning_day_key TEXT NOT NULL DEFAULT '', first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL)")
            # 林思名：会话 student_id 就是姓名，3×50 秒 ≥ 要求 100 秒，第 1 集算观看完成。
            conn.execute(
                "INSERT INTO learning_sessions VALUES ('sess-simin', '林思名', 'visual-01', 100,"
                " '2026-12-03 00:00:00', 0, '2026-12-03 19:48:00', 100, 'active', 0, 0, 1, 1, '2026-12-03 00:00:00')")
            # 林佩兰：会话 student_id 是杂码 A，不猜。
            conn.execute(
                "INSERT INTO learning_sessions VALUES ('sess-peilan', 'A', 'visual-01', 100,"
                " '2026-12-03 00:00:00', 0, '2026-12-03 19:48:00', 100, 'active', 0, 0, 1, 1, '2026-12-03 00:00:00')")
            # 陈钰莹：会话 student_id 是谱系编码，不 join（这正是旧 bug 的键）。
            conn.execute(
                "INSERT INTO learning_sessions VALUES ('sess-yuying', '26-XH-006', 'visual-01', 100,"
                " '2026-12-03 00:00:00', 0, '2026-12-03 19:48:00', 100, 'active', 0, 0, 1, 1, '2026-12-03 00:00:00')")
            rows = []
            seq = 0
            for sess, vk, n in (("sess-simin", vkey(1), 3), ("sess-simin", other_key, 1),
                                ("sess-simin", other_key2, 3), ("sess-peilan", vkey(1), 3),
                                ("sess-yuying", vkey(1), 3)):
                for _ in range(n):
                    seq += 1
                    rows.append((sess, "2026-12-03 10:00:00", 1000 + seq * 5, 1000 + seq * 5,
                                 seq, vk, 10.0, 1, 1, 1, "", 50.0))
            conn.executemany(
                "INSERT INTO learning_heartbeats (session_id, received_at, server_epoch, client_timestamp,"
                " heartbeat_seq, video_key, position_seconds, foreground, playing, accepted, reason,"
                " effective_delta) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                rows,
            )
            conn.commit()
        students = [
            _manifest_student(name="林思名", student_id="26-XH-004", target=2),
            _manifest_student(name="林佩兰", student_id="26-XH-005", target=2),
            _manifest_student(name="陈钰莹", student_id="26-XH-006", target=2),
        ]
        # _watched_seconds 本身仍按计时 student_id 原样汇总（不改口径），
        # 姓名映射只发生在命令的 handle 里。
        watched = _watched_seconds(learning_db)
        self.assertEqual(watched["林思名"][vkey(1)], 150.0)
        self.assertEqual(watched["A"][vkey(1)], 150.0)
        self.assertEqual(watched["26-XH-006"][vkey(1)], 150.0)
        manifest = base / "personal_episode_lineage.json"
        manifest.write_text(json.dumps({"schema": 1, "students": students}, ensure_ascii=False), encoding="utf-8")
        out_path = base / "personal_episode_lineage_recomputed.json"
        with override_settings(REVIEW_DATABASE_PATH=review_db, PERSONAL_LINEAGE_MANIFEST_PATH=manifest):
            call_command("recompute_lineage", "--output", str(out_path))
        data = json.loads(out_path.read_text(encoding="utf-8"))
        by_name = {row["name"]: row for row in data["students"]}
        self.assertEqual(by_name["林思名"]["watch_completed"], 1)
        self.assertEqual(by_name["林思名"]["measured_completed"], 1)
        self.assertEqual(by_name["林思名"]["remaining_video_count"], 1)
        self.assertEqual(by_name["林佩兰"]["watch_completed"], 0)
        self.assertEqual(by_name["林佩兰"]["measured_completed"], 0)
        self.assertEqual(by_name["陈钰莹"]["watch_completed"], 0)
        self.assertEqual(by_name["陈钰莹"]["measured_completed"], 0)
        # unmapped 只记已达标的 other_key2（150 秒），未达标的 other_key（50 秒）不列入。
        unmapped_keys = {row["video_key"] for row in data["unmapped"]}
        self.assertEqual(unmapped_keys, {other_key2})


class GroupRosterCompareTests(TestCase):
    def test_three_tables_and_same_name_different_school(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        review_db = base / "review_results.db"
        create_review_database(review_db)
        manifest = base / "personal_episode_lineage.json"
        students = [
            _manifest_student(name="离群甲", student_id="s-departed", target=44, school="新华"),
            _manifest_student(name="提醒乙", student_id="s-stale", target=44, school="新华"),
            _manifest_student(name="同名", student_id="s-same-a", target=44, school="新华"),
        ]
        manifest.write_text(json.dumps({"schema": 1, "students": students}, ensure_ascii=False), encoding="utf-8")
        add_review(review_db, student_name="提醒乙", school_name="新华",
                   checked_at=_stamp(20), updated_at=_stamp(20), score=80)
        GroupRoster.objects.create(group_name="学习群", school_name="新华", student_name="提醒乙",
                                   source="导入", spoken_evidence="新华比赛群")
        GroupRoster.objects.create(group_name="学习群", school_name="新华", student_name="未登记丙",
                                   source="导入")
        GroupRoster.objects.create(group_name="学习群", school_name="佛大", student_name="同名",
                                   source="导入")
        out_path = base / "compare.json"
        with override_settings(REVIEW_DATABASE_PATH=review_db, PERSONAL_LINEAGE_MANIFEST_PATH=manifest):
            call_command("compare_group_roster", "--output", str(out_path))
        data = json.loads(out_path.read_text(encoding="utf-8"))
        departed = [(row["school"], row["name"]) for row in data["departed_candidates"]]
        unregistered = [(row["school"], row["name"]) for row in data["unregistered"]]
        stale = [row["name"] for row in data["stale_candidates"]]
        self.assertIn(("新华", "离群甲"), departed)
        self.assertIn(("新华", "未登记丙"), unregistered)
        # 同名不同校算两个人：新华的“同名”在谱系里、群名单里只有佛大的“同名”，
        # 所以新华“同名”是离群候选，佛大“同名”是未登记——两者不能互相顶替。
        self.assertIn(("新华", "同名"), departed)
        self.assertIn(("佛大", "同名"), unregistered)
        self.assertIn("提醒乙", stale)
        self.assertEqual(
            next(row for row in data["stale_candidates"] if row["name"] == "提醒乙")["spoken_evidence"],
            "新华比赛群",
        )

    def test_import_csv_rejects_bad_rows(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        csv_path = Path(tmp.name) / "roster.csv"
        csv_path.write_text("学校,姓名,群名,来源,发言证据\n新华,张三,学习群,导入,\n,李四,学习群,导入,\n", encoding="utf-8")
        with self.assertRaises(Exception):
            call_command("import_group_roster", str(csv_path))
        self.assertEqual(GroupRoster.objects.count(), 0)
        csv_path.write_text("学校,姓名,群名,来源,发言证据\n新华,张三,学习群,导入,\n", encoding="utf-8")
        call_command("import_group_roster", str(csv_path))
        self.assertEqual(GroupRoster.objects.count(), 1)
