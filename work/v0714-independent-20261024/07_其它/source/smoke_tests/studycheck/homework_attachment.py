from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from learning import day_submit_store, progress_io, progress_store
from services import codex_service, playback_http_service, playback_page_service
from storage import runtime_utils


def main() -> int:
    player_html = playback_page_service.render_player_page(
        {
            "title": "附件限制测试",
            "video_url": "/video",
            "complete_url": "/complete",
            "progress_url": "/progress",
            "homework_save_url": "/save",
            "attachment_upload_url": "/upload",
            "attachment_delete_url": "/delete",
            "output_hint": "",
            "homework_fields_html": "",
            "question_jump_html": "",
            "draft_key": "test",
            "session_id": "test",
            "initial_watched_seconds": 0,
            "initial_last_position_seconds": 0,
            "initial_completed": "false",
        }
    )
    assert "单个文件不要超过 20MB" in player_html
    assert "maxAttachmentBytes = 20 * 1024 * 1024" in player_html
    assert "超过 50MB" not in player_html
    oversized_handler = SimpleNamespace(
        headers={"Content-Length": str(21 * 1024 * 1024 + 1)},
        rfile=None,
    )
    with pytest.raises(ValueError, match="不能超过 20MB"):
        playback_http_service._read_multipart_body(oversized_handler)
    assert progress_store.ATTACHMENT_MAX_BYTES == 20 * 1024 * 1024

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        markdown_path = root / "Task.md"
        markdown_path.write_text("# Task\n", encoding="utf-8")
        day_dir = root / "downloads" / "Task" / "Day01"
        task_dir = day_dir / "Video001_Test"
        task_dir.mkdir(parents=True)
        (task_dir / "task.json").write_text(
            json.dumps({"video_id": "v1", "title": "Test"}, ensure_ascii=False),
            encoding="utf-8",
        )

        config_dir = root / "data" / "learning_task_configs"
        config_dir.mkdir(parents=True)
        config_path = config_dir / f"{runtime_utils.learning_course_key(markdown_path)}_task_config.json"
        config_path.write_text(
            json.dumps(
                {
                    "source_policy": "md-codex-explicit-v3",
                    "source_content_key": runtime_utils.learning_course_content_key(
                        markdown_path,
                        lambda path: hashlib.sha256(path.read_bytes()).hexdigest(),
                    ),
                    "course_title": "Task",
                    "homework_fields": [
                        {"key": "touch", "label": "触动点"},
                        {"key": "proof", "label": "照片或文件证明"},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        old_progress_path = progress_store.LEARNING_PROGRESS_PATH
        old_config_dir = progress_store.LEARNING_TASK_CONFIG_DIR
        try:
            progress_store.LEARNING_PROGRESS_PATH = root / "data" / "learning_progress.json"
            progress_store.LEARNING_TASK_CONFIG_DIR = config_dir
            progress_io.save_progress(
                progress_store.LEARNING_PROGRESS_PATH,
                {
                    "courses": {
                        runtime_utils.learning_course_key(markdown_path): {
                            "markdown_path": str(markdown_path),
                            "items": {
                                "v1": {
                                    "video_id": "v1",
                                    "video_number": 1,
                                    "title": "Test",
                                    "day_key": "day01",
                                    "day_label": "第 1 天",
                                    "task_dir": str(task_dir),
                                }
                            },
                        }
                    }
                },
            )

            upload = progress_store.upload_homework_attachment(
                markdown_path,
                "v1",
                "proof",
                "result.png",
                b"fake-png",
                content_type="image/png",
            )
            assert upload["attachment"]["saved_path"].startswith("attachments/question_02/")
            saved_file = task_dir / "homework" / upload["attachment"]["saved_path"]
            assert saved_file.exists()

            homework_json_path = task_dir / "homework" / "student_work.json"
            homework_markdown_path = task_dir / "homework" / "student_work.md"
            progress_path = progress_store.LEARNING_PROGRESS_PATH
            task_json_path = task_dir / "task.json"
            before_upload_failure = {
                path: path.read_bytes() if path.exists() else None
                for path in (homework_json_path, homework_markdown_path, progress_path, task_json_path)
            }
            original_save_progress = progress_store.save_progress
            progress_store.save_progress = lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("模拟进度写入失败"))  # type: ignore[assignment]
            try:
                try:
                    progress_store.upload_homework_attachment(
                        markdown_path,
                        "v1",
                        "proof",
                        "rollback.png",
                        b"must-be-removed",
                        content_type="image/png",
                    )
                    raise AssertionError("进度写入失败时上传必须失败")
                except OSError as exc:
                    assert "模拟进度写入失败" in str(exc)
            finally:
                progress_store.save_progress = original_save_progress  # type: ignore[assignment]
            assert not list((task_dir / "homework" / "attachments" / "question_02").glob("rollback*.png"))
            for path, content in before_upload_failure.items():
                assert (path.read_bytes() if path.exists() else None) == content

            progress_store.save_video_homework(
                markdown_path,
                "v1",
                {"touch": "valid answer", "proof": ""},
            )
            homework_json = json.loads((task_dir / "homework" / "student_work.json").read_text(encoding="utf-8"))
            assert homework_json["attachments"]["proof"][0]["file_name"] == "result.png"
            homework_md = (task_dir / "homework" / "student_work.md").read_text(encoding="utf-8")
            assert "附件：" in homework_md
            assert "result.png" in homework_md

            before_delete_failure = {
                path: path.read_bytes() if path.exists() else None
                for path in (homework_json_path, homework_markdown_path, progress_path, task_json_path, saved_file)
            }
            original_task_json_write = progress_store._write_task_json_homework_state
            progress_store._write_task_json_homework_state = (  # type: ignore[assignment]
                lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("模拟 task.json 写入失败"))
            )
            try:
                try:
                    progress_store.delete_homework_attachment(
                        markdown_path,
                        "v1",
                        "proof",
                        upload["attachment"]["saved_path"],
                    )
                    raise AssertionError("task.json 写入失败时删除必须失败")
                except OSError as exc:
                    assert "模拟 task.json 写入失败" in str(exc)
            finally:
                progress_store._write_task_json_homework_state = original_task_json_write  # type: ignore[assignment]
            for path, content in before_delete_failure.items():
                assert (path.read_bytes() if path.exists() else None) == content

            result = day_submit_store.regenerate_day_submission(markdown_path, "day01")
            submit_text = Path(result["submit_markdown"]).read_text(encoding="utf-8")
            assert "**触动点：** valid answer" in submit_text
            assert "**照片或文件证明：** 见附件" in submit_text
            assert "result.png" in submit_text

            index = codex_service.build_input_index(
                day_dir,
                {
                    "student_name": "Smoke",
                    "student_id": "Smoke",
                    "class_name": "",
                    "school_name": "School",
                    "assignment_name": "Task",
                    "learning_day_key": "day01",
                    "learning_day_label": "第 1 天",
                },
                reports_dir=root / "reports",
            )
            assert "homework/attachments/question_02/result.png" in index["text"]
            assert index["file_count"] >= 3
        finally:
            progress_store.LEARNING_PROGRESS_PATH = old_progress_path
            progress_store.LEARNING_TASK_CONFIG_DIR = old_config_dir

    print(json.dumps({"ok": True, "homework_attachment": "upload_and_submit"}, ensure_ascii=False))
    return 0


def test_homework_attachment() -> None:
    assert main() == 0


if __name__ == "__main__":
    raise SystemExit(main())
