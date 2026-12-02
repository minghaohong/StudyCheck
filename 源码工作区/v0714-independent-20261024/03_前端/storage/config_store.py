from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


def _load_app_version() -> str:
    version_file = Path(__file__).resolve().parents[1] / "VERSION"
    if version_file.exists():
        version = version_file.read_text(encoding="utf-8").strip()
        if version:
            return version
    try:
        from storage._build_version import APP_VERSION as built_version
    except Exception:
        return "0.0.0"
    return str(built_version or "0.0.0").strip() or "0.0.0"


APP_VERSION = _load_app_version()


def _load_app_channel() -> str:
    """构建时烘进的更新通道（storage/_build_version.py 的 APP_CHANNEL）。
    老构建没有这个字段时回落 stable。"""
    try:
        from storage._build_version import APP_CHANNEL as built_channel
    except Exception:
        return "stable"
    value = str(built_channel or "").strip().lower()
    return value if value in {"stable", "dev"} else "stable"


# SC-15：构建期通道（dev 构建为 "dev"，正式构建为 "stable"）。
APP_CHANNEL = _load_app_channel()
DEFAULT_BACKEND_BASE_URL = "https://xn--0trse316ksta.top/studycheck-api"
DEFAULT_UPDATE_MANIFEST_URL = "https://xn--0trse316ksta.top/updates/update_manifest.json"

CLIENT_CONFIG_KEYS = {
    "school_name",
    "assignment_name",
    "codex_model",
    "backend_base_url",
    "backend_api_token",
    "update_manifest_url",
    "allow_submit_when_codex_unavailable",
    # M6(SC-05): 设备令牌与设备标识是本机私有字段，只进 client_settings.json。
    "device_token",
    "device_id",
    # SC-15：更新通道与开发者版清单地址是本机偏好，只进 client_settings.json，
    # 不进 MANAGED_CONNECTION_KEYS（系统下发配置不能把用户推上开发者版）。
    "update_channel",
    "update_manifest_dev_url",
}

# These values describe the official service connection, not student-owned
# preferences.  A packaged system config must win over retained user configs
# so an in-place update can rotate a retired submission credential without
# deleting names, schools, homework, or learning progress.
MANAGED_CONNECTION_KEYS = {
    "backend_base_url",
    "backend_api_token",
    "update_manifest_url",
}


@dataclass
class AppConfig:
    school_name: str
    assignment_name: str
    codex_model: str
    backend_base_url: str
    backend_api_token: str
    update_manifest_url: str
    allow_submit_when_codex_unavailable: bool
    # M6(SC-05): 设备令牌原文（只存本机）与设备标识。
    device_token: str = ""
    device_id: str = ""
    # SC-15：更新通道（"" = 跟随构建期通道）与开发者版清单地址（"" = 从正式地址推导）。
    update_channel: str = ""
    update_manifest_dev_url: str = ""


def _load_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"配置文件必须是 JSON 对象：{path}")
    return data


def load_config(
    config_path: Path,
    client_config_path: Path,
    system_config_path: Path | None = None,
) -> AppConfig:
    raw: dict[str, Any] = {}
    if config_path.exists():
        raw.update(_load_json(config_path))
    if client_config_path.exists():
        client_raw = _load_json(client_config_path)
        raw.update({key: value for key, value in client_raw.items() if key in CLIENT_CONFIG_KEYS})
    if system_config_path and system_config_path.exists():
        system_raw = _load_json(system_config_path)
        raw.update({key: value for key, value in system_raw.items() if key in MANAGED_CONNECTION_KEYS})
    return AppConfig(
        school_name=str(raw.get("school_name", "作业智能自查系统")),
        assignment_name=str(raw.get("assignment_name", "课程作业")),
        codex_model=str(raw.get("codex_model", "")),
        backend_base_url=str(raw.get("backend_base_url", DEFAULT_BACKEND_BASE_URL)),
        backend_api_token=str(raw.get("backend_api_token", "")),
        update_manifest_url=str(raw.get("update_manifest_url", DEFAULT_UPDATE_MANIFEST_URL)),
        allow_submit_when_codex_unavailable=bool(raw.get("allow_submit_when_codex_unavailable", False)),
        device_token=str(raw.get("device_token", "")),
        device_id=str(raw.get("device_id", "")),
        update_channel=str(raw.get("update_channel", "")),
        update_manifest_dev_url=str(raw.get("update_manifest_dev_url", "")),
    )
