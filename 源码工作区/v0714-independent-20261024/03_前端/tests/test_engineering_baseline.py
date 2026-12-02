"""工程基线三个复用件的回归测试（2026-11-18 引入）。

对标的来源：A 产品的源码里，这三件事都是"抄在每个页面里"的局部实现——
服务端时间锚点写在收件箱倒计时里、单飞写在云备份 controller 里、校验文案手写在各模块。
我们抽成可复用的三个模块，并且**把它们的约束写成测试**（这是本次比 A 多做的一步）：

1. ``services/server_clock.py``   服务端时间 + 单调时钟锚点，断网/改系统时间都骗不过；
2. ``services/single_flight.py``   同 key 后台任务只跑一份，异常不缓存；
3. ``services/user_messages.py``   校验文案统一口径：上限 + 没改用户内容。
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from services import single_flight, user_messages
from services.server_clock import ClockError, ServerClock, parse_server_time


# ---------------------------------------------------------------- server_clock


class FakeMonotonic:
    """可手动推进的单调时钟（真实 monotonic 不能 mock 成定值，会掩盖时间推进逻辑）。"""

    def __init__(self, start: float = 0.0) -> None:
        self.value = start

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += seconds


def test_clock_advances_with_monotonic_not_wall_clock() -> None:
    """锚点之后按单调时钟推进：本机时间被改也不影响。"""
    fake = FakeMonotonic(100.0)
    clock = ServerClock("2026-11-18T22:00:00+08:00", monotonic=fake)
    assert clock.now().isoformat() == "2026-11-18T14:00:00+00:00"
    fake.advance(30.0)
    assert clock.elapsed_seconds() == pytest.approx(30.0)
    assert clock.now().isoformat() == "2026-11-18T14:00:30+00:00"


def test_clock_marks_stale_after_max_age() -> None:
    """超过保质期必须置 stale，让界面提示"以服务器为准"，而不是继续判截止。"""
    fake = FakeMonotonic()
    clock = ServerClock("2026-11-18T00:00:00Z", max_age_seconds=10, monotonic=fake)
    assert clock.stale is False
    fake.advance(11.0)
    assert clock.stale is True


def test_clock_remaining_seconds_handles_timezone() -> None:
    """截止时间带 +08:00、锚点是 UTC，也要算对。"""
    clock = ServerClock("2026-11-18T14:00:00+00:00", monotonic=FakeMonotonic())
    remaining = clock.remaining_seconds("2026-11-18T22:30:00+08:00")
    assert remaining == pytest.approx(1800.0)


def test_clock_refresh_resets_age() -> None:
    fake = FakeMonotonic()
    clock = ServerClock("2026-11-18T00:00:00Z", max_age_seconds=10, monotonic=fake)
    fake.advance(11.0)
    assert clock.stale is True
    clock.refresh("2026-11-18T00:01:00Z")
    assert clock.stale is False
    assert clock.elapsed_seconds() == pytest.approx(0.0)
    assert clock.synced_server_time.isoformat() == "2026-11-18T00:01:00+00:00"


def test_parse_server_time_accepts_iso_z_epoch_and_naive() -> None:
    assert parse_server_time("2026-11-18T00:00:00Z").isoformat() == "2026-11-18T00:00:00+00:00"
    assert parse_server_time(0).isoformat() == "1970-01-01T00:00:00+00:00"
    # 无时区按 UTC 解释（服务端统一 UTC 下发）
    assert parse_server_time("2026-11-18T00:00:00").isoformat() == "2026-11-18T00:00:00+00:00"


def test_parse_server_time_rejects_garbage_instead_of_returning_none() -> None:
    """解析失败必须抛，不能返回 None——否则调用方会悄悄退化成本机时钟。"""
    with pytest.raises(ClockError):
        parse_server_time("昨天下午")
    with pytest.raises(ClockError):
        parse_server_time("")


# --------------------------------------------------------------- single_flight


def _capture(fn):
    """执行 fn，返回 ("ok", 值) 或 ("异常类型", 消息)，便于跨线程收集。"""
    try:
        return ("ok", fn())
    except BaseException as exc:  # noqa: BLE001 - 只用于测试观察
        return (type(exc).__name__, str(exc))


def test_same_key_executes_once_and_shares_result() -> None:
    flight = single_flight.SingleFlight()
    calls: list[int] = []
    entered = threading.Event()
    release = threading.Event()

    def work() -> str:
        calls.append(1)
        entered.set()
        release.wait(2)
        return "ok"

    results: list[tuple[str, object]] = []
    leader = threading.Thread(target=lambda: results.append(_capture(lambda: flight.run("k", work))))
    leader.start()
    assert entered.wait(2)

    followers = [
        threading.Thread(target=lambda: results.append(_capture(lambda: flight.run("k", work))))
        for _ in range(3)
    ]
    for thread in followers:
        thread.start()
    time.sleep(0.05)
    assert flight.in_flight("k") is True

    release.set()
    leader.join(2)
    for thread in followers:
        thread.join(2)

    assert len(calls) == 1, "同 key 只应真正执行一次"
    assert results == [("ok", "ok")] * 4
    assert len(flight) == 0


def test_different_keys_run_independently() -> None:
    flight = single_flight.SingleFlight()
    calls: list[str] = []

    def work(key: str) -> str:
        calls.append(key)
        return key

    assert flight.run("a", lambda: work("a")) == "a"
    assert flight.run("b", lambda: work("b")) == "b"
    assert calls == ["a", "b"]


def test_error_is_shared_with_waiters_and_not_cached() -> None:
    flight = single_flight.SingleFlight()
    entered = threading.Event()
    release = threading.Event()

    def boom() -> str:
        entered.set()
        release.wait(2)
        raise RuntimeError("网络断了")

    seen: list[tuple[str, object]] = []
    leader = threading.Thread(target=lambda: seen.append(_capture(lambda: flight.run("k", boom))))
    leader.start()
    assert entered.wait(2)
    follower = threading.Thread(target=lambda: seen.append(_capture(lambda: flight.run("k", boom))))
    follower.start()
    time.sleep(0.05)
    release.set()
    leader.join(2)
    follower.join(2)

    assert len(seen) == 2
    assert all(item == ("RuntimeError", "网络断了") for item in seen)
    # 不缓存：下一次调用会重新执行
    assert flight.run("k", lambda: "second") == "second"


# --------------------------------------------------------------- user_messages


def test_limit_message_names_field_cap_and_promise() -> None:
    message = user_messages.limit("标题", max_value=160, unit="字")
    assert "标题" in message
    assert "160" in message
    assert "没有被截断" in message
    assert "title" not in message, "对外文案不能出现内部字段名"


def test_limit_supports_lower_bound() -> None:
    message = user_messages.limit("预计时长", min_value=5, unit="分钟")
    assert "至少 5分钟" in message
    assert "没有被修改" in message


def test_limit_requires_a_bound() -> None:
    with pytest.raises(ValueError):
        user_messages.limit("标题")


def test_missing_and_bad_format() -> None:
    assert user_messages.missing("计划日期").startswith("请填写计划日期")
    formatted = user_messages.bad_format("计划日期", expect="日期，例如 2026-11-20")
    assert "格式不对" in formatted and "2026-11-20" in formatted


def test_check_text_covers_required_length_and_ok() -> None:
    assert user_messages.check_text("标题", "  ", required=True).startswith("请填写标题")
    assert user_messages.check_text("标题", "", required=False) is None
    assert "160" in user_messages.check_text("标题", "字" * 161, max_chars=160)
    assert user_messages.check_text("标题", "字" * 160, max_chars=160) is None
    assert "至少 5字" in user_messages.check_text("备注", "abc", min_chars=5)


def test_check_int_covers_range_and_format() -> None:
    assert "格式不对" in user_messages.check_int("预计时长", "二十五", minimum=5)
    assert "最多 120" in user_messages.check_int("预计时长", 121, maximum=120, unit="分钟")
    assert "至少 5" in user_messages.check_int("预计时长", 3, minimum=5, unit="分钟")
    assert user_messages.check_int("预计时长", 25, minimum=5, maximum=120) is None
    assert user_messages.check_int("备注", None, required=False) is None


def test_check_file_size_uses_mb_and_file_promise() -> None:
    limit_bytes = 20 * 1024 * 1024
    assert user_messages.check_file_size("单个附件", limit_bytes, max_bytes=limit_bytes) is None
    message = user_messages.check_file_size("单个附件", limit_bytes + 1, max_bytes=limit_bytes)
    assert "单个附件最多 20MB" in message
    assert "原文件没有被改动" in message
    assert "内容没有被截断" not in message, "文件类错误不能说成'输入内容被截断'"


def test_promise_can_be_overridden() -> None:
    custom = user_messages.limit("标题", max_value=10, promise="你写的内容不会被保存，请缩短后重试。")
    assert custom.endswith("你写的内容不会被保存，请缩短后重试。")


def test_attachment_upload_uses_shared_messages() -> None:
    """真实调用点：附件上传的两条校验必须走统一文案（不再各写一句）。"""
    from learning import progress_store

    oversized = b"x" * (progress_store.ATTACHMENT_MAX_BYTES + 1)
    with pytest.raises(ValueError) as too_big:
        progress_store.upload_homework_attachment(Path("any.md"), "v1", "k1", "a.png", oversized)
    assert "最多 20MB" in str(too_big.value)
    assert "原文件没有被改动" in str(too_big.value)

    with pytest.raises(ValueError) as no_name:
        progress_store.upload_homework_attachment(Path("any.md"), "v1", "k1", "", b"x")
    assert "请填写附件文件名" in str(no_name.value)
