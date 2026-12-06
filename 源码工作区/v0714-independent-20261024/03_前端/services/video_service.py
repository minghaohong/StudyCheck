from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from learning import course_adoption, progress_store, video_items
from services import douyin_service
from storage import path_context, runtime_utils


ProgressCallback = Callable[[str], None]


def _douyin_external_error_code(reason: Any) -> str:
    """failure_reason → 统一错误码（在线播放/下载共用，失败不误报）。"""
    try:
        from services.douyin_dl.errors import external_code
    except Exception:  # pragma: no cover
        try:
            from douyin_dl.errors import external_code  # type: ignore
        except Exception:
            return ""
    try:
        return external_code(str(reason or ""))
    except Exception:
        return ""



ROOT = path_context.ROOT
DEFAULT_DOWNLOADS_DIR = path_context.DOWNLOADS_DIR
CURRENT_DOWNLOADS_DIR = DEFAULT_DOWNLOADS_DIR
VIDEO_MEDIA_EXTENSIONS = {
    ".mp4",
    ".mkv",
    ".webm",
    ".flv",
    ".mov",
    ".avi",
    ".m4v",
}
LEARNING_IMAGE_ASSET_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}

# 同一条视频连续失败多少次就停止自动重试。
#
# 现场（2026-11-20，谢尧明 / 汤锵华）：「第 63 条一直下载不成功」「下完之后
# 突然跳到 63，一直在下」。批处理只按「有没有本地文件」挑待下载项，失败不计数，
# 于是同一条失败视频每次都被重新挑中：整批下载永远结束不了，界面永远停在它上面。
# 三条是「偶发网络问题」和「这条真的下不下来」的分界——再重试只是白等。
MAX_AUTO_DOWNLOAD_ATTEMPTS = 3

# 一个能播的视频文件的最小字节数。低于它的都当「没下载完」——
# 见 is_non_empty_media_file()：0 字节空壳和半截文件都落在这一档。
MIN_MEDIA_BYTES = 32 * 1024
NON_RETRYABLE_VIDEO_INACTIVE_REASONS = frozenset(
    {
        "non_video_direct_link",
        "invalid_video_link",
        "video_unavailable",
    }
)
PERSISTENT_VIDEO_INACTIVE_REASONS = frozenset(
    {
        # 旧版曾把短链接网络/解析失败记为 non_video_direct_link，必须允许复查。
        "invalid_video_link",
    }
)
CLEANUP_CONCRETE_DAY_ERROR = "提交后清理只支持具体天数，请先选择要提交的日期。"


def format_bytes(size: int) -> str:
    value = float(max(0, size))
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} GB"


def resolve_downloads_dir(path: str | Path | None = None, default_downloads_dir: Path = DEFAULT_DOWNLOADS_DIR) -> Path:
    text = str(path or "").strip()
    if not text:
        return default_downloads_dir
    return Path(text).expanduser().resolve()


def downloads_dir_info_for_path(
    path: str | Path | None = None,
    *,
    current_downloads_dir: Path = DEFAULT_DOWNLOADS_DIR,
    default_downloads_dir: Path = DEFAULT_DOWNLOADS_DIR,
) -> dict[str, Any]:
    target = resolve_downloads_dir(path, default_downloads_dir) if path else current_downloads_dir
    probe = target if target.exists() else target.parent
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    usage = shutil.disk_usage(str(probe))
    return {
        "path": str(target),
        "free_bytes": int(usage.free),
        "total_bytes": int(usage.total),
        "used_bytes": int(usage.used),
        "free_text": format_bytes(int(usage.free)),
        "total_text": format_bytes(int(usage.total)),
    }


def bundled_ffmpeg_path() -> str:
    try:
        import imageio_ffmpeg  # type: ignore

        path = Path(str(imageio_ffmpeg.get_ffmpeg_exe()))
        if path.exists():
            return str(path)
    except Exception:
        pass
    return ""


def check_downloader_available() -> dict[str, Any]:
    try:
        import yt_dlp  # type: ignore
        version_module = getattr(yt_dlp, "version", None)

        return {
            "ok": True,
            "name": "yt-dlp",
            "version": getattr(version_module, "__version__", "unknown"),
            "ffmpeg": bundled_ffmpeg_path(),
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": "视频下载组件不可用。",
            "detail": str(exc),
            "suggestion": "请使用最新版软件重新安装；如果仍失败，请联系老师处理。",
        }


def _host_matches(host: str, domains: tuple[str, ...]) -> bool:
    return any(host == domain or host.endswith(f".{domain}") for domain in domains)


def is_douyin_url(url: str) -> bool:
    host = str(urlparse(str(url)).hostname or "").lower()
    return _host_matches(host, ("douyin.com", "iesdouyin.com"))


def is_bilibili_url(url: str) -> bool:
    host = str(urlparse(str(url)).hostname or "").lower()
    return _host_matches(host, ("bilibili.com", "b23.tv"))


def is_non_retryable_video_inactive_reason(reason: Any) -> bool:
    return str(reason or "") in NON_RETRYABLE_VIDEO_INACTIVE_REASONS


def is_persistent_video_inactive_reason(reason: Any) -> bool:
    return str(reason or "") in PERSISTENT_VIDEO_INACTIVE_REASONS


def non_retryable_video_failure_reason(url: str, error: Any) -> str:
    text = str(error or "").lower()
    if is_bilibili_url(url):
        if "ffmpeg" in text:
            return ""
        if "not found" in text or "404" in text or "does not exist" in text:
            return "invalid_video_link"
        # B 站「稿件不可见」：错误码 62002，或中文提示。这类死链不是临时网络问题，
        # 重试多少次都不会好，必须直接标「已失效」，否则任务列表里永远排着一条
        # 学生点开才发现看不了的死链。
        if "62002" in text or "稿件不可见" in text or "视频不可见" in text or "投稿不存在" in text:
            return "video_unavailable"
    if "unsupported url" in text and "douyin.com/note" in text:
        return "non_video_direct_link"
    return ""


def mark_non_retryable_video_failure(payload: dict[str, Any], reason: str) -> dict[str, Any]:
    if not is_non_retryable_video_inactive_reason(reason):
        return payload
    return {
        **payload,
        "retryable": False,
        "inactive": True,
        "skip_reason": reason,
    }


def system_proxy_status() -> dict[str, Any]:
    """只读当前系统代理设置，用于「直连失败、开了规则模式就好」这类问题的诊断。

    **只读，不修改**：软件不会替学生开关代理或改系统设置。返回值只用于
    告诉学生「现在系统到底有没有走代理」，以及把失败原因归类。
    """
    if os.name != "nt":
        return {"supported": False, "enabled": None}
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        ) as key:
            try:
                enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            except FileNotFoundError:
                enabled = 0
        return {"supported": True, "enabled": bool(enabled)}
    except Exception:  # noqa: BLE001 - 读不到就如实说不知道，不能因此让下载失败
        return {"supported": True, "enabled": None}


def _network_failure_kind(lowered: str) -> str:
    """把网络层失败归成 DNS / 超时 / 连接被断开 / 证书四类，便于分开指导。"""
    markers = (
        ("dns", ("getaddrinfo failed", "name or service not known",
                 "temporary failure in name resolution", "nodename nor servname",
                 "no address associated with hostname")),
        ("timeout", ("timed out", "timeout", "read operation timed out")),
        ("reset", ("connection reset", "connection aborted", "connection refused",
                   "connectionrefused", "remote end closed connection",
                   "eof occurred in violation of protocol")),
        ("tls", ("ssl", "certificate verify failed", "tlsv1")),
    )
    for kind, needles in markers:
        if any(needle in lowered for needle in needles):
            return kind
    return ""


def _bilibili_network_advice(kind: str, proxy: dict[str, Any]) -> str:
    """按失败类型给下一步动作，并说清当前系统代理状态（不改设置）。"""
    proxy_note = {
        True: "当前系统代理：已开启。",
        False: "当前系统代理：未开启（直连）。",
    }.get(proxy.get("enabled"), "当前系统代理：无法读取。")
    actions = {
        "dns": "1. 用浏览器打开这个 B 站链接，确认能不能播；2. 如果浏览器也打不开，说明是网络出口/DNS 的问题，请切换网络或联系老师要一份已下载好的视频；3. 不要在这个软件里改系统代理。",
        "timeout": "1. 换一个网络（手机热点）重试一次；2. 浏览器能正常打开该视频再回到软件重试；3. 反复超时请联系老师，不要反复重试消耗时间。",
        "reset": "1. 关闭其它正在占用网络的下载软件后重试；2. 如果浏览器能打开而软件不行，把下面的诊断信息发给老师；3. 已下载好的视频不受影响，可以先继续学习。",
        "tls": "1. 确认电脑时间准确（证书校验依赖系统时间）；2. 用浏览器打开该链接确认没有证书告警；3. 仍失败请联系老师，不要尝试关闭系统安全设置。",
    }
    return f"{proxy_note}{actions.get(kind, '请先用浏览器确认这个链接能否播放，再回到软件重试。')}"


def normalize_video_download_error(url: str, error: Any, cookies_from_browser: str = "") -> dict[str, Any]:
    text = str(error)
    lowered = text.lower()
    host = urlparse(url).netloc.lower()
    browser_label = {"edge": "Edge", "chrome": "Chrome"}.get(str(cookies_from_browser or "").lower(), "Edge/Chrome")
    if is_bilibili_url(url):
        # 先分网络层：DNS / 超时 / 连接被断开 / 证书。这四类跟「视频本身」无关，
        # 混在「格式不可用」里会让学生反复重试或乱改设置。
        network_kind = _network_failure_kind(lowered)
        if network_kind:
            proxy = system_proxy_status()
            return {
                "error": "B 站下载连不上网络。",
                "error_code": f"BILIBILI_NETWORK_{network_kind.upper()}",
                "detail": text,
                "suggestion": _bilibili_network_advice(network_kind, proxy),
                "system_proxy": proxy,
            }
        if "http error 412" in lowered or "precondition failed" in lowered:
            if cookies_from_browser:
                suggestion = (
                    f"操作：软件已尝试读取 {browser_label} 登录信息，但 B 站仍拒绝下载器请求。"
                    "请确认浏览器里能正常播放这个视频，并尽量使用完整 BV 视频链接；如果仍失败，请换新版软件或联系老师更换视频链接。"
                )
            else:
                suggestion = (
                    "操作：请先用 Edge 登录 B 站并确认该视频能播放，然后关闭 Edge 窗口后重试。"
                    "软件自动下载时会尝试改用 Edge 登录信息再下载一次。"
                )
            return {
                "error": "B 站暂时拒绝下载。",
                "error_code": "BILIBILI_HTTP_412",
                "detail": text,
                "suggestion": suggestion,
                "retry_with_browser_cookies": "edge" if not cookies_from_browser else "",
            }
        if "http error 403" in lowered or "forbidden" in lowered:
            # 403 与 412 不是一回事：412 多是风控/需要登录态，403 更像是
            # 出口 IP 或地区限制。分开说，学生和老师才知道下一步该做什么。
            proxy = system_proxy_status()
            proxy_note = {
                True: "当前系统代理：已开启。",
                False: "当前系统代理：未开启（直连）。",
            }.get(proxy.get("enabled"), "当前系统代理：无法读取。")
            return {
                "error": "B 站拒绝了这个下载请求（HTTP 403）。",
                "error_code": "BILIBILI_HTTP_403",
                "detail": text,
                "suggestion": (
                    f"{proxy_note}先用浏览器打开该链接确认能播："
                    "浏览器也打不开说明是地区/出口限制，请让老师提供可下载的视频或已下载好的文件；"
                    "浏览器能播但软件不行时，把诊断信息发给老师。软件不会自动改动你的代理设置。"
                ),
                "system_proxy": proxy,
            }
        if "requested format is not available" in lowered:
            return {
                "error": "B 站没有返回可下载的视频格式。",
                "error_code": "BILIBILI_FORMAT_UNAVAILABLE",
                "detail": text,
                "suggestion": "操作：1. 用浏览器打开该 B 站链接，确认能播放；2. 如果页面提示登录或大会员，请先在浏览器处理；3. 仍失败就把该链接发给管理员检查。",
            }
        if "ffmpeg" in lowered and ("not found" in lowered or "install" in lowered or "merg" in lowered):
            return {
                "error": "B 站音视频合并工具不可用。",
                "error_code": "BILIBILI_FFMPEG_MISSING",
                "detail": text,
                "suggestion": "请使用最新版软件重新安装；如果仍失败，请联系老师处理。",
            }
        if "login" in lowered or "cookies" in lowered or "premium" in lowered or "大会员" in text:
            return {
                "error": "B 站需要登录或权限不足。",
                "error_code": "BILIBILI_LOGIN_REQUIRED",
                "detail": text,
                "suggestion": "操作：1. 用浏览器打开该 B 站链接；2. 登录能观看的账号；3. 确认视频能播放；4. 回到软件重新拉取。若课程需要大会员或付费权限，普通账号无法下载。",
            }
        if "not found" in lowered or "404" in lowered or "does not exist" in lowered:
            return {
                "error": "B 站链接无效或已失效。",
                "error_code": "BILIBILI_NOT_FOUND",
                "detail": text,
                "suggestion": "操作：请检查 md 里的 B 站链接是否复制完整，最好使用形如 https://www.bilibili.com/video/BV... 的完整链接。",
            }
    if "failed to decrypt with dpapi" in lowered:
        return {
            "error": f"{browser_label} 登录信息暂时无法读取。",
            "detail": text,
            "suggestion": f"请关闭所有 {browser_label} 窗口后重新解析；如果仍失败，请重启电脑后直接打开软件再试。",
        }
    if "could not copy" in lowered and "cookie database" in lowered:
        return {
            "error": f"{browser_label} 登录信息读取失败。",
            "detail": text,
            "suggestion": f"请先用 {browser_label} 打开抖音网页登录账号，确认能正常播放视频；然后关闭所有 {browser_label} 窗口，再回到软件重新解析。",
        }
    if "cookie database" in lowered or "database is locked" in lowered:
        return {
            "error": f"{browser_label} 登录信息正在被占用。",
            "detail": text,
            "suggestion": f"请关闭所有 {browser_label} 窗口后重试；如果仍失败，重启电脑后直接打开软件再试。",
        }
    if "fresh cookies" in lowered or "cookies" in lowered:
        return {
            "error": "抖音需要登录状态，当前不能直接下载。",
            "detail": text,
            "suggestion": "请在软件弹出的 Edge 窗口登录抖音，并确认视频能播放；软件读取登录状态后会继续下载。",
        }
    if "unsupported url" in lowered and "douyin.com/note" in lowered:
        return {
            "error": "该抖音链接是 note 图文/笔记页面，当前不能按视频下载。",
            "detail": text,
            "suggestion": "请换成普通抖音视频链接，或让老师提供 B 站公开视频链接。",
        }
    if "douyin" in host and not cookies_from_browser:
        return {
            "error": "抖音下载失败，可能需要登录状态。",
            "detail": text,
            "suggestion": "请在软件自动弹出的 Edge 窗口登录抖音，并确认视频能播放；软件获取登录状态后会继续下载。",
        }
    return {
        "error": "视频下载失败。",
        "error_code": "DOWNLOAD_FAILED",
        "detail": text,
        "suggestion": "请检查链接是否能在浏览器打开、网络是否正常；如果仍失败，请联系老师处理。",
    }


def downloads_dir() -> Path:
    return CURRENT_DOWNLOADS_DIR


def default_downloads_dir() -> Path:
    return DEFAULT_DOWNLOADS_DIR


def set_downloads_dir(path: str | Path | None) -> Path:
    global CURRENT_DOWNLOADS_DIR
    target = resolve_downloads_dir(path, DEFAULT_DOWNLOADS_DIR)
    if target.exists() and not target.is_dir():
        raise ValueError(f"学习资料保存位置不是文件夹：{target}")
    target.mkdir(parents=True, exist_ok=True)
    CURRENT_DOWNLOADS_DIR = target
    return CURRENT_DOWNLOADS_DIR


def restore_downloads_dir(path: str | Path | None) -> Path:
    """Restore the configured target without creating or replacing it.

    Startup uses this only after normal directory validation has failed. The
    unavailable path remains active so later operations report that exact
    location instead of silently writing to the default directory.
    """
    global CURRENT_DOWNLOADS_DIR
    CURRENT_DOWNLOADS_DIR = resolve_downloads_dir(path, DEFAULT_DOWNLOADS_DIR)
    return CURRENT_DOWNLOADS_DIR


def downloads_dir_info(path: str | Path | None = None) -> dict[str, Any]:
    return downloads_dir_info_for_path(
        path,
        current_downloads_dir=CURRENT_DOWNLOADS_DIR,
        default_downloads_dir=DEFAULT_DOWNLOADS_DIR,
    )


def _is_path_inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def cleanup_day_key(day_key: str | None) -> str:
    normalized = video_items.day_key(day_key, safe_filename=runtime_utils.safe_filename)
    if normalized == video_items.LEARNING_ALL_DAYS_KEY or re.fullmatch(r"day\d{2,3}", normalized) is None:
        return ""
    return normalized


def cleanup_day_not_found_error(day_key: str) -> str:
    return f"没有找到{video_items.day_label(day_key)}对应的学习任务，未删除任何文件。"


def _path_has_symlink_component(path: Path) -> bool:
    candidate = path.expanduser()
    if not candidate.is_absolute():
        candidate = path_context.PACKAGE_DIR / candidate
    for current in (candidate, *candidate.parents):
        if current.is_symlink():
            return True
    return False


def _contains_symlink(path: Path) -> bool:
    if not path.exists() or not path.is_dir():
        return False
    return any(candidate.is_symlink() for candidate in path.rglob("*"))


def _dir_holds_video(directory: Path, *, depth: int = 3) -> bool:
    """目录里是否真的装着视频文件（最多看三层：课程 / DayNN / VideoNNN / 文件）。

    只用来判断「旧目录还有没有料」，不看文件大小、不读元数据，避免在学生盘
    离线、网络盘超时时卡住。
    """
    try:
        if not directory.is_dir():
            return False
        for child in directory.iterdir():
            if child.is_file():
                if child.suffix.lower() in VIDEO_MEDIA_EXTENSIONS:
                    return True
                continue
            if not child.is_dir() or depth <= 1:
                continue
            if _dir_holds_video(child, depth=depth - 1):
                return True
    except OSError:
        return False
    return False


def course_download_dir(markdown_path: Path, course: dict[str, Any], *, course_key: str = "") -> Path:
    """课程下载目录：**全项目唯一实现**，展示层和执行层必须共用它。

    事故背景（P04「每次打开 Codex 看课程都显示要重新下载」/ P06「只剩几个下载
    失败却提示全部重新下载」）：``course_view._download_dir_for_course`` 和这里
    原本是两份实现，v0.10.x 只给前者加了「旧绝对路径还能用就继续用」的抢救分支。
    而 ``pending_download_items`` / ``download_learning_videos`` /
    ``delete_local_video_files`` 走的都是**这一份**——于是界面显示「已下载 121 个」，
    执行层却按一个全新的空目录去判断，结论是「全都没下载」。修的是展示层，
    执行层从来没修过，这才是「大范围复现」的直接原因。

    :param course_key: 已解析好的课程键（``course_adoption.resolve_course_key``
        的结果）。传了就按它拼目录名，保证与课程记录一致；不传退回裸键。
    """
    current_root = CURRENT_DOWNLOADS_DIR.resolve()
    expected_dir = current_root / (str(course_key or "").strip() or runtime_utils.learning_course_key(markdown_path))
    configured_dir = str(course.get("download_dir") or "").strip()
    if configured_dir:
        normalized = path_context.resolve_task_path(configured_dir).resolve()
        if _is_path_inside(normalized, current_root) or normalized == current_root:
            return normalized
        # 旧绝对路径（换过安装目录 / 拷过工作区 / 跨盘）曾被一律丢弃 → 指向一个全新
        # 空目录 → 索引扫不到任何真实视频 → 学生每次进来都被判「待下载」。
        # 只要这个旧目录还在、且确实装着视频，就继续用它。
        if _dir_holds_video(normalized):
            return normalized
    return expected_dir


def learning_task_dir(
    download_dir: Path,
    video_item: dict[str, Any],
    course_item: dict[str, Any],
    fallback_index: int,
) -> Path:
    task_dir_text = str(course_item.get("task_dir") or "").strip()
    if task_dir_text:
        normalized = path_context.resolve_task_path(task_dir_text).resolve()
        if _is_path_inside(normalized, download_dir.resolve()):
            return normalized
    day_key = video_items.day_key(video_item.get("day_key"), safe_filename=runtime_utils.safe_filename)
    title = str(video_item.get("title") or course_item.get("title") or f"Video {fallback_index}")
    video_number = int(video_item.get("video_number") or course_item.get("video_number") or fallback_index)
    return (
        download_dir
        / video_items.day_dir_name(day_key, safe_filename=runtime_utils.safe_filename)
        / video_items.video_dir_name(video_number, title, safe_filename=runtime_utils.safe_filename)
    ).resolve()


# yt-dlp 分离流/临时件的命名特征：video.f137.mp4（只有画面没音轨）、
# video.f140.m4a.temp.mp4、video.mp4.part、video.mp4.ytdl。
# 合流成功后 yt-dlp 会自己删；合流失败或进程被杀就留在任务目录里。
# 这类文件不能当播放源——播出来有画面没声音。
_MEDIA_ARTIFACT_RE = re.compile(r"\.f\d+\.")


def _is_media_artifact(path: Path) -> bool:
    name = Path(path).name.lower()
    if name.endswith((".part", ".ytdl")):
        return True
    if ".temp." in name:
        return True
    return bool(_MEDIA_ARTIFACT_RE.search(name))


def _quarantine_media_artifacts(
    task_dir: Path,
    download_dir: Path,
    emit: Callable[[str], None] | None = None,
) -> list[str]:
    """把「已经有正式成品」的任务目录里的分离流残留移进 download_dir/_trash。

    1) 残留件若是目录里**唯一**的媒体文件（合流失败），不动它——移走等于把
       学生唯一能播的文件弄丢；
    2) 回收站必须在 task_dir 之外，放里面会被 rglob 重新扫成媒体文件；
    3) 只移动不删除。
    """
    try:
        if not task_dir.is_dir():
            return []
        media = [
            path
            for path in task_dir.rglob("*")
            if path.is_file() and path.suffix.lower() in VIDEO_MEDIA_EXTENSIONS
        ]
        artifacts = [path for path in media if _is_media_artifact(path)]
        if not artifacts or not any(not _is_media_artifact(path) for path in media):
            return []
        stamp = time.strftime("%Y%m%d_%H%M%S")
        trash_dir = download_dir / "_trash" / f"{stamp}_{task_dir.name[:40]}"
        moved: list[str] = []
        for path in artifacts:
            try:
                trash_dir.mkdir(parents=True, exist_ok=True)
                target = trash_dir / path.name
                if target.exists():
                    target = trash_dir / f"{path.stem}_{len(moved)}{path.suffix}"
                path.replace(target)
                moved.append(str(path))
            except OSError:
                continue
        if moved and emit is not None:
            emit(f"已把 {len(moved)} 个分离流残留移出任务目录（{trash_dir}）：{', '.join(Path(p).name for p in moved)}")
        return moved
    except OSError:
        return []


def _collect_video_files_under(path: Path) -> list[Path]:
    if not path.exists():
        return []
    candidates = [path] if path.is_file() else [candidate for candidate in path.rglob("*") if candidate.is_file()]
    media = {
        candidate.resolve()
        for candidate in candidates
        if candidate.suffix.lower() in VIDEO_MEDIA_EXTENSIONS
    }
    # 残留件一律排在成品后面。以前纯字典序，video.f137.mp4 排在 video.mp4 前，
    # file_locator 取第一个存在的文件 → 学生播到无声画面。
    return sorted(media, key=lambda item: (_is_media_artifact(item), str(item).lower()))


def _is_learning_download_asset_file(path: Path) -> bool:
    return douyin_service.is_learning_download_asset_file(path)


def _collect_learning_asset_files_under(path: Path) -> list[Path]:
    if not path.exists():
        return []
    candidates = [path] if path.is_file() else [candidate for candidate in path.rglob("*") if candidate.is_file()]
    files = [candidate.resolve() for candidate in candidates if _is_learning_download_asset_file(candidate)]
    return sorted(files, key=lambda candidate: (candidate.stat().st_mtime if candidate.exists() else 0, str(candidate)))


def _cleanup_new_learning_download_files(task_dir: Path, before_files: set[Path]) -> list[str]:
    return douyin_service.cleanup_new_learning_download_files(task_dir, before_files)


def _append_learning_download_log(download_dir: Path, message: str) -> None:
    try:
        download_dir.mkdir(parents=True, exist_ok=True)
        with (download_dir / "download_log.txt").open("a", encoding="utf-8") as file:
            file.write(f"{runtime_utils.now_text()} {message}\n")
    except Exception:
        pass


def _remove_empty_dirs(root: Path) -> None:
    if not root.exists() or not root.is_dir():
        return
    for directory in sorted(
        [path for path in root.rglob("*") if path.is_dir()],
        key=lambda path: len(path.parts),
        reverse=True,
    ):
        try:
            directory.rmdir()
        except OSError:
            pass
    try:
        root.rmdir()
    except OSError:
        pass


def capture_douyin_cookies_with_edge(
    timeout_seconds: int = 90,
    progress_callback: ProgressCallback | None = None,
    *,
    force_refresh: bool = False,
) -> dict[str, Any]:
    return douyin_service.capture_cookies_with_edge(
        timeout_seconds=timeout_seconds,
        progress_callback=progress_callback,
        force_refresh=force_refresh,
    )


def load_douyin_cookie_dict(cookies_file: str | Path | None = None) -> dict[str, str]:
    return douyin_service.load_cookie_dict(cookies_file)


def load_douyin_cookie_dict_with_source(
    cookies_file: str | Path | None = None,
    browser_name: str = "",
    *,
    try_common_browsers: bool = False,
) -> dict[str, Any]:
    return douyin_service.load_cookie_dict_with_source(
        cookies_file,
        browser_name,
        try_common_browsers=try_common_browsers,
    )


def validate_douyin_cookies(cookies: dict[str, str]) -> tuple[bool, list[str]]:
    return douyin_service.validate_cookies(cookies)


def verify_douyin_download_ready(url: str, cookies: dict[str, str]) -> dict[str, Any]:
    return douyin_service.verify_download_ready(url, cookies)


def _douyin_dl_available() -> bool:
    """F 板块 douyin_dl 是否可导入；不可用时整体回退 B（灰度安全）。"""
    try:
        from services import douyin_dl  # noqa: F401
        return True
    except Exception:
        return False


def _douyin_dl_result_to_contract(result: Any, url: str, download_url: str) -> dict[str, Any]:
    """把 F 板块 DouyinResult 映射回现有 video_service 下载契约。

    现有调用方（download_learning_videos）消费字段：ok / files / title / engine /
    failure_reason / retryable / needs_cookie_refresh / error / detail / suggestion /
    attempts / cleaned_partial_files / non_video_direct_link。F 结果字段与其兼容，
    engine 标记为 "douyin-dl" 便于审计；source_trace 保留降级轨迹。
    """
    d = result.to_dict()
    return {
        "ok": bool(d.get("ok")),
        "engine": "douyin-dl",
        "source": d.get("source") or "",
        "source_trace": d.get("source_trace") or [],
        "title": d.get("title"),
        "files": d.get("files") or [],
        "failure_reason": d.get("failure_reason"),
        "error_code": d.get("error_code"),
        "retryable": bool(d.get("retryable")),
        "needs_cookie_refresh": bool(d.get("needs_cookie_refresh")),
        "error": d.get("error"),
        "detail": d.get("detail"),
        "suggestion": d.get("suggestion"),
        "attempts": d.get("attempts") or 0,
        "cleaned_partial_files": d.get("cleaned_partial_files") or [],
        "non_video_direct_link": False,
        "resolved_url": download_url,
    }


def _download_douyin_via_f(
    url: str,
    task_dir: Path,
    cookies: dict[str, str],
    emit: Callable[[str], None],
    max_attempts: int,
) -> dict[str, Any] | None:
    """走 F 板块多源调度器（b_contract → yt_dlp → third_party）。

    返回 None 表示 F 不可导入或调度自身异常——调用方回退 B，保证原流程不破。
    yt_dlp / third_party 未配置时自动跳过（health=False），本期默认仅 b_contract。
    """
    try:
        from services.douyin_dl.config import load_config
        from services.douyin_dl.engine.base import DouyinTask
        from services.douyin_dl.engine.b_contract import BContractAdapter
        from services.douyin_dl.engine.third_party import ThirdPartySourceAdapter
        from services.douyin_dl.engine.yt_dlp_source import YtDlpSourceAdapter
        from services.douyin_dl.scheduler import SourceScheduler
    except Exception:
        return None

    try:
        cfg = load_config()
        src_cfg = cfg.get("sources", {}) or {}
        order = [n for n in (src_cfg.get("order") or []) if n] or ["b_contract"]

        adapters: dict[str, Any] = {}
        for name in order:
            if name == "b_contract":
                adapters[name] = BContractAdapter()
            elif name == "yt_dlp":
                yt = YtDlpSourceAdapter()
                if yt.health():
                    adapters[name] = yt
            elif name == "third_party_api":
                tp_cfg = src_cfg.get("third_party_api", {}) or {}
                tp = ThirdPartySourceAdapter(
                    endpoint=str(tp_cfg.get("endpoint") or ""),
                    timeout_seconds=int(tp_cfg.get("timeout_seconds", 15)),
                    url_param=str(tp_cfg.get("url_param", "url")),
                    field_path=tp_cfg.get("field_path") or ["data", "video_url"],
                    enabled=bool(tp_cfg.get("enabled", False)),
                )
                if tp.health():
                    adapters[name] = tp

        if not adapters:
            return None

        task = DouyinTask(
            url=url,
            output_dir=Path(task_dir),
            cookies=cookies or {},
            max_attempts=max_attempts,
            timeout_seconds=int((cfg.get("tasks", {}) or {}).get("default_timeout_seconds", 120)),
        )
        sched = SourceScheduler(adapters=adapters, order=[n for n in order if n in adapters])
        result = sched.run(task, emit=emit)
        return _douyin_dl_result_to_contract(result, url, url)
    except Exception:
        # F 调度自身异常：回退 B，保证原流程不破
        return None


def download_douyin_learning_item(
    url: str,
    task_dir: Path,
    cookies: dict[str, str],
    emit: Callable[[str], None],
    max_attempts: int = 2,
) -> dict[str, Any]:
    if _douyin_dl_available():
        via_f = _download_douyin_via_f(url, task_dir, cookies, emit, max_attempts)
        if via_f is not None:
            return via_f
    # F 不可用/异常 → 回退 B 板块原逻辑（行为不变）
    return douyin_service.download_learning_item(
        url,
        task_dir,
        cookies,
        emit,
        max_attempts=max_attempts,
    )


def download_douyin_via_public_browser(
    url: str,
    task_dir: Path,
    emit: Callable[[str], None],
) -> dict[str, Any]:
    """使用新的独立浏览器回退源。

    该源不依赖学生日常浏览器 Cookie，只在原下载链路因 Cookie
    或公开详情接口失败时启用，并仍将有效 MP4 保存到当前任务目录。
    """
    try:
        from services.douyin_browser_download import download_public_video
    except Exception as exc:
        return {
            "ok": False,
            "engine": "douyin-public-browser",
            "failure_reason": "public_browser_unavailable",
            "retryable": True,
            "error": "抖音公开浏览器回退组件不可用。",
            "detail": str(exc),
            "files": [],
        }
    return download_public_video(url, task_dir, emit)


def _download_douyin_via_ytdlp_fallback(
    url: str,
    task_dir: Path,
    emit: Callable[[str], None],
) -> dict[str, Any] | None:
    """公开浏览器失败后，用 yt-dlp 再试一次（无 Cookie：cookiesfrombrowser Edge）。

    只在调用方判定为可重试失败时调用；VIDEO_GONE / NON_VIDEO_WORK 不进这里。
    返回 None 表示 yt-dlp 不可用或失败——调用方保持原错误分类不变。
    成功返回与下载契约一致的 dict（ok=True，files 为已落盘的视频文件）。
    """
    try:
        from services.douyin_dl.engine.base import DouyinTask
        from services.douyin_dl.engine.yt_dlp_source import YtDlpSourceAdapter
    except Exception as exc:
        emit(f"[yt_dlp] 回退组件不可用：{exc}")
        return None
    try:
        adapter = YtDlpSourceAdapter()
        if not adapter.health():
            emit("[yt_dlp] yt-dlp 不可用，跳过回退。")
            return None
        result = adapter.download(DouyinTask(url=url, output_dir=Path(task_dir), cookies={}), emit)
        if not result.ok:
            return None
        files = [
            str(Path(path).resolve())
            for path in (result.files or [])
            if Path(path).is_file() and Path(path).suffix.lower() in VIDEO_MEDIA_EXTENSIONS
        ]
        if not files:
            return None
        return {
            "ok": True,
            "engine": "douyin-yt-dlp-fallback",
            "source": "yt_dlp",
            "source_trace": ["public_browser", "yt_dlp"],
            "title": result.title or "",
            "files": files,
            "attempts": result.attempts or 1,
            "resolved_url": url,
        }
    except Exception as exc:  # noqa: BLE001
        emit(f"[yt_dlp] 回退异常：{exc}")
        return None


def delete_learning_course_videos(
    markdown_path: Path,
    *,
    course: dict[str, Any],
    day_key: str | None = None,
) -> dict[str, Any]:
    normalized_day = cleanup_day_key(day_key)
    if not normalized_day:
        return {"ok": False, "error": CLEANUP_CONCRETE_DAY_ERROR}

    markdown_path = Path(markdown_path).resolve()
    if not markdown_path.exists():
        return {"ok": False, "error": f"md 文件不存在：{markdown_path}"}

    raw_items = course.get("items", [])
    if isinstance(raw_items, dict):
        all_items = list(raw_items.values())
    elif isinstance(raw_items, list):
        all_items = list(raw_items)
    else:
        all_items = []
    selected_items = [
        item
        for item in all_items
        if isinstance(item, dict)
        and video_items.day_key(item.get("day_key"), safe_filename=runtime_utils.safe_filename) == normalized_day
    ]
    if not selected_items:
        return {
            "ok": False,
            "error": cleanup_day_not_found_error(normalized_day),
            "deleted_count": 0,
            "deleted_files": [],
            "deleted_dirs": [],
            "errors": [],
        }

    download_dir = course_download_dir(markdown_path, course).resolve()
    downloads_root = CURRENT_DOWNLOADS_DIR.resolve()
    reports_root = Path(getattr(path_context, "REPORTS_DIR", "")).resolve()
    if download_dir == downloads_root or not _is_path_inside(download_dir, downloads_root):
        return {
            "ok": False,
            "error": f"课程下载目录不是当前下载根目录下的子目录，已拒绝删除：{download_dir}",
        }

    if _is_path_inside(markdown_path, download_dir):
        return {"ok": False, "error": f"课程下载目录与老师原始 md 冲突，已拒绝删除：{download_dir}"}

    raw_targets: list[Path] = [
        download_dir / video_items.day_dir_name(normalized_day, safe_filename=runtime_utils.safe_filename)
    ]
    validation_errors: list[str] = []
    for item in selected_items:
        task_dir_text = str(item.get("task_dir") or "").strip()
        if not task_dir_text:
            continue
        raw_task_dir = Path(task_dir_text).expanduser()
        if _path_has_symlink_component(raw_task_dir):
            validation_errors.append(f"任务目录包含符号链接，已拒绝删除：{raw_task_dir}")
            continue
        try:
            task_dir = path_context.resolve_task_path(task_dir_text).resolve(strict=False)
            relative = task_dir.relative_to(download_dir)
        except (OSError, ValueError) as exc:
            validation_errors.append(f"任务目录不在当前课程下载目录内，已拒绝删除：{task_dir_text} ({exc})")
            continue
        if not relative.parts:
            validation_errors.append(f"任务目录不能是课程下载根目录，已拒绝删除：{task_dir}")
            continue
        raw_targets.append(download_dir / relative.parts[0])

    unique_targets: list[Path] = []
    for raw_target in sorted(raw_targets, key=lambda path: (len(path.parts), str(path).casefold())):
        if _path_has_symlink_component(raw_target):
            validation_errors.append(f"删除目标包含符号链接，已拒绝删除：{raw_target}")
            continue
        target = raw_target.resolve(strict=False)
        if any(target == kept or _is_path_inside(target, kept) for kept in unique_targets):
            continue
        unique_targets = [kept for kept in unique_targets if not _is_path_inside(kept, target)]
        unique_targets.append(target)

    other_task_dirs: list[tuple[str, Path]] = []
    for item in all_items:
        if not isinstance(item, dict):
            continue
        item_day = video_items.day_key(item.get("day_key"), safe_filename=runtime_utils.safe_filename)
        if item_day == normalized_day:
            continue
        task_dir_text = str(item.get("task_dir") or "").strip()
        if not task_dir_text:
            continue
        try:
            other_task_dirs.append((item_day, path_context.resolve_task_path(task_dir_text).resolve(strict=False)))
        except (OSError, ValueError):
            continue

    for target in unique_targets:
        if target == download_dir or target == downloads_root:
            validation_errors.append(f"禁止删除课程根目录或下载根目录：{target}")
        elif not _is_path_inside(target, download_dir):
            validation_errors.append(f"删除目标不在当前课程下载目录内：{target}")
        elif _is_path_inside(target, reports_root) or _is_path_inside(reports_root, target):
            validation_errors.append(f"删除目标与自查报告目录冲突：{target}")
        elif target == markdown_path or _is_path_inside(markdown_path, target):
            validation_errors.append(f"删除目标包含老师原始 md，已拒绝删除：{target}")
        elif _path_has_symlink_component(target) or _contains_symlink(target):
            validation_errors.append(f"删除目标包含符号链接，已拒绝删除：{target}")
        elif target.exists() and not target.is_dir():
            validation_errors.append(f"删除目标不是目录：{target}")
        for other_day, other_task_dir in other_task_dirs:
            if other_task_dir == target or _is_path_inside(other_task_dir, target):
                validation_errors.append(
                    f"删除目标同时包含其他日期任务，已拒绝删除：{target}（{video_items.day_label(other_day)}）"
                )

    if validation_errors:
        errors = list(dict.fromkeys(validation_errors))
        return {
            "ok": False,
            "error": errors[0],
            "download_dir": str(download_dir),
            "deleted_count": 0,
            "deleted_files": [],
            "deleted_dirs": [],
            "freed_bytes": 0,
            "freed_text": format_bytes(0),
            "errors": errors,
            "summary": f"{video_items.day_label(normalized_day)}本地作业数据清理已拒绝：{errors[0]}",
        }

    deleted_files: list[str] = []
    deleted_dirs: list[str] = []
    deleted_sizes: dict[str, int] = {}
    errors: list[str] = []
    missing_targets = 0

    for target in unique_targets:
        if not target.exists():
            missing_targets += 1
            continue

        snapshots: dict[str, tuple[Path, int]] = {}
        for candidate in [target, *target.rglob("*")]:
            if candidate == target or not (candidate.is_file() or candidate.is_symlink()):
                continue
            try:
                size = candidate.stat().st_size if not candidate.is_symlink() else candidate.lstat().st_size
            except OSError:
                size = 0
            snapshots[str(candidate.resolve())] = (candidate, size)
        try:
            shutil.rmtree(target)
        except Exception as exc:
            errors.append(f"删除目录失败 {target}: {exc}")
        else:
            deleted_dirs.append(str(target))
        for key, (candidate, size) in snapshots.items():
            if not candidate.exists() and not candidate.is_symlink():
                deleted_sizes[key] = size
                deleted_files.append(key)

    deleted_files = sorted(set(deleted_files), key=str.lower)
    deleted_dirs = sorted(set(deleted_dirs), key=str.lower)
    freed_bytes = sum(deleted_sizes.get(path, 0) for path in deleted_files)
    scope_label = video_items.day_label(normalized_day)
    if not unique_targets or missing_targets == len(unique_targets):
        summary = f"{scope_label}本地作业数据目录不存在，已按幂等方式完成清理。"
    else:
        summary = f"已删除{scope_label}本地作业数据 {len(deleted_files)} 个文件，释放 {format_bytes(freed_bytes)}。"
    if errors:
        summary += f" 有 {len(errors)} 项失败。"
    result = {
        "ok": not errors,
        "download_dir": str(download_dir),
        "deleted_count": len(deleted_files),
        "deleted_files": deleted_files,
        "deleted_dirs": deleted_dirs,
        "freed_bytes": freed_bytes,
        "freed_text": format_bytes(freed_bytes),
        "errors": errors,
        "summary": summary,
    }
    if errors:
        result["error"] = errors[0]
    return result


def _collect_downloaded_files(info: Any) -> list[str]:
    files: list[str] = []

    def add(value: Any) -> None:
        if not value:
            return
        path = path_context.normalize_runtime_path(str(value))
        if path.exists() and path.is_file() and path.suffix.lower() in VIDEO_MEDIA_EXTENSIONS:
            resolved = str(path.resolve())
            if resolved not in files:
                files.append(resolved)

    if isinstance(info, dict):
        add(info.get("filepath"))
        add(info.get("_filename"))
        for download in info.get("requested_downloads") or []:
            if isinstance(download, dict):
                add(download.get("filepath"))
                add(download.get("_filename"))
    return files


class _YtDlpQuietLogger:
    def debug(self, message: str) -> None:
        pass

    def info(self, message: str) -> None:
        pass

    def warning(self, message: str) -> None:
        pass

    def error(self, message: str) -> None:
        pass


def _filter_learning_items_by_day(items: list[dict[str, Any]], day_key: str | None) -> list[dict[str, Any]]:
    normalized_day = video_items.day_key(day_key, safe_filename=runtime_utils.safe_filename)
    if normalized_day == video_items.LEARNING_ALL_DAYS_KEY:
        return list(items)
    return [
        item
        for item in items
        if video_items.day_key(item.get("day_key"), safe_filename=runtime_utils.safe_filename) == normalized_day
    ]


def is_cleanup_protected_learning_item(item: dict[str, Any]) -> bool:
    return item.get("local_data_cleanup_pending") is True or (
        item.get("local_data_cleaned") is True and item.get("submission_status") == "submitted"
    )


def cleanup_protected_video_ids(course: dict[str, Any]) -> set[str]:
    protected_ids: set[str] = set()
    protected_urls = course.get("cleanup_protected_urls")
    if isinstance(protected_urls, list):
        for raw_url in protected_urls:
            url = str(raw_url or "").strip()
            if url:
                protected_ids.add(runtime_utils.learning_video_id(url))

    raw_items = course.get("items", [])
    if isinstance(raw_items, dict):
        course_items = list(raw_items.values())
    elif isinstance(raw_items, list):
        course_items = list(raw_items)
    else:
        course_items = []
    for item in course_items:
        if not isinstance(item, dict) or not is_cleanup_protected_learning_item(item):
            continue
        url = str(item.get("url") or "").strip()
        if url:
            protected_ids.add(runtime_utils.learning_video_id(url))
    return protected_ids


def filter_cleanup_protected_video_items(
    course: dict[str, Any],
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    protected_ids = cleanup_protected_video_ids(course)
    if not protected_ids:
        return list(items)
    return [
        item
        for item in items
        if runtime_utils.learning_video_id(str(item.get("url") or "")) not in protected_ids
    ]


def is_non_empty_media_file(path: Path) -> bool:
    """文件真的存在、并且是**完整到能播**的大小。

    下载被打断（断网 / 磁盘满 / 进程被杀）会留下两种残骸，都会让这条视频
    永远跳过下载、点开又播不出来：

    - **0 字节空壳**：mp4 还没写头；
    - **半截文件**：下到几 KB 就断，大小非零但远小于正常成片。

    所以判据不只是「>0」，还要过一个下限。取 32 KB 是刻意的保守值：
    最短的教学片段（十几秒 480p）也在几百 KB，而 32 KB 连一个像样的
    moov 头都放不下。宁可用小一点的下限，也不要误杀真正的小文件。
    """
    try:
        return path.is_file() and path.stat().st_size >= MIN_MEDIA_BYTES
    except OSError:
        return False


def existing_local_files_for_item(
    item: dict[str, Any],
    task_dir: Path,
    strict_quality: bool = False,
) -> list[str]:
    """下载预检和实际下载共用同一套本地文件判断。

    ``strict_quality=True`` 时额外剔除「时长明显不对」的文件：这类文件
    local_exists 会让下载被永久跳过，学生既不能重下也没法自救。
    探针结果优先复用 item 里已落库的 video_quality（size 一致才复用），
    避免 92 张卡每次都跑一遍 ffprobe。
    """
    video_files = []
    for raw_path in item.get("files", []):
        path = path_context.normalize_runtime_path(str(raw_path))
        if is_non_empty_media_file(path):
            video_files.append(str(path))
    if not video_files:
        video_files = [str(path) for path in _collect_video_files_under(task_dir)
                       if is_non_empty_media_file(path)]
    if video_files and strict_quality:
        kept: list[str] = []
        declared, required = _declared_duration_pair(item)
        cached = item.get("video_quality") if isinstance(item.get("video_quality"), dict) else {}
        for raw in video_files:
            path = Path(raw)
            fit_status = ""
            try:
                size = path.stat().st_size
            except OSError:
                continue
            if cached.get("size") == size and isinstance(cached.get("duration_fit"), dict):
                fit_status = str(cached["duration_fit"].get("status") or "")
            else:
                if not declared:
                    kept.append(raw)
                    continue
                try:
                    from services import douyin_browser_download as media_probe

                    probed = media_probe.probe_video(path)
                    fit_status = evaluate_duration_fit(
                        probed.get("duration") or 0, declared, required
                    )["status"]
                except Exception:
                    kept.append(raw)  # 探不出来就当它没问题，别误杀
                    continue
            if fit_status in {"", "ok", "longer", "unknown"}:
                kept.append(raw)
        video_files = kept
    if video_files:
        return video_files
    asset_candidates = []
    for raw_path in item.get("asset_files", []):
        path = path_context.normalize_runtime_path(str(raw_path))
        if path.is_file() and path.suffix.lower() in LEARNING_IMAGE_ASSET_EXTENSIONS:
            asset_candidates.append(str(path))
    if not asset_candidates:
        asset_candidates = [str(path) for path in _collect_learning_asset_files_under(task_dir)
                            if path.suffix.lower() in LEARNING_IMAGE_ASSET_EXTENSIONS]
    return asset_candidates


def pending_download_items(
    markdown_path: Path, course: dict[str, Any], markdown_video_items: list[dict[str, Any]], day_key: str,
    *, force_redownload: bool = False,
) -> list[dict[str, Any]]:
    """仅重试缺少本地文件的链接，保留提交清理和永久失效保护。"""
    selected = _filter_learning_items_by_day(markdown_video_items, video_items.day_key(day_key, safe_filename=runtime_utils.safe_filename))
    selected = filter_cleanup_protected_video_items(course, selected)
    existing = {str(item.get("url", "")): item for item in course.get("items", [])}
    download_dir = course_download_dir(markdown_path, course)
    pending = []
    for index, item in enumerate(selected, start=1):
        saved = existing.get(str(item.get("url", "")), {})
        task_dir = learning_task_dir(download_dir, item, saved, index)
        # 即使不是 force，也要 strict_quality —— 否则质量不合格的卡永远不会被
        # 列进 pending，「坏文件永远跳过下载」这个环就解不开。
        # 位置参数：老测试把它 monkeypatch 成 lambda *_: []，只能吃位置参数。
        if not force_redownload and existing_local_files_for_item(saved, task_dir, True):
            continue
        if is_persistent_video_inactive_reason(saved.get("inactive_reason")):
            continue
        # 反复失败的同一条不再自动重挑：它会把整批下载拖成「一直在下」的死循环。
        # ``force_redownload``（学生明确点「重下这一条」）不受此限——人说了算。
        if not force_redownload and is_exhausted_download_attempt(saved):
            continue
        pending.append(item)
    return pending


def is_exhausted_download_attempt(item: dict[str, Any]) -> bool:
    """这条视频是不是已经「自动重试到上限、仍然失败」。"""
    try:
        attempts = int(float(item.get("download_failed_attempts") or 0))
    except (TypeError, ValueError):
        attempts = 0
    if attempts < MAX_AUTO_DOWNLOAD_ATTEMPTS:
        return False
    return bool(str(item.get("download_last_error") or "").strip())


def _is_failed_download_row(row: dict[str, Any]) -> bool:
    """这一行算不算「下载失败」。

    skip 行（在线观看 / 非视频作业 / 本地已有）没有 error，也可能 ``ok=False``，
    它们不是失败，不能算进「重试也没用」那一堆里 —— 否则学生会被告知
    「有 20 条再点也没用」，实际上那 20 条本来就不用下载。
    """
    if row.get("error"):
        return True
    if row.get("files") or row.get("skip_reason"):
        return False
    return row.get("ok") is False


def download_failure_summary(results: list[dict[str, Any]]) -> dict[str, Any]:
    """把失败行按「可重试 / 已经重试到上限」分堆。

    界面只说「N 个失败」时，学生只会反复点下载，看着像卡死；这里给出
    「再点也没用的有哪几条」，学生才知道该换链接还是换网络。
    """
    failed = [row for row in results if _is_failed_download_row(row)]
    retryable = [row for row in failed if row.get("retryable", True)]
    exhausted = [row for row in failed if not row.get("retryable", True)]
    return {
        "failed_count": len(failed),
        "retryable_count": len(retryable),
        "exhausted_count": len(exhausted),
        "exhausted_urls": [str(row.get("url") or "") for row in exhausted][:20],
        "exhausted_titles": [
            str(row.get("title") or row.get("url") or "") for row in exhausted
        ][:20],
    }


_COOKIE_INFO_CACHE: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}
_COOKIE_INFO_TTL_SECONDS = 3600  # v0.7.14：整批只探测一次（200 条约 10min，避免跨 5min TTL 二次探测）
_COOKIE_PROBE_STATS = {"loads": 0, "hits": 0}
_COOKIE_INFO_LOAD_LOCK = threading.Lock()


def reset_cookie_probe_cache() -> None:
    """测试/新批次入口：清空登录态探测缓存。"""
    _COOKIE_INFO_CACHE.clear()
    _COOKIE_PROBE_STATS["loads"] = 0
    _COOKIE_PROBE_STATS["hits"] = 0


def cookie_probe_stats() -> dict[str, int]:
    """D6 证据：本批次真正读取登录态次数 / 缓存命中次数。"""
    return dict(_COOKIE_PROBE_STATS)


def _load_cookie_info_cached(cookies_file_path: Path | None, cookies_from_browser: str) -> dict[str, Any]:
    """v0.7.14 D6：登录态只探测一次（同批次/5 分钟内复用结果）。"""
    key = (str(cookies_file_path or ""), str(cookies_from_browser or ""))
    with _COOKIE_INFO_LOAD_LOCK:
        cached = _COOKIE_INFO_CACHE.get(key)
        now = time.time()
        if cached is not None and now - cached[0] < _COOKIE_INFO_TTL_SECONDS:
            _COOKIE_PROBE_STATS["hits"] += 1
            return cached[1]
        _COOKIE_PROBE_STATS["loads"] += 1
        info = load_douyin_cookie_dict_with_source(
            cookies_file_path,
            cookies_from_browser,
            try_common_browsers=not bool(cookies_file_path),
        )
        _COOKIE_INFO_CACHE[key] = (now, info)
        return info


def _douyin_course_concurrency(max_workers: int | None) -> int:
    """默认 2 路；显式设置可覆盖，但最多 8 路以限制 Range 请求叠加。

    6 路并行解析曾触发抖音限流（现场 346 次解析失败、152 个 PARSE_FAILED），
    且单条解析本身就很重。默认降到 2 路，需要更快时用
    STUDYCHECK_DOUYIN_MAX_WORKERS 显式调高。
    """
    raw = max_workers if max_workers is not None else os.environ.get("STUDYCHECK_DOUYIN_MAX_WORKERS", "2")
    try:
        return max(1, min(8, int(raw)))
    except (TypeError, ValueError):
        return 2


def _douyin_batch_size() -> int:
    """每批推进的条数（默认 20，可用 STUDYCHECK_DOUYIN_BATCH_SIZE 覆盖，1-50）。"""
    try:
        return max(1, min(50, int(os.environ.get("STUDYCHECK_DOUYIN_BATCH_SIZE", "20"))))
    except (TypeError, ValueError):
        return 20


def _douyin_batch_pause_seconds() -> float:
    """批次之间的停顿秒数（默认 5s，给平台风控喘息；可用环境变量覆盖，0-120）。"""
    try:
        return max(0.0, min(120.0, float(os.environ.get("STUDYCHECK_DOUYIN_BATCH_PAUSE_SECONDS", "5"))))
    except (TypeError, ValueError):
        return 5.0


def _douyin_concurrency_after_result(current: int, result: dict[str, Any]) -> int:
    """限流降至 2 路；认证问题降至 1 路，避免并发放大风控。"""
    code = str(result.get("error_code") or "").upper()
    reason = str(result.get("failure_reason") or "").lower()
    if code in {"AUTH_REQUIRED", "COOKIE_REQUIRED"} or reason in {"cookie_missing", "cookie_expired"}:
        return min(current, 1)
    if code in {"RATE_LIMITED", "HTTP_429"} or reason in {"rate_limited", "http_429"}:
        return min(current, 2)
    return current


def _run_adaptive_download_pool(
    items: list[dict[str, Any]],
    concurrency: int,
    process_item: Callable[[int, dict[str, Any]], None],
    result_for_url: Callable[[str], dict[str, Any] | None],
    emit: ProgressCallback,
    *,
    batch_size: int | None = None,
    batch_pause_seconds: float | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> None:
    """分批推进的自适应下载池。

    - 每批 ``batch_size`` 条（默认 20），批内按 ``concurrency`` 并行、按完成
      结果补位；风险出现后不再提交超出降档目标的新任务；
    - 批次之间停顿 ``batch_pause_seconds`` 秒（默认 5s），避免 143 集一口气
      连续解析触发平台限流，也让解析出的签名地址尽快进入下载、减少过期；
    - 每批跑完后才推进下一批，失败项的重试也按同样批次走。
    """
    total = len(items)
    size = max(1, int(batch_size if batch_size is not None else _douyin_batch_size()))
    pause = max(0.0, float(batch_pause_seconds if batch_pause_seconds is not None else _douyin_batch_pause_seconds()))
    offset = 0
    while offset < total:
        if is_cancelled is not None and is_cancelled():
            break
        chunk = items[offset:offset + size]
        base_index = offset
        target_concurrency = concurrency
        with ThreadPoolExecutor(max_workers=min(concurrency, len(chunk)), thread_name_prefix="studydl") as pool:
            pending = {}
            remaining = iter(enumerate(chunk, start=base_index + 1))

            def fill_slots() -> None:
                while len(pending) < target_concurrency:
                    try:
                        index, item = next(remaining)
                    except StopIteration:
                        break
                    future = pool.submit(process_item, index, item)
                    pending[future] = str(item["url"])

            fill_slots()
            while pending:
                done, _ = wait(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    url = pending.pop(future)
                    future.result()
                    result = result_for_url(url)
                    if result is not None:
                        lowered = _douyin_concurrency_after_result(target_concurrency, result)
                        if lowered < target_concurrency:
                            target_concurrency = lowered
                            emit(f"抖音下载遇到风控或登录风险，课程并发已降至 {target_concurrency} 路。")
                fill_slots()
        offset += size
        if offset < total:
            if is_cancelled is not None and is_cancelled():
                break
            if pause > 0:
                emit(f"本批 {len(chunk)} 集处理完成，停顿 {pause:g} 秒后继续下一批（共 {total} 集）。")
                time.sleep(pause)


# 声明时长与文件时长的分档。团队定下的口径 + ui-player 的"学生体感"档：
#   ratio <= 1.05       健康（转码/封装误差一般 <1%）
#   1.05 < ratio <= 1.25 偏长：学生要多看 (ratio-1)，记告警但仍可用
#   ratio > 1.25        不可信缓存：不认本地文件，允许重下
#   ratio > 1.6 或 <0.4 硬判必须重下（整片被当单 P / 下错分 P）
#   duration <= 0       文件损坏或解不出时长 → 必须重下
DURATION_WARN_RATIO = 1.05
DURATION_STALE_CACHE_RATIO = 1.25
DURATION_MISMATCH_HIGH_RATIO = 1.6
DURATION_MISMATCH_LOW_RATIO = 0.4


def _declared_duration_pair(item: dict[str, Any]) -> tuple[int, int]:
    """返回 (video_duration_seconds, watch_required_seconds)。

    两者的关系决定「声明值是不是分 P 全长」：
    - 门槛严格小于声明 → 声明值只是「观看区间之和」，文件比它长是合法的；
    - 否则声明值代表全长，可以拿它做双向硬比对。
    """
    try:
        duration = int(float(item.get("video_duration_seconds") or 0))
    except (TypeError, ValueError):
        duration = 0
    try:
        required = int(float(item.get("watch_required_seconds") or 0))
    except (TypeError, ValueError):
        required = 0
    return max(0, duration), max(0, required)


def evaluate_duration_fit(
    probe_seconds: float,
    declared_seconds: int,
    required_seconds: int = 0,
) -> dict[str, Any]:
    """把「文件时长 vs 卡内声明」判成一个明确结论，下载/缓存/巡检三处共用。

    返回 {status, ratio, warnings}，status ∈
    ok / longer / stale_cache / mismatch / unreadable / unknown。
    """
    result: dict[str, Any] = {"status": "unknown", "ratio": None, "warnings": []}
    probe = float(probe_seconds or 0)
    declared = int(declared_seconds or 0)
    required = max(0, int(required_seconds or 0))
    if probe <= 0:
        # 损坏/元数据异常的文件不是"报错"，而是"能播但 duration=0"。服务端
        # _watch_summary_meets_completion_threshold 要求 duration_seconds>0，
        # 这种卡永远不满足完成条件，学生只看到"进度一直 0%"。必须判重下。
        result["status"] = "unreadable"
        result["warnings"].append("duration_unreadable")
        return result
    if declared <= 0:
        return result
    ratio = probe / float(declared)
    result["ratio"] = round(ratio, 4)
    result["warnings"].append(f"duration_vs_declared={int(probe)}s/{declared}s")
    # 只有「观看门槛严格小于视频声明时长」才说明声明值是"观看区间"而不是全长。
    # 此时文件比声明长是合法的，只判「比门槛还短」为错。
    # 不能用 required != declared 做判据：两者目前同源赋值，将来改成区间语义
    # 会让守卫集体放行。
    interval_declared = required > 0 and required < declared
    if interval_declared:
        if probe < required - 1:
            result["status"] = "mismatch"
            result["warnings"].append("shorter_than_required")
        else:
            result["status"] = "ok"
        return result
    if ratio > DURATION_MISMATCH_HIGH_RATIO or ratio < DURATION_MISMATCH_LOW_RATIO:
        result["status"] = "mismatch"
        result["warnings"].append("declared_duration_mismatch")
    elif ratio > DURATION_STALE_CACHE_RATIO:
        result["status"] = "stale_cache"
        result["warnings"].append(f"longer_than_declared={int((ratio - 1) * 100)}%")
    elif ratio > DURATION_WARN_RATIO:
        result["status"] = "longer"
        result["warnings"].append(f"longer_than_declared={int((ratio - 1) * 100)}%")
    else:
        result["status"] = "ok"
    return result


def _quality_warnings(
    info: dict[str, Any],
    declared_seconds: int = 0,
    required_seconds: int = 0,
) -> list[str]:
    """把探测结果里「值得注意但不必判失败」的事实列出来。"""
    warnings: list[str] = []
    if info.get("has_audio") is False:
        warnings.append("no_audio_stream")
    timing = info.get("av_timing") if isinstance(info.get("av_timing"), dict) else {}
    gap = timing.get("duration_gap_seconds")
    duration = info.get("duration") or 0
    if isinstance(gap, (int, float)) and duration:
        if abs(gap) > 1.0 and abs(gap) / float(duration) > 0.02:
            warnings.append("stream_duration_mismatch")
    fit = evaluate_duration_fit(duration, declared_seconds, required_seconds)
    for entry in fit["warnings"]:
        if entry not in warnings:
            warnings.append(entry)
    return warnings


def _backfill_probed_durations(
    markdown_path: Path,
    filled_by_url: dict[str, int],
    emit: Callable[[str], None] | None = None,
) -> dict[str, int]:
    """把探到的真实片长写回「进度卡 + task_config.video_tasks」。

    只补 ``video_duration_seconds <= 0`` 的卡，已有声明一律不动；探不到的
    不会进 ``filled_by_url``，这里也不补。永不抛异常——写回失败不能反过来
    把一次成功的下载/体检判成失败，只记一条日志。
    """
    result = {"progress_updated": 0, "task_config_updated": 0}
    if not filled_by_url:
        return result
    try:
        from learning import duration_backfill

        task_config_path = duration_backfill.resolve_task_config_path(Path(markdown_path))
        result["task_config_updated"] = duration_backfill.patch_task_config_durations(
            task_config_path, filled_by_url
        )
    except Exception as exc:  # noqa: BLE001 - 写回失败只记日志
        if emit is not None:
            emit(f"片长写回任务配置失败：{exc}")
    try:
        progress = progress_store.load_progress()
        courses = progress.get("courses") if isinstance(progress.get("courses"), dict) else {}
        course_key = course_adoption.resolve_course_key(courses, Path(markdown_path).resolve())
        course = courses.get(course_key)
        if not isinstance(course, dict):
            return result
        raw_items = course.get("items")
        items = list(raw_items.values()) if isinstance(raw_items, dict) else list(raw_items or [])
        changed = 0
        for item in items:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "").strip()
            duration = int(filled_by_url.get(url) or 0)
            if duration <= 0:
                continue
            try:
                current = int(float(item.get("video_duration_seconds") or 0))
            except (TypeError, ValueError):
                current = 0
            if current > 0:
                continue
            item["video_duration_seconds"] = duration
            changed += 1
        if changed:
            course["updated_at"] = runtime_utils.now_text()
            progress_store.save_progress(progress)
            result["progress_updated"] = changed
    except Exception as exc:  # noqa: BLE001 - 写回失败只记日志
        if emit is not None:
            emit(f"片长写回课程进度失败：{exc}")
    return result


def _attach_and_store_quality(
    markdown_path: Path,
    completed: list[dict[str, Any]],
    emit: Callable[[str], None],
    declared_by_url: dict[str, tuple[int, int]] | None = None,
) -> dict[str, int]:
    """给本次真正下载成功的条目补媒体检查结果，并写回课程任务记录。

    只探测「这次下载下来的」条目：本地已存在的跳过，避免每次下载都重扫一遍磁盘。
    探测失败也写一条 `probe_failed`，那本身就是要排查的线索。

    探到的真实片长会顺手返回给调用方（``{url: 秒数}``，只含「声明片长 <= 0
    且探到正数」的条目），由调用方统一写回进度卡 + task_config——以前这里
    只写 ``video_quality``，片长永远落不到 ``video_duration_seconds``，
    短片下载完照样按 20 分钟算。
    """
    try:
        from services import douyin_browser_download as media_probe
    except Exception:  # pragma: no cover - 组件缺失时不影响下载主流程
        return {}
    by_url: dict[str, dict[str, Any]] = {}
    filled_by_url: dict[str, int] = {}
    for item in completed:
        if item.get("skipped"):
            continue
        files = [str(path) for path in (item.get("files") or []) if str(path)]
        if not files:
            continue
        video_path = Path(files[0])
        if not video_path.is_file():
            continue
        try:
            info = media_probe.probe_video(video_path)
            declared, required = (declared_by_url or {}).get(str(item.get("url") or ""), (0, 0))
            fit = evaluate_duration_fit(info.get("duration") or 0, declared, required)
            warnings = _quality_warnings(info, declared, required)
            quality = info.get("quality") or {
                "checked_at": runtime_utils.now_text(),
                "result": "ok" if info.get("has_video") else "probe_partial",
                "size": info.get("size"),
                "duration": info.get("duration"),
                "has_video": info.get("has_video"),
                "has_audio": info.get("has_audio"),
                "codec": info.get("codec"),
                "audio_codec": info.get("audio_codec", ""),
                "av_timing": info.get("av_timing") or {},
                "warnings": warnings,
            }
            quality["declared_duration_seconds"] = int(declared)
            quality["duration_fit"] = fit
            if declared <= 0:
                # 没声明片长的卡：探到的就是唯一真实片长，记下来给调用方写回。
                try:
                    probed_seconds = int(float(info.get("duration") or 0))
                except (TypeError, ValueError):
                    probed_seconds = 0
                if probed_seconds > 0:
                    item_url = str(item.get("url") or "").strip()
                    if item_url:
                        filled_by_url[item_url] = probed_seconds
                        item["probed_duration_seconds"] = probed_seconds
        except Exception as exc:  # noqa: BLE001 - 探测失败不能影响下载结果
            quality = {
                "checked_at": runtime_utils.now_text(),
                "result": "probe_failed",
                "error": str(exc),
                "warnings": [],
            }
        quality["download_engine"] = str(item.get("engine") or "")
        quality["source_files"] = files[:3]
        item["quality"] = quality
        url = str(item.get("url") or "")
        if url:
            by_url[url] = quality
    if not by_url:
        return filled_by_url
    try:
        written = progress_store.record_video_quality(markdown_path, by_url)
    except Exception as exc:  # noqa: BLE001
        emit(f"下载质量记录未写入课程任务记录：{exc}")
        return filled_by_url
    if written:
        emit(f"已把 {written} 条媒体检查结果写入课程任务记录。")
    return filled_by_url


def cleanup_course_download_partials(download_dir: str | Path) -> dict[str, Any]:
    """清理入口：扫描课程下载目录，删除多候选切换残留的分片。

    - ``.part.alt*`` 一律删除（多候选的落选分片，没有续传价值）；
    - 规范 ``.mp4.part``：最终 ``.mp4`` 已存在且非空时当作陈旧残留删掉，
      最终 ``.mp4`` 不在时保留（下次重试可断点续传）；
    - 已完成的 ``.mp4``、``task.json``、作业记录和学习进度文件绝不动。
    返回 {"deleted": [...], "freed_bytes": n, "scanned": n}。
    供界面「清理残留分片」按钮与下载前自检调用。
    """
    root = Path(download_dir).expanduser()
    deleted: list[str] = []
    freed = 0
    scanned = 0
    if not root.exists():
        return {"deleted": deleted, "freed_bytes": 0, "scanned": 0}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        scanned += 1
        suffixes = {suffix.lower() for suffix in path.suffixes}
        if not (suffixes & {".part", ".tmp", ".download", ".ytdl"}):
            continue
        # 规范 .part 断点续传文件：如果同名最终 .mp4 已存在且非空，说明下载已完成，
        # 这个 .part 是陈旧残留；否则保留（下次重试可续传）。
        if path.name.endswith(".mp4.part") and not path.name.startswith("."):
            final = path.with_name(path.name[: -len(".part")])
            if final.is_file() and final.stat().st_size >= 1024:
                pass  # 成品已在，.part 是残留，继续删
            else:
                continue  # 成品不在，保留 .part 供断点续传
        try:
            size = path.stat().st_size
            path.unlink()
            deleted.append(str(path))
            freed += size
        except OSError:
            continue
    return {"deleted": deleted, "freed_bytes": freed, "scanned": scanned}


def _download_selection(info: dict[str, Any] | None) -> dict[str, Any]:
    """Describe the format yt-dlp actually downloaded ({} when unknown).

    ``requested_downloads[0]`` is the downloaded format; fall back to the
    info dict's own top-level format fields (yt-dlp merges the selected
    format into the info dict for single-format downloads).
    """
    selected: dict[str, Any] = {}
    downloads = (info or {}).get("requested_downloads")
    if isinstance(downloads, list) and downloads and isinstance(downloads[0], dict):
        selected = downloads[0]
    elif isinstance(info, dict):
        selected = info
    try:
        height = int(selected.get("height") or 0)
    except (TypeError, ValueError):
        height = 0
    if height <= 0:
        return {}
    try:
        width = int(selected.get("width") or 0)
    except (TypeError, ValueError):
        width = 0
    return {
        "format_id": str(selected.get("format_id") or ""),
        "height": height,
        "width": width,
        "ext": str(selected.get("ext") or ""),
        "resolution": str(selected.get("resolution") or ""),
    }


def download_learning_videos(
    markdown_path: Path,
    *,
    course: dict[str, Any],
    markdown_video_items: list[dict[str, Any]],
    day_key: str,
    cookies_from_browser: str = "",
    cookies_file: str | Path | None = None,
    download_douyin: bool = True,

    progress_callback: ProgressCallback | None = None,

    max_workers: int | None = None,

    force_redownload: bool = False,
    only_urls: list[str] | None = None,
) -> dict[str, Any]:

    markdown_path = Path(markdown_path).resolve()
    if not markdown_path.exists():
        return {"ok": False, "error": f"md 文件不存在：{markdown_path}"}
    if markdown_path.suffix.lower() not in {".md", ".markdown"}:
        return {"ok": False, "error": "请选择 .md 或 .markdown 文件。"}

    normalized_day = video_items.day_key(day_key, safe_filename=runtime_utils.safe_filename)
    selected_items = _filter_learning_items_by_day(markdown_video_items, normalized_day)
    selected_items = filter_cleanup_protected_video_items(course, selected_items)
    if only_urls:
        wanted = {str(url).strip() for url in only_urls if str(url).strip()}
        selected_items = [entry for entry in selected_items if str(entry.get("url") or "").strip() in wanted]
    links = [str(item["url"]) for item in selected_items]
    if not links:
        scope = video_items.day_label(normalized_day)
        return {
            "ok": False,
            "no_video_links": True,
            "summary": f"{scope}没有需要下载的视频，已跳过。",
            "error": f"没有在 md 文件中识别到{scope}的抖音或 B 站视频链接。",
            "supported_hosts": ["bilibili.com", "b23.tv", "douyin.com", "iesdouyin.com"],
        }

    cookies_from_browser = str(cookies_from_browser or "").strip().lower()
    if cookies_from_browser not in {"", "edge", "chrome"}:
        return {
            "ok": False,
            "links": links,
            "error": "浏览器登录信息选项无效。",
            "suggestion": "请选择：不使用、Edge 或 Chrome。",
        }
    cookies_file_path: Path | None = None
    if cookies_file:
        cookies_file_path = Path(str(cookies_file)).expanduser().resolve()
        if not cookies_file_path.exists():
            return {
                "ok": False,
                "links": links,
                "error": f"登录信息文件不存在：{cookies_file_path}",
                "suggestion": "请重新选择正确的登录信息文件。",
            }
        if not cookies_file_path.is_file():
            return {
                "ok": False,
                "links": links,
                "error": f"登录信息路径不是文件：{cookies_file_path}",
                "suggestion": "请选择具体的登录信息文件，而不是文件夹。",
            }

    if force_redownload:
        # 只在需要时带 keyword：老测试把这一层 monkeypatch 成 4 位置参数的 lambda。
        pending_items = pending_download_items(
            markdown_path, course, selected_items, normalized_day, force_redownload=True
        )
    else:
        pending_items = pending_download_items(markdown_path, course, selected_items, normalized_day)
    # 注意：下载池跑的是 selected_items，而 pending_items 会排除已耗尽
    # （失败满 3 次）与已有本地文件的条目；只按 pending 判断时，一批里
    # 仅剩耗尽的非抖音条目会让 yt_dlp 不被导入，逐条分支误报
    # “视频下载组件没有准备好。”（2026-12-03 陈钰莹 39 集 6 失败复现）。
    # pending_items 的计算保留：老测试把 pending_download_items 这一层
    # monkeypatch 成 4 位置参数的 lambda。
    has_non_douyin_links = any(not is_douyin_url(str(item["url"])) for item in selected_items)
    yt_dlp = None
    if has_non_douyin_links:
        downloader_status = check_downloader_available()
        if not downloader_status.get("ok"):
            return {"ok": False, "links": links, **downloader_status}
        import yt_dlp as yt_dlp_module  # type: ignore

        yt_dlp = yt_dlp_module

    download_dir = course_download_dir(markdown_path, course)
    download_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    # 本批下载中探到的真实片长（只含「声明 <= 0 且探到正数」的卡）：_process_item
    # 在线程池里往这里记，整批跑完后统一写回进度卡 + task_config。
    probed_durations_by_url: dict[str, int] = {}
    existing_items_by_url = {str(item.get("url", "")): item for item in course.get("items", [])}

    progress_lock = threading.RLock()  # 可重入：emit 内部/一次提示逻辑会再次获取
    cookie_notice = {"shown": False}

    def emit(message: str) -> None:
        with progress_lock:
            _append_learning_download_log(download_dir, message)
            if progress_callback:
                progress_callback(message)

    concurrency = _douyin_course_concurrency(max_workers)

    def _process_item(index: int, video_item: dict[str, Any]) -> None:
        url = str(video_item["url"])
        item_day_key = str(video_item.get("day_key") or video_items.LEARNING_UNDATED_DAY_KEY)
        day_label = str(video_item.get("day_label") or video_items.day_label(item_day_key))
        course_item = existing_items_by_url.get(url, {})
        task_dir = learning_task_dir(download_dir, video_item, course_item, index)
        task_dir.mkdir(parents=True, exist_ok=True)
        # 先清历史残留：否则下面 existing_local_files_for_item 会把它当成
        # 「本地已有视频」直接跳过下载，残留永远留着，学生永远没声音。
        _quarantine_media_artifacts(task_dir, download_dir, emit)
        # 再清上次多候选切换留下的 .part.alt* 分片（落选候选的残留，没有续传
        # 价值；规范 .part 断点续传文件不动）。只删本任务目录的，不碰成品。
        stale_parts = douyin_service.cleanup_stale_candidate_parts(task_dir)
        if stale_parts:
            emit(f"[{index}/{len(selected_items)}] 已清理上次残留的候选分片 {len(stale_parts)} 个。")
        existing_files = existing_local_files_for_item(course_item, task_dir, True)
        if force_redownload and existing_files:
            trash_dir = download_dir / "_trash" / f"{time.strftime('%Y%m%d_%H%M%S')}_force_{task_dir.name[:40]}"
            for raw in existing_files:
                try:
                    trash_dir.mkdir(parents=True, exist_ok=True)
                    Path(raw).replace(trash_dir / Path(raw).name)
                except OSError:
                    continue
            emit(f"[{index}/{len(selected_items)}] 已把旧的本地文件移入 {trash_dir}，开始重新下载。")
            existing_files = []
        if not existing_files:
            inactive_reason = str(course_item.get("inactive_reason") or "")
            if is_persistent_video_inactive_reason(inactive_reason):
                detail = str(course_item.get("inactive_detail") or "")
                suggestion = str(course_item.get("inactive_suggestion") or "")
                try:
                    task_dir.rmdir()
                except OSError:
                    pass
                results.append(
                    {
                        "url": url,
                        "ok": True,
                        "skipped": True,
                        "inactive": True,
                        "skip_reason": inactive_reason,
                        "error": detail or inactive_reason,
                        "detail": detail,
                        "suggestion": suggestion,
                        "attempts": 0,
                        "day_key": item_day_key,
                        "day_label": day_label,
                        "task_dir": str(task_dir),
                        "files": [],
                    }
                )
                emit(f"[{index}/{len(selected_items)}] {day_label} 已标记为不可下载，跳过重试。")
                return
        if existing_files:
            emit(f"[{index}/{len(selected_items)}] {day_label} 本地已存在，跳过下载：{existing_files[0]}")
            results.append(
                {
                    "url": url,
                    "ok": True,
                    "skipped": True,
                    "skip_reason": "local_exists",
                    "title": "",
                    "day_key": item_day_key,
                    "day_label": day_label,
                    "task_dir": str(task_dir),
                    "files": existing_files,
                }
            )
            return
        emit(f"[{index}/{len(selected_items)}] {day_label} 开始下载：{url}")

        if is_douyin_url(url):
            if not download_douyin:
                # The web desktop plays Douyin through the monitored online player.  Treating
                # a missing cookie as a download failure made every mixed course look broken,
                # even though this item is intentionally consumed online.
                try:
                    task_dir.rmdir()
                except OSError:
                    pass
                results.append(
                    {
                        "url": url,
                        "ok": True,
                        "skipped": True,
                        "skip_reason": "online_stream",
                        "engine": "online-player",
                        "title": str(video_item.get("title") or ""),
                        "day_key": item_day_key,
                        "day_label": day_label,
                        "task_dir": str(task_dir),
                        "files": [],
                        "attempts": 0,
                    }
                )
                emit(f"[{index}/{len(selected_items)}] {day_label} 使用在线播放监控，无需下载。")
                return
            emit(f"[{index}/{len(selected_items)}] 正在解析抖音真实视频地址...")
            cookie_info = _load_cookie_info_cached(cookies_file_path, cookies_from_browser)
            cookies = cookie_info.get("cookies") if isinstance(cookie_info.get("cookies"), dict) else {}
            cookie_source = str(cookie_info.get("source") or cookies_file_path or douyin_service.DOUYIN_COOKIES_PATH)
            cookie_errors = [str(item) for item in cookie_info.get("errors") or []]
            valid_cookies, missing_cookies = validate_douyin_cookies(cookies)
            if not valid_cookies:
                with progress_lock:
                    if not cookie_notice["shown"]:
                        cookie_notice["shown"] = True
                        emit(f"[{index}/{len(selected_items)}] 未读到完整登录状态，正在尝试无 Cookie 的公开浏览器下载…（本批只提示一次）")
                public_result = download_douyin_via_public_browser(
                    url,
                    task_dir,
                    lambda message, prefix=f"[{index}/{len(selected_items)}] ": emit(prefix + message),
                )
                if public_result.get("ok"):
                    files = [
                        str(Path(path).resolve())
                        for path in public_result.get("files", [])
                        if Path(path).is_file() and Path(path).suffix.lower() in VIDEO_MEDIA_EXTENSIONS
                    ]
                    if files:
                        results.append({
                            "url": url,
                            "ok": True,
                            "engine": "douyin-public-browser",
                            "title": public_result.get("title", ""),
                            "resolved_url": public_result.get("resolved_url", url),
                            "day_key": item_day_key,
                            "day_label": day_label,
                            "task_dir": str(task_dir),
                            "files": files,
                            "attempts": public_result.get("attempts", 1),
                        })
                        emit(f"[{index}/{len(selected_items)}] 抖音视频已通过公开浏览器下载并校验。")
                        return
                suggestion = "请先关闭 Edge/Chrome 后点击“下载视频”重试；如果仍不行，再在软件弹出的 Edge 窗口登录抖音一次。"
                detail = f"缺少登录信息：{', '.join(missing_cookies)}；来源：{cookie_source}"
                if cookie_errors:
                    detail += "；浏览器读取失败：" + " | ".join(cookie_errors[:3])
                if public_result.get("detail"):
                    detail += "；公开浏览器回退：" + str(public_result.get("detail"))
                # v0.7.14 D2：公开浏览器已给出具体错误码（校验/解析/失效等）时，不得一律报“登录状态不完整”。
                public_code = str(public_result.get("error_code") or "")
                if public_code in {"VIDEO_GONE", "NON_VIDEO_WORK"}:
                    # v0.7.14：图文/音乐作品没有视频流，属于“不适用”而不是下载失败；
                    # 明确跳过，避免 200 卡里的图文条目永远失败并掩盖真实成功率。
                    try:
                        task_dir.rmdir()
                    except OSError:
                        pass
                    results.append({
                        "url": url, "ok": True, "skipped": True, "inactive": True,
                        "skip_reason": "non_video_work", "error_code": public_code,
                        "engine": "douyin-downloader",
                        "error": str(public_result.get("error") or "该作品是图文/音乐作品，没有可下载视频。"),
                        "detail": str(public_result.get("detail") or "")[:300],
                        "suggestion": str(public_result.get("suggestion") or "该作品为图文/音乐内容，无法下载为视频。"),
                        "day_key": item_day_key, "day_label": day_label,
                        "task_dir": str(task_dir), "files": [], "attempts": 0,
                    })
                    emit(f"[{index}/{len(selected_items)}] 跳过：该作品是图文/音乐作品，没有可下载视频。")
                    return
                if public_result.get("retryable"):
                    # 可重试失败（ENGINE_BROKEN / PARSE_FAILED / 超时等）：公开浏览器
                    # 已尽力，换 yt-dlp 再试一次；仍失败则保持原错误分类不变。
                    emit(f"[{index}/{len(selected_items)}] 公开浏览器失败（{public_code}），正在尝试 yt-dlp 回退…")
                    ytdlp_result = _download_douyin_via_ytdlp_fallback(
                        url,
                        task_dir,
                        lambda message, prefix=f"[{index}/{len(selected_items)}] ": emit(prefix + message),
                    )
                    if ytdlp_result is not None:
                        ytdlp_files = [
                            str(Path(path).resolve())
                            for path in ytdlp_result.get("files", [])
                            if Path(path).is_file() and Path(path).suffix.lower() in VIDEO_MEDIA_EXTENSIONS
                        ]
                        if ytdlp_files:
                            results.append({
                                "url": url,
                                "ok": True,
                                "engine": "douyin-yt-dlp-fallback",
                                "title": ytdlp_result.get("title", ""),
                                "resolved_url": ytdlp_result.get("resolved_url", url),
                                "day_key": item_day_key,
                                "day_label": day_label,
                                "task_dir": str(task_dir),
                                "files": ytdlp_files,
                                "attempts": ytdlp_result.get("attempts", 1),
                            })
                            emit(f"[{index}/{len(selected_items)}] 抖音视频已通过 yt-dlp 回退下载。")
                            return
                    emit(f"[{index}/{len(selected_items)}] yt-dlp 回退也失败，保持原错误分类。")
                specific_failure = bool(public_code) and public_code not in {"AUTH_REQUIRED", "COOKIE_REQUIRED"}
                if specific_failure:
                    error_text = str(public_result.get("error") or "抖音公开浏览器下载失败。")
                    error_suggestion = str(public_result.get("suggestion") or suggestion)
                    failure_reason = "public_browser_download_failed"
                    error_code = public_code
                else:
                    error_text = "抖音登录状态不完整，无法稳定下载。"
                    error_suggestion = suggestion
                    failure_reason = "cookie_missing"
                    error_code = _douyin_external_error_code("cookie_missing")
                results.append(
                    {
                        "url": url,
                        "ok": False,
                        "engine": "douyin-downloader",
                        "error": error_text,
                        "detail": detail,
                        "suggestion": error_suggestion,
                        "failure_reason": failure_reason,
                        "error_code": error_code,
                        "day_key": item_day_key,
                        "day_label": day_label,
                        "task_dir": str(task_dir),
                    }
                )
                emit(f"[{index}/{len(selected_items)}] 下载失败：{error_text} 建议：{error_suggestion}")
                return
            emit(f"[{index}/{len(selected_items)}] 正在检查抖音登录状态是否可用...")
            ready = verify_douyin_download_ready(url, cookies)
            if not ready.get("ok"):
                inactive_reason = (
                    "non_video_direct_link"
                    if ready.get("non_video_direct_link")
                    else str(ready.get("failure_reason") or "")
                )
                if not is_non_retryable_video_inactive_reason(inactive_reason):
                    emit(f"[{index}/{len(selected_items)}] 旧抖音详情接口不可用，正在尝试公开浏览器回退…")
                    public_result = download_douyin_via_public_browser(
                        url,
                        task_dir,
                        lambda message, prefix=f"[{index}/{len(selected_items)}] ": emit(prefix + message),
                    )
                    if public_result.get("ok"):
                        files = [
                            str(Path(path).resolve())
                            for path in public_result.get("files", [])
                            if Path(path).is_file() and Path(path).suffix.lower() in VIDEO_MEDIA_EXTENSIONS
                        ]
                        if files:
                            results.append({
                                "url": url,
                                "ok": True,
                                "engine": "douyin-public-browser",
                                "title": public_result.get("title", ""),
                                "resolved_url": public_result.get("resolved_url", url),
                                "day_key": item_day_key,
                                "day_label": day_label,
                                "task_dir": str(task_dir),
                                "files": files,
                                "attempts": public_result.get("attempts", 1),
                            })
                            emit(f"[{index}/{len(selected_items)}] 抖音视频已通过公开浏览器下载并校验。")
                            return
                if is_non_retryable_video_inactive_reason(inactive_reason):
                    try:
                        task_dir.rmdir()
                    except OSError:
                        pass
                    results.append(
                        {
                            "url": url,
                            "ok": True,
                            "skipped": True,
                            "inactive": True,
                            "skip_reason": inactive_reason,
                            "engine": "douyin-downloader",
                            "error": ready.get("error", ""),
                            "detail": ready.get("detail", ""),
                            "suggestion": ready.get("suggestion", ""),
                            "attempts": 0,
                            "day_key": item_day_key,
                            "day_label": day_label,
                            "task_dir": str(task_dir),
                            "files": [],
                        }
                    )
                    emit(f"[{index}/{len(selected_items)}] 视频失效，已跳过并继续处理后续视频。")
                    return
                results.append(
                    {
                        "url": url,
                        "ok": False,
                        "engine": "douyin-downloader",
                        "error": ready.get("error", "抖音视频下载前检查失败。"),
                        "detail": ready.get("detail", ""),
                        "suggestion": ready.get("suggestion", "请重新登录抖音后重试。"),
                        "needs_douyin_cookie_refresh": bool(ready.get("needs_cookie_refresh")),
                        "failure_reason": str(ready.get("failure_reason") or "download_failed"),
                        "error_code": _douyin_external_error_code(ready.get("failure_reason")),
                        "resolved_url": ready.get("download_url", ""),
                        "day_key": item_day_key,
                        "day_label": day_label,
                        "task_dir": str(task_dir),
                    }
                )
                emit(f"[{index}/{len(selected_items)}] 下载失败：{ready.get('error', '抖音视频下载前检查失败。')} 建议：{ready.get('suggestion', '请重新登录抖音后重试。')}")
                return
            download_url = str(ready.get("download_url") or url)
            emit(f"[{index}/{len(selected_items)}] 正在下载抖音视频，登录信息来源：{cookie_source}")
            douyin_result = download_douyin_learning_item(
                download_url,
                task_dir,
                cookies,
                lambda message, prefix=f"[{index}/{len(selected_items)}] ": emit(prefix + message),
                max_attempts=2,
            )
            if douyin_result.get("ok"):
                files = [
                    str(Path(path).resolve())
                    for path in douyin_result.get("files", [])
                    if Path(path).is_file() and Path(path).suffix.lower() in VIDEO_MEDIA_EXTENSIONS
                ]
                if not files:
                    files = [str(path) for path in _collect_video_files_under(task_dir)]
                if files:
                    results.append(
                        {
                            "url": url,
                            "ok": True,
                            "engine": "douyin-downloader",
                            "title": douyin_result.get("title", ""),
                            "resolved_url": download_url,
                            "day_key": item_day_key,
                            "day_label": day_label,
                            "task_dir": str(task_dir),
                            "files": files,
                            "attempts": douyin_result.get("attempts", 1),
                        }
                    )
                    for file_path in files:
                        emit(f"[{index}/{len(selected_items)}] 已保存：{file_path}")
                else:
                    results.append(
                        {
                            "url": url,
                            "ok": False,
                            "engine": "douyin-downloader",
                            "error": "下载器返回成功，但任务目录中没有视频文件。",
                            "detail": "下载结果未生成可播放的视频文件。",
                            "suggestion": "请检查网络和登录状态后重试；如果多次失败，请更换视频链接。",
                            "failure_reason": "no_video_file",
                            "retryable": True,
                            "day_key": item_day_key,
                            "day_label": day_label,
                            "task_dir": str(task_dir),
                            "files": [],
                        }
                    )
                    emit(f"[{index}/{len(selected_items)}] 下载失败：下载器返回成功，但没有生成视频文件。")
            else:
                if douyin_result.get("non_video_direct_link"):
                    results.append(
                        {
                            "url": url,
                            "ok": True,
                            "skipped": True,
                            "inactive": True,
                            "skip_reason": "non_video_direct_link",
                            "engine": "douyin-downloader",
                            "error": douyin_result.get("error", ""),
                            "detail": douyin_result.get("detail", ""),
                            "suggestion": douyin_result.get("suggestion", ""),
                            "attempts": douyin_result.get("attempts", 0),
                            "day_key": item_day_key,
                            "day_label": day_label,
                            "task_dir": str(task_dir),
                            "files": [],
                        }
                    )
                    emit(f"[{index}/{len(selected_items)}] 已跳过：{douyin_result.get('error', '')} 建议：{douyin_result.get('suggestion', '')}")
                    return
                emit(f"[{index}/{len(selected_items)}] 原抖音下载器失败，正在尝试公开浏览器回退…")
                public_result = download_douyin_via_public_browser(
                    url,
                    task_dir,
                    lambda message, prefix=f"[{index}/{len(selected_items)}] ": emit(prefix + message),
                )
                public_files = [
                    str(Path(path).resolve())
                    for path in public_result.get("files", [])
                    if Path(path).is_file() and Path(path).suffix.lower() in VIDEO_MEDIA_EXTENSIONS
                ]
                if public_result.get("ok") and public_files:
                    results.append({
                        "url": url,
                        "ok": True,
                        "engine": "douyin-public-browser",
                        "title": public_result.get("title", ""),
                        "resolved_url": public_result.get("resolved_url", url),
                        "day_key": item_day_key,
                        "day_label": day_label,
                        "task_dir": str(task_dir),
                        "files": public_files,
                        "attempts": public_result.get("attempts", 1),
                    })
                    emit(f"[{index}/{len(selected_items)}] 抖音视频已通过公开浏览器下载并校验。")
                    return
                results.append(
                    {
                        "url": url,
                        "ok": False,
                        "engine": "douyin-downloader",
                        "error": douyin_result.get("error", "抖音视频下载失败。"),
                        "detail": (
                            str(douyin_result.get("detail", ""))
                            + ("；公开浏览器回退：" + str(public_result.get("detail", "")) if public_result.get("detail") else "")
                        ),
                        "suggestion": douyin_result.get("suggestion", "请重新登录抖音后重试。"),
                        "failure_reason": str(douyin_result.get("failure_reason") or "download_failed"),
                        "error_code": (
                            douyin_result.get("error_code")
                            or _douyin_external_error_code(douyin_result.get("failure_reason"))
                            or public_result.get("error_code")
                        ),
                        "retryable": bool(douyin_result.get("retryable", True)),
                        "needs_douyin_cookie_refresh": bool(douyin_result.get("needs_cookie_refresh")),
                        "resolved_url": download_url,
                        "attempts": douyin_result.get("attempts", 1),
                        "day_key": item_day_key,
                        "day_label": day_label,
                        "task_dir": str(task_dir),
                    }
                )
                emit(f"[{index}/{len(selected_items)}] 下载失败：{douyin_result.get('error', '抖音视频下载失败。')} 建议：{douyin_result.get('suggestion', '请重新登录抖音后重试。')}")
            return

        if yt_dlp is None:
            results.append(
                {
                    "url": url,
                    "ok": False,
                    "error": "视频下载组件没有准备好。",
                    "suggestion": "请使用最新版软件重新安装；如果仍失败，请联系老师处理。",
                    "day_key": item_day_key,
                    "day_label": day_label,
                    "task_dir": str(task_dir),
                }
            )
            return

        before_files = {path.resolve() for path in task_dir.rglob("*") if path.is_file()}

        def hook(status: dict[str, Any]) -> None:
            if status.get("status") == "downloading":
                downloaded = int(status.get("downloaded_bytes") or 0)
                total = int(status.get("total_bytes") or status.get("total_bytes_estimate") or 0)
                if total > 0:
                    percent = downloaded / total * 100
                    emit(f"[{index}/{len(selected_items)}] 下载中：{percent:.1f}%")
            elif status.get("status") == "finished":
                emit(f"[{index}/{len(selected_items)}] 下载完成，正在整理文件。")

        ffmpeg_path = bundled_ffmpeg_path()
        ydl_opts = {
            # 最高可用画质，不设高度上限：720p 封顶会让 1080p 源只下到 360p。
            # 合并链（不是裸 "best"）：B 站只有分离的视频流/音频流，没有音视频
            # 合一的格式，裸 "best" 会直接报 "Requested format is not available"；
            # "bv*+ba/b" 在同一链接上能选中 1080P 视频 + 音频并合并。
            # fixture 只有合一格式时，"bv*"/"ba" 无匹配、回落到 "b"，仍是单文件。
            "format": "bv*[vcodec^=avc]+ba[ext=m4a]/bv*+ba/b/best",
            "format_sort": ["res", "vcodec:avc", "ext:mp4:m4a"],
            "outtmpl": str(task_dir / "video.%(ext)s"),
            "proxy": "",  # yt-dlp 的空代理表示直连，包含视频和分片请求。
            "windowsfilenames": True,
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "logger": _YtDlpQuietLogger(),
            "continuedl": True,
            "overwrites": False,
            "merge_output_format": "mp4",
            "concurrent_fragment_downloads": 4,
            "retries": 3,
            "fragment_retries": 3,
            "extractor_retries": 3,
            "file_access_retries": 3,
            "socket_timeout": 30,
            "progress_hooks": [hook],
        }
        if is_bilibili_url(url):
            ydl_opts["http_headers"] = {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/125.0.0.0 Safari/537.36"
                ),
                "Referer": "https://www.bilibili.com/",
                "Origin": "https://www.bilibili.com",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            }
        if ffmpeg_path:
            ydl_opts["ffmpeg_location"] = ffmpeg_path
        if cookies_file_path:
            ydl_opts["cookiefile"] = str(cookies_file_path)
            emit(f"[{index}/{len(selected_items)}] 使用登录信息文件尝试下载：{cookies_file_path}")
        elif cookies_from_browser:
            ydl_opts["cookiesfrombrowser"] = (cookies_from_browser,)
            emit(f"[{index}/{len(selected_items)}] 使用 {cookies_from_browser} 浏览器登录信息尝试下载。")
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=True)
            after_files = {path.resolve() for path in task_dir.rglob("*") if path.is_file()}
            # 顺序有意义：known_files 来自 requested_downloads（yt-dlp 认定的成品），
            # new_files 只是目录差分（可能混入 .f137 分离流）。以前对两者做
            # sorted() 字典序重排，把分离流顶到成品前面，而 file_locator 取列表里
            # 第一个存在的文件 → 学生播到「有画面没声音」。
            new_files = [
                path
                for path in sorted(after_files - before_files)
                if path.suffix.lower() in VIDEO_MEDIA_EXTENSIONS and not _is_media_artifact(path)
            ]
            known_files = [
                Path(path).resolve()
                for path in _collect_downloaded_files(info)
                if Path(path).is_file()
                and Path(path).suffix.lower() in VIDEO_MEDIA_EXTENSIONS
                and not _is_media_artifact(Path(path))
            ]
            files = list(dict.fromkeys([*known_files, *new_files]))
            if not files:
                scan = _collect_video_files_under(task_dir)
                files = [path for path in scan if not _is_media_artifact(path)] or scan
                if files and all(_is_media_artifact(path) for path in files):
                    emit(f"[{index}/{len(selected_items)}] 警告：目录里只有分离流残留，这条视频可能没有声音：{files[0]}")
            if files:
                declared, required = _declared_duration_pair(course_item or video_item)
                probed: dict[str, Any] | None = None
                probed_duration = 0
                if not str((course_item or video_item).get("online_stream_url") or "").strip():
                    try:
                        from services import douyin_browser_download as media_probe

                        probed = media_probe.probe_video(files[0])
                    except Exception:
                        probed = {}
                    try:
                        probed_duration = int(float(probed.get("duration") or 0))
                    except (TypeError, ValueError):
                        probed_duration = 0
                    if declared <= 0 and probed_duration > 0:
                        # 没声明片长的卡：这次下载就是唯一能拿到真实片长的机会，
                        # 先记下来，整批跑完后统一写回进度卡 + task_config。
                        with progress_lock:
                            probed_durations_by_url[url] = probed_duration
                if declared > 0 and probed is not None:
                    fit = evaluate_duration_fit(probed.get("duration") or 0, declared, required)
                    if fit["status"] in {"mismatch", "unreadable"}:
                        # 下到错的分 P / 整片时，文件本身完全正常，只有时长不对。
                        # 这种文件一旦落盘，local_exists 会让它永远不被替换，而播放页
                        # 完成闸门按 video.duration 算 0.85 —— 学生永久卡死且看不出原因。
                        # 所以这里宁可明确报错、把文件移进 _trash 等重试，也不静默留下。
                        trash_dir = download_dir / "_trash" / f"{time.strftime('%Y%m%d_%H%M%S')}_mismatch_{task_dir.name[:40]}"
                        for path in files:
                            try:
                                trash_dir.mkdir(parents=True, exist_ok=True)
                                path.replace(trash_dir / path.name)
                            except OSError:
                                continue
                        results.append(
                            {
                                "url": url,
                                "ok": False,
                                "error": "视频文件时长与课程声明不一致，可能是把整条多 P 视频下了下来或下错了分 P。",
                                "error_code": "PART_MISMATCH",
                                "detail": f"文件 {round(float(probed.get('duration') or 0))}s / 声明 {declared}s",
                                "suggestion": "请点「重新下载」重试；若反复出现，请把这条反馈给老师（视频链接可能变了）。",
                                "retryable": True,
                                "day_key": item_day_key,
                                "day_label": day_label,
                                "task_dir": str(task_dir),
                                "files": [],
                            }
                        )
                        emit(f"[{index}/{len(selected_items)}] 下载的分 P 与声明时长不符，已移入 {trash_dir} 等待重试。")
                        return
                selection = _download_selection(info)
                if not selection.get("height"):
                    # yt-dlp 没给出选中格式时，用刚探到的文件信息兜底。
                    try:
                        probed_height = int(float((probed or {}).get("height") or 0))
                    except (TypeError, ValueError):
                        probed_height = 0
                    if probed_height > 0:
                        try:
                            probed_width = int(float((probed or {}).get("width") or 0))
                        except (TypeError, ValueError):
                            probed_width = 0
                        selection = {
                            "format_id": str((probed or {}).get("format_id") or ""),
                            "height": probed_height,
                            "width": probed_width,
                            "ext": str((probed or {}).get("ext") or ""),
                        }
                success = {
                    "url": url,
                    "ok": True,
                    "title": (info or {}).get("title", ""),
                    "day_key": item_day_key,
                    "day_label": day_label,
                    "task_dir": str(task_dir),
                    "files": [str(path) for path in files],
                }
                if selection:
                    success["download_selection"] = selection
                if declared <= 0 and probed_duration > 0:
                    success["probed_duration_seconds"] = probed_duration
                results.append(success)
                for file_path in files:
                    emit(f"[{index}/{len(selected_items)}] 已保存：{file_path}")
            else:
                results.append(
                    {
                        "url": url,
                        "ok": False,
                        "error": "下载器返回成功，但任务目录中没有视频文件。",
                        "detail": "下载结果未生成可播放的视频文件。",
                        "suggestion": "请检查网络和登录状态后重试；如果多次失败，请更换视频链接。",
                        "failure_reason": "no_video_file",
                        "retryable": True,
                        "day_key": item_day_key,
                        "day_label": day_label,
                        "task_dir": str(task_dir),
                        "files": [],
                    }
                )
                emit(f"[{index}/{len(selected_items)}] 下载失败：下载器返回成功，但没有生成视频文件。")
        except Exception as exc:
            normalized_error = normalize_video_download_error(url, exc, cookies_from_browser)
            non_retryable_reason = non_retryable_video_failure_reason(url, exc)
            if non_retryable_reason:
                normalized_error = mark_non_retryable_video_failure(normalized_error, non_retryable_reason)
            inactive = bool(normalized_error.get("inactive"))
            results.append(
                {
                    "url": url,
                    "ok": inactive,
                    "skipped": inactive,
                    **normalized_error,
                    "day_key": item_day_key,
                    "day_label": day_label,
                    "attempts": 0 if inactive else 1,
                    "files": [],
                    "task_dir": str(task_dir),
                }
            )
            emit(f"[{index}/{len(selected_items)}] 下载失败：{normalized_error['error']} 建议：{normalized_error['suggestion']}")

    _run_adaptive_download_pool(
        selected_items,
        concurrency,
        _process_item,
        lambda url: next((row for row in reversed(results) if row.get("url") == url), None),
        emit,
    )
    position = {str(item.get("url", "")): index for index, item in enumerate(selected_items, start=1)}
    results.sort(key=lambda row: position.get(str(row.get("url", "")), len(selected_items) + 1))

    failed = [item for item in results if not item.get("ok")]
    skipped = [item for item in results if item.get("skipped")]
    unavailable = [item for item in skipped if item.get("inactive")]
    local_existing = [item for item in skipped if item.get("skip_reason") == "local_exists"]
    other_skipped = [
        item
        for item in skipped
        if not item.get("inactive") and item.get("skip_reason") != "local_exists"
    ]
    online_items = [item for item in skipped if item.get("skip_reason") == "online_stream"]
    # 这一批里有哪些是「已经连续失败到上限、被自动跳过」的：不点名，学生只会看到
    # 「一共 N 个链接，成功 0 个」，然后一直点重试（现场「第 63 条一直在下」）。
    course_items = course.get("items")
    course_items = list(course_items.values()) if isinstance(course_items, dict) else list(course_items or [])
    paused_items = [item for item in course_items if isinstance(item, dict) and is_exhausted_download_attempt(item)]
    completed = [
        item
        for item in results
        if item.get("ok") and (not item.get("skipped") or item.get("skip_reason") == "local_exists")
    ]
    scope_label = video_items.day_label(normalized_day)
    declared_by_url: dict[str, tuple[int, int]] = {}
    for source in (course.get("items"), selected_items):
        raw_entries = source
        if isinstance(raw_entries, dict):
            raw_entries = list(raw_entries.values())
        for entry in raw_entries or []:
            if not isinstance(entry, dict):
                continue
            key = str(entry.get("url") or "").strip()
            if key and key not in declared_by_url:
                declared_by_url[key] = _declared_duration_pair(entry)
    attached_filled = _attach_and_store_quality(markdown_path, completed, emit, declared_by_url)
    # 两处探到的片长合起来一次写回：下载时现探的（本批新下/重下的）+
    # 下载完成后复探的（本地已有的）：只补声明 <= 0 的卡，写进度卡 + task_config。
    merged_filled = dict(attached_filled or {})
    merged_filled.update(probed_durations_by_url)
    if merged_filled:
        backfilled = _backfill_probed_durations(markdown_path, merged_filled, emit)
        if backfilled.get("progress_updated") or backfilled.get("task_config_updated"):
            emit(
                f"已把 {backfilled['progress_updated']} 条探到的片长写回课程进度，"
                f"任务配置更新 {backfilled['task_config_updated']} 条。"
            )
    final_result = {
        "ok": not failed,
        "markdown_path": str(markdown_path),
        "download_dir": str(download_dir),
        "video_index_path": str(download_dir / "video_index.json"),
        "download_log_path": str(download_dir / "download_log.txt"),
        "links": links,
        "day_key": normalized_day,
        "day_label": scope_label,
        "cookies_from_browser": cookies_from_browser,
        "cookies_file": str(cookies_file_path) if cookies_file_path else "",
        "results": results,
        "failed_count": len(failed),
        "failed_urls": [str(item.get("url") or "") for item in failed if str(item.get("url") or "").strip()],
        # ``ok`` 是「整批是否零失败」。学生看到的是 ``ok=false`` 就以为「全都没下成」，
        # 于是点重试又从头扫一遍——这是 P06「只剩几个失败却提示全部重新下载」的来源。
        # 补上 partial / success_count，界面才能说清「已经好了 N 个，只差这 M 个」。
        "partial": bool(failed) and bool(completed or online_items),
        "success_count": len(completed) + len(online_items),
        "skipped_count": len(skipped),
        "downloaded_or_existing_count": len(completed),
        "local_existing_count": len(local_existing),
        "other_skipped_count": len(other_skipped) - len(online_items),
        "online_count": len(online_items),
        "unavailable_count": len(unavailable),
        "unavailable_items": [dict(item) for item in unavailable],
        "submittable_count": len(links) - len(unavailable),
        "retryable": any(bool(item.get("retryable")) for item in failed),
        # 「哪几条再点也没用」必须单独点名：只报「N 个失败」时，学生会一直点重试，
        # 而真正卡住整批的往往就是那一两条永久失效的链接（现场「第 63 条一直在下」）。
        "failure_summary": download_failure_summary(results),
        "paused_failed_count": len(paused_items),
        "suggestion": next(
            (str(item.get("suggestion")) for item in failed if str(item.get("suggestion") or "").strip()),
            (
                f"有 {len(paused_items)} 个视频连续失败多次，已暂停自动重试："
                "换网络或换链接后再试，也可以点那一条的「重下这一条」手动重试。"
                if not failed and paused_items else ""
            ),
        ),
        "summary": (
            f"{scope_label} 共识别 {len(links)} 个链接，成功下载/本地已有 {len(completed)} 个，"
            f"在线播放 {len(online_items)} 个，视频失效 {len(unavailable)} 个，"
            f"其他跳过 {len(other_skipped) - len(online_items)} 个，失败 {len(failed)} 个；"
            f"实际可提交视频 {len(links) - len(unavailable)} 个。"
        ),
    }
    return final_result


def audit_video_quality(
    markdown_path: Path,
    course: dict[str, Any],
    *,
    force_probe: bool = False,
    emit: ProgressCallback | None = None,
) -> dict[str, Any]:
    """全课程体检：逐卡比对「文件时长 vs 卡内声明」，一次性捞出下错分 P / 整片 /
    损坏的卡。不移动任何文件。

    没声明片长的卡，探到的真实片长会顺手写回这张卡的
    ``video_duration_seconds`` + ``task_config.video_tasks``（只补 <= 0 的，
    已有声明不动；探不到留 0）。以前体检只看不写，下载完的卡照样没有片长，
    下次播放又按 20 分钟算——体检是离下载完成最近的复探点，不写就白探了。

    给「诊断」或开机自检挂一个按钮即可。``force_probe`` 目前仅作调用契约保留：
    巡检始终实时探测，不复用 video_quality 缓存（缓存可能正是过期的那份）。
    """
    markdown_path = Path(markdown_path).resolve()
    course = course if isinstance(course, dict) else {}
    raw_items = course.get("items") or {}
    if isinstance(raw_items, dict):
        raw_items = list(raw_items.values())
    report: dict[str, Any] = {
        "checked": 0, "ok": 0, "missing": [], "unreadable": [],
        "longer": [], "mismatch": [], "errors": [],
        "backfilled": 0, "backfilled_task_config": 0,
    }
    filled_by_url: dict[str, int] = {}
    for entry in raw_items:
        if not isinstance(entry, dict) or entry.get("active") is False:
            continue
        url = str(entry.get("url") or "").strip()
        if not url:
            continue
        report["checked"] += 1
        file_path = None
        for raw in entry.get("files") or []:
            candidate = path_context.normalize_runtime_path(str(raw))
            if (
                candidate.is_file()
                and candidate.suffix.lower() in VIDEO_MEDIA_EXTENSIONS
                and not _is_media_artifact(candidate)
            ):
                file_path = candidate
                break
        if file_path is None:
            report["missing"].append({"url": url, "title": entry.get("title", ""),
                                      "task_dir": str(entry.get("task_dir") or "")})
            continue
        declared, required = _declared_duration_pair(entry)
        try:
            from services import douyin_browser_download as media_probe

            probed = media_probe.probe_video(file_path)
        except Exception as exc:  # noqa: BLE001
            report["errors"].append({"url": url, "file": str(file_path), "error": str(exc)[:200]})
            continue
        fit = evaluate_duration_fit(probed.get("duration") or 0, declared, required)
        row = {
            "url": url,
            "title": entry.get("title", ""),
            "file": str(file_path),
            "size": file_path.stat().st_size,
            "declared_seconds": declared,
            "probe_seconds": round(float(probed.get("duration") or 0), 1),
            "ratio": fit["ratio"],
            "has_audio": bool(probed.get("has_audio")),
            "status": fit["status"],
        }
        if fit["status"] == "ok":
            report["ok"] += 1
        elif fit["status"] == "unreadable":
            report["unreadable"].append(row)
        elif fit["status"] in {"mismatch", "stale_cache"}:
            report["mismatch"].append(row)
        else:
            report["longer"].append(row)
        if declared <= 0:
            try:
                probe_seconds = int(float(probed.get("duration") or 0))
            except (TypeError, ValueError):
                probe_seconds = 0
            if probe_seconds > 0:
                entry["video_duration_seconds"] = probe_seconds
                filled_by_url[url] = probe_seconds
        if emit is not None:
            emit(f"体检：{entry.get('title') or url} → {fit['status']} {fit['warnings']}")
    if filled_by_url:
        backfilled = _backfill_probed_durations(markdown_path, filled_by_url, emit)
        report["backfilled"] = int(backfilled.get("progress_updated") or 0)
        report["backfilled_task_config"] = int(backfilled.get("task_config_updated") or 0)
    report["suspect_total"] = len(report["mismatch"]) + len(report["unreadable"])
    return report


_REDOWNLOAD_LOCK = threading.Lock()
_ACTIVE_REDOWNLOADS: set[str] = set()


def _course_and_item_for_key(
    markdown_path: Path, video_key: str
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """按 video_id 或 url 定位 (progress, course, item)。两种 key 都收。

    键的解析统一交给 ``course_adoption.resolve_course_key``：md 改名/换目录后，
    裸键查不到但读取侧已经按正文认领到旧课程，写入侧继续用裸键就会报
    「课程进度不存在」——两边必须同键。
    """
    resolved_md = Path(markdown_path).resolve()
    progress = progress_store.load_progress()
    courses = progress.get("courses") if isinstance(progress.get("courses"), dict) else {}
    course_key = course_adoption.resolve_course_key(courses, resolved_md)
    course = courses.get(course_key)
    if not isinstance(course, dict):
        for candidate_key, candidate in courses.items():
            if not isinstance(candidate, dict):
                continue
            raw = str(candidate.get("markdown_path") or "").strip()
            if raw and Path(raw).resolve() == resolved_md:
                course = candidate
                course_key = str(candidate_key)
                break
    if not isinstance(course, dict):
        raise ValueError("课程进度不存在，请重新导入 md 后再试。")
    key = str(video_key or "").strip()
    items = course.get("items") if isinstance(course.get("items"), dict) else {}
    for video_id, item in items.items():
        if not isinstance(item, dict):
            continue
        if key and key in (str(video_id), str(item.get("url") or "").strip()):
            return progress, course, item
    raise ValueError("没有找到这条视频任务，请刷新课程清单后重试。")


def delete_local_video_files(markdown_path: Path, video_key: str) -> dict[str, Any]:
    """只删除本地视频文件，绝不动作业。

    前端二次确认里承诺了「只会删除下载的视频文件，已经填写的作业答案和草稿都会保留」，
    所以这里只碰 item["files"] 与 task_dir 内的媒体文件，且一律移进 _trash 而不是删除。
    不动：homework 目录、附件、草稿、watch_summary/watch_sessions、completed、
    task.json、以及 video_duration_seconds / watch_required_seconds 等声明值。
    """
    progress, course, item = _course_and_item_for_key(markdown_path, video_key)
    resolved_md = Path(markdown_path).resolve()
    download_dir = course_download_dir(resolved_md, course)
    task_dir_text = str(item.get("task_dir") or "").strip()
    task_dir = path_context.resolve_task_path(task_dir_text) if task_dir_text else None
    candidates: list[Path] = []
    for raw in item.get("files") or []:
        path = path_context.normalize_runtime_path(str(raw))
        if path.is_file():
            candidates.append(path)
    if task_dir is not None and task_dir.is_dir():
        for path in task_dir.rglob("*"):
            if path.is_file() and path.suffix.lower() in VIDEO_MEDIA_EXTENSIONS:
                candidates.append(path)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    trash_dir = download_dir / "_trash" / f"{stamp}_delete_{(task_dir.name if task_dir else 'item')[:40]}"
    deleted: list[str] = []
    freed = 0
    for path in dict.fromkeys(candidates):
        try:
            size = path.stat().st_size
            trash_dir.mkdir(parents=True, exist_ok=True)
            path.replace(trash_dir / path.name)
            deleted.append(str(path))
            freed += size
        except OSError:
            continue
    item["files"] = []
    item.pop("video_quality", None)
    course["updated_at"] = runtime_utils.now_text()
    progress_store.save_progress(progress)
    return {
        "ok": True,
        "deleted": deleted,
        "freed_bytes": freed,
        "freed_text": format_bytes(freed),
        "trash_dir": str(trash_dir) if deleted else "",
        "kept": {
            "homework_files": item.get("homework_files", {}),
            "completed": bool(item.get("completed")),
            "watch_summary": item.get("watch_summary", {}),
        },
    }


def redownload_single_video(
    markdown_path: Path, video_key: str, *, emit: ProgressCallback | None = None
) -> dict[str, Any]:
    """单条重新下载（同步阻塞）。路由层负责丢线程池并立刻返回 started=True。"""
    _progress, course, item = _course_and_item_for_key(markdown_path, video_key)
    url = str(item.get("url") or "").strip()
    if not url:
        return {"ok": False, "error": "这条任务没有视频链接，无法重新下载。", "error_code": "NO_URL"}
    with _REDOWNLOAD_LOCK:
        if url in _ACTIVE_REDOWNLOADS:
            return {"ok": True, "started": False, "already_running": True, "url": url}
        _ACTIVE_REDOWNLOADS.add(url)
    resolved_md = Path(markdown_path).resolve()
    day_key = video_items.day_key(item.get("day_key"), safe_filename=runtime_utils.safe_filename)
    single_item = [
        {
            "url": url,
            "day_key": day_key,
            "day_label": str(item.get("day_label") or video_items.day_label(day_key)),
            "title": str(item.get("title") or ""),
            "video_number": int(item.get("video_number") or item.get("index") or 1),
        }
    ]
    try:
        result = download_learning_videos(
            resolved_md,
            course=course,
            markdown_video_items=single_item,
            day_key=day_key,
            download_douyin=not bool(item.get("inactive_reason")),
            progress_callback=emit,
            force_redownload=True,
            only_urls=[url],
        )
    except Exception as exc:  # noqa: BLE001 - 路由层要的是人话，不是 traceback
        return {"ok": False, "error": f"重新下载失败：{exc}", "error_code": "REDOWNLOAD_FAILED", "url": url}
    finally:
        with _REDOWNLOAD_LOCK:
            _ACTIVE_REDOWNLOADS.discard(url)
    return {
        "ok": bool(result.get("ok")),
        "started": True,
        "url": url,
        "downloaded": int(result.get("downloaded_or_existing_count") or 0),
        "failed_count": int(result.get("failed_count") or 0),
        "detail": result,
    }
