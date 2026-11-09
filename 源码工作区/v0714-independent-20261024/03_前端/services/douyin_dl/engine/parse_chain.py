# -*- coding: utf-8 -*-
"""v0.7.14 解析优先级链：D（第三方 API）→ B（Cookie 直连）→ A（headless 插件）。

每条链接的解析结果都会带：

- ``source``：最终成功的源（``parse_api`` / ``b_fast`` / ``a_plugin`` / ``cache``）；
- ``source_trace``：按序记录每一步的源、是否成功、耗时 ms、错误码；
- ``elapsed_ms``：整条链总耗时（不含下载）；
- ``cached``：是否命中 ``aweme_id → play_addr`` TTL 缓存。

失败策略：
- ``VIDEO_GONE``：内容不可用，换源无用 → 立即终止；
- ``AUTH_REQUIRED`` / ``RATE_LIMITED`` / ``PARSE_FAILED`` / ``PARSE_API_*``：继续降级；
- 全源失败 → ``ok=False`` + 最后/最相关错误码 + 中文建议（含“无登录公开模式较慢”提示）。
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable, Optional

from ..config import parse_chain_order
from .b_fast import AUTH_REQUIRED, BFAST_SOURCE_NAME, BFastSource, REQUIRED_COOKIE_KEYS
from .parse_cache import ParseCache
from .third_party import (
    PARSE_API_DISABLED,
    PARSE_API_SCHEMA,
    PARSE_API_UNHEALTHY,
    PARSE_FAILED,
    RATE_LIMITED,
    VIDEO_GONE,
    ParseSource,
    extract_aweme_id,
)

logger = logging.getLogger("douyin_dl.parse_chain")

APLUGIN_SOURCE_NAME = "a_plugin"
FAIL_FAST_CODES = {VIDEO_GONE, "INVALID_URL"}

# 对外错误码 → (中文文案, 可执行建议)
ERROR_TEXT: dict[str, tuple[str, str]] = {
    PARSE_API_DISABLED: ("第三方解析源未启用（默认关闭）。", "在配置 parse_api 中填写 endpoint/api_key 后重试。"),
    PARSE_API_UNHEALTHY: ("第三方解析 API 健康检查失败，已自动降级。", "检查自建解析服务状态或稍后重试。"),
    PARSE_API_SCHEMA: ("第三方解析响应缺少播放地址字段（PARSE_API_SCHEMA）。", "核对 parse_api.field_path 或服务返回结构。"),
    PARSE_FAILED: ("解析失败：没有拿到播放信息（接口可能变化或访问受限）。", "稍后重试；连续失败请在客户端打开抖音网页版登录一次。"),
    AUTH_REQUIRED: ("需要有效的抖音登录 Cookie。", "在客户端内打开抖音网页版登录一次后重试。"),
    RATE_LIMITED: ("请求太频繁，触发平台风控。", "等待 30-60 秒后重试，不要连续点击。"),
    VIDEO_GONE: ("视频已删除或设为私密。", "换一个链接（不换源）。"),
    "INVALID_URL": ("链接不是有效的抖音视频地址。", "粘贴完整抖音分享链接（含 15-20 位作品 ID）。"),
    "all_sources_failed": ("所有解析源均失败。", "稍后重试；若使用无登录公开模式，速度会明显变慢。"),
}

PUBLIC_MODE_HINT = "当前为无登录公开模式（较慢）：会依次尝试第三方 API → Cookie 直连 → 无窗口浏览器插件。"


class APluginSource:
    """方案 A：headless 浏览器插件（复用 ``douyin_browser_download.extract_public_stream``）。

    该路径**不弹可见浏览器窗口**（playwright headless Edge）；仅在 D/B 都失败时
    才被调用，代价是单条解析约 2s 起。
    """

    name = APLUGIN_SOURCE_NAME

    def __init__(self, resolver: Optional[Callable[[str, float], dict[str, Any]]] = None, timeout: float = 30.0) -> None:
        self._resolver = resolver
        self.timeout = float(timeout)

    def _default_resolver(self, url: str, timeout: float) -> dict[str, Any]:
        from services import douyin_browser_download  # 延迟导入（含 playwright，较重）

        return douyin_browser_download.extract_public_stream(url, timeout=int(timeout))

    def health(self) -> bool:
        return True

    def resolve(self, url: str) -> dict[str, Any]:
        started = time.monotonic()
        base: dict[str, Any] = {
            "ok": False,
            "play_addr": "",
            "aweme_id": extract_aweme_id(url),
            "title": "",
            "duration": 0,
            "headers": {},
            "cookies": {},
            "expires_at": "",
            "error_code": "",
            "error": "",
            "source": self.name,
            "elapsed_ms": 0.0,
        }
        try:
            payload = (self._resolver or self._default_resolver)(url, self.timeout) or {}
        except Exception as exc:  # 插件异常也要归一为错误码，不让链崩溃
            code = _map_plugin_exception(exc)
            base["error_code"] = code
            base["error"] = f"浏览器插件解析失败：{exc}"
            base["elapsed_ms"] = round((time.monotonic() - started) * 1000, 2)
            return base

        stream_url = str(payload.get("stream_url") or payload.get("play_addr") or "").strip()
        user_agent = str(payload.get("user_agent") or "").strip()
        if not payload.get("ok") or not stream_url:
            base["error_code"] = str(payload.get("error_code") or PARSE_FAILED)
            base["error"] = str(payload.get("error") or payload.get("detail") or "浏览器插件未取得直链。")
            base["elapsed_ms"] = round((time.monotonic() - started) * 1000, 2)
            return base

        headers = {"Referer": "https://www.douyin.com/"}
        if user_agent:
            headers["User-Agent"] = user_agent
        base.update(
            ok=True,
            play_addr=stream_url,
            aweme_id=str(payload.get("video_id") or base["aweme_id"]),
            title=str(payload.get("title") or ""),
            headers=headers,
            elapsed_ms=round((time.monotonic() - started) * 1000, 2),
        )
        if payload.get("cache_hit"):
            base["from_cache"] = True
        return base


def _map_plugin_exception(exc: Exception) -> str:
    name = type(exc).__name__
    mapping = {
        "VideoGoneError": VIDEO_GONE,
        "AuthRequiredError": AUTH_REQUIRED,
        "InvalidUrlError": "INVALID_URL",
        "BrowserUnavailableError": "BROWSER_UNAVAILABLE",
        "ParseFailedError": PARSE_FAILED,
        "VerifyTimeoutError": PARSE_FAILED,
        "VerifyFailedError": PARSE_FAILED,
    }
    return mapping.get(name, PARSE_FAILED)


class ParseChain:
    """按优先级链解析；带 TTL 缓存、逐级降级与 source_trace。"""

    def __init__(
        self,
        sources: dict[str, Any],
        order: Optional[list[str]] = None,
        *,
        cache: Optional[ParseCache] = None,
        cache_ttl_seconds: float = 1800,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.sources = dict(sources)
        self.order = list(order or list(self.sources.keys()))
        self.cache = cache
        self.cache_ttl_seconds = float(cache_ttl_seconds)
        self._clock = clock

    # ------------------------------------------------------------------ util
    def _cache_get(self, aweme_id: str) -> Optional[dict[str, Any]]:
        if not self.cache or not aweme_id:
            return None
        return self.cache.get(aweme_id)

    def _cache_put(self, aweme_id: str, result: dict[str, Any]) -> None:
        if not self.cache or not aweme_id or not result.get("ok"):
            return
        self.cache.set(aweme_id, result, ttl_seconds=self.cache_ttl_seconds)

    def _apply_cookies(self, cookies: Optional[dict[str, str]]) -> None:
        if not cookies:
            return
        source = self.sources.get(BFAST_SOURCE_NAME)
        if source is not None and hasattr(source, "cookies"):
            source.cookies = {str(k): str(v) for k, v in cookies.items() if str(k).strip()}

    # --------------------------------------------------------------- resolve
    def resolve(
        self,
        url: str,
        *,
        cookies: Optional[dict[str, str]] = None,
        source_trace: Optional[list[dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        started = self._clock()
        trace: list[dict[str, Any]] = list(source_trace or [])
        aweme_id = extract_aweme_id(url)
        self._apply_cookies(cookies)

        cached = self._cache_get(aweme_id)
        if cached:
            trace.append({
                "source": "cache",
                "ok": True,
                "elapsed_ms": 0.0,
                "error_code": "",
                "detail": f"cache hit aweme_id={aweme_id}",
            })
            result = self._result(ok=True, url=url, aweme_id=aweme_id, source="cache")
            result.update(
                play_addr=str(cached.get("play_addr") or ""),
                title=str(cached.get("title") or ""),
                duration=cached.get("duration") or 0,
                headers=dict(cached.get("headers") or {}),
                cookies=dict(cached.get("cookies") or {}),
            )
            result["cached"] = True
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            result["source_trace"] = trace
            return result

        auth_seen = False
        last: Optional[dict[str, Any]] = None
        for name in self.order:
            source = self.sources.get(name)
            if source is None:
                continue
            source_started = self._clock()
            if hasattr(source, "health") and not source.health():
                skip_code, skip_detail = _source_skip_info(source)
                trace.append({
                    "source": name,
                    "ok": False,
                    "elapsed_ms": 0.0,
                    "error_code": skip_code,
                    "detail": skip_detail,
                })
                continue
            try:
                outcome = source.resolve(url) or {}
            except Exception as exc:  # 单源异常不拖垮链
                logger.warning("解析源 %s 抛异常: %s", name, exc)
                outcome = {"ok": False, "error_code": PARSE_FAILED, "error": str(exc)}
            code = str(outcome.get("error_code") or ("" if outcome.get("ok") else PARSE_FAILED))
            elapsed_ms = outcome.get("elapsed_ms")
            if elapsed_ms is None:
                elapsed_ms = (self._clock() - source_started) * 1000
            trace.append({
                "source": name,
                "ok": bool(outcome.get("ok")),
                "elapsed_ms": round(float(elapsed_ms), 2),
                "error_code": code,
                "detail": f"cached={bool(outcome.get('from_cache'))}" if outcome.get("ok") else str(outcome.get("error") or "")[:160],
            })
            if outcome.get("ok"):
                result = self._result(ok=True, url=url, aweme_id=str(outcome.get("aweme_id") or aweme_id), source=name)
                result.update(
                    play_addr=str(outcome.get("play_addr") or ""),
                    title=str(outcome.get("title") or ""),
                    duration=outcome.get("duration") or 0,
                    headers=dict(outcome.get("headers") or {}),
                    cookies=dict(outcome.get("cookies") or {}),
                    expires_at=str(outcome.get("expires_at") or ""),
                    cached=bool(outcome.get("from_cache")),
                )
                self._cache_put(result["aweme_id"] or aweme_id, result)
                result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
                result["source_trace"] = trace
                if name == APLUGIN_SOURCE_NAME:
                    result["ui_hint"] = PUBLIC_MODE_HINT
                return result

            last = outcome
            if code == AUTH_REQUIRED:
                auth_seen = True
            if code in FAIL_FAST_CODES:
                break

        # 全源失败
        final_code = _final_error_code(last, auth_seen)
        message, suggestion = ERROR_TEXT.get(final_code, ERROR_TEXT["all_sources_failed"])
        result = self._result(ok=False, url=url, aweme_id=aweme_id, source=("" if not last else str(last.get("source") or "")))
        result.update(
            error_code=final_code,
            error=message,
            suggestion=suggestion,
            detail=" | ".join(f"{item['source']}:{item.get('error_code') or 'ok'}" for item in trace if item.get("source") != "cache"),
            source_trace=trace,
            elapsed_ms=round((self._clock() - started) * 1000, 2),
            cached=False,
            ui_hint=_ui_hint(final_code),
        )
        return result

    @staticmethod
    def _result(*, ok: bool, url: str, aweme_id: str, source: str) -> dict[str, Any]:
        return {
            "ok": ok,
            "url": url,
            "play_addr": "",
            "aweme_id": aweme_id,
            "title": "",
            "duration": 0,
            "headers": {},
            "cookies": {},
            "expires_at": "",
            "error_code": "",
            "error": "",
            "detail": "",
            "suggestion": "",
            "source": source,
            "cached": False,
            "elapsed_ms": 0.0,
            "source_trace": [],
            "ui_hint": "",
        }


def _source_skip_info(source: Any) -> tuple[str, str]:
    """跳过源时的 (错误码, 具体原因)；原因要能解释“用户为什么变慢”。"""
    name = getattr(source, "name", "")
    if name == BFAST_SOURCE_NAME:
        health = getattr(source, "cookie_health", None)
        if callable(health):
            info = health()
            missing = list(info.get("missing") or [])
            if missing:
                return AUTH_REQUIRED, "Cookie 缺少 " + "、".join(missing) + "（未登录公开模式，较慢）"
            if info.get("invalidated_after_detail"):
                return AUTH_REQUIRED, "Cookie 已失效（detail 探测失败，降级到插件）"
        return PARSE_FAILED, "Cookie 直连不可用，降级到插件"
    if name == "parse_api":
        configured = getattr(source, "configured", None)
        if callable(configured) and not configured():
            return PARSE_API_DISABLED, "第三方解析源未启用/未配置 endpoint（默认关闭），降级到 B"
        return PARSE_API_UNHEALTHY, "第三方解析源健康检查失败，降级到 B"
    return PARSE_FAILED, "源不可用，降级到下一源"


def _final_error_code(last: Optional[dict[str, Any]], auth_seen: bool) -> str:
    code = str((last or {}).get("error_code") or "")
    if code in ERROR_TEXT and code != "all_sources_failed":
        return code
    if auth_seen:
        return AUTH_REQUIRED
    return "all_sources_failed"


def _ui_hint(error_code: str) -> str:
    if error_code == AUTH_REQUIRED:
        return "当前为无登录公开模式（较慢），且公开源未取得播放地址：请登录抖音后重试。"
    if error_code in {PARSE_API_DISABLED, PARSE_API_UNHEALTHY, PARSE_FAILED, "all_sources_failed"}:
        return PUBLIC_MODE_HINT
    return ""


def build_default_chain(
    cfg: Optional[dict[str, Any]] = None,
    *,
    cookies: Optional[dict[str, str]] = None,
    a_resolver: Optional[Callable[[str, float], dict[str, Any]]] = None,
    fetcher: Optional[Callable[[str, dict[str, str], float], tuple[int, str]]] = None,
    cache: Optional[ParseCache] = None,
) -> ParseChain:
    """按配置构建默认链（D→B→A 可调序；D 默认关闭）。"""
    from ..config import DEFAULT_CONFIG, parse_api_config

    cfg = cfg or DEFAULT_CONFIG
    api_cfg = parse_api_config(cfg)
    if cache is None:
        cache = ParseCache(
            path=str(api_cfg.get("cache_path") or "") or None,
            ttl_seconds=float(api_cfg.get("cache_ttl_seconds") or 1800),
        )
    sources: dict[str, Any] = {
        "parse_api": ParseSource(api_cfg, fetcher=fetcher, cache=cache),
        "b_fast": BFastSource(cookies=cookies, fetcher=fetcher),
        "a_plugin": APluginSource(resolver=a_resolver),
    }
    order = parse_chain_order(cfg)
    return ParseChain(sources, order=order, cache=cache, cache_ttl_seconds=float(api_cfg.get("cache_ttl_seconds") or 1800))


def resolve_video(
    url: str,
    *,
    cookies: Optional[dict[str, str]] = None,
    cfg: Optional[dict[str, Any]] = None,
    chain: Optional[ParseChain] = None,
) -> dict[str, Any]:
    """对外入口：按 D→B→A 解析一条抖音链接（不下载）。"""
    if chain is None:
        chain = build_default_chain(cfg, cookies=cookies)
    return chain.resolve(url, cookies=cookies)
