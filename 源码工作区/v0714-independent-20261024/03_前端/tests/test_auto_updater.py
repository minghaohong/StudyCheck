"""后台自动更新的调度逻辑测试（2026-11-19）。

覆盖四类约束：
1. 节流：不到点不查、失败后按更短间隔重试；
2. 只写 pending 不 activate：`prepare` 成功即止，生效留给下次启动；
3. 坏包不无限重下：同版本连续 3 次失败就放弃，等清单换版本；
4. 状态可解释：每个分支都有能给人看的一句话，坏状态文件不炸启动。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from services import auto_updater as au

NOW = 1_700_000_000.0


def manifest(version: str = "0.11.5", *, newer: bool = True, hot: bool = True) -> dict:
    return {
        "remote_version": version,
        "newer": newer,
        "hot_update_ready": hot,
        "portable_url": "https://example.com/StudyCheck-0.11.5-portable.zip" if hot else "",
    }


def run(tmp_path: Path, manifest_obj, *, prepare=None, pending=None, now=NOW, **kwargs):
    return au.run_once(
        current_version="0.11.4",
        fetch_manifest=lambda: manifest_obj,
        prepare=prepare or (lambda _m: None),
        pending_version=pending,
        now=now,
        user_data_dir=tmp_path,
        **kwargs,
    )


def test_should_check_prefers_next_check_timestamp(tmp_path: Path) -> None:
    state = au._empty_state()
    assert au.should_check(state, now=NOW)[0] is True

    # 有 next_check_ts 就只认它（失败退避 30 分钟不能被 6 小时正常间隔盖掉）
    state["checked_ts"] = NOW
    state["next_check_ts"] = NOW + 1800
    assert au.should_check(state, now=NOW + 60) == (False, "还没到下次检查时间")
    assert au.should_check(state, now=NOW + 1801)[0] is True

    # 没有 next_check_ts 时退回按 interval 节流
    state["next_check_ts"] = 0
    assert au.should_check(state, now=NOW + 60) == (False, "本轮检查间隔未到")
    assert au.should_check(state, now=NOW + 6 * 3600 + 1)[0] is True


def test_new_version_is_downloaded_once_and_ready(tmp_path: Path) -> None:
    calls: list[dict] = []
    state = run(tmp_path, manifest(), prepare=lambda m: calls.append(m))

    assert state["stage"] == au.STAGE_READY
    assert state["ready_version"] == "0.11.5"
    assert len(calls) == 1
    assert "0.11.5" in au.describe(state)
    assert "下次启动" in au.describe(state)

    # 落盘可读，且没有留下半截临时文件
    saved = json.loads((tmp_path / au.STATE_FILENAME).read_text(encoding="utf-8"))
    assert saved["stage"] == au.STAGE_READY
    assert not list(tmp_path.glob("*.tmp"))


def test_up_to_date_does_not_download(tmp_path: Path) -> None:
    calls: list[object] = []
    state = run(tmp_path, manifest("0.11.4", newer=False), prepare=lambda m: calls.append(m))
    assert state["stage"] == au.STAGE_UP_TO_DATE
    assert calls == []
    assert "最新版本" in au.describe(state)


def test_manifest_without_portable_package_falls_back_to_manual(tmp_path: Path) -> None:
    calls: list[object] = []
    state = run(tmp_path, manifest(hot=False), prepare=lambda m: calls.append(m))
    assert state["stage"] == au.STAGE_MANUAL
    assert calls == []
    assert "手动安装" in au.describe(state)


def test_pending_from_previous_run_skips_download(tmp_path: Path) -> None:
    calls: list[object] = []
    state = run(tmp_path, manifest(), prepare=lambda m: calls.append(m), pending=lambda: "0.11.5")
    assert state["stage"] == au.STAGE_READY
    assert calls == []


def test_failure_retries_sooner_and_gives_up_after_three(tmp_path: Path) -> None:
    def boom(_m):
        raise ValueError("校验失败，已拒绝安装")

    first = run(tmp_path, manifest(), prepare=boom)
    assert first["stage"] == au.STAGE_FAILED
    assert first["failures"] == 1
    assert first["next_check_ts"] == pytest.approx(NOW + au.DEFAULT_RETRY_MINUTES * 60)
    assert "1/3" in au.describe(first)

    # 第二次：时间推到重试点之后
    second = run(tmp_path, manifest(), prepare=boom, now=NOW + au.DEFAULT_RETRY_MINUTES * 60 + 1)
    assert second["failures"] == 2

    third = run(tmp_path, manifest(), prepare=boom, now=NOW + 2 * au.DEFAULT_RETRY_MINUTES * 60 + 2)
    assert third["failures"] == 3
    assert third["stage"] == au.STAGE_GAVE_UP
    assert "已暂停" in au.describe(third)

    # 第四次：同一版本不再尝试下载
    calls: list[object] = []
    fourth = run(tmp_path, manifest(), prepare=lambda m: calls.append(m), now=NOW + 86400)
    assert fourth["stage"] == au.STAGE_GAVE_UP
    assert calls == []

    # 清单换成新版本后重新开始（放弃后的下一次检查是 6 小时后，这里跨过去）
    fifth = run(tmp_path, manifest("0.11.6"), prepare=lambda m: calls.append(m), now=NOW + 120000)
    assert fifth["stage"] == au.STAGE_READY
    assert len(calls) == 1


def test_manifest_fetch_failure_is_recorded_not_raised(tmp_path: Path) -> None:
    def boom():
        raise OSError("网络不可用")

    state = au.run_once(
        current_version="0.11.4",
        fetch_manifest=boom,
        prepare=lambda _m: None,
        now=NOW,
        user_data_dir=tmp_path,
    )
    assert state["stage"] == au.STAGE_FAILED
    assert "网络不可用" in state["message"]


def test_corrupt_state_file_falls_back_to_empty(tmp_path: Path) -> None:
    (tmp_path / au.STATE_FILENAME).write_text("{ 坏掉的 json", encoding="utf-8")
    state = au.load_state(tmp_path)
    assert state["stage"] == au.STAGE_IDLE
    assert state["failures"] == 0


def test_describe_covers_every_stage() -> None:
    stages = [
        (au.STAGE_IDLE, "尚未检查"),
        (au.STAGE_CHECKING, "正在检查"),
        (au.STAGE_UP_TO_DATE, "最新版本"),
        (au.STAGE_READY, "下次启动"),
        (au.STAGE_MANUAL, "手动安装"),
    ]
    for stage, keyword in stages:
        state = {**au._empty_state(), "stage": stage, "current_version": "0.11.4", "ready_version": "0.11.5"}
        assert keyword in au.describe(state), stage


def test_background_worker_can_be_disabled(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv(au.ENV_DISABLE, "0")
    assert au.background_enabled() is False
    monkeypatch.setattr(au, "_WORKER_STARTED", False)
    assert au.start_background_worker(delay_seconds=0) is False


def test_background_worker_starts_only_once(monkeypatch) -> None:
    """进程内只起一个线程；第二次调用必须直接被拒（否则会并发出多个下载）。"""
    monkeypatch.delenv(au.ENV_DISABLE, raising=False)
    monkeypatch.setattr(au, "_WORKER_STARTED", False)
    assert au.start_background_worker(delay_seconds=3600) is True
    assert au.start_background_worker(delay_seconds=3600) is False
