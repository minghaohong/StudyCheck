"""b_contract 源适配器：只调用 B 板块 douyin_service 公开函数（7 项白名单）。

独立测试时注入 fake ds（见 tests/），生产环境延迟导入真实 services.douyin_service。
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable, Optional

from .base import (
    DouyinResult,
    DouyinSourceAdapter,
    DouyinTask,
    ResolveOutcome,
    VerifyOutcome,
)

logger = logging.getLogger("douyin_dl.b_contract")

# B 板块公开函数白名单（只允许调用这些）
PUBLIC_FUNCTIONS = (
    "resolve_douyin_download_url",
    "normalize_douyin_download_url",
    "resolve_douyin_download_target",
    "verify_download_ready",
    "download_learning_item",
    "load_cookie_dict",
    "load_cookie_dict_from_browser",
    "load_cookie_dict_from_edge_profile",
)


def _import_douyin_service():
    """延迟导入 B 板块 douyin_service；不可用时抛 ImportError。"""
    try:
        import services.douyin_service  # type: ignore
        return services.douyin_service
    except ImportError:
        pass
    # 回退：把 debug 根目录加入 sys.path 后再试（覆盖 CLI 独立运行场景）
    import pathlib
    import sys
    debug_dir = pathlib.Path(__file__).resolve().parents[3]  # douyin_dl→services→debug
    if str(debug_dir) not in sys.path:
        sys.path.insert(0, str(debug_dir))
    import services.douyin_service  # type: ignore
    return services.douyin_service


class BContractAdapter(DouyinSourceAdapter):
    name = "b_contract"

    def __init__(self, ds: Any = None):
        self._ds = ds  # 可注入（测试用 fake / 生产真实模块）

    @property
    def ds(self):
        if self._ds is None:
            self._ds = _import_douyin_service()
        return self._ds

    def _check_public(self, fn: str) -> bool:
        return fn in PUBLIC_FUNCTIONS and hasattr(self.ds, fn)

    def health(self) -> bool:
        try:
            # 核心白名单函数任一存在即视为可用（真实模块与测试 fake 均满足）
            return any(self._check_public(fn) for fn in (
                "resolve_douyin_download_target", "verify_download_ready",
                "download_learning_item"))
        except Exception:
            return False

    def resolve(self, url: str) -> ResolveOutcome:
        if not self._check_public("resolve_douyin_download_target"):
            return ResolveOutcome(ok=False, failure_reason="source_error",
                                  error="B 板块 douyin_service 不可用。")
        try:
            target = self.ds.resolve_douyin_download_target(url)
        except Exception as exc:
            return ResolveOutcome(ok=False, failure_reason="temporary_network_error",
                                  error="B 板块解析调用异常。", suggestion="稍后重试。", )
        if not target.get("ok"):
            return ResolveOutcome(
                ok=False,
                failure_reason=target.get("failure_reason", "video_link_unresolved"),
                error=target.get("error"), suggestion=target.get("suggestion"),
            )
        return ResolveOutcome(
            ok=True,
            download_url=str(target.get("download_url", "")),
            video_id=str(target.get("video_id", "")),
            reason=str(target.get("resolve_reason", "")),
        )

    def verify(self, url: str, cookies: dict[str, str]) -> VerifyOutcome:
        if not self._check_public("verify_download_ready"):
            return VerifyOutcome(ok=False, failure_reason="source_error")
        try:
            r = self.ds.verify_download_ready(url, cookies)
        except Exception as exc:
            return VerifyOutcome(ok=False, failure_reason="temporary_service_error",
                                 error=str(exc))
        if not r.get("ok"):
            return VerifyOutcome(
                ok=False,
                failure_reason=r.get("failure_reason", "temporary_service_error"),
                needs_cookie_refresh=bool(r.get("needs_cookie_refresh", False)),
                retryable=bool(r.get("retryable", True)),
                title=r.get("title"),
                error=r.get("error"), detail=r.get("detail"), suggestion=r.get("suggestion"),
            )
        return VerifyOutcome(ok=True, title=r.get("title"))

    def download(self, task: DouyinTask, emit: Callable[[str], None]) -> DouyinResult:
        if not self._check_public("download_learning_item"):
            return DouyinResult(
                ok=False, url=task.url, source=self.name,
                failure_reason="source_error", retryable=True,
                error="B 板块下载接口不可用。")
        try:
            r = self.ds.download_learning_item(
                task.url, task.output_dir, task.cookies, emit, task.max_attempts,
            )
        except Exception as exc:
            logger.warning("b_contract download exception: %s", exc)
            return DouyinResult(
                ok=False, url=task.url, source=self.name,
                failure_reason="downloader_error", retryable=True,
                error="抖音下载组件运行异常。", detail=str(exc),
                suggestion="请稍后重试；仍失败请反馈日志。")
        cleaned = [str(p) for p in r.get("cleaned_partial_files", [])]
        if r.get("ok"):
            return DouyinResult(
                ok=True, url=task.url, source=self.name,
                title=r.get("title"),
                files=[str(p) for p in r.get("files", [])],
                attempts=int(r.get("attempts", 1)),
                cleaned_partial_files=cleaned,
            )
        return DouyinResult(
            ok=False, url=task.url, source=self.name,
            failure_reason=r.get("failure_reason", "download_failed"),
            retryable=bool(r.get("retryable", True)),
            needs_cookie_refresh=bool(r.get("needs_cookie_refresh", False)),
            error=r.get("error"), detail=r.get("detail"), suggestion=r.get("suggestion"),
            attempts=int(r.get("attempts", 0)),
            cleaned_partial_files=cleaned,
        )
