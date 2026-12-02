# -*- coding: utf-8 -*-
"""抖音在线播放模块（G 板块 · 套壳监控路线，2026-10-09）。

目标：不落盘、不下载，把抖音链接解析为可流式播放的官方/第三方直链，
由本地播放壳（playback_http_service 远程代理）透明转发给 HTML5 播放器；
观看行为仍走既有服务端权威计时（learning_timer）与提交链路。

设计约束（对齐项目边界）：
- 只调用 B 板块 douyin_service 的公开函数（resolve_douyin_download_target），
  不修改 B/F 板块任何冻结代码；
- yt-dlp 仅作为 P3 兜底（extract_info download=False，不落盘）；
- 所有外网请求带浏览器 UA 与 Referer，超时受控，失败降级返回统一结构；
- 代理流式转发支持 Range（浏览器 seek），内存不缓存整文件。
"""

from __future__ import annotations

import html
import json
import queue
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http import HTTPStatus
from typing import Any

try:  # P3 兜底引擎，缺失时自动跳过
    import yt_dlp  # type: ignore
except Exception:  # pragma: no cover
    yt_dlp = None

try:
    from services import douyin_service
except Exception:  # pragma: no cover
    douyin_service = None

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
DOUYIN_REFERER = "https://www.douyin.com/"
DEFAULT_TIMEOUT = 15
MAX_PROXY_BYTES = 512 * 1024 * 1024  # 单次播放安全上限（512 MiB）
# 独立 Edge 抓流插件（与下载同一源）解析直链的正常耗时 2~5s，给足冷启动余量。
PUBLIC_BROWSER_TIMEOUT = 25
# 空 ProxyHandler = 强制直连；opener 无会话状态，提成单例避免每次请求重建。
_DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _failure(
    reason: str,
    error: str,
    *,
    detail: str = "",
    suggestion: str = "",
    retryable: bool = True,
    source_trace: list[str] | None = None,
) -> dict[str, Any]:
    """构造统一失败结构（failure_reason + error_code + 中文文案）。

    v0.7.13：在线播放与下载共用 douyin_dl.errors 的统一错误码，失败不误报。
    """
    try:
        from services.douyin_dl.errors import classify_failure_text, external_code
    except Exception:  # pragma: no cover
        try:
            from douyin_dl.errors import classify_failure_text, external_code  # type: ignore
        except Exception:
            classify_failure_text = None  # type: ignore
            external_code = None  # type: ignore
    code = ""
    if external_code is not None:
        try:
            code = external_code(reason)
        except Exception:
            code = ""
    if classify_failure_text is not None and (detail or error):
        try:
            classification = classify_failure_text(f"{detail} {error}")
            if reason in {"temporary_service_error", "all_sources_failed", "temporary_network_error"}:
                code = classification.code
            message = classification.message
            suggestion = suggestion or classification.suggestion
            retryable = classification.retryable
        except Exception:
            message = error
    else:
        message = error
    return {
        "ok": False,
        "failure_reason": reason,
        "error_code": code or "ENGINE_BROKEN",
        "error": message or error,
        "detail": detail,
        "suggestion": suggestion or "请稍后重试；仍失败请检查网络或改用客户端内下载。",
        "retryable": retryable,
        "source_trace": list(source_trace or []),
    }


# ---------------------------------------------------------------------------
# 1. 直链解析（P1 官方页面提取 → P3 yt-dlp 兜底）
# ---------------------------------------------------------------------------
def _standard_page_url(url: str) -> tuple[str, str, str]:
    """返回 (标准视频页URL, video_id, reason)。纯本地解析，不联网。"""
    if douyin_service is None:
        return url, "", "service_missing"
    try:
        target = douyin_service.resolve_douyin_download_target(url)
    except Exception as exc:
        return url, "", f"resolve_error:{exc}"
    if not target.get("ok"):
        reason = str(target.get("failure_reason") or "video_link_unresolved")
        return url, "", reason
    return (
        str(target.get("download_url") or url),
        str(target.get("video_id") or ""),
        str(target.get("resolve_reason") or ""),
    )


def _fetch_page(url: str, *, cookies: dict[str, str] | None = None, timeout: float = DEFAULT_TIMEOUT) -> str:
    """抓取官方视频页。独立 opener（可配 UA/Referer/Cookie），与冒烟禁网解耦。"""
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": BROWSER_UA,
            "Referer": DOUYIN_REFERER,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
        },
    )
    if cookies:
        request.add_header("Cookie", "; ".join(f"{k}={v}" for k, v in cookies.items()))
    opener = _DIRECT_OPENER
    with opener.open(request, timeout=timeout) as response:
        return response.read(2 * 1024 * 1024).decode("utf-8", errors="replace")


def _unescape_stream_url(value: str) -> str:
    value = html.unescape(value)
    # 通用 \uXXXX 转义（\u002f=/ \u0026=& \u003d== 等）
    def _repl(match: re.Match[str]) -> str:
        try:
            return chr(int(match.group(1), 16))
        except ValueError:
            return match.group(0)
    value = re.sub(r"\\u([0-9a-fA-F]{4})", _repl, value)
    value = value.replace("\\/", "/")
    return value.strip().strip('"')


def _extract_stream_url_from_html(page_html: str) -> str:
    """从官方页面提取可播放的 mp4 直链，优先级：playAddr > og:video > <video src>。"""
    candidates: list[str] = []
    # playAddr JSON 字段（抖音页面内嵌，常见带转义）
    for pattern in (
        r'"playAddr"\s*:\s*"((?:[^"\\]|\\.)*)"',
        r'"play_addr"\s*:\s*"((?:[^"\\]|\\.)*)"',
        r'"src"\s*:\s*"((?:[^"\\]|\\.)*)"',
    ):
        for match in re.finditer(pattern, page_html):
            value = _unescape_stream_url(match.group(1))
            if value.startswith(("http://", "https://")):
                candidates.append(value)
    # og:video（标准 meta，微信/浏览器通用）
    if not candidates:
        for match in re.finditer(r'<meta[^>]+(?:property|name)=["\']og:video(?::url)?["\'][^>]*content=["\']([^"\']+)["\']', page_html):
            value = _unescape_stream_url(match.group(1))
            if value.startswith(("http://", "https://")):
                candidates.append(value)
    # <video ... src="...">
    if not candidates:
        for match in re.finditer(r"<video[^>]+src=[\"']([^\"']+)[\"']", page_html):
            value = _unescape_stream_url(match.group(1))
            if value.startswith(("http://", "https://")):
                candidates.append(value)
    if not candidates:
        return ""
    # 去重后优先非 .m3u8 直链
    uniq: list[str] = []
    for value in candidates:
        if value not in uniq:
            uniq.append(value)
    for value in uniq:
        if ".m3u8" not in value.lower():
            return value
    return uniq[0] if uniq else ""


# ---------------------------------------------------------------------------
# 直链过期校验（dy_q，P0-1：2026-11-29 播放卡顿修复）
# ---------------------------------------------------------------------------
# 抖音直链带 dy_q=Unix 时间戳（鉴权过期时刻）。播放会话实证：265 个会话里
# 195 个创建时链接已过期、单条链接最多复用 15 次——根因就是缓存的直链过期后
# 仍被拿去播放。播放前必须先校验，过期就强制重解析，禁止复用。
# 安全余量 5 分钟：直链在 5 分钟内过期也算过期，避免播到一半断掉。
STREAM_URL_EXPIRY_SAFETY_MARGIN_SECONDS = 300.0


def stream_url_expiry(url: str) -> float | None:
    """从直链里取 dy_q 过期时间戳（Unix 秒）；没有 dy_q 或解析失败返回 None。"""
    try:
        parsed = urllib.parse.urlparse(str(url or ""))
        query = urllib.parse.parse_qs(parsed.query)
        values = query.get("dy_q") or []
        for raw in values:
            try:
                stamp = float(str(raw).strip())
            except (TypeError, ValueError):
                continue
            if stamp > 0:
                return stamp
    except Exception:
        return None
    return None


def is_stream_url_expired(
    url: str,
    *,
    safety_margin_seconds: float = STREAM_URL_EXPIRY_SAFETY_MARGIN_SECONDS,
    now: float | None = None,
) -> bool:
    """直链是否已过期（或即将在安全余量内过期）。

    没有 dy_q 的链接无法判断有效期，按「未过期」处理——不误杀不带 dy_q 的
    非抖音 CDN 链接（yt-dlp 等来源）。
    """
    expiry = stream_url_expiry(url)
    if expiry is None:
        return False
    current = time.time() if now is None else float(now)
    return expiry - current <= float(safety_margin_seconds)


def resolve_fresh_stream_url(source_url: str, current_url: str = "") -> str:
    """用原始链接重解析，返回一条新鲜且未过期的直链；拿不到返回 ""。

    满足任一条件即算失败：解析失败、新直链为空、与旧直链相同、新直链已过期
    （含安全余量）。调用方拿到 "" 时不要再拿旧直链去播。
    """
    if not str(source_url or "").strip():
        return ""
    try:
        resolved = resolve_online_stream(source_url)
    except Exception:
        return ""
    if not isinstance(resolved, dict) or not resolved.get("ok"):
        return ""
    new_url = str(resolved.get("stream_url") or "").strip()
    if not new_url or new_url == str(current_url or "").strip():
        return ""
    if is_stream_url_expired(new_url):
        return ""
    return new_url


def _resolve_via_yt_dlp(url: str, timeout: float = DEFAULT_TIMEOUT) -> str:
    """P3 兜底：yt-dlp 提取直链（download=False，不落盘）。

    抖音当前要求新鲜 Cookie（匿名 ttwid 即可，无需登录）：
    优先使用调用方传入的 Cookie；否则自动从本机 Edge -> Chrome 提取浏览器 Cookie。
    """
    if yt_dlp is None:
        return ""
    try:
        options = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "socket_timeout": timeout,
            "http_headers": {"User-Agent": BROWSER_UA, "Referer": DOUYIN_REFERER},
        }
        with yt_dlp.YoutubeDL(options) as extractor:
            info = extractor.extract_info(url, download=False)
        if not isinstance(info, dict):
            return ""
        if info.get("url"):
            return str(info["url"])
        formats = info.get("formats") or []
        for entry in sorted(
            (f for f in formats if isinstance(f, dict)),
            key=lambda f: (int(f.get("height") or 0), int(f.get("width") or 0)),
            reverse=True,
        ):
            if entry.get("url") and ".m3u8" not in str(entry["url"]).lower():
                return str(entry["url"])
        return ""
    except Exception:
        return ""


def _resolve_via_yt_dlp_with_browser_cookie(url: str, timeout: float = DEFAULT_TIMEOUT) -> str:
    """带浏览器 Cookie 的 yt-dlp 解析（抖音需要新鲜 Cookie）。

    依次尝试：显式传入 -> 本机 Edge -> 本机 Chrome。
    """
    if yt_dlp is None:
        return ""
    for browser in (None, "edge", "chrome"):
        if browser is None:
            continue
        try:
            options = {
                "quiet": True,
                "no_warnings": True,
                "noplaylist": True,
                "socket_timeout": timeout,
                "http_headers": {"User-Agent": BROWSER_UA, "Referer": DOUYIN_REFERER},
                "cookiesfrombrowser": (browser,),
            }
            with yt_dlp.YoutubeDL(options) as extractor:
                info = extractor.extract_info(url, download=False)
            if not isinstance(info, dict):
                continue
            candidates: list[str] = []
            if info.get("url"):
                candidates.append(str(info["url"]))
            for entry in sorted(
                (f for f in (info.get("formats") or []) if isinstance(f, dict)),
                key=lambda f: (int(f.get("height") or 0), int(f.get("width") or 0)),
                reverse=True,
            ):
                if entry.get("url"):
                    candidates.append(str(entry["url"]))
            for candidate in candidates:
                if candidate and ".m3u8" not in candidate.lower():
                    return candidate
        except Exception:
            continue
    return ""


def _resolve_via_public_browser(url: str, timeout: float = PUBLIC_BROWSER_TIMEOUT) -> dict[str, Any]:
    """P2：独立 Edge 抓流插件（与下载共用 services.douyin_browser_download）。

    只解析直链、不落盘；插件不可用或失败时返回 ok=False + detail，由调用方
    统一归类错误码。
    """
    try:
        from services import douyin_browser_download
    except Exception as exc:  # pragma: no cover
        try:
            import douyin_browser_download  # type: ignore
        except Exception:
            return {"ok": False, "detail": f"独立浏览器插件不可用：{exc}"}
    try:
        # 插件冷启动（headless Edge + 详情接口）通常 2~5s；调用方可能只给 8s 的
        # 快速失败预算，但插件是最后的可用来源，固定给足 PUBLIC_BROWSER_TIMEOUT。
        return douyin_browser_download.extract_public_stream(url, timeout=PUBLIC_BROWSER_TIMEOUT)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "detail": f"{type(exc).__name__}: {str(exc)[:400]}"}


def resolve_online_stream(url: str, *, cookies: dict[str, str] | None = None, timeout: float = DEFAULT_TIMEOUT) -> dict[str, Any]:
    """解析抖音链接为可流播直链（不落盘）。

    降级顺序（与下载一致）：官方页面 HTML → yt-dlp → 独立 Edge 抓流插件；
    全部失败时返回统一错误码（COOKIE_REQUIRED / LINK_INVALID / VIDEO_REMOVED /
    RATE_LIMITED / GEO_BLOCKED / ENGINE_BROKEN），不会把失败误报为可播放。
    """
    text = str(url or "").strip()
    if not text:
        return _failure("video_link_unresolved", "视频链接为空。", retryable=False,
                        source_trace=["link"])
    if not _looks_like_douyin(text):
        return _failure("video_link_unresolved", "仅支持抖音链接在线播放。", retryable=False,
                        source_trace=["link"])
    if douyin_service is None:
        return _failure("temporary_service_error", "抖音解析组件不可用。",
                        source_trace=["resolve"])
    page_url, video_id, reason = _standard_page_url(text)
    if reason == "service_missing":
        return _failure("temporary_service_error", "抖音解析组件不可用。",
                        source_trace=["resolve"])
    if reason in {"video_link_unresolved", "non_video_unresolved"}:
        return _failure(
            "video_link_unresolved",
            "无法从链接中解析出视频。",
            suggestion="请确认链接是抖音作品分享链接后重试。",
            source_trace=["resolve"],
        )
    source_trace: list[str] = ["resolve"]
    detail_parts: list[str] = []

    # P1：官方页面取直链
    source_trace.append("official_page")
    page_html = ""
    try:
        page_html = _fetch_page(page_url, cookies=cookies, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        detail_parts.append(f"official_page: {type(exc).__name__}")
    stream = _extract_stream_url_from_html(page_html) if page_html else ""
    if stream:
        return {"ok": True, "stream_url": stream, "page_url": page_url,
                "video_id": video_id, "source": "official_page", "retryable": False,
                "source_trace": source_trace, "error_code": None}

    # P2：yt-dlp 兜底（快速失败；优先显式 Cookie，否则自动取本机浏览器 Cookie）
    source_trace.append("yt_dlp")
    stream = ""
    if cookies:
        stream = _resolve_via_yt_dlp(text, timeout=timeout)
    if not stream:
        stream = _resolve_via_yt_dlp_with_browser_cookie(text, timeout=timeout)
    if stream:
        return {"ok": True, "stream_url": stream, "page_url": page_url,
                "video_id": video_id, "source": "yt_dlp", "retryable": False,
                "source_trace": source_trace, "error_code": None}
    detail_parts.append("yt_dlp: 未取得直链（Fresh cookies / 403 或接口变更）")

    # P3：独立 Edge 抓流插件（与下载同一个插件，成功后同样受本地防跳播监控）
    source_trace.append("public_browser")
    plugin = _resolve_via_public_browser(text, timeout=timeout)
    if plugin.get("ok") and plugin.get("stream_url"):
        return {
            "ok": True,
            "stream_url": str(plugin["stream_url"]),
            "page_url": str(plugin.get("page_url") or page_url),
            "video_id": str(plugin.get("video_id") or video_id),
            "title": str(plugin.get("title") or ""),
            "source": "public_browser",
            "retryable": False,
            "source_trace": source_trace,
            "error_code": None,
        }
    detail_parts.append("public_browser: " + str(plugin.get("detail") or plugin.get("error") or "未取得直链")[:300])

    return _failure(
        "all_sources_failed",
        "在线视频服务暂时不可用。",
        detail=" | ".join(detail_parts),
        suggestion="本次不会被判定为已完成；请稍后重试，或在软件内下载后再播放。",
        source_trace=source_trace,
    )


def _looks_like_douyin(url: str) -> bool:
    try:
        host = str(urllib.parse.urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return host == "douyin.com" or host.endswith(".douyin.com") or host.endswith(".iesdouyin.com")


class _ExpiredStream(Exception):
    """上游直链已过期（403/410），可尝试用原始链接重解析。发出响应前才抛。"""


# 单次读超时：CDN 只建连不吐数据时，socket 超时拦不住 read()，
# 播放页会一直转圈。超时后直接掐断连接，让浏览器报加载失败走重试。
_READ_CHUNK_TIMEOUT_SECONDS = 20.0


def _send_upstream_error(handler: Any, message: str) -> None:
    """代理上游失败时回 502 JSON。调用方原样保留「发完 502 再抛」的行为。"""
    try:
        payload = json.dumps({"ok": False, "error": message}, ensure_ascii=False).encode("utf-8")
        handler.send_response(HTTPStatus.BAD_GATEWAY)
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Length", str(len(payload)))
        handler.end_headers()
        handler.wfile.write(payload)
    except Exception:
        pass


def _try_refresh_stream_url(source_url: str, failed_url: str) -> str:
    """直链过期时用记录里的原始链接重新解析一次，拿到新直链返回，失败返回 ""。

    只调一次 resolve_online_stream；新直链与旧的相同、或新直链已过期
    （含安全余量），也算失败，避免原地死循环 / 拿一条刚解析就过期的链接再播。
    """
    if not source_url:
        return ""
    try:
        resolved = resolve_online_stream(source_url)
    except Exception:
        return ""
    if not isinstance(resolved, dict) or not resolved.get("ok"):
        return ""
    new_url = str(resolved.get("stream_url") or "").strip()
    if not new_url or new_url == failed_url:
        return ""
    if is_stream_url_expired(new_url):
        return ""
    return new_url


def _read_chunk(remote: Any, size: int) -> bytes:
    """带单次超时保护的读：超时抛 TimeoutError，由调用方掐断连接。

    读线程是 daemon，超时后它仍可能卡在 read() 上，但 remote.close()
    会把它顶出来，进程退出也不受影响。
    """
    box: queue.Queue = queue.Queue(maxsize=1)

    def _reader() -> None:
        try:
            box.put(remote.read(size))
        except Exception as exc:  # noqa: BLE001 - 原样带回主线程再抛
            box.put(exc)

    thread = threading.Thread(target=_reader, daemon=True)
    thread.start()
    try:
        item = box.get(timeout=_READ_CHUNK_TIMEOUT_SECONDS)
    except queue.Empty:
        raise TimeoutError(
            f"读取远程视频流超时（单次读超过 {_READ_CHUNK_TIMEOUT_SECONDS:.0f} 秒）"
        ) from None
    if isinstance(item, Exception):
        raise item
    return item if isinstance(item, bytes) else bytes(item)


# ---------------------------------------------------------------------------
# 2. 远程流代理（本地播放壳 → 远程抖音 CDN，流式透传，支持 Range）
# ---------------------------------------------------------------------------
def stream_remote_video(
    handler: Any,
    stream_url: str,
    *,
    cookies: dict[str, str] | None = None,
    source_url: str | None = None,
) -> None:
    """把远程直链流式转发给本地播放壳（不落盘）。

    - 透传浏览器 Range 头（支持 seek）；
    - 带浏览器 UA / Referer（应对抖音 CDN 校验）；
    - 响应头只透传必要项，内容按块转发；
    - 失败返回 502 错误 JSON，由播放页 video error 呈现"暂不可用"。
    - 直链过期（403/410）时，若传了 ``source_url``（记录里的原始链接），
      用它重新解析一次拿新直链再重试一次；没传时保持原行为（直接 502）。
      调用方在 playback_http_service.py 的 /video 分支，需把
      ``record["source_url"]`` 传进来，刷新才会在生产链路真正生效。
    - 读循环每次读带单次超时保护（见 _read_chunk），CDN 假死不再让播放页转圈。
    """
    range_header = handler.headers.get("Range", "")
    headers = {
        "User-Agent": BROWSER_UA,
        "Referer": DOUYIN_REFERER,
        "Accept": "video/mp4,video/*;q=0.9,*/*;q=0.8",
    }
    if range_header:
        headers["Range"] = range_header
    if cookies:
        headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
    opener = _DIRECT_OPENER
    current_url = stream_url
    refreshed = False
    while True:
        try:
            _stream_single_attempt(handler, current_url, headers=headers, opener=opener)
            return
        except _ExpiredStream:
            if refreshed or not (source_url or "").strip():
                _send_upstream_error(handler, "在线视频源已过期，请重新打开播放页重试。")
                return
            refreshed = True
            new_url = _try_refresh_stream_url(str(source_url or ""), current_url)
            if not new_url:
                _send_upstream_error(handler, "在线视频源已过期，请重新打开播放页重试。")
                return
            current_url = new_url
            continue


def _stream_single_attempt(handler: Any, stream_url: str, *, headers: dict[str, str], opener: Any) -> None:
    """一次流式转发尝试。直链过期（403/410）时抛 _ExpiredStream（未发任何响应），
    其余上游失败按原行为发 502 后原样抛出。"""
    request = urllib.request.Request(stream_url, headers=headers)
    try:
        remote = opener.open(request, timeout=DEFAULT_TIMEOUT)
    except urllib.error.HTTPError as exc:
        # HTTPError 是 URLError 的子类，必须先于 URLError 捕获。
        if exc.code in (HTTPStatus.FORBIDDEN, HTTPStatus.GONE):
            raise _ExpiredStream(f"直链已过期（HTTP {exc.code}）") from exc
        _send_upstream_error(handler, "在线视频服务暂时不可用，请稍后重试。")
        raise
    except (urllib.error.URLError, OSError, TimeoutError):
        _send_upstream_error(handler, "在线视频服务暂时不可用，请稍后重试。")
        raise
    try:
        status = int(getattr(remote, "status", 200) or 200)
        if status in (HTTPStatus.FORBIDDEN, HTTPStatus.GONE):
            # 有些 CDN 不抛异常、直接回 403/410 状态码，同样走刷新重试。
            raise _ExpiredStream(f"直链已过期（HTTP {status}）")
        content_type = remote.headers.get("Content-Type") or "video/mp4"
        content_length = remote.headers.get("Content-Length")
        content_range = remote.headers.get("Content-Range")
        accept_ranges = remote.headers.get("Accept-Ranges")
        declared_bytes = 0
        try:
            declared_bytes = int(content_length or 0)
        except (TypeError, ValueError):
            declared_bytes = 0
        if declared_bytes > MAX_PROXY_BYTES and not content_range:
            # 超限必须**明确失败**：先回 502，别等头发完才发现装不下，
            # 否则浏览器按 Content-Length 一直等 EOF，播放页永远转圈。
            payload = json.dumps(
                {"ok": False, "error": "该在线视频文件超过在线播放上限，请使用软件内下载后再播放。"},
                ensure_ascii=False,
            ).encode("utf-8")
            handler.send_response(HTTPStatus.BAD_GATEWAY)
            handler.send_header("Content-Type", "application/json; charset=utf-8")
            handler.send_header("Content-Length", str(len(payload)))
            handler.end_headers()
            handler.wfile.write(payload)
            return
        handler.send_response(status)
        handler.send_header("Content-Type", content_type)
        if content_length:
            handler.send_header("Content-Length", content_length)
        if content_range:
            handler.send_header("Content-Range", content_range)
        if accept_ranges:
            handler.send_header("Accept-Ranges", accept_ranges)
        # 抖音直链带签名、有效期有限，10 分钟内可复用，避免每次 seek 都回源。
        handler.send_header("Cache-Control", "private, max-age=600")
        handler.end_headers()
        if str(getattr(handler, "command", "GET")).upper() == "HEAD":
            return
        total = 0
        while True:
            try:
                chunk = _read_chunk(remote, 512 * 1024)
            except TimeoutError:
                # CDN 假死：响应头已发出，无法改 502；直接掐断连接，
                # 浏览器报加载失败，播放页走 video error / stall 重试。
                handler.close_connection = True
                return
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_PROXY_BYTES:
                # 已经发出的 Content-Length 无法撤回：直接掐断连接，让浏览器立刻
                # 报「视频加载失败」，而不是等一个永远不会来的 EOF（表现为卡死）。
                handler.close_connection = True
                return
            handler.wfile.write(chunk)
    finally:
        try:
            remote.close()
        except Exception:
            pass
