"""降级链调度器：按配置顺序尝试各源，区分可降级/不可降级错误。"""
from __future__ import annotations

import logging
from typing import Callable, Optional

from .engine.base import (
    COOKIE_RELATED_REASONS,
    FAIL_FAST_REASONS,
    RETRYABLE_TO_NEXT_SOURCE,
    DouyinResult,
    DouyinSourceAdapter,
    DouyinTask,
)
from .errors import describe, external_code

logger = logging.getLogger("douyin_dl.scheduler")


class SourceScheduler:
    """多源调度器。

    - order: 源顺序，如 ["b_contract", "yt_dlp", "third_party_api"]
    - 规则：
      * FAIL_FAST（video_unavailable）：不换源，直接终态
      * COOKIE_RELATED（cookie_missing/expired）：先尝试后续不需要 Cookie 的源，
        全部失败仍保留 needs_cookie_refresh 提示
      * 其余可降级错误：按序换源
      * 源 health=False 跳过
      * 全源失败 → all_sources_failed
    """

    def __init__(self, adapters: dict[str, DouyinSourceAdapter], order: Optional[list[str]] = None):
        self.adapters = adapters
        self.order = order or list(adapters.keys())

    def run(
        self,
        task: DouyinTask,
        emit: Callable[[str], None],
        verify_first: bool = True,
    ) -> DouyinResult:
        trace: list[str] = []
        last: Optional[DouyinResult] = None
        need_cookie_refresh = False
        cookie_reason: Optional[str] = None

        for name in self.order:
            adapter = self.adapters.get(name)
            if adapter is None:
                continue
            if not adapter.health():
                logger.info("源 %s health=False，跳过", name)
                continue
            trace.append(name)
            emit(f"[{name}] 尝试解析下载…")

            # verify-first：下载前校验（resolve + 内容可用性）
            if verify_first:
                v = adapter.verify(task.url, task.cookies)
                if not v.ok:
                    r = DouyinResult(
                        ok=False, url=task.url, source=name,
                        failure_reason=v.failure_reason,
                        retryable=v.retryable,
                        needs_cookie_refresh=v.needs_cookie_refresh,
                        error=v.error, detail=v.detail, suggestion=v.suggestion,
                        source_trace=list(trace),
                    )
                    if r.needs_cookie_refresh:
                        need_cookie_refresh = True
                        cookie_reason = r.failure_reason or cookie_reason
                    last = r
                    decision = self._decide(r, task, trace, emit, need_cookie_refresh, cookie_reason)
                    if decision is not None:
                        return self._with_error_code(decision)
                    continue  # 可降级：继续下一个源

            r = adapter.download(task, emit)
            r.source_trace = list(trace)
            if r.ok:
                return r
            last = r
            if r.needs_cookie_refresh:
                need_cookie_refresh = True
                cookie_reason = r.failure_reason or cookie_reason
            decision = self._decide(r, task, trace, emit, need_cookie_refresh, cookie_reason)
            if decision is not None:
                return self._with_error_code(decision)
            # 否则继续下一个源

        # 全源失败
        last_info = describe(last.failure_reason if last else None)
        merged = DouyinResult(
            ok=False, url=task.url, source="",
            failure_reason="all_sources_failed", retryable=True,
            # 保留最后一个源的具体中文文案，避免 UI 只看到“所有下载源均失败”。
            error=(last.error if last is not None and last.error else last_info.message),
            detail=" | ".join(
                f"{name}: {describe(last.failure_reason if last else None).message}" for name in trace
            ),
            suggestion=(
                last.suggestion if last is not None and last.suggestion else describe("all_sources_failed").suggestion
            ),
            source_trace=trace,
        )
        if need_cookie_refresh:
            merged.needs_cookie_refresh = True
            merged.failure_reason = cookie_reason or merged.failure_reason
        # v0.7.13：汇总时保留最后一个源的统一错误码，Cookie 类优先。
        if need_cookie_refresh:
            merged.error_code = "AUTH_REQUIRED"
        elif last is not None and getattr(last, "error_code", None):
            merged.error_code = last.error_code
        else:
            merged.error_code = "ENGINE_BROKEN"
        return merged

    @staticmethod
    def _with_error_code(result: DouyinResult) -> DouyinResult:
        """所有源的结果都补上统一错误码（b_contract 等旧源没有 code）。"""
        if not result.error_code:
            result.error_code = external_code(result.failure_reason)
        return result

    def _decide(
        self,
        r: DouyinResult,
        task: DouyinTask,
        trace: list[str],
        emit: Callable[[str], None],
        need_cookie_refresh: bool,
        cookie_reason: Optional[str],
    ) -> Optional[DouyinResult]:
        """返回 None 表示继续降级；返回结果表示终止。"""
        reason = r.failure_reason or ""
        if reason in FAIL_FAST_REASONS:
            r.needs_cookie_refresh = need_cookie_refresh
            emit(f"[{r.source}] 内容不可用（{reason}），不换源。")
            return r
        if reason in RETRYABLE_TO_NEXT_SOURCE:
            # 可降级：无论是否有下一个源都继续循环；循环结束由 run 合并为 all_sources_failed
            emit(f"[{r.source}] {describe(reason).message} → 尝试下一个源")
            return None
        if reason in COOKIE_RELATED_REASONS:
            # 尝试不需要 Cookie 的源
            if self._has_cookie_free_next(r.source):
                emit(f"[{r.source}] {describe(reason).message} → 尝试无需 Cookie 的源")
                return None
            r.needs_cookie_refresh = True
            r.source_trace = list(trace)
            return r
        # 其他（cancelled 等）终止
        r.needs_cookie_refresh = need_cookie_refresh
        r.source_trace = list(trace)
        return r

    def _has_next(self, name: str) -> bool:
        idx = self.order.index(name) if name in self.order else -1
        return idx >= 0 and any(
            self.adapters.get(n) is not None and self.adapters.get(n).health()
            for n in self.order[idx + 1:]
        )

    def _has_cookie_free_next(self, name: str) -> bool:
        idx = self.order.index(name) if name in self.order else -1
        if idx < 0:
            return False
        return any(
            self.adapters.get(n) is not None
            and self.adapters.get(n).health()
            and not self.adapters.get(n).needs_cookie()
            for n in self.order[idx + 1:]
        )
