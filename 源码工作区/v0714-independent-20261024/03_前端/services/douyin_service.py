from __future__ import annotations

import asyncio
import base64
import sqlite3
import tempfile
from contextlib import contextmanager
import json
import logging
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse, urlunparse

from storage import path_context


ProgressCallback = Callable[[str], None]


ROOT = path_context.ROOT
DOUYIN_DOWNLOADER_DIR = path_context.VENDOR_DIR / "douyin-downloader"
DOUYIN_COOKIES_PATH = path_context.CONFIG_DIR / "cookies.json"
DOUYIN_BROWSER_PROFILE_DIR = path_context.CONFIG_DIR / "douyin_edge_profile"
DOUYIN_COOKIE_CAPTURE_LOG_PATH = path_context.LOGS_DIR / "douyin_cookie_capture.log"
VIDEO_MEDIA_EXTENSIONS = {
    ".mp4",
    ".mkv",
    ".webm",
    ".flv",
    ".mov",
    ".avi",
    ".m4v",
}
DOUYIN_DOWNLOADER_ASSET_EXTENSIONS = VIDEO_MEDIA_EXTENSIONS | {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".gif",
    ".json",
}
LEARNING_INTERNAL_DOWNLOAD_NAMES = {
    "task.json",
    "task_config.json",
    "video_index.json",
    "video_notes.md",
    "watch_log.json",
    "student_work.json",
    "student_work.md",
    "download_log.txt",
    "download_manifest.jsonl",
}
LEARNING_PARTIAL_DOWNLOAD_EXTENSIONS = {".part", ".tmp", ".download", ".ytdl"}
DOUYIN_REQUIRED_COOKIE_KEYS = {"ttwid", "odin_tt", "passport_csrf_token"}

# 仅凭 ttwid/odin_tt 只能证明是「抖音访客」；出现以下任一键才算登录态。
# 访客态反爬更严、大量作品解析失败，必须在界面上明确提示用户去登录，
# 而不能静默按游客态跑完一整批。
DOUYIN_LOGIN_COOKIE_KEYS = {"passport_csrf_token", "sessionid", "sid_guard", "sid_tt"}
DOUYIN_GUEST_COOKIE_KEYS = {"ttwid", "odin_tt"}


class CookieDatabaseLockedError(RuntimeError):
    """浏览器 Cookie 数据库被占用（浏览器正在运行，库文件被独占锁定）。

    与「没有 Cookie」是两回事：锁定时不要静默按游客态跑，而要明确告诉用户
    关闭浏览器后重试。``browser`` 为来源名（edge/chrome/webview）。
    """

    def __init__(self, browser: str, detail: str = ""):
        self.browser = str(browser or "")
        message = f"{self.browser} 的 Cookie 数据库被浏览器占用，无法读取"
        if detail:
            message += f"：{detail}"
        super().__init__(message + "。请关闭浏览器后重试。")


def detect_douyin_login_state(cookies: dict[str, str] | None) -> str:
    """判定抖音 Cookie 的登录态：logged_in / guest / unknown。

    - logged_in：含 passport_csrf_token 或 sessionid/sid_guard 任一登录键；
    - guest：只有 ttwid/odin_tt 等访客指纹；
    - unknown：空或没有任何抖音键。
    """
    cookies = cookies or {}
    present = {str(k) for k, v in cookies.items() if str(v or "").strip()}
    if present & DOUYIN_LOGIN_COOKIE_KEYS:
        return "logged_in"
    if present & DOUYIN_GUEST_COOKIE_KEYS:
        return "guest"
    return "unknown"


# 浏览器 Cookie 库被锁定时，底层抛出的典型错误文本（yt-dlp 复制库失败、
# sqlite 打开被占用文件、Windows 共享冲突等）。命中即判定为「被占用」，
# 而不是「没有 Cookie」。
_COOKIE_DB_LOCKED_MARKERS = (
    "could not copy",
    "cookie database",
    "database is locked",
    "being used by another process",
    "the process cannot access the file",
    "winerror 32",
    "winerror 5",
    "permission denied",
    "operation not permitted",
)


def _is_cookie_db_locked_error(exc: BaseException) -> bool:
    text = str(exc or "").lower()
    return any(marker in text for marker in _COOKIE_DB_LOCKED_MARKERS)


def _host_matches(host: str, domains: tuple[str, ...]) -> bool:
    return any(host == domain or host.endswith(f".{domain}") for domain in domains)


def _is_douyin_host(host: str) -> bool:
    return _host_matches(host, ("douyin.com", "iesdouyin.com"))


def _douyin_video_url(parsed: Any, video_id: str) -> str:
    host = str(parsed.hostname or "").lower()
    netloc = "www.douyin.com" if host == "v.douyin.com" else parsed.netloc
    return urlunparse(parsed._replace(netloc=netloc, path=f"/video/{video_id}", query="", fragment=""))


def _douyin_video_id_from_path(parts: list[str]) -> str:
    for index, part in enumerate(parts[:-1]):
        if part.lower() == "video" and parts[index + 1].isdigit():
            return parts[index + 1]
    return ""


def _douyin_video_id_from_query(query: str) -> str:
    values = parse_qs(query, keep_blank_values=False)
    for key in ("aweme_id", "awemeId", "modal_id"):
        for value in values.get(key, []):
            if value.isdigit():
                return value
    return ""


def _douyin_video_id_from_url(url: str) -> str:
    try:
        parsed = urlparse(str(url or ""))
    except Exception:
        return ""
    parts = [part for part in parsed.path.split("/") if part]
    return _douyin_video_id_from_path(parts) or _douyin_video_id_from_query(parsed.query)


def resolve_douyin_download_url(url: str) -> tuple[str, str]:
    text = str(url or "").strip()
    if not text:
        return text, ""
    try:
        parsed = urlparse(text)
    except Exception:
        return text, ""
    host = str(parsed.hostname or "").lower()
    if not _is_douyin_host(host):
        return text, ""
    parts = [part for part in parsed.path.split("/") if part]
    path_video_id = _douyin_video_id_from_path(parts)
    if path_video_id:
        if len(parts) >= 2 and parts[0].lower() == "video" and parts[1] == path_video_id:
            return text, ""
        return _douyin_video_url(parsed, path_video_id), "path_video"

    query_video_id = _douyin_video_id_from_query(parsed.query)
    if query_video_id:
        return _douyin_video_url(parsed, query_video_id), "query_video"

    if not parts:
        return text, ""

    candidates = _extract_douyin_video_ids_from_page(text)
    if candidates:
        reason = "non_video_page" if len(candidates) == 1 else "non_video_page_first_candidate"
        return _douyin_video_url(parsed, candidates[0]), reason
    return text, "non_video_unresolved"


def normalize_douyin_download_url(url: str) -> str:
    normalized, _reason = resolve_douyin_download_url(url)
    return normalized


def resolve_douyin_download_target(url: str) -> dict[str, Any]:
    try:
        download_url, resolve_reason = resolve_douyin_download_url(url)
    except Exception as exc:
        return {
            "ok": False, "url": str(url or ""), "download_url": str(url or ""),
            "failure_reason": "temporary_network_error", "retryable": True,
            "error": "抖音分享链接请求失败，尚未确认视频是否有效。",
            "detail": str(exc),
            "suggestion": "请检查网络后点击“下载视频”重试，无需重新解析 md。",
        }
    if resolve_reason == "non_video_unresolved":
        return {
            "ok": False,
            "url": str(url or ""),
            "download_url": download_url,
            "resolve_reason": resolve_reason,
            "failure_reason": "video_link_unresolved", "retryable": True,
            "error": "暂未解析到抖音视频编号，不能据此判断视频失效。",
            "detail": f"此链接不是具体视频链接，或页面里找不到视频 ID：{url}",
            "suggestion": "请稍后点击“下载视频”重试；若持续失败，请确认分享链接指向具体作品。",
        }
    video_id = _douyin_video_id_from_url(download_url)
    if not video_id:
        return {
            "ok": False,
            "url": str(url or ""),
            "download_url": download_url,
            "resolve_reason": resolve_reason,
            "failure_reason": "video_link_unresolved", "retryable": True,
            "error": "暂未解析到抖音视频编号，不能据此判断视频失效。",
            "detail": f"此链接没有解析到可下载的视频编号：{url}",
            "suggestion": "请稍后点击“下载视频”重试；若持续失败，请确认分享链接指向具体作品。",
        }
    return {
        "ok": True,
        "url": str(url or ""),
        "download_url": download_url,
        "resolve_reason": resolve_reason,
        "video_id": video_id,
    }


async def _fetch_douyin_video_detail(video_id: str, cookies: dict[str, str]) -> dict[str, Any] | None:
    with _douyin_downloader_import_context():
        from core.api_client import DouyinAPIClient  # type: ignore

        async with DouyinAPIClient(cookies, proxy="") as api_client:
            return await api_client.get_video_detail(video_id, suppress_error=False)


def _douyin_detail_exception_feedback(exc: Exception) -> tuple[str, str, bool, str]:
    detail = str(exc or "").strip()
    text = f"{exc.__class__.__name__} {detail}".lower()
    if any(marker in text for marker in ("login", "auth", "cookie", "csrf", "401", "403", "登录", "鉴权", "权限")):
        return (
            "抖音登录状态需要刷新。",
            "软件会重新获取抖音登录状态，然后自动重试下载。",
            True,
            "cookie_expired",
        )
    if any(marker in text for marker in ("timeout", "timed out", "connection", "network", "proxy", "ssl", "dns", "连接", "超时", "网络")):
        return (
            "抖音接口暂时无法访问。",
            "请检查网络/代理后重试；如果其他用户也失败，请让老师提供 B 站替代链接。",
            False,
            "temporary_network_error",
        )
    if any(marker in text for marker in ("import", "module", "attributeerror", "typeerror")):
        return (
            "抖音下载组件运行异常。",
            "请关闭软件后重新打开再试；如果仍失败，请把这个错误反馈给维护者。",
            False,
            "downloader_error",
        )
    return (
        "抖音视频详情检查失败。",
        "请稍后重试；如果多次失败，请检查网络或联系维护人员。",
        False,
        "temporary_service_error",
    )


def verify_download_ready(url: str, cookies: dict[str, str]) -> dict[str, Any]:
    target = resolve_douyin_download_target(url)
    if not target.get("ok"):
        return target

    valid_cookies, missing_cookies = validate_cookies(cookies)
    if not valid_cookies:
        return {
            **target,
            "ok": False,
            "needs_cookie_refresh": True,
            "failure_reason": "cookie_missing",
            "cookie_missing": missing_cookies,
            "error": "抖音登录状态不完整，无法稳定下载。",
            "detail": f"缺少登录状态：{', '.join(missing_cookies)}",
            "suggestion": "软件会打开抖音登录窗口，请确认已登录后自动继续下载。",
        }

    try:
        detail = asyncio.run(_fetch_douyin_video_detail(str(target["video_id"]), cookies))
    except Exception as exc:
        error, suggestion, needs_cookie_refresh, failure_reason = _douyin_detail_exception_feedback(exc)
        return {
            **target,
            "ok": False,
            "needs_cookie_refresh": needs_cookie_refresh,
            "failure_reason": failure_reason,
            "error": error,
            "detail": str(exc),
            "suggestion": suggestion,
        }

    if not detail:
        return {
            **target,
            "ok": False,
            "needs_cookie_refresh": False,
            "failure_reason": "video_unavailable",
            "inactive": True,
            "retryable": False,
            "error": "抖音视频已失效或当前不可见。",
            "detail": "抖音没有返回该视频详情；视频可能已删除、下架、设为私密，或当前账号无权查看。",
            "suggestion": "已跳过此视频并继续处理后续视频；如需学习，请让老师更换可正常打开的视频链接。",
        }

    title = str(detail.get("desc") or detail.get("title") or "").strip()
    return {
        **target,
        "ok": True,
        "title": title[:80],
    }


def _extract_douyin_video_ids_from_page(url: str) -> list[str]:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/125.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        },
    )
    # 使用独立 opener，忽略系统/环境代理，不影响 Codex 或其他模块。
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=15) as response:
        final_url = str(response.geturl() or "")
        html = response.read().decode("utf-8", errors="ignore")

    candidates: list[str] = []
    final_url_video_id = _douyin_video_id_from_url(final_url)
    if final_url_video_id:
        candidates.append(final_url_video_id)
    for pattern in (
        r'awemeId["\\]*\s*[:=]\s*["\\]*(\d{10,})',
        r'aweme_id["\\]*\s*[:=]\s*["\\]*(\d{10,})',
        r"/video/(\d{10,})",
    ):
        for value in re.findall(pattern, html):
            if value not in candidates:
                candidates.append(value)
    return candidates


def _cookie_capture_log(message: str) -> None:
    try:
        DOUYIN_COOKIE_CAPTURE_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with DOUYIN_COOKIE_CAPTURE_LOG_PATH.open("a", encoding="utf-8") as file:
            file.write(f"[{timestamp}] {message}\n")
    except Exception:
        pass


def is_learning_download_asset_file(path: Path) -> bool:
    suffix = path.suffix.lower()
    if suffix not in DOUYIN_DOWNLOADER_ASSET_EXTENSIONS:
        return False
    if path.name in LEARNING_INTERNAL_DOWNLOAD_NAMES:
        return False
    if suffix == ".json" and not path.name.endswith("_data.json"):
        return False
    return True


def is_partial_download_file(path: Path) -> bool:
    """是否半成品下载文件。

    注意 ``Path.suffix`` 只取最后一段：``x.mp4.part.alt1`` 的 suffix 是
    ``.alt1``，不在 PARTIAL 集合里。多候选切换产生的 ``.part.alt*`` 残留
    因此逃过了旧清理。改为检查全部后缀段，任一段命中即算半成品。
    """
    return any(suffix.lower() in LEARNING_PARTIAL_DOWNLOAD_EXTENSIONS for suffix in Path(path).suffixes)


def cleanup_new_learning_download_files(task_dir: Path, before_files: set[Path]) -> list[str]:
    deleted: list[str] = []
    if not task_dir.exists():
        return deleted
    for path in sorted((candidate.resolve() for candidate in task_dir.rglob("*") if candidate.is_file()), key=str):
        if path in before_files:
            continue
        suffix = path.suffix.lower()
        is_download_artifact = is_learning_download_asset_file(path) or is_partial_download_file(path)
        if not is_download_artifact or path.name in LEARNING_INTERNAL_DOWNLOAD_NAMES:
            continue
        try:
            path.unlink()
            deleted.append(str(path))
        except OSError:
            pass
    return deleted


def cleanup_stale_candidate_parts(task_dir: Path, video_id: str = "") -> list[str]:
    """删除任务目录里多候选切换残留的 ``.part.alt*`` 分片。

    只删 ``*.mp4.part.alt*``（且 video_id 匹配时只删该视频的），最终 ``.mp4``
    成品、``task.json``、作业记录和规范 ``.part`` 断点续传文件绝不动。
    供下载前清理与「清理残留分片」入口调用。
    """
    deleted: list[str] = []
    if not task_dir.exists():
        return deleted
    for path in sorted(task_dir.rglob("*")):
        if not path.is_file():
            continue
        name = path.name
        if ".part.alt" not in name:
            continue
        if video_id and not name.startswith(f"{video_id}.mp4.part.alt"):
            continue
        try:
            path.unlink()
            deleted.append(str(path))
        except OSError:
            pass
    return deleted


def _parse_cookie_header_text(cookie_text: str) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for part in cookie_text.replace("\n", ";").split(";"):
        if "=" not in part:
            continue
        name, value = part.split("=", 1)
        name = name.strip()
        value = value.strip()
        if name and value:
            cookies[name] = value
    return cookies


def _load_netscape_cookie_file(path: Path) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or (line.startswith("#") and not line.startswith("#HttpOnly_")):
            continue
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_") :]
        columns = line.split("\t")
        if len(columns) < 7:
            continue
        domain, _flag, _cookie_path, _secure, _expires, name, value = columns[:7]
        if "douyin.com" in domain and name and value:
            cookies[name] = value
    return cookies


def load_cookie_dict(cookies_file: str | Path | None = None) -> dict[str, str]:
    path = Path(str(cookies_file)).expanduser() if cookies_file else DOUYIN_COOKIES_PATH
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8", errors="ignore").strip()
    if not text:
        return {}
    try:
        raw = json.loads(text)
        if isinstance(raw, dict):
            return {str(key): str(value) for key, value in raw.items() if value}
    except Exception:
        pass
    cookies = _load_netscape_cookie_file(path)
    if cookies:
        return cookies
    return _parse_cookie_header_text(text)


def load_cookie_dict_from_browser(browser_name: str) -> dict[str, str]:
    browser = str(browser_name or "").strip().lower()
    if browser not in {"edge", "chrome"}:
        return {}
    from yt_dlp.cookies import extract_cookies_from_browser  # type: ignore

    try:
        jar = extract_cookies_from_browser(browser)
    except Exception as exc:
        # 浏览器正在运行时 Cookie 库被独占锁定，yt-dlp 复制库失败。
        # 这不是「没有 Cookie」，必须单独报出来，让上层提示用户关闭浏览器，
        # 而不是静默按游客态跑完一整批。
        if _is_cookie_db_locked_error(exc):
            raise CookieDatabaseLockedError(browser, str(exc)[:200]) from exc
        raise
    cookies: dict[str, str] = {}
    for cookie in jar:
        domain = str(getattr(cookie, "domain", "") or "")
        name = str(getattr(cookie, "name", "") or "")
        value = str(getattr(cookie, "value", "") or "")
        if "douyin.com" in domain and name and value:
            cookies[name] = value
    return cookies


def load_cookie_dict_from_edge_profile(profile_dir: Path) -> dict[str, str]:
    from yt_dlp.cookies import extract_cookies_from_browser  # type: ignore

    jar = extract_cookies_from_browser("edge", profile=str(profile_dir))
    cookies: dict[str, str] = {}
    for cookie in jar:
        domain = str(getattr(cookie, "domain", "") or "")
        name = str(getattr(cookie, "name", "") or "")
        value = str(getattr(cookie, "value", "") or "")
        if "douyin.com" in domain and name and value:
            cookies[name] = value
    return cookies


# ---------------------------------------------------------------------------
# WebView2（应用内嵌浏览器）Cookie 读取：直接读 Chromium Cookie 库。
#
# 只用标准库（sqlite3 + DPAPI），不依赖 yt-dlp：先把库文件复制到临时目录再读，
# 复制失败即判定为「被占用」（浏览器/WebView 正在运行，库被独占锁定），而不是
# 静默返回空。值解密分两档：
# - 无 v10/v11 前缀：老式 DPAPI 直接解密（CryptUnprotectData）；
# - v10/v11 前缀：AES-256-GCM，需 Local State 里的密钥 + cryptography 库；
#   库不可用时该值记为 undecryptable、如实报告，不让整批读取因此失败。
# ---------------------------------------------------------------------------
def _webview2_cookies_paths() -> list[tuple[Path, Path | None]]:
    """候选 (Cookies 库, Local State) 路径：EBWebView/Default 优先，其余 profile 其次。"""
    base = Path(path_context.USER_RUNTIME_DIR) / "web_client_profile" / "EBWebView"
    candidates: list[tuple[Path, Path | None]] = []
    for profile in [base / "Default", *sorted(base.glob("*"))]:
        cookies_db = profile / "Network" / "Cookies"
        local_state = base / "Local State"
        if cookies_db not in [c[0] for c in candidates]:
            candidates.append((cookies_db, local_state if local_state.exists() else None))
    return candidates


def _dpapi_unprotect(data: bytes) -> bytes | None:
    """Windows DPAPI 解密；非 Windows 或失败返回 None。"""
    if os.name != "nt" or not data:
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

        crypt32 = ctypes.windll.crypt32
        blob_in = DATA_BLOB(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_char)))
        blob_out = DATA_BLOB()
        if not crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
            return None
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(blob_out.pbData)
    except Exception:
        return None


def _chromium_cookie_key(local_state_path: Path | None) -> bytes | None:
    """从 Local State 读 os_crypt.encrypted_key 并 DPAPI 解密出 AES 密钥。"""
    if local_state_path is None or not local_state_path.exists():
        return None
    try:
        raw = json.loads(local_state_path.read_text(encoding="utf-8", errors="ignore"))
        encrypted_key = base64.b64decode(str(raw.get("os_crypt", {}).get("encrypted_key") or ""))
    except Exception:
        return None
    if not encrypted_key.startswith(b"DPAPI"):
        return None
    return _dpapi_unprotect(encrypted_key[5:])


def _decrypt_chromium_cookie_value(encrypted_value: bytes, key: bytes | None) -> str | None:
    """解密一条 Chromium Cookie 值；解不出返回 None（不抛异常）。"""
    if not encrypted_value:
        return None
    if encrypted_value[:3] in (b"v10", b"v11"):
        if key is None:
            return None
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # type: ignore
        except Exception:
            return None
        try:
            nonce, ciphertext = encrypted_value[3:15], encrypted_value[15:]
            return AESGCM(key).decrypt(nonce, ciphertext, None).decode("utf-8", errors="replace")
        except Exception:
            return None
    plain = _dpapi_unprotect(encrypted_value)
    if plain is None:
        return None
    return plain.decode("utf-8", errors="replace")


def _read_chromium_cookies_db(
    cookies_db_path: Path, local_state_path: Path | None
) -> dict[str, Any]:
    """读一个 Chromium Cookie 库的 douyin.com 记录。

    返回 {"cookies": {...}, "undecryptable": [name...], "error": str|None}。
    库文件被占用导致复制失败时抛 CookieDatabaseLockedError。
    """
    if not cookies_db_path.exists():
        return {"cookies": {}, "undecryptable": [], "error": "Cookie 库不存在"}
    tmp_path: Path | None = None
    try:
        try:
            handle, tmp_name = tempfile.mkstemp(prefix="studycheck-cookies-", suffix=".db")
            os.close(handle)
            tmp_path = Path(tmp_name)
            import shutil

            shutil.copyfile(cookies_db_path, tmp_path)
        except PermissionError as exc:
            raise CookieDatabaseLockedError("webview", f"复制 {cookies_db_path} 失败：{exc}") from exc
        except OSError as exc:
            if _is_cookie_db_locked_error(exc):
                raise CookieDatabaseLockedError("webview", f"复制 {cookies_db_path} 失败：{exc}") from exc
            return {"cookies": {}, "undecryptable": [], "error": f"复制 Cookie 库失败：{exc}"}
        key = _chromium_cookie_key(local_state_path)
        cookies: dict[str, str] = {}
        undecryptable: list[str] = []
        try:
            conn = sqlite3.connect(f"file:{tmp_path}?mode=ro", uri=True)
            try:
                rows = conn.execute(
                    "SELECT host_key, name, encrypted_value FROM cookies "
                    "WHERE host_key LIKE '%douyin.com%'"
                ).fetchall()
            finally:
                conn.close()
        except sqlite3.Error as exc:
            return {"cookies": {}, "undecryptable": [], "error": f"读取 Cookie 库失败：{exc}"}
        for host_key, name, encrypted_value in rows:
            if not name:
                continue
            raw = encrypted_value if isinstance(encrypted_value, bytes) else str(encrypted_value or "").encode("utf-8", errors="ignore")
            value = _decrypt_chromium_cookie_value(raw, key)
            if value:
                cookies[str(name)] = value
            else:
                undecryptable.append(str(name))
        return {"cookies": cookies, "undecryptable": undecryptable, "error": None}
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def load_cookie_dict_from_webview() -> dict[str, str]:
    """从应用内嵌 WebView2 的 Cookie 库读抖音 Cookie。

    库被占用时抛 CookieDatabaseLockedError；没有库/没有抖音记录返回 {}。
    v10 加密值在 cryptography 库不可用时解不出，会被跳过（不抛异常）。
    """
    errors: list[str] = []
    for cookies_db, local_state in _webview2_cookies_paths():
        if not cookies_db.exists():
            continue
        result = _read_chromium_cookies_db(cookies_db, local_state)
        if result.get("error"):
            errors.append(str(result["error"]))
            continue
        cookies = result.get("cookies") or {}
        if cookies:
            return dict(cookies)
    if errors and any("占用" in err for err in errors):
        raise CookieDatabaseLockedError("webview", "；".join(errors[:2]))
    return {}


def _find_free_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _read_json_url(url: str, timeout: float = 2.0) -> Any:
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8", errors="replace"))


def _powershell_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _cookie_capture_edge_process_ids(debug_port: int | None, profile_dir: Path | None) -> list[int]:
    if os.name != "nt":
        return []
    profile = str(profile_dir or "")
    port = str(debug_port or "")
    if not profile and not port:
        return []
    script = f"""
$profile = {_powershell_quote(profile)}
$port = {_powershell_quote(port)}
Get-CimInstance Win32_Process -Filter "Name = 'msedge.exe'" |
  Where-Object {{
    ($profile -and $_.CommandLine -like "*--user-data-dir=$profile*") -or
    ($port -and $_.CommandLine -like "*--remote-debugging-port=$port*")
  }} |
  ForEach-Object {{ $_.ProcessId }}
"""
    creationflags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            creationflags=creationflags,
            timeout=8,
        )
    except Exception as exc:
        _cookie_capture_log(f"edge_find_error error={exc!r}")
        return []
    pids: list[int] = []
    for line in completed.stdout.splitlines():
        line = line.strip()
        if not line.isdigit():
            continue
        pid = int(line)
        if pid not in pids:
            pids.append(pid)
    _cookie_capture_log(
        "edge_find "
        f"returncode={completed.returncode} pids={pids} "
        f"stderr={completed.stderr.strip()!r}"
    )
    return pids


def _taskkill_process_tree(pid: int) -> None:
    creationflags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
    completed = subprocess.run(
        ["taskkill", "/PID", str(pid), "/T", "/F"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        creationflags=creationflags,
        timeout=8,
    )
    _cookie_capture_log(
        "edge_close_taskkill "
        f"pid={pid} returncode={completed.returncode} "
        f"stdout={completed.stdout.strip()!r} stderr={completed.stderr.strip()!r}"
    )


def _close_cookie_capture_edge(
    process: subprocess.Popen[Any],
    debug_port: int | None = None,
    profile_dir: Path | None = None,
) -> None:
    pid = process.pid
    try:
        if os.name == "nt":
            target_pids = [pid]
            for edge_pid in _cookie_capture_edge_process_ids(debug_port, profile_dir):
                if edge_pid not in target_pids:
                    target_pids.append(edge_pid)
            for target_pid in target_pids:
                _taskkill_process_tree(target_pid)
            return
        if process.poll() is not None:
            _cookie_capture_log(f"edge_close_skip already_exited pid={pid} poll={process.poll()}")
            return
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        _cookie_capture_log(f"edge_close_terminated pid={pid} poll={process.poll()}")
    except Exception as exc:
        _cookie_capture_log(f"edge_close_error pid={pid} error={exc!r}")


def load_cookie_dict_from_edge_debugging(debug_port: int) -> dict[str, str]:
    import websocket  # type: ignore

    targets = _read_json_url(f"http://127.0.0.1:{debug_port}/json", timeout=2.0)
    if not isinstance(targets, list):
        targets = []
    page_target = next(
        (
            item
            for item in targets
            if isinstance(item, dict)
            and str(item.get("type") or "") == "page"
            and "douyin.com" in str(item.get("url") or "")
            and item.get("webSocketDebuggerUrl")
        ),
        None,
    )
    if page_target is None:
        page_target = next(
            (
                item
                for item in targets
                if isinstance(item, dict)
                and str(item.get("type") or "") == "page"
                and item.get("webSocketDebuggerUrl")
            ),
            None,
        )
    if page_target is None:
        version = _read_json_url(f"http://127.0.0.1:{debug_port}/json/version", timeout=2.0)
        ws_url = str(version.get("webSocketDebuggerUrl") or "") if isinstance(version, dict) else ""
    else:
        ws_url = str(page_target.get("webSocketDebuggerUrl") or "")
    if not ws_url:
        raise RuntimeError("没有找到 Edge 调试接口。")

    ws = websocket.create_connection(ws_url, timeout=3)
    try:
        for message_id, method in ((1, "Network.getAllCookies"), (2, "Storage.getCookies")):
            ws.send(json.dumps({"id": message_id, "method": method}, ensure_ascii=False))
            deadline = time.time() + 3
            while time.time() < deadline:
                raw = ws.recv()
                message = json.loads(raw)
                if int(message.get("id") or 0) != message_id:
                    continue
                if message.get("error"):
                    break
                raw_cookies = message.get("result", {}).get("cookies", [])
                cookies: dict[str, str] = {}
                if isinstance(raw_cookies, list):
                    for cookie in raw_cookies:
                        if not isinstance(cookie, dict):
                            continue
                        domain = str(cookie.get("domain") or "")
                        name = str(cookie.get("name") or "")
                        value = str(cookie.get("value") or "")
                        if "douyin.com" in domain and name and value:
                            cookies[name] = value
                return cookies
        raise RuntimeError("Edge 调试接口没有返回 Cookie。")
    finally:
        ws.close()


def load_cookie_dict_with_source(
    cookies_file: str | Path | None = None,
    browser_name: str = "",
    *,
    try_common_browsers: bool = False,
) -> dict[str, Any]:
    """按优先级读抖音 Cookie：cookies.json → 指定浏览器 → 常用浏览器 → WebView2。

    返回（兼容旧字段，并新增结构化状态）：
    - cookies / source / errors：与旧版一致；
    - login_state：logged_in / guest / unknown（见 detect_douyin_login_state）；
    - locked_browsers：Cookie 库被占用读不出来的来源（edge/chrome/webview），
      命中时上层应明确提示「浏览器占用、请关闭浏览器后重试」，而不是静默
      按游客态跑；
    - sources_tried：[{source, status, detail}]，status ∈ ok / locked /
      empty / error / missing。
    """
    cookies_file_path = Path(str(cookies_file)).expanduser() if cookies_file else DOUYIN_COOKIES_PATH
    errors: list[str] = []
    locked_browsers: list[str] = []
    sources_tried: list[dict[str, str]] = []

    def _note(source: str, status: str, detail: str = "") -> None:
        sources_tried.append({"source": source, "status": status, "detail": detail})

    cookies = load_cookie_dict(cookies_file_path)
    if cookies:
        _note(str(cookies_file_path), "ok", f"{len(cookies)} 个键")
        return {
            "cookies": cookies,
            "source": str(cookies_file_path),
            "errors": errors,
            "login_state": detect_douyin_login_state(cookies),
            "locked_browsers": locked_browsers,
            "sources_tried": sources_tried,
        }
    _note(str(cookies_file_path), "missing" if not cookies_file_path.exists() else "empty")

    browsers: list[str] = []
    normalized_browser = str(browser_name or "").strip().lower()
    if normalized_browser in {"edge", "chrome"}:
        browsers.append(normalized_browser)
    if try_common_browsers:
        browsers.extend(browser for browser in ("edge", "chrome") if browser not in browsers)

    for browser in browsers:
        try:
            cookies = load_cookie_dict_from_browser(browser)
        except CookieDatabaseLockedError as exc:
            locked_browsers.append(browser)
            errors.append(str(exc))
            _note(browser, "locked", str(exc)[:160])
            continue
        except Exception as exc:
            errors.append(f"{browser}: {exc}")
            _note(browser, "error", str(exc)[:160])
            continue
        if cookies:
            picked = {
                key: value
                for key, value in cookies.items()
                if key in (DOUYIN_REQUIRED_COOKIE_KEYS | {"msToken", "sid_guard", "sessionid", "sid_tt"}) and value
            }
            if validate_cookies(picked)[0]:
                DOUYIN_COOKIES_PATH.parent.mkdir(parents=True, exist_ok=True)
                DOUYIN_COOKIES_PATH.write_text(json.dumps(picked, ensure_ascii=False, indent=2), encoding="utf-8")
                cookies = picked
            _note(browser, "ok", f"{len(cookies)} 个键")
            return {
                "cookies": cookies,
                "source": f"{browser} 浏览器 cookies",
                "errors": errors,
                "login_state": detect_douyin_login_state(cookies),
                "locked_browsers": locked_browsers,
                "sources_tried": sources_tried,
            }
        _note(browser, "empty", "没有抖音记录")

    # 浏览器都没读到：再试应用内嵌 WebView2 的 Cookie 库。
    try:
        cookies = load_cookie_dict_from_webview()
    except CookieDatabaseLockedError as exc:
        locked_browsers.append("webview")
        errors.append(str(exc))
        _note("webview", "locked", str(exc)[:160])
        cookies = {}
    except Exception as exc:
        errors.append(f"webview: {exc}")
        _note("webview", "error", str(exc)[:160])
        cookies = {}
    if cookies:
        _note("webview", "ok", f"{len(cookies)} 个键")
        return {
            "cookies": cookies,
            "source": "WebView 浏览器 cookies",
            "errors": errors,
            "login_state": detect_douyin_login_state(cookies),
            "locked_browsers": locked_browsers,
            "sources_tried": sources_tried,
        }
    if not any(item["source"] == "webview" for item in sources_tried):
        _note("webview", "empty", "没有抖音记录")

    return {
        "cookies": {},
        "source": str(cookies_file_path),
        "errors": errors,
        "login_state": "unknown",
        "locked_browsers": locked_browsers,
        "sources_tried": sources_tried,
    }


def validate_cookies(cookies: dict[str, str]) -> tuple[bool, list[str]]:
    missing = sorted(key for key in DOUYIN_REQUIRED_COOKIE_KEYS if not cookies.get(key))
    return not missing, missing


def capture_cookies_with_edge(
    timeout_seconds: int = 90,
    progress_callback: ProgressCallback | None = None,
    *,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Open Edge and save Douyin cookies for douyin-downloader."""

    def emit(message: str) -> None:
        if progress_callback:
            progress_callback(message)

    process: subprocess.Popen[Any] | None = None
    debug_port: int | None = None
    try:
        _cookie_capture_log(
            "capture_start "
            f"timeout={timeout_seconds} "
            f"config_dir={DOUYIN_COOKIES_PATH.parent} "
            f"profile_dir={DOUYIN_BROWSER_PROFILE_DIR}"
        )
        existing = load_cookie_dict_with_source(try_common_browsers=False)
        existing_cookies = existing.get("cookies") if isinstance(existing.get("cookies"), dict) else {}
        suggested_keys = DOUYIN_REQUIRED_COOKIE_KEYS | {"msToken", "sid_guard", "sessionid", "sid_tt"}
        _cookie_capture_log(
            "existing_cookie_check "
            f"source={existing.get('source')!r} "
            f"keys={sorted(existing_cookies.keys()) if isinstance(existing_cookies, dict) else []}"
        )
        if validate_cookies(existing_cookies)[0] and not force_refresh:
            picked = {key: value for key, value in existing_cookies.items() if key in suggested_keys and value}
            DOUYIN_COOKIES_PATH.parent.mkdir(parents=True, exist_ok=True)
            DOUYIN_COOKIES_PATH.write_text(json.dumps(picked, ensure_ascii=False, indent=2), encoding="utf-8")
            _cookie_capture_log(f"capture_skip_existing ok keys={sorted(picked.keys())}")
            return {
                "ok": True,
                "cookies_path": str(DOUYIN_COOKIES_PATH),
                "cookie_keys": sorted(picked.keys()),
                "source": str(existing.get("source") or ""),
                "summary": f"已从{existing.get('source') or '本机'}读取并保存抖音登录状态。",
            }
        if force_refresh:
            emit("正在刷新抖音登录状态，请在弹出的 Edge 窗口中确认已登录。")

        DOUYIN_BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        edge_exe = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
        edge_path = Path(edge_exe) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        if not edge_path.exists():
            edge_path = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        _cookie_capture_log(f"edge_path path={edge_path} exists={edge_path.exists()}")
        if not edge_path.exists():
            _cookie_capture_log("capture_fail edge_not_found")
            return {
                "ok": False,
                "error": "无法找到本机 Edge。",
                "suggestion": "请确认电脑已安装 Microsoft Edge，或改用登录信息文件。",
            }

        debug_port = _find_free_local_port()
        emit("正在打开 Edge 抖音登录窗口。首次使用需要登录，后续会复用软件保存的登录状态。")
        command = [
            str(edge_path),
            f"--user-data-dir={DOUYIN_BROWSER_PROFILE_DIR}",
            f"--remote-debugging-port={debug_port}",
            "--remote-debugging-address=127.0.0.1",
            "--remote-allow-origins=*",
            "--no-first-run",
            "--new-window",
            "https://www.douyin.com/",
        ]
        _cookie_capture_log(f"edge_popen_start port={debug_port} command={command}")
        process = subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _cookie_capture_log(f"edge_popen_done pid={process.pid} poll={process.poll()}")

        wait_seconds = max(20, int(timeout_seconds))
        deadline = time.time() + wait_seconds
        min_accept_at = time.time() + 8 if force_refresh else 0.0
        picked: dict[str, str] = {}
        last_error = ""
        while time.time() < deadline:
            try:
                cookies = load_cookie_dict_from_edge_debugging(debug_port)
                picked = {key: value for key, value in cookies.items() if key in suggested_keys and value}
                valid, missing = validate_cookies(picked)
                _cookie_capture_log(
                    "debug_cookie_read "
                    f"valid={valid} missing={missing} keys={sorted(picked.keys())} "
                    f"pid_poll={process.poll()}"
                )
                if valid and time.time() >= min_accept_at:
                    break
                last_error = ""
            except Exception as exc:
                picked = {}
                missing = sorted(DOUYIN_REQUIRED_COOKIE_KEYS)
                last_error = str(exc)
                _cookie_capture_log(f"debug_cookie_read_error error={last_error!r} pid_poll={process.poll()}")
            remaining_seconds = max(0, int(deadline - time.time()))
            if last_error:
                emit(f"正在等待抖音登录窗口打开或加载，剩余 {remaining_seconds} 秒。")
            else:
                emit(f"正在等待抖音登录状态同步，请在弹出的 Edge 窗口中确认已登录，剩余 {remaining_seconds} 秒。")
            time.sleep(3)

        valid, missing = validate_cookies(picked)
        if not valid:
            _cookie_capture_log(f"capture_fail invalid missing={missing} detail={last_error!r}")
            return {
                "ok": False,
                "error": "未获取到完整抖音登录状态。",
                "missing": missing,
                "detail": last_error,
                "suggestion": "请确认弹出的 Edge 窗口里已经登录抖音，并且能正常播放视频；如果一直失败，请关闭软件后重新打开再试，或改用登录信息文件。",
            }
        DOUYIN_COOKIES_PATH.parent.mkdir(parents=True, exist_ok=True)
        DOUYIN_COOKIES_PATH.write_text(json.dumps(picked, ensure_ascii=False, indent=2), encoding="utf-8")
        _cookie_capture_log(f"capture_success keys={sorted(picked.keys())}")
        return {
            "ok": True,
            "cookies_path": str(DOUYIN_COOKIES_PATH),
            "cookie_keys": sorted(picked.keys()),
            "summary": "已保存抖音登录状态。",
        }
    except Exception as exc:
        _cookie_capture_log(f"capture_exception error={exc!r}")
        return {
            "ok": False,
            "error": "抖音登录状态获取异常。",
            "detail": str(exc),
            "suggestion": "请稍后重试，或手动提供登录信息文件。",
        }
    finally:
        if process is not None and debug_port is not None:
            _close_cookie_capture_edge(process, debug_port, DOUYIN_BROWSER_PROFILE_DIR)


def _ensure_douyin_downloader_import_path() -> None:
    if not DOUYIN_DOWNLOADER_DIR.exists():
        raise RuntimeError(f"douyin-downloader 调用包不存在：{DOUYIN_DOWNLOADER_DIR}")
    vendor_path = str(DOUYIN_DOWNLOADER_DIR)
    if vendor_path not in sys.path:
        sys.path.insert(0, vendor_path)


def _is_module_from_vendor_storage(module: Any) -> bool:
    module_file = str(getattr(module, "__file__", "") or "")
    if not module_file:
        return False
    try:
        return Path(module_file).resolve().is_relative_to((DOUYIN_DOWNLOADER_DIR / "storage").resolve())
    except Exception:
        return False


@contextmanager
def _douyin_downloader_import_context() -> Any:
    _ensure_douyin_downloader_import_path()
    app_storage_modules = {
        module_name: module
        for module_name, module in sys.modules.items()
        if module_name == "storage" or module_name.startswith("storage.")
    }
    for module_name, module in list(app_storage_modules.items()):
        if not _is_module_from_vendor_storage(module):
            sys.modules.pop(module_name, None)
    try:
        yield
    finally:
        for module_name, module in list(sys.modules.items()):
            if (module_name == "storage" or module_name.startswith("storage.")) and _is_module_from_vendor_storage(module):
                sys.modules.pop(module_name, None)
        sys.modules.update(app_storage_modules)


class _DouyinDownloadProgress:
    def __init__(self, emit: Callable[[str], None]) -> None:
        self.emit = emit
        self._last_percent = -1
        self._last_downloaded_mb = -1

    def update_step(self, step: str, detail: str = "") -> None:
        self.emit(f"抖音下载：{step}" + (f" - {detail}" if detail else ""))

    def advance_step(self, step: str, detail: str = "") -> None:
        self.update_step(step, detail)

    def set_item_total(self, total: int, detail: str = "") -> None:
        self.emit(f"抖音下载：待处理 {total} 项" + (f" - {detail}" if detail else ""))

    def advance_item(self, status: str, detail: str = "") -> None:
        self.emit(f"抖音下载：{status}" + (f" - {detail}" if detail else ""))

    def on_author(self, nickname: str | None = None, sec_uid: str | None = None) -> None:
        if nickname:
            self.emit(f"抖音下载：作者 {nickname}")

    def on_download_progress(
        self,
        downloaded_bytes: int,
        total_bytes: int = 0,
        filename: str = "",
        path: str = "",
    ) -> None:
        if total_bytes > 0:
            percent = int(downloaded_bytes * 100 / total_bytes)
            if percent == self._last_percent and percent < 100:
                return
            self._last_percent = percent
            self.emit(f"抖音下载：下载中 {percent}%")
            return

        downloaded_mb = int(downloaded_bytes / 1024 / 1024)
        if downloaded_mb == self._last_downloaded_mb:
            return
        self._last_downloaded_mb = downloaded_mb
        self.emit(f"抖音下载：下载中，已下载 {downloaded_mb} MB")


async def _download_url_async(
    url: str,
    task_dir: Path,
    cookies: dict[str, str],
    emit: Callable[[str], None],
) -> Any:
    with _douyin_downloader_import_context():
        from auth import CookieManager  # type: ignore
        from cli.main import download_url  # type: ignore
        from config import ConfigLoader  # type: ignore

        config = ConfigLoader(None)
        config.update(
            link=[url],
            path=str(task_dir),
            music=False,
            cover=False,
            avatar=False,
            json=True,
            folderstyle=False,
            # Keep learning-download media names short. The task directory
            # already carries the course/video title; repeating the full
            # Douyin title here can exceed Windows path limits in release.
            filename_template="{id}",
            folder_template="{id}_{title}",
            author_dir="nickname",
            mode=["post"],
            number={
                "post": 1,
                "like": 0,
                "mix": 0,
                "allmix": 0,
                "music": 0,
                "collect": 0,
                "collectmix": 0,
            },
            increase={
                "post": False,
                "like": False,
                "mix": False,
                "allmix": False,
                "music": False,
            },
            thread=1,
            retry_times=2,
            proxy="",
            database=False,
            progress={"quiet_logs": True},
            browser_fallback={"enabled": False, "headless": False},
            comments={"enabled": False},
            transcript={"enabled": False},
            cookies=cookies,
        )
        cookie_manager = CookieManager(str(DOUYIN_COOKIES_PATH))
        cookie_manager.set_cookies(cookies)
        return await download_url(
            url,
            config,
            cookie_manager,
            None,
            progress_reporter=_DouyinDownloadProgress(emit),
        )


def _metadata_title_from_files(files: list[Path]) -> str:
    for path in files:
        if not path.name.endswith("_data.json") or not path.exists():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            continue
        if isinstance(payload, dict):
            title = str(payload.get("desc") or payload.get("title") or "").strip()
            if title:
                return title[:80]
    return ""


def _is_temporary_network_failure(detail: Any) -> bool:
    text = str(detail or "").lower()
    return any(
        marker in text
        for marker in (
            "timeout",
            "timed out",
            "cannot connect",
            "connection",
            "dns",
            "ssl",
            "proxy",
            "network",
            "连接",
            "超时",
            "网络",
        )
    )


def download_learning_item(
    url: str,
    task_dir: Path,
    cookies: dict[str, str],
    emit: Callable[[str], None],
    max_attempts: int = 2,
) -> dict[str, Any]:
    target = resolve_douyin_download_target(url)
    if not target.get("ok"):
        return {
            **target,
            "engine": "douyin-downloader",
            "attempts": 0,
            "cleaned_partial_files": [],
        }
    download_url = str(target["download_url"])
    if download_url != url:
        emit(f"抖音下载：已自动找到可下载的视频链接")
    attempts = max(1, int(max_attempts or 1))
    last_error = ""
    last_detail = ""
    captured_logs: list[str] = []
    deleted_files: list[str] = []
    for attempt in range(1, attempts + 1):
        before_files = {path.resolve() for path in task_dir.rglob("*") if path.is_file()}
        if attempt > 1:
            emit(f"抖音下载：第 {attempt}/{attempts} 次重试")
        try:
            result = _run_with_log_capture(
                lambda: asyncio.run(_download_url_async(download_url, task_dir, cookies, emit)),
                captured_logs,
            )
        except Exception as exc:
            last_error = "抖音视频下载异常。"
            last_detail = str(exc)
            deleted_files.extend(cleanup_new_learning_download_files(task_dir, before_files))
            if attempt < attempts:
                time.sleep(2)
                continue
            break

        after_files = {path.resolve() for path in task_dir.rglob("*") if path.is_file()}
        files = sorted(path for path in after_files - before_files if is_learning_download_asset_file(path))
        success = int(getattr(result, "success", 0) or 0)
        skipped = int(getattr(result, "skipped", 0) or 0)
        failed = int(getattr(result, "failed", 0) or 0)
        if success > 0 or skipped > 0:
            if not files and skipped > 0:
                files = sorted(path for path in after_files if is_learning_download_asset_file(path))
            return {
                "ok": True,
                "engine": "douyin-downloader",
                "title": _metadata_title_from_files(files),
                "files": [str(path) for path in files],
                "success_count": success,
                "skipped_count": skipped,
                "failed_count": failed,
                "attempts": attempt,
                "cleaned_partial_files": deleted_files,
            }
        last_error = "抖音视频下载失败。"
        log_tail = "\n".join(captured_logs[-8:])
        last_detail = f"success={success}, skipped={skipped}, failed={failed}" + (f"\n{log_tail}" if log_tail else "")
        deleted_files.extend(cleanup_new_learning_download_files(task_dir, before_files))
        if attempt < attempts:
            time.sleep(2)
            continue
    network_failure = _is_temporary_network_failure(last_detail)
    return {
        "ok": False,
        "engine": "douyin-downloader",
        "failure_reason": "temporary_network_error" if network_failure else "download_failed",
        "retryable": True,
        "needs_cookie_refresh": False,
        "error": "网络不稳定，抖音视频下载失败。" if network_failure else (last_error or "抖音视频下载失败。"),
        "detail": last_detail,
        "suggestion": (
            "软件已自动重试但网络仍不可用。请稍后重新解析，程序会继续处理其他视频。"
            if network_failure
            else "软件已自动重试但仍失败。请稍后再重新解析；如果仍失败，请检查链接是否还能在浏览器播放。"
        ),
        "attempts": attempts,
        "cleaned_partial_files": deleted_files,
    }


def _run_with_log_capture(action: Callable[[], Any], captured_logs: list[str]) -> Any:
    class _CaptureHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            try:
                message = self.format(record)
            except Exception:
                message = record.getMessage()
            if message:
                captured_logs.append(message)

    handler = _CaptureHandler()
    handler.setLevel(logging.WARNING)
    handler.setFormatter(logging.Formatter("%(name)s:%(levelname)s:%(message)s"))
    targets = [
        logging.getLogger("VideoDownloader"),
        logging.getLogger("BaseDownloader"),
        logging.getLogger("FileManager"),
    ]
    for logger in targets:
        logger.addHandler(handler)
    try:
        return action()
    finally:
        for logger in targets:
            logger.removeHandler(handler)
