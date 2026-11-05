# -*- coding: utf-8 -*-
"""v0.7.14 方案 B：登录 Cookie 直连抖音 detail API（X-Bogus 签名）快速路径。

为什么需要它
------------
方案 A（headless Edge 插件）要起浏览器，单条解析 ~2.4s 且资源重；方案 D（第三方
API）依赖外部服务。若本机已有有效登录 Cookie，直接调

    GET https://www.douyin.com/aweme/v1/web/aweme/detail/?aweme_id=...&X-Bogus=...

即可无浏览器、单次 HTTP 拿到 ``aweme_detail.video.play_addr.url_list``。

签名与 Cookie 处理复用 ``system/vendor/douyin-downloader/utils/xbogus.py``（jiji262
/ Evil0ctal 同一实现），本模块只做同步 HTTP 适配与错误码归一，便于在客户端主进程
（无事件循环）内直接调用。

契约与方案 D 一致::

    resolve(url) -> {ok, play_addr, aweme_id, title, duration, headers, cookies,
                     expires_at, error_code, error, source, needs_cookie, elapsed_ms}

安全与降级
----------
- Cookie 只在内存中使用，仅发往 ``www.douyin.com``；不落盘、不写日志。
- Cookie 缺 ``ttwid/odin_tt/passport_csrf_token`` 或 detail 返回 401/403/空 200
  → ``AUTH_REQUIRED`` 并标记失效，本会话后续自动降级到方案 A（插件）。
"""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional

from .third_party import (
    AUTH_REQUIRED,
    DEFAULT_DOWNLOAD_HEADERS,
    DEFAULT_PARSE_USER_AGENT,
    PARSE_FAILED,
    RATE_LIMITED,
    VIDEO_GONE,
    extract_aweme_id,
    extract_meta,
    extract_play_addr,
    _iso_expiry,
)

logger = logging.getLogger("douyin_dl.b_fast")

BFAST_SOURCE_NAME = "b_fast"
REQUIRED_COOKIE_KEYS = ("ttwid", "odin_tt", "passport_csrf_token")
DETAIL_PATH = "/aweme/v1/web/aweme/detail/"
DOUYIN_ORIGIN = "https://www.douyin.com"
DEFAULT_TIMEOUT = 8.0

# 与 vendor DouyinAPIClient._default_query 对齐的最小参数集（缺太多会被风控）。
_DEFAULT_QUERY: dict[str, str] = {
    "device_platform": "webapp",
    "aid": "6383",
    "channel": "channel_pc_web",
    "update_version_code": "170400",
    "pc_client_type": "1",
    "pc_libra_divert": "Windows",
    "version_code": "290100",
    "version_name": "29.1.0",
    "cookie_enabled": "true",
    "screen_width": "1536",
    "screen_height": "864",
    "browser_language": "zh-CN",
    "browser_platform": "Win32",
    "browser_name": "Chrome",
    "browser_version": "139.0.0.0",
    "browser_online": "true",
    "engine_name": "Blink",
    "engine_version": "139.0.0.0",
    "os_name": "Windows",
    "os_version": "10",
    "cpu_core_num": "16",
    "device_memory": "8",
    "platform": "PC",
    "downlink": "10",
    "effective_type": "4g",
    "round_trip_time": "200",
    "support_h265": "1",
    "support_dash": "1",
}


def _vendor_root_candidates() -> list[Path]:
    here = Path(__file__).resolve()
    # services/douyin_dl/engine/b_fast.py → client root 是 parents[3]
    candidates = [here.parents[3] / "system" / "vendor" / "douyin-downloader"]
    env = str(os.environ.get("STUDYCHECK_DOUYIN_VENDOR") or "").strip()
    if env:
        candidates.insert(0, Path(env))
    return candidates


def load_xbogus_class() -> type:
    """从 vendor 目录按文件路径加载 ``utils/xbogus.py``（不污染 sys.path）。"""
    for root in _vendor_root_candidates():
        target = root / "utils" / "xbogus.py"
        if not target.is_file():
            continue
        spec = importlib.util.spec_from_file_location("studycheck_vendor_xbogus", target)
        if spec is None or spec.loader is None:
            continue
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.XBogus
    raise ImportError("找不到 vendor utils/xbogus.py（签名依赖），方案 B 不可用。")


class BFastSource:
    """方案 B：Cookie 直连 detail API（无浏览器）。"""

    name = BFAST_SOURCE_NAME

    def __init__(
        self,
        cookies: Optional[dict[str, str]] = None,
        *,
        fetcher: Optional[Callable[[str, dict[str, str], float], tuple[int, str]]] = None,
        signer: Optional[Any] = None,
        timeout: float = DEFAULT_TIMEOUT,
        clock: Callable[[], float] = time.time,
        cookie_invalid_ttl: float = 300.0,
    ) -> None:
        self.cookies = {str(k): str(v) for k, v in (cookies or {}).items() if str(k).strip()}
        self.timeout = float(timeout)
        self._clock = clock
        self._fetcher = fetcher or self._default_fetcher
        self._signer = signer
        self.cookie_invalid_ttl = float(cookie_invalid_ttl)
        self._invalid_until = 0.0
        self.detail_calls = 0
        self.detail_success = 0
        self.last_error_code = ""

    # -------------------------------------------------------------- cookies
    def cookie_health(self) -> dict[str, Any]:
        missing = [key for key in REQUIRED_COOKIE_KEYS if not str(self.cookies.get(key) or "").strip()]
        invalidated = self._clock() < self._invalid_until
        return {
            "present": {key: bool(str(self.cookies.get(key) or "").strip()) for key in REQUIRED_COOKIE_KEYS},
            "missing": missing,
            "cookie_ok": not missing,
            "invalidated_after_detail": invalidated,
            "detail_calls": self.detail_calls,
            "detail_success": self.detail_success,
        }

    def health(self) -> bool:
        health = self.cookie_health()
        return bool(health["cookie_ok"]) and not health["invalidated_after_detail"]

    def _mark_cookie_invalid(self) -> None:
        self._invalid_until = self._clock() + max(1.0, self.cookie_invalid_ttl)

    # ----------------------------------------------------------------- http
    def _default_fetcher(self, url: str, headers: dict[str, str], timeout: float) -> tuple[int, str]:
        request = urllib.request.Request(url, headers=headers, method="GET")
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
            return int(getattr(response, "status", 200)), body

    @property
    def signer(self) -> Any:
        if self._signer is None:
            xbogus_cls = load_xbogus_class()
            self._signer = xbogus_cls(DEFAULT_PARSE_USER_AGENT)
        return self._signer

    def build_signed_url(self, aweme_id: str) -> str:
        params = dict(_DEFAULT_QUERY)
        params["aweme_id"] = str(aweme_id)
        ms_token = str(self.cookies.get("msToken") or "").strip()
        if ms_token:
            params["msToken"] = ms_token
        query = urllib.parse.urlencode(list(params.items()))
        unsigned = f"{DOUYIN_ORIGIN}{DETAIL_PATH}?{query}"
        signed_url, _xbogus, _ua = self.signer.build(unsigned)
        return signed_url

    def _request_headers(self) -> dict[str, str]:
        cookie_header = "; ".join(f"{k}={v}" for k, v in self.cookies.items() if v)
        headers = {
            "User-Agent": DEFAULT_PARSE_USER_AGENT,
            "Referer": "https://www.douyin.com/?recommend=1",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }
        if cookie_header:
            headers["Cookie"] = cookie_header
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
            "needs_cookie": False,
            "elapsed_ms": 0.0,
        }

    def resolve(self, url: str) -> dict[str, Any]:
        started = self._clock()
        result = self._base_result()
        aweme_id = extract_aweme_id(url)
        result["aweme_id"] = aweme_id
        health = self.cookie_health()
        if not health["cookie_ok"]:
            result["error_code"] = AUTH_REQUIRED
            result["needs_cookie"] = True
            result["error"] = "Cookie 不完整（缺 " + "、".join(health["missing"]) + "），方案 B 跳过。"
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            return result
        if health["invalidated_after_detail"]:
            result["error_code"] = AUTH_REQUIRED
            result["needs_cookie"] = True
            result["error"] = "Cookie 已失效（detail 探测失败），本会话内跳过方案 B。"
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            return result
        if not aweme_id:
            result["error_code"] = "INVALID_URL"
            result["error"] = "链接里没有可识别的抖音作品 ID。"
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            return result

        self.detail_calls += 1
        try:
            signed_url = self.build_signed_url(aweme_id)
        except Exception as exc:  # 签名依赖缺失等
            result["error_code"] = PARSE_FAILED
            result["error"] = f"X-Bogus 签名失败：{exc}"
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            return result

        try:
            status, body = self._fetcher(signed_url, self._request_headers(), self.timeout)
        except (socket.timeout, TimeoutError) as exc:
            result["error_code"] = PARSE_FAILED
            result["error"] = f"detail 请求超时：{exc}"
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            return result
        except urllib.error.HTTPError as exc:
            status = int(getattr(exc, "code", 0) or 0)
            try:
                body = exc.read().decode("utf-8", errors="replace")
            except Exception:
                body = ""
        except Exception as exc:
            result["error_code"] = PARSE_FAILED
            result["error"] = f"detail 请求失败：{exc}"
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            return result

        if status in (401, 403):
            self._mark_cookie_invalid()
            result["error_code"] = AUTH_REQUIRED
            result["needs_cookie"] = True
            result["error"] = f"detail 接口返回 HTTP {status}：Cookie 失效或需要登录。"
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            return result
        if status == 404:
            result["error_code"] = VIDEO_GONE
            result["error"] = "detail 接口 404：作品不存在或已删除。"
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            return result
        if status == 429:
            result["error_code"] = RATE_LIMITED
            result["error"] = "detail 接口 429：请求过于频繁。"
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            return result
        if status and not (200 <= int(status) < 300):
            result["error_code"] = PARSE_FAILED
            result["error"] = f"detail 接口返回 HTTP {status}。"
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            return result
        if not str(body or "").strip():
            # 空 200 是抖音风控常见信号：先标记 Cookie 失效，让链降级到 A。
            self._mark_cookie_invalid()
            result["error_code"] = AUTH_REQUIRED
            result["needs_cookie"] = True
            result["error"] = "detail 接口返回空响应（疑似风控/Cookie 失效）。"
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            return result

        try:
            payload = json.loads(body)
        except (json.JSONDecodeError, TypeError):
            result["error_code"] = PARSE_FAILED
            result["error"] = "detail 返回的不是合法 JSON。"
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            return result
        if not isinstance(payload, dict):
            result["error_code"] = PARSE_FAILED
            result["error"] = "detail 响应格式异常。"
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            return result

        detail = payload.get("aweme_detail")
        if not isinstance(detail, dict):
            filter_info = payload.get("filter_detail")
            reason = ""
            if isinstance(filter_info, dict):
                reason = str(filter_info.get("filter_reason") or "")
            if "delete" in reason.lower() or "private" in reason.lower() or "remove" in reason.lower():
                result["error_code"] = VIDEO_GONE
                result["error"] = f"作品被过滤（{reason}），判定为不可用。"
            else:
                result["error_code"] = PARSE_FAILED
                result["error"] = "detail 响应缺少 aweme_detail（可能需要登录或触发风控）。"
                result["needs_cookie"] = True
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            return result

        play_addr = extract_play_addr(detail)
        if not play_addr:
            result["error_code"] = PARSE_FAILED
            result["error"] = "aweme_detail 里没有可用的 play_addr。"
            result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
            return result

        meta = extract_meta(payload)
        self.detail_success += 1
        result.update(
            ok=True,
            play_addr=play_addr,
            aweme_id=str(detail.get("aweme_id") or meta.get("aweme_id") or aweme_id),
            title=str(meta.get("title") or detail.get("desc") or ""),
            duration=meta.get("duration") or 0,
            expires_at=_iso_expiry(1800),
        )
        result["elapsed_ms"] = round((self._clock() - started) * 1000, 2)
        return result
