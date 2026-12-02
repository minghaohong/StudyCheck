"""服务器时间锚点：用「服务端时间 + 单调时钟增量」回答"现在几点、还剩多久"。

为什么要这个
------------
学生机器的系统时间可以被手动修改，笔记本休眠、换时区、跨天挂机之后也会漂移。
只要"距截止还有多久"是按本机时钟算的，改一下系统时间就能骗过界面。
（A 的收件箱倒计时就是为此没有直接读本机时钟。）

约定（与 2026-11-17 播放计时修复同一条原则：不伪造证据）
--------------------------------------------------------
1. 锚点只能用服务端下发的 ``server_now`` 建立，**不接受**本机绝对时间当基准；
2. 之后一律按 ``time.monotonic()`` 的增量往前推——本机时钟怎么跳都不影响；
3. 锚点有年龄：超过 ``max_age_seconds`` 就把 ``stale`` 置真。界面要显示"以服务器为准，
   最后校准于 X"，并且**不要**用 stale 的时间判定"已截止"；
4. 断网不续期、不假装同步成功：宁可显示 stale，也不给一个看起来新鲜的假时间。

谁调我 / 我不做什么
-------------------
- 调用方（收件箱倒计时、待办提醒、补时窗口）负责拉时间与显示；
- 本模块不发网络请求、不写盘；锚点只活在本进程内，进程重启后必须重新校准一次。

用法
----
    clock = ServerClock("2026-11-18T22:00:00+08:00")
    clock.now()                                          # 带时区的 UTC 时间
    clock.remaining_seconds("2026-11-19T00:00:00+08:00")  # 距截止还有多少秒
    clock.describe()                                     # {"now": ..., "age_seconds": ..., "stale": False}
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

__all__ = ["ClockError", "ServerClock", "parse_server_time"]

# 服务端下发的无时区时间一律按 UTC 解释（服务端统一用 UTC，展示时再转本地）。
DEFAULT_TZ = timezone.utc


class ClockError(ValueError):
    """无法从给定值建立锚点。消息可以直接展示给学生。"""


def parse_server_time(value: Any) -> datetime:
    """把服务端时间解析成带时区的 UTC ``datetime``。

    接受 ISO 8601 字符串（带时区如 ``+08:00``/``Z`` 均可）、``datetime``、或者 epoch 秒。
    解析不了抛 :class:`ClockError`，不返回 None——静默返回 None 会让调用方退化成读本机时钟。
    """
    if isinstance(value, datetime):
        moment = value
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=DEFAULT_TZ)
        return moment.astimezone(DEFAULT_TZ)

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(float(value), tz=DEFAULT_TZ)
        except (OverflowError, OSError, ValueError) as exc:
            raise ClockError(f"服务端时间无法解析：{value!r}") from exc

    text = str(value or "").strip()
    if not text:
        raise ClockError("服务端没有下发校准时间，暂时以最后校准时间为准。")
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        moment = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ClockError(f"服务端时间格式不对：{text[:32]}") from exc
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=DEFAULT_TZ)
    return moment.astimezone(DEFAULT_TZ)


class ServerClock:
    """一次校准、按单调时钟推进的时间锚点。

    ``max_age_seconds`` 是锚点的"保质期"：超过之后 :attr:`stale` 为真，
    调用方应当提示重新校准，而不是继续用这个时间判截止。
    """

    __slots__ = ("_server_now", "_mono_at_sync", "_monotonic", "_max_age")

    def __init__(
        self,
        server_now: Any,
        *,
        max_age_seconds: float = 300.0,
        monotonic: Callable[[], float] | None = None,
    ) -> None:
        self._server_now = parse_server_time(server_now)
        self._monotonic = monotonic or time.monotonic
        self._mono_at_sync = self._monotonic()
        self._max_age = max(0.0, float(max_age_seconds))

    # ---- 校准信息 ----

    @property
    def synced_server_time(self) -> datetime:
        """本次校准拿到的服务端时间（不会随单调时钟推进）。"""
        return self._server_now

    def elapsed_seconds(self) -> float:
        """距上次校准过了多少秒（单调时钟，永不为负）。"""
        return max(0.0, self._monotonic() - self._mono_at_sync)

    def age_seconds(self) -> float:
        """锚点年龄，与 :meth:`elapsed_seconds` 同义，供界面直接显示。"""
        return self.elapsed_seconds()

    @property
    def stale(self) -> bool:
        """锚点是否已过期（调用方应据此提示重新校准，而不是继续判截止）。"""
        return self.elapsed_seconds() > self._max_age

    # ---- 使用 ----

    def now(self) -> datetime:
        """当前服务端时间（UTC，带时区）。"""
        return self._server_now + timedelta(seconds=self.elapsed_seconds())

    def remaining_seconds(self, deadline: Any) -> float:
        """距某个截止时刻还有多少秒；已过期返回负数（调用方自己决定怎么显示）。"""
        return (parse_server_time(deadline) - self.now()).total_seconds()

    def refresh(self, server_now: Any) -> None:
        """用新回包重新校准。等价于换一个新锚点，但保留同一个对象引用。"""
        self._server_now = parse_server_time(server_now)
        self._mono_at_sync = self._monotonic()

    def describe(self) -> dict[str, Any]:
        """给界面/日志用的快照。``stale`` 为真时界面必须提示"以服务器为准"。"""
        return {
            "now": self.now().isoformat(),
            "synced_server_time": self._server_now.isoformat(),
            "age_seconds": round(self.elapsed_seconds(), 3),
            "max_age_seconds": self._max_age,
            "stale": self.stale,
        }
