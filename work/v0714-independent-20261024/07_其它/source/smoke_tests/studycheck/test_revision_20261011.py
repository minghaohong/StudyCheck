from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

import pytest

from services.codex_input_index import build_input_index
from services.playback_service import PlaybackSessionStore, answer_window_seconds
from workflows import runtime_context, submit_review


def test_answer_retries_reuse_original_twenty_minute_window(tmp_path: Path):
    store = PlaybackSessionStore(tmp_path / "sessions.json")
    identity = {"markdown_path": str(tmp_path / "task.md"), "video_id": "video-1"}
    first = store.create_learning_session(identity)
    store.remember("first", first)
    retry = store.create_learning_session(identity)
    assert retry["learning_session_started_at"] == first["learning_session_started_at"]
    assert retry["learning_session_expires_at"] == first["learning_session_expires_at"]
    assert retry["learning_session_duration_seconds"] == 20 * 60


def test_answer_window_defaults_to_twenty_and_accepts_explicit_forty_minutes(tmp_path: Path):
    default_md = tmp_path / "default.md"
    default_md.write_text("# 作业\n视频时长 40 分钟（不是作答时限）", encoding="utf-8")
    configured_md = tmp_path / "configured.md"
    configured_md.write_text("# 作业\n- 作答时限：40分钟\n", encoding="utf-8")
    assert answer_window_seconds(default_md) == 20 * 60
    assert answer_window_seconds(configured_md) == 40 * 60


def test_videos_share_window_within_day_but_new_day_gets_own_window(tmp_path: Path):
    store = PlaybackSessionStore(tmp_path / "sessions.json")
    markdown = str(tmp_path / "task.md")
    first = store.create_learning_session({
        "markdown_path": markdown,
        "video_id": "video-1",
        "day_key": "day01",
        "learning_session_duration_seconds": 40 * 60,
    })
    store.remember("first-token-123456", first)
    second_video = store.create_learning_session({
        "markdown_path": markdown,
        "video_id": "video-2",
        "day_key": "day01",
        "learning_session_duration_seconds": 20 * 60,
    })
    assert second_video["learning_session_started_at"] == first["learning_session_started_at"]
    assert second_video["learning_session_expires_at"] == first["learning_session_expires_at"]
    assert second_video["learning_session_duration_seconds"] == 40 * 60
    next_day = store.create_learning_session({
        "markdown_path": markdown,
        "video_id": "video-3",
        "day_key": "day02",
        "learning_session_duration_seconds": 20 * 60,
    })
    assert next_day["learning_session_started_at"] >= first["learning_session_started_at"]
    assert next_day["learning_session_expires_at"] != first["learning_session_expires_at"]
    assert next_day["learning_session_duration_seconds"] == 20 * 60


def test_expired_window_blocks_codex_self_check_without_reset(tmp_path: Path, monkeypatch):
    markdown = tmp_path / "task.md"
    markdown.write_text("task", encoding="utf-8")
    monkeypatch.setattr(runtime_context, "DATA_DIR", tmp_path)
    (tmp_path / "playback_sessions.json").write_text(
        json.dumps({"sessions": {"one": {
            "markdown_path": str(markdown), "video_id": "v1",
            "learning_session_started_at": time.time() - 1300,
            "learning_session_expires_at": time.time() - 100,
            "learning_session_duration_seconds": 20 * 60,
        }}}), encoding="utf-8",
    )
    with pytest.raises(ValueError, match="20分钟"):
        submit_review.ensure_learning_window_open({"learning_md_path": str(markdown)})


def test_student_and_reference_images_have_explicit_question_roles(tmp_path: Path):
    homework = tmp_path / "homework"
    attachments = homework / "attachments"
    attachments.mkdir(parents=True)
    student_image = attachments / "q1.png"
    student_image.write_bytes(b"\x89PNG\r\n\x1a\n")
    (homework / "answer.json").write_text(json.dumps({
        "homework_fields": [{"key": "q1", "label": "图形证明题"}],
        "attachments": {"q1": [{"saved_path": "attachments/q1.png", "file_name": "q1.png"}]},
    }, ensure_ascii=False), encoding="utf-8")
    reference = tmp_path / "reference.png"
    reference.write_bytes(b"\x89PNG\r\n\x1a\n")
    markdown = tmp_path / "task.md"
    markdown.write_text("![第一题标准图](reference.png)", encoding="utf-8")
    result = build_input_index(
        tmp_path, {"learning_md_path": str(markdown)}, reports_dir=tmp_path / "reports"
    )
    assert {item["role"] for item in result["image_evidence"]} == {"学生答案附件", "教师参考图片"}
    assert len(result["image_paths"]) == 2
    assert "不得仅凭文字" not in result["text"]  # This rule belongs to the Codex prompt, not student data.
    assert "图形证明题" in result["text"]


def test_receiver_reads_composite_teacher_score_from_new_and_old_schema(tmp_path: Path, receiver_module):
    database = tmp_path / "feedback.db"
    with sqlite3.connect(database) as conn:
        conn.executescript("""
        CREATE TABLE dashboard_teacherfeedback(
          id INTEGER PRIMARY KEY, review_record_id INTEGER, submission_id TEXT,
          decision TEXT, override_status TEXT, comment TEXT, created_at TEXT,
          reviewer_id INTEGER, teacher_score REAL, ai_weight_percent INTEGER, final_score REAL
        );
        CREATE TABLE auth_user(id INTEGER PRIMARY KEY, username TEXT);
        INSERT INTO auth_user VALUES(1, 'teacher');
        INSERT INTO dashboard_teacherfeedback VALUES(
          1, 7, 'sub-7', 'approved', '', '完成良好', '2026-10-11T12:00:00', 1, 88, 40, 90.4
        );
        """)
    feedback = receiver_module._teacher_feedback_by_record(database, {7: ("sub-7", 1)})[7]
    assert feedback["teacher_score"] == 88
    assert feedback["ai_weight_percent"] == 40
    assert feedback["final_score"] == 90.4
    assert feedback["reviewer"] == "teacher"
