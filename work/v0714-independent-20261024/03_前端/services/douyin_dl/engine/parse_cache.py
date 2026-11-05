# -*- coding: utf-8 -*-
"""v0.7.14 解析缓存：``aweme_id → 播放地址`` TTL 缓存。

落地文件默认 ``<user_data>/cache/douyin_parse_chain.json``（可用配置/环境变量覆盖）。\n\n> 文件名与 headless 插件的解析缓存 ``douyin_parse.json`` 分开：两者 schema 不同，\n> 复用同一文件会互相覆盖（v0.7.14 接入时发现并规避）。
设计要点：

- 只缓存**已成功解析**的播放地址，失败不写缓存；
- TTL 默认 1800s（30 分钟）；过期条目读取时视作未命中并清理；
- 原子写（临时文件 + ``os.replace``），并发/断电不会留下半截 JSON；
- 纯本地文件，不联网；测试可注入 ``path`` / ``clock``。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Callable, Optional

CACHE_VERSION = 1
DEFAULT_TTL_SECONDS = 1800
CACHE_ENV = "STUDYCHECK_PARSE_CACHE"


def default_cache_path() -> Path:
    """默认缓存路径：环境变量 > 客户端 user_data/cache > 当前目录 .cache。"""
    override = str(os.environ.get(CACHE_ENV) or "").strip()
    if override:
        return Path(override)
    try:  # 在客户端源码/冻结环境里都走统一 user_data
        from storage import path_context  # type: ignore

        return Path(path_context.USER_DATA_DIR) / "cache" / "douyin_parse_chain.json"
    except Exception:
        pass
    base = str(os.environ.get("STUDYCHECK_APP_BASE") or "").strip()
    if base:
        return Path(base) / "user_data" / "cache" / "douyin_parse_chain.json"
    return Path.cwd() / ".cache" / "douyin_parse_chain.json"


class ParseCache:
    """TTL 缓存。线程不安全（客户端解析层为串行/池内单写者）。"""

    def __init__(
        self,
        path: Optional[str | Path] = None,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.path = Path(path) if path else default_cache_path()
        self.ttl_seconds = max(0.0, float(ttl_seconds))
        self._clock = clock
        self.hits = 0
        self.misses = 0
        self.writes = 0
        self._entries: dict[str, dict[str, Any]] = {}
        self._loaded = False

    # ------------------------------------------------------------- disk I/O
    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            self._entries = {}
            return
        entries = raw.get("entries") if isinstance(raw, dict) else None
        if isinstance(entries, dict):
            self._entries = {str(k): v for k, v in entries.items() if isinstance(v, dict)}
        else:
            self._entries = {}

    def _flush(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": CACHE_VERSION, "entries": self._entries}
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, self.path)
        self.writes += 1

    # ---------------------------------------------------------------- public
    def get(self, key: str) -> Optional[dict[str, Any]]:
        key = str(key or "").strip()
        if not key:
            return None
        self._load()
        entry = self._entries.get(key)
        if not entry:
            self.misses += 1
            return None
        try:
            expires_at = float(entry.get("expires_at_epoch") or 0)
        except (TypeError, ValueError):
            expires_at = 0
        if self.ttl_seconds and expires_at and self._clock() >= expires_at:
            self._entries.pop(key, None)
            self.misses += 1
            try:
                self._flush()
            except OSError:
                pass
            return None
        self.hits += 1
        return dict(entry)

    def set(self, key: str, payload: dict[str, Any], ttl_seconds: Optional[float] = None) -> dict[str, Any]:
        key = str(key or "").strip()
        if not key:
            return {}
        self._load()
        ttl = self.ttl_seconds if ttl_seconds is None else max(0.0, float(ttl_seconds))
        entry = {
            "play_addr": str(payload.get("play_addr") or ""),
            "title": str(payload.get("title") or ""),
            "duration": payload.get("duration") or 0,
            "headers": dict(payload.get("headers") or {}),
            "cookies": dict(payload.get("cookies") or {}),
            "source": str(payload.get("source") or ""),
            "aweme_id": key,
            "cached_at_epoch": self._clock(),
            "expires_at_epoch": self._clock() + ttl if ttl else 0,
        }
        self._entries[key] = entry
        try:
            self._flush()
        except OSError:
            pass
        return dict(entry)

    def clear(self) -> None:
        self._load()
        self._entries.clear()
        try:
            self._flush()
        except OSError:
            pass

    def stats(self) -> dict[str, Any]:
        self._load()
        return {
            "path": str(self.path),
            "entries": len(self._entries),
            "hits": self.hits,
            "misses": self.misses,
            "writes": self.writes,
            "ttl_seconds": self.ttl_seconds,
        }
