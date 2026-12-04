# -*- coding: utf-8 -*-
"""通过独立浏览器读取公开抖音作品并原子化保存视频（v0.7.14 性能/正确性版）。

本文件同时承担：
1. **解析会话复用**：进程内共享一个 headless 浏览器（context 复用 + 访客 Cookie
   注入 + 拦截 image/font/css/media），单条解析从 2~21s 降到 ~1-3s；
2. **下载**：Range 分片并发（默认 4 连接）+ 断点续传（.part 按 Range 续传）+
   已存在文件秒传跳过；失败自动回退单连接；
3. **校验**：ffprobe 元数据（时长/视频流）+ 首尾各 3s 抽样解码，替代全片
   `ffmpeg -f null -`；超时动态 `size/(5MB/s)+60s`（下限 60s）；
4. **错误分流**：PARSE_FAILED / AUTH_REQUIRED / VERIFY_TIMEOUT / VIDEO_GONE /
   INVALID_URL 等独立错误码，禁止把校验问题误报为“登录状态不完整”；
5. **解析缓存**：aweme_id → stream_url，TTL 30 分钟，重试/重下不重复解析。

A7 硬约束：生产路径只允许 headless，禁止任何可见浏览器窗口。
"""
from __future__ import annotations

import asyncio
import atexit
import json
import math
import os
import re
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

try:  # 生产环境必有 requests；轻量测试解释器可能未装，延迟到运行期报错
    import requests
except Exception:  # pragma: no cover
    requests = None  # type: ignore

try:  # 正式客户端里有 path_context；独立测试也允许 import
    from storage import path_context  # type: ignore
except Exception:  # pragma: no cover
    path_context = None  # type: ignore

PRODUCTION_HEADLESS = True
HEADLESS_LAUNCH_ARGS = (
    "--disable-blink-features=AutomationControlled",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-dev-shm-usage",
)
DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
DOUYIN_REFERER = "https://www.douyin.com/"
BROWSER_TIMEOUT_DEFAULT = 35
PARSE_MAX_ATTEMPTS = 3
PARSE_SESSION_IDLE_SECONDS = 180

PARSE_CACHE_TTL_SECONDS = 1800
DOWNLOAD_CONNECTIONS = max(1, int(os.environ.get("STUDYCHECK_DOUYIN_CONNECTIONS", "4") or 4))
DOWNLOAD_RANGE_MIN_BYTES = 2 * 1024 * 1024
DOWNLOAD_CHUNK_SIZE = 1024 * 1024
VALIDATE_SAMPLE_SECONDS = 3
VALIDATE_MIN_TIMEOUT = 60
VALIDATE_TARGET_BYTES_PER_SECOND = 5 * 1024 * 1024
VALIDATE_TIMEOUT_CAP = 900
VALIDATE_META_TIMEOUT = 30


# ---------------------------------------------------------------------------
# 错误分流
# ---------------------------------------------------------------------------
class BrowserDownloadError(RuntimeError):
    """兼容旧调用方的基类。"""


class DouyinDownloadError(BrowserDownloadError):
    error_code = "ENGINE_BROKEN"
    retryable = True
    suggestion = "请稍后重试；仍失败请检查 Edge/Chrome 是否可正常访问抖音。"

    def __init__(
        self,
        message: str,
        *,
        error_code: str | None = None,
        suggestion: str | None = None,
        retryable: bool | None = None,
        detail: str | None = None,
    ) -> None:
        super().__init__(message)
        if error_code:
            self.error_code = error_code
        if suggestion:
            self.suggestion = suggestion
        if retryable is not None:
            self.retryable = retryable
        self.detail = detail or message


class InvalidUrlError(DouyinDownloadError):
    error_code = "INVALID_URL"
    retryable = False
    suggestion = "请粘贴完整抖音分享链接（如 https://www.douyin.com/video/<15-20位数字>）。"


class NonVideoWorkError(DouyinDownloadError):
    """图文/音乐作品：客观没有视频流，不是下载失败。"""
    error_code = "NON_VIDEO_WORK"
    retryable = False
    suggestion = "该作品是图文/音乐内容，没有视频可下载；请换视频作品或仅在线浏览。"


class VideoGoneError(DouyinDownloadError):
    error_code = "VIDEO_GONE"
    retryable = False
    suggestion = "换一个链接（不换源）；请向老师确认视频是否仍公开。"


class ParseFailedError(DouyinDownloadError):
    error_code = "PARSE_FAILED"
    retryable = True
    suggestion = "请稍后重试；连续失败请在客户端内打开抖音网页版登录一次后再试。"


class AuthRequiredError(DouyinDownloadError):
    error_code = "AUTH_REQUIRED"
    retryable = True
    suggestion = "请在客户端内打开抖音网页版登录一次后重试；也可先关闭 Edge/Chrome 再试。"


class VerifyTimeoutError(DouyinDownloadError):
    error_code = "VERIFY_TIMEOUT"
    retryable = True
    suggestion = "请稍后重试（会断点续传，不重复下载）；仍失败请检查磁盘空间。"


class VerifyFailedError(DouyinDownloadError):
    error_code = "VERIFY_FAILED"
    retryable = True
    suggestion = "请重试（会重新校验/续传）；连续失败请反馈日志。"


class BrowserUnavailableError(DouyinDownloadError):
    error_code = "BROWSER_UNAVAILABLE"
    retryable = False
    suggestion = "请安装 Microsoft Edge（Windows 自带）后重试；或手动下载视频后放入该视频的任务目录。"


def _classify_failure(detail: str) -> tuple[str, str, bool]:
    """兼容旧调用：把文本归为 (error_code, suggestion, retryable)。"""
    try:
        from services.douyin_dl.errors import classify_failure_text
    except Exception:  # pragma: no cover
        try:
            from douyin_dl.errors import classify_failure_text  # type: ignore
        except Exception:
            return "ENGINE_BROKEN", "请稍后重试；仍失败请检查 Edge 是否可正常访问抖音。", True
    try:
        classification = classify_failure_text(detail)
    except Exception:
        return "ENGINE_BROKEN", "请稍后重试；仍失败请检查 Edge 是否可正常访问抖音。", True
    return classification.code, classification.suggestion, classification.retryable


def _error_from_detail(detail: str) -> DouyinDownloadError:
    code, suggestion, retryable = _classify_failure(detail)
    mapping = {
        "PARSE_FAILED": ParseFailedError,
        "AUTH_REQUIRED": AuthRequiredError,
        "VERIFY_TIMEOUT": VerifyTimeoutError,
        "VERIFY_FAILED": VerifyFailedError,
        "VIDEO_GONE": VideoGoneError,
        "NON_VIDEO_WORK": NonVideoWorkError,
        "INVALID_URL": InvalidUrlError,
        "BROWSER_UNAVAILABLE": BrowserUnavailableError,
    }
    error_cls = mapping.get(code, DouyinDownloadError)
    try:
        from services.douyin_dl.errors import classify_failure_text
        message = classify_failure_text(detail).message
    except Exception:  # pragma: no cover
        message = detail
    return error_cls(message, error_code=code, suggestion=suggestion, retryable=retryable, detail=detail)


# ---------------------------------------------------------------------------
# URL / 播放地址
# ---------------------------------------------------------------------------
def _content_id(url: str) -> str:
    parsed = urlparse(str(url or "").strip())
    match = re.search(r"/(?:share/)?(?:video|note)/(\d{15,22})(?:/|$)", parsed.path)
    if match:
        return match.group(1)
    query = parse_qs(parsed.query)
    for key in ("modal_id", "aweme_id", "vid"):
        value = str((query.get(key) or [""])[0])
        if re.fullmatch(r"\d{15,22}", value):
            return value
    return ""


def _resolve_url(url: str) -> tuple[str, str]:
    value = str(url or "").strip()
    parsed = urlparse(value)
    if parsed.hostname not in {"v.douyin.com", "www.douyin.com", "douyin.com"}:
        raise InvalidUrlError("仅支持抖音作品链接。")
    video_id = _content_id(value)
    if not video_id and parsed.hostname == "v.douyin.com":
        try:
            with requests.get(
                value,
                timeout=(10, 20),
                allow_redirects=True,
                headers={"User-Agent": DESKTOP_UA},
            ) as response:
                response.raise_for_status()
                value = response.url
                video_id = _content_id(value)
        except requests.RequestException as exc:
            raise ParseFailedError(f"短链展开失败：{exc}") from exc
    if not video_id:
        raise InvalidUrlError("未识别到单个抖音作品 ID。")
    kind = "note" if "/note/" in urlparse(value).path else "video"
    return f"https://www.douyin.com/{kind}/{video_id}", video_id


_NON_VIDEO_URL_MARKERS = (
    "bytednsdoc.com", "ies-music", "images_no_sound", "/obj/ies-music",
    ".mp3", ".m4a", ".aac", ".wav", ".jpg", ".jpeg", ".png", ".webp", ".gif",
)
_VIDEO_URL_MARKERS = (
    "douyinvod.com", "bytev.cn", "aweme/v1/play", "video/tos", "snssdk.com/aweme",
)


def _url_is_probably_video(value: str) -> bool | None:
    lowered = value.lower()
    if any(marker in lowered for marker in _NON_VIDEO_URL_MARKERS):
        return False
    if any(marker in lowered for marker in _VIDEO_URL_MARKERS):
        return True
    return None


_VIDEO_FILE_EXTENSIONS = (".mp4", ".mov", ".mkv", ".webm", ".flv", ".m4v", ".avi")


def _is_direct_video_file(value: str) -> bool:
    """URL 路径本身就是视频文件，而不是 opaque 播放接口。

    例如 ``.../xyz.mp4`` 是直接文件，``bytev.cn/aweme/v1/play/?video_id=..``
    是播放接口——后者能播但不是文件，排序时排在直接文件之后。
    """
    return urlparse(str(value or "")).path.lower().endswith(_VIDEO_FILE_EXTENSIONS)


def _candidate_urls(item: dict[str, Any]) -> list[str]:
    video = item.get("video") or {}

    def _as_int(value: Any) -> int:
        try:
            return int(float(str(value).strip()))
        except (TypeError, ValueError):
            return 0

    # 统一排序键：（高度，宽度，直接视频文件，码率）降序。变体与默认 play_addr
    # 放在同一把尺子上排，而不是“变体永远在默认前面”：高度决胜（1080p > 720p
    # > 预览）；同高度时路径本身就是视频文件者（.../xyz.mp4）优先于 opaque
    # 播放接口（bytev.cn/aweme/v1/play/...）；码率只在前两者都相同时才起作用。
    # 坏行（None、没 play_addr、没 url_list）直接跳过，不能让一条坏数据拖垮
    # 整个排序。旧实现按码率字符串排序（"500000" > "1000000"），720p 会排在
    # 1080p 前面。
    ranked: list[tuple[tuple[int, int, int, int], str]] = []

    def _collect(play_addr: Any, bit_rate: int) -> None:
        if not isinstance(play_addr, dict):
            return
        height = _as_int(play_addr.get("height"))
        width = _as_int(play_addr.get("width"))
        for url in (play_addr.get("url_list") or []):
            if isinstance(url, str):
                ranked.append((
                    (height, width, 1 if _is_direct_video_file(url) else 0, bit_rate),
                    url,
                ))

    for row in video.get("bit_rate") or []:
        if not isinstance(row, dict):
            continue
        _collect(row.get("play_addr"), _as_int(row.get("bit_rate")))
    # 默认 play_addr 是兜底（通常是低清预览），本身没有码率；它有没有高度
    # 按自带的 width/height 算，和变体拼同一张榜。
    for key in ("play_addr", "play_addr_h264", "play_addr_265"):
        _collect(video.get(key) or {}, 0)
    ranked.sort(key=lambda entry: entry[0], reverse=True)
    unique = list(dict.fromkeys(
        value for _key, value in ranked
        if isinstance(value, str) and urlparse(value).scheme == "https"
    ))
    known_video: list[str] = []
    unknown: list[str] = []
    for value in unique:
        verdict = _url_is_probably_video(value)
        if verdict is True:
            known_video.append(value)
        elif verdict is None:
            unknown.append(value)
    return known_video + unknown


def _cache_file() -> Path:
    base = Path(path_context.USER_DATA_DIR) if path_context is not None else Path.cwd() / "user_data"
    return base / "cache" / "douyin_parse.json"


def _load_cache() -> dict[str, Any]:
    path = _cache_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_cache(cache: dict[str, Any]) -> None:
    path = _cache_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        now = time.time()
        cache = {k: v for k, v in cache.items() if isinstance(v, dict) and float(v.get("expires_at") or 0) > now}
        path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def _cache_get(video_id: str) -> dict[str, Any] | None:
    cache = _load_cache()
    entry = cache.get(str(video_id))
    if not isinstance(entry, dict):
        return None
    if float(entry.get("expires_at") or 0) <= time.time():
        return None
    urls = [url for url in (entry.get("stream_urls") or []) if isinstance(url, str) and url.startswith("https://")]
    if not urls:
        return None
    # 缓存条目本身的 TTL（30 分钟）不等于地址签名有效期：抖音播放地址自带
    # dy_q 过期时间戳，可能比缓存条目更早到期。过期地址必须剔除，全部过期
    # 则视作未命中并重新解析，否则下载端拿着过期地址硬下只会失败。
    urls = [url for url in urls if not _is_play_url_expired(url)]
    if not urls:
        return None
    return {**entry, "stream_urls": urls}


def _cache_drop(video_id: str) -> None:
    """删除指定视频的解析缓存条目（地址过期/失效后强制下次重新解析）。"""
    cache = _load_cache()
    if str(video_id) in cache:
        cache.pop(str(video_id), None)
        _save_cache(cache)


def _play_url_signature_expiry(url: str) -> float | None:
    """解析播放地址里的 dy_q 签名过期时间戳；没有 dy_q 返回 None。"""
    try:
        raw = parse_qs(urlparse(str(url or "")).query).get("dy_q")
    except Exception:
        return None
    if not raw:
        return None
    try:
        value = float(raw[0])
    except (TypeError, ValueError, IndexError):
        return None
    return value if value > 0 else None


def _is_play_url_expired(url: str, margin_seconds: float = 60.0) -> bool:
    """播放地址是否已过期（或即将在 margin 内过期）。没有 dy_q 时不判过期。"""
    expiry = _play_url_signature_expiry(url)
    if expiry is None:
        return False
    return time.time() + max(0.0, float(margin_seconds)) >= expiry


def _cleanup_candidate_parts(output_dir: Path, video_id: str, keep: Path | None = None) -> list[str]:
    """删除指定视频的多候选残留分片（``<video_id>.mp4.part.alt*``）。

    较慢的候选即使下载成功也会被丢弃，但它的 ``.part.altN`` 文件之前没人删
    （现场 16 个目录、33 个文件、约 1.29GB）。``keep`` 指定的胜出文件保留；
    最终 ``.mp4`` 成品和 ``task.json`` 等绝不动；规范 ``.part`` 断点续传文件
    也保留（失败重试可续传）。
    """
    deleted: list[str] = []
    if not video_id:
        return deleted
    keep_resolved = keep.resolve() if keep is not None else None
    try:
        candidates = list(Path(output_dir).glob(f"{video_id}.mp4.part.alt*"))
    except OSError:
        return deleted
    for path in candidates:
        if not path.is_file():
            continue
        if keep_resolved is not None and path.resolve() == keep_resolved:
            continue
        try:
            path.unlink()
            deleted.append(str(path))
        except OSError:
            pass
    return deleted


def _cache_put(video_id: str, urls: list[str], user_agent: str, cookies: list[dict], title: str = "") -> None:
    if not urls:
        return
    cache = _load_cache()
    cache[str(video_id)] = {
        "stream_urls": urls[:6],
        "user_agent": user_agent,
        "cookies": cookies[:80],
        "title": title,
        "created_at": time.time(),
        "expires_at": time.time() + PARSE_CACHE_TTL_SECONDS,
    }
    _save_cache(cache)


# ---------------------------------------------------------------------------
# 浏览器解析会话（进程内复用 headless browser/context + 访客 Cookie）
# ---------------------------------------------------------------------------
def _launch_options(channel: str | None) -> dict[str, Any]:
    options: dict[str, Any] = {"headless": PRODUCTION_HEADLESS, "args": list(HEADLESS_LAUNCH_ARGS)}
    if channel:
        options["channel"] = channel
    return options


def _looks_like_non_video_work(item: dict[str, Any]) -> bool:
    """图文（aweme_type=68/images）或 duration=0 且无视频候选的作品：没有可下载视频。"""
    if item.get("images"):
        return True
    try:
        aweme_type = int(item.get("aweme_type") or 0)
    except Exception:
        aweme_type = 0
    if aweme_type == 68:
        return True
    video = item.get("video") or {}
    try:
        duration = int(video.get("duration") or 0)
    except Exception:
        duration = 0
    return duration == 0 and not _candidate_urls(item)


async def _extract_on_context(
    context: Any,
    url: str,
    video_id: str,
    timeout: int,
) -> tuple[dict[str, Any], list[str], str, list[dict]]:
    """在已复用的 browser context 上打开一条作品并读取播放信息。"""
    page = await context.new_page()
    ready = asyncio.Event()
    found: dict[str, Any] = {}
    tasks: set[asyncio.Task] = set()
    blocked_types = {"image", "media", "font", "stylesheet"}
    media_markers = ("douyinvod.com", "/aweme/v1/play/", "video/tos")

    async def on_response(response) -> None:
        if "/aweme/v1/web/aweme/detail/" not in response.url or response.status != 200:
            return
        try:
            payload = await response.json()
            item = payload.get("aweme_detail")
            if not item or str(item.get("aweme_id")) != video_id:
                return
            if _candidate_urls(item):
                found["item"] = item
                ready.set()
            elif _looks_like_non_video_work(item):
                # 图文/音乐作品：没有视频流，提前返回，避免等满超时后误报 PARSE_FAILED
                found["item"] = item
                found["non_video"] = True
                ready.set()
        except Exception:
            return

    async def on_route(route) -> None:
        request = route.request
        if request.resource_type in blocked_types or any(marker in request.url for marker in media_markers):
            await route.abort()
            return
        await route.continue_()

    def queue_response(response) -> None:
        task = asyncio.create_task(on_response(response))
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    page.on("response", queue_response)
    await page.route("**/*", on_route)
    try:
        navigation_url = f"https://www.douyin.com/video/{video_id}" if "/note/" in url else url
        await page.goto(navigation_url, wait_until="domcontentloaded", timeout=timeout * 1000)
        try:
            await asyncio.wait_for(ready.wait(), timeout=timeout)
        except asyncio.TimeoutError as exc:
            body = ""
            try:
                body = (await page.locator("body").inner_text())[:1800]
            except Exception:
                pass
            if any(word in body for word in ("验证后继续", "安全验证", "请完成验证")):
                raise AuthRequiredError("抖音要求人工安全验证。") from exc
            raise ParseFailedError("未获得公开作品的有效播放信息。") from exc
        item = found["item"]
        return item, _candidate_urls(item), await page.evaluate("navigator.userAgent"), await context.cookies()
    finally:
        for task in list(tasks):
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await page.close()


class _ParseSession:
    """单例：后台事件循环里复用 playwright browser/context。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._playwright: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._last_used = 0.0
        self._closed = False

    # -- lifecycle ---------------------------------------------------------
    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        if self._loop is not None and self._thread is not None and self._thread.is_alive():
            return self._loop
        loop = asyncio.new_event_loop()
        self._loop = loop
        self._thread = threading.Thread(target=self._loop_runner, args=(loop,), daemon=True,
                                        name="douyin-parse-session")
        self._thread.start()
        self._closed = False
        return loop

    @staticmethod
    def _loop_runner(loop: asyncio.AbstractEventLoop) -> None:
        asyncio.set_event_loop(loop)
        loop.run_forever()

    def _run_coro(self, coro, timeout: float):
        loop = self._ensure_loop()
        future = asyncio.run_coroutine_threadsafe(coro, loop)
        return future.result(timeout)

    async def _start_async(self) -> None:
        if self._browser is not None:
            return
        try:
            from playwright.async_api import async_playwright
        except Exception as exc:  # pragma: no cover
            raise BrowserUnavailableError("独立浏览器组件不可用。") from exc
        errors: list[str] = []
        self._playwright = await async_playwright().start()
        for channel in ("msedge", "chrome", None):
            try:
                self._browser = await self._playwright.chromium.launch(
                    **_launch_options(channel)
                )
                break
            except Exception as exc:  # noqa: BLE001
                errors.append(str(exc).splitlines()[0])
        if self._browser is None:
            try:
                await self._playwright.stop()
            except Exception:
                pass
            self._playwright = None
            raise BrowserUnavailableError("未找到可启动的 Edge、Chrome 或 Chromium。" + " | ".join(errors[:2]))
        self._context = await self._browser.new_context(
            viewport={"width": 1365, "height": 900},
            locale="zh-CN",
            user_agent=DESKTOP_UA,
            ignore_https_errors=True,
        )
        # 注入访客 Cookie：先访问一次首页拿 ttwid/odin_tt 等
        try:
            page = await self._context.new_page()
            await page.goto(DOUYIN_REFERER, wait_until="domcontentloaded", timeout=25000)
            await page.wait_for_timeout(1200)
            await page.close()
        except Exception:
            pass

    def ensure_started(self) -> None:
        with self._lock:
            self._start_coro_sync()

    def _start_coro_sync(self) -> None:
        if self._browser is not None:
            return
        try:
            self._run_coro(self._start_async(), timeout=60)
        except DouyinDownloadError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise BrowserUnavailableError(f"浏览器解析会话启动失败：{exc}") from exc

    # -- extract -----------------------------------------------------------
    async def _extract_async(self, url: str, video_id: str, timeout: int):
        await self._start_async()
        return await _extract_on_context(self._context, url, video_id, timeout)

    def extract(self, url: str, video_id: str, timeout: int):
        self.maybe_idle_close()
        with self._lock:
            self._start_coro_sync()
        try:
            # 并发解析：同一 context 上开多个 page（不再整段持锁）
            result = self._run_coro(self._extract_async(url, video_id, timeout), timeout=timeout + 20)
            self._last_used = time.time()
            return result
        except DouyinDownloadError:
            self._last_used = time.time()
            raise
        except Exception as exc:  # noqa: BLE001
            raise ParseFailedError(f"浏览器解析失败：{exc}") from exc

    def maybe_idle_close(self) -> None:
        if self._browser is None:
            return
        if time.time() - self._last_used < PARSE_SESSION_IDLE_SECONDS:
            return
        self.close()

    def close(self) -> None:
        with self._lock:
            loop = self._loop
            if loop is None:
                self._browser = None
                self._context = None
                return
            try:
                future = asyncio.run_coroutine_threadsafe(self._close_async(), loop)
                future.result(timeout=15)
            except Exception:
                pass
            try:
                loop.call_soon_threadsafe(loop.stop)
            except Exception:
                pass
            thread = self._thread
            if thread is not None:
                thread.join(timeout=5)
            self._loop = None
            self._thread = None
            self._closed = True

    async def _close_async(self) -> None:
        try:
            if self._context is not None:
                await self._context.close()
        except Exception:
            pass
        try:
            if self._browser is not None:
                await self._browser.close()
        except Exception:
            pass
        try:
            if self._playwright is not None:
                await self._playwright.stop()
        except Exception:
            pass
        self._context = None
        self._browser = None
        self._playwright = None


_PARSE_SESSION = _ParseSession()
atexit.register(_PARSE_SESSION.close)


def _set_parse_session_for_tests(session: Any) -> None:
    """测试注入点：替换/恢复解析会话。"""
    global _PARSE_SESSION
    _PARSE_SESSION = session


def _get_parse_session() -> _ParseSession:
    return _PARSE_SESSION


async def _extract(url: str, video_id: str, timeout: int) -> tuple[dict[str, Any], list[str], str, list[dict]]:
    """一次性解析（不经过复用会话；供测试/回退使用）。"""
    try:
        from playwright.async_api import async_playwright
    except Exception as exc:  # pragma: no cover
        raise BrowserUnavailableError("独立浏览器组件不可用。") from exc
    async with async_playwright() as playwright:
        browser = None
        errors: list[str] = []
        for channel in ("msedge", "chrome", None):
            try:
                browser = await playwright.chromium.launch(**_launch_options(channel))
                break
            except Exception as exc:  # noqa: BLE001
                errors.append(str(exc).splitlines()[0])
        if browser is None:
            raise BrowserUnavailableError("未找到可启动的 Edge、Chrome 或 Chromium。" + " | ".join(errors[:2]))
        if not PRODUCTION_HEADLESS:  # pragma: no cover
            await browser.close()
            raise BrowserDownloadError("生产路径禁止以可见窗口运行浏览器。")
        context = await browser.new_context(viewport={"width": 1365, "height": 900},
                                            locale="zh-CN", user_agent=DESKTOP_UA,
                                            ignore_https_errors=True)
        try:
            return await _extract_on_context(context, url, video_id, timeout)
        finally:
            try:
                await context.close()
            finally:
                await browser.close()


def _extract_with_retry(
    url: str,
    video_id: str,
    timeout: int,
    emit: Callable[[str], None] | None = None,
) -> tuple[dict[str, Any], list[str], str, list[dict], dict[str, Any]]:
    """解析（复用会话 + 重试），返回 (item, urls, ua, cookies, timing)。"""
    started = time.monotonic()
    last_exc: Exception | None = None
    session = _get_parse_session()
    for attempt in range(1, PARSE_MAX_ATTEMPTS + 1):
        try:
            item, urls, user_agent, cookies = session.extract(url, video_id, timeout)
            elapsed = round(time.monotonic() - started, 2)
            if not urls:
                if _looks_like_non_video_work(item):
                    raise NonVideoWorkError("该作品是图文/音乐作品，没有可下载视频。")
                raise ParseFailedError("作品没有可用的视频地址。")
            return item, urls, user_agent, cookies, {"parse_seconds": elapsed, "parse_attempts": attempt}
        except DouyinDownloadError as exc:
            last_exc = exc
            if exc.error_code in {"INVALID_URL", "VIDEO_GONE", "AUTH_REQUIRED", "BROWSER_UNAVAILABLE"}:
                raise
        except Exception as exc:  # noqa: BLE001
            last_exc = _error_from_detail(str(exc))
        if attempt < PARSE_MAX_ATTEMPTS:
            if emit is not None:
                emit(f"抖音公开浏览器回退：解析失败，{2 * attempt} 秒后重试（{attempt}/{PARSE_MAX_ATTEMPTS}）")
            time.sleep(2 * attempt)
    # 最后一次兜底：换一个独立解析实例再确认一次，尽量把图文/音乐作品识别为 NON_VIDEO_WORK，
    # 只有确实无法判定时才归 PARSE_FAILED，并明确中文提示“无法确认是否视频”。
    try:
        item, urls, user_agent, cookies = asyncio.run(_extract(url, video_id, timeout))
        if urls:
            return item, urls, user_agent, cookies, {"parse_seconds": round(time.monotonic() - started, 2),
                                                     "parse_attempts": PARSE_MAX_ATTEMPTS + 1,
                                                     "fallback_extract": True}
        if _looks_like_non_video_work(item):
            raise NonVideoWorkError("该作品是图文/音乐作品，没有可下载视频。")
    except NonVideoWorkError:
        raise
    except Exception:
        pass
    if isinstance(last_exc, NonVideoWorkError):
        raise last_exc
    raise ParseFailedError(
        "无法确认该作品是否为视频作品（解析未完成）。",
        suggestion="解析未完成，无法判断内容类型；请稍后重试，这不等于下载失败。",
    )


# ---------------------------------------------------------------------------
# 校验：ffprobe 元数据 + 首尾抽样解码（不再全片解码）
# ---------------------------------------------------------------------------
def _ffmpeg_exe() -> str:
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def _run_media_command(command: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
    )


def _validate_timeout(size_bytes: int) -> float:
    """校验超时：size/(5MB/s) + 60s，下限 60s，上限 900s（>300MB 不超时）。"""
    return min(VALIDATE_TIMEOUT_CAP, max(VALIDATE_MIN_TIMEOUT, size_bytes / VALIDATE_TARGET_BYTES_PER_SECOND + VALIDATE_MIN_TIMEOUT))


def _optional_float(value: Any) -> float | None:
    """ffprobe 的字段可能是 'N/A' 或缺失。解析不出来返回 None，不要假装是 0。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _parse_duration(text: str) -> float:
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", text or "")
    if not match:
        return 0.0
    return int(match.group(1)) * 3600 + int(match.group(2)) * 60 + float(match.group(3))


def probe_video(path: Path, *, timeout: float = VALIDATE_META_TIMEOUT) -> dict[str, Any]:
    """快速读取媒体元数据（ffprobe 优先；imageio-ffmpeg 只带 ffmpeg 时用 -i）。"""
    size = path.stat().st_size
    ffprobe = os.environ.get("STUDYCHECK_FFPROBE", "").strip()
    ffmpeg = _ffmpeg_exe()
    if not ffprobe:
        candidate = Path(ffmpeg).with_name("ffprobe.exe")
        ffprobe = str(candidate) if candidate.is_file() else ""
    command = [ffprobe, "-v", "error", "-show_entries",
               "format=duration,size:stream=codec_type,codec_name,width,height,channels,sample_rate,start_time,duration",
               "-of", "json", str(path)] if ffprobe else [ffmpeg, "-hide_banner", "-i", str(path)]
    started = time.monotonic()
    try:
        completed = _run_media_command(command, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise VerifyTimeoutError(f"读取媒体信息超时（{timeout:.0f}s）。") from exc
    elapsed = round(time.monotonic() - started, 2)
    text = (completed.stdout or "") + "\n" + (completed.stderr or "")
    duration = 0.0
    has_video = False
    has_audio = False
    codec = ""
    audio_codec = ""
    audio_channels = 0
    audio_sample_rate = 0
    width = height = 0
    video_start = video_stream_duration = None
    audio_start = audio_stream_duration = None
    if ffprobe and (completed.stdout or "").strip():
        try:
            payload = json.loads(completed.stdout)
            duration = float((payload.get("format") or {}).get("duration") or 0)
            for stream in payload.get("streams") or []:
                kind = stream.get("codec_type")
                if kind == "video" and not has_video:
                    has_video = True
                    codec = str(stream.get("codec_name") or "")
                    width = int(stream.get("width") or 0)
                    height = int(stream.get("height") or 0)
                    video_start = _optional_float(stream.get("start_time"))
                    video_stream_duration = _optional_float(stream.get("duration"))
                elif kind == "audio" and not has_audio:
                    has_audio = True
                    audio_codec = str(stream.get("codec_name") or "")
                    audio_start = _optional_float(stream.get("start_time"))
                    audio_stream_duration = _optional_float(stream.get("duration"))
                    try:
                        audio_channels = int(stream.get("channels") or 0)
                    except (TypeError, ValueError):
                        audio_channels = 0
                    try:
                        audio_sample_rate = int(stream.get("sample_rate") or 0)
                    except (TypeError, ValueError):
                        audio_sample_rate = 0
        except Exception:
            pass
    if not duration:
        duration = _parse_duration(text)
    if not has_video:
        has_video = bool(re.search(r"Stream #\d+:\d+.*: Video:", text))
        match = re.search(r"Video:\s*([a-zA-Z0-9_]+).*?(\d{2,5})x(\d{2,5})", text)
        if match:
            codec = codec or match.group(1)
            width = width or int(match.group(2))
            height = height or int(match.group(3))
    if not has_audio:
        # 源视频本来就没有音轨是正常情况（部分素材就是静音），这里只记录事实，
        # 由上层决定提示还是继续；不能直接判成「下载失败」。
        has_audio = bool(re.search(r"Stream #\d+:\d+.*: Audio:", text))
        audio_match = re.search(r"Audio:\s*([a-zA-Z0-9_]+).*?(\d+) Hz", text)
        if audio_match:
            audio_codec = audio_codec or audio_match.group(1)
            audio_sample_rate = audio_sample_rate or int(audio_match.group(2))
    # 音画时间戳事实：只记录两条流各自的 start_time / 时长与差值，**不据此自动判
    # 定「不同步」**——播放器按时间轴对齐，音频晚 0.4s 起播常常只是片头静音。
    # 真正的错位要看播放时的实际偏移，这里提供的是排除/确认源文件问题的事实。
    av_timing = {
        "video_start": video_start,
        "audio_start": audio_start,
        "offset_seconds": (
            round(audio_start - video_start, 3)
            if video_start is not None and audio_start is not None else None
        ),
        "video_stream_duration": video_stream_duration,
        "audio_stream_duration": audio_stream_duration,
        "duration_gap_seconds": (
            round(audio_stream_duration - video_stream_duration, 3)
            if video_stream_duration is not None and audio_stream_duration is not None else None
        ),
    }
    return {
        "size": size,
        "duration": round(duration, 3),
        "has_video": has_video,
        "has_audio": has_audio,
        "codec": codec,
        "audio_codec": audio_codec,
        "audio_channels": audio_channels,
        "audio_sample_rate": audio_sample_rate,
        "width": width,
        "height": height,
        "av_timing": av_timing,
        "probe_seconds": elapsed,
        "probe_engine": "ffprobe" if ffprobe else "ffmpeg-i",
    }


def _validate_video(path: Path) -> dict[str, Any]:
    """快速校验：元数据（时长/视频流）+ 首尾各 3s 抽样解码。"""
    if not path.is_file() or path.stat().st_size < 1024:
        raise VerifyFailedError("下载文件为空或过小，无法校验。")
    info = probe_video(path)
    if not info["has_video"]:
        raise VerifyFailedError("文件中没有视频流（可能下载到错误页）。")
    if info["duration"] <= 0:
        raise VerifyFailedError("无法读取视频时长（文件可能损坏）。")
    size = info["size"]
    timeout = _validate_timeout(size)
    ffmpeg = _ffmpeg_exe()
    started = time.monotonic()
    # -ss/-sseof 是输入选项，必须在 -i 之前；只解码首尾各 3 秒，不做全片解码
    samples = (
        ["-ss", "0", "-t", str(VALIDATE_SAMPLE_SECONDS)],
        ["-sseof", f"-{VALIDATE_SAMPLE_SECONDS}", "-t", str(VALIDATE_SAMPLE_SECONDS)],
    )
    for sample_args in samples:
        command = [ffmpeg, "-v", "error", *sample_args, "-i", str(path), "-f", "null", "-"]
        try:
            completed = _run_media_command(command, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise VerifyTimeoutError(f"抽样解码超时（>{timeout:.0f}s）。") from exc
        if completed.returncode != 0 or (completed.stderr or "").strip():
            raise VerifyFailedError("抽样解码失败：" + (completed.stderr or "unknown")[-300:])
    info["validate_seconds"] = round(time.monotonic() - started, 2)
    info["validate_timeout"] = round(timeout, 1)
    # 质量结论随下载结果一起落库：以后学生报「没有声音 / 播不动」，
    # 直接看这条记录就知道是源文件本身没音轨，还是下载/解码出了问题。
    # 缺音轨只记警告不判失败——一部分素材本来就是静音视频。
    warnings: list[str] = []
    if not info.get("has_audio"):
        warnings.append("no_audio_stream")
    timing = info.get("av_timing") if isinstance(info.get("av_timing"), dict) else {}
    gap = timing.get("duration_gap_seconds")
    if isinstance(gap, (int, float)) and info.get("duration"):
        # 音轨比画面短得明显：转封装不完整或下载被截断的常见形态。
        # 只记警告并保留文件，让学生自己决定重下还是继续看。
        if abs(gap) > 1.0 and abs(gap) / float(info["duration"]) > 0.02:
            warnings.append("stream_duration_mismatch")
    info["warnings"] = warnings
    info["quality"] = {
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "result": "ok",
        "size": info["size"],
        "duration": info["duration"],
        "has_video": info["has_video"],
        "has_audio": bool(info.get("has_audio")),
        "codec": info["codec"],
        "audio_codec": info.get("audio_codec", ""),
        "av_timing": timing,
        "probe_engine": info["probe_engine"],
        "warnings": warnings,
    }
    return info


# ---------------------------------------------------------------------------
# 下载：Range 分片并发 + 断点续传
# ---------------------------------------------------------------------------
def _cookie_session(user_agent: str, cookies: list[dict]) -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": user_agent, "Referer": DOUYIN_REFERER})
    for cookie in cookies or []:
        try:
            session.cookies.set(
                cookie["name"], cookie["value"],
                domain=cookie.get("domain"), path=cookie.get("path") or "/",
            )
        except Exception:
            continue
    return session


_VIDEO_CT_PREFIXES = ("video/",)
_OCTET_CT = {"application/octet-stream", "binary/octet-stream", ""}
_NON_VIDEO_CT_PREFIXES = ("audio/", "image/", "text/", "application/json", "application/xml")


def _content_type_kind(content_type: str) -> str:
    lowered = str(content_type or "").split(";")[0].strip().lower()
    if lowered in _OCTET_CT:
        return "octet"
    if lowered.startswith(_VIDEO_CT_PREFIXES):
        return "video"
    if lowered.startswith(_NON_VIDEO_CT_PREFIXES):
        return "non_video"
    return "unknown"


def _probe_download(url: str, user_agent: str, cookies: list[dict]) -> dict[str, Any]:
    """探测总大小、Range 支持与 Content-Type（HEAD 失败回退 GET bytes=0-0）。"""
    with _cookie_session(user_agent, cookies) as session:
        try:
            response = session.head(url, timeout=(10, 20), allow_redirects=True)
            total = int(response.headers.get("Content-Length") or 0)
            accept = "bytes" in str(response.headers.get("Accept-Ranges") or "").lower()
            content_type = str(response.headers.get("Content-Type") or "")
            if total > 0 or accept:
                return {"total": total, "accept_ranges": accept,
                        "content_type": content_type, "status": response.status_code}
        except requests.RequestException:
            pass
        with session.get(url, headers={"Range": "bytes=0-0"}, stream=True, timeout=(10, 25)) as response:
            total = 0
            content_range = str(response.headers.get("Content-Range") or "")
            match = re.search(r"/(\d+)$", content_range)
            if match:
                total = int(match.group(1))
            accept = response.status_code == 206 or "bytes" in str(response.headers.get("Accept-Ranges") or "").lower()
            return {"total": total, "accept_ranges": accept,
                    "content_type": str(response.headers.get("Content-Type") or ""),
                    "status": response.status_code}


def _stream_to_file(session: requests.Session, url: str, partial: Path, start_offset: int) -> int:
    """单连接下载（按 start_offset 续传），返回本次写入字节数。"""
    headers: dict[str, str] = {}
    if start_offset > 0:
        headers["Range"] = f"bytes={start_offset}-"
    with session.get(url, headers=headers, stream=True, timeout=(10, 60)) as response:
        response.raise_for_status()
        content_type = str(response.headers.get("Content-Type") or "")
        if _content_type_kind(content_type) == "non_video":
            raise ParseFailedError(f"CDN 返回非视频内容（Content-Type={content_type}）。")
        resumed = response.status_code == 206 and start_offset > 0
        mode = "ab" if resumed else "wb"
        written = 0
        with partial.open(mode) as handle:
            for chunk in response.iter_content(DOWNLOAD_CHUNK_SIZE):
                if not chunk:
                    continue
                if written == 0 and chunk.lstrip()[:1] in (b"<", b"{"):
                    raise ParseFailedError("CDN 返回的是 HTML/JSON 错误页，不是视频。")
                handle.write(chunk)
                written += len(chunk)
        return written


def _range_worker(url: str, user_agent: str, cookies: list[dict],
                  start: int, end: int, chunk_file: Path) -> int:
    expected = end - start + 1
    last_error: Exception | None = None
    for attempt in range(2):
        try:
            with _cookie_session(user_agent, cookies) as session:
                with session.get(url, headers={"Range": f"bytes={start}-{end}"},
                                 stream=True, timeout=(10, 90)) as response:
                    if response.status_code != 206:
                        raise ParseFailedError(f"分片请求返回 {response.status_code}（需要 206）。")
                    content_type = str(response.headers.get("Content-Type") or "")
                    if _content_type_kind(content_type) == "non_video":
                        raise ParseFailedError(f"分片返回非视频内容（Content-Type={content_type}）。")
                    written = 0
                    with chunk_file.open("wb") as handle:
                        for data in response.iter_content(DOWNLOAD_CHUNK_SIZE):
                            if not data:
                                continue
                            if written == 0 and data.lstrip()[:1] in (b"<", b"{"):
                                raise ParseFailedError("分片返回 HTML/JSON 错误页。")
                            handle.write(data)
                            written += len(data)
                    if written != expected:
                        raise VerifyFailedError(f"分片长度不符：{written}/{expected}。")
                    return written
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            time.sleep(1 + attempt)
    raise last_error if last_error is not None else VerifyFailedError("分片下载失败。")


def _download_stream(urls: list[str], partial: Path, user_agent: str, cookies: list[dict],
                     stats: dict[str, Any] | None = None) -> int:
    """下载到 .part：Range 分片并发（失败回退单连接），带候选 content-type 过滤。

    返回最终文件字节数；stats 记录实际连接数/分片/回退/候选 content-type 证据。
    """
    if stats is None:
        stats = {}
    stats.setdefault("candidates", [value[:120] for value in urls[:4]])
    stats.setdefault("attempts", [])
    errors: list[str] = []
    connections = DOWNLOAD_CONNECTIONS
    non_video_count = 0
    for url in urls[:4]:
        started = time.monotonic()
        try:
            probe = _probe_download(url, user_agent, cookies)
            content_type = str(probe.get("content_type") or "")
            kind = _content_type_kind(content_type)
            if kind == "non_video":
                non_video_count += 1
                errors.append(f"非视频 Content-Type={content_type}：{url[:80]}")
                stats["attempts"].append({"url": url[:120], "content_type": content_type,
                                          "skipped": "non_video", "seconds": 0})
                continue
            total = int(probe.get("total") or 0)
            accept_ranges = bool(probe.get("accept_ranges"))
            resume_offset = partial.stat().st_size if partial.exists() else 0
            if total and resume_offset >= total:
                stats.update({"chosen_url": url[:120], "accept_ranges": accept_ranges,
                              "total": total, "connections": 1, "fallback_single": False,
                              "resumed_bytes": resume_offset, "content_type": content_type})
                return resume_offset
            if total and resume_offset > total:
                resume_offset = 0
                try:
                    partial.unlink()
                except OSError:
                    pass
            attempt: dict[str, Any] = {"url": url[:120], "accept_ranges": accept_ranges,
                                       "content_type": content_type, "total": total,
                                       "resume_offset": resume_offset}
            if (accept_ranges and connections > 1 and total > DOWNLOAD_RANGE_MIN_BYTES
                    and (total - resume_offset) > DOWNLOAD_RANGE_MIN_BYTES):
                try:
                    _download_ranges(url, partial, user_agent, cookies, resume_offset, total,
                                     connections, stats)
                    final_size = partial.stat().st_size
                    if total and final_size != total:
                        raise VerifyFailedError(f"合并后大小不符：{final_size}/{total}。")
                    attempt.update({"mode": "range", "connections": connections,
                                    "seconds": round(time.monotonic() - started, 2),
                                    "final_size": final_size})
                    stats["attempts"].append(attempt)
                    stats.update({"chosen_url": url[:120], "accept_ranges": accept_ranges,
                                  "total": total, "connections": connections,
                                  "fallback_single": False, "content_type": content_type})
                    return final_size
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"分片失败：{exc}")
                    attempt["range_error"] = str(exc)[:160]
                    resume_offset = partial.stat().st_size if partial.exists() else 0
                    stats["fallback_single"] = True
            with _cookie_session(user_agent, cookies) as session:
                start = resume_offset if accept_ranges or not total else 0
                _stream_to_file(session, url, partial, start)
            final_size = partial.stat().st_size
            if total and final_size != total:
                raise VerifyFailedError(f"下载大小不符：{final_size}/{total}。")
            attempt.update({"mode": "single", "connections": 1,
                            "seconds": round(time.monotonic() - started, 2),
                            "final_size": final_size})
            stats["attempts"].append(attempt)
            stats.update({"chosen_url": url[:120], "accept_ranges": accept_ranges, "total": total,
                          "connections": 1, "fallback_single": True,
                          "content_type": content_type})
            return final_size
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{url[:80]}: {exc}")
            stats["attempts"].append({"url": url[:120], "error": str(exc)[:160],
                                      "seconds": round(time.monotonic() - started, 2)})
            continue
    attempted = stats.get("attempts") or []
    if non_video_count and non_video_count >= len(attempted):
        raise ParseFailedError("候选播放地址都是音乐/图片/非视频内容，作品可能没有可用视频。")
    raise _error_from_detail("；".join(errors[-3:]) or "下载失败")


def _download_ranges(url: str, partial: Path, user_agent: str, cookies: list[dict],
                     start_offset: int, total: int, connections: int,
                     stats: dict[str, Any] | None = None) -> None:
    """Range 分片并发下载：多连接并行取分片，按顺序追加到 .part（可中断续传）。"""
    if stats is None:
        stats = {}
    remaining = total - start_offset
    if remaining <= 0:
        return
    piece_count = max(connections, min(connections * 8, max(connections, remaining // (2 * 1024 * 1024))))
    piece_size = max(1, remaining // piece_count)
    pieces: list[tuple[int, int, int]] = []
    cursor = start_offset
    index = 0
    while cursor < total:
        end = min(total - 1, cursor + piece_size - 1)
        pieces.append((index, cursor, end))
        cursor = end + 1
        index += 1
    temp_paths = {idx: partial.parent / f"{partial.name}.piece{idx}" for idx, _s, _e in pieces}
    piece_times: dict[int, float] = {}

    def piece_worker(piece_index: int, start: int, end: int) -> int:
        piece_started = time.monotonic()
        value = _range_worker(url, user_agent, cookies, start, end, temp_paths[piece_index])
        piece_times[piece_index] = round(time.monotonic() - piece_started, 2)
        return value

    completed: dict[int, int] = {}
    next_index = 0
    written_total = 0
    errors: list[BaseException] = []
    try:
        with ThreadPoolExecutor(max_workers=connections, thread_name_prefix="douyin-range") as pool:
            futures = {pool.submit(piece_worker, idx, start, end): idx for idx, start, end in pieces}
            for future in as_completed(futures):
                piece_index = futures[future]
                try:
                    written = int(future.result())
                except Exception as exc:  # noqa: BLE001
                    errors.append(exc)
                    break
                completed[piece_index] = written
                while next_index in completed:
                    size = completed.pop(next_index)
                    temp = temp_paths[next_index]
                    with temp.open("rb") as source, partial.open("ab") as out:
                        while True:
                            data = source.read(DOWNLOAD_CHUNK_SIZE)
                            if not data:
                                break
                            out.write(data)
                    written_total += size
                    temp.unlink(missing_ok=True)
                    next_index += 1
        if errors:
            raise errors[0]
        if next_index != len(pieces):
            raise VerifyFailedError(f"分片未全部完成：{next_index}/{len(pieces)}。")
        if written_total != remaining:
            raise VerifyFailedError(f"分片总大小不符：{written_total}/{remaining}。")
        final_size = partial.stat().st_size
        if final_size != total:
            raise VerifyFailedError(f"合并后大小不符：{final_size}/{total}。")
        stats["piece_count"] = len(pieces)
        stats["connections"] = connections
        stats["piece_seconds"] = [piece_times.get(i) for i in range(len(pieces))]
        stats["piece_max_seconds"] = max((value for value in piece_times.values() if value is not None), default=None)
    finally:
        for temp in temp_paths.values():
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# 对外入口
# ---------------------------------------------------------------------------
def _cached_payload(video_id: str) -> dict[str, Any] | None:
    entry = _cache_get(video_id)
    if not entry:
        return None
    # v0.7.14：旧缓存可能保存了音乐/图片 URL（图文作品），命中前必须过滤，否则会跳过真实解析。
    urls = [url for url in (entry.get("stream_urls") or [])
            if isinstance(url, str) and _url_is_probably_video(url) is not False]
    if not urls:
        return None
    return {
        "item": {"aweme_id": video_id, "desc": str(entry.get("title") or "")},
        "urls": urls,
        "user_agent": str(entry.get("user_agent") or DESKTOP_UA),
        "cookies": entry.get("cookies") or [],
        "parse_seconds": 0.0,
        "cache_hit": True,
    }


def extract_public_stream(url: str, *, timeout: int = BROWSER_TIMEOUT_DEFAULT) -> dict[str, Any]:
    """只解析公开作品媒体直链（在线播放与下载共用；带 TTL 缓存）。"""
    resolved_url, video_id = _resolve_url(url)
    cached = _cached_payload(video_id)
    if cached:
        return {
            "ok": True,
            "stream_url": cached["urls"][0],
            "candidate_urls": cached["urls"],
            "video_id": video_id,
            "page_url": resolved_url,
            "title": cached["item"].get("desc", ""),
            "user_agent": cached["user_agent"],
            "source": "public_browser",
            "source_trace": ["parse_cache"],
            "parse_seconds": 0.0,
            "cache_hit": True,
            "attempts": 1,
        }
    item, urls, user_agent, cookies, timing = _extract_with_retry(resolved_url, video_id, timeout)
    _cache_put(video_id, urls, user_agent, cookies, str(item.get("desc") or "")[:120])
    return {
        "ok": True,
        "stream_url": urls[0],
        "candidate_urls": urls,
        "video_id": video_id,
        "page_url": resolved_url,
        "title": str(item.get("desc") or "")[:120],
        "user_agent": user_agent,
        "source": "public_browser",
        "source_trace": ["public_browser"],
        "parse_seconds": timing.get("parse_seconds", 0.0),
        "parse_attempts": timing.get("parse_attempts", 1),
        "cache_hit": False,
        "attempts": 1,
    }


def extract_public_video_duration(url: str, *, timeout: int = BROWSER_TIMEOUT_DEFAULT) -> dict[str, Any]:
    """只用公开浏览器解析取一条抖音视频的时长（秒），不下载文件。

    远端核对（tools/verify）用：裸 HTTP 拉作品页只能拿到 JS 校验壳，
    真浏览器执行 JS 后能读到 aweme_detail（video.duration，毫秒），
    不登录、不用 Cookie。图文/音乐作品返回 ok=False + NON_VIDEO_WORK；
    解析失败返回 ok=False + 错误码。复用 _extract_with_retry
    （复用解析会话 + 重试），永不抛错。
    """
    try:
        resolved_url, video_id = _resolve_url(url)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "video_id": "", "duration_seconds": 0,
                "error_code": "INVALID_URL", "error": str(exc)[:200]}
    try:
        item, _urls, _user_agent, _cookies, timing = _extract_with_retry(
            resolved_url, video_id, timeout
        )
    except NonVideoWorkError as exc:
        return {"ok": False, "video_id": video_id, "duration_seconds": 0,
                "error_code": "NON_VIDEO_WORK", "error": str(exc)[:200]}
    except DouyinDownloadError as exc:
        return {"ok": False, "video_id": video_id, "duration_seconds": 0,
                "error_code": exc.error_code, "error": str(exc)[:200]}
    except Exception as exc:  # noqa: BLE001
        code, _suggestion, _retryable = _classify_failure(str(exc))
        return {"ok": False, "video_id": video_id, "duration_seconds": 0,
                "error_code": code, "error": str(exc)[:200]}
    video = item.get("video") or {}
    try:
        raw = int(video.get("duration") or 0)
    except Exception:
        raw = 0
    # video.duration 是毫秒（与 yt-dlp 的 download_addr.duration 同单位）：
    # 毫秒值一定 > 14400（4 小时上限），秒值一定 <= 14400。
    seconds = raw // 1000 if raw > 14400 else raw
    if seconds <= 0:
        return {"ok": False, "video_id": video_id, "duration_seconds": 0,
                "error_code": "PARSE_FAILED", "error": "浏览器解析到了作品，但没读到有效时长。",
                "title": str(item.get("desc") or "")[:120],
                "parse_seconds": timing.get("parse_seconds", 0.0)}
    return {"ok": True, "video_id": video_id, "duration_seconds": seconds,
            "error_code": None, "title": str(item.get("desc") or "")[:120],
            "parse_seconds": timing.get("parse_seconds", 0.0),
            "candidate_urls": len(_urls)}


def download_public_video(
    url: str,
    output_dir: Path,
    emit: Callable[[str], None],
    *,
    timeout: int = BROWSER_TIMEOUT_DEFAULT,
) -> dict[str, Any]:
    """返回与 video_service 下载契约兼容的结果（含耗时/吞吐/候选换源/错误码）。"""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    canonical_part: Path | None = None
    video_id = ""
    timings: dict[str, Any] = {}
    started = time.monotonic()
    try:
        resolve_started = time.monotonic()
        resolved_url, video_id = _resolve_url(url)
        timings["resolve_seconds"] = round(time.monotonic() - resolve_started, 2)
        final = output_dir / f"{video_id}.mp4"
        if final.is_file() and final.stat().st_size >= 1024:
            return {
                "ok": True, "engine": "douyin-public-browser", "files": [str(final)],
                "attempts": 0, "error_code": None, "source_trace": ["existing_file"],
                "file_size": final.stat().st_size,
                "timings": {"resolve_seconds": timings["resolve_seconds"]},
                "skipped": True,
            }
        emit("抖音公开浏览器回退：正在读取作品播放信息…")
        cached = _cached_payload(video_id)
        if cached:
            item = cached["item"]
            urls = cached["urls"]
            user_agent = cached["user_agent"]
            cookies = cached["cookies"]
            timings["parse_seconds"] = 0.0
            timings["parse_cache_hit"] = 1.0
            emit("抖音公开浏览器回退：解析缓存命中（0s）")
        else:
            item, urls, user_agent, cookies, parse_timing = _extract_with_retry(
                resolved_url, video_id, timeout, emit
            )
            timings.update(parse_timing)
            _cache_put(video_id, urls, user_agent, cookies, str(item.get("desc") or "")[:120])
        if not urls:
            raise ParseFailedError("作品没有可用的视频地址。")
        emit(f"抖音公开浏览器回退：解析完成（{timings.get('parse_seconds', 0)}s），候选 {len(urls)} 个")

        canonical_part = output_dir / f"{video_id}.mp4.part"
        emit("抖音公开浏览器回退：开始下载（Range 4 并发 + 候选 content-type 过滤 + 断点续传）…")
        download_started = time.monotonic()
        attempts: list[dict[str, Any]] = []
        best: dict[str, Any] | None = None
        last_error: Exception | None = None
        for index, candidate in enumerate(urls[:4]):
            part = canonical_part if index == 0 else output_dir / f"{video_id}.mp4.part.alt{index}"
            stats: dict[str, Any] = {}
            candidate_started = time.monotonic()
            try:
                size = _download_stream([candidate], part, user_agent, cookies, stats)
                info = _validate_video(part)
            except DouyinDownloadError as exc:
                last_error = exc
                try:
                    part.unlink(missing_ok=True)
                except OSError:
                    pass
                attempts.append({"url": candidate[:120], "ok": False,
                                 "error_code": exc.error_code, "error": str(exc)[:200],
                                 "seconds": round(time.monotonic() - candidate_started, 2),
                                 "download_stats": stats})
                emit(f"抖音公开浏览器回退：候选 {index + 1} 失败（{exc.error_code}）{str(exc)[:80]}，尝试下一个候选…")
                continue
            seconds = round(time.monotonic() - candidate_started, 2)
            throughput = round(size / seconds / 1024 / 1024, 2) if seconds else 0.0
            attempt = {
                "url": candidate[:120], "ok": True, "seconds": seconds,
                "file_size": size, "throughput_mb_s": throughput,
                "download_stats": stats, "media": info,
            }
            attempts.append(attempt)
            emit(f"抖音公开浏览器回退：候选 {index + 1} 下载完成 {size / 1024 / 1024:.1f} MB，"
                 f"{throughput} MB/s，连接={stats.get('connections')}，分片={stats.get('piece_count')}，"
                 f"回退单连接={stats.get('fallback_single')}")
            if best is None or throughput > float(best.get("throughput_mb_s") or 0):
                if best is not None:
                    try:
                        Path(best["part"]).unlink(missing_ok=True)
                    except OSError:
                        pass
                best = {**attempt, "part": str(part)}
            if throughput >= 5.0:
                break
            if index + 1 < len(urls[:4]):
                emit(f"抖音公开浏览器回退：该候选吞吐 {throughput} MB/s < 5MB/s，尝试下一个候选…")
        timings["download_seconds"] = round(time.monotonic() - download_started, 2)
        if best is None:
            # 全部候选都失败：如果候选地址的签名已过期，缓存里的就是脏地址，
            # 直接清掉该条缓存，下次重试会重新解析而不是继续用过期地址硬下。
            if any(_is_play_url_expired(candidate) for candidate in urls):
                _cache_drop(video_id)
                emit("抖音公开浏览器回退：候选地址签名已过期，已清除解析缓存，下次重试会重新解析。")
            raise last_error if last_error is not None else ParseFailedError("所有候选地址均无法下载有效视频。")
        best_part = Path(best["part"])
        size = int(best["file_size"])
        timings["download_seconds"] = round(float(best["seconds"]), 2)
        timings["throughput_mb_s"] = float(best["throughput_mb_s"])
        timings["download_attempts"] = attempts
        timings["download_stats"] = best.get("download_stats") or {}
        if best_part != canonical_part:
            canonical_part = output_dir / f"{video_id}.mp4.part"
            best_part.replace(canonical_part)
        emit(f"抖音公开浏览器回退：已下载 {size / 1024 / 1024:.1f} MB（{timings['throughput_mb_s']} MB/s），正在校验…")
        validate_started = time.monotonic()
        info = _validate_video(canonical_part)
        timings["validate_seconds"] = round(time.monotonic() - validate_started, 2)
        final = output_dir / f"{video_id}.mp4"
        if final.exists():
            raise VerifyFailedError("目标文件已被其他进程创建，未覆盖。")
        canonical_part.replace(final)
        # 胜出者已落盘为最终 .mp4：其余候选的 .part.alt* 残留不再有用，立即清理，
        # 否则每次多候选切换都会留下一堆分片（现场 16 个目录、33 个文件）。
        cleaned_alt_parts = _cleanup_candidate_parts(output_dir, video_id)
        timings["total_seconds"] = round(time.monotonic() - started, 2)
        emit(f"抖音公开浏览器回退：校验通过（{timings['validate_seconds']}s）")
        return {
            "ok": True,
            "engine": "douyin-public-browser",
            "title": str(item.get("desc") or "")[:80],
            "files": [str(final)],
            "attempts": len(attempts),
            "resolved_url": resolved_url,
            "error_code": None,
            "source_trace": ["public_browser", *(["candidate_switched"] if len(attempts) > 1 else [])],
            "file_size": size,
            "media": info,
            "timings": timings,
            "cleaned_alt_parts": cleaned_alt_parts,
        }
    except DouyinDownloadError as exc:
        if canonical_part is not None and exc.error_code in {"VERIFY_FAILED"}:
            try:
                canonical_part.unlink(missing_ok=True)
            except OSError:
                pass
        # 失败时也清掉多候选残留分片（.part.alt*），只保留规范 .part 供下次断点续传。
        cleaned_alt_parts = _cleanup_candidate_parts(output_dir, video_id)
        timings["total_seconds"] = round(time.monotonic() - started, 2)
        emit(f"抖音公开浏览器回退：失败（{exc.error_code}）{exc}")
        return {
            "ok": False,
            "engine": "douyin-public-browser",
            "failure_reason": "public_browser_download_failed",
            "error_code": exc.error_code,
            "retryable": exc.retryable,
            "error": str(exc),
            "detail": str(getattr(exc, "detail", exc))[:600],
            "suggestion": exc.suggestion,
            "files": [],
            "source_trace": ["public_browser"],
            "timings": timings,
            "partial_kept": bool(canonical_part is not None and canonical_part.exists()),
            "cleaned_alt_parts": cleaned_alt_parts,
        }
    except Exception as exc:  # noqa: BLE001
        cleaned_alt_parts = _cleanup_candidate_parts(output_dir, video_id)
        timings["total_seconds"] = round(time.monotonic() - started, 2)
        code, suggestion, retryable = _classify_failure(str(exc))
        emit(f"抖音公开浏览器回退：失败（{code}）{exc}")
        return {
            "ok": False,
            "engine": "douyin-public-browser",
            "failure_reason": "public_browser_download_failed",
            "error_code": code,
            "retryable": retryable,
            "error": "抖音公开浏览器下载失败。",
            "detail": str(exc)[:600],
            "suggestion": suggestion,
            "files": [],
            "source_trace": ["public_browser"],
            "timings": timings,
            "partial_kept": bool(canonical_part is not None and canonical_part.exists()),
            "cleaned_alt_parts": cleaned_alt_parts,
        }
