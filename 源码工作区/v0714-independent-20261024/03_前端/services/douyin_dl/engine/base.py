"""F 板块核心数据模型与源适配器抽象。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

# ---- 枚举（对齐 B 板块 failure_reason + F 新增）----
FAILURE_REASONS_B = {
    "video_link_unresolved",
    "temporary_network_error",
    "cookie_missing",
    "cookie_expired",
    "video_unavailable",
    "downloader_error",
    "temporary_service_error",
    "download_failed",
}
FAILURE_REASONS_F = {"source_error", "all_sources_failed", "cancelled"}
ALL_FAILURE_REASONS = FAILURE_REASONS_B | FAILURE_REASONS_F

# 内容本身不可用的错误（换源无用，不降级）
FAIL_FAST_REASONS = {"video_unavailable"}

# 可降级（换源可能有用）的错误
RETRYABLE_TO_NEXT_SOURCE = {
    "video_link_unresolved",
    "temporary_network_error",
    "downloader_error",
    "temporary_service_error",
    "download_failed",
    "source_error",
}

# 登录类（换源可能绕过，但需提示用户）
COOKIE_RELATED_REASONS = {"cookie_missing", "cookie_expired"}

# 需要 Cookie 的源（third_party_api 不需要）
COOKIE_NEEDING_SOURCES = {"b_contract", "yt_dlp"}


@dataclass
class DouyinTask:
    url: str
    output_dir: Path
    cookies: dict[str, str] = field(default_factory=dict)
    max_attempts: int = 2
    timeout_seconds: int = 120
    tags: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class DouyinResult:
    ok: bool
    url: str
    source: str = ""
    title: Optional[str] = None
    files: list[str] = field(default_factory=list)
    failure_reason: Optional[str] = None
    retryable: bool = False
    needs_cookie_refresh: bool = False
    error: Optional[str] = None
    detail: Optional[str] = None
    suggestion: Optional[str] = None
    attempts: int = 0
    cleaned_partial_files: list[str] = field(default_factory=list)
    source_trace: list[str] = field(default_factory=list)  # 本次任务尝试过的源（按序）
    # v0.7.13：对外统一错误码（COOKIE_REQUIRED/LINK_INVALID/GEO_BLOCKED/
    # VIDEO_REMOVED/RATE_LIMITED/ENGINE_BROKEN），便于 UI 与 smoke 审计。
    error_code: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "url": self.url,
            "source": self.source,
            "title": self.title,
            "files": self.files,
            "failure_reason": self.failure_reason,
            "error_code": self.error_code,
            "retryable": self.retryable,
            "needs_cookie_refresh": self.needs_cookie_refresh,
            "error": self.error,
            "detail": self.detail,
            "suggestion": self.suggestion,
            "attempts": self.attempts,
            "cleaned_partial_files": self.cleaned_partial_files,
            "source_trace": self.source_trace,
        }


@dataclass
class ResolveOutcome:
    ok: bool
    download_url: str = ""
    video_id: str = ""
    reason: str = ""
    failure_reason: Optional[str] = None
    error: Optional[str] = None
    suggestion: Optional[str] = None


@dataclass
class VerifyOutcome:
    ok: bool
    failure_reason: Optional[str] = None
    needs_cookie_refresh: bool = False
    retryable: bool = True
    title: Optional[str] = None
    error: Optional[str] = None
    detail: Optional[str] = None
    suggestion: Optional[str] = None


class DouyinSourceAdapter(ABC):
    """统一源适配器接口：每个源独立实现 resolve/verify/download/health。"""

    name: str = "base"

    @abstractmethod
    def resolve(self, url: str) -> ResolveOutcome:
        raise NotImplementedError

    @abstractmethod
    def verify(self, url: str, cookies: dict[str, str]) -> VerifyOutcome:
        raise NotImplementedError

    @abstractmethod
    def download(self, task: DouyinTask, emit: Callable[[str], None]) -> DouyinResult:
        raise NotImplementedError

    def health(self) -> bool:
        """源可用性自检（轻量，不真下载）。"""
        return True

    def needs_cookie(self) -> bool:
        return True
