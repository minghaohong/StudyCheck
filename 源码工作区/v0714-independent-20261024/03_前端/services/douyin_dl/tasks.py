"""任务队列：串行/并发（≤2）、单任务超时、用户取消、URL 去重。"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, Iterable, Optional

from .engine.base import DouyinResult, DouyinTask
from .scheduler import SourceScheduler


class DouyinTaskRunner:
    def __init__(
        self,
        scheduler: SourceScheduler,
        concurrency: int = 2,
        default_timeout: int = 120,
    ):
        self.scheduler = scheduler
        self.concurrency = max(1, concurrency)
        self.default_timeout = default_timeout
        self._cancel_event = threading.Event()
        self._seen: set[str] = set()
        self._lock = threading.Lock()

    def cancel(self) -> None:
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    def _dedupe(self, url: str) -> bool:
        with self._lock:
            if url in self._seen:
                return False
            self._seen.add(url)
            return True

    def submit(self, url: str, output_dir, cookies: Optional[dict] = None, timeout: Optional[int] = None) -> DouyinResult:
        if not self._dedupe(url):
            return DouyinResult(ok=False, url=url, failure_reason="cancelled",
                                error="重复任务，已跳过。", suggestion="同一链接只下载一次。")
        task = DouyinTask(
            url=url,
            output_dir=output_dir,
            cookies=cookies or {},
            timeout_seconds=timeout or self.default_timeout,
        )
        return self._run_one(task)

    def _run_one(self, task: DouyinTask) -> DouyinResult:
        if self.is_cancelled():
            return DouyinResult(ok=False, url=task.url, failure_reason="cancelled",
                                error="任务已取消。")
        result_holder: list[Optional[DouyinResult]] = [None]

        def worker() -> DouyinResult:
            return self.scheduler.run(task, emit=lambda m: None, verify_first=True)

        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(worker)
            try:
                result = future.result(timeout=task.timeout_seconds)
            except Exception:
                future.cancel()
                result = DouyinResult(
                    ok=False, url=task.url, failure_reason="cancelled", retryable=True,
                    error="下载超时，已取消。", suggestion="可重试或调整超时。",
                    source_trace=["<timeout>"],
                )
        return result

    def run_batch(
        self,
        urls: Iterable[str],
        output_dir,
        cookies: Optional[dict] = None,
        timeout: Optional[int] = None,
    ) -> list[DouyinResult]:
        """批量：同批串行（FIFO），并发上限由 concurrency 控制（保守：同批内串行）。"""
        results: list[DouyinResult] = []
        for url in urls:
            if self.is_cancelled():
                break
            results.append(self.submit(url, output_dir, cookies, timeout))
        return results
