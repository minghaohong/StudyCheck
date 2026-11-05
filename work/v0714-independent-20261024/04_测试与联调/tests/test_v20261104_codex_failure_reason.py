"""Codex 命令失败时须显示可操作的技术原因，而不是通用失败。"""
from __future__ import annotations

import subprocess
import sys

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from services import codex_result_parser, codex_service  # noqa: E402


def test_auth_failure_is_reported_as_auth_problem(tmp_path, monkeypatch):
    monkeypatch.setattr(
        codex_service,
        "run_codex_process",
        lambda command, **kwargs: subprocess.CompletedProcess(command, 1, "", "HTTP 401 unauthorized"),
    )
    result = codex_service._call_codex_once(
        command=["codex", "exec"], cwd=tmp_path, prompt="test", output_file=tmp_path / "missing.json",
        input_index={}, rules_path=tmp_path / "rules.md", root=tmp_path, cancel_event=None, started=0,
    )
    assert result["status"] == "error"
    assert result["technical_error"]["code"] == "codex_auth_required"
    assert "身份验证" in result["summary"]


def test_model_interface_errors_have_distinct_reasons():
    missing = codex_result_parser.classify_failure('404 Model "example" is not available for this group', 1)
    image = codex_result_parser.classify_failure('image input is not supported by this model', 1)
    assert missing["code"] == "codex_model_unavailable"
    assert image["code"] == "codex_model_incompatible"
