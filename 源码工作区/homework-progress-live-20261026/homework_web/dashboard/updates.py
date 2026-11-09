"""在线更新端点：GET /updates/?module=D&client_version=v1.0

数据源：settings.UPDATES_MANIFEST_PATH 指向的 updates_manifest.json
（由 ops/release_manager/publish_updates.py 从 release_manager 产物生成）。

响应契约（客户端 update_checker 依赖）：
- ok=true, update=null          → 无可用更新
- ok=true, update={version, download_url, sha256, published_at, mandatory,
                   needs_full_installer?, installer_url?, message?}
- ok=false, error=<code>         → 参数错误（客户端应静默失败）

版本比较为 semver 升序；禁止降级由客户端与云端双侧共同保证。
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

VALID_MODULES = {"a", "b", "c", "d", "e", "cloud"}


def parse_version(text: str) -> tuple[int, int, int] | None:
    """'v1.0' / '1.0.3' → (1, 0, 0) / (1, 0, 3)；非法返回 None。"""
    parts = str(text or "").strip().lstrip("vV").split(".")
    try:
        nums = [int(p) for p in parts[:3]]
    except ValueError:
        return None
    if not nums:
        return None
    while len(nums) < 3:
        nums.append(0)
    return (nums[0], nums[1], nums[2])


def select_update(
    module: str,
    module_version: str,
    manifest: dict,
    client_version: str,
) -> dict | None:
    """从 manifest 选出该板块对当前客户端可见的最新更新；无则返回 None。

    - module_version：客户端当前模块版本（决定是否有新版）
    - client_version：客户端安装包版本（决定 min_client_version 门槛）
    """
    local = parse_version(module_version)
    if local is None:
        return None
    entries = (manifest.get("modules") or {}).get(module.upper(), [])
    newest: dict | None = None
    for entry in entries:
        ver = parse_version(entry.get("version", ""))
        if ver is None:
            continue
        if newest is None or ver > newest["_ver"]:
            clone = dict(entry)
            clone["_ver"] = ver
            newest = clone
    if newest is None or newest["_ver"] <= local:
        return None
    payload = {
        "version": newest["version"],
        "download_url": newest.get("download_url", ""),
        "fallback_url": newest.get("fallback_url", ""),
        "sha256": newest.get("sha256", ""),
        "size": newest.get("size", newest.get("file_size_bytes", 0)),
        "release_notes": newest.get("release_notes", newest.get("changelog", "")),
        "published_at": newest.get("published_at", ""),
        "mandatory": bool(newest.get("mandatory", False)),
    }
    min_client = parse_version(newest.get("min_client_version", "0"))
    if min_client is not None and min_client > parse_version(client_version):
        payload["needs_full_installer"] = True
        payload["installer_url"] = newest.get("installer_url", "")
        payload["message"] = "当前客户端版本过旧，请先安装最新安装包，之后即可使用在线更新。"
    return payload


def updates(request) -> "JsonResponse":
    from django.conf import settings
    from django.http import JsonResponse

    module = (request.GET.get("module") or "").strip().lower()
    client_version = (request.GET.get("client_version") or "").strip()
    module_version = (request.GET.get("module_version") or "").strip() or client_version
    if module not in VALID_MODULES or not client_version or not module_version:
        return JsonResponse({"ok": False, "error": "invalid_params"})
    manifest_path = Path(getattr(settings, "UPDATES_MANIFEST_PATH", ""))
    manifest: dict = {}
    if manifest_path and manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("updates manifest unreadable: %s", exc)
    update = select_update(module, module_version, manifest, client_version)
    return JsonResponse(
        {
            "ok": True,
            "module": module,
            "client_version": client_version,
            "module_version": module_version,
            "update": update,
        }
    )
