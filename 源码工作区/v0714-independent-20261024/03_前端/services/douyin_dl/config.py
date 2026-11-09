"""F 板块配置：源顺序、各源参数、任务参数。默认值可被文件覆盖（json/yaml 均可）。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

DEFAULT_CONFIG: dict[str, Any] = {
    "sources": {
        "order": ["b_contract", "yt_dlp", "third_party_api"],
        "yt_dlp": {"enabled": True},
        "third_party_api": {
            "enabled": False,
            "endpoint": "",
            "timeout_seconds": 15,
            "url_param": "url",
            "field_path": ["data", "video_url"],
        },
    },
    "tasks": {
        "concurrency": 2,
        "default_timeout_seconds": 120,
        "max_attempts": 2,
    },
}


# ---------------------------------------------------------------------------
# v0.7.14 解析层（方案 D/B）默认配置
#
# 设计约束（用户已确认）：第三方解析 API **默认关闭**、端点为空；只有用户在
# 配置里显式开启并填写 endpoint 后才会发出第三方请求。公开实例
# api.douyin.wtf 已 404，不得作为默认值。
# ---------------------------------------------------------------------------
DEFAULT_PARSE_API: dict[str, Any] = {
    "enabled": False,
    "endpoint": "",
    "api_key": "",
    "api_key_header": "X-API-Key",
    "api_key_param": "",
    "url_param": "url",
    # 为空表示按常见结构自动嗅探（data.video.play_addr.url_list /
    # data.video_url / aweme_detail.video.play_addr...）。
    "field_path": [],
    "timeout_seconds": 8,
    "cache_ttl_seconds": 1800,
    # 每 N 次调用做一次健康探测；不可用则本会话自动降级到 B/A。
    "health_probe_every": 30,
    "health_probe_url": "",
    "cache_path": "",
}

# D → B → A（可配置调序；source 名与 parse_chain.resolve 的实现对应）
DEFAULT_PARSE_CHAIN: dict[str, Any] = {
    "order": ["parse_api", "b_fast", "a_plugin"],
}

DEFAULT_CONFIG["parse_api"] = json.loads(json.dumps(DEFAULT_PARSE_API))
DEFAULT_CONFIG["parse_chain"] = json.loads(json.dumps(DEFAULT_PARSE_CHAIN))


def load_config(path: Optional[str | Path] = None) -> dict[str, Any]:
    cfg: dict[str, Any] = json.loads(json.dumps(DEFAULT_CONFIG))  # 深拷贝
    if path:
        p = Path(path)
        if p.exists():
            text = p.read_text(encoding="utf-8")
            if text.lstrip().startswith("{"):
                data = json.loads(text)
            else:  # yaml 极简子集：缩进 k: v
                data = _parse_mini_yaml(text)
            _deep_merge(cfg, data)
    return cfg


def _parse_mini_yaml(text: str) -> dict[str, Any]:
    root: dict[str, Any] = {}
    stack: list[tuple[int, dict[str, Any]]] = [(-1, root)]
    for line in text.splitlines():
        line = line.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        content = line.strip()
        while stack and indent <= stack[-1][0]:
            stack.pop()
        if ":" in content:
            key, _, value = content.partition(":")
            value = value.strip()
            cur: dict[str, Any] = {}
            stack[-1][1][key.strip()] = cur
            if value:
                stack[-1][1][key.strip()] = _coerce(value)
            else:
                stack.append((indent, cur))
        else:
            stack[-1][1][content] = True
    return root


def _coerce(value: str) -> Any:
    if value in ("true", "True"):
        return True
    if value in ("false", "False"):
        return False
    if value in ("null", "None"):
        return None
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        pass
    return value


def _deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> None:
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = value


# ---------------------------------------------------------------------------
# v0.7.14 解析层配置读取（带默认值兜底；旧配置文件缺字段也能安全运行）
# ---------------------------------------------------------------------------
def parse_api_config(cfg: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """返回补全默认值后的 parse_api 配置（默认 enabled=False、endpoint 空）。"""
    raw = (cfg or DEFAULT_CONFIG).get("parse_api") or {}
    merged = json.loads(json.dumps(DEFAULT_PARSE_API))
    if isinstance(raw, dict):
        _deep_merge(merged, raw)
    # 类型归一：外部配置写错类型时不让解析层崩溃
    merged["enabled"] = bool(merged.get("enabled", False))
    for key in ("endpoint", "api_key", "api_key_header", "api_key_param", "url_param",
                "health_probe_url", "cache_path"):
        merged[key] = str(merged.get(key) or "").strip()
    merged["field_path"] = [str(part) for part in (merged.get("field_path") or [])]
    for key, default in (("timeout_seconds", 8), ("cache_ttl_seconds", 1800), ("health_probe_every", 30)):
        try:
            merged[key] = max(0.0, float(merged.get(key, default)))
        except (TypeError, ValueError):
            merged[key] = float(default)
    return merged


def parse_chain_order(cfg: Optional[dict[str, Any]] = None) -> list[str]:
    """返回解析优先级链（默认 D → B → A），保留合法源名并去重。"""
    raw = ((cfg or DEFAULT_CONFIG).get("parse_chain") or {}).get("order")
    valid = {"parse_api", "b_fast", "a_plugin"}
    order = [str(name).strip() for name in (raw or []) if str(name).strip() in valid]
    if not order:
        order = list(DEFAULT_PARSE_CHAIN["order"])
    seen: list[str] = []
    for name in order:
        if name not in seen:
            seen.append(name)
    return seen


def parse_api_enabled(cfg: Optional[dict[str, Any]] = None) -> bool:
    """第三方解析源是否真正可用（enabled 且 endpoint 非空）。"""
    api = parse_api_config(cfg)
    return bool(api["enabled"]) and bool(api["endpoint"])
