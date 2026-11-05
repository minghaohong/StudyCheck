# -*- coding: utf-8 -*-
"""教师端进度校准：以学生上报的「第几集 / 共几集」为准。

背景：早期把学生私下看完的视频也导入了后台，进度因此很乱。现在每次上传作业
都带两个数——全部多少集、这次交的是第几集——后台以此校准：

1. 后台没有这几集的记录，也按上报算（student_ahead）；
2. 后台有更靠前的历史记录，不用它提高进度，只标差异（backend_ahead）；
3. 补交前面的卡不倒退（取历史最高位置，并标 is_backfill）；
4. 上报值自相矛盾（第几集 > 总集数）标 needs_review，不拿它算百分比。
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

ASSIGNMENT = "Codex课程完整实施手册_V11_第1周_自由安排_20261025.md"
SCHOOL = "示例学校"
STUDENT = "张三"


def _card(number, *, completed=False):
    return {
        "id": f"video-{number:04d}",
        "video_number": number,
        "index": number,
        "title": f"第 {number} 张卡",
        "day_key": "day01" if number <= 3 else "day02",
        "day_label": "第 1 天" if number <= 3 else "第 2 天",
        "active": True,
        "completed": completed,
        "homework_status": "saved" if completed else "not_started",
        "watch_summary": {
            "duration_seconds": 600.0,
            "effective_watch_ratio": 1.0 if completed else 0.0,
            "max_position_ratio": 1.0 if completed else 0.0,
        },
    }


def _marker(episode, total, *, at="2026-11-04 12:00:00", day_key="day03", title="第 9 张卡"):
    return {
        "marker_version": 2,
        "day_key": day_key,
        "day_label": "第 3 天",
        "video_id": f"video-{episode:04d}",
        "video_number": episode,
        "card_title": title,
        "submitted_episode": episode,
        "total_episodes": total,
        "position_index": episode,
        "course_card_count": total,
        "submitted_card_count": 1,
        "marked_at": at,
    }


class CardProgressCalibrationTest(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.review_db = Path(self.tmp.name) / "review_results.sqlite3"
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
        self.teacher = user_model.objects.create_user("calib_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.school_name = SCHOOL
        self.teacher.profile.save()

    # ---- 夹具 ----------------------------------------------------------

    def _write_snapshot(self, cards, *, student=STUDENT, marker=None):
        course = {
            "markdown_path": str(Path(self.tmp.name) / ASSIGNMENT),
            "updated_at": "2026-11-04 12:00:00",
            "items": {card["id"]: card for card in cards},
        }
        if marker is not None:
            course["last_progress_marker"] = marker
        snapshot = {"progress": {"courses": {"course-key": course}}}
        with closing(sqlite3.connect(self.review_db)) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO student_cloud_profiles "
                "(identity_key, student_name, school_name, recovery_code_hash, snapshot_json, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (f"key-{student}", student, SCHOOL, "hash",
                 json.dumps(snapshot, ensure_ascii=False),
                 "2026-11-04 10:00:00", "2026-11-04 12:00:00"),
            )
            conn.commit()

    def _write_review(self, marker, *, at="2026-11-04 12:00:00", student=STUDENT):
        extra = {"progress_marker": marker} if marker else {}
        with closing(sqlite3.connect(self.review_db)) as conn:
            conn.execute(
                """
                INSERT INTO review_results
                (school_name, student_name, assignment_name, assignment_key, learning_day_key,
                 learning_day_label, checked_at, score, max_score, status, summary, issues_json,
                 updated_at, extra_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (SCHOOL, student, ASSIGNMENT, "key-1", "day03", "第 3 天", at,
                 90, 100, "passed", "", "[]", at, json.dumps(extra, ensure_ascii=False)),
            )
            conn.commit()

    def _student(self, **params):
        self.client.force_login(self.teacher)
        query = {"school_name": SCHOOL, "assignment_name": ASSIGNMENT}
        query.update(params)
        payload = self.client.get(reverse("teacher-api-card-progress"), query).json()
        students = payload["students"]
        assert students, f"没有学生数据：{payload}"
        return students[0]

    # ---- 用例 ----------------------------------------------------------

    def test_student_reported_episode_wins_even_if_backend_lacks_records(self):
        """学生交第 9 集，后台只有 3 张卡的记录：照样算第 9 集。"""
        self._write_snapshot([_card(1, completed=True), _card(2), _card(3)])
        self._write_review(_marker(9, 121))

        student = self._student()

        calibration = student["calibration"]
        self.assertEqual(calibration["episode"], 9)
        self.assertEqual(calibration["total_episodes"], 121)
        self.assertEqual(calibration["percent"], 7.4)
        self.assertEqual(calibration["status"], "student_ahead")
        self.assertEqual(calibration["difference"], 1 - 9)
        self.assertEqual(student["position"], 9)
        self.assertEqual(student["progress_percent"], 7.4)

    def test_backfill_older_card_does_not_roll_progress_back(self):
        """先交第 9 集，之后回头补交第 3 集：进度保持第 9 集。"""
        self._write_snapshot([_card(1), _card(2), _card(3), _card(9, completed=True)])
        self._write_review(_marker(9, 121, at="2026-11-04 12:00:00"))
        self._write_review(_marker(3, 121, at="2026-11-05 09:00:00", title="第 3 张卡"))

        student = self._student()

        calibration = student["calibration"]
        self.assertEqual(calibration["episode"], 9, "补交旧卡不能让进度倒退")
        self.assertEqual(calibration["reported_latest_episode"], 3, "最近一次上报要如实显示")
        self.assertTrue(calibration["is_backfill"])
        self.assertEqual(calibration["report_count"], 2)

    def test_backend_ahead_is_flagged_but_not_used(self):
        """后台导入了 12 张完成记录，学生只报到第 9 集：进度仍按上报。"""
        cards = [_card(number, completed=True) for number in range(1, 13)]
        self._write_snapshot(cards)
        self._write_review(_marker(9, 121))

        student = self._student()

        calibration = student["calibration"]
        self.assertEqual(calibration["episode"], 9)
        self.assertEqual(calibration["backend_completed"], 12)
        self.assertEqual(calibration["difference"], 3)
        self.assertEqual(calibration["status"], "backend_ahead")
        self.assertEqual(student["progress_percent"], 7.4, "历史导入记录不能把进度抬高")

    def test_episode_beyond_total_is_flagged_for_review(self):
        """第几集超过总集数：标待核对，不给出虚高百分比。"""
        self._write_snapshot([_card(1)])
        marker = _marker(200, 121)
        marker["issues"] = ["episode_exceeds_total"]
        self._write_review(marker)

        student = self._student()

        self.assertEqual(student["calibration"]["status"], "needs_review")
        self.assertIn("episode_exceeds_total", student["calibration"]["issues"])

    def test_legacy_marker_without_new_fields_still_calibrates(self):
        """老提交只有 position_index / course_card_count，按同义字段读。"""
        self._write_snapshot([_card(1)])
        self._write_review({
            "video_id": "video-0005", "video_number": 5,
            "position_index": 5, "course_card_count": 40,
            "marked_at": "2026-11-04 12:00:00",
        })

        student = self._student()

        self.assertEqual(student["calibration"]["episode"], 5)
        self.assertEqual(student["calibration"]["total_episodes"], 40)
        self.assertEqual(student["calibration"]["percent"], 12.5)

    def test_no_report_falls_back_to_profile_marker(self):
        """没有提交记录时用云档案里的位置，而不是按完成卡数猜。"""
        self._write_snapshot([_card(1, completed=True), _card(2, completed=True)], marker=_marker(2, 2))

        student = self._student()

        self.assertEqual(student["position"], 2)
        self.assertEqual(student["calibration"]["status"], "aligned")

    def test_total_episodes_change_follows_the_latest_report(self):
        """同一集数报过两次、总集数变了（课程加集）：取较晚那次的总集数。"""
        self._write_snapshot([_card(1)])
        self._write_review(_marker(9, 121, at="2026-11-04 12:00:00"))
        self._write_review(_marker(9, 130, at="2026-11-06 12:00:00"))

        student = self._student()

        self.assertEqual(student["calibration"]["total_episodes"], 130)
        self.assertEqual(student["calibration"]["percent"], 6.9)

    def test_csv_exports_calibration_columns(self):
        """导出要带上报值、校准状态与差异，方便离线核对。"""
        import csv
        import io

        self._write_snapshot([_card(1)])
        self._write_review(_marker(9, 121))

        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-card-progress-csv"),
                                   {"school_name": SCHOOL, "assignment_name": ASSIGNMENT})

        rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
        header = rows[0]
        for column in ("上报第几集", "上报共几集", "校准状态", "后台已完成卡数", "与后台差异"):
            self.assertIn(column, header)
        data = dict(zip(header, rows[1]))
        self.assertEqual(data["上报第几集"], "9")
        self.assertEqual(data["上报共几集"], "121")
        self.assertEqual(data["校准状态"], "student_ahead")
        self.assertEqual(data["与后台差异"], "-9", "后台一张都没完成，差 9 集")

    def test_page_shows_calibration_badges(self):
        """页面要写清「后台缺记录 · 已按上报校准」，不能只给一个百分比。"""
        self._write_snapshot([_card(1), _card(2)])
        self._write_review(_marker(9, 121))

        self.client.force_login(self.teacher)
        body = self.client.get(reverse("teacher-card-progress"),
                               {"school_name": SCHOOL, "assignment_name": ASSIGNMENT}).content.decode("utf-8")

        self.assertIn("综合进度 第 9 / 121 集", body)
        self.assertIn("后台缺记录 · 已按上报校准", body)
        self.assertIn("最近上报：第 9 集 / 共 121 集", body)

    def test_page_marks_backfill(self):
        self._write_snapshot([_card(1), _card(9, completed=True)])
        self._write_review(_marker(9, 121, at="2026-11-04 12:00:00"))
        self._write_review(_marker(3, 121, at="2026-11-05 09:00:00"))

        self.client.force_login(self.teacher)
        body = self.client.get(reverse("teacher-card-progress"),
                               {"school_name": SCHOOL, "assignment_name": ASSIGNMENT}).content.decode("utf-8")

        self.assertIn("本次是补交第 3 集，进度保持第 9 集", body)
