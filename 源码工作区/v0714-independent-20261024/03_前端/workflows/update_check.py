from __future__ import annotations

import json
import re
import urllib.request
from dataclasses import dataclass
from typing import Any

from storage import config_store, path_context


ROOT = path_context.ROOT
CONFIG_PATH = path_context.CONFIG_PATH
CLIENT_CONFIG_PATH = path_context.CLIENT_CONFIG_PATH
SYSTEM_CONFIG_PATH = path_context.SYSTEM_CONFIG_PATH


@dataclass
class UpdateRequest:
    manifest_url: str
    note: str


@dataclass
class UpdateManifest:
    remote_version: str
    download_url: str
    file_name: str
    sha256: str
    changelog: str
    force_update: bool
    newer: bool
    fallback_url: str = ""
    file_size_bytes: int = 0
    release_notes: str = ""
    # 热更新便携包：有它就能「下载→解压→自检→下次启动生效」，不用跑安装向导
    portable_url: str = ""
    portable_fallback_url: str = ""
    portable_sha256: str = ""
    portable_size_bytes: int = 0
    # 清单里可诊断但不阻断更新的问题（例如便携包校验码非法已回落）。
    warnings: tuple[str, ...] = ()

    def download_urls(self) -> tuple[str, ...]:
        """Return de-duplicated primary/fallback download sources in priority order."""
        return tuple(dict.fromkeys(url for url in (self.download_url, self.fallback_url) if url))

    def portable_urls(self) -> tuple[str, ...]:
        """Portable package sources in priority order (primary then fallback)."""
        return tuple(
            dict.fromkeys(
                url for url in (self.portable_url, self.portable_fallback_url) if url
            )
        )

    @property
    def hot_update_ready(self) -> bool:
        return bool(self.portable_urls()) and bool(re.fullmatch(r"[0-9a-f]{64}", self.portable_sha256 or ""))


def version_parts(version: str) -> tuple[int, ...]:
    parts = tuple(int(piece) for piece in re.findall(r"\d+", str(version or "")))
    return parts or (0,)


def is_version_newer(candidate: str, baseline: str) -> bool:
    candidate_parts = version_parts(candidate)
    baseline_parts = version_parts(baseline)
    length = max(len(candidate_parts), len(baseline_parts))
    candidate_parts = candidate_parts + (0,) * (length - len(candidate_parts))
    baseline_parts = baseline_parts + (0,) * (length - len(baseline_parts))
    return candidate_parts > baseline_parts


def load_config() -> config_store.AppConfig:
    return config_store.load_config(CONFIG_PATH, CLIENT_CONFIG_PATH, SYSTEM_CONFIG_PATH)


def resolve_manifest_url() -> UpdateRequest:
    """Resolve where the app should check for update metadata."""
    config = load_config()
    manifest_url = str(config.update_manifest_url or "").strip()
    if manifest_url:
        return UpdateRequest(manifest_url=manifest_url, note="")
    if str(config.backend_base_url or "").strip():
        manifest_url = config_store.DEFAULT_UPDATE_MANIFEST_URL
        return UpdateRequest(
            manifest_url=manifest_url,
            note=f"update_manifest_url is empty; using the official update endpoint: {manifest_url}",
        )
    return UpdateRequest(
        manifest_url="",
        note="No update_manifest_url configured and no backend_base_url available.",
    )


def fetch_update_manifest(manifest_url: str) -> UpdateManifest:
    request = urllib.request.Request(manifest_url, headers={"Cache-Control": "no-cache", "Pragma": "no-cache"})
    # 检查更新也走「显式直连」：urllib.request.urlopen 在 Windows 会读系统代理，
    # 学生机开着 127.0.0.1:7897 之类本地代理而代理不通时，连清单都取不到。
    # 复用 web_desktop.actions._update_urlopen（空 ProxyHandler 直连）；在函数内导入，
    # 避免 workflows.update_check <-> web_desktop.actions 的模块级循环导入。
    from web_desktop import actions

    with actions._update_urlopen(request, 8) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return parse_manifest_payload(payload)


def parse_manifest_payload(payload: Any) -> UpdateManifest:
    """把清单 dict 解析成 UpdateManifest（纯函数，便于单测，不碰网络）。"""
    if not isinstance(payload, dict):
        raise ValueError("Update manifest must be a JSON object.")
    remote_version = str(payload.get("version") or "").strip()
    download_url = str(payload.get("download_url") or "").strip()
    fallback_url = str(payload.get("fallback_url") or "").strip()
    file_name = str(payload.get("file_name") or "").strip()
    sha256 = str(payload.get("sha256") or "").strip().lower()
    changelog = str(payload.get("changelog") or "").strip()
    release_notes = str(payload.get("release_notes") or changelog).strip()
    try:
        file_size_bytes = max(0, int(payload.get("file_size_bytes") or payload.get("size") or 0))
    except (TypeError, ValueError):
        file_size_bytes = 0
    force_update = bool(payload.get("force_update") or payload.get("required") or False)
    portable_url = str(payload.get("portable_url") or "").strip()
    portable_fallback_url = str(payload.get("portable_fallback_url") or "").strip()
    portable_sha256 = str(payload.get("portable_sha256") or "").strip().lower()
    try:
        portable_size_bytes = max(0, int(payload.get("portable_size_bytes") or 0))
    except (TypeError, ValueError):
        portable_size_bytes = 0
    if not remote_version:
        raise ValueError("Update manifest is missing version.")
    if download_url and not re.fullmatch(r"[0-9a-f]{64}", sha256):
        raise ValueError("Update manifest has an invalid SHA-256 checksum.")
    manifest_warnings: list[str] = []
    if portable_url and not re.fullmatch(r"[0-9a-f]{64}", portable_sha256):
        # 清单给了便携包地址却没给合法校验码：不能静默当没有。保留回落到安装包
        # （安装包自身仍走 sha256 校验，安全），但必须记一条可诊断的警告，
        # 而不是像原来那样悄悄清空（9.21：不静默、可诊断）。
        manifest_warnings.append(
            "便携包地址存在但校验码非法，已回落到安装包流程（便携包通道本次不可用）。"
        )
        portable_url = ""
        portable_fallback_url = ""
        portable_sha256 = ""
    if download_url and not file_name:
        file_name = download_url.rstrip("/").split("/")[-1] or f"StudyCheckSetup-v{remote_version}.exe"
    return UpdateManifest(
        remote_version=remote_version,
        download_url=download_url,
        file_name=file_name,
        sha256=sha256,
        changelog=changelog,
        force_update=force_update,
        newer=is_version_newer(remote_version, config_store.APP_VERSION),
        fallback_url=fallback_url,
        file_size_bytes=file_size_bytes,
        release_notes=release_notes,
        portable_url=portable_url,
        portable_fallback_url=portable_fallback_url,
        portable_sha256=portable_sha256,
        portable_size_bytes=portable_size_bytes,
        warnings=tuple(manifest_warnings),
    )
