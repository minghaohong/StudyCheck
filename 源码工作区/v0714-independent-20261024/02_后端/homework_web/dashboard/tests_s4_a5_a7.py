"""S4 测试：A5 答案原文解析、A7 分数历史、每天可疑 10 条抽查、老师首页今日关注。"""
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path

from dashboard.review_repository import (
    ReviewRecord,
    _parse_answers,
    list_review_history,
)
from dashboard.suspicious_pick import pick_daily_suspicious
from dashboard.views.pages import _teacher_today_focus

DAY = "2026-12-07"


def _row(student, checked_at, score, max_score, assignment="A15-01"):
    return {
        "student": student,
        "checked_at": checked_at,
        "score": score,
        "max_score": max_score,
        "assignment": assignment,
    }


def _full(student, checked_at, **extra):
    row = _row(student, checked_at, 100.0, 100.0)
    row.update(extra)
    return row


class ParseAnswersTests(unittest.TestCase):
    def test_real_structure(self):
        extra = {"answers": {
            "cd9cdb3e92": {
                "video_number": 1,
                "title": "上电状态灯",
                "answers": {"S001_q1": "灯亮", "S001_q2": ""},
            },
            "x2": {"video_number": 2, "title": "蜂鸣器", "answers": {"S002_q1": "响"}},
        }}
        videos = _parse_answers(extra)
        self.assertEqual([v.video_number for v in videos], [1, 2])
        self.assertEqual(videos[0].title, "上电状态灯")
        self.assertEqual([i.question_id for i in videos[0].items], ["S001_q1", "S001_q2"])
        self.assertEqual(videos[0].items[0].text, "灯亮")
        self.assertEqual(videos[0].items[1].text, "")

    def test_dirty_video_skipped(self):
        extra = {"answers": {"bad": "not-a-dict", "good": {"video_number": 1, "title": "T", "answers": {"q1": "a"}}}}
        videos = _parse_answers(extra)
        self.assertEqual(len(videos), 1)
        self.assertEqual(videos[0].video_id, "good")

    def test_no_answers(self):
        self.assertEqual(_parse_answers({}), ())
        self.assertEqual(_parse_answers({"answers": "junk"}), ())


class ReviewHistoryTests(unittest.TestCase):
    def _make_db(self, with_columns):
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        conn = sqlite3.connect(tmp.name)
        cols = "id INTEGER PRIMARY KEY, review_result_id INTEGER, student_name TEXT, score REAL, max_score REAL, version INTEGER, content_sha256 TEXT, archived_at TEXT"
        if with_columns:
            cols += ", changed_by TEXT, change_reason TEXT"
        conn.execute(
            "CREATE TABLE review_results (id INTEGER PRIMARY KEY, school_name TEXT, student_name TEXT, "
            "assignment_name TEXT, assignment_key TEXT, learning_day_key TEXT, learning_day_label TEXT, "
            "checked_at TEXT, score REAL, max_score REAL, status TEXT, summary TEXT, issues_json TEXT, updated_at TEXT)"
        )
        conn.execute("CREATE TABLE review_history (%s)" % cols)
        conn.execute(
            "INSERT INTO review_history (review_result_id, student_name, score, max_score, version, content_sha256, archived_at, changed_by, change_reason) VALUES (1, '曾培颖', 92.0, 100.0, 19, 'abc', '2026-12-10T10:00:00+08:00', 'system:resubmission', '学生重交新版')"
            if with_columns else
            "INSERT INTO review_history (review_result_id, student_name, score, max_score, version, content_sha256, archived_at) VALUES (1, '曾培颖', 92.0, 100.0, 19, 'abc', '2026-12-10T10:00:00+08:00')"
        )
        conn.commit()
        conn.close()
        return Path(tmp.name)

    def test_history_with_columns(self):
        path = self._make_db(True)
        try:
            rows = list_review_history(path, 1)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].score, 92.0)
            self.assertEqual(rows[0].version, 19)
            self.assertEqual(rows[0].changed_by, "system:resubmission")
            self.assertEqual(list_review_history(path, 999), ())
        finally:
            path.unlink(missing_ok=True)

    def test_history_without_columns(self):
        path = self._make_db(False)
        try:
            rows = list_review_history(path, 1)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].changed_by, "")
            self.assertEqual(rows[0].change_reason, "")
        finally:
            path.unlink(missing_ok=True)

    def test_missing_table(self):
        # 老库：有 review_results、无 review_history -> 空元组（不是报错）。
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        path = Path(tmp.name)
        try:
            conn = sqlite3.connect(path)
            conn.execute(
                "CREATE TABLE review_results (id INTEGER PRIMARY KEY, school_name TEXT, student_name TEXT, "
                "assignment_name TEXT, assignment_key TEXT, learning_day_key TEXT, learning_day_label TEXT, "
                "checked_at TEXT, score REAL, max_score REAL, status TEXT, summary TEXT, issues_json TEXT, updated_at TEXT)"
            )
            conn.commit()
            conn.close()
            self.assertEqual(list_review_history(path, 1), ())
        finally:
            path.unlink(missing_ok=True)


class PickSuspiciousTests(unittest.TestCase):
    def test_chen_yuexin_first(self):
        records = [
            _full("陈跃欣", "2026-12-07T14:43:17+08:00", answer_seconds=13),
            _full("陈跃欣", "2026-12-07T14:43:35+08:00", answer_seconds=13),
            _full("陈跃欣", "2026-12-07T14:43:52+08:00", answer_seconds=13),
            _full("陈跃欣", "2026-12-07T14:44:10+08:00", answer_seconds=13),
            _full("陈跃欣", "2026-12-07T14:44:28+08:00", answer_seconds=13),
            _full("陈跃欣", "2026-12-07T14:44:40+08:00", answer_seconds=13),
            _full("陈跃欣", "2026-12-07T14:44:52+08:00", answer_seconds=13),
            _full("谢文海", "2026-12-07T21:18:36+08:00", answer_seconds=47),
            _full("谢文海", "2026-12-07T21:19:10+08:00", answer_seconds=47),
            _full("谢文海", "2026-12-07T21:20:00+08:00", answer_seconds=47),
            _full("谢文海", "2026-12-07T21:21:00+08:00", answer_seconds=47),
            _full("谢文海", "2026-12-07T21:22:00+08:00", answer_seconds=47),
            _full("谢文海", "2026-12-07T21:23:00+08:00", answer_seconds=47),
            _full("谢文海", "2026-12-07T21:24:09+08:00", answer_seconds=47),
            _full("曾岳阳", "2026-12-07T10:00:00+08:00"),
            _full("曾岳阳", "2026-12-07T10:05:00+08:00"),
            _full("曾岳阳", "2026-12-07T10:10:00+08:00"),
            _row("普通", "2026-12-07T10:00:00+08:00", 88.33, 100.0),
            _row("普通", "2026-12-07T11:00:00+08:00", 59.0, 100.0),
        ]
        picked = pick_daily_suspicious(records, DAY, limit=10)
        # 每行是一条评审记录：7 条陈跃欣（同 10 分、窗口 95 秒）占前 7，
        # 接着是 3 条谢文海（同 10 分、窗口 333 秒）。
        self.assertEqual(len(picked), 10)
        self.assertEqual([r["student"] for r in picked[:7]], ["陈跃欣"] * 7)
        self.assertEqual([r["student"] for r in picked[7:]], ["谢文海"] * 3)
        self.assertTrue(all(r["suspicious_points"] == 10 for r in picked))
        all_picked = pick_daily_suspicious(records, DAY, limit=20)
        self.assertEqual(len(all_picked), 19)
        self.assertEqual([r["student"] for r in all_picked[14:17]], ["曾岳阳"] * 3)
        self.assertEqual(pick_daily_suspicious(records, DAY, limit=10), picked)

    def test_zero_watch_and_changed(self):
        records = [
            _full("甲", "2026-12-07T10:00:00+08:00", hb_delta_sec=0.0),
            _full("乙", "2026-12-07T10:00:00+08:00", history_count=1, prev_score=70.0),
        ]
        picked = pick_daily_suspicious(records, DAY, limit=2)
        self.assertEqual(picked[0]["student"], "乙")
        self.assertIn("分数被修改", "；".join(picked[0]["suspicious_reasons"]))
        self.assertIn("0 秒", "；".join(picked[1]["suspicious_reasons"]))


class TeacherTodayFocusTests(unittest.TestCase):
    def _record(self, student, checked_at, score, max_score=100.0):
        return ReviewRecord(
            id=1, school_name="S", student_name=student,
            assignment_name="A", assignment_key="A",
            learning_day_key="D", learning_day_label="D",
            checked_at=checked_at, checked_at_display=checked_at,
            score=score, max_score=max_score, status="done",
            status_label="done", summary="", issues=(), updated_at="",
            student_id="1",
            student_self_assessment="", answers=(), grade_pending_reason="",
        )

    def test_focus(self):
        today = date(2026, 12, 10)
        records = [
            self._record("甲", "2026-12-10T09:00:00+08:00", 100.0),
            self._record("甲", "2026-12-10T09:02:00+08:00", 100.0),
            self._record("甲", "2026-12-10T09:04:00+08:00", 100.0),
            self._record("甲", "2026-12-10T09:06:00+08:00", 100.0),
            self._record("甲", "2026-12-10T09:08:00+08:00", 100.0),
            self._record("乙", "2026-12-09T09:00:00+08:00", 80.0),
            self._record("丙", "2026-12-10T10:00:00+08:00", 60.0),
        ]
        focus = _teacher_today_focus(records, today=today)
        self.assertEqual(focus["not_studied"], ["乙"])
        self.assertEqual(len(focus["suspicious"]), 1)
        self.assertEqual(focus["suspicious"][0]["student"], "甲")
        self.assertEqual(focus["suspicious"][0]["count_in_window"], 5)
        self.assertEqual(focus["today_counts"]["students"], 2)
        self.assertEqual(focus["yesterday_counts"]["students"], 1)
