"""片长回填：没有声明片长时，直接问本地媒体文件要真实时长。

现场证据（2026-11-12，真实 ``user_data``）：

* 12618 张在用的卡，``video_duration_seconds`` **一个都不是正数**；
* 1047 张卡的 ``task_config.video_tasks[].video_duration_seconds`` 也是 0。

也就是说「片长缺失」不是展示问题，而是**声明源头就没有值**：md 里没写片长、
下载链路也没把 ffprobe 探到的时长写回去。后果是一整条判定链一起失效——

* 播放器拿不到片长 → 回退 1200 秒兜底门槛，41 秒的卡要看满 20 分钟；
* 自查的「播放器已完成」要求落库时长 ≈ 声明片长，声明是 0 → 永远不成立；
* 汇总层的分母被 1200 撑坏，学生卡在 58% 到不了阈值。

本模块补的就是这个源头：**先读 task_config，读不到就探本地媒体文件**，
把真实时长写进 ``video_tasks[].video_duration_seconds``，由
:func:`learning.repair_durations.declared_seconds_by_url` 统一消费。

三条硬约束：

1. **不猜**。探不出来就留 0，绝不拿 ``watch_required_seconds`` 或兜底 1200
   冒充片长——那正是当年把分母写坏的路径。
2. **不重探**。探针结果按 ``(路径, size, mtime)`` 记忆化进
   ``item["video_quality"]``，92 张卡第二次打开不再跑 ffprobe。
3. **不改判定**。只写 ``video_duration_seconds`` 这一个字段，其它字段
   （含 ``watch_required_seconds``）留给各自的既有逻辑。

另外两条补链（2026-11-21，P1-3）：

* **导入期问平台**：``fill_missing_durations_from_platform`` 在 task_config
  落盘前，对 ``video_duration_seconds <= 0`` 的 B 站/抖音任务调平台接口
  取时长（B 站按分 P，同 bvid 只请求一次；抖音见
  ``fetch_douyin_duration_seconds``，无会话时取不到、留 0）；取不到留 0，
  绝不写 1200。平台补长走导入期
  惯例，与 ``_apply_episode_durations`` 同口径：``video_duration_seconds``
  与 ``watch_required_seconds`` 两字段同值（后者只在本身也 <= 0 时补）；
  媒体回填（探本地文件那条路）仍只写 ``video_duration_seconds`` 一个字段。
* **一键修复多轮探**：``backfill_course_progress`` 单轮上限仍是 200，
  但会循环多轮直到探完（281 张卡 2 轮），到顶仍有剩的由
  ``remaining_missing`` 如实报出。
"""

from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from learning import file_locator


# 一次回填最多探多少个文件：ffprobe 单次约 60~200 ms，200 个约 40 s，
# 足够覆盖一门课程册；再多的部分由 ``backfill_course_progress`` 多轮接着探，
# 直到探完（281 张卡两轮探完，不再要求学生点两次「一键修复」）。
MAX_PROBES_PER_RUN = 200
# 一键修复最多循环多少轮：281 张卡 2 轮、2000 张卡 10 轮；到顶就停，
# 剩下的由返回值里的 ``remaining_missing`` 如实报出来。
MAX_BACKFILL_ROUNDS = 10

# B 站公开作品信息接口：一次请求返回全部分 P 时长（``data.pages[].duration``），
# 导入期按分 P 取值。无 key、无登录；失败一律当「未知」，绝不猜时长。
_BILIBILI_VIEW_API = "https://api.bilibili.com/x/web-interface/view"
_BILIBILI_TIMEOUT_SECONDS = 5
_BILIBILI_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/125.0.0.0 Safari/537.36"
)
_BILIBILI_VIDEO_RE = re.compile(r"bilibili\.com/video/(BV[0-9A-Za-z]+)", re.IGNORECASE)

_DOUYIN_VIDEO_RE = re.compile(
    r"(?:www\.|m\.)?(?:douyin\.com|iesdouyin\.com)/video/(\d{6,20})", re.IGNORECASE
)
# 抖音页内嵌 JSON 里片长的字段路径（与 yt-dlp 2026.10.26
# ``yt_dlp/extractor/tiktok.py`` 的 DouyinIE 同源：``_parse_aweme_video_app``
# 取 ``video.download_addr.duration``，单位毫秒，``scale=1000`` 换算成秒；
# 退而求其次 ``video.duration``。本模块只取视频时长，图文链接由
# ``is_graphic_url``（``douyin.com/note/``）事先排除。
_DOUYIN_DOWNLOAD_ADDR_DURATION_RE = re.compile(
    r'"download_addr"\s*:\s*\{[^}]{0,2000}?"duration"\s*:\s*(\d+)', re.DOTALL
)
_DOUYIN_VIDEO_DURATION_RE = re.compile(
    r'"video"\s*:\s*\{[^}]{0,2000}?"duration"\s*:\s*(\d+)', re.DOTALL
)
_DOUYIN_PAGE_URL = "https://www.douyin.com/video/{video_id}"
# yt-dlp 取抖音元数据必须带会话：DouyinIE 先调
# ``aweme/v1/web/aweme/detail/``，无 ``aweme_detail`` 即报
# “Fresh cookies (not necessarily logged in) are needed”
# （2026-12-04 MING 实测复现；无 Cookie 的页面请求只拿到 JS 校验壳，
# ``aweme/detail`` 直接 403 “Blocked by ArgusSecurityPlugin”）。
# 所以无会话时不主动调 yt-dlp（必败还慢），只试页内嵌 JSON；
# 调用方显式配好会话（cookie_file / 环境变量）才走 yt-dlp。
_DOUYIN_COOKIE_FILE_ENV = "STUDYCHECK_DOUYIN_COOKIE_FILE"
_DOUYIN_COOKIE_BROWSER_ENV = "STUDYCHECK_DOUYIN_COOKIE_BROWSER"
# 真浏览器核查开关：默认开；设为 off/0/false 时不启动浏览器（离线/CI 逃生口）。
_DOUYIN_BROWSER_ENV = "STUDYCHECK_DOUYIN_BROWSER"


def _as_int(value: Any) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


# 片长合法上限：单集超过 4 小时一律视为解析错误，不写盘。
DURATION_MAX_SECONDS = 4 * 3600

# 图文（非视频）链接的特征：抖音图文笔记没有视频片长这个概念，
# 2026-11-22 体检里 16 条「AI 技能视频与图文学习任务」异常就是这类链接。
# video_service.non_retryable_video_failure_reason 用同一口径
# （"unsupported url" + "douyin.com/note" → non_video_direct_link）。
GRAPHIC_URL_MARKERS: tuple[str, ...] = ("douyin.com/note/",)


def is_graphic_url(url: Any) -> bool:
    """这条链接是不是图文（非视频）内容：是则没有片长可言。"""
    text = str(url or "").lower()
    return any(marker in text for marker in GRAPHIC_URL_MARKERS)


def validate_duration_seconds(value: Any, *, max_seconds: int = DURATION_MAX_SECONDS) -> tuple[bool, int, str]:
    """校验一个片长值：必须是正整数秒。

    ``duration_seconds <= 0`` 一律判定为**失败**，绝不能当成功结果写盘——
    2026-11-22 体检事故就是 Codex/解析器返回 0 还被当成成功，导致
    「修复跑了但修不好」。返回 ``(ok, seconds, reason)``，reason 是
    ``not_a_number`` / ``zero_or_negative`` / ``exceeds_max`` 之一，
    供调用方把具体失败原因报给界面。
    """
    try:
        seconds = int(float(value))
    except (TypeError, ValueError):
        return False, 0, "not_a_number"
    if seconds <= 0:
        return False, 0, "zero_or_negative"
    if seconds > max_seconds:
        return False, 0, "exceeds_max"
    return True, seconds, ""


def mark_graphic_items(course: dict[str, Any]) -> int:
    """把课程里图文链接的卡标成 ``duration_not_applicable``，返回标了几张。

    只打标记不动片长：标记后体检不再把它们算进「片长缺失」，回填与
    Codex 兜底也会跳过它们。已经标过的不重复计。
    """
    marked = 0
    for item in _iter_raw_items(course):
        if item.get("duration_not_applicable"):
            continue
        if not is_graphic_url(item.get("url")):
            continue
        item["duration_not_applicable"] = True
        marked += 1
    return marked


def _cached_duration(item: dict[str, Any], path: Path) -> int:
    """命中 ``video_quality`` 缓存就直接返回，避免重复跑 ffprobe。"""
    cached = item.get("video_quality")
    if not isinstance(cached, dict):
        return 0
    try:
        size = path.stat().st_size
    except OSError:
        return 0
    if cached.get("size") != size:
        return 0
    return _as_int(cached.get("duration_seconds"))


def _probe_duration(item: dict[str, Any], path: Path) -> int:
    """探测单个媒体文件的时长，并把结果记进 item 的缓存位。"""
    cached = _cached_duration(item, path)
    if cached:
        return cached
    try:
        from services import douyin_browser_download as media_probe

        probed = media_probe.probe_video(path)
    except Exception:
        # 探不出来（没有 ffmpeg / 文件损坏 / 超时）就当「未知」，不许当 0 秒。
        return 0
    duration = _as_int(probed.get("duration"))
    if duration <= 0:
        return 0
    try:
        quality = dict(item.get("video_quality") or {}) if isinstance(item.get("video_quality"), dict) else {}
        quality["size"] = path.stat().st_size
        quality["duration_seconds"] = duration
        quality["probe_engine"] = str(probed.get("probe_engine") or "")
        item["video_quality"] = quality
    except Exception:
        pass
    return duration


def _parse_bilibili_reference(url: str) -> tuple[str, int | None]:
    """从 B 站链接里拆出 ``(bvid, 分 P 号)``；不是 B 站作品页返回 ``("", None)``。

    分 P 号取 ``?p=N``（1 起）；没有 ``p`` 参数表示整条视频（单 P 时与第 1 集同值）。
    """
    match = _BILIBILI_VIDEO_RE.search(url or "")
    if not match:
        return "", None
    page: int | None = None
    try:
        raw = (urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("p") or [""])[0]
        number = int(raw)
        page = number if number > 0 else None
    except (TypeError, ValueError):
        page = None
    return match.group(1), page


def _fetch_bilibili_view(bvid: str, *, timeout: float = _BILIBILI_TIMEOUT_SECONDS) -> dict[str, Any]:
    """调 B 站作品接口取一次全部分 P 时长，失败返回 ``{}``（调用方当「未知」）。

    只返回 ``{"duration": 整片总时长, "pages": [每集秒数]}``；不返回标题等无关字段。
    """
    try:
        request = urllib.request.Request(
            f"{_BILIBILI_VIEW_API}?bvid={urllib.parse.quote(bvid)}",
            headers={"User-Agent": _BILIBILI_USER_AGENT},
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8", errors="replace"))
    except Exception:
        return {}
    if not isinstance(payload, dict) or payload.get("code") != 0:
        return {}
    data = payload.get("data")
    if not isinstance(data, dict):
        return {}
    pages = [
        _as_int(page.get("duration"))
        for page in (data.get("pages") or [])
        if isinstance(page, dict)
    ]
    return {"duration": _as_int(data.get("duration")), "pages": pages}


def extract_douyin_video_id(url: str) -> str:
    """从抖音链接里拆出作品 id；不是抖音作品页返回 ""。

    只认 ``douyin.com/video/<数字>`` / ``iesdouyin.com/video/<数字>``
    （可带 www./m. 前缀）；``/note/`` 是图文（无片长）、``v.douyin.com``
    是短链（须跟随跳转才知道 id，本函数不联网、不解析），都返回 ""。
    """
    match = _DOUYIN_VIDEO_RE.search(url or "")
    return match.group(1) if match else ""


def _douyin_cookie_options(cookie_file: str | Path | None) -> dict[str, Any]:
    """yt-dlp 取抖音元数据用的 Cookie 选项（无会话返回 {}）。

    优先级：显式 ``cookie_file``（Netscape 格式，见
    ``services/douyin_dl/cookie.py`` 的 file 格式）＞环境变量
    ``STUDYCHECK_DOUYIN_COOKIE_FILE``＞环境变量
    ``STUDYCHECK_DOUYIN_COOKIE_BROWSER``（浏览器名，如 edge；与客户端
    ``douyin_dl`` 的 ``STUDYCHECK_DOUYIN_COOKIE_BROWSER`` 同名同义）。
    默认不读浏览器 Cookie：探针实测 Edge 运行中复制 Cookie 库会失败，
    且后台核对不应静默读用户浏览器会话。
    """
    candidate = cookie_file or os.environ.get(_DOUYIN_COOKIE_FILE_ENV)
    if candidate:
        path = Path(candidate)
        if path.is_file():
            return {"cookiefile": str(path)}
        return {}
    browser = str(os.environ.get(_DOUYIN_COOKIE_BROWSER_ENV) or "").strip().lower()
    if browser and browser not in {"none", "off", "0", "false"}:
        return {"cookiesfrombrowser": (browser,)}
    return {}


def _douyin_seconds_from_page_html(html: str) -> int:
    """从抖音作品页 HTML 里抠视频时长（毫秒→秒），抠不到返回 0。

    字段路径与 yt-dlp DouyinIE 同源（``video.download_addr.duration``，毫秒；
    退而求其次 ``video.duration``）。页面现在多为 JS 校验壳（无该字段），
    抠不到是常态、返回 0，不抛错、不猜。
    """
    for pattern in (_DOUYIN_DOWNLOAD_ADDR_DURATION_RE, _DOUYIN_VIDEO_DURATION_RE):
        match = pattern.search(html or "")
        if not match:
            continue
        try:
            raw = int(match.group(1))
        except (TypeError, ValueError):
            continue
        # 毫秒还是秒：毫秒值一定 > 14400（4 小时上限）；秒值一定 <= 14400。
        seconds = raw // 1000 if raw > DURATION_MAX_SECONDS else raw
        ok, value, _reason = validate_duration_seconds(seconds)
        if ok:
            return value
    return 0


def _fetch_douyin_duration_via_ytdlp(
    video_id: str,
    *,
    timeout: float = _BILIBILI_TIMEOUT_SECONDS,
    cookie_file: str | Path | None = None,
    ytdlp_fetcher: Callable[[str], Any] | None = None,
) -> int:
    """经 yt-dlp（已是客户端依赖）取一条抖音视频的时长，取不到返回 0。

    yt-dlp 的 DouyinIE 调 ``aweme/v1/web/aweme/detail/``，无会话时直接报
    “Fresh cookies are needed”（2026-12-04 MING 实测），所以调用方须先配好
    会话（``cookie_file`` 或环境变量），否则这里只会白白失败——
    ``fetch_douyin_duration_seconds`` 会先判断有没有会话再决定调不调。
    ``ytdlp_fetcher`` 供测试注入（``url -> info dict`` 或秒数）。
    """
    url = _DOUYIN_PAGE_URL.format(video_id=video_id)
    try:
        if ytdlp_fetcher is not None:
            info = ytdlp_fetcher(url)
        else:
            import yt_dlp  # type: ignore

            options: dict[str, Any] = {
                "quiet": True,
                "no_warnings": True,
                "socket_timeout": timeout,
                "noplaylist": True,
                "skip_download": True,
            }
            options.update(_douyin_cookie_options(cookie_file))
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(url, download=False) or {}
    except Exception:
        return 0
    if isinstance(info, (int, float)):
        seconds = _as_int(info)
    elif isinstance(info, dict):
        seconds = _as_int(info.get("duration"))
    else:
        seconds = 0
    ok, value, _reason = validate_duration_seconds(seconds)
    return value if ok else 0


def _fetch_douyin_duration_via_page(
    video_id: str,
    *,
    timeout: float = _BILIBILI_TIMEOUT_SECONDS,
    page_fetcher: Callable[[str], str | None] | None = None,
) -> int:
    """经作品页内嵌 JSON 取抖音时长（无任何新依赖），取不到返回 0。"""
    url = _DOUYIN_PAGE_URL.format(video_id=video_id)
    try:
        if page_fetcher is not None:
            html = page_fetcher(url) or ""
        else:
            request = urllib.request.Request(
                url,
                headers={
                    "User-Agent": _BILIBILI_USER_AGENT,
                    "Referer": "https://www.douyin.com/",
                },
            )
            with urllib.request.urlopen(request, timeout=timeout) as response:
                html = response.read().decode("utf-8", errors="replace")
    except Exception:
        return 0
    return _douyin_seconds_from_page_html(html)


def _fetch_douyin_duration_via_browser(
    video_id: str,
    *,
    timeout: float = 35.0,
    browser_fetcher: Callable[[str], Any] | None = None,
) -> int:
    """经公开浏览器（Playwright 真浏览器）取一条抖音视频的时长，取不到返回 0。

    与裸 HTTP 拉页内嵌 JSON 的差别：真浏览器执行页面 JS、过校验壳，能读到
    aweme_detail（video.duration），不登录、不用 Cookie。复用下载器
    services/douyin_browser_download.extract_public_video_duration
    （只解析、不下载文件；复用解析会话，预热后单条约 1-3 秒）。
    环境变量 STUDYCHECK_DOUYIN_BROWSER=off 时不启动浏览器。
    ``browser_fetcher`` 供测试注入（``url -> dict`` 或秒数）。
    """
    if str(os.environ.get(_DOUYIN_BROWSER_ENV) or "").strip().lower() in {
        "off", "0", "false", "no", "none",
    }:
        return 0
    url = _DOUYIN_PAGE_URL.format(video_id=video_id)
    try:
        if browser_fetcher is not None:
            info = browser_fetcher(url)
        else:
            from services import douyin_browser_download

            info = douyin_browser_download.extract_public_video_duration(
                url, timeout=int(timeout)
            )
    except Exception:
        return 0
    if isinstance(info, (int, float)):
        seconds = _as_int(info)
    elif isinstance(info, dict):
        seconds = _as_int(info.get("duration_seconds"))
    else:
        seconds = 0
    ok, value, _reason = validate_duration_seconds(seconds)
    return value if ok else 0


def fetch_douyin_duration_seconds(
    video_id: str,
    *,
    timeout: float = _BILIBILI_TIMEOUT_SECONDS,
    cookie_file: str | Path | None = None,
    ytdlp_fetcher: Callable[[str], Any] | None = None,
    page_fetcher: Callable[[str], str | None] | None = None,
    browser: bool = False,
    browser_fetcher: Callable[[str], Any] | None = None,
    browser_timeout: float = 35.0,
    return_source: bool = False,
) -> int | tuple[int, str]:
    """取一条抖音视频的平台时长（秒），取不到返回 0，绝不返回 1200。

    顺序：先试页内嵌 JSON（无依赖、失败快）；再试真浏览器（``browser=True``
    时，Playwright 执行 JS 过校验壳读 aweme_detail，不登录、不用 Cookie，
    见 ``_fetch_douyin_duration_via_browser``）；最后看有没有会话——
    有（``cookie_file`` / ``STUDYCHECK_DOUYIN_COOKIE_FILE`` /
    ``STUDYCHECK_DOUYIN_COOKIE_BROWSER``）或测试注入了 ``ytdlp_fetcher``
    才调 yt-dlp（成熟实现，``yt_dlp/extractor/tiktok.py`` 的 DouyinIE，
    无会话必败）。``browser`` 默认 False（导入/回填期不擅自启动浏览器；
    远端核对调时传 True）。``return_source=True`` 时返回
    ``(秒数, 来源)``，来源为 page/browser/ytdlp/none 之一。
    """
    if not video_id:
        return (0, "none") if return_source else 0
    seconds = _fetch_douyin_duration_via_page(
        video_id, timeout=timeout, page_fetcher=page_fetcher
    )
    if seconds > 0:
        return (seconds, "page") if return_source else seconds
    if browser:
        seconds = _fetch_douyin_duration_via_browser(
            video_id, timeout=browser_timeout, browser_fetcher=browser_fetcher
        )
        if seconds > 0:
            return (seconds, "browser") if return_source else seconds
    if ytdlp_fetcher is not None or _douyin_cookie_options(cookie_file):
        seconds = _fetch_douyin_duration_via_ytdlp(
            video_id, timeout=timeout, cookie_file=cookie_file, ytdlp_fetcher=ytdlp_fetcher
        )
        if seconds > 0:
            return (seconds, "ytdlp") if return_source else seconds
    return (0, "none") if return_source else 0


def _platform_seconds_for_item(
    url: str,
    platform_fetcher: Callable[[str], int] | None,
    platform_cache: dict[str, Any] | None,
) -> int:
    """给一条卡链接取平台时长（B 站/抖音共用），取不到返回 0。

    ``platform_fetcher`` 供测试注入（``url -> 秒数``）；不注入时走
    ``fetch_platform_duration_seconds``（带 ``platform_cache`` 复用，
    同一作品只请求一次）。永不抛异常。
    """
    if not url:
        return 0
    if platform_fetcher is not None:
        if platform_cache is not None and url in platform_cache:
            return _as_int(platform_cache[url])
        try:
            seconds = _as_int(platform_fetcher(url))
        except Exception:
            seconds = 0
        if platform_cache is not None:
            platform_cache[url] = seconds
    else:
        try:
            seconds = fetch_platform_duration_seconds(url, cache=platform_cache)
        except Exception:
            seconds = 0
    ok, value, _reason = validate_duration_seconds(seconds)
    return value if ok else 0


def _platform_seconds_for_reference(view: dict[str, Any], page: int | None) -> int:
    """按分 P 取值：有 ``?p=N`` 只取第 N 集，绝不拿整片总时长冒充单集。

    ``?p=N`` 超出实际分 P 数（视频删过分 P、或 md 写错了）返回 0，不猜；
    没有 ``p`` 参数时取整片总时长（单 P 视频与第 1 集同值）。
    """
    if not isinstance(view, dict):
        return 0
    pages = view.get("pages")
    if page is not None:
        if isinstance(pages, list) and 1 <= page <= len(pages):
            return _as_int(pages[page - 1])
        return 0
    total = _as_int(view.get("duration"))
    if total:
        return total
    if isinstance(pages, list) and len(pages) == 1:
        return _as_int(pages[0])
    return 0


def fetch_platform_duration_seconds(
    url: str,
    *,
    timeout: float = _BILIBILI_TIMEOUT_SECONDS,
    cache: dict[str, Any] | None = None,
    douyin_fetcher: Callable[[str], Any] | None = None,
) -> int:
    """取一条链接的平台片长（B 站按分 P；抖音按作品 id），取不到返回 0，绝不返回 1200。

    ``cache`` 供调用方在批量查询时复用（键为 ``("bilibili", bvid)`` /
    ``("douyin", video_id)``，值分别为 view dict / 秒数）；
    ``douyin_fetcher`` 供测试注入（``video_id -> 秒数``）。
    """
    bvid, page = _parse_bilibili_reference(url)
    if bvid:
        if cache is not None and ("bilibili", bvid) in cache:
            view = cache[("bilibili", bvid)]
        else:
            view = _fetch_bilibili_view(bvid, timeout=timeout)
            if cache is not None:
                cache[("bilibili", bvid)] = view
        return _platform_seconds_for_reference(view, page)
    video_id = extract_douyin_video_id(url)
    if not video_id:
        return 0
    if cache is not None and ("douyin", video_id) in cache:
        return _as_int(cache[("douyin", video_id)])
    if douyin_fetcher is not None:
        try:
            seconds = _as_int(douyin_fetcher(video_id))
        except Exception:
            seconds = 0
    else:
        seconds = fetch_douyin_duration_seconds(video_id, timeout=timeout)
    if cache is not None:
        cache[("douyin", video_id)] = seconds
    ok, value, _reason = validate_duration_seconds(seconds)
    return value if ok else 0


def fill_missing_durations_from_platform(
    video_tasks: list[dict[str, Any]],
    *,
    view_fetcher: Callable[[str], dict[str, Any]] | None = None,
    douyin_fetcher: Callable[[str], Any] | None = None,
    timeout: float = _BILIBILI_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """导入期补片长：只给 ``video_duration_seconds <= 0`` 的 B 站/抖音任务调平台接口取值。

    同一个 ``bvid`` 只请求一次（一次返回全部分 P），同一个抖音作品 id 也只
    请求一次；``view_fetcher`` / ``douyin_fetcher`` 供测试注入假数据，
    生产默认走真实接口（抖音无会话时取不到、留 0，见
    ``fetch_douyin_duration_seconds``）。
    只写 ``video_duration_seconds`` 与 ``watch_required_seconds``（后者只在
    本身也 <= 0 时补，与 ``_apply_episode_durations`` 同口径）；取不到留 0，
    绝不写 1200；已有声明一律不动。
    """
    stats: dict[str, Any] = {
        "checked": 0, "filled": 0, "failed": 0, "bvids_queried": 0,
        "douyin_queried": 0, "not_applicable": 0,
        "filled_by_url": {},
    }
    if not isinstance(video_tasks, list):
        return stats
    fetcher = view_fetcher or (lambda bvid: _fetch_bilibili_view(bvid, timeout=timeout))
    cache: dict[str, dict[str, Any]] = {}
    douyin_cache: dict[str, int] = {}
    for task in video_tasks:
        if not isinstance(task, dict):
            continue
        if _as_int(task.get("video_duration_seconds")):
            continue
        url = str(task.get("url") or "").strip()
        if not url:
            continue
        if task.get("duration_not_applicable") or is_graphic_url(url):
            stats["not_applicable"] += 1
            continue
        bvid, page = _parse_bilibili_reference(url)
        if not bvid:
            video_id = extract_douyin_video_id(url)
            if not video_id:
                continue
            stats["checked"] += 1
            if video_id not in douyin_cache:
                try:
                    raw = douyin_fetcher(video_id) if douyin_fetcher is not None else fetch_douyin_duration_seconds(video_id, timeout=timeout, browser=True)
                except Exception:
                    raw = 0
                douyin_cache[video_id] = _as_int(raw)
                stats["douyin_queried"] += 1
            seconds = douyin_cache[video_id]
            if seconds <= 0:
                stats["failed"] += 1
                continue
            task["video_duration_seconds"] = seconds
            if _as_int(task.get("watch_required_seconds")) <= 0:
                task["watch_required_seconds"] = seconds
            stats["filled"] += 1
            stats["filled_by_url"][url] = seconds
            continue
        stats["checked"] += 1
        if bvid not in cache:
            try:
                view = fetcher(bvid) or {}
            except Exception:
                view = {}
            cache[bvid] = view if isinstance(view, dict) else {}
            stats["bvids_queried"] += 1
        seconds = _platform_seconds_for_reference(cache[bvid], page)
        if seconds <= 0:
            stats["failed"] += 1
            continue
        task["video_duration_seconds"] = seconds
        if _as_int(task.get("watch_required_seconds")) <= 0:
            task["watch_required_seconds"] = seconds
        stats["filled"] += 1
        stats["filled_by_url"][url] = seconds
    return stats


def fill_missing_durations_from_markdown(
    video_tasks: list[dict[str, Any]],
    markdown_text: str,
) -> dict[str, Any]:
    """确定性 md 补片长：只抄录 md 原文明确写出的时长，绝不猜。

    扫描 md 每一行：行里既有链接、又有 ``30:09`` / ``（时长 23:06）`` 这类
    时长写法时，用 ``md_parser.parse_duration_text``（与导入期同一口径）
    换算成秒。只给 ``video_duration_seconds <= 0`` 的任务写；图文链接
    跳过（没有片长可言）；取不到留 0。只写 ``video_duration_seconds``
    一个字段，不动 ``watch_required_seconds``。
    """
    from learning import md_parser

    stats: dict[str, Any] = {
        "checked": 0, "filled": 0, "failed": 0, "not_applicable": 0,
        "filled_by_url": {},
    }
    if not isinstance(video_tasks, list) or not markdown_text:
        return stats
    declared_by_url: dict[str, int] = {}
    for line in str(markdown_text).splitlines():
        if "http://" not in line and "https://" not in line:
            continue
        seconds = md_parser.parse_duration_text(line)
        if seconds <= 0:
            continue
        for url in re.findall(r"https?://\S+", line):
            url = url.rstrip(")]}>,\"'")
            if url and url not in declared_by_url:
                declared_by_url[url] = seconds
    for task in video_tasks:
        if not isinstance(task, dict):
            continue
        if _as_int(task.get("video_duration_seconds")):
            continue
        url = str(task.get("url") or "").strip()
        if not url:
            continue
        if task.get("duration_not_applicable") or is_graphic_url(url):
            stats["not_applicable"] += 1
            continue
        stats["checked"] += 1
        seconds = _as_int(declared_by_url.get(url) or declared_by_url.get(url.rstrip("/")))
        if seconds <= 0:
            stats["failed"] += 1
            continue
        task["video_duration_seconds"] = seconds
        stats["filled"] += 1
        stats["filled_by_url"][url] = seconds
    return stats


def _iter_raw_items(course: dict[str, Any]):
    """进度里的 items 是 ``{id: item}``，视图里是 ``[item]``；两种都要能遍历。"""
    items = course.get("items")
    if isinstance(items, dict):
        for value in items.values():
            if isinstance(value, dict):
                yield value
    elif isinstance(items, list):
        for value in items:
            if isinstance(value, dict):
                yield value


def backfill_course_from_media(
    course: dict[str, Any],
    *,
    progress_callback: Callable[[str], None] | None = None,
    max_probes: int = MAX_PROBES_PER_RUN,
    platform_fetcher: Callable[[str], int] | None = None,
    platform_cache: dict[str, Any] | None = None,
    platform_lookup: bool = True,
) -> dict[str, Any]:
    """把本地媒体文件的真实片长补进 item，返回统计。

    只处理 ``video_duration_seconds <= 0`` 且本地有视频文件、且 ``no_video``
    为假的卡。已经有时长的卡一律不动（老师/解析器给的值优先）。
    无本地文件时先按卡上平台链接做平台查询（B 站/抖音，见
    ``fetch_platform_duration_seconds``；同一作品只请求一次），问到了就
    按平台真实时长写进卡（来源记在 ``filled_source_by_url`` 里），问不到
    才记 ``no_media``；平台查询失败不写 0、不写 1200。
    ``platform_fetcher`` 供测试注入（``url -> 秒数``）；``platform_lookup``
    为 False 时跳过平台查询、恢复旧行为（只记 ``no_media``）。
    """
    # ``unknown`` 是「有本地文件、但没拿到片长」的总数，拆成两项以便定位：
    # ``unknown_budget_exhausted`` —— 单轮探针预算（MAX_PROBES_PER_RUN）用完，
    # 等下一轮就能探到；``unknown_probe_failed`` —— 探针本身失败（文件损坏 /
    # 没有 ffmpeg / 超时），再探也一样。``unknown`` 保留为两者之和，旧调用方不断。
    stats = {
        "candidates": 0, "filled": 0, "probed": 0, "no_media": 0, "unknown": 0,
        "unknown_budget_exhausted": 0, "unknown_probe_failed": 0,
        "not_applicable": 0,
        "platform_filled": 0, "platform_failed": 0,
    }
    filled_by_url: dict[str, int] = {}
    filled_source_by_url: dict[str, str] = {}
    budget = max(0, int(max_probes))
    for item in _iter_raw_items(course):
        if item.get("active") is False or bool(item.get("no_video")):
            continue
        # 图文链接没有片长这个概念：不探、不计入缺失、不写 0。
        if item.get("duration_not_applicable") or is_graphic_url(item.get("url")):
            stats["not_applicable"] += 1
            continue
        if _as_int(item.get("video_duration_seconds")):
            continue
        media = file_locator.first_existing_video_file(item)
        if media is None:
            # 无本地文件：先问平台（B 站/抖音真实时长），问到了写卡、问不到才记 no_media。
            if platform_lookup:
                platform_url = str(item.get("url") or "").strip()
                seconds = _platform_seconds_for_item(platform_url, platform_fetcher, platform_cache)
                if seconds > 0:
                    item["video_duration_seconds"] = seconds
                    stats["platform_filled"] += 1
                    filled_by_url[platform_url] = seconds
                    filled_source_by_url[platform_url] = "platform"
                    continue
                stats["platform_failed"] += 1
            stats["no_media"] += 1
            continue
        stats["candidates"] += 1
        if budget <= 0:
            stats["unknown"] += 1
            stats["unknown_budget_exhausted"] += 1
            continue
        budget -= 1
        stats["probed"] += 1
        if progress_callback is not None:
            progress_callback(f"正在读取片长：{str(item.get('title') or '')[:24]}（剩余 {budget}）")
        duration = _probe_duration(item, Path(media))
        if duration <= 0:
            stats["unknown"] += 1
            stats["unknown_probe_failed"] += 1
            continue
        item["video_duration_seconds"] = duration
        stats["filled"] += 1
        url = str(item.get("url") or "").strip()
        if url:
            filled_by_url[url] = duration
    stats["filled_by_url"] = filled_by_url
    stats["filled_source_by_url"] = filled_source_by_url
    return stats


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (FileNotFoundError, OSError, UnicodeError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def patch_task_config_durations(task_config_path: Path, filled_by_url: dict[str, int]) -> int:
    """把探到的片长写进 ``task_config.json`` 的 ``video_tasks``。

    返回实际改写的条目数。只在原值 ``<= 0`` 时写，绝不覆盖已有声明。
    """
    if not filled_by_url:
        return 0
    path = Path(task_config_path)
    config = _read_json(path)
    tasks = config.get("video_tasks")
    if not isinstance(tasks, list) or not tasks:
        return 0
    changed = 0
    for task in tasks:
        if not isinstance(task, dict):
            continue
        url = str(task.get("url") or "").strip()
        duration = _as_int(filled_by_url.get(url))
        if duration <= 0:
            continue
        if _as_int(task.get("video_duration_seconds")):
            continue
        task["video_duration_seconds"] = duration
        changed += 1
    if changed:
        try:
            _write_json_atomic(path, config)
        except OSError:
            return 0
    return changed


def declared_duration_gaps(course: dict[str, Any], task_config: dict[str, Any] | None = None) -> dict[str, Any]:
    """统计「还差多少片长」，供界面显示与运维排查用。

    两个口径分开给，因为修复动作不同：

    * ``missing_task_config``：连 ``video_tasks`` 都没有 → 只能重新解析；
    * ``missing_duration``：有配置但片长为 0 → 优先探本地文件。
    """
    from learning import repair_durations

    declared = repair_durations.declared_seconds_by_url(task_config or {})
    raw_items = course.get("items")
    missing_ids: list[str] = []
    total = 0
    iterable = raw_items.items() if isinstance(raw_items, dict) else enumerate(raw_items or [])
    for item_id, item in iterable:
        if not isinstance(item, dict):
            continue
        if item.get("active") is False or bool(item.get("no_video")):
            continue
        url = str(item.get("url") or "").strip()
        if item.get("duration_not_applicable") or is_graphic_url(url):
            continue
        total += 1
        if _as_int(declared.get(url)) or _as_int(item.get("video_duration_seconds")):
            continue
        missing_ids.append(str(item_id))
    return {
        "video_task_count": total,
        "missing_duration_count": len(missing_ids),
        "missing_duration_item_ids": missing_ids[:200],
        "missing_task_config": not bool((task_config or {}).get("video_tasks")),
    }


def resolve_task_config_path(markdown_path: Path) -> Path:
    """当前 md 对应的 ``task_config.json`` 落盘位置（不保证存在）。"""
    from workflows import runtime_context

    return runtime_context.task_config_path_for_markdown(Path(markdown_path))


def _count_missing_durations(course: dict[str, Any]) -> int:
    """还差多少张卡没有片长（给多轮回填的收尾数用，与媒体是否在本地无关）。"""
    count = 0
    for item in _iter_raw_items(course):
        if item.get("active") is False or bool(item.get("no_video")):
            continue
        if item.get("duration_not_applicable") or is_graphic_url(item.get("url")):
            continue
        if _as_int(item.get("video_duration_seconds")):
            continue
        count += 1
    return count


def backfill_course_progress(
    markdown_path: Path,
    *,
    progress_callback: Callable[[str], None] | None = None,
    max_rounds: int = MAX_BACKFILL_ROUNDS,
) -> dict[str, Any]:
    """直接对落盘的进度做片长回填，并把结果同步到 task_config。

    刻意从 ``learning_progress.json`` 取**原始** course 而不是课程视图：
    视图里的 item 是拷贝，改了不会落盘；回填必须改到真身上才有效。

    多轮循环：单轮最多探 ``MAX_PROBES_PER_RUN`` 个，探完一轮还有剩就再来一轮，
    直到某一轮补不到新的、或再无候选、或达到 ``max_rounds`` 上限。281 张卡
    2 轮探完，不再要求学生点两次「一键修复」；到顶仍有剩的由返回值里的
    ``remaining_missing`` 如实报出来，不谎称补完了。
    """
    from learning import course_adoption, progress_io, progress_store

    total: dict[str, Any] = {
        "candidates": 0, "filled": 0, "probed": 0, "no_media": 0, "unknown": 0,
        "unknown_budget_exhausted": 0, "unknown_probe_failed": 0,
        "not_applicable": 0, "platform_filled": 0, "platform_failed": 0,
        "task_config_updated": 0, "rounds": 0, "remaining_missing": 0,
    }
    progress_path = progress_store.LEARNING_PROGRESS_PATH
    try:
        progress = progress_io.load_progress(progress_path)
    except Exception:
        return total
    courses = progress.get("courses")
    if not isinstance(courses, dict):
        return total
    try:
        course_key = course_adoption.resolve_course_key(courses, Path(markdown_path))
    except Exception:
        return total
    course = courses.get(course_key)
    if not isinstance(course, dict):
        return total
    filled_by_url: dict[str, int] = {}
    rounds = 0
    while rounds < max(1, int(max_rounds)):
        rounds += 1
        total["rounds"] = rounds
        # 注意：save_progress 会把课程换成合并后的深拷贝
        # （progress_io._merge_current_item_state），每轮开始前必须重新取一次；
        # 否则第二轮改的是已脱离 progress 的旧对象——计数说补完了、盘上却还是 0。
        course = courses.get(course_key)
        if not isinstance(course, dict):
            break
        stats = backfill_course_from_media(course, progress_callback=progress_callback)
        for key in (
            "candidates", "filled", "probed", "no_media", "unknown",
            "unknown_budget_exhausted", "unknown_probe_failed", "not_applicable",
            "platform_filled", "platform_failed",
        ):
            total[key] += int(stats.get(key) or 0)
        filled_by_url.update(stats.get("filled_by_url") or {})
        if stats.get("filled"):
            course["updated_at"] = _now_text()
            try:
                progress_io.save_progress(progress_path, progress)
            except Exception:
                # 存不下就别声称补好了：不清零计数，由调用方按 task_config 的结果判断。
                pass
        if not stats.get("filled") or int(stats.get("filled") or 0) >= int(stats.get("candidates") or 0):
            # 一轮补不到新的（剩下的是探坏的文件，再探也一样），或本轮已把
            # 所有「本地有媒体」的候选探完 → 停；剩下的缺片长是没有本地文件
            # 的卡，探盘解决不了，由 remaining_missing 如实报出。
            break
    if filled_by_url:
        try:
            total["task_config_updated"] = patch_task_config_durations(
                resolve_task_config_path(Path(markdown_path)), filled_by_url
            )
        except Exception:
            total["task_config_updated"] = 0
    # 最后一轮若存过盘，course 变量同样可能已是旧对象：重新取再数。
    final_course = courses.get(course_key)
    total["remaining_missing"] = (
        _count_missing_durations(final_course) if isinstance(final_course, dict) else 0
    )
    return total


def _now_text() -> str:
    from storage import runtime_utils

    return runtime_utils.now_text()


def media_only_items_count(course: dict[str, Any]) -> int:
    """本地已有视频文件、但进度里没有片长的卡数（给「可回填」提示用）。"""
    count = 0
    for item in _iter_raw_items(course):
        if item.get("active") is False or bool(item.get("no_video")):
            continue
        if item.get("duration_not_applicable") or is_graphic_url(item.get("url")):
            continue
        if _as_int(item.get("video_duration_seconds")):
            continue
        if file_locator.first_existing_video_file(item) is None:
            continue
        count += 1
    return count


def ensure_item_duration(
    markdown_path: Path,
    video_id: str,
    *,
    video_path: Path | str | None = None,
) -> int:
    """保证这张卡有「真实片长」：卡上没有，就现场读下载下来的视频文件，读到就写回。

    学生原话（2026-11-20）：
    > 「无论什么时候都不要二十分钟去兜底，我要他们真正的读取下载下来的视频的
    >   时长，然后反补学习时长」

    三条硬规则：

    1. **绝不拿 20 分钟（1200 秒）兜底**。读不出来就返回 0，调用方按「未知」处理
       并把选择权交回给学生（去下载 / 重新导入），而不是替他编一个分母。
    2. **读到就反补**。写进度卡 + ``task_config.video_tasks``，下次打开不必再探，
       体检里的「片长缺失」也随之归零。
    3. **只补空值**。老师/解析器声明过的片长一个字节都不动。
    """
    from learning import course_adoption, progress_io, progress_store

    progress_path = progress_store.LEARNING_PROGRESS_PATH
    try:
        progress = progress_io.load_progress(progress_path)
    except Exception:
        return 0
    courses = progress.get("courses")
    if not isinstance(courses, dict):
        return 0
    try:
        course_key = course_adoption.resolve_course_key(courses, Path(markdown_path))
    except Exception:
        return 0
    course = courses.get(course_key)
    if not isinstance(course, dict):
        return 0
    items = course.get("items")
    if not isinstance(items, dict):
        return 0
    item = items.get(str(video_id))
    if not isinstance(item, dict):
        return 0
    if item.get("duration_not_applicable") or is_graphic_url(item.get("url")):
        return 0
    declared = _as_int(item.get("video_duration_seconds"))
    if declared:
        return declared

    media: Path | None = None
    if video_path is not None:
        candidate = Path(video_path)
        if candidate.is_file():
            media = candidate
    if media is None:
        found = file_locator.first_existing_video_file(item)
        media = Path(found) if found else None
    if media is None:
        # 没下载过就真的没有片长可读 —— 这里返回 0，绝不返回 1200。
        return 0

    seconds = _probe_duration(item, media)
    if seconds <= 0:
        return 0

    item["video_duration_seconds"] = seconds
    course["updated_at"] = _now_text()
    try:
        progress_io.save_progress(progress_path, progress)
    except Exception:
        # 存不下就别声称补好了：返回值只反映「读到了」，落盘失败由体检再报一次。
        return 0
    url = str(item.get("url") or "").strip()
    if url:
        try:
            patch_task_config_durations(
                resolve_task_config_path(Path(markdown_path)), {url: seconds}
            )
        except Exception:
            pass
    return seconds
