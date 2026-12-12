# -*- coding: utf-8 -*-
"""Teacher analytics hotfix regression: score=None must not 500.

Production review_results has 20 needs_manual_review rows with score=NULL,
max_score=100. analytics.percent_of returns None for them and the timeline
keeps (date, None); reports.build_risks compared None < 60.0 at line 223,
500ing /teacher/analytics/ (same family as the 080 teacher-home fix).

Pending review is not a low score: the low-streak rule looks at the last
two scored submissions only.

Run: DJANGO_DEBUG=true python manage.py test dashboard.tests_analytics_none_score
"""
from __future__ import annotations

import json
import sqlite3
import tempfile
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard.analytics import build_analytics
from dashboard.reports import build_risks

SCHOOL = "Example School"
TODAY = date(2026, 12, 13)


def _student(name, submit_count):
    return {"school": SCHOOL, "name": name, "submitted": True,
            "submit_count": submit_count}


def _low_streak_names(risks):
    row = next(item for item in risks if item["code"] == "low_streak")
    return [item["name"] for item in row["students"]]


class BuildRisksNoneScoreTests(TestCase):
    def test_pending_latest_does_not_crash_or_flag(self):
        risks = build_risks(
            [_student("student-a", 2)],
            timelines={(SCHOOL, "student-a"): [
                (date(2026, 12, 10), 80.0),
                (date(2026, 12, 11), 90.0),
                (date(2026, 12, 12), None),
            ]},
            today=TODAY,
        )
        self.assertEqual(_low_streak_names(risks), [])

    def test_pending_latest_still_flags_two_scored_lows(self):
        risks = build_risks(
            [_student("student-b", 2)],
            timelines={(SCHOOL, "student-b"): [
                (date(2026, 12, 10), 50.0),
                (date(2026, 12, 11), 55.0),
                (date(2026, 12, 12), None),
            ]},
            today=TODAY,
        )
        self.assertEqual(_low_streak_names(risks), ["student-b"])
        row = next(item for item in risks if item["code"] == "low_streak")
        self.assertIn("50.0 / 55.0", row["students"][0]["detail"])

    def test_same_day_none_in_timeline_sort(self):
        risks = build_risks(
            [_student("student-c", 2)],
            timelines={(SCHOOL, "student-c"): [
                (date(2026, 12, 12), None),
                (date(2026, 12, 12), 50.0),
                (date(2026, 12, 12), 55.0),
            ]},
            today=TODAY,
        )
        self.assertEqual(_low_streak_names(risks), ["student-c"])

    def test_all_pending_no_low_streak(self):
        risks = build_risks(
            [_student("student-d", 2)],
            timelines={(SCHOOL, "student-d"): [
                (date(2026, 12, 11), None),
                (date(2026, 12, 12), None),
            ]},
            today=TODAY,
        )
        self.assertEqual(_low_streak_names(risks), [])


def _stamp(days_ago):
    return (date.today() - timedelta(days=days_ago)).isoformat() + " 10:00:00"


def _create_review_db(path):
    rows = []
    for name, scores in (("low-student", (50, 55, None)),
                         ("ok-student", (80, 90, None))):
        for index, score in enumerate(scores):
            rows.append((
                SCHOOL, name, "Optics", "optics-01",
                "day0%d" % (index + 1), "Day %d" % (index + 1),
                _stamp(3 - index), score, 100,
                "needs_manual_review" if score is None else "passed",
                "summary", "[]", _stamp(3 - index),
            ))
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
                max_score REAL,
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
            """
            CREATE TABLE review_attachments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                review_result_id INTEGER NOT NULL,
                upload_id TEXT NOT NULL,
                original_name TEXT NOT NULL,
                stored_name TEXT NOT NULL,
                content_type TEXT NOT NULL,
                size_bytes INTEGER NOT NULL,
                sha256 TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.executemany(
            """
            INSERT INTO review_results (
                school_name, student_name, assignment_name, assignment_key,
                learning_day_key, learning_day_label, checked_at, score,
                max_score, status, summary, issues_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        conn.commit()


class TeacherAnalyticsNoneScorePageTests(TestCase):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        db_path = Path(self.tmp.name) / "review_results.sqlite3"
        _create_review_db(db_path)
        files_dir = Path(self.tmp.name) / "files"
        files_dir.mkdir()
        ctx = self.settings(
            REVIEW_DATABASE_PATH=db_path,
            SUBMISSION_FILES_DIR=files_dir,
        )
        ctx.enable()
        self.addCleanup(ctx.disable)
        self.teacher = get_user_model().objects.create_user(
            "analytics_teacher", password="Analytics-086-pass!"
        )
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))

    def test_build_analytics_with_pending_rows(self):
        context = build_analytics()
        self.assertEqual(context["summary"]["pending_review_count"], 2)
        self.assertEqual(_low_streak_names(context["risks"]), ["low-student"])

    def test_teacher_analytics_200_with_pending_rows(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-analytics"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            _low_streak_names(response.context["risks"]), ["low-student"]
        )
