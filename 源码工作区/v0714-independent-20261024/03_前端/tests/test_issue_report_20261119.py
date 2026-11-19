from __future__ import annotations

import json
from pathlib import Path

import pytest

from workflows import runtime_context, task_config_generate


def _valid_config(markdown: Path) -> dict:
    return {
        "source_policy": runtime_context.LEARNING_TASK_CONFIG_SOURCE_POLICY,
        "generated_by": "codex+local-episode",
        "source_content_key": runtime_context.runtime_utils.learning_course_content_key(
            markdown, runtime_context.submission_store.file_sha256
        ),
        "course_title": "测试课程",
        "video_tasks": [{"video_id": "v1", "url": "https://example.test/1"}],
        "homework_fields": [],
    }


def test_progress_task_config_is_restored_to_formal_atomic_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    markdown = tmp_path / "lesson.md"
    markdown.write_text("# 测试课程\n", encoding="utf-8")
    config_dir = tmp_path / "configs"
    monkeypatch.setattr(runtime_context, "LEARNING_TASK_CONFIG_DIR", config_dir)

    restored = runtime_context.restore_task_config_from_progress(markdown, _valid_config(markdown))

    assert restored["course_title"] == "测试课程"
    assert runtime_context.task_config_path_for_markdown(markdown).is_file()
    assert not list(config_dir.glob("*.tmp"))


def test_invalid_progress_task_config_is_not_promoted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    markdown = tmp_path / "lesson.md"
    markdown.write_text("# 测试课程\n", encoding="utf-8")
    config_dir = tmp_path / "configs"
    monkeypatch.setattr(runtime_context, "LEARNING_TASK_CONFIG_DIR", config_dir)
    invalid = _valid_config(markdown)
    invalid["source_content_key"] = "another-course"

    with pytest.raises(ValueError, match="不属于当前 md"):
        runtime_context.restore_task_config_from_progress(markdown, invalid)
    assert not config_dir.exists() or not list(config_dir.glob("*.json"))


def test_codex_semantic_enrichment_preserves_local_numeric_grading_rules(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    markdown = tmp_path / "episodes.md"
    markdown.write_text("# 课程\n" + "\n".join(f"https://bilibili.com/video/{i}" for i in range(5)), encoding="utf-8")
    monkeypatch.setattr(task_config_generate.md_parser, "extract_episode_cards", lambda _path: [{}] * 5)
    monkeypatch.setattr(task_config_generate.codex_service, "find_codex_command", lambda: ["codex"])
    monkeypatch.setattr(task_config_generate, "generate_with_codex", lambda *_a, **_k: {
        "grading_rules": [{"name": "完整性", "description": "回答完整"}],
    })
    monkeypatch.setattr(task_config_generate.runtime_context, "REPORTS_DIR", tmp_path)
    config = {
        "grading_rules": [{"name": "单元分值", "description": "每单元30分，每题10分"}],
        "parse_warnings": ["Codex 解析不可用，已使用本地解析器生成任务配置。"],
        "homework_fields": [],
        "video_tasks": [{}] * 5,
    }

    result = task_config_generate._enrich_episode_config_with_codex(markdown, config)

    assert any("每单元30分" in json.dumps(row, ensure_ascii=False) for row in result["grading_rules"])
    assert any("完整性" in json.dumps(row, ensure_ascii=False) for row in result["grading_rules"])
    assert not any("Codex 解析不可用" in row for row in result["parse_warnings"])
    assert result["parse_provenance"]["course_policy"]["status"] == "validated"


def test_cloud_profile_import_uses_authenticated_api_wrapper() -> None:
    app_js = Path(__file__).parents[1] / "web_ui_probe" / "app.js"
    source = app_js.read_text(encoding="utf-8")
    assert "api('/api/v06/profile/export'" in source
    assert "api('/api/v06/profile/restore'" in source
    assert "fetch('/api/v06/profile/export'" not in source
    assert "fetch('/api/v06/profile/restore'" not in source
