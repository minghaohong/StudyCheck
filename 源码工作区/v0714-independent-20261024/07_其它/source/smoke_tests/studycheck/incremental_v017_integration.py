from __future__ import annotations

import json
from pathlib import Path

from desktop.result_controller import ResultController
from learning import view_model
from services import playback_page_service
from services.playback_service import LEARNING_SESSION_SECONDS, PlaybackSessionStore
from workflows import import_md, learning_progress, runtime_context


def _write_no_video_task(path: Path) -> None:
    path.write_text(
        "# 无视频作业\n\n## 作业填写项\n- 学习总结：写下本次学习的三点收获。\n",
        encoding="utf-8",
    )
    config_path = runtime_context.task_config_path_for_markdown(path)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "generated_by": "test",
                "source_policy": runtime_context.LEARNING_TASK_CONFIG_SOURCE_POLICY,
                "source_markdown_path": str(path.resolve()),
                "source_content_key": "",
                "course_title": "无视频作业",
                "homework_dir": "homework",
                "output_files": {"json": "work.json", "markdown": "work.md"},
                "homework_fields": [{"key": "summary", "label": "学习总结"}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def test_no_video_task_is_importable_and_uses_homework_flow(isolated_runtime: Path) -> None:
    path = isolated_runtime / "合法任务文件名.md"
    _write_no_video_task(path)
    config_path = runtime_context.task_config_path_for_markdown(path)
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    from storage import runtime_utils, submission_store

    raw["source_content_key"] = runtime_utils.learning_course_content_key(path, submission_store.file_sha256)
    config_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    course = import_md.initialize_course(path)
    assert course["no_video_task"] is True
    assert course["video_count"] == 0
    item = course["items"][0]
    assert item["no_video"] is True
    assert view_model.source_label(item) == "无需下载"
    saved = learning_progress.save_video_homework(path, str(item["id"]), {"summary": "三点收获"})
    assert saved["ok"] is True
    assert learning_progress.load_video_homework(path, str(item["id"]))["summary"] == "三点收获"


def test_server_session_is_twenty_minutes_and_frontend_consumes_completion_result(tmp_path: Path) -> None:
    store = PlaybackSessionStore(tmp_path / "session-test.json")
    record = store.create_learning_session({"video_id": "v1"})
    assert record["learning_session_duration_seconds"] == LEARNING_SESSION_SECONDS
    assert record["learning_session_expires_at"] > record["learning_session_started_at"]
    page = playback_page_service.render_player_page(
        {
            "title": "视频",
            "video_url": "/video",
            "complete_url": "/complete",
            "progress_url": "/progress",
            "homework_save_url": "/save",
            "attachment_upload_url": "/upload",
            "attachment_delete_url": "/delete",
            "output_hint": "work.json",
            "homework_fields_html": "",
            "question_jump_html": "",
            "draft_key": "draft",
            "session_id": "s",
            "initial_watched_seconds": "0",
            "initial_last_position_seconds": "0",
            "initial_completed": "false",
            "learning_session_expires_at": "null",
            "learning_session_duration_seconds": "0",
        }
    )
    assert "服务端学习会话剩余" in page
    assert "then((result)" in page
    assert "result.learning_session_expires_at" in page


def test_cloud_status_is_separate_from_ai_status() -> None:
    lines = ResultController.format_cloud_status_rows(
        {"assignment_name": "作业"},
        [{"assignment_name": "作业", "status": "pending_teacher"}],
    )
    text = "\n".join(lines)
    assert "云端已收件：是" in text
    assert "教师已确认：否" in text


def test_markdown_filename_validation_accepts_without_prefix(tmp_path: Path) -> None:
    path = tmp_path / "老师发的合法作业.md"
    path.write_text("# task", encoding="utf-8")
    import_md.validate_markdown_path(path)
