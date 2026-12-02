from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


def json_parse_variants(text: str) -> list[str]:
    variants: list[str] = []

    def add(candidate: str) -> None:
        candidate = candidate.strip()
        if candidate and candidate not in variants:
            variants.append(candidate)

    add(text)
    add(re.sub(r'"\}\s*\]\s*\}\s*$', r'"]}', text))
    add(re.sub(r",\s*([}\]])", r"\1", text))
    add(re.sub(r'"\}\s*\]\s*\}\s*$', r'"]}', re.sub(r",\s*([}\]])", r"\1", text)))
    return variants


def extract_balanced_json_object(text: str) -> str:
    start = text.find("{")
    if start < 0:
        return ""
    depth = 0
    in_string = False
    escape = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return text[start:]


def parse_json_result(raw: str) -> dict[str, Any]:
    text = raw.strip().lstrip("\ufeff")
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    candidates = json_parse_variants(text)
    balanced = extract_balanced_json_object(text)
    if balanced:
        candidates.extend(json_parse_variants(balanced))
    last_error: json.JSONDecodeError | None = None
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
            raise json.JSONDecodeError("JSON result is not an object", candidate, 0)
        except json.JSONDecodeError as exc:
            last_error = exc
    if last_error:
        raise last_error
    raise json.JSONDecodeError("No JSON object found", text, 0)


def failure_result(
    raw_output: str,
    return_code: int | None,
    duration: float,
    command: list[str],
    output_file: Path | None = None,
) -> dict[str, Any]:
    raw_lower = raw_output.lower()
    safe_command = command
    if "--output-last-message" in safe_command:
        prompt_index = safe_command.index("--output-last-message") + 2
        safe_command = safe_command[:prompt_index]
    summary = "Codex 自查执行失败。"
    issues = ["Codex 没有返回有效的结构化审核结果。"]
    suggestions = ["请重新运行；如果连续失败，请先点击“检测 Codex”确认本机 Codex 能正常连接模型服务。"]

    if output_file is not None and output_file.name.startswith("task-config-"):
        summary = "Codex 解析 md 执行失败。"
        issues = ["Codex 没有返回有效的结构化 task_config JSON。"]
        suggestions = ["请重新导入 md；如果连续失败，先点击“检测 Codex”确认本机 Codex 可以正常连接模型服务。"]

    status_codes = _http_status_codes(raw_output)
    if "client_upgrade_required" in raw_lower or "please upgrade" in raw_lower or "outdated" in raw_lower:
        summary = "Codex CLI 版本过旧。"
        issues = ["当前 Codex CLI 版本低于模型服务要求，无法继续解析。"]
        suggestions = ["请点击“修复 Codex CLI”，或在命令行运行 npm install -g @openai/codex@latest --registry=https://registry.npmjs.org 后重新打开软件。"]
    elif "unexpected argument" in raw_lower:
        summary = "Codex CLI 参数不兼容。"
        issues = ["当前软件调用了此 Codex CLI 不支持的参数。"]
        suggestions = ["请使用更新后的软件版本；如果仍失败，请把日志发给管理员。"]
    elif "invalid schema" in raw_lower or "response_format" in raw_lower or "output_schema" in raw_lower:
        summary = "Codex 结构化输出 schema 不兼容。"
        issues = ["Codex 拒绝了软件传入的 JSON schema，导致结构化结果无法生成。"]
        suggestions = ["请使用更新后的软件版本；如果已经是最新版，请把日志发给管理员修正 schema。"]
    elif status_codes & {"502", "503", "504"} or "service unavailable" in raw_lower or "bad gateway" in raw_lower:
        summary = "Codex 模型服务暂时不可用。"
        issues = ["模型接口返回 5xx 服务端错误，常见原因是网络不稳定、接口中转服务不可用，或服务端临时故障。"]
        suggestions = ["请稍后重试；如果本机 Codex 配置了自定义 base_url，请检查该接口是否可用。"]
    elif "cloudflare" in raw_lower or "__cf_chl" in raw_lower or "challenge-platform" in raw_lower:
        summary = "Codex 模型接口被网页验证或防护拦截。"
        issues = ["模型接口返回了 Cloudflare/网页验证页面，不是正常 API JSON。"]
        suggestions = ["请检查 Codex 配置中的 base_url，尽量使用稳定的官方或管理员提供的接口。"]
    elif "429" in status_codes or _RATE_LIMIT_PATTERN.search(raw_output):
        summary = "Codex 调用次数过多或额度受限。"
        issues = ["模型服务返回了限流信息。"]
        suggestions = ["请稍后重试，或联系管理员检查 Codex 账号/额度。"]
    elif "401" in status_codes or "unauthorized" in raw_lower or "not authenticated" in raw_lower:
        if "remote plugin" in raw_lower and "api key auth is not supported" in raw_lower:
            summary = "Codex 插件同步警告。"
            issues = ["Codex 插件目录同步返回 401，但这通常不影响 md 解析；真正失败原因需要继续查看后面的错误。"]
            suggestions = ["如果只有这个 warning 且 Codex 返回码为 0，可以忽略；如果返回码非 0，请把完整日志发给管理员。"]
        else:
            summary = "Codex API 身份验证未通过。"
            issues = ["Codex CLI 已启动，但模型服务拒绝了当前 API/身份配置。"]
            suggestions = ["请检查 cc-switch/API Key/base_url/provider 配置后重新检测；如果仍失败，请联系管理员。"]
    elif "stream disconnected before completion" in raw_lower:
        summary = "Codex 模型输出中途断开。"
        issues = ["Codex 与模型服务连接中断，模型没有完整返回结构化 JSON。"]
        suggestions = ["请直接重试；如果连续发生，换网络或检查 Codex 的 provider/base_url 配置。"]
    elif "timed out" in raw_lower or "timeout" in raw_lower or "stream disconnected" in raw_lower:
        summary = "Codex 网络连接不稳定。"
        issues = ["Codex 与模型服务连接中断或超时。"]
        suggestions = ["请检查网络后重试；如果作业文件很大，也可以先删除无关大文件再自查。"]

    diagnostics = _diagnostic_lines(raw_output)
    if diagnostics:
        issues = [*issues, "实际报错：" + " ｜ ".join(diagnostics)]
    result = {
        "passed": False,
        "summary": summary,
        "issues": issues,
        "suggestions": suggestions,
        "evidence": [f"Codex 返回码：{return_code}", f"命令：{' '.join(safe_command)}"],
        "raw_output": raw_output[-4000:],
        "engine": "codex",
        "duration_seconds": round(duration, 2),
        "return_code": return_code,
    }
    # D-module structured fault classification: a technical failure is never a
    # homework failure. status=error keeps UI/cloud from showing "作业不合格".
    technical_error = classify_failure(raw_output, return_code)
    result["status"] = "error"
    result["technical_error"] = technical_error
    result["retryable"] = bool(technical_error.get("retryable"))
    if output_file is not None:
        result["report_file"] = str(output_file)
    return result


def normalize_review_result(parsed: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(parsed)
    normalized["passed"] = normalized.get("passed") is True
    normalized["summary"] = str(normalized.get("summary") or "")
    grade = normalized.get("grade") or normalized.get("rating") or normalized.get("level") or normalized.get("等级")
    normalized["grade"] = str(grade or "").strip()
    grade_reason = normalized.get("grade_reason") or normalized.get("rating_reason") or normalized.get("level_reason") or normalized.get("评级理由")
    normalized["grade_reason"] = str(grade_reason or "").strip()
    score = normalized.get("score")
    try:
        if score not in (None, ""):
            normalized["score"] = float(score)
    except (TypeError, ValueError):
        normalized["score"] = 0.0 if not normalized["passed"] else 100.0
    for key in ["issues", "warnings", "suggestions", "evidence"]:
        value = normalized.get(key)
        if isinstance(value, list):
            normalized[key] = [str(item) for item in value]
        elif value in (None, ""):
            normalized[key] = []
        else:
            normalized[key] = [str(value)]
    return normalized


def _has_any(text: str, markers: tuple[str, ...]) -> bool:
    return any(marker in text for marker in markers)


_HTTP_STATUS_CONTEXT = re.compile(
    r"(?i)(?:http/[\d.]+\s+|https?://\S*\s+)?\b(?:status(?:_code)?|error(?:_code)?|code|response|returned|http)\b"
    r"[^\n]{0,24}?\b([45]\d\d)\b"
)
_HTTP_STATUS_REASON = re.compile(
    r"(?i)\b([45]\d\d)\s+(?:too many requests|service unavailable|bad gateway|gateway timeout|"
    r"internal server error|unauthorized|forbidden)\b"
)
_RATE_LIMIT_PATTERN = re.compile(
    r"(?i)(?:too many requests|rate[ _-]?limit(?:ed|_exceeded)?|quota (?:exceeded|exhausted)|"
    r"usage limit (?:reached|exceeded)|insufficient_quota)"
)


def _http_status_codes(text: str) -> set[str]:
    """只认带上下文的 HTTP 状态码。

    裸数字 ``429``/``503`` 在作业正文、题号、时间戳里都可能出现，
    直接 ``"429" in text`` 会把「模型答了带 429 的题」误判成限流。
    """
    codes: set[str] = set()
    for pattern in (_HTTP_STATUS_CONTEXT, _HTTP_STATUS_REASON):
        for match in pattern.finditer(text):
            codes.add(match.group(1))
    for line in text.splitlines():
        stripped = line.strip()
        if re.fullmatch(r"[45]\d\d", stripped):
            codes.add(stripped)
    return codes


def _diagnostic_lines(text: str, limit: int = 3) -> list[str]:
    """挑出真正像报错的行，让弹窗能显示实际原因而不是笼统归类。"""
    picked: list[str] = []
    for line in reversed(str(text or "").splitlines()):
        stripped = line.strip()
        if not stripped or len(stripped) > 400:
            continue
        lowered = stripped.lower()
        if not any(marker in lowered for marker in (
            "error", "failed", "exception", "traceback", "status", "429", "401", "502", "503", "504",
            "refused", "timeout", "timed out", "denied", "quota", "limit",
        )):
            continue
        picked.append(stripped[:180])
        if len(picked) >= limit:
            break
    return list(reversed(picked))


MANUAL_REVIEW_TRIGGER_CODES: tuple[str, ...] = ("schema_or_output_failed", "network_timeout", "cancelled")


def apply_manual_review_fallback(
    result: dict[str, Any],
    consecutive_failures: int,
    threshold: int = 3,
) -> dict[str, Any]:
    """Downgrade repeated technical failures to needs_manual_review.

    When the same homework keeps failing with a retryable technical error
    (schema_or_output_failed / network_timeout / cancelled) for ``threshold``
    consecutive attempts, stop the automatic loop and hand the homework to a
    human teacher.  The homework is never judged as failed/passed by the
    automatic tool in that case.
    """
    if result.get("status") != "error":
        return result
    code = (result.get("technical_error") or {}).get("code")
    if code not in MANUAL_REVIEW_TRIGGER_CODES:
        return result
    if consecutive_failures < threshold:
        return result
    downgraded = dict(result)
    downgraded["status"] = "needs_manual_review"
    downgraded["technical_error"] = None
    downgraded["retryable"] = False
    downgraded["summary"] = "自动审核连续失败，本次作业不自动判定通过或不合格，请老师人工复核。"
    downgraded.setdefault("issues", [])
    downgraded["issues"] = [
        "自动审核工具连续 %d 次未能返回有效结果，已转人工复核。" % threshold,
        *[issue for issue in downgraded["issues"] if issue != "自动审核工具连续 %d 次未能返回有效结果，已转人工复核。" % threshold],
    ]
    return downgraded


def _derive_status(normalized: dict[str, Any], technical_error: dict[str, Any] | None, needs_human: bool) -> str:
    """Derive the unified D-module status from a normalized result.

    Order of precedence:
      1. any technical_error -> "error"  (never pretend a technical failure is a homework failure)
      2. explicit human-review request -> "needs_manual_review"
      3. passed with warnings -> "warning"
      4. passed -> "passed"
      5. otherwise -> "failed"
    """
    if technical_error:
        return "error"
    if needs_human:
        return "needs_manual_review"
    if normalized.get("passed") is True:
        return "warning" if normalized.get("warnings") else "passed"
    return "failed"


def normalize_review_result_v2(
    parsed: dict[str, Any],
    *,
    rule_version: str = "",
    input_snapshot_id: str = "",
    technical_error: dict[str, Any] | None = None,
    retryable: bool = False,
    eval_total: float | None = None,
) -> dict[str, Any]:
    """Normalize a Codex review result into the unified D-module structure.

    Keeps every legacy field produced by :func:`normalize_review_result` and adds
    the structured fields required by the D-module result contract:
    schema_version / status / max_score / technical_error / retryable /
    rule_version / input_snapshot_id.  Score is clamped to ``0 <= score <= max_score``.

    ``technical_error`` must be a dict like ``{"code": ..., "message": ..., "retryable": ...}``
    produced by :func:`classify_failure`, or ``None`` for a genuine review outcome.

    ``eval_total`` 是调用方从老师规则/评分块里取到的本题满分（如 Python 172 集
    每卡 total=30）。Codex 回了 ``max_score`` 就以 Codex 为准；没回才用
    ``eval_total`` 兜底；都没有才默认 100.0。没有这一层兜底时，30 分制的 24 分
    会以 max_score=100 入库，后端 percent_of 会显示成 24.0 而不是 80.0。
    """
    normalized = normalize_review_result(parsed)

    raw_max_score = parsed.get("max_score")
    try:
        max_score = float(raw_max_score) if raw_max_score not in (None, "") else None
    except (TypeError, ValueError):
        max_score = None
    if max_score is None or max_score <= 0:
        try:
            max_score = float(eval_total) if eval_total not in (None, "") else None
        except (TypeError, ValueError):
            max_score = None
    if max_score is None or max_score <= 0:
        max_score = 100.0

    raw_score = normalized.get("score")
    try:
        score = float(raw_score) if raw_score not in (None, "") else (100.0 if normalized.get("passed") else 0.0)
    except (TypeError, ValueError):
        score = 100.0 if normalized.get("passed") else 0.0
    score = min(max(score, 0.0), max_score)

    normalized["score"] = score
    normalized["max_score"] = max_score
    normalized["schema_version"] = "1.0"
    needs_human = bool(parsed.get("needs_human_review") or parsed.get("needs_manual_review"))
    normalized["status"] = _derive_status(normalized, technical_error, needs_human)
    normalized["technical_error"] = technical_error
    normalized["retryable"] = bool(retryable) if technical_error else False
    normalized["rule_version"] = str(rule_version or "")
    normalized["input_snapshot_id"] = str(input_snapshot_id or "")
    return normalized


def classify_failure(raw_output: str, return_code: int | None) -> dict[str, Any]:
    """Classify a Codex failure into a structured technical error.

    Returns ``{"code", "message", "retryable"}`` using the D-module fault codes
    (codex_missing / codex_auth_required / codex_launch_failed / network_timeout /
    schema_or_output_failed).  A technical failure is never mapped to a homework
    failure: the caller must set ``status="error"`` and keep ``passed=False``.
    """
    raw_lower = str(raw_output or "").lower()
    if "model" in raw_lower and _has_any(raw_lower, (
        "is not available for this group", "not available for this group", "model_not_found", "model not found",
        "unknown model", "invalid model", "model does not exist",
    )):
        return {
            "code": "codex_model_unavailable",
            "message": "当前 Codex 接口不支持配置的模型，请在 Codex 中切换可用模型后重试。",
            "retryable": False,
        }
    if "image" in raw_lower and _has_any(raw_lower, ("not supported", "unsupported", "not available")):
        return {
            "code": "codex_model_incompatible",
            "message": "当前 Codex 模型接口不支持图片输入；本次作业有图片证据，请切换支持图片的模型后重试。",
            "retryable": False,
        }
    if not raw_lower.strip():
        return {
            "code": "schema_or_output_failed",
            "message": "Codex 没有返回任何可解析的输出。",
            "retryable": True,
        }
    if _has_any(raw_lower, ("command not found", "不是内部或外部命令", "no such file or directory", "cannot find")):
        return {
            "code": "codex_missing",
            "message": "未找到 Codex CLI 可执行文件。",
            "retryable": False,
        }
    if _has_any(raw_lower, ("unexpected argument", "client_upgrade_required", "please upgrade", "outdated")):
        return {
            "code": "codex_launch_failed",
            "message": "Codex CLI 版本或参数不兼容，无法继续执行。",
            "retryable": True,
        }
    if _has_any(raw_lower, ("invalid schema", "response_format", "output_schema")):
        return {
            "code": "schema_or_output_failed",
            "message": "Codex 拒绝了软件传入的 JSON schema，结构化结果无法生成。",
            "retryable": True,
        }
    status_codes = _http_status_codes(raw_output)
    if (
        _RATE_LIMIT_PATTERN.search(raw_output)
        or status_codes & {"429", "502", "503", "504"}
        or _has_any(
            raw_lower,
            ("service unavailable", "bad gateway", "cloudflare", "challenge-platform", "timed out", "timeout", "stream disconnected"),
        )
    ):
        return {
            "code": "network_timeout",
            "message": "Codex 与模型服务连接中断、超时或受限。",
            "retryable": True,
        }
    if "401" in status_codes or _has_any(raw_lower, ("unauthorized", "not authenticated")):
        return {
            "code": "codex_auth_required",
            "message": "Codex API 身份验证未通过，需要重新登录或检查认证配置。",
            "retryable": False,
        }
    if _has_any(raw_lower, ("api key", "apikey", "base_url", "provider", "cc-switch", "cc_switch")):
        return {
            "code": "codex_auth_required",
            "message": "Codex API/模型服务配置异常，需要检查配置后重试。",
            "retryable": False,
        }
    return {
        "code": "schema_or_output_failed",
        "message": "Codex 没有返回有效的结构化审核结果。",
        "retryable": True,
    }
