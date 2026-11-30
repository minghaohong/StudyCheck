"""反馈包打包：最近 3 份日志 + update_state.json + 环境摘要，打成 zip + 清单。

只做本地打包，不联网、不上传；断网/文件缺失不崩溃。

敏感内容一律排除：token / Authorization / 作答正文 / 参考答案 /
``STUDYCHECK_EVAL_V1`` / ``STUDYCHECK_MD_SPEC``。文本逐行脱敏（复用
``telemetry_sink.redact``），命中行只留占位符，原始敏感串不进包。

每个 entry 都有 reason / size / sha256；单个文件上限 1MB、整包上限 5MB，
超限截断或跳过并在清单里注明。
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import sys
import time
import zipfile
from pathlib import Path
from typing import Any

try:
    from storage import path_context
except Exception:  # 独立脚本场景
    path_context = None  # type: ignore

try:
    from storage import config_store
except Exception:  # 独立脚本场景
    config_store = None  # type: ignore

try:
    from services.telemetry_sink import redact as _sink_redact
except Exception:
    try:
        from telemetry_sink import redact as _sink_redact  # type: ignore
    except Exception:
        _sink_redact = None  # type: ignore

# telemetry_sink 拿不到时用的兜底脱敏（与 sink 同款规则的子集）。
_FALLBACK_REDACTIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(authorization\s*:\s*)(?:bearer\s+)?[^\s]+"), r"\1[已隐藏]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+"), r"\1[已隐藏]"),
    (
        re.compile(
            r"(?i)(['\"]?(?:token|api[_-]?key|secret|password)['\"]?\s*[:=]\s*['\"]?)"
            r"[A-Za-z0-9._~+/=-]{4,}"
        ),
        r"\1[已隐藏]",
    ),
    (re.compile(r"STUDYCHECK_EVAL_V1.*"), "[已隐藏评分块]"),
    (re.compile(r"STUDYCHECK_MD_SPEC.*"), "[已隐藏评分块]"),
    (re.compile(r"(参考答案|隐藏评分|作答正文)\s*[:：].*"), r"\1：[已隐藏]"),
)

MAX_LOG_FILES = 3
MAX_FILE_BYTES = 1 * 1024 * 1024
MAX_TOTAL_BYTES = 5 * 1024 * 1024
PENDING_FILENAME = "telemetry_pending.json"
_PERSISTED_CONFIG_FILENAME = "telemetry_config.json"
STATE_FILENAME = "update_state.json"

EXCLUDED_MARKERS = (
    "token",
    "Authorization",
    "作答正文",
    "参考答案",
    "STUDYCHECK_EVAL_V1",
    "STUDYCHECK_MD_SPEC",
)


def _redact_line(line: str) -> str:
    """逐行脱敏：只处理本行，避免一条敏感标记吞掉整份文件其余内容。"""
    if _sink_redact is not None:
        return str(_sink_redact(line))
    result = line
    for pattern, replacement in _FALLBACK_REDACTIONS:
        result = pattern.sub(replacement, result)
    return result


def _redact_text(text: str) -> str:
    return "\n".join(_redact_line(line) for line in text.split("\n"))


def _user_data_dir(override: Path | str | None = None) -> Path:
    if override:
        return Path(override)
    if path_context is not None:
        return Path(path_context.USER_DATA_DIR)
    env = os.environ.get("STUDYCHECK_USER_DATA_DIR", "").strip()
    return Path(env) if env else Path("user_data").resolve(strict=False)


def _data_dir(override: Path | str | None = None) -> Path:
    if path_context is not None and override is None:
        return Path(path_context.DATA_DIR)
    return _user_data_dir(override) / "data"


def _log_dir(override: Path | str | None = None) -> Path:
    if path_context is not None and override is None:
        return Path(path_context.LOGS_DIR)
    return _user_data_dir(override) / "logs"


def _app_version() -> str:
    if config_store is not None:
        return str(getattr(config_store, "APP_VERSION", "") or "")
    return ""


def _telemetry_enabled(override: Path | str | None = None) -> bool:
    """环境变量 > 持久化开关 > 默认开启（与 telemetry_sink.is_enabled 同口径）。"""
    value = os.environ.get("STUDYCHECK_TELEMETRY_ENABLED", "").strip().lower()
    if value in {"0", "false", "no", "off", "disabled"}:
        return False
    if value in {"1", "true", "yes", "on", "enabled"}:
        return True
    try:
        raw = json.loads((_data_dir(override) / _PERSISTED_CONFIG_FILENAME).read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("telemetry_enabled"), bool):
            return bool(raw["telemetry_enabled"])
    except Exception:
        pass
    return True


def _pending_count(override: Path | str | None = None) -> int:
    try:
        data = json.loads((_data_dir(override) / PENDING_FILENAME).read_text(encoding="utf-8"))
        return len(data) if isinstance(data, list) else 0
    except Exception:
        return 0


def _recent_logs(limit: int = MAX_LOG_FILES, override: Path | str | None = None) -> list[Path]:
    """最近的日志文件（按修改时间倒序）：studycheck.log 轮转体 + 其余 .log/.txt。"""
    log_dir = _log_dir(override)
    try:
        candidates = [
            p for p in log_dir.iterdir()
            if p.is_file() and (p.suffix.lower() in {".log", ".txt"} or ".log." in p.name.lower())
        ]
    except OSError:
        return []
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[: max(0, limit)]


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_capped(path: Path, *, max_bytes: int = MAX_FILE_BYTES) -> tuple[bytes, bool]:
    """读文件并限长；返回（内容字节，是否被截断）。读失败返回空内容。"""
    try:
        raw = path.read_bytes()
    except OSError:
        return b"", False
    if len(raw) > max_bytes:
        return raw[:max_bytes], True
    return raw, False


def _entry(name: str, kind: str, reason: str, data: bytes, *, status: str = "included",
           truncated: bool = False) -> dict[str, Any]:
    return {
        "name": name,
        "kind": kind,
        "reason": reason,
        "status": status,
        "size": len(data),
        "sha256": _sha256_hex(data),
        "truncated": truncated,
    }


def _environment_summary(override: Path | str | None = None) -> dict[str, Any]:
    return {
        "app_version": _app_version(),
        "platform": platform.platform(),
        "python_version": sys.version.split()[0],
        "telemetry_enabled": _telemetry_enabled(override),
        "pending_events": _pending_count(override),
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }


def build_feedback_bundle(
    *,
    output_path: Path | str | None = None,
    user_data_dir: Path | str | None = None,
    max_log_files: int = MAX_LOG_FILES,
) -> dict[str, Any]:
    """打包反馈包，返回清单 manifest。

    输出 zip 内含：logs/<最近 3 份日志>、update_state.json、environment.json、
    manifest.json。缺失文件记为 missing 条目，不抛错；全程不联网。
    """
    stamp = time.strftime("%Y%m%d-%H%M%S")
    if output_path is None:
        out_dir = _data_dir(user_data_dir) / "feedback_bundles"
        out_dir.mkdir(parents=True, exist_ok=True)
        output_path = out_dir / f"feedback_bundle-{stamp}.zip"
    output_path = Path(output_path)

    entries: list[dict[str, Any]] = []
    payloads: list[tuple[str, bytes]] = []
    total = 0

    def _add(name: str, kind: str, reason: str, data: bytes, *, truncated: bool = False) -> None:
        nonlocal total
        if total + len(data) > MAX_TOTAL_BYTES:
            entries.append(_entry(name, kind, "skipped_too_large", b"", status="skipped"))
            return
        payloads.append((name, data))
        entries.append(_entry(name, kind, reason, data, truncated=truncated))
        total += len(data)

    # 1. 最近 3 份日志（逐行脱敏后入包）。
    for log_path in _recent_logs(limit=max_log_files, override=user_data_dir):
        raw, truncated = _read_capped(log_path)
        if not raw:
            entries.append(
                _entry(f"logs/{log_path.name}", "log", "unreadable", b"", status="unreadable")
            )
            continue
        text = _redact_text(raw.decode("utf-8", errors="replace"))
        if truncated:
            text += "\n[已截断：仅保留前 %d 字节]" % MAX_FILE_BYTES
        _add(f"logs/{log_path.name}", "log", "recent_log", text.encode("utf-8"), truncated=truncated)

    # 2. update_state.json（缺失不崩，记 missing）。
    state_path = _user_data_dir(user_data_dir) / STATE_FILENAME
    if state_path.is_file():
        raw, truncated = _read_capped(state_path)
        text = _redact_text(raw.decode("utf-8", errors="replace"))
        _add(STATE_FILENAME, "update_state", "update_state", text.encode("utf-8"), truncated=truncated)
    else:
        entries.append(_entry(STATE_FILENAME, "update_state", "missing", b"", status="missing"))

    # 3. 环境摘要（恒有）。
    env = _environment_summary(user_data_dir)
    env_bytes = json.dumps(env, ensure_ascii=False, indent=2).encode("utf-8")
    _add("environment.json", "environment", "environment_summary", env_bytes)

    manifest: dict[str, Any] = {
        "bundle_path": str(output_path),
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "entries": entries,
        "total_bytes": total,
        "excluded_markers": list(EXCLUDED_MARKERS),
    }
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")

    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for name, data in payloads:
                zf.writestr(name, data)
            zf.writestr("manifest.json", manifest_bytes)
    except OSError as exc:
        manifest["bundle_path"] = ""
        manifest["error"] = f"write_failed: {exc}"
        return manifest
    return manifest


__all__ = [
    "EXCLUDED_MARKERS",
    "MAX_FILE_BYTES",
    "MAX_LOG_FILES",
    "MAX_TOTAL_BYTES",
    "build_feedback_bundle",
]
