"""yt_dlp 源适配器：知名开源引擎（间接源，fallback-1）。

只在本源内使用 yt_dlp；未安装/不可用则 health=False，调度器自动跳过。
下载使用本机 Cookie（经 cookie 模块加载）；没有显式 Cookie 时允许 yt-dlp 直接
从本机浏览器读取（``cookiesfrombrowser``，默认 Edge），再失败才返回
``cookie_missing``（对外 ``COOKIE_REQUIRED``）。
"""
from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path
from typing import Any, Callable, Optional

from ..errors import classify_failure_text
from ..io import save_stream, cleanup_partials, append_manifest
from .base import (
    DouyinResult,
    DouyinSourceAdapter,
    DouyinTask,
    ResolveOutcome,
    VerifyOutcome,
)

logger = logging.getLogger("douyin_dl.yt_dlp_source")

DOUYIN_YTDLP_HOSTS = ("douyin.com", "iesdouyin.com")

# 无 Cookie 时 yt-dlp 从哪个浏览器取 Cookie。客户端已有 Edge 抓取流程，
# 默认沿用 Edge；可用环境变量 STUDYCHECK_DOUYIN_COOKIE_BROWSER 覆盖/关闭（none）。
DEFAULT_COOKIE_BROWSER = "edge"
COOKIE_BROWSER_ENV = "STUDYCHECK_DOUYIN_COOKIE_BROWSER"

# 每引擎独立超时（连接 10s）；总超时由上层任务/调度控制。
SOCKET_TIMEOUT_SECONDS = 10
ENGINE_RETRIES = 1


def _import_yt_dlp():
    try:
        import yt_dlp  # type: ignore
        return yt_dlp
    except Exception:
        return None


def _yt_dlp_version_text(ydl: Any) -> str:
    """读取 yt-dlp 版本。

    真实 yt-dlp 的 ``yt_dlp.version`` 是一个**模块**（``__version__`` 在里面），
    旧实现直接 ``".".join(module)`` 会抛 TypeError，导致 health() 返回 False、
    生产环境静默跳过 yt-dlp。这里同时兼容字符串 / 模块 / dict / tuple。
    """
    raw = getattr(ydl, "version", None)
    if isinstance(raw, str):
        return raw
    if raw is not None:
        version_attr = getattr(raw, "__version__", None)
        if isinstance(version_attr, str):
            return version_attr
        if hasattr(raw, "version"):
            inner = getattr(raw, "version")
            if isinstance(inner, str):
                return inner
        if isinstance(raw, (tuple, list)):
            return ".".join(str(part) for part in raw)
    direct = getattr(ydl, "__version__", None)
    if isinstance(direct, str):
        return direct
    return "unknown"


def _cookie_browser_name() -> str:
    """返回用于 ``cookiesfrombrowser`` 的浏览器名；空串表示不启用浏览器 Cookie。"""
    raw = str(os.environ.get(COOKIE_BROWSER_ENV) or DEFAULT_COOKIE_BROWSER).strip().lower()
    if raw in {"", "none", "off", "0", "false"}:
        return ""
    return raw


class YtDlpSourceAdapter(DouyinSourceAdapter):
    name = "yt_dlp"

    def __init__(self, yt_dlp: Any = None):
        self._yt_dlp = yt_dlp  # 可注入（测试）
        self._version: Optional[str] = None

    @property
    def yt_dlp(self):
        if self._yt_dlp is None:
            self._yt_dlp = _import_yt_dlp()
        return self._yt_dlp

    @property
    def version(self) -> str:
        if self._version is None:
            self.health()
        return self._version or ""

    def health(self) -> bool:
        ydl = self.yt_dlp
        if ydl is None:
            self._version = None
            return False
        try:
            if not hasattr(ydl, "YoutubeDL"):
                self._version = None
                return False
            self._version = _yt_dlp_version_text(ydl)
            return True
        except Exception:
            self._version = None
            return False

    def resolve(self, url: str) -> ResolveOutcome:
        if self.yt_dlp is None:
            return ResolveOutcome(ok=False, failure_reason="source_error",
                                  error="yt-dlp 未安装，该源不可用。")
        return ResolveOutcome(ok=True, download_url=url)

    def verify(self, url: str, cookies: dict[str, str]) -> VerifyOutcome:
        if self.yt_dlp is None:
            return VerifyOutcome(ok=False, failure_reason="source_error")
        return VerifyOutcome(ok=True)

    def _build_options(self, task: DouyinTask, emit: Callable[[str], None]) -> dict[str, Any]:
        """构造 yt-dlp 选项（Cookie 文件由 :meth:`_write_cookie_file` 在下载时挂上）。"""
        opts: dict[str, Any] = {
            "outtmpl": str(task.output_dir / "%(title)s.%(ext)s"),
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            # 大文件先写 .part，完成后 yt-dlp 原子改名（与主引擎约定一致）。
            "continuedl": True,
            "overwrites": True,
            "socket_timeout": SOCKET_TIMEOUT_SECONDS,
            "retries": ENGINE_RETRIES,
            "extractor_retries": ENGINE_RETRIES,
        }
        if not task.cookies:
            browser = _cookie_browser_name()
            if browser:
                opts["cookiesfrombrowser"] = (browser,)
                _emit(emit, f"[{self.name}] 未拿到显式 Cookie，尝试使用 {browser} 浏览器 Cookie")
            else:
                _emit(emit, f"[{self.name}] 未拿到显式 Cookie，且已关闭浏览器 Cookie 兜底")
        return opts

    def download(self, task: DouyinTask, emit: Callable[[str], None]) -> DouyinResult:
        ydl = self.yt_dlp
        if ydl is None:
            return DouyinResult(
                ok=False, url=task.url, source=self.name,
                failure_reason="source_error", retryable=True,
                error="yt-dlp 未安装，无法使用该源。", error_code="ENGINE_BROKEN")
        task.output_dir.mkdir(parents=True, exist_ok=True)
        before = {p.resolve() for p in task.output_dir.rglob("*") if p.is_file()}
        opts = self._build_options(task, emit)
        # yt-dlp 的 Douyin extractor 判 “Fresh cookies” 看的是自己的 cookie jar；
        # `http_headers: Cookie` 已 deprecated 且不进入 jar，所以写成临时 Netscape
        # cookiefile 传给 yt-dlp，下载结束（无论成败）立即删除。
        cookie_file: Path | None = None
        try:
            cookie_file = self._write_cookie_file(task, emit)
            if cookie_file is not None:
                opts["cookiefile"] = str(cookie_file)
            with ydl.YoutubeDL(opts) as y:
                info = y.extract_info(task.url, download=True) or {}
                title = str(info.get("title") or "")[:80] if isinstance(info, dict) else ""
            after = {p.resolve() for p in task.output_dir.rglob("*") if p.is_file()}
            files = sorted(str(p) for p in (after - before))
            append_manifest(task.output_dir / "download_manifest.jsonl", {
                "source": self.name, "url": task.url, "title": title,
                "file_names": files, "ok": True, "yt_dlp_version": self.version,
                "cookies_from": "cookiefile" if cookie_file else (
                    "browser" if opts.get("cookiesfrombrowser") else "none"),
            })
            _emit(emit, f"[{self.name}] 下载成功：{title or task.url}")
            return DouyinResult(
                ok=True, url=task.url, source=self.name, title=title, files=files,
                attempts=1,
            )
        except Exception as exc:
            cleaned = cleanup_partials(task.output_dir, before)
            detail = str(exc)
            classification = classify_failure_text(detail)
            logger.warning(
                "yt_dlp download failed (%s/%s): %s",
                classification.code, classification.reason, detail,
            )
            append_manifest(task.output_dir / "download_manifest.jsonl", {
                "source": self.name, "url": task.url, "ok": False,
                "error_code": classification.code,
                "failure_reason": classification.reason,
                "detail": detail[-2000:],
            })
            _emit(
                emit,
                f"[{self.name}] 下载失败：{classification.message}（{classification.code}）",
            )
            return DouyinResult(
                ok=False, url=task.url, source=self.name,
                failure_reason=classification.reason,
                retryable=classification.retryable,
                needs_cookie_refresh=classification.needs_cookie_refresh,
                error=classification.message,
                detail=detail,
                suggestion=classification.suggestion,
                attempts=1,
                cleaned_partial_files=cleaned,
                error_code=classification.code,
            )
        finally:
            _remove_temp_cookie_file(cookie_file)

    def _write_cookie_file(
        self,
        task: DouyinTask,
        emit: Callable[[str], None] | None,
    ) -> Path | None:
        """把 ``task.cookies`` 写成临时 Netscape cookiefile（无 Cookie 返回 None）。"""
        if not task.cookies:
            return None
        try:
            path = _write_netscape_cookie_file(task.cookies)
        except OSError as exc:
            logger.warning("yt_dlp 写临时 Cookie 文件失败：%s", exc)
            _emit(emit, f"[{self.name}] 写临时 Cookie 文件失败：{exc}")
            return None
        _emit(emit, f"[{self.name}] 已生成临时 Netscape Cookie 文件供 yt-dlp 使用")
        return path


def _emit(emit: Callable[[str], None] | None, message: str) -> None:
    if emit is None:
        return
    try:
        emit(message)
    except Exception:
        pass


COOKIE_FILE_DOMAIN = ".douyin.com"


def _write_netscape_cookie_file(cookies: dict[str, str]) -> Path:
    """把 ``cookies`` 写成 yt-dlp 可读的临时 Netscape cookiefile。

    格式（tab 分隔）：``.douyin.com  TRUE  /  TRUE  0  name  value``。
    Cookie 值里的 tab/换行会破坏文件格式，先清洗。
    """
    handle, name = tempfile.mkstemp(prefix="studycheck-douyin-", suffix=".cookies.txt")
    os.close(handle)
    path = Path(name)
    lines = ["# Netscape HTTP Cookie File", "# generated by StudyCheck yt_dlp fallback", ""]
    for key, value in cookies.items():
        cookie_name = str(key or "").replace("\t", "").replace("\n", "").strip()
        cookie_value = str(value or "").replace("\t", "").replace("\n", "").strip()
        if not cookie_name:
            continue
        lines.append(f"{COOKIE_FILE_DOMAIN}\tTRUE\t/\tTRUE\t0\t{cookie_name}\t{cookie_value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _remove_temp_cookie_file(path: Path | None) -> None:
    """删除临时 cookiefile；删除失败不影响下载结果（仅记录）。"""
    if path is None:
        return
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("删除临时 Cookie 文件失败：%s", exc)
