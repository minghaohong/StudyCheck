"""third_party_api 源适配器：用户配置的第三方解析服务（通用适配，不下发 Cookie）。

- 只做通用 HTTP 适配：请求 {endpoint}?url=<视频链接>，解析标准响应字段得到下载地址。
- 绝不携带任何 Cookie/账号信息（安全边界）。
- 默认关闭，需在配置中显式开启并填 endpoint。
"""
from __future__ import annotations

import json
import logging
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional

from ..io import save_stream, cleanup_partials, append_manifest
from .base import (
    DouyinResult,
    DouyinSourceAdapter,
    DouyinTask,
    ResolveOutcome,
    VerifyOutcome,
)

logger = logging.getLogger("douyin_dl.third_party")

DEFAULT_TIMEOUT = 15


class ThirdPartySourceAdapter(DouyinSourceAdapter):
    name = "third_party_api"

    def __init__(
        self,
        endpoint: str = "",
        timeout_seconds: int = DEFAULT_TIMEOUT,
        url_param: str = "url",
        field_path: Optional[list[str]] = None,  # 如 ["data","video_url"]
        enabled: bool = False,
    ):
        self.endpoint = endpoint
        self.timeout = timeout_seconds
        self.url_param = url_param
        self.field_path = field_path or ["data", "video_url"]
        self.enabled = enabled

    def _configured(self) -> bool:
        return self.enabled and bool(self.endpoint.strip())

    def health(self) -> bool:
        if not self._configured():
            return False
        try:
            # 轻量 HEAD 探测（不真解析）
            req = urllib.request.Request(self.endpoint, method="HEAD")
            urllib.request.urlopen(req, timeout=3)
            return True
        except Exception:
            # HEAD 可能不被支持；只要 endpoint 配置了就视为可用，由 resolve 实测
            return True

    def _build_parse_url(self, url: str) -> str:
        sep = "&" if "?" in self.endpoint else "?"
        return f"{self.endpoint}{sep}{urllib.parse.quote(self.url_param)}={urllib.parse.quote(url, safe='')}"

    def _extract_download_url(self, payload: Any) -> str:
        node: Any = payload
        for key in self.field_path:
            if isinstance(node, dict):
                node = node.get(key)
            elif isinstance(node, list) and node:
                node = node[0]
            else:
                return ""
        if isinstance(node, str):
            return node
        if isinstance(node, dict):
            return str(node.get("url") or node.get("play_addr") or "")
        return ""

    def resolve(self, url: str) -> ResolveOutcome:
        if not self._configured():
            return ResolveOutcome(ok=False, failure_reason="source_error",
                                  error="第三方解析源未配置。")
        parse_url = self._build_parse_url(url)
        try:
            req = urllib.request.Request(parse_url, headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            payload = json.loads(raw)
        except Exception as exc:
            return ResolveOutcome(ok=False, failure_reason="temporary_network_error",
                                  error="第三方解析请求失败。", suggestion="稍后重试。")
        if isinstance(payload, dict):
            if payload.get("status") in (0, 200) or payload.get("code") in (0, 200):
                dl = self._extract_download_url(payload)
                if dl:
                    return ResolveOutcome(ok=True, download_url=dl)
            return ResolveOutcome(
                ok=False, failure_reason="video_link_unresolved",
                error=f"第三方解析未返回下载地址：{payload.get('message') or payload.get('msg') or ''}",
                suggestion="检查链接或稍后重试。")
        return ResolveOutcome(ok=False, failure_reason="temporary_service_error",
                              error="第三方解析响应格式异常。")

    def verify(self, url: str, cookies: dict[str, str]) -> VerifyOutcome:
        out = self.resolve(url)
        if out.ok:
            return VerifyOutcome(ok=True)
        return VerifyOutcome(
            ok=False, failure_reason=out.failure_reason,
            error=out.error, suggestion=out.suggestion)

    def download(self, task: DouyinTask, emit: Callable[[str], None]) -> DouyinResult:
        out = self.resolve(task.url)
        if not out.ok:
            return DouyinResult(
                ok=False, url=task.url, source=self.name,
                failure_reason=out.failure_reason, retryable=True,
                error=out.error, suggestion=out.suggestion)
        task.output_dir.mkdir(parents=True, exist_ok=True)
        before = {p.resolve() for p in task.output_dir.rglob("*") if p.is_file()}
        emit(f"[{self.name}] 开始下载：{out.download_url}")
        try:
            dest = task.output_dir / "third_party_video.mp4"
            save_stream(out.download_url, dest, timeout=self.timeout)
            files = [str(dest)]
            append_manifest(task.output_dir / "download_manifest.jsonl", {
                "source": self.name, "url": task.url, "file_names": files, "ok": True,
            })
            return DouyinResult(ok=True, url=task.url, source=self.name, files=files, attempts=1)
        except Exception as exc:
            cleaned = cleanup_partials(task.output_dir, before)
            return DouyinResult(
                ok=False, url=task.url, source=self.name,
                failure_reason="download_failed", retryable=True,
                error="第三方视频下载失败。", detail=str(exc),
                suggestion="稍后重试。", attempts=1,
                cleaned_partial_files=cleaned)

    def needs_cookie(self) -> bool:
        return False  # 安全边界：第三方源绝不下发 Cookie


# ===========================================================================
# v0.7.14 解析层（方案 D）：通用 ParseSource
#
# 统一契约：
#   resolve(url) -> {
#       ok, play_addr, aweme_id, title, duration,
#       headers, cookies, expires_at, error_code, error,
#       source, from_cache, elapsed_ms,
#   }
#
# - 默认关闭（enabled=False、endpoint 空）时**不发任何请求**，直接返回
#   PARSE_API_DISABLED；公开实例 api.douyin.wtf 已 404，不作默认值。
# - 支持自建实例（Evil0ctal 等）与付费 API（TikHub 等）：endpoint / api_key /
#   url_param / field_path 全部可配。
# - 响应结构自动嗅探三种常见形态：
#       data.video.play_addr.url_list[]、data.video_url、aweme_detail.video.play_addr...
#   显式配置 field_path 时优先按配置路径取值。
# - 错误码映射：404→VIDEO_GONE、429→RATE_LIMITED、401/403→AUTH_REQUIRED、
#   超时/网络→PARSE_FAILED、找不到字段→PARSE_API_SCHEMA。
# - 安全边界：请求只带配置的 API key，**绝不携带用户 Cookie**。
# ===========================================================================
import hashlib
import re
import socket
import time as _time
import urllib.error
from datetime import datetime, timedelta, timezone

from .parse_cache import ParseCache, default_cache_path

PARSE_SOURCE_NAME = "parse_api"
PARSE_API_DISABLED = "PARSE_API_DISABLED"
PARSE_API_UNHEALTHY = "PARSE_API_UNHEALTHY"
PARSE_API_SCHEMA = "PARSE_API_SCHEMA"
PARSE_FAILED = "PARSE_FAILED"
VIDEO_GONE = "VIDEO_GONE"
RATE_LIMITED = "RATE_LIMITED"
AUTH_REQUIRED = "AUTH_REQUIRED"

DEFAULT_PARSE_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36"
)
DEFAULT_DOWNLOAD_HEADERS = {
    "User-Agent": DEFAULT_PARSE_USER_AGENT,
    "Referer": "https://www.douyin.com/",
}

_AWEME_ID_RE = re.compile(r"(?:/video/|/note/|modal_id=|aweme_id=)(\d{15,20})")
_PLAY_ADDR_KEYS = ("play_addr", "play_addr_h264", "play_addr_265", "video_url",
                   "download_addr", "url_list", "playApi", "play_addr_uri")


def extract_aweme_id(url: str) -> str:
    """从抖音链接里提取作品 ID；提取不到返回空串。"""
    match = _AWEME_ID_RE.search(str(url or ""))
    return match.group(1) if match else ""


def _walk_path(payload: Any, path: list[str]) -> Any:
    node: Any = payload
    for part in path:
        if isinstance(node, dict):
            if part not in node:
                return None
            node = node[part]
        elif isinstance(node, list):
            try:
                node = node[int(part)]
            except (ValueError, IndexError):
                return None
        else:
            return None
    return node


def _as_play_url(value: Any) -> str:
    """把各种形态的地址字段归一成 URL 字符串。"""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        for item in value:
            url = _as_play_url(item)
            if url:
                return url
        return ""
    if isinstance(value, dict):
        for key in ("url_list", "url", "play_addr", "download_addr", "src", "uri"):
            if key in value:
                url = _as_play_url(value.get(key))
                if url:
                    return url
    return ""


_EXPLICIT_CANDIDATES: tuple[tuple[str, ...], ...] = (
    ("data", "video", "play_addr", "url_list"),
    ("data", "video_url"),
    ("data", "video", "play_addr"),
    ("data", "play_addr", "url_list"),
    ("aweme_detail", "video", "play_addr", "url_list"),
    ("data", "aweme_detail", "video", "play_addr", "url_list"),
    ("video", "play_addr", "url_list"),
    ("aweme_detail", "video", "play_addr"),
    ("data", "download_addr", "url_list"),
    ("download_addr", "url_list"),
    ("play_addr", "url_list"),
    ("url_list",),
)


def _iter_dicts(payload: Any, depth: int = 0, max_depth: int = 6):
    """有界递归遍历 dict/list，产出 dict 节点（用于嗅探非标准结构）。"""
    if depth > max_depth:
        return
    if isinstance(payload, dict):
        yield payload
        for value in payload.values():
            yield from _iter_dicts(value, depth + 1, max_depth)
    elif isinstance(payload, list):
        for item in payload[:20]:
            yield from _iter_dicts(item, depth + 1, max_depth)


def extract_play_addr(payload: Any, field_path: Optional[list[str]] = None) -> str:
    """按 field_path 或常见结构取播放地址；找不到返回空串。"""
    if field_path:
        url = _as_play_url(_walk_path(payload, list(field_path)))
        if url:
            return url
    for path in _EXPLICIT_CANDIDATES:
        url = _as_play_url(_walk_path(payload, list(path)))
        if url:
            return url
    # 兜底：有界递归找 play_addr / video_url 等键
    for node in _iter_dicts(payload):
        for key in _PLAY_ADDR_KEYS:
            if key in node:
                url = _as_play_url(node.get(key))
                if url.startswith("http://") or url.startswith("https://"):
                    return url
    return ""


def extract_meta(payload: Any) -> dict[str, Any]:
    """尽量从响应里取 aweme_id/title/duration（缺失不报错）。"""
    meta: dict[str, Any] = {"aweme_id": "", "title": "", "duration": 0}
    for node in _iter_dicts(payload):
        if not meta["aweme_id"]:
            for key in ("aweme_id", "awemeId", "item_id", "itemId"):
                value = node.get(key)
                if isinstance(value, str) and value.strip().isdigit():
                    meta["aweme_id"] = value.strip()
                    break
        if not meta["title"]:
            for key in ("desc", "title", "caption", "video_title"):
                value = node.get(key)
                if isinstance(value, str) and value.strip():
                    meta["title"] = value.strip()[:200]
                    break
        if not meta["duration"]:
            for key in ("duration", "video_duration", "duration_ms"):
                value = node.get(key)
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    continue
                if number > 0:
                    meta["duration"] = round(number / 1000.0, 3) if number > 1000 else round(number, 3)
                    break
        if meta["aweme_id"] and meta["title"] and meta["duration"]:
            break
    return meta


def _iso_expiry(seconds: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=max(0.0, float(seconds)))).isoformat()


def _map_http_status(status: int) -> str:
    if status in (401, 403):
        return AUTH_REQUIRED
    if status == 404:
        return VIDEO_GONE
    if status == 429:
        return RATE_LIMITED
    return PARSE_FAILED


def _page_error_codes(payload: dict[str, Any]) -> str:
    """第三方 API 可能用 {code: 404} / {status:"error"} 表达失败。"""
    for key in ("code", "status", "status_code"):
        raw = payload.get(key)
        try:
            number = int(raw)
        except (TypeError, ValueError):
            text = str(raw or "").strip().lower()
            if text in {"not_found", "not found", "404"}:
                return VIDEO_GONE
            if text in {"rate_limit", "rate_limited", "429", "too_many_requests"}:
                return RATE_LIMITED
            if text in {"unauthorized", "auth_required", "401", "forbidden", "403"}:
                return AUTH_REQUIRED
            continue
        if number == 0 or number == 200:
            continue
        return _map_http_status(number)
    return ""


class ParseSource:
    """方案 D：可配置的第三方/自建解析 API 通用适配器。"""

    name = PARSE_SOURCE_NAME

    def __init__(
        self,
        config: Optional[dict[str, Any]] = None,
        *,
        fetcher: Optional[Callable[[str, dict[str, str], float], tuple[int, str]]] = None,
        cache: Optional[ParseCache] = None,
        clock: Callable[[], float] = _time.time,
    ) -> None:
        from ..config import parse_api_config

        cfg = parse_api_config({"parse_api": dict(config or {})})
        self.config = cfg
        self.enabled = bool(cfg["enabled"])
        self.endpoint = str(cfg["endpoint"])
        self.api_key = str(cfg["api_key"])
        self.api_key_header = str(cfg["api_key_header"]) or "X-API-Key"
        self.api_key_param = str(cfg["api_key_param"])
        self.url_param = str(cfg["url_param"]) or "url"
        self.field_path = list(cfg["field_path"])
        self.timeout = float(cfg["timeout_seconds"])
        self.probe_every = int(cfg["health_probe_every"])
        self.probe_url = str(cfg["health_probe_url"]) or self.endpoint
        self._clock = clock
        self._fetcher = fetcher or self._default_fetcher
        self.cache = cache if cache is not None else ParseCache(
            path=str(cfg["cache_path"] or "") or None,
            ttl_seconds=float(cfg["cache_ttl_seconds"]),
            clock=clock,
        )
        self.calls = 0
        self.probe_calls = 0
        self._healthy: Optional[bool] = None
        self._last_probe_epoch = 0.0

    # ---------------------------------------------------------------- health
    def configured(self) -> bool:
        return bool(self.enabled and self.endpoint.strip())

    def _default_fetcher(self, url: str, headers: dict[str, str], timeout: float) -> tuple[int, str]:
        request = urllib.request.Request(url, headers=headers, method="GET")
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
            return int(getattr(response, "status", 200)), body

    def probe(self) -> bool:
        """轻量健康探测：2xx/4xx 视为端点活着（4xx 是协议层可达），5xx/异常视为不健康。"""
        self.probe_calls += 1
        self._last_probe_epoch = self._clock()
        if not self.configured():
            self._healthy = False
            return False
        headers = {"Accept": "application/json", "User-Agent": DEFAULT_PARSE_USER_AGENT}
        try:
            status, _body = self._fetcher(self.probe_url, headers, min(3.0, self.timeout or 3.0))
            self._healthy = 0 < int(status) < 500
        except Exception:
            self._healthy = False
        return bool(self._healthy)

    def health(self) -> bool:
        if not self.configured():
            return False
        if self._healthy is None:
            return self.probe()
        return bool(self._healthy)

    def note_call(self) -> None:
        self.calls += 1
        if self.probe_every > 0 and self.calls % self.probe_every == 0:
            self.probe()

    # ----------------------------------------------------------------- http
    def build_parse_url(self, url: str) -> str:
        sep = "&" if "?" in self.endpoint else "?"
        parts = [f"{urllib.parse.quote(self.url_param)}={urllib.parse.quote(str(url), safe='')}"]
        if self.api_key_param and self.api_key:
            parts.append(f"{urllib.parse.quote(self.api_key_param)}={urllib.parse.quote(self.api_key)}")
        return f"{self.endpoint}{sep}" + "&".join(parts)

    def _request_headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json", "User-Agent": DEFAULT_PARSE_USER_AGENT}
        if self.api_key and not self.api_key_param:
            headers[self.api_key_header] = self.api_key
        return headers

    # -------------------------------------------------------------- resolve
    def _base_result(self) -> dict[str, Any]:
        return {
            "ok": False,
            "play_addr": "",
            "aweme_id": "",
            "title": "",
            "duration": 0,
            "headers": dict(DEFAULT_DOWNLOAD_HEADERS),
            "cookies": {},
            "expires_at": "",
            "error_code": "",
            "error": "",
            "source": self.name,
            "from_cache": False,
            "elapsed_ms": 0.0,
        }

    def resolve(self, url: str) -> dict[str, Any]:
        started = self._clock()
        result = self._base_result()
        aweme_id = extract_aweme_id(url)
        result["aweme_id"] = aweme_id

        if not self.configured():
            result["error_code"] = PARSE_API_DISABLED
            result["error"] = "第三方解析源未启用或未配置 endpoint（默认关闭）。"
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            return result

        if aweme_id:
            cached = self.cache.get(aweme_id)
            if cached:
                result.update(
                    ok=True,
                    play_addr=str(cached.get("play_addr") or ""),
                    title=str(cached.get("title") or ""),
                    duration=cached.get("duration") or 0,
                    headers=dict(cached.get("headers") or DEFAULT_DOWNLOAD_HEADERS),
                    cookies=dict(cached.get("cookies") or {}),
                    expires_at=(
                        datetime.fromtimestamp(float(cached.get("expires_at_epoch") or 0), timezone.utc).isoformat()
                        if cached.get("expires_at_epoch") else ""
                    ),
                    source=str(cached.get("source") or self.name),
                    from_cache=True,
                    elapsed_ms=round((self._clock() - started) * 1000, 2),
                )
                return result

        if not self.health():
            result["error_code"] = PARSE_API_UNHEALTHY
            result["error"] = "第三方解析 API 健康检查失败，已跳过该源。"
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            return result

        self.note_call()
        parse_url = self.build_parse_url(url)
        try:
            status, body = self._fetcher(parse_url, self._request_headers(), self.timeout)
        except (socket.timeout, TimeoutError) as exc:
            result["error_code"] = PARSE_FAILED
            result["error"] = f"第三方解析请求超时：{exc}"
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            return result
        except urllib.error.HTTPError as exc:  # fetcher 未吞 HTTPError 时兜底
            status = int(getattr(exc, "code", 0) or 0)
            try:
                body = exc.read().decode("utf-8", errors="replace")
            except Exception:
                body = ""
        except Exception as exc:
            result["error_code"] = PARSE_FAILED
            result["error"] = f"第三方解析请求失败：{exc}"
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            return result

        if status and not (200 <= int(status) < 300):
            result["error_code"] = _map_http_status(int(status))
            result["error"] = f"第三方解析接口返回 HTTP {status}。"
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            return result

        try:
            payload = json.loads(body)
        except (json.JSONDecodeError, TypeError):
            result["error_code"] = PARSE_FAILED
            result["error"] = "第三方解析返回的不是合法 JSON。"
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            return result
        if not isinstance(payload, dict):
            result["error_code"] = PARSE_API_SCHEMA
            result["error"] = "第三方解析响应格式异常（不是 JSON 对象）。"
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            return result

        page_error = _page_error_codes(payload)
        if page_error:
            result["error_code"] = page_error
            result["error"] = f"第三方解析接口返回失败：{payload.get('message') or payload.get('msg') or page_error}"
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            return result

        play_addr = extract_play_addr(payload, self.field_path or None)
        if not play_addr:
            result["error_code"] = PARSE_API_SCHEMA
            result["error"] = "第三方解析响应里找不到播放地址字段（PARSE_API_SCHEMA）。"
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            return result

        meta = extract_meta(payload)
        aweme_id = aweme_id or str(meta.get("aweme_id") or "")
        result.update(
            ok=True,
            play_addr=play_addr,
            aweme_id=aweme_id,
            title=str(meta.get("title") or ""),
            duration=meta.get("duration") or 0,
            expires_at=_iso_expiry(float(self.config.get("cache_ttl_seconds") or 0)),
        )
        if aweme_id:
            self.cache.set(aweme_id, result, ttl_seconds=float(self.config.get("cache_ttl_seconds") or 0))
        result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
        return result
