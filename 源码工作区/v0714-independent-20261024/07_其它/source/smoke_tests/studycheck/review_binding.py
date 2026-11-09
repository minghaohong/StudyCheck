from __future__ import annotations

import tempfile
import gc
from pathlib import Path
import sqlite3

from storage import submission_store


def test_review_hash_ignores_live_playback_but_detects_homework_changes(tmp_path: Path) -> None:
    day_dir = tmp_path / "Day01"
    homework_dir = day_dir / "Video001" / "homework"
    homework_dir.mkdir(parents=True)
    homework = homework_dir / "student_work.json"
    watch_log = day_dir / "Video001" / "watch_log.json"
    task_json = day_dir / "Video001" / "task.json"
    homework.write_text('{"answers":{"q1":"初稿"}}', encoding="utf-8")
    watch_log.write_text('{"summary":{"effective_watch_seconds":10}}', encoding="utf-8")
    task_json.write_text('{"watch_summary":{"effective_watch_seconds":10}}', encoding="utf-8")

    original = submission_store.review_content_sha256(day_dir)
    watch_log.write_text('{"summary":{"effective_watch_seconds":20}}', encoding="utf-8")
    task_json.write_text('{"watch_summary":{"effective_watch_seconds":20}}', encoding="utf-8")
    assert submission_store.review_content_sha256(day_dir) == original

    homework.write_text('{"answers":{"q1":"修改稿"}}', encoding="utf-8")
    assert submission_store.review_content_sha256(day_dir) != original


def main() -> int:
    with tempfile.TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        db_path = root / "studycheck.db"
        submission_store.init_db(db_path, lambda: root.mkdir(parents=True, exist_ok=True))

        first = submission_store.reserve_review_attempt(
            db_path,
            student_id="student-1",
            assignment_name="assignment-1",
            source_path=str(root / "work"),
            content_sha256="hash-v1",
            now_text="2026-10-07 10:00:00",
        )
        assert first["submission_version"] == 1
        assert submission_store.is_current_review_attempt(db_path, first)

        second = submission_store.reserve_review_attempt(
            db_path,
            student_id="student-1",
            assignment_name="assignment-1",
            source_path=str(root / "work"),
            content_sha256="hash-v2",
            now_text="2026-10-07 10:01:00",
        )
        # A failed/stale review has not reached the server, so retry the same
        # version instead of creating a gap that the backend rejects.
        assert second["submission_version"] == 1
        assert second["attempt_id"] != first["attempt_id"]
        assert not submission_store.is_current_review_attempt(db_path, first)
        assert submission_store.is_current_review_attempt(db_path, second)

        submission_store.save_submission(
            db_path,
            {
                "id": "accepted-v1", "student_name": "Student", "student_id": "student-1",
                "class_name": "", "school_name": "School", "assignment_name": "assignment-1",
                "source_path": str(root / "work"), "status": "submitted",
                "self_check_json": '{"submission_version": 1}',
                "created_at": "2026-10-07 10:02:00", "updated_at": "2026-10-07 10:02:00",
            },
        )
        third = submission_store.reserve_review_attempt(
            db_path,
            student_id="student-1", assignment_name="assignment-1",
            source_path=str(root / "work"), content_sha256="hash-v3",
            now_text="2026-10-07 10:03:00",
        )
        assert third["submission_version"] == 2

        other_scope = submission_store.reserve_review_attempt(
            db_path,
            student_id="student-2",
            assignment_name="assignment-1",
            source_path=str(root / "work"),
            content_sha256="hash-v1",
            now_text="2026-10-07 10:02:00",
        )
        assert other_scope["submission_version"] == 1
        assert submission_store.is_current_review_attempt(db_path, other_scope)
        # Python 3.14 on Windows may defer finalizing sqlite connections opened by
        # legacy helpers; collect before TemporaryDirectory removes the database.
        gc.collect()
    return 0


def test_review_binding() -> None:
    assert main() == 0


def test_review_binding_migrates_legacy_database_on_first_use(tmp_path: Path) -> None:
    db_path = tmp_path / "homework.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE submissions (
                id TEXT PRIMARY KEY, student_name TEXT NOT NULL,
                student_id TEXT NOT NULL, class_name TEXT NOT NULL,
                assignment_name TEXT NOT NULL, source_path TEXT NOT NULL,
                zip_path TEXT, package_size INTEGER, package_sha256 TEXT,
                status TEXT NOT NULL, self_check_json TEXT,
                teacher_check_json TEXT, teacher_note TEXT,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            )
            """
        )

    binding = submission_store.reserve_review_attempt(
        db_path,
        student_id="legacy-student",
        assignment_name="legacy-assignment",
        source_path=str(tmp_path / "work"),
        content_sha256="legacy-hash",
        now_text="2026-10-09 22:30:00",
    )

    assert binding["submission_version"] == 1
    assert submission_store.is_current_review_attempt(db_path, binding)
    with sqlite3.connect(db_path) as conn:
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_attempts'"
        ).fetchone()
