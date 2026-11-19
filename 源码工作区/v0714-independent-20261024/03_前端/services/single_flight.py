"""同一 key 的后台任务只跑一份（单飞）。

为什么要这个（抄 A 的教训，做得更硬）
------------------------------------
A 的云备份控制器写明"一次只跑一个同步"，否则同一账号范围会被并发拉两遍：浪费流量，
而且两条回包会互相覆盖本地状态。我们这边现在靠调用方自觉（每个 controller 自己判断
"有没有在跑"），漏一处就会出现并发重复拉取。

约定
----
1. 按 key 单飞：不同 key 互不影响（不同账号、不同课程各跑各的）；
2. 同 key 并发调用时**只有一个**真正执行，其余等它的结果——不报错、不排队、不重复跑；
3. 执行抛异常时，所有等待者拿到同一个异常实例，且**不缓存**：下一次调用会重新执行；
4. 只保证本进程内单飞；跨进程靠服务端幂等键（见 ``storage/submission_outbox.py``）。

谁调我 / 我不做什么
-------------------
- 调用方把"要跑的那段活"作为 ``fn`` 传进来，自己负责定时、重试上限与错误展示；
- 本模块不做调度、不做超时、不吞异常、不改返回值；
- **不要在 ``fn`` 里对同一个 key 再调 ``run``**，那会自己等自己（死锁）。

用法
----
    flight = SingleFlight()
    result = flight.run("sync:stu-001", lambda: fetch_and_store("stu-001"))
"""

from __future__ import annotations

import threading
from typing import Any, Callable, Dict

__all__ = ["SingleFlight"]


class _Call:
    """一次真正的执行；等待者共用一个实例，拿到同一个结果或同一个异常。"""

    __slots__ = ("done", "result", "error")

    def __init__(self) -> None:
        self.done = threading.Event()
        self.result: Any = None
        self.error: BaseException | None = None


class SingleFlight:
    """按 key 去重的执行器；线程安全，可跨线程共享同一个实例。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._calls: Dict[Any, _Call] = {}

    def __len__(self) -> int:
        with self._lock:
            return len(self._calls)

    def in_flight(self, key: Any) -> bool:
        """这个 key 现在是否有任务在跑（给界面显示"同步中"用）。"""
        with self._lock:
            return key in self._calls

    def run(self, key: Any, fn: Callable[[], Any]) -> Any:
        """执行 ``fn``；同 key 已有执行时等它的结果。

        ``fn`` 的返回值原样返回；``fn`` 抛出的异常会在所有等待者处重新抛出。
        """
        with self._lock:
            existing = self._calls.get(key)
            leader = existing is None
            if leader:
                call = _Call()
                self._calls[key] = call
            else:
                call = existing

        if not leader:
            # 后来者：不执行，只等。异常在这里重抛同一个实例，调用方看到的和 leader 一致。
            call.done.wait()
            if call.error is not None:
                raise call.error
            return call.result

        try:
            call.result = fn()
        except BaseException as exc:  # noqa: BLE001 - 原样转交给所有等待者，不做包装
            call.error = exc
            raise
        finally:
            # 先摘掉 key 再唤醒等待者：唤醒后新的调用必须能立刻开下一轮，而不是排到旧执行上。
            with self._lock:
                self._calls.pop(key, None)
            call.done.set()
        return call.result
