from __future__ import annotations

import json
import hashlib
from pathlib import Path

from desktop.submit_controller import SubmitController
from learning import day_submit_store, progress_io, progress_store
from storage import runtime_utils


def _item(task_dir: Path) -> dict[str, object]:
    return {
        "video_number": 1,
        "title": "保存判断测试",
        "task_dir": str(task_dir),
        "watch_summary": {
            "effective_watch_ratio": 0.9,
            "max_position_ratio": 0.9,
        },
    }


def test_saved_homework_business_flow_uses_new_validation(tmp_path: Path, monkeypatch) -> None:
    markdown_path = tmp_path / "Task.md"
    markdown_path.write_text("# Task\n", encoding="utf-8")
    task_dir = tmp_path / "downloads" / "Task" / "Day01" / "Video001"
    task_dir.mkdir(parents=True)
    config_dir = tmp_path / "data" / "learning_task_configs"
    config_dir.mkdir(parents=True)
    progress_path = tmp_path / "data" / "learning_progress.json"
    fields = [{"key": "question_1", "label": "回答"}]
    config = {
        "schema_version": 2,
        "source_policy": "md-codex-explicit-v3",
        "source_content_key": runtime_utils.learning_course_content_key(markdown_path, lambda path: hashlib.sha256(path.read_bytes()).hexdigest()),
        "course_title": "Task",
        "homework_dir": "homework",
        "output_files": {"json": "student_work.json", "markdown": "student_work.md"},
        "homework_fields": fields,
    }
    config_path = config_dir / f"{runtime_utils.learning_course_key(markdown_path)}_task_config.json"
    config_path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    course_key = runtime_utils.learning_course_key(markdown_path)
    progress_io.save_progress(
        progress_path,
        {
            "courses": {
                course_key: {
                    "markdown_path": str(markdown_path),
                    "items": {
                        "video_001": {
                            "video_id": "video_001",
                            "video_number": 1,
                            "index": 1,
                            "title": "保存判断测试",
                            "day_key": "day01",
                            "day_label": "第 1 天",
                            "task_dir": str(task_dir),
                            "active": True,
                            "watch_summary": {"effective_watch_ratio": 0.9, "max_position_ratio": 0.9},
                        }
                    },
                }
            }
        },
    )
    monkeypatch.setattr(progress_store, "LEARNING_PROGRESS_PATH", progress_path)
    monkeypatch.setattr(progress_store, "LEARNING_TASK_CONFIG_DIR", config_dir)
    monkeypatch.setattr(day_submit_store.progress_store, "LEARNING_PROGRESS_PATH", progress_path)
    monkeypatch.setattr(day_submit_store.progress_store, "LEARNING_TASK_CONFIG_DIR", config_dir)

    progress_store.save_video_homework(
        markdown_path,
        "video_001",
        {"question_1": "正文包含未填写和未记录两个词。"},
    )
    bundle = day_submit_store.regenerate_day_submission(markdown_path, "day01")
    submit_path = Path(bundle["submit_markdown"])
    submit_text = submit_path.read_text(encoding="utf-8")
    assert "未填写" in submit_text and "未记录" in submit_text
    assert bundle["validation_issues"] == []
    ready, reason = SubmitController._validate_day_submit_ready(bundle)
    assert ready is True
    assert reason == ""

    saved_progress = progress_io.load_progress(progress_path)
    saved_item = saved_progress["courses"][course_key]["items"]["video_001"]
    saved_item["watch_summary"] = {"effective_watch_ratio": 0.2, "max_position_ratio": 0.3}
    progress_io.save_progress(progress_path, saved_progress)
    incomplete_bundle = day_submit_store.regenerate_day_submission(markdown_path, "day01")
    ready, reason = SubmitController._validate_day_submit_ready(incomplete_bundle)
    assert ready is False
    assert "有效观看比例 20%" in reason
    assert "最远观看位置 30%" in reason

    stale_json = tmp_path / "stale_homework.json"
    stale_json.write_text(json.dumps({"answers": {"question_1": "旧答案"}}, ensure_ascii=False), encoding="utf-8")
    saved_item["watch_summary"] = {"effective_watch_ratio": 0.9, "max_position_ratio": 0.9}
    saved_item["homework_files"] = {"json": str(stale_json)}
    progress_io.save_progress(progress_path, saved_progress)
    current_bundle = day_submit_store.regenerate_day_submission(markdown_path, "day01")
    current_text = Path(current_bundle["submit_markdown"]).read_text(encoding="utf-8")
    assert "正文包含未填写和未记录两个词。" in current_text
    assert "旧答案" not in current_text

    homework_json = task_dir / "homework" / "student_work.json"
    homework_json.unlink()
    failed_bundle = day_submit_store.regenerate_day_submission(markdown_path, "day01")
    ready, reason = SubmitController._validate_day_submit_ready(failed_bundle)
    assert ready is False
    assert "作业 JSON 不存在" in reason
    assert "30 秒" not in reason


def test_missing_homework_reports_real_reason(tmp_path: Path) -> None:
    item = _item(tmp_path / "Video001")
    fields = [{"key": "question_1", "label": "回答"}]
    issues = day_submit_store.validate_day_submission([item], fields, {"homework_fields": fields})
    assert [issue["code"] for issue in issues] == ["missing_file"]
    assert "作业 JSON 不存在" in issues[0]["message"]


def test_submission_rejects_watch_before_completion_threshold(tmp_path: Path) -> None:
    task_dir = tmp_path / "Video001"
    homework_dir = task_dir / "homework"
    homework_dir.mkdir(parents=True)
    (homework_dir / "student_work.json").write_text(
        json.dumps({"answers": {"question_1": "已填写"}}, ensure_ascii=False),
        encoding="utf-8",
    )
    item = _item(task_dir)
    item["watch_summary"] = {"effective_watch_ratio": 0.2, "max_position_ratio": 0.3}
    issues = day_submit_store.validate_day_submission(
        [item],
        [{"key": "question_1", "label": "回答"}],
        {"homework_fields": [{"key": "question_1", "label": "回答"}]},
    )
    assert [issue["code"] for issue in issues] == ["watch_incomplete"]
    assert "有效观看比例 20%" in issues[0]["message"]
    assert "最远观看位置 30%" in issues[0]["message"]


def test_submission_uses_configured_json_over_stale_progress_pointer(tmp_path: Path) -> None:
    task_dir = tmp_path / "Video001"
    homework_dir = task_dir / "homework"
    homework_dir.mkdir(parents=True)
    stale_json = tmp_path / "stale.json"
    stale_json.write_text(json.dumps({"answers": {"question_1": "旧答案"}}, ensure_ascii=False), encoding="utf-8")
    configured_json = homework_dir / "student_work.json"
    configured_json.write_text(json.dumps({"answers": {"question_1": "当前答案"}}, ensure_ascii=False), encoding="utf-8")
    item = _item(task_dir)
    item["homework_files"] = {"json": str(stale_json)}
    fields = [{"key": "question_1", "label": "回答"}]
    loaded = day_submit_store._load_homework_json(item, {"homework_fields": fields})
    assert loaded["answers"]["question_1"] == "当前答案"


def test_submission_accepts_utf8_bom_homework_json(tmp_path: Path) -> None:
    task_dir = tmp_path / "Video001"
    homework_dir = task_dir / "homework"
    homework_dir.mkdir(parents=True)
    homework_json = homework_dir / "student_work.json"
    homework_json.write_text(
        json.dumps({"answers": {"question_1": "带 BOM 的答案"}}, ensure_ascii=False),
        encoding="utf-8-sig",
    )
    loaded = day_submit_store._load_homework_json(
        _item(task_dir),
        {"homework_fields": [{"key": "question_1", "label": "回答"}]},
    )
    assert loaded["answers"]["question_1"] == "带 BOM 的答案"


def test_submission_rejects_missing_referenced_attachment(tmp_path: Path) -> None:
    task_dir = tmp_path / "Video001"
    homework_dir = task_dir / "homework"
    homework_dir.mkdir(parents=True)
    (homework_dir / "student_work.json").write_text(
        json.dumps(
            {
                "answers": {"question_1": ""},
                "attachments": {
                    "question_1": [
                        {"file_name": "proof.png", "saved_path": "attachments/question_01/proof.png"}
                    ]
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    fields = [{"key": "question_1", "label": "回答"}]

    issues = day_submit_store.validate_day_submission([_item(task_dir)], fields, {"homework_fields": fields})

    assert [issue["code"] for issue in issues] == ["missing_attachment"]
    assert "proof.png" in issues[0]["message"]


def test_submission_rejects_attachment_outside_homework_directory(tmp_path: Path) -> None:
    task_dir = tmp_path / "Video001"
    homework_dir = task_dir / "homework"
    homework_dir.mkdir(parents=True)
    outside = task_dir / "outside.png"
    outside.write_bytes(b"not-user-data")
    (homework_dir / "student_work.json").write_text(
        json.dumps(
            {
                "answers": {"question_1": ""},
                "attachments": {
                    "question_1": [
                        {"file_name": "outside.png", "saved_path": "../outside.png"}
                    ]
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    fields = [{"key": "question_1", "label": "回答"}]

    issues = day_submit_store.validate_day_submission([_item(task_dir)], fields, {"homework_fields": fields})

    assert [issue["code"] for issue in issues] == ["invalid_attachment_path"]
    assert "不在当前作业目录" in issues[0]["message"]
