"""SC-21-3：本地模拟 Codex（mock）接线测试。

背景：S07 自查本体已修（提交 MD 带题号，索引门禁能过，29 passed），但
MING 真 Codex 仍 403，S07→S08→S09 的评审一步跑不起来。铭浩 2026-12-04
00:21 定：本地建模拟 Codex 返回测试，不再等真实 Codex 登录。

接线方式：``tests/mock_codex.py`` 只替换 ``services.codex_service`` 的
``run_codex_process``（子进程调用）与 ``find_codex_command``（返回假命令
``["codex"]``），其余——索引门禁、prompt 拼装、失败分类、自动重试、
归一化、连续失败计数——全部走真实生产代码。生产代码一行不改。

Mock 返回的分数（85/B、24/30、0/C）是夹具数字，不是真 Codex 的判定；
S08 提交 / S09 回执仍需测试账号/测试环境才能真跑，本文件不伪造云端
提交与回执，那两步仍是 BLOCKED（见交回报告）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import mock_codex
from services import codex_service

# S07 当天 P001 的真实题面与答案（与 tests/test_day_submit_question_ids.py
# 同源；证据 docs/evidence/SC-21/smoke-m1m2-real-machine-20261201.md §S06/S07）。
SC42_P001_LABEL = (
    "P001 Python 入门第 1 讲：第 1 讲：结合本集内容，"
    "说明一个核心概念并给出可验证的操作步骤。"
)
SC42_P001_ANSWER = "核心概念：Python 是解释型、动态类型语言；可验证操作：python --version。"


def _sc42_sections(monkeypatch: pytest.MonkeyPatch, answers, fields, item=None):
    from learning import day_submit_store

    monkeypatch.setattr(
        day_submit_store,
        "_load_homework_json",
        lambda item, task_config: {"answers": answers, "attachments": {}},
    )
    return "\n".join(
        day_submit_store._homework_sections(
            item or {"video_number": 1, "title": "Python 入门第 1 讲"},
            fields,
            {},
        )
    )


def _sc42_workdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """S07 当天的提交 MD（修后格式：题面行带 T001 与“第 1 题”）。"""
    text = _sc42_sections(
        monkeypatch,
        {"T001_q1": SC42_P001_ANSWER},
        [{"key": "T001_q1", "label": SC42_P001_LABEL}],
    )
    md_path = tmp_path / "Day01_正式提交作业.md"
    md_path.write_text("# Day01 正式提交作业\n\n" + text, encoding="utf-8")
    return md_path


def _student_check(workdir: Path, reports_dir: Path) -> dict:
    return codex_service.run_student_check(workdir, {}, reports_dir=reports_dir)


def test_mock_pass_s07_student_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """S07 全链路：索引门禁过 → mock 评审 85/B → 通过，报告文件落盘。"""
    workdir = _sc42_workdir(tmp_path, monkeypatch)
    reports_dir = tmp_path / "reports"
    mock = mock_codex.install_mock(monkeypatch, "pass")

    result = _student_check(workdir, reports_dir)

    assert result["passed"] is True
    assert result["score"] == 85.0
    assert result["grade"] == "B"
    assert result["status"] == "warning"  # verdict 自带一条 MOCK 警告，见 _derive_status
    assert result["engine"] == "codex"
    assert result["technical_error"] is None
    assert result["retryable"] is False
    assert result["codex_command"] == "codex"
    report_file = Path(result["report_file"])
    assert report_file.exists()
    assert json.loads(report_file.read_text(encoding="utf-8"))["score"] == 85
    assert Path(result["input_index_file"]).exists()
    assert len(mock.calls) == 1
    mock_codex.assert_production_command_shape(mock)


def test_mock_pass_30_point_scale(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A3 30 分制：24/30 原样过归一化，不被 clamp 成百分制。"""
    workdir = _sc42_workdir(tmp_path, monkeypatch)
    mock = mock_codex.install_mock(monkeypatch, "pass_30")

    result = _student_check(workdir, tmp_path / "reports")

    assert result["passed"] is True
    assert result["score"] == 24.0
    assert result["max_score"] == 30.0
    assert result["grade"] == "B"
    assert len(mock.calls) == 1


def test_mock_fail_verdict_is_homework_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Codex 判不通过是作业失败（status failed），不是技术错误。"""
    workdir = _sc42_workdir(tmp_path, monkeypatch)
    mock_codex.install_mock(monkeypatch, "fail")

    result = _student_check(workdir, tmp_path / "reports")

    assert result["passed"] is False
    assert result["status"] == "failed"
    assert result["technical_error"] is None
    assert result["retryable"] is False
    assert result["grade"] == "C"
    assert result["score"] == 0.0


def test_mock_pure_403_retried_once_then_schema_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """纯 403 文本：分类器无 403 专支，落 schema_or_output_failed（可重试），
    生产代码自动重试一次，于是 mock 被调 2 次，最终仍是技术错误。"""
    workdir = _sc42_workdir(tmp_path, monkeypatch)
    mock = mock_codex.install_mock(monkeypatch, "auth_403")

    result = _student_check(workdir, tmp_path / "reports")

    assert result["passed"] is False
    assert result["status"] == "error"
    assert result["technical_error"]["code"] == "schema_or_output_failed"
    assert result["retryable"] is True
    assert result["return_code"] == 1
    assert len(mock.calls) == 2


def test_mock_403_with_model_unavailable_not_retried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """MING 实测组合文本（403 + 模型不可用）：先命中模型分支，
    codex_model_unavailable（不可重试），不自动重试，只调 1 次。"""
    workdir = _sc42_workdir(tmp_path, monkeypatch)
    mock = mock_codex.install_mock(monkeypatch, "auth_403_with_model")

    result = _student_check(workdir, tmp_path / "reports")

    assert result["passed"] is False
    assert result["status"] == "error"
    assert result["technical_error"]["code"] == "codex_model_unavailable"
    assert result["retryable"] is False
    assert len(mock.calls) == 1


def test_mock_401_auth_required(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """401：codex_auth_required（不可重试），只调 1 次。"""
    workdir = _sc42_workdir(tmp_path, monkeypatch)
    mock = mock_codex.install_mock(monkeypatch, "auth_401")

    result = _student_check(workdir, tmp_path / "reports")

    assert result["passed"] is False
    assert result["status"] == "error"
    assert result["technical_error"]["code"] == "codex_auth_required"
    assert result["retryable"] is False
    assert len(mock.calls) == 1


def test_mock_timeout_is_retryable_network_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """超时：network_timeout（可重试），超时不自动重试，只调 1 次。"""
    workdir = _sc42_workdir(tmp_path, monkeypatch)
    mock = mock_codex.install_mock(monkeypatch, "timeout")

    result = _student_check(workdir, tmp_path / "reports")

    assert result["passed"] is False
    assert result["status"] == "error"
    assert result["technical_error"]["code"] == "network_timeout"
    assert result["retryable"] is True
    assert "超时" in result["summary"]
    assert result["return_code"] is None
    assert len(mock.calls) == 1


def test_mock_cancelled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """取消：cancelled（可重试），cancelled 标记保留。"""
    workdir = _sc42_workdir(tmp_path, monkeypatch)
    mock = mock_codex.install_mock(monkeypatch, "cancelled")

    result = _student_check(workdir, tmp_path / "reports")

    assert result["passed"] is False
    assert result["status"] == "error"
    assert result["technical_error"]["code"] == "cancelled"
    assert result["retryable"] is True
    assert result["cancelled"] is True
    assert len(mock.calls) == 1


def test_mock_bad_json_then_pass_via_auto_retry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """第一次返回非 JSON（schema 失败可重试）→ 生产自动重试 → 第二次通过。"""
    workdir = _sc42_workdir(tmp_path, monkeypatch)
    mock = mock_codex.install_mock(monkeypatch, "bad_json_then_pass")

    result = _student_check(workdir, tmp_path / "reports")

    assert result["passed"] is True
    assert result["score"] == 85.0
    assert result["status"] == "warning"
    assert len(mock.calls) == 2


def test_mock_index_gate_still_blocks_before_codex(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """门禁仍在：提交 MD 无任何可识别题号时，mock 一次也不被调用，
    自查在调 Codex 之前就以 incomplete_input_index 失败（S07 旧失败原样）。"""
    md_path = tmp_path / "Day01_正式提交作业.md"
    md_path.write_text("# Day01 正式提交作业\n\n只有第 1 讲，没有题号。\n", encoding="utf-8")
    mock = mock_codex.install_mock(monkeypatch, "pass")

    result = _student_check(md_path, tmp_path / "reports")

    assert result["passed"] is False
    assert result["status"] == "error"
    assert result["technical_error"]["code"] == "incomplete_input_index"
    assert result["retryable"] is False
    assert result["return_code"] is None
    assert result["duration_seconds"] == 0
    assert len(mock.calls) == 0


def test_mock_teacher_review_pass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """老师审核入口（run_teacher_review）同样走 mock 评审。"""
    workdir = _sc42_workdir(tmp_path, monkeypatch)
    mock = mock_codex.install_mock(monkeypatch, "pass")

    result = codex_service.run_teacher_review(workdir, {}, reports_dir=tmp_path / "reports")

    assert result["passed"] is True
    assert result["score"] == 85.0
    assert result["grade"] == "B"
    assert len(mock.calls) == 1


def test_mock_missing_cli_reports_unavailable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """mock 不掩盖“本机无 Codex”：find_codex_command 为空时直接报不可用，
    run_codex_process 一次也不被调用。"""
    workdir = _sc42_workdir(tmp_path, monkeypatch)
    monkeypatch.setattr(codex_service, "find_codex_command", lambda *args, **kwargs: None)
    calls = []
    monkeypatch.setattr(codex_service, "run_codex_process", lambda *a, **k: calls.append(1))

    result = _student_check(workdir, tmp_path / "reports")

    assert result["passed"] is False
    assert result["status"] == "error"
    assert result["technical_error"]["code"] in ("codex_missing", "codex_launch_failed")
    assert result["return_code"] is None
    assert calls == []


def test_mock_is_test_only_never_referenced_by_production() -> None:
    """隔离：生产代码（tests/ 之外）没有任何对 mock_codex 的 import/引用；
    mock 文件头写明测试专用，且文件本身只在 tests/ 下。"""
    here = Path(__file__).resolve().parent
    front = here.parent
    mock_path = here / "mock_codex.py"
    assert mock_path.is_file()
    header = mock_path.read_text(encoding="utf-8")
    assert "测试专用" in header
    assert "绝不进生产链路" in header
    hits: list[str] = []
    for dirname in ("services", "workflows", "learning", "storage"):
        prod_dir = front / dirname
        if not prod_dir.is_dir():
            continue
        for py_file in prod_dir.rglob("*.py"):
            if "mock_codex" in py_file.read_text(encoding="utf-8", errors="replace"):
                hits.append(str(py_file))
    assert hits == [], hits
