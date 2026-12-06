# -*- coding: utf-8 -*-
"""MD 导入修复轮回归（2026-12-05 真机点按）。

三条根因，各锁一条：
1. 教师作业同步结果里 `saved[0]["path"]` 是 WindowsPath，任务轮询
   `GET /api/jobs/<id>` 在 `web_desktop_app.py:1290` 的 `json.dumps` 崩掉，
   前端永远等不到同步结果（client2.log 106 次同一 Traceback）。
2. Codex 报 `The 'gpt-6-astra' model is not supported when using Codex
   with a ChatGPT account`，但 `unavailable_model_from_text` 认不出来，
   模型不可用的分支与提示从不触发。
3. 缺 MD 的 ValueError（“请先导入学习任务。”）被 `write_guard.explain`
   套进「写入失败 + 关 Word/WPS/修复权限」模板，学生完全被误导。
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from learning.assignment_delivery import save_assignment_markdown  # noqa: E402
from services import codex_service  # noqa: E402
from web_desktop_app import _job_failure  # noqa: E402
from workflows import assignment_sync  # noqa: E402


def _payload(text: str = "# 测试课\n", *, name: str = "lesson.md") -> dict:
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


def test_save_assignment_markdown_path_is_plain_string(tmp_path: Path) -> None:
    """`save_assignment_markdown` 返回的 path 必须是 str，不是 Path。

    同步结果原样进任务轮询的 JSON；Path 会让 `json.dumps` 抛
    `TypeError: Object of type WindowsPath is not JSON serializable`。
    """
    outcome = save_assignment_markdown(_payload(), tmp_path)
    assert isinstance(outcome["path"], str), f"path 必须是 str，实为 {type(outcome['path']).__name__}"
    assert Path(outcome["path"]).is_file()


def test_sync_job_result_serializes_like_job_poll(tmp_path: Path) -> None:
    """复现 2026-12-05 点按的轮询崩溃：同步任务结果必须能 json.dumps。

    崩溃链：`saved[0]["path"]` → `saved` → `result` → `job` →
    `web_desktop_app._json`（:1290）。这里按轮询响应的同一形状序列化。
    """
    result = assignment_sync.sync_assignment_documents([_payload()], imports_dir=tmp_path)
    assert result["saved"], "应有一条已保存的作业"
    payload = {"ok": True, "job": {"status": "completed", "message": "处理完成。", "result": result}}
    text = json.dumps(payload, ensure_ascii=False)
    assert "lesson.md" in text
    assert json.loads(text)["job"]["result"]["saved"][0]["path"].endswith("lesson.md")


def test_unavailable_model_detects_chatgpt_account_error() -> None:
    """ChatGPT 账号报模型不支持，也要识别为“模型不可用”并取出模型名。"""
    matched, model = codex_service.unavailable_model_from_text(
        "ERROR: The 'gpt-6-astra' model is not supported when using Codex with a ChatGPT account."
    )
    assert matched is True
    assert model == "gpt-6-astra"


def test_unavailable_model_still_detects_legacy_404() -> None:
    """旧的 404 文案识别不能丢。"""
    matched, model = codex_service.unavailable_model_from_text(
        '404 Not Found: Model "gpt-5.6-luna" is not available for this group'
    )
    assert matched is True
    assert model == "gpt-5.6-luna"


def test_plain_state_error_is_not_reported_as_write_failure() -> None:
    """缺 MD 这类非写盘异常：原样透传，不出现“写入失败/修复权限”。"""
    payload = _job_failure(ValueError("请先导入学习任务。"))
    message = str(payload["message"])
    assert payload["status"] == "failed"
    assert message == "请先导入学习任务。"
    assert "写入失败" not in message
    assert "修复权限" not in message


def test_codex_model_error_is_not_reported_as_write_failure() -> None:
    """模型不可用的 RuntimeError 同样不该被说成写入失败。"""
    payload = _job_failure(RuntimeError("Codex 配置的模型不可用，无法解析 md。"))
    message = str(payload["message"])
    assert "写入失败" not in message
    assert "修复权限" not in message
    assert "模型不可用" in message
