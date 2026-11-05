from __future__ import annotations

import json
import time
from pathlib import Path

from learning import day_submit_store, progress_store
from web_desktop import actions
from desktop.playback_controller import PlaybackController
from workflows import learning_progress


def _homework(tmp_path: Path) -> Path:
    path = tmp_path / "answer.json"
    path.write_text(json.dumps({"answers": {"q1": "已完成"}}, ensure_ascii=False), encoding="utf-8")
    return path


def test_web_desktop_exposes_student_context_for_playback(tmp_path: Path, monkeypatch):
    markdown = tmp_path / "老师任务.md"
    markdown.write_text("# task", encoding="utf-8")
    monkeypatch.setattr(actions, "_load_ui_state", lambda: {
        "student_name": "测试学生",
        "school_name": "测试学校",
        "learning_md_path": str(markdown),
    })
    context = actions.current_student_context()
    assert context["student_id"] == "测试学生"
    assert context["school_name"] == "测试学校"
    assert context["assignment_name"]


def test_low_supervision_summary_keeps_auditable_timer_evidence():
    summary = progress_store._compute_watch_summary({"watch_sessions": {"s1": {
        "duration_seconds": 1200,
        "watched_seconds": 1200,
        "max_position_seconds": 1200,
        "supervision_mode": "official_page_low",
        "low_supervision_seconds": 1200,
        "low_supervision_required_seconds": 1200,
        "low_supervision_eligible": True,
    }}})
    assert summary["supervision_mode"] == "official_page_low"
    assert summary["low_supervision_eligible"] is True
    assert summary["low_supervision_seconds"] == 1200


def test_low_supervision_submit_rejects_insufficient_server_time(tmp_path: Path, monkeypatch):
    homework = _homework(tmp_path)
    monkeypatch.setattr(day_submit_store, "_homework_json_candidates", lambda *_args: [homework])
    item = {"index": 1, "title": "抖音测试", "watch_summary": {
        "supervision_mode": "official_page_low",
        "low_supervision_seconds": 300,
        "low_supervision_required_seconds": 1200,
        "low_supervision_eligible": False,
    }}
    issues = day_submit_store.validate_day_submission([item], [{"key": "q1", "label": "答案"}], {})
    assert [issue["code"] for issue in issues] == ["low_supervision_incomplete"]


def test_low_supervision_submit_accepts_eligible_server_time(tmp_path: Path, monkeypatch):
    homework = _homework(tmp_path)
    monkeypatch.setattr(day_submit_store, "_homework_json_candidates", lambda *_args: [homework])
    item = {"index": 1, "title": "抖音测试", "watch_summary": {
        "supervision_mode": "official_page_low",
        "low_supervision_seconds": 1200,
        "low_supervision_required_seconds": 1200,
        "low_supervision_eligible": True,
        # Ratios deliberately remain zero: official pages do not expose them.
        "effective_watch_ratio": 0,
        "max_position_ratio": 0,
    }}
    assert day_submit_store.validate_day_submission([item], [{"key": "q1", "label": "答案"}], {}) == []


def test_standard_video_still_requires_watch_ratios(tmp_path: Path, monkeypatch):
    homework = _homework(tmp_path)
    monkeypatch.setattr(day_submit_store, "_homework_json_candidates", lambda *_args: [homework])
    item = {"index": 1, "title": "本地视频", "watch_summary": {
        "effective_watch_ratio": 0,
        "max_position_ratio": 0,
    }}
    issues = day_submit_store.validate_day_submission([item], [{"key": "q1", "label": "答案"}], {})
    assert [issue["code"] for issue in issues] == ["watch_incomplete"]


def test_online_player_can_save_draft_even_after_learning_window_expires(tmp_path: Path, monkeypatch):
    markdown = tmp_path / "task.md"
    markdown.write_text("# task", encoding="utf-8")
    controller = PlaybackController(
        sessions_path=tmp_path / "sessions.json",
        log_callback=lambda _message: None,
        run_on_ui=lambda callback, *args: callback(*args),
        refresh_learning_list=lambda: None,
    )
    saved = {}
    monkeypatch.setattr(learning_progress, "save_video_homework", lambda md, video_id, payload: saved.update({
        "markdown": md, "video_id": video_id, "payload": payload,
    }) or {"saved_homework_dir": str(tmp_path / "homework")})
    record = {
        "markdown_path": str(markdown), "video_id": "dy-1", "online_mode": True,
        "day_key": "day01", "learning_session_started_at": time.time() - 1300,
        "learning_session_expires_at": time.time() - 100,
        "learning_session_duration_seconds": 1200,
    }
    result = controller.save_homework(record, {"answers": {"q1": "draft"}})
    assert saved["video_id"] == "dy-1"
    assert saved["payload"]["answers"]["q1"] == "draft"
    assert result["saved_homework_dir"]
