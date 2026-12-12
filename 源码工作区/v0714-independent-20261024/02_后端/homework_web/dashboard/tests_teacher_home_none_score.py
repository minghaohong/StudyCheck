# -*- coding: utf-8 -*-
"""Teacher home hotfix regression: score=None must not 500 /teacher/.

Production review_results has nullable score; needs_manual_review rows
carry score=NULL with max_score=100 (20 rows from 2026-12-12 20:00).
_teacher_overview_metrics multiplied 100 * item.score guarded only by
max_score, raising TypeError and 500ing the teacher home page.

Run: DJANGO_DEBUG=true python -m pytest dashboard/tests_teacher_home_none_score.py -q
"""
from __future__ import annotations

import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from dashboard.views.pages import _teacher_overview_metrics


def _record(score, max_score, status="passed", student="student-a"):
    return SimpleNamespace(
        school_name="Example School",
        student_name=student,
        assignment_key="optics-01",
        assignment_name="Optics",
        status=status,
        score=score,
        max_score=max_score,
    )


class TeacherOverviewMetricsNoneScoreTests(TestCase):
    def test_none_score_excluded_from_average(self):
        records = [
            _record(80, 100),
            _record(None, 100, status="needs_manual_review", student="student-b"),
            _record(None, None, status="needs_manual_review", student="student-c"),
            _record(50, 0, student="student-d"),
        ]
        metrics = _teacher_overview_metrics(records)
        self.assertEqual(metrics["submissions"], 4)
        self.assertEqual(metrics["attention"], 2)
        self.assertEqual(metrics["average_score"], 80.0)

    def test_all_none_scores_average_is_none(self):
        records = [_record(None, 100, status="needs_manual_review")]
        metrics = _teacher_overview_metrics(records)
        self.assertIsNone(metrics["average_score"])


def _create_nullable_review_db(path: Path) -> None:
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
        rows = [
            ("Example School", "student-a", "Optics", "optics-01", "day-1",
             "Day 1", "2026-12-12T20:00:00+08:00", None, 100,
             "needs_manual_review", "waiting", "[]",
             "2026-12-12T20:00:00+08:00"),
            ("Example School", "student-b", "Optics", "optics-01", "day-1",
             "Day 1", "2026-12-12T20:01:00+08:00", 90, 100,
             "passed", "ok", "[]", "2026-12-12T20:01:00+08:00"),
        ]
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


class TeacherHomeNoneScorePageTests(TestCase):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        db_path = Path(self.tmp.name) / "review_results.sqlite3"
        _create_nullable_review_db(db_path)
        files_dir = Path(self.tmp.name) / "files"
        files_dir.mkdir()
        ctx = self.settings(
            REVIEW_DATABASE_PATH=db_path,
            SUBMISSION_FILES_DIR=files_dir,
        )
        ctx.enable()
        self.addCleanup(ctx.disable)
        self.teacher = get_user_model().objects.create_user(
            "hotfix_teacher", password="hotfix-pass-080"
        )
        self.teacher.profile.role = Profile.Role.TEACHER
        self.teacher.profile.save(update_fields=("role",))

    def test_teacher_home_200_with_none_score_row(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("teacher-dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["data_error"])
        metrics = response.context["overview_metrics"]
        self.assertEqual(metrics["submissions"], 2)
        self.assertEqual(metrics["attention"], 1)
        self.assertEqual(metrics["average_score"], 90.0)
