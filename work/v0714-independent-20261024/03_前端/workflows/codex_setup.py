from __future__ import annotations

import time
from typing import Any, Callable

from services import codex_service


_STRUCTURED_JSON_READY_CACHE: dict[str, Any] = {}
_STRUCTURED_JSON_READY_TTL_SECONDS = 30 * 60


def _status(
    status_code: str,
    user_message: str,
    software_action: str,
    next_allowed_action: str,
) -> dict[str, str]:
    return {
        "status_code": status_code,
        "user_message": user_message,
        "software_action": software_action,
        "next_allowed_action": next_allowed_action,
    }


def _with_status(payload: dict[str, Any], status: dict[str, str]) -> dict[str, Any]:
    payload["status"] = status
    payload.update(status)
    return payload


def _combined_text(*parts: Any) -> str:
    values: list[str] = []
    for part in parts:
        if isinstance(part, dict):
            values.extend(str(value or "") for value in part.values())
        elif isinstance(part, (list, tuple)):
            values.extend(str(value or "") for value in part)
        else:
            values.append(str(part or ""))
    return "\n".join(values).lower()


def _has_any(text: str, markers: tuple[str, ...]) -> bool:
    return any(marker in text for marker in markers)


def classify_setup_status(setup_status: dict[str, Any]) -> dict[str, str]:
    node_status = setup_status.get("node") or {}
    npm_status = setup_status.get("npm") or {}
    codex_status = setup_status.get("codex") or {}
    nodejs_environment_ok = bool(setup_status.get("nodejs_environment_ok"))

    if codex_status.get("ok"):
        if nodejs_environment_ok:
            return _status("codex_command_ok", "Codex 命令行工具可用。", "允许继续做 Codex 调用检测。", "click_detect_or_submit")
        return _status(
            "codex_command_ok",
            "Codex 命令行工具可用；Node.js 环境不完整，安装或升级前需要先处理 Node.js。",
            "允许继续做 Codex 调用检测，但安装/升级前需要引导安装 Node.js。",
            "click_detect_or_install_nodejs",
        )
    if not node_status.get("ok"):
        return _status("nodejs_missing", "未找到可用的 Node.js。", "打开 Node.js 官网引导安装，禁止执行 Codex 安装命令。", "install_nodejs")
    if not npm_status.get("ok"):
        return _status("nodejs_incomplete", "Node.js 环境不完整，未找到可用的安装工具。", "引导重装 Node.js，禁止执行 Codex 安装命令。", "install_nodejs")
    if not str(codex_status.get("command") or "").strip():
        return _status("codex_missing", "未安装 Codex 命令行工具。", "启用修复入口，允许通过 Node.js 安装工具安装 Codex CLI。", "repair_codex_cli")
    return _status(
        "codex_launch_failed",
        "Codex 命令入口存在，但无法正常启动。",
        "保留错误详情，允许重新安装或升级 Codex CLI。",
        "repair_codex_cli",
    )


def classify_probe_status(command_status: dict[str, Any], probe_status: dict[str, Any]) -> dict[str, str]:
    if not command_status.get("ok"):
        return classify_setup_status({"codex": command_status, "node": {"ok": True}, "npm": {"ok": True}, "nodejs_environment_ok": True})
    if probe_status.get("ok"):
        return _status("codex_exec_ok", "Codex 调用检测通过。", "标记为可自查。", "submit")

    text = _combined_text(
        probe_status.get("summary"),
        probe_status.get("error"),
        probe_status.get("suggestion"),
        probe_status.get("raw_output"),
    )
    model_unavailable, model_name = codex_service.unavailable_model_from_text(
        probe_status.get("summary"),
        probe_status.get("error"),
        probe_status.get("raw_output"),
    )
    if model_unavailable:
        return _status(
            "model_unavailable",
            f"Codex 配置的模型 {model_name or '（未知）'} 不可用（服务返回 404 / Model is not available）。",
            "导入/自查会自动去掉 --model 用账号默认模型重试；仍失败则回退本地 Markdown 解析器。",
            "check_model_config_then_detect",
        )
    if _has_any(text, ("api key", "apikey", "base_url", "provider", "unauthorized", "not authenticated", "401", "model", "cc-switch", "cc_switch")):
        return _status(
            "cc_switch_api_failed",
            "cc-switch/API 配置异常，Codex 命令能启动但无法完成模型调用。",
            "不提示登录命令；提示检查 API、模型服务或 cc-switch 配置。",
            "check_api_config_then_detect",
        )
    if _has_any(text, ("invalid schema", "response_format", "output_schema", "schema", "json")):
        return _status(
            "schema_or_output_failed",
            "Codex 返回格式异常，软件没有拿到合格的结构化结果。",
            "允许重新检测；连续失败时提示联系管理员检查 schema 或提示词。",
            "retry_detect_or_contact_admin",
        )
    if _has_any(text, ("timeout", "timed out", "503", "service unavailable", "429", "rate limit", "stream disconnected", "cloudflare", "challenge-platform")):
        return _status(
            "network_or_model_failed",
            "网络或模型服务暂时不可用。",
            "保留重新检测入口，不自动重装 Codex CLI。",
            "retry_detect",
        )
    if _has_any(text, ("unexpected argument", "client_upgrade_required", "please upgrade", "outdated")):
        return _status(
            "codex_launch_failed",
            "Codex CLI 版本或参数不兼容。",
            "允许通过修复入口升级 Codex CLI。",
            "repair_codex_cli",
        )
    return _status("network_or_model_failed", "Codex 命令可用，但调用检测未通过。", "保留错误详情和重新检测入口。", "retry_detect")


def classify_install_status(install_result: dict[str, Any], post_check: dict[str, Any] | None = None) -> dict[str, str]:
    post_check = post_check or {}
    text = _combined_text(install_result.get("summary"), install_result.get("stderr"), install_result.get("stdout"), install_result.get("suggestion"))
    if install_result.get("ok") and post_check.get("ok"):
        return _status("codex_command_ok", "Codex CLI 已安装或升级，并通过命令检测。", "提示用户重新点击检测，确认 Codex 调用能力。", "click_detect")
    if install_result.get("ok") and not post_check.get("ok"):
        return _status(
            "codex_install_done_but_unusable",
            "安装命令已执行完成，但 Codex 命令仍不可用。",
            "提示重启软件后重新检测，并保留修复入口。",
            "restart_and_detect",
        )
    if _has_any(text, ("未找到 npm", "node.js", "nodejs", "npm not found")):
        return _status("nodejs_incomplete", "Node.js 环境不完整，无法安装或升级 Codex CLI。", "引导安装或重装 Node.js。", "install_nodejs")
    return _status("codex_install_failed", "Codex CLI 安装或升级失败。", "停止安装流程，保留修复入口，并提示检查网络或 Node.js 环境。", "retry_repair")


def check_cli() -> dict[str, Any]:
    command_status = codex_service.check_available()
    return {
        "ok": bool(command_status.get("ok")),
        "command_status": command_status,
        "connection_note": codex_service.connection_note(),
        "final_progress_text": (
            "Codex CLI 可用。正式自查时会直接调用 codex exec。"
            if command_status.get("ok")
            else "Codex 命令行工具不可用，请先点击“检测”或“修复 Codex CLI”处理。"
        ),
    }


def probe_cli(
    timeout: int = 45,
    *,
    cancel_event: Any | None = None,
    command_status: dict[str, Any] | None = None,
) -> dict[str, Any]:
    command_status = command_status or codex_service.check_available()
    if not command_status.get("ok"):
        return {
            "ok": False,
            "command_status": command_status,
            "probe_status": {},
            "connection_note": codex_service.connection_note(),
            "final_progress_text": "Codex CLI 命令不可用，请点击“修复 Codex CLI”。",
        }
    probe_status = codex_service.probe_engine(
        timeout=timeout,
        cancel_event=cancel_event,
        command_status=command_status,
    )
    return {
        "ok": bool(probe_status.get("ok")),
        "command_status": command_status,
        "probe_status": probe_status,
        "connection_note": codex_service.connection_note(),
        "final_progress_text": (
            "Codex CLI 调用检测通过，可以自查提交。"
            if probe_status.get("ok")
            else "Codex CLI 能启动，但模型调用检测未通过。"
        ),
    }


def require_structured_json_ready(timeout: int = 45, *, cancel_event: Any | None = None) -> dict[str, Any]:
    """Return ok only when Codex can execute and produce validated JSON."""
    now = time.time()
    cached_at = float(_STRUCTURED_JSON_READY_CACHE.get("cached_at") or 0)
    cached_result = _STRUCTURED_JSON_READY_CACHE.get("result")
    if (
        isinstance(cached_result, dict)
        and cached_result.get("ok")
        and now - cached_at < _STRUCTURED_JSON_READY_TTL_SECONDS
    ):
        result = dict(cached_result)
        result["cached"] = True
        result["final_progress_text"] = "Codex 结构化 JSON 检测近期已通过。"
        return result

    result = probe_cli(timeout=timeout, cancel_event=cancel_event)
    if result.get("ok"):
        _STRUCTURED_JSON_READY_CACHE.clear()
        _STRUCTURED_JSON_READY_CACHE.update({"cached_at": now, "result": result})
    return result


def startup_status() -> dict[str, Any]:
    setup_status = codex_service.setup_status()
    return {
        "ok": bool(setup_status.get("ok")),
        "setup_status": setup_status,
        "final_progress_text": (
            "Codex CLI 已就绪。"
            if setup_status.get("ok")
            else "Codex CLI 未就绪，需要处理。"
        ),
    }


def repair_status() -> dict[str, Any]:
    setup_status = codex_service.setup_status()
    return {
        "ok": bool(setup_status.get("ok") or setup_status.get("can_install_codex")),
        "setup_status": setup_status,
        "final_progress_text": (
            "可安装或升级 Codex CLI。"
            if setup_status.get("ok")
            else "需要用户确认后修复。"
        ),
    }


def install_cli(progress_callback: Callable[[str], None] | None = None) -> dict[str, Any]:
    result = codex_service.install_cli_with_npm(progress_callback=progress_callback)
    status = codex_service.check_available() if result.get("ok") else {}
    return {
        "ok": bool(result.get("ok") and status.get("ok")),
        "install_result": result,
        "post_check": status,
    }


def nodejs_download_url() -> str:
    return codex_service.nodejs_download_url()


def connection_note() -> str:
    return codex_service.connection_note()


# Keep legacy progress text untouched; add structured status for UI decisions.
_base_check_cli = check_cli
_base_probe_cli = probe_cli
_base_startup_status = startup_status
_base_repair_status = repair_status
_base_install_cli = install_cli


def check_cli() -> dict[str, Any]:
    result = _base_check_cli()
    command_status = result.get("command_status") or {}
    status = classify_setup_status(
        {"codex": command_status, "node": {"ok": True}, "npm": {"ok": True}, "nodejs_environment_ok": True}
    )
    return _with_status(result, status)


def probe_cli(
    timeout: int = 45,
    *,
    cancel_event: Any | None = None,
    command_status: dict[str, Any] | None = None,
) -> dict[str, Any]:
    result = _base_probe_cli(timeout=timeout, cancel_event=cancel_event, command_status=command_status)
    command = result.get("command_status") or command_status or {}
    probe = result.get("probe_status") or {}
    status = classify_probe_status(command, probe) if command.get("ok") else classify_setup_status(
        {"codex": command, "node": {"ok": True}, "npm": {"ok": True}, "nodejs_environment_ok": True}
    )
    return _with_status(result, status)


def startup_status() -> dict[str, Any]:
    result = _base_startup_status()
    status = classify_setup_status(result.get("setup_status") or {})
    return _with_status(result, status)


def repair_status() -> dict[str, Any]:
    result = _base_repair_status()
    status = classify_setup_status(result.get("setup_status") or {})
    return _with_status(result, status)


def install_cli(progress_callback: Callable[[str], None] | None = None) -> dict[str, Any]:
    result = _base_install_cli(progress_callback=progress_callback)
    status = classify_install_status(result.get("install_result") or {}, result.get("post_check") or {})
    return _with_status(result, status)
