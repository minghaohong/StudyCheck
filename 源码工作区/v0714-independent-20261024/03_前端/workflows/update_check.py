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


# SC-15 开发者版与发布通道：stable（正式）/ dev（开发者版）两个通道。
# stable 客户端永远不接受 dev 清单；dev 客户端可接受 dev 清单，
# 也可以“毕业”到同基线或更新基线的 stable 版本（见 is_channel_newer）。
CHANNELS = ("stable", "dev")
DEV_MANIFEST_NAME = "update_manifest_dev.json"
STABLE_MANIFEST_NAME = "update_manifest.json"


@dataclass
class UpdateRequest:
    manifest_url: str
    note: str
    channel: str = "stable"


@dataclass
class UpdateManifest:
    remote_version: str
    download_url: str
    file_name: str
    sha256: str
    changelog: str
    force_update: bool
    newer: bool
    # SC-15：清单所属通道（缺失时按 stable 处理，兼容旧清单）。
    channel: str = "stable"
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


def _normalize_channel(channel: str | None) -> str:
    """客户端自身的通道：非法值一律回落到 stable（配置笔误不能阻断更新）。"""
    value = str(channel or "").strip().lower()
    return value if value in CHANNELS else "stable"


def _normalize_manifest_channel(channel: str | None) -> str:
    """清单里的通道：未知值是硬错误（看不懂的清单不能被应用）。"""
    value = str(channel or "stable").strip().lower()
    if value not in CHANNELS:
        raise ValueError(f"Update manifest has an unknown channel: {channel!r}")
    return value


def parse_channel_version(version: str) -> tuple[tuple[int, ...], int | None]:
    """拆通道版本号："0.13.0" -> ((0, 13, 0), None)；"0.13.0-dev.2" -> ((0, 13, 0), 2)。

    只有 -dev.N 后缀是合法的通道后缀，其它后缀（-beta/-rc 等）一律报错，
    避免把没定义的版本语义悄悄吃进更新判断。
    """
    text = str(version or "").strip()
    match = re.fullmatch(r"(\d+(?:\.\d+)*)(?:-dev\.(\d+))?", text)
    if not match:
        raise ValueError(f"Unsupported version format: {version!r}")
    base = tuple(int(piece) for piece in match.group(1).split("."))
    dev = int(match.group(2)) if match.group(2) is not None else None
    return base, dev


def is_channel_newer(
    remote_version: str,
    remote_channel: str,
    current_version: str,
    current_channel: str,
) -> bool:
    """通道感知的“是否有更新”判断。

    - stable 客户端 + dev 清单：永远 False（正式版用户看不到开发者版）；
    - dev 客户端 + dev 清单：(基线, dev 号) 字典序更大才算新；
    - dev 客户端 + stable 清单：基线 >= 当前基线即算新（同基线 stable 版
      是 dev 的“毕业”目标，例如 0.13.0-dev.2 -> 0.13.0）；
    - stable 客户端 + stable 清单：基线严格更大才算新（旧行为）。
    """
    remote_channel = _normalize_channel(remote_channel)
    current_channel = _normalize_channel(current_channel)
    if current_channel == "stable" and remote_channel != "stable":
        return False
    remote_base, remote_dev = parse_channel_version(remote_version)
    current_base, current_dev = parse_channel_version(current_version)
    if remote_channel == "dev":
        return (remote_base, remote_dev or 0) > (current_base, current_dev or 0)
    if current_channel == "dev":
        return remote_base >= current_base
    return remote_base > current_base


def resolve_client_channel(config: config_store.AppConfig | None = None) -> str:
    """本机更新通道：客户端配置 update_channel 优先，其次构建时烘进的
    APP_CHANNEL（dev 构建默认 dev），最后回落 stable。"""
    if config is not None:
        value = str(getattr(config, "update_channel", "") or "").strip().lower()
        if value in CHANNELS:
            return value
    return _normalize_channel(getattr(config_store, "APP_CHANNEL", "stable"))


def load_config() -> config_store.AppConfig:
    return config_store.load_config(CONFIG_PATH, CLIENT_CONFIG_PATH, SYSTEM_CONFIG_PATH)


def _dev_manifest_url(stable_url: str) -> str:
    """从正式清单地址推导开发者版清单地址：同目录下的 update_manifest_dev.json。

    推导不出来（地址尾巴不是 update_manifest.json）时返回原地址，调用方
    的通道门禁会把 stable 清单按 stable 规则处理——dev 客户端退回正式通道，
    不会误把正式版当开发者版装。
    """
    stable_url = str(stable_url or "").strip()
    if stable_url.endswith("/" + STABLE_MANIFEST_NAME):
        return stable_url[: -len(STABLE_MANIFEST_NAME)] + DEV_MANIFEST_NAME
    return stable_url


def resolve_manifest_url(channel: str | None = None) -> UpdateRequest:
    """Resolve where the app should check for update metadata."""
    config = load_config()
    resolved_channel = _normalize_channel(channel) if channel else resolve_client_channel(config)
    manifest_url = str(config.update_manifest_url or "").strip()
    if resolved_channel == "dev":
        dev_url = str(getattr(config, "update_manifest_dev_url", "") or "").strip()
        if dev_url:
            return UpdateRequest(manifest_url=dev_url, note="", channel="dev")
        if manifest_url:
            return UpdateRequest(manifest_url=_dev_manifest_url(manifest_url), note="", channel="dev")
    if manifest_url:
        return UpdateRequest(manifest_url=manifest_url, note="", channel=resolved_channel)
    if str(config.backend_base_url or "").strip():
        manifest_url = config_store.DEFAULT_UPDATE_MANIFEST_URL
        if resolved_channel == "dev":
            manifest_url = _dev_manifest_url(manifest_url)
        return UpdateRequest(
            manifest_url=manifest_url,
            note=f"update_manifest_url is empty; using the official update endpoint: {manifest_url}",
            channel=resolved_channel,
        )
    return UpdateRequest(
        manifest_url="",
        note="No update_manifest_url configured and no backend_base_url available.",
        channel=resolved_channel,
    )


def fetch_update_manifest(
    manifest_url: str,
    *,
    current_version: str | None = None,
    current_channel: str | None = None,
) -> UpdateManifest:
    request = urllib.request.Request(manifest_url, headers={"Cache-Control": "no-cache", "Pragma": "no-cache"})
    if current_version is None:
        current_version = str(config_store.APP_VERSION or "")
    if current_channel is None:
        # 配置感知的入口：客户端配的 update_channel 在这里生效。
        # parse_manifest_payload 本身保持纯函数，缺省只用构建期通道。
        current_channel = resolve_client_channel(load_config())
    # 检查更新复用 web_desktop.actions._update_urlopen（直连优先、失败自动切系统代理）：
    # 校园网里直连服务器域名 :443 常被拦、系统代理反而通；而代理没启动时直连又可用。
    # 两条路都能走才不会再出现「连清单都取不到」。在函数内导入避免模块级循环导入。
    from web_desktop import actions

    with actions._update_urlopen(request, 8) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return parse_manifest_payload(
        payload,
        current_version=current_version,
        current_channel=current_channel,
    )


def parse_manifest_payload(
    payload: Any,
    *,
    current_version: str | None = None,
    current_channel: str | None = None,
) -> UpdateManifest:
    """把清单 dict 解析成 UpdateManifest（纯函数，便于单测，不碰网络）。"""
    if not isinstance(payload, dict):
        raise ValueError("Update manifest must be a JSON object.")
    remote_version = str(payload.get("version") or "").strip()
    manifest_channel = _normalize_manifest_channel(payload.get("channel"))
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
    if current_version is None:
        current_version = str(config_store.APP_VERSION or "")
    if current_channel is None:
        current_channel = resolve_client_channel()
    return UpdateManifest(
        remote_version=remote_version,
        download_url=download_url,
        file_name=file_name,
        sha256=sha256,
        changelog=changelog,
        force_update=force_update,
        newer=is_channel_newer(remote_version, manifest_channel, current_version, current_channel),
        channel=manifest_channel,
        fallback_url=fallback_url,
        file_size_bytes=file_size_bytes,
        release_notes=release_notes,
        portable_url=portable_url,
        portable_fallback_url=portable_fallback_url,
        portable_sha256=portable_sha256,
        portable_size_bytes=portable_size_bytes,
        warnings=tuple(manifest_warnings),
    )
