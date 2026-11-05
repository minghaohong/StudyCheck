# -*- coding: utf-8 -*-
"""教师端逐卡明细与「综合进度按最新上传卡位置」口径。

验证三件事：
1. 综合进度取学生最近一次上传带来的 ``progress_marker.position_index``；
   学生补交前面的卡时，进度不会因为「完成卡数变多但位置更靠前」而算错；
2. 逐卡明细能按卡名列出 完成 / 作业 / 自查 状态，并标出最新上传的那张；
3. 没有上传记录时不做位置推断（percent 为空），不拿完成卡数冒充位置。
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
from dashboard import progress
from dashboard.tests import create_review_database

ASSIGNMENT = "Codex课程完整实施手册_V11_第1周_自由安排_20261025.md"
SCHOOL = "示例学校"
STUDENT = "张三"


def _card(number, *, completed=False, homework_status="not_started",
          homework_at="", self_check=None, self_check_at="", duration=600.0, ratio=0.0):
    return {
        "id": f"video-{number:04d}",
        "video_number": number,
        "index": number,
        "title": f"第 {number} 张卡",
        "day_key": "day01" if number <= 3 else "day02",
        "day_label": "第 1 天" if number <= 3 else "第 2 天",
        "active": True,
        "completed": completed,
        "homework_status": homework_status,
        "homework_updated_at": homework_at,
        "watch_summary": {
            "duration_seconds": duration,
            "effective_watch_ratio": ratio,
            "max_position_ratio": ratio,
            "last_event_at": homework_at,
        },
        **({"self_check_status": self_check} if self_check else {}),
        **({"self_check_updated_at": self_check_at} if self_check_at else {}),
    }


class CardProgressTest(TestCase):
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
        self.teacher = user_model.objects.create_user("card_teacher", password="ExamplePass2026!")
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.school_name = SCHOOL
        self.teacher.profile.save()

        self.url = reverse("teacher-api-card-progress")

    def _write_snapshot(self, cards, marker=None):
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
                ("key", STUDENT, SCHOOL, "hash", json.dumps(snapshot, ensure_ascii=False),
                 "2026-11-04 10:00:00", "2026-11-04 12:00:00"),
            )
            conn.commit()

    def _write_review(self, marker, checked_at="2026-11-04 12:00:00", score=90, answers=None):
        extra = {"progress_marker": marker} if marker else {}
        if answers:
            extra["answers"] = answers
        with closing(sqlite3.connect(self.review_db)) as conn:
            conn.execute(
                """
                INSERT INTO review_results
                (school_name, student_name, assignment_name, assignment_key, learning_day_key,
                 learning_day_label, checked_at, score, max_score, status, summary, issues_json,
                 updated_at, extra_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (SCHOOL, STUDENT, ASSIGNMENT, "key-1", "day02", "第 2 天", checked_at,
                 score, 100, "passed", "", "[]", checked_at, json.dumps(extra, ensure_ascii=False)),
            )
            conn.commit()

    def _get(self, **params):
        self.client.force_login(self.teacher)
        query = {"school_name": SCHOOL, "assignment_name": ASSIGNMENT}
        query.update(params)
        return self.client.get(self.url, query)

    def test_percent_follows_latest_uploaded_card_not_completed_count(self):
        """补交前面的卡会让完成卡数变多，但进度位置不能往回退。"""
        cards = [_card(number) for number in range(1, 11)]
        cards[9]["completed"] = True          # 第 10 张看完了
        cards[1]["completed"] = True          # 学生回头补看第 2 张
        marker = {
            "day_key": "day02", "day_label": "第 2 天", "video_id": "video-0010",
            "video_number": 10, "card_title": "第 10 张卡",
            "position_index": 10, "course_card_count": 10,
            "submitted_card_count": 1, "marked_at": "2026-11-04 12:00:00",
        }
        self._write_snapshot(cards)
        self._write_review(marker)

        payload = self._get().json()
        self.assertTrue(payload["ok"])
        student = payload["students"][0]
        self.assertEqual(student["position"], 10)
        self.assertEqual(student["progress_percent"], 100.0)
        self.assertEqual(student["summary"]["completed"], 2, "完成卡数仍然如实统计，只是不拿它当进度")

    def test_marker_from_review_record_wins_over_stale_profile_marker(self):
        """提交记录里的位置比云档案里的旧位置新，必须以后上传的为准。"""
        cards = [_card(number) for number in range(1, 6)]
        self._write_snapshot(cards, marker={
            "day_key": "day01", "video_id": "video-0002", "video_number": 2,
            "position_index": 2, "course_card_count": 5,
            "marked_at": "2026-11-03 09:00:00",
        })
        self._write_review({
            "day_key": "day01", "video_id": "video-0005", "video_number": 5,
            "position_index": 5, "course_card_count": 5,
            "marked_at": "2026-11-04 12:00:00",
        })

        student = self._get().json()["students"][0]
        self.assertEqual(student["position"], 5)
        self.assertEqual(student["learning_day_key"], "day02")
        self.assertTrue(student["submitted"])

    def test_cards_carry_completion_homework_and_self_check_state(self):
        cards = [
            _card(1, completed=True, homework_status="saved",
                  homework_at="2026-11-04 10:00:00", self_check="checked",
                  self_check_at="2026-11-04 11:00:00", ratio=1.0),
            # 自查后改了答案：时间早于保存时间，必须是 stale 而不是 checked
            _card(2, homework_status="saved", homework_at="2026-11-04 11:30:00",
                  self_check="checked", self_check_at="2026-11-04 11:00:00"),
            _card(3),
        ]
        self._write_snapshot(cards)

        payload = self._get().json()
        student = payload["students"][0]
        by_number = {card["video_number"]: card for card in student["cards"]}
        self.assertEqual(by_number[1]["self_check_status"], "checked")
        self.assertEqual(by_number[2]["self_check_status"], "stale")
        self.assertEqual(by_number[3]["self_check_status"], "unchecked")
        self.assertEqual(student["summary"]["self_checked"], 1)
        self.assertEqual(student["summary"]["self_check_stale"], 1)

    def test_latest_uploaded_card_is_flagged(self):
        cards = [_card(number) for number in range(1, 5)]
        self._write_snapshot(cards)
        self._write_review({
            "video_id": "video-0004", "video_number": 4,
            "position_index": 4, "course_card_count": 4,
            "marked_at": "2026-11-04 12:00:00",
        })
        student = self._get().json()["students"][0]
        flagged = [card["video_number"] for card in student["cards"] if card["is_latest_uploaded"]]
        self.assertEqual(flagged, [4])

    def test_no_upload_means_no_position_inference(self):
        """只有本地进度、没有任何上传记录时，不能把完成卡数当成位置。"""
        cards = [_card(1, completed=True), _card(2, completed=True), _card(3)]
        self._write_snapshot(cards)

        student = self._get().json()["students"][0]
        self.assertFalse(student["submitted"])
        self.assertIsNone(student["position"])
        self.assertIsNone(student["progress_percent"])
        self.assertEqual(student["summary"]["completed"], 2)

    def test_seen_progress_uses_position_basis(self):
        video = {
            "status": "synced", "total": 10, "completed": 2,
            "progress_percent": 40.0, "progress_basis": "latest_uploaded_card",
            "position": 4, "position_total": 10,
            "progress_marker": {"video_id": "video-0004"},
        }
        seen = progress._seen_progress(video)
        self.assertEqual(seen["basis"], "latest_uploaded_card")
        self.assertEqual(seen["done"], 4)
        self.assertEqual(seen["total"], 10)
        self.assertEqual(seen["completed_cards"], 2)
        self.assertEqual(seen["percent"], 40.0)

    def test_page_renders_cards_for_teacher(self):
        cards = [_card(1, completed=True, homework_status="saved",
                       homework_at="2026-11-04 10:00:00", self_check="checked",
                       self_check_at="2026-11-04 11:00:00", ratio=1.0), _card(2)]
        self._write_snapshot(cards)
        self._write_review({
            "video_id": "video-0002", "video_number": 2,
            "position_index": 2, "course_card_count": 2,
            "marked_at": "2026-11-04 12:00:00",
        })

        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-card-progress"),
                                   {"school_name": SCHOOL, "assignment_name": ASSIGNMENT})

        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8")
        self.assertIn(STUDENT, body)
        self.assertIn("综合进度 第 2 / 2 集", body)
        self.assertIn("已自查", body)
        self.assertIn("最新上传", body)

    def test_page_rejects_student_role(self):
        user_model = get_user_model()
        student = user_model.objects.create_user("card_student", password="ExamplePass2026!")
        student.profile.role = Profile.Role.STUDENT
        student.profile.school_name = SCHOOL
        student.profile.student_name = STUDENT
        student.profile.save()

        self.client.force_login(student)
        response = self.client.get(reverse("teacher-card-progress"))
        self.assertIn(response.status_code, (302, 403))

    def test_page_limits_cards_but_export_keeps_all(self):
        """121 张卡的班级：页面默认只渲染前 40 张，导出与接口给全量。"""
        cards = [_card(number) for number in range(1, 51)]
        self._write_snapshot(cards)

        self.client.force_login(self.teacher)
        limited = self.client.get(reverse("teacher-card-progress"),
                                  {"school_name": SCHOOL, "assignment_name": ASSIGNMENT})
        self.assertEqual(len(limited.context["payload"]["students"][0]["cards"]), 40)
        self.assertTrue(limited.context["payload"]["students"][0]["cards_truncated"])

        full = self.client.get(reverse("teacher-card-progress"),
                               {"school_name": SCHOOL, "assignment_name": ASSIGNMENT, "cards": "all"})
        self.assertEqual(len(full.context["payload"]["students"][0]["cards"]), 50)

        api = self.client.get(reverse("teacher-api-card-progress"),
                              {"school_name": SCHOOL, "assignment_name": ASSIGNMENT}).json()
        self.assertEqual(len(api["students"][0]["cards"]), 50, "接口默认给全量，便于外部对账")

    def test_csv_export_contains_every_card(self):
        import csv
        import io

        cards = [_card(number, completed=(number == 1)) for number in range(1, 4)]
        self._write_snapshot(cards)
        self._write_review({
            "video_id": "video-0003", "video_number": 3,
            "position_index": 3, "course_card_count": 3,
            "marked_at": "2026-11-04 12:00:00",
        })

        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-card-progress-csv"),
                                   {"school_name": SCHOOL, "assignment_name": ASSIGNMENT})

        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response["Content-Type"])
        self.assertIn("attachment", response["Content-Disposition"])
        text = response.content.decode("utf-8-sig")
        rows = list(csv.reader(io.StringIO(text)))
        self.assertEqual(rows[0][0], "学校")
        self.assertEqual(len(rows), 1 + 3, "表头 + 每张卡一行")
        names = {row[3] for row in rows[1:]}
        self.assertEqual(names, {"第 1 张卡", "第 2 张卡", "第 3 张卡"})
        latest = [row for row in rows[1:] if row[12] == "是"]
        self.assertEqual(latest[0][3], "第 3 张卡", "最新上传要在导出里能看出来")

    def test_cards_show_student_answers_and_score(self):
        """教师端要能直接看到「答了什么、得了几分」，而不是只有「已提交」。"""
        cards = [_card(1), _card(2)]
        self._write_snapshot(cards)
        self._write_review(
            {"video_id": "video-0001", "video_number": 1,
             "position_index": 1, "course_card_count": 2,
             "marked_at": "2026-11-04 12:00:00"},
            score=88,
            answers={"video-0001": {
                "video_number": 1, "title": "第 1 张卡",
                "answers": {"question_1": "电阻限制电流大小"},
                "attachments": [{"field": "question_1", "name": "a.png", "size": 10}],
            }},
        )

        student = self._get().json()["students"][0]

        self.assertEqual(student["latest_score"], 88)
        self.assertEqual(student["latest_max_score"], 100)
        card = next(item for item in student["cards"] if item["video_number"] == 1)
        self.assertEqual(card["answers"]["question_1"], "电阻限制电流大小")
        self.assertEqual(card["answer_attachments"][0]["name"], "a.png")
        other = next(item for item in student["cards"] if item["video_number"] == 2)
        self.assertEqual(other["answers"], {}, "没提交的卡不能借用别人的答案")
