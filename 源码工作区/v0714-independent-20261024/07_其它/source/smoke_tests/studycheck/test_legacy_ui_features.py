from pathlib import Path

from web_desktop import actions


ROOT = Path(__file__).resolve().parents[2]


def test_real_read_only_endpoints_are_wired_to_ui():
    server = (ROOT / "debug" / "web_desktop_app.py").read_text(encoding="utf-8")
    html = (ROOT / "debug" / "web_ui_probe" / "index.html").read_text(encoding="utf-8")
    script = (ROOT / "debug" / "web_ui_probe" / "app.js").read_text(encoding="utf-8")
    for route in ("/api/evidence", "/api/task/source", "/api/logs/recent"):
        assert route in server
        assert route in script
    for action in ("evidence", "source-preview", "logs"):
        assert f'data-action="{action}"' in html


def test_task_source_preview_is_bounded(monkeypatch, tmp_path):
    source = tmp_path / "task.md"
    source.write_text("甲" * 200_010, encoding="utf-8")
    monkeypatch.setattr(actions, "_current_course", lambda: (source, {}))
    result = actions.task_source_preview()
    assert result["title"] == "task.md"
    assert "预览仅显示" in result["text"]
    assert len(result["text"]) < 201_000


def test_log_viewer_only_reads_allowed_files_and_masks_credentials(monkeypatch, tmp_path):
    (tmp_path / "run.log").write_text("token=very-secret\n正常记录", encoding="utf-8")
    (tmp_path / "ignore.json").write_text('{"token":"must-not-leak"}', encoding="utf-8")
    monkeypatch.setattr(actions.path_context, "LOGS_DIR", tmp_path)
    result = actions.recent_runtime_logs()
    assert "run.log" in result["files"]
    assert "ignore.json" not in result["files"]
    assert "very-secret" not in result["text"]
    assert "[已隐藏]" in result["text"]


def test_evidence_uses_current_course_progress(monkeypatch, tmp_path):
    source = tmp_path / "task.md"
    source.write_text("# task", encoding="utf-8")
    course = {"items": {"v1": {"title": "第一课", "day_label": "第1天", "watch_seconds": 60, "duration_seconds": 100, "completed": False}}}
    monkeypatch.setattr(actions, "_current_course", lambda: (source, course))
    monkeypatch.setattr(actions.progress_store, "watch_summary", lambda raw: {"effective_watch_seconds": 60, "effective_watch_ratio": 0.6})
    result = actions.learning_evidence()
    assert result["items"][0]["title"] == "第一课"
    assert result["items"][0]["watch_ratio"] == 0.6
