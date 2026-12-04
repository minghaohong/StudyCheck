"""本地模拟 Codex（MOCK）——测试专用夹具，绝不进生产链路。

用途：SC-21-3（S07 自查）不再等 MING 真 Codex 登录修好。测试里用
``install_mock(monkeypatch, scenario)`` 把 ``services.codex_service`` 的
**唯一一道子进程缝** ``run_codex_process`` 换成这个假实现（同时把
``find_codex_command`` 换成返回 ``["codex"]`` 的假命令），让 S07 自查链路
在没有真 Codex 的机器上也能跑通。

只假装这一层，其余全部走真实生产代码，不绕过、不短路：

- 索引门禁（``build_input_index`` / ``check_index_completeness``）：提交 MD
  无可识别题号时仍在调 Codex 之前拦下，mock 一次也不会被调用；
- prompt 拼装与 ``codex exec ... --output-last-message <file> -`` 命令形态；
- ``_call_codex_once`` 的失败分类（``classify_failure``）与自动重试
  （schema 失败只重试一次；超时/取消不自动重试）；
- ``normalize_review_result_v2`` 的归一化（score/max_score/grade/status）；
- ``run_student_check`` 的连续失败计数与人工复核降级。

Mock 返回的分数是**夹具数字，不是真 Codex 的判定**：``pass`` 场景的
85/B 直接沿用 2026-12-01 S07 重跑的本地 stub verdict
（``C:\\Users\\hong2\\sc21-s07-rerun\\stub_codex.py``），只把 STUB 字样
换成 MOCK；30 分制场景的 24/30 是 A3 十分换算（P04/方案 B）的口径。
任何人都不许把 mock 的分数当成学生的真实成绩。

场景（``scenario_steps(name)``）：

- ``pass``：Codex 判通过，85 分 / B（百分制）。
- ``pass_30``：Codex 判通过，24 分 / 满分 30（A3 30 分制）。
- ``fail``：Codex 判不通过，0 分 / C（作业失败，不是技术错误）。
- ``auth_403``：rc=1，stderr 是 MING 真机实测原文
  ``Failed to refresh token status=403 Forbidden``。生产分类器对纯 403
  文本没有单独分支，落到 ``schema_or_output_failed``（可重试），于是
  ``call_codex`` 会自动重试一次（mock 会被调 2 次）。
- ``auth_403_with_model``：rc=1，stderr 是 MING 真机实测的组合原文
  （403 + ``Model is not available for this group / HTTP 404``）。分类器
  先命中模型不可用分支 → ``codex_model_unavailable``（不可重试），
  不自动重试（mock 只被调 1 次）。
- ``auth_401``：rc=1，``HTTP 401 Unauthorized`` → ``codex_auth_required``。
- ``timeout``：抛 ``subprocess.TimeoutExpired`` → ``network_timeout``。
- ``cancelled``：抛 ``CodexProcessCancelled`` → ``cancelled``。
- ``empty_output``：rc=0 但 stdout 是非 JSON、也不写 output 文件 →
  ``failure_result``，``schema_or_output_failed``（可重试）。
- ``bad_json_then_pass``：第一次同上（触发自动重试），第二次给通过
  verdict，验证“失败一次后重试成功”的分支。

生产代码（``services/``、``workflows/``、``learning/``、``storage/``）里
**没有任何**对本文件的 import 或引用；测试 ``test_sc21_3_mock_codex.py``
里有 grep 断言守着这一条。本文件只允许出现在 ``tests/`` 下。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any


# 假命令：只出现在测试注入后的 call_codex 返回值里（``codex_command`` 字段），
# 绝不对应真实可执行文件。
MOCK_COMMAND = ["codex"]

# MING 真机 2026-12-01 实测的 Codex 失败 stderr 原文（证据
# docs/evidence/SC-21/smoke-m1m2-real-machine-20261201.md §S03；
# codex_invocations.jsonl 显示 4 次调用全部 rc=1）。
REAL_403_STDERR = "Failed to refresh token status=403 Forbidden"
REAL_403_WITH_MODEL_STDERR = (
    "Failed to refresh token status=403 Forbidden\n"
    "Model is not available for this group / HTTP 404"
)
REAL_401_STDERR = "HTTP 401 Unauthorized"

# 生产命令的固定形态（无图片、无 --model 时；见 services/codex_service.py
# call_codex）。mock 收到命令先校验这一段，生产改了调用形态测试会立刻红。
EXPECTED_COMMAND_PREFIX = [
    "codex",
    "exec",
    "--cd",
    ".",
    "--sandbox",
    "read-only",
    "--skip-git-repo-check",
    "--ephemeral",
    "--output-last-message",
]


def pass_verdict() -> dict[str, Any]:
    """通过 verdict：85 分 / B，与 2026-12-01 S07 重跑的 stub 结论一致。

    分数是夹具数字，不是真 Codex 的判定。
    """
    return {
        "passed": True,
        "grade": "B",
        "score": 85,
        "grade_reason": "MOCK verdict for pipeline verification only; not a real Codex judgment.",
        "summary": "MOCK: submission reached the reviewer and scored 85. This score is from the local mock, not from Codex.",
        "issues": [],
        "warnings": [
            "MOCK verdict: real Codex scoring still needs a working Codex login (MING Codex is 403-broken)."
        ],
        "suggestions": [],
        "evidence": ["MOCK verdict produced by tests/mock_codex.py."],
    }


def pass_30_verdict() -> dict[str, Any]:
    """通过 verdict：24 分 / 满分 30（A3 30 分制，P04/方案 B 口径）。"""
    verdict = pass_verdict()
    verdict.update(
        {
            "score": 24,
            "max_score": 30,
            "grade_reason": "MOCK verdict (30-point scale) for pipeline verification only; not a real Codex judgment.",
            "summary": "MOCK: submission reached the reviewer and scored 24/30. This score is from the local mock, not from Codex.",
        }
    )
    return verdict


def fail_verdict() -> dict[str, Any]:
    """不通过 verdict：0 分 / C。作业失败，不是技术错误。"""
    return {
        "passed": False,
        "grade": "C",
        "score": 0,
        "max_score": 100,
        "grade_reason": "MOCK verdict for pipeline verification only; not a real Codex judgment.",
        "summary": "MOCK: submission did not pass review.",
        "issues": ["MOCK: answer does not cover the required concept."],
        "warnings": [],
        "suggestions": ["MOCK: revise the answer and resubmit."],
        "evidence": ["MOCK verdict produced by tests/mock_codex.py."],
    }


def scenario_steps(name: str) -> list[tuple]:
    """按场景名返回步骤列表。

    步骤有三种：``("verdict", verdict_dict)``（rc=0，把 verdict 写进
    ``--output-last-message`` 文件）；``("rc", returncode, stdout, stderr,
    verdict_or_None)``（按给定返回码与输出应答，verdict 非空时也写文件）；
    ``("raise", exc)``（直接抛异常，如超时/取消）。步骤耗尽后重复最后一步，
    这样生产代码的“失败后自动重试一次”会再次命中同一场景。
    """
    if name == "pass":
        return [("verdict", pass_verdict())]
    if name == "pass_30":
        return [("verdict", pass_30_verdict())]
    if name == "fail":
        return [("verdict", fail_verdict())]
    if name == "auth_403":
        return [("rc", 1, "", REAL_403_STDERR, None)]
    if name == "auth_403_with_model":
        return [("rc", 1, "", REAL_403_WITH_MODEL_STDERR, None)]
    if name == "auth_401":
        return [("rc", 1, "", REAL_401_STDERR, None)]
    if name == "timeout":
        return [("raise", subprocess.TimeoutExpired(cmd=["codex"], timeout=600))]
    if name == "cancelled":
        from services.codex_cli_runtime import CodexProcessCancelled

        return [("raise", CodexProcessCancelled("用户已取消本次 Codex 自查。"))]
    if name == "empty_output":
        return [("rc", 0, "this is not json", "", None)]
    if name == "bad_json_then_pass":
        return [
            ("rc", 0, "this is not json", "", None),
            ("verdict", pass_verdict()),
        ]
    raise ValueError(f"unknown mock_codex scenario: {name!r}")


class MockCodex:
    """假装成 ``services.codex_service.run_codex_process`` 的可调用对象。"""

    def __init__(self, steps: list[tuple]) -> None:
        self._steps = list(steps)
        self.calls: list[dict[str, Any]] = []

    @staticmethod
    def output_file_of(command: list[str]) -> Path | None:
        if "--output-last-message" in command:
            index = command.index("--output-last-message")
            if index + 1 < len(command):
                return Path(command[index + 1])
        return None

    def _next_step(self) -> tuple:
        if not self._steps:
            raise AssertionError("MockCodex: scenario has no steps")
        step = self._steps[0]
        if len(self._steps) > 1:
            self._steps.pop(0)
        return step

    def _write_verdict(self, command: list[str], verdict: dict[str, Any]) -> str:
        output_file = self.output_file_of(command)
        if output_file is None:
            return json.dumps(verdict, ensure_ascii=False)
        output_file.parent.mkdir(parents=True, exist_ok=True)
        output_file.write_text(json.dumps(verdict, ensure_ascii=False), encoding="utf-8")
        return ""

    def __call__(
        self,
        command: list[str],
        *,
        cwd: Path,
        timeout: int,
        input_text: str | None = None,
        cancel_event: Any | None = None,
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append(
            {
                "command": list(command),
                "cwd": cwd,
                "timeout": timeout,
                "input_text": input_text,
                "cancel_event": cancel_event,
            }
        )
        step = self._next_step()
        kind = step[0]
        if kind == "raise":
            raise step[1]
        if kind == "verdict":
            stdout = self._write_verdict(command, step[1])
            return subprocess.CompletedProcess(command, 0, stdout, "")
        if kind == "rc":
            _, returncode, stdout, stderr, verdict = step
            if verdict is not None:
                stdout = self._write_verdict(command, verdict)
            return subprocess.CompletedProcess(command, returncode, stdout, stderr)
        raise AssertionError(f"MockCodex: unknown step kind {kind!r}")

    def install(self, monkeypatch) -> "MockCodex":
        """把 mock 接到 codex_service 上（只影响当前测试，monkeypatch 兜底）。"""
        from services import codex_service

        monkeypatch.setattr(
            codex_service, "find_codex_command", lambda *args, **kwargs: list(MOCK_COMMAND)
        )
        monkeypatch.setattr(codex_service, "run_codex_process", self)
        return self


def install_mock(monkeypatch, scenario: str = "pass") -> MockCodex:
    """建一个场景 mock 并接到 codex_service 上，返回 mock（可查 calls）。"""
    return MockCodex(scenario_steps(scenario)).install(monkeypatch)


def assert_production_command_shape(mock: MockCodex) -> None:
    """断言 mock 收到的每次调用都是生产代码拼出来的真实命令形态。"""
    assert mock.calls, "mock 从未被调用：生产代码根本没走到 Codex 调用点"
    for call in mock.calls:
        command = call["command"]
        assert command[: len(EXPECTED_COMMAND_PREFIX)] == EXPECTED_COMMAND_PREFIX, command
        assert command[-1] == "-", command
        assert "自查输入索引" in (call["input_text"] or ""), "prompt 里没有自查输入索引"
        assert call["timeout"] == 600, call["timeout"]
