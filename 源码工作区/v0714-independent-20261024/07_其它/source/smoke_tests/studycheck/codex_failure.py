from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from services import codex_service as cs
from services import codex_result_parser as rp

GOOD_JSON = json.dumps(
    {"passed": True, "grade": "A", "score": 95, "summary": "很好", "issues": [], "warnings": [], "suggestions": [], "evidence": []},
    ensure_ascii=False,
)


def main() -> int:
    # ---- classify_failure: 技术故障与作业问题分离 ----
    cases = [
        ("", "schema_or_output_failed"),
        ("401 unauthorized", "codex_auth_required"),
        ("not authenticated", "codex_auth_required"),
        ("api key base_url provider", "codex_auth_required"),
        ("unexpected argument", "codex_launch_failed"),
        ("client_upgrade_required", "codex_launch_failed"),
        ("invalid schema response_format", "schema_or_output_failed"),
        ("503 service unavailable", "network_timeout"),
        ("429 rate limit", "network_timeout"),
        ("cloudflare challenge-platform", "network_timeout"),
        ("timed out", "network_timeout"),
        ("random noise", "schema_or_output_failed"),
    ]
    for raw, expect in cases:
        t = rp.classify_failure(raw, 1)
        assert t["code"] == expect, (raw, t)
        assert {"code", "message", "retryable"} <= set(t)

    # ---- failure_result: 结构化故障码 + status=error（不判作业失败）----
    f = rp.failure_result("401 unauthorized", 1, 1.5, ["codex", "exec"])
    assert f["status"] == "error"
    assert f["technical_error"]["code"] == "codex_auth_required"
    assert f["retryable"] is False
    assert f["passed"] is False

    # ---- unavailable_result: codex_missing vs codex_launch_failed ----
    u = cs.unavailable_result({"ok": False, "summary": "未找到 Codex CLI。", "command": "", "error": "x"})
    assert u["status"] == "error" and u["technical_error"]["code"] == "codex_missing"
    u2 = cs.unavailable_result({"ok": False, "summary": "启动失败", "command": "codex.cmd", "error": "y"})
    assert u2["technical_error"]["code"] == "codex_launch_failed"

    # ---- apply_manual_review_fallback: 连续失败转人工 ----
    err = {"status": "error", "passed": False, "technical_error": {"code": "schema_or_output_failed", "retryable": True}, "retryable": True, "issues": []}
    assert rp.apply_manual_review_fallback(err, 1)["status"] == "error"
    d = rp.apply_manual_review_fallback(err, 3)
    assert d["status"] == "needs_manual_review"
    assert d["technical_error"] is None and d["retryable"] is False
    assert "人工复核" in d["summary"]
    assert rp.apply_manual_review_fallback({"status": "error", "technical_error": {"code": "codex_missing", "retryable": False}}, 3)["status"] == "error"
    assert rp.apply_manual_review_fallback({"status": "passed", "passed": True}, 3)["status"] == "passed"

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        work = td / "hw"
        work.mkdir()
        (work / "answers.md").write_text("1+1=2", encoding="utf-8")
        homework = work / "homework"
        homework.mkdir()
        evidence_image = homework / "answer.png"
        evidence_image.write_bytes(b"\x89PNG\r\n\x1a\nsynthetic")
        rules = td / "rule.md"
        rules.write_text("老师规则", encoding="utf-8")
        reports = td / "reports"
        reports.mkdir()
        meta = {"student_name": "t", "student_id": "1", "assignment_name": "a", "learning_day_label": "d1"}

        # ---- 相同解析错误最多自动重试一次；第二次成功则通过 ----
        calls = {"n": 0, "commands": []}

        def fake_run(*args, **kwargs):
            calls["n"] += 1
            calls["commands"].append(args[0])
            if calls["n"] == 1:
                return SimpleNamespace(stdout="this is not json", stderr="", returncode=0)
            return SimpleNamespace(stdout=GOOD_JSON, stderr="", returncode=0)

        with patch("services.codex_service.find_codex_command", return_value=["codex.cmd"]), patch(
            "services.codex_service.run_codex_process", side_effect=fake_run
        ):
            r = cs.call_codex(work, rules, "学生自查", meta, reports_dir=reports)
        assert calls["n"] == 2
        assert all("--image" in command for command in calls["commands"])
        assert all(str(evidence_image.resolve()) in command for command in calls["commands"])
        assert r["status"] == "passed" and r["passed"] is True and r["score"] == 95.0
        assert r["engine"] == "codex" and r["rule_version"] and r["input_snapshot_id"]

        # ---- 两次都失败：不无限重试 ----
        calls2 = {"n": 0}

        def fake_run2(*args, **kwargs):
            calls2["n"] += 1
            return SimpleNamespace(stdout="still not json", stderr="", returncode=0)

        with patch("services.codex_service.find_codex_command", return_value=["codex.cmd"]), patch(
            "services.codex_service.run_codex_process", side_effect=fake_run2
        ):
            r2 = cs.call_codex(work, rules, "学生自查", meta, reports_dir=reports)
        assert calls2["n"] == 2
        assert r2["status"] == "error" and r2["technical_error"]["code"] == "schema_or_output_failed" and r2["retryable"] is True

        # ---- 超时：不自动重试 ----
        with patch("services.codex_service.find_codex_command", return_value=["codex.cmd"]), patch(
            "services.codex_service.run_codex_process",
            side_effect=lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("codex", 600)),
        ):
            r3 = cs.call_codex(work, rules, "学生自查", meta, reports_dir=reports)
        assert r3["status"] == "error" and r3["technical_error"]["code"] == "network_timeout"

        # ---- run_student_check: 连续 3 次可重试失败 -> needs_manual_review；成功重置 ----
        # 注：run_student_check 支持注入 reports_dir，测试期间必须隔离到临时目录
        cs._reset_failure_counter(work, reports_dir=reports)

        def fake_bad(*a, **k):
            return SimpleNamespace(stdout="bad", stderr="", returncode=0)

        for _ in range(2):
            with patch("services.codex_service.find_codex_command", return_value=["codex.cmd"]), patch(
                "services.codex_service.run_codex_process", side_effect=fake_bad
            ):
                assert cs.run_student_check(work, meta, cancel_event=None, reports_dir=reports)["status"] == "error"
        # 模拟程序重启：内存缓存清空后仍应从 user_data/config 恢复计数。
        cs._consecutive_retryable_failures.clear()
        with patch("services.codex_service.find_codex_command", return_value=["codex.cmd"]), patch(
            "services.codex_service.run_codex_process", side_effect=fake_bad
        ):
            r6 = cs.run_student_check(work, meta, cancel_event=None, reports_dir=reports)
        assert r6["status"] == "needs_manual_review"
        with patch("services.codex_service.find_codex_command", return_value=["codex.cmd"]), patch(
            "services.codex_service.run_codex_process",
            side_effect=lambda *a, **k: SimpleNamespace(stdout=GOOD_JSON, stderr="", returncode=0),
        ):
            assert cs.run_student_check(work, meta, cancel_event=None, reports_dir=reports)["status"] == "passed"
        with patch("services.codex_service.find_codex_command", return_value=["codex.cmd"]), patch(
            "services.codex_service.run_codex_process", side_effect=fake_bad
        ):
            assert cs.run_student_check(work, meta, cancel_event=None, reports_dir=reports)["status"] == "error"

    print(json.dumps({"ok": True, "parser": "codex_failure"}, ensure_ascii=False))
    return 0


def test_codex_failure() -> None:
    assert main() == 0
