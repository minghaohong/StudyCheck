from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tests._layout import client_root


CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from workflows import task_config_generate as tcg  # noqa: E402


def _catalog() -> dict:
    return {
        "generated_by": "local-archive",
        "video_tasks": [{"url": f"https://example.test/{index}"} for index in range(133)],
        "homework_fields": [{"key": f"q{index}"} for index in range(419)],
        "import_summary": {"source_bytes": 423902, "video_count": 133, "day_count": 1},
        "parse_warnings": ["本地完整拆卡"],
    }


def test_archive_keeps_full_local_catalog_and_uses_codex_policy(monkeypatch, tmp_path: Path) -> None:
    source = tmp_path / "course.md"
    source.write_text("# 课程\n做几个交几个，单视频 20 分钟作答窗口。", encoding="utf-8")
    monkeypatch.setattr(tcg.codex_service, "find_codex_command", lambda: ["codex"])
    monkeypatch.setattr(tcg, "generate_catalog_config", lambda *_args, **_kwargs: _catalog())
    calls: list[Path] = []

    def fake_codex(path: Path, *, cancel_event=None):
        calls.append(path)
        text = path.read_text(encoding="utf-8")
        assert "133" in text and "419" in text and "20 分钟" in text
        return {
            "submission_rule": {"partial_allowed": True},
            "student_check_rule": "只评已提交视频",
            "teacher_review_rule": "教师最终确认",
        }

    monkeypatch.setattr(tcg, "generate_with_codex", fake_codex)
    result = tcg._generate_archive_with_codex(source, source.read_text(encoding="utf-8"), {})

    assert len(result["video_tasks"]) == 133
    assert len(result["homework_fields"]) == 419
    assert result["submission_rule"] == {"partial_allowed": True}
    assert result["generated_by"] == "codex+local-archive"
    assert result["archive_codex_policy_version"] == tcg.ARCHIVE_CODEX_POLICY_VERSION
    assert result[tcg.RUNTIME_SOURCE_KEY] == "codex"
    assert len(calls) == 1
    assert not calls[0].exists()


def test_archive_fails_clearly_when_codex_cli_is_missing(monkeypatch, tmp_path: Path) -> None:
    source = tmp_path / "course.md"
    source.write_text("# 课程", encoding="utf-8")
    monkeypatch.setattr(tcg.codex_service, "find_codex_command", lambda: None)
    with pytest.raises(RuntimeError, match="Codex CLI"):
        tcg._generate_archive_with_codex(source, source.read_text(encoding="utf-8"), {})
