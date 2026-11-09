"""v0.9.12：Codex 失败归因不能被「裸数字」带偏。

线上复现：学生的 Codex 本身可用，自查却弹「Codex 调用次数过多或额度受限」。
根因是旧逻辑用 ``"429" in raw_output`` / ``"503" in raw_output`` 判断限流与故障，
而 raw_output 里包含作业正文和模型回话，题号、页码、时间戳里出现 429/503 都会被当成限流。

新的判定只认带上下文的状态码（``HTTP/1.1 429``、``status 503``、``429 Too Many Requests``），
并把真正像报错的行附到 issues 里，避免学生只看到一句笼统归类。
"""
from __future__ import annotations

import sys

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from services.codex_result_parser import classify_failure, failure_result  # noqa: E402


def _fail(raw: str) -> dict:
    return failure_result(raw, 1, 1.2, ["codex", "exec"])


def test_plain_numbers_in_homework_text_are_not_rate_limit() -> None:
    raw = (
        "题目 429：请计算……\n"
        "第 503 页的表格里 401 号实验数据缺失。\n"
        "Error: 模型返回的内容不是合法 JSON。\n"
    )
    result = _fail(raw)
    assert "额度受限" not in result["summary"]
    assert result["status"] == "error"
    assert classify_failure(raw, 1)["code"] == "schema_or_output_failed"


def test_real_429_with_http_context_is_rate_limit() -> None:
    raw = "HTTP/1.1 429 Too Many Requests\nretry-after: 30\n"
    assert "额度受限" in _fail(raw)["summary"]
    assert classify_failure(raw, 1)["code"] == "network_timeout"


def test_502_gateway_error_is_reported_as_service_unavailable() -> None:
    raw = "Error code: 502 - Bad gateway from upstream provider\n"
    summary = _fail(raw)["summary"]
    assert "暂时不可用" in summary
    assert classify_failure(raw, 1)["code"] == "network_timeout"


def test_401_status_line_still_maps_to_auth_problem() -> None:
    raw = "status code 401\nUnauthorized\n"
    assert "身份验证未通过" in _fail(raw)["summary"]
    assert classify_failure(raw, 1)["code"] == "codex_auth_required"


def test_diagnostic_line_is_attached_to_issues() -> None:
    raw = "startup ok\nFatal: codex exec failed: unexpected end of JSON input\n"
    issues = _fail(raw)["issues"]
    assert any("实际报错" in item and "unexpected end of JSON input" in item for item in issues)
