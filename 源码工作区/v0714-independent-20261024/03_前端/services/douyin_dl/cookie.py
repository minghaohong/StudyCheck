"""Cookie 源管理：config（本地 cookies.json）/ browser（Edge/Chrome）/ file（三种格式）。

与 B 板块保持一致：校验键 ttwid / odin_tt / passport_csrf_token。
独立实现（不依赖 B 模块），但生产环境也支持走 B 的 load_cookie_dict。
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger("douyin_dl.cookie")

REQUIRED_COOKIE_KEYS = {"ttwid", "odin_tt", "passport_csrf_token"}


def validate_cookies(cookies: dict[str, str]) -> tuple[bool, list[str]]:
    missing = [k for k in sorted(REQUIRED_COOKIE_KEYS) if not cookies.get(k)]
    return (not missing), missing


def _parse_header_text(text: str) -> dict[str, str]:
    """Cookie 头文本：k=v; k2=v2。"""
    out: dict[str, str] = {}
    for part in text.split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        k, _, v = part.partition("=")
        out[k.strip()] = v.strip()
    return out


def _parse_netscape(path: Path) -> dict[str, str]:
    """Netscape cookies.txt：每行 domain|flag|path|secure|expiry|name|value。"""
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        name, value = parts[5], parts[6]
        if name:
            out[name] = value
    return out


def load_cookie_dict(cookies_file: Optional[str | Path] = None, cookies: Optional[dict[str, str]] = None) -> dict[str, str]:
    """按来源优先级加载：显式 dict > 文件（json/header/netscape）> 空。"""
    if cookies:
        return dict(cookies)
    if not cookies_file:
        return {}
    path = Path(cookies_file)
    if not path.exists():
        logger.warning("Cookie 文件不存在: %s", path)
        return {}
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    if text.startswith("{"):
        try:
            return json.loads(text)
        except Exception:
            return _parse_header_text(text)
    if "\t" in text.splitlines()[0] and len(text.splitlines()[0].split("\t")) >= 7:
        return _parse_netscape(path)
    return _parse_header_text(text)
