from __future__ import annotations

import json
import tempfile
from pathlib import Path

from learning import day_submit_store, progress_io
from storage import runtime_utils


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        markdown_path = root / "Task.md"
        markdown_path.write_text("# Task\n", encoding="utf-8")
        day_dir = root / "downloads" / "Task" / "Day01"
        task_dir = day_dir / "Video001_Test"
        homework_dir = task_dir / "homework"
        homework_dir.mkdir(parents=True)
        homework_json = homework_dir / "student_work.json"
        homework_json.write_text(
            json.dumps(
                {
                    "answers": {
                        "touch": "1",
                        "reason": "valid reason text",
                        "summary": "day summary text",
                    }
                },
                ensure_ascii=False,
            ),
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
                        lambda path: __import__("hashlib").sha256(path.read_bytes()).hexdigest(),
                    ),
                    "course_title": "Task",
                    "homework_fields": [
                        {"key": "touch", "label": "触动点"},
                        {"key": "reason", "label": "原因"},
                        {"key": "summary", "label": "当天总结"},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        old_progress_path = day_submit_store.progress_store.LEARNING_PROGRESS_PATH
        old_config_dir = day_submit_store.progress_store.LEARNING_TASK_CONFIG_DIR
        try:
            day_submit_store.progress_store.LEARNING_PROGRESS_PATH = root / "data" / "learning_progress.json"
            day_submit_store.progress_store.LEARNING_TASK_CONFIG_DIR = config_dir
            progress_io.save_progress(
                day_submit_store.progress_store.LEARNING_PROGRESS_PATH,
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
                                    "homework_files": {"json": str(homework_json)},
                                },
                                "v_unavailable": {
                                    "video_id": "v_unavailable",
                                    "video_number": 2,
                                    "title": "Unavailable",
                                    "day_key": "day01",
                                    "day_label": "第 1 天",
                                    "active": False,
                                    "inactive_reason": "video_unavailable",
                                    "inactive_detail": "视频已失效",
                                }
                            },
                        }
                    }
                },
            )
            result = day_submit_store.regenerate_day_submission(markdown_path, "day01")
            text = Path(result["submit_markdown"]).read_text(encoding="utf-8")
            assert "**触动点：** 1" in text
            assert "**原因：** valid reason text" in text
            assert "## 当天总结" in text
            assert "day summary text" in text
            assert result["video_count"] == 1
            assert result["inactive_video_count"] == 1
            assert result["total_video_count"] == 2
            assert "Unavailable" not in text

            configured_task_dir = day_dir / "Video002_Configured"
            configured_homework_dir = configured_task_dir / "student_answers"
            configured_homework_dir.mkdir(parents=True)
            configured_homework_json = configured_homework_dir / "custom_work.json"
            configured_homework_json.write_text(
                json.dumps(
                    {
                        "answers": {
                            "touch": "configured answer",
                            "reason": "configured reason text",
                            "summary": "configured summary text",
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            config_path.write_text(
                json.dumps(
                    {
                        "source_policy": "md-codex-explicit-v3",
                        "source_content_key": runtime_utils.learning_course_content_key(
                            markdown_path,
                            lambda path: __import__("hashlib").sha256(path.read_bytes()).hexdigest(),
                        ),
                        "course_title": "Task",
                        "homework_dir": "student_answers",
                        "output_files": {"json": "custom_work.json", "markdown": "custom_work.md"},
                        "homework_fields": [
                            {"key": "touch", "label": "触动点"},
                            {"key": "reason", "label": "原因"},
                            {"key": "summary", "label": "当天总结"},
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            progress_io.save_progress(
                day_submit_store.progress_store.LEARNING_PROGRESS_PATH,
                {
                    "courses": {
                        runtime_utils.learning_course_key(markdown_path): {
                            "markdown_path": str(markdown_path),
                            "items": {
                                "v2": {
                                    "video_id": "v2",
                                    "video_number": 2,
                                    "title": "Configured",
                                    "day_key": "day02",
                                    "day_label": "第 2 天",
                                    "task_dir": str(configured_task_dir),
                                }
                            },
                        }
                    }
                },
            )
            configured_result = day_submit_store.regenerate_day_submission(markdown_path, "day02")
            configured_text = Path(configured_result["submit_markdown"]).read_text(encoding="utf-8")
            assert "**触动点：** configured answer" in configured_text
            assert "**原因：** configured reason text" in configured_text
            assert "未保存本视频作业" not in configured_text
            print(json.dumps({"ok": True, "day_submit": "regenerated"}, ensure_ascii=False))
        finally:
            day_submit_store.progress_store.LEARNING_PROGRESS_PATH = old_progress_path
            day_submit_store.progress_store.LEARNING_TASK_CONFIG_DIR = old_config_dir


def test_day_submit() -> None:
    assert main() is None


if __name__ == "__main__":
    main()
