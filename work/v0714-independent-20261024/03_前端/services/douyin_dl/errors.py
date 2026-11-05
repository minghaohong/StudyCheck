"""错误分级：failure_reason → (用户文案, 可重试, 需登录, 建议动作)。

v0.7.13 起额外提供 ``classify_failure_text()``：把引擎（尤其是 yt-dlp）的
stderr/异常文本归类为统一错误码，并给出中文可执行文案。原有 ``ERROR_TABLE``
与 ``describe()`` 保持不变，供既有调用方使用。
"""
from __future__ import annotations

from typing import NamedTuple, Optional

from .engine.base import ALL_FAILURE_REASONS


class ErrorInfo(NamedTuple):
    reason: str
    message: str
    retryable: bool
    needs_cookie_refresh: bool
    suggestion: str


ERROR_TABLE: dict[str, ErrorInfo] = {
    "video_link_unresolved": ErrorInfo(
        "video_link_unresolved", "链接无法解析为抖音视频。", True, False,
        "检查链接是否为抖音视频/图文链接。"),
    "temporary_network_error": ErrorInfo(
        "temporary_network_error", "网络暂时异常。", True, False,
        "稍后重试（会自动切换可用源）。"),
    "cookie_missing": ErrorInfo(
        "cookie_missing", "需要抖音登录信息。", True, True,
        "重新导入抖音 Cookie（浏览器/文件）。"),
    "cookie_expired": ErrorInfo(
        "cookie_expired", "抖音登录已过期。", True, True,
        "重新导出并导入 Cookie。"),
    "video_unavailable": ErrorInfo(
        "video_unavailable", "该视频不可用（删除/私密/地区限制）。", False, False,
        "换一个链接（不换源）。"),
    "downloader_error": ErrorInfo(
        "downloader_error", "下载引擎异常。", True, False,
        "稍后重试（会自动切换可用源）。"),
    "temporary_service_error": ErrorInfo(
        "temporary_service_error", "服务暂时不可用。", True, False,
        "稍后重试（会自动切换可用源）。"),
    "download_failed": ErrorInfo(
        "download_failed", "下载失败。", True, False,
        "检查磁盘空间与网络后重试。"),
    "source_error": ErrorInfo(
        "source_error", "当前解析源不可用，已尝试切换。", True, False,
        "等待或检查源配置。"),
    "all_sources_failed": ErrorInfo(
        "all_sources_failed", "所有下载源均失败。", True, False,
        "稍后重试；检查源配置。"),
    "cancelled": ErrorInfo(
        "cancelled", "任务已取消。", False, False, "重新发起下载。"),
}

# 保证表完整（含 B 全部枚举）
_missing = ALL_FAILURE_REASONS - set(ERROR_TABLE)
assert not _missing, f"错误分级表缺失: {_missing}"


def describe(reason: Optional[str]) -> ErrorInfo:
    if not reason or reason not in ERROR_TABLE:
        return ErrorInfo("unknown", "未知错误。", True, False, "请反馈日志给维护者。")
    return ERROR_TABLE[reason]


# ---------------------------------------------------------------------------
# v0.7.13：引擎 stderr/异常文本 → 统一错误码（COOKIE_REQUIRED / LINK_INVALID /
# GEO_BLOCKED / VIDEO_REMOVED / RATE_LIMITED / ENGINE_BROKEN）。
# 只做“文本 → 分类”，具体引擎（yt-dlp / 第三方 API）共用；不改动既有
# ERROR_TABLE / describe() 的对外行为。
# ---------------------------------------------------------------------------

EXTERNAL_ERROR_CODES = {
    "cookie_missing": "AUTH_REQUIRED",
    "cookie_expired": "AUTH_REQUIRED",
    "video_link_unresolved": "INVALID_URL",
    "video_unavailable": "VIDEO_GONE",
    "temporary_service_error": "RATE_LIMITED",
    "download_failed": "ENGINE_BROKEN",
}

# 未在 ERROR_TABLE 中的特殊码：沿用最接近的 failure_reason，但对外给具体码与文案。
_CODE_OVERRIDES: dict[str, tuple[str, str]] = {
    # code -> (message, suggestion)
    "COOKIE_REQUIRED": (
        "需要有效的抖音登录信息。",
        "请在软件弹出的窗口里打开抖音网页版登录一次，然后重新下载；也可先关闭 Edge/Chrome 再重试。",
    ),
    "LINK_INVALID": (
        "链接无法识别，请粘贴完整分享链接。",
        "请复制抖音 App/网页里的完整分享链接（可含 https://v.douyin.com/... 短链）。",
    ),
    "GEO_BLOCKED": (
        "该视频在当前网络不可访问（可能需要国内网络）。",
        "请切换网络后重试；仍失败可用浏览器打开原链接确认。",
    ),
    "VIDEO_REMOVED": (
        "视频已删除或设为私密。",
        "换一个链接（不换源）；请向老师确认视频是否仍公开。",
    ),
    "RATE_LIMITED": (
        "请求太频繁，已触发平台风控。",
        "请等待 30-60 秒后重试；不要连续点击下载。",
    ),
    "ENGINE_BROKEN": (
        "下载组件异常，已尝试切换备用引擎。",
        "请稍后重试；如果连续失败，请更新客户端或把日志反馈给管理员。",
    ),
    "BROWSER_UNAVAILABLE": (
        "未找到可用的 Edge / Chrome / Chromium 浏览器，无法使用无窗口抓流。",
        "请安装 Microsoft Edge（Windows 自带）后重试；或手动下载视频后放入该视频的任务目录。",
    ),
    "DETAIL_UNAVAILABLE": (
        "抖音作品详情接口暂时不可用（未获得有效播放信息，可能需要登录或触发风控）。",
        "请稍后重试；若连续失败，请在客户端内打开抖音网页版登录一次后再下载。",
    ),
    # v0.7.14：错误分流（禁止把校验/解析问题误报为登录问题）
    "PARSE_FAILED": (
        "解析失败：没有拿到该作品的播放信息（页面结构/接口可能变化，或作品有访问限制）。",
        "请稍后重试；连续失败请在客户端内打开抖音网页版登录一次后再试。",
    ),
    "AUTH_REQUIRED": (
        "需要有效的抖音登录信息，当前浏览器登录状态可能已过期。",
        "请在客户端内打开抖音网页版登录一次后重试；也可先关闭 Edge/Chrome 再试（无需登录的公开模式较慢）。",
    ),
    "VERIFY_TIMEOUT": (
        "下载完成但校验超时（文件较大或磁盘较慢），不是登录问题。",
        "请稍后重试（会断点续传，不重复下载）；仍失败可检查磁盘空间或手动播放确认文件。",
    ),
    "VERIFY_FAILED": (
        "下载的文件无法通过完整性/解码校验（可能下载到错误页或文件损坏）。",
        "请重试（会重新校验/续传）；连续失败请反馈日志。",
    ),
    "VIDEO_GONE": (
        "视频已删除或设为私密（无法访问）。",
        "换一个链接（不换源）；请向老师确认视频是否仍公开。",
    ),
    "INVALID_URL": (
        "链接不是有效的抖音视频地址（缺少作品 ID）。",
        "请粘贴完整抖音分享链接（如 https://www.douyin.com/video/<15-20位数字>）。",
    ),
    "NON_VIDEO_WORK": (
        "该作品是图文/音乐，没有可下载视频。",
        "该作品为图文/音乐内容，无法下载为视频；请换视频作品或仅在线浏览。",
    ),
}

_DETAIL_MARKERS = (
    "未获得公开作品的有效播放信息",
    "作品没有可用的视频地址",
    "没有可用的视频地址",
    "解析失败",
    "未获得播放信息",
)

_NON_VIDEO_MARKERS = (
    "图文/音乐",
    "图文作品",
    "没有可下载视频",
    "没有视频可下载",
)

_INVALID_URL_MARKERS = (
    "未识别到单个抖音作品 id",
    "仅支持抖音作品链接",
    "链接无法识别",
    "不是有效的抖音",
    "invalid douyin url",
)

_BROWSER_MARKERS = (
    "未找到可启动的",
    "未找到可用的 edge",
    "browser not found",
    "executable doesn't exist",
    "could not launch browser",
    "no browser available",
)

_GEO_MARKERS = ("in your country", "geo", "region", "地区", "您所在的地区")
_REMOVED_MARKERS = (
    "404",
    "video unavailable",
    "video is unavailable",
    "not available",
    "has been removed",
    "removed",
    "deleted",
    "已删除",
    "作品不存在",
    "不存在",
    "private video",
    "私密",
    "private",
)
_RATE_MARKERS = ("429", "too many requests", "rate limit", "风控", "too frequent", "请求太频繁")
_LINK_MARKERS = ("unsupported url", "invalid url", "not a valid url", "不支持的链接", "无法识别的链接")
_COOKIE_MARKERS = (
    "fresh cookies",
    "cookies are needed",
    "cookies needed",
    "cookie",
    "login",
    "log in",
    "auth",
    "csrf",
    "401",
    "unauthorized",
    "登录",
)


class FailureClassification(NamedTuple):
    reason: str
    code: str
    message: str
    suggestion: str
    retryable: bool
    needs_cookie_refresh: bool


def _classify(reason: str, code: str) -> FailureClassification:
    info = describe(reason)
    message, suggestion = _CODE_OVERRIDES.get(code, (info.message, info.suggestion))
    retryable = info.retryable
    needs_cookie = info.needs_cookie_refresh
    if code in {"RATE_LIMITED", "GEO_BLOCKED", "ENGINE_BROKEN", "LINK_INVALID"}:
        retryable = True
    if code in {"COOKIE_REQUIRED"}:
        retryable = True
        needs_cookie = True
    if code in {"VIDEO_REMOVED"}:
        retryable = False
        needs_cookie = False
    if code in {"BROWSER_UNAVAILABLE"}:
        retryable = False
        needs_cookie = False
    if code in {"DETAIL_UNAVAILABLE", "PARSE_FAILED"}:
        retryable = True
        needs_cookie = False
    if code in {"AUTH_REQUIRED"}:
        retryable = True
        needs_cookie = True
    if code in {"VERIFY_TIMEOUT", "VERIFY_FAILED"}:
        retryable = True
        needs_cookie = False
    if code in {"VIDEO_GONE", "INVALID_URL", "NON_VIDEO_WORK"}:
        retryable = False
        needs_cookie = False
    return FailureClassification(reason, code, message, suggestion, retryable, needs_cookie)


def classify_failure_text(text: str) -> FailureClassification:
    """把引擎错误文本归类为统一错误码 + 中文可执行文案。

    v0.7.14 错误分流（禁止把校验/解析问题误报为登录问题）：
      PARSE_FAILED / AUTH_REQUIRED / VERIFY_TIMEOUT / VIDEO_GONE / INVALID_URL，
    其它可归因文本仍给出 RATE_LIMITED / GEO_BLOCKED / BROWSER_UNAVAILABLE /
    ENGINE_BROKEN。顺序：浏览器缺失 → 非法链接 → 解析失败 → 地区/删除/风控/
    链接 → Cookie → 兜底。
    """
    raw = str(text or "").strip()
    lowered = raw.lower()
    if not lowered:
        return _classify("download_failed", "ENGINE_BROKEN")

    if any(marker in lowered for marker in _BROWSER_MARKERS):
        return _classify("source_error", "BROWSER_UNAVAILABLE")
    if any(marker in lowered for marker in _INVALID_URL_MARKERS):
        return _classify("video_link_unresolved", "INVALID_URL")
    if any(marker in lowered for marker in _NON_VIDEO_MARKERS):
        return _classify("video_unavailable", "NON_VIDEO_WORK")
    if any(marker in lowered for marker in _DETAIL_MARKERS):
        return _classify("temporary_service_error", "PARSE_FAILED")
    if any(marker in lowered for marker in _GEO_MARKERS):
        return _classify("temporary_service_error", "GEO_BLOCKED")
    if any(marker in lowered for marker in _REMOVED_MARKERS):
        return _classify("video_unavailable", "VIDEO_GONE")
    if any(marker in lowered for marker in _RATE_MARKERS):
        return _classify("temporary_service_error", "RATE_LIMITED")
    if any(marker in lowered for marker in _LINK_MARKERS):
        return _classify("video_link_unresolved", "INVALID_URL")
    if any(marker in lowered for marker in _COOKIE_MARKERS):
        return _classify("cookie_missing", "AUTH_REQUIRED")
    return _classify("download_failed", "ENGINE_BROKEN")


def external_code(reason: Optional[str]) -> str:
    """failure_reason → 对外错误码（用于没有原始 stderr 的场景）。"""
    return EXTERNAL_ERROR_CODES.get(str(reason or ""), "ENGINE_BROKEN")
