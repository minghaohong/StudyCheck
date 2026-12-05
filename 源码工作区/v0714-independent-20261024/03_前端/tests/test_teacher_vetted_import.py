# -*- coding: utf-8 -*-
"""教师库下发成品 MD 的来源标记与本地导入策略（2026-11-19 真实链路测试修复）。

教师下发的 MD 已审校、评分块内嵌，导入只需确定性拆卡。逐集大册若重走 Codex
会两次 300s 超时卡死。本测试锁定：落地写 sidecar、摘要防篡改、无标记的原始
MD 行为不变。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from learning.assignment_delivery import (
    VETTED_SIDECAR_SUFFIX,
    AssignmentDocumentError,
    is_teacher_vetted,
    save_assignment_markdown,
)


def make_payload(text: str = "# 测试课\n", *, name: str = "lesson.md") -> dict:
    return {
        "assignment_id": "A-TEST",
        "task_version": 1,
        "title": "测试作业",
        "source_markdown": text,
        "source_filename": name,
        "source_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "opens_at": None,
        "deadline_at": None,
        "priority": 50,
    }


def test_landing_writes_vetted_sidecar(tmp_path: Path):
    payload = make_payload()
    outcome = save_assignment_markdown(payload, tmp_path)
    target = Path(outcome["path"])
    sidecar = target.with_name(target.name + VETTED_SIDECAR_SUFFIX)
    assert target.is_file()
    assert sidecar.is_file()
    data = json.loads(sidecar.read_text(encoding="utf-8"))
    assert data["origin"] == "teacher_vetted_library"
    assert data["source_sha256"] == outcome["sha256"]
    assert is_teacher_vetted(target) is True


def test_sidecar_rejects_stale_or_tampered_digest(tmp_path: Path):
    payload = make_payload()
    outcome = save_assignment_markdown(payload, tmp_path)
    target = Path(outcome["path"])
    sidecar = target.with_name(target.name + VETTED_SIDECAR_SUFFIX)
    data = json.loads(sidecar.read_text(encoding="utf-8"))
    data["source_sha256"] = "0" * 64
    sidecar.write_text(json.dumps(data), encoding="utf-8")
    assert is_teacher_vetted(target) is False


def test_plain_md_without_sidecar_is_not_marked(tmp_path: Path):
    plain = tmp_path / "raw.md"
    plain.write_text("# 自己导入的原始课\n", encoding="utf-8")
    assert is_teacher_vetted(plain) is False


def test_missing_or_bad_sidecar_is_not_marked(tmp_path: Path):
    target = tmp_path / "lesson.md"
    target.write_text("# 课\n", encoding="utf-8")
    sidecar = target.with_name(target.name + VETTED_SIDECAR_SUFFIX)
    sidecar.write_text("not-json", encoding="utf-8")
    assert is_teacher_vetted(target) is False


def test_wrong_source_sha_still_rejected(tmp_path: Path):
    payload = make_payload()
    payload["source_sha256"] = "0" * 64
    with pytest.raises(AssignmentDocumentError):
        save_assignment_markdown(payload, tmp_path)


def _episode_book() -> str:
    rows: list[str] = []
    for i in range(1, 4):
        rows += [
            f"- P{i:03d} 第{i}集 示例标题｜00:0{i}:00｜https://www.bilibili.com/video/BV1sqNb6TEss/?p={i}",
            f"  - 题目：写出第{i}集里的关键操作",
        ]
    return "# 逐集课\n\n" + "\n".join(rows) + "\n"


def _land(text: str, tmp_path: Path) -> Path:
    payload = make_payload(text, name="lesson.md")
    return Path(save_assignment_markdown(payload, tmp_path)["path"])


def test_vetted_markdown_skips_codex(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """教师库下发的成品不再调 Codex（逐集大册会两次 300s 超时卡死）。"""
    from workflows import runtime_context, task_config_generate

    markdown = _land(_episode_book(), tmp_path)
    monkeypatch.setattr(runtime_context, "LEARNING_TASK_CONFIG_DIR", tmp_path / "cfg")
    monkeypatch.setattr(task_config_generate.runtime_context, "REPORTS_DIR", tmp_path / "reports")
    calls: list[int] = []

    def _boom(*_args, **_kwargs):
        calls.append(1)
        raise AssertionError("教师库下发的成品不应再调 Codex")

    monkeypatch.setattr(task_config_generate, "generate_with_codex", _boom)

    config = task_config_generate.ensure_task_config(markdown, prefer_codex=True)

    assert calls == []
    assert config.get("video_tasks"), "本地确定性解析必须给出视频任务"


def test_plain_markdown_still_uses_codex(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """没有 sidecar 的原始 MD 行为不变：仍按原流程尝试 Codex。"""
    from workflows import runtime_context, task_config_generate

    raw = tmp_path / "raw.md"
    raw.write_text(_episode_book(), encoding="utf-8")
    monkeypatch.setattr(runtime_context, "LEARNING_TASK_CONFIG_DIR", tmp_path / "cfg")
    monkeypatch.setattr(task_config_generate.runtime_context, "REPORTS_DIR", tmp_path / "reports")
    calls: list[int] = []

    def _fail(*_args, **_kwargs):
        calls.append(1)
        raise RuntimeError("codex 不可用（测试桩）")

    monkeypatch.setattr(task_config_generate, "generate_with_codex", _fail)

    config = task_config_generate.ensure_task_config(raw, prefer_codex=True)

    assert calls == [1]
    assert config.get("video_tasks")


def test_vetted_markdown_falls_back_to_codex_when_local_parse_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """标记只用来省一次模型调用；本地解析不出配置时仍要退回模型，不能直接失败。"""
    from workflows import runtime_context, task_config_generate

    # 本地解析不出配置的 MD：既无视频、也无书面项（空壳），才退回模型。
    # 注意：只有视频、没有题目的 MD 不再算“解析失败”（2026-12-05 开始作业修复：
    # 纯视频课是可用课程，走本地直接导入，不再调模型）。
    bare = "# 逐集课\n\n只有一句话，没有视频也没有作业。\n"
    markdown = _land(bare, tmp_path)
    assert is_teacher_vetted(markdown)
    monkeypatch.setattr(runtime_context, "LEARNING_TASK_CONFIG_DIR", tmp_path / "cfg")
    monkeypatch.setattr(task_config_generate.runtime_context, "REPORTS_DIR", tmp_path / "reports")
    calls: list[int] = []

    def _stub(*_args, **_kwargs):
        calls.append(1)
        return {
            "schema_version": 2,
            "source_policy": runtime_context.LEARNING_TASK_CONFIG_SOURCE_POLICY,
            "source_content_key": runtime_context.runtime_utils.learning_course_content_key(
                markdown, runtime_context.submission_store.file_sha256
            ),
            "course_title": "逐集课",
            "video_tasks": [{"url": "https://www.bilibili.com/video/BV1sqNb6TEss/", "title": "第1集"}],
            "homework_fields": [{"key": "q1", "label": "第1集：写出关键操作", "source_text": "写出关键操作"}],
        }

    monkeypatch.setattr(task_config_generate, "generate_with_codex", _stub)

    config = task_config_generate.ensure_task_config(markdown, prefer_codex=True)

    assert calls == [1]
    assert config.get("video_tasks")
