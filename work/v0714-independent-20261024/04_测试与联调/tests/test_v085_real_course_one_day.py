"""Acceptance slice from the user-provided real course book (no fake task text)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tests._layout import client_root


CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from learning import md_parser  # noqa: E402
from services import video_service  # noqa: E402
from storage import path_context  # noqa: E402
from workflows import import_md, runtime_context, task_config_generate  # noqa: E402


SOURCE = Path(
    r"D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\msg\file\2026-10"
    r"\Codex课程完整实施手册_V10_4周64小时_2026-10-23(4).md"
)


@pytest.mark.skipif(not SOURCE.is_file(), reason="用户提供的真实课程 MD 不在本机")
def test_real_course_day05_is_one_video_with_its_own_homework() -> None:
    analysis = md_parser.analyze_markdown_structure(SOURCE)
    config = task_config_generate.generate_catalog_config(SOURCE, analysis=analysis)
    day_tasks = [item for item in config["video_tasks"] if item["day_key"] == "day05"]
    assert len(day_tasks) == 1
    task = day_tasks[0]
    assert task["card_id"] == "L083"
    assert task["url"].startswith("https://www.bilibili.com/video/")
    day_fields = [item for item in config["homework_fields"] if item["day_key"] == "day05"]
    assert day_fields
    assert all(item["video_url"] == task["url"] for item in day_fields)
    assert not any("专属验收点" in item["source_text"] or "不及格" in item["source_text"] for item in day_fields)


@pytest.mark.skipif(not SOURCE.is_file(), reason="用户提供的真实课程 MD 不在本机")
def test_real_course_import_day05_in_isolated_student_data(tmp_path: Path, monkeypatch) -> None:
    data_dir = tmp_path / "data"
    config_dir = data_dir / "learning_task_configs"
    monkeypatch.setattr(path_context, "DATA_DIR", data_dir)
    monkeypatch.setattr(path_context, "LEARNING_TASK_CONFIG_DIR", config_dir)
    monkeypatch.setattr(runtime_context, "DATA_DIR", data_dir)
    monkeypatch.setattr(runtime_context, "LEARNING_TASK_CONFIG_DIR", config_dir)
    monkeypatch.setattr(import_md, "LEARNING_PROGRESS_PATH", data_dir / "learning_progress.json")
    monkeypatch.setattr(import_md, "LEARNING_TASK_CONFIG_DIR", config_dir)
    monkeypatch.setattr(video_service, "downloads_dir", lambda: tmp_path / "downloads")

    course = import_md.initialize_course(SOURCE)
    day05 = [item for item in course["items"] if item.get("day_key") == "day05"]
    assert len(day05) == 1
    assert day05[0]["url"].startswith("https://www.bilibili.com/video/")
    assert (data_dir / "learning_progress.json").is_file()
    assert list(config_dir.glob("*task_config.json"))
