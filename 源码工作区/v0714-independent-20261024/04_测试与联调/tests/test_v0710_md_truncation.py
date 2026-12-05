"""v0.7.10 修复：大 md / 课程册不得被 Codex 节选静默截断。

背景：v0.7.8 之前 Codex 提示词只带 `_focused_markdown_excerpt` 的 11000 字符，
V8 课程册（250368 字符）实际只送了 4.4%，截在 L001「作业1」半句处，导致 Codex
拒绝/生成半截配置。修复后：课程册 → 本地全量解析（0 次 Codex 调用）；大 md →
先全量本地解析；无法全量解析 → 显式报「内容读取不完整：仅读到 X/Y 字符」。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from learning import md_parser  # noqa: E402
from services import codex_service, video_service  # noqa: E402
from storage import path_context, runtime_utils  # noqa: E402
from workflows import import_md, runtime_context, task_config_generate as tcg  # noqa: E402
import workflows.course_view as course_view  # noqa: E402

V8_PATH = Path(r"C:\Users\hong2\.copilot\免费课源核验与逐视频作业册_V8_2026-10-21.md")
V8_CHARS = 250368
V8_BYTES = 650630


@pytest.fixture()
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    user_data = tmp_path / "user_data"
    data_dir = user_data / "data"
    config_dir = user_data / "config"
    downloads_dir = user_data / "downloads"
    reports_dir = user_data / "reports"
    logs_dir = user_data / "logs"
    task_config_dir = data_dir / "learning_task_configs"
    for directory in (data_dir, config_dir, downloads_dir, reports_dir, logs_dir, task_config_dir):
        directory.mkdir(parents=True, exist_ok=True)
    (data_dir / "learning_progress.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr(path_context, "USER_DATA_DIR", user_data)
    monkeypatch.setattr(path_context, "DATA_DIR", data_dir)
    monkeypatch.setattr(path_context, "CONFIG_DIR", config_dir)
    monkeypatch.setattr(path_context, "DOWNLOADS_DIR", downloads_dir)
    monkeypatch.setattr(path_context, "REPORTS_DIR", reports_dir)
    monkeypatch.setattr(path_context, "LOGS_DIR", logs_dir)
    monkeypatch.setattr(path_context, "USER_RUNTIME_DIR", user_data / "runtime")
    monkeypatch.setattr(path_context, "IMPORTS_DIR", user_data / "imports")
    monkeypatch.setattr(path_context, "LEARNING_TASK_CONFIG_DIR", task_config_dir)
    monkeypatch.setattr(path_context, "CONFIG_PATH", config_dir / "settings.json")
    monkeypatch.setattr(path_context, "CLIENT_CONFIG_PATH", config_dir / "client_settings.json")
    monkeypatch.setattr(path_context, "SYSTEM_CONFIG_PATH", tmp_path / "system" / "settings.json")
    monkeypatch.setattr(path_context, "UI_STATE_PATH", config_dir / "ui_state.json")
    progress_path = data_dir / "learning_progress.json"
    monkeypatch.setattr(import_md, "LEARNING_PROGRESS_PATH", progress_path)
    monkeypatch.setattr(import_md, "LEARNING_TASK_CONFIG_DIR", task_config_dir)
    monkeypatch.setattr(course_view, "LEARNING_PROGRESS_PATH", progress_path)
    monkeypatch.setattr(video_service, "DEFAULT_DOWNLOADS_DIR", downloads_dir)
    monkeypatch.setattr(video_service, "CURRENT_DOWNLOADS_DIR", downloads_dir)
    for name, value in {
        "USER_DATA_DIR": user_data,
        "DATA_DIR": data_dir,
        "CONFIG_DIR": config_dir,
        "DOWNLOADS_DIR": downloads_dir,
        "REPORTS_DIR": reports_dir,
        "LOGS_DIR": logs_dir,
        "USER_RUNTIME_DIR": user_data / "runtime",
        "LEARNING_TASK_CONFIG_DIR": task_config_dir,
        "CONFIG_PATH": config_dir / "settings.json",
        "CLIENT_CONFIG_PATH": config_dir / "client_settings.json",
        "SYSTEM_CONFIG_PATH": tmp_path / "system" / "settings.json",
    }.items():
        monkeypatch.setattr(runtime_context, name, value, raising=False)
    return user_data


class CodexCalledUnexpectedly(AssertionError):
    pass


def _forbid_codex(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(codex_service, "find_codex_command", lambda: ["fake-codex"])

    def fail(*_args, **_kwargs):
        raise CodexCalledUnexpectedly("大文件/课程册必须全量本地解析，不允许把节选送进 Codex")

    monkeypatch.setattr(codex_service, "run_codex_process", fail)


def _write(user_data: Path, name: str, text: str) -> Path:
    path = user_data / "imports" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_stage_lengths_show_prompt_only_covers_excerpt() -> None:
    """固定诊断结论：读取完整，但旧 Codex prompt 只有 11000 字符。"""
    if not V8_PATH.exists():
        pytest.skip("本机没有 V8 归档 md")
    text = runtime_utils.read_text_smart(V8_PATH)
    excerpt = tcg._focused_markdown_excerpt(V8_PATH, text)
    prompt = tcg.build_prompt(V8_PATH, text)

    assert len(text) == V8_CHARS
    assert V8_PATH.stat().st_size == V8_BYTES
    assert len(excerpt) == tcg.CODEX_PROMPT_EXCERPT_CHARS == 11000
    assert len(excerpt) / len(text) < 0.05
    assert 11000 < len(prompt) < 20000


@pytest.mark.skipif(not V8_PATH.exists(), reason="本机没有 V8 归档 md")
def test_course_book_never_sends_excerpt_to_codex(isolated, monkeypatch) -> None:
    _forbid_codex(monkeypatch)

    config = tcg.generate_with_codex(V8_PATH)

    summary = config["import_summary"]
    assert summary["mode"] == "course_catalog"
    assert summary["source_chars"] == V8_CHARS
    assert summary["parsed_chars"] == V8_CHARS
    assert summary["coverage_percent"] == 100.0
    assert len(config["video_tasks"]) == 179
    assert any("全量" in str(item) and "截断" in str(item) for item in config["parse_warnings"])


@pytest.mark.skipif(not V8_PATH.exists(), reason="本机没有 V8 归档 md")
def test_v8_import_exposes_full_read_audit_fields(isolated, monkeypatch) -> None:
    monkeypatch.setattr(codex_service, "find_codex_command", lambda: None)
    target = isolated / "imports" / V8_PATH.name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(V8_PATH.read_bytes())

    result = import_md.initialize_course(target)

    summary = result["import_summary"]
    assert result["total_count"] == 179
    assert result["task_config_runtime_source"] == "local-archive"
    assert summary["source_chars"] == V8_CHARS
    assert summary["source_bytes"] == V8_BYTES
    assert summary["coverage_percent"] == 100.0


def test_large_video_only_md_without_sections_uses_full_local_parse(isolated, monkeypatch) -> None:
    """纯视频大 md（无小节、无书面题）现在走本地全量解析，不再报读取不完整。

    前提已变：start-homework 修复把纯视频 MD 判为可用课程（“看完算做完”），
    generate_local_config 对它返回配置而不是 None；本地解析读的是全文，
    根本没走 Codex 的 11000 字符节选，所以“内容读取不完整”不再适用。
    Codex 全程不得被调用（_forbid_codex）。
    """
    _forbid_codex(monkeypatch)
    body = "# 大文件说明\n\nhttps://www.bilibili.com/video/BV1bigfile01/\n\n" + (
        "这是很长的说明文字，不包含任务章节。\n" * 3000
    )
    path = _write(isolated, "big-no-sections.md", body)

    config = tcg.generate_with_codex(path)

    assert len(config["video_tasks"]) == 1
    assert "BV1bigfile01" in config["video_tasks"][0]["url"]
    assert config[tcg.RUNTIME_SOURCE_KEY] == "local"
    assert not config["homework_fields"]
    assert any("全量" in str(item) and "截断" in str(item) for item in config["parse_warnings"])


def test_large_md_without_sections_or_links_still_reports_incomplete_read(isolated, monkeypatch) -> None:
    """仍无本地可解析内容的大 md（无小节、无视频、无书面题）继续报读取不完整。

    这是 v0.7.10 截断护栏的真分支：本地解析返回 None，Codex 又只能读到
    11000 字符节选，绝不能拿半截原文生成配置，必须显式报错。
    """
    _forbid_codex(monkeypatch)
    body = "# 大文件说明\n\n" + ("这是很长的说明文字，不包含任务章节。\n" * 3000)
    path = _write(isolated, "big-no-sections-no-links.md", body)
    total_chars = len(runtime_utils.read_text_smart(path))

    with pytest.raises(RuntimeError) as excinfo:
        tcg.generate_with_codex(path)

    message = str(excinfo.value)
    assert "内容读取不完整" in message
    assert f"11000/{total_chars}" in message


def test_large_md_with_sections_uses_full_local_parse(isolated, monkeypatch) -> None:
    _forbid_codex(monkeypatch)
    body = (
        "# 大课程任务\n\n## 学习目标\n理解测试。\n\n## 学习材料\nhttps://www.bilibili.com/video/BV1bigfile02/\n\n"
        "## 作业填写项\n1. 解释测试作用\n\n问题：解释测试作用\n\n"
        + ("补充说明文字。\n" * 4000)
    )
    path = _write(isolated, "big-with-sections.md", body)

    config = tcg.generate_with_codex(path)

    assert config["homework_fields"]
    assert config[tcg.RUNTIME_SOURCE_KEY] == "local"
    assert any("全量" in str(item) and "截断" in str(item) for item in config["parse_warnings"])


@pytest.mark.skipif(not V8_PATH.exists(), reason="本机没有 V8 归档 md")
def test_read_integrity_guard_rejects_truncated_text() -> None:
    text = runtime_utils.read_text_smart(V8_PATH)

    with pytest.raises(RuntimeError) as excinfo:
        tcg._verify_full_read(V8_PATH, text[:1000])

    message = str(excinfo.value)
    assert "内容读取不完整" in message
    assert f"1000/{V8_CHARS}" in message
