"""跨进程写保护（2026-11-04，清单 A8/A9）。

进程内线程锁挡不住「开了两个窗口」「双击两次」「更新器和主程序同时写」。
这里用真进程验证：
1. 同一文件同时只允许一个持有者，第二个在超时后明确报错（不静默失败）；
2. 多进程并发做「读-改-写」，最终所有卡片都在。
"""

from __future__ import annotations

import json
import multiprocessing as mp
import sys
import time
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from learning import progress_io  # noqa: E402
from storage.file_lock import FileLockTimeout, exclusive_file_lock  # noqa: E402


def _hold_lock_worker(path_text: str, ready_text: str, hold_seconds: float) -> None:
    from storage.file_lock import exclusive_file_lock as _lock

    with _lock(Path(path_text)):
        Path(ready_text).write_text("locked", encoding="utf-8")
        time.sleep(hold_seconds)


def _append_cards_worker(path_text: str, prefix: str, rounds: int) -> None:
    from learning import progress_io as _io

    path = Path(path_text)
    for index in range(rounds):
        data = _io.load_progress(path)
        courses = data.setdefault("courses", {})
        course = courses.setdefault("course", {"items": {}})
        items = course.setdefault("items", {})
        items[f"{prefix}-{index}"] = {"homework_status": "saved"}
        _io.save_progress(path, data)


def _ctx() -> mp.context.BaseContext:
    # Windows 只能 spawn；显式指定，避免不同机器默认值不同导致测试行为不一致。
    return mp.get_context("spawn")


def test_second_process_gets_a_clear_timeout(tmp_path) -> None:
    target = tmp_path / "learning_progress.json"
    target.write_text("{}", encoding="utf-8")
    ready = tmp_path / "ready.flag"

    holder = _ctx().Process(target=_hold_lock_worker, args=(str(target), str(ready), 0.8))
    holder.start()
    try:
        deadline = time.monotonic() + 10
        while not ready.exists():
            if time.monotonic() > deadline:
                pytest.fail("持锁进程没有及时拿到锁")
            time.sleep(0.02)

        with pytest.raises(FileLockTimeout) as excinfo:
            with exclusive_file_lock(target, timeout=0.2):
                pass
        assert "另一个窗口正在保存" in str(excinfo.value)
    finally:
        holder.join(timeout=15)
        assert holder.exitcode == 0

    # 持锁进程退出后必须能正常拿到锁，不能留下"永久占用"
    with exclusive_file_lock(target, timeout=5):
        pass


def test_concurrent_processes_do_not_lose_cards(tmp_path) -> None:
    target = tmp_path / "learning_progress.json"
    target.write_text(json.dumps({"courses": {}}), encoding="utf-8")
    prefixes = ("a", "b", "c")
    rounds = 8

    processes = [
        _ctx().Process(target=_append_cards_worker, args=(str(target), prefix, rounds))
        for prefix in prefixes
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(timeout=120)
        assert process.exitcode == 0, f"子进程异常退出：{process.exitcode}"

    payload = json.loads(target.read_text(encoding="utf-8"))
    items = payload["courses"]["course"]["items"]
    expected = {f"{prefix}-{index}" for prefix in prefixes for index in range(rounds)}
    assert expected.issubset(set(items)), f"丢了 {sorted(expected - set(items))}"


def test_progress_save_still_merges_disk_state_under_lock(tmp_path) -> None:
    """加锁不能改变原有语义：盘上更新的 item 仍要合并进来。"""
    target = tmp_path / "learning_progress.json"
    target.write_text(
        json.dumps({"courses": {"course": {"items": {"on-disk": {"homework_status": "saved"}}}}}),
        encoding="utf-8",
    )
    incoming = {"courses": {"course": {"items": {"in-memory": {"homework_status": "saved"}}}}}

    progress_io.save_progress(target, incoming)

    items = json.loads(target.read_text(encoding="utf-8"))["courses"]["course"]["items"]
    assert set(items) >= {"on-disk", "in-memory"}


def test_write_progress_atomic_retries_winerror5_then_succeeds(tmp_path, monkeypatch) -> None:
    """WinError 5 瞬时占用时 replace 应重试而不是直接失败。"""
    from pathlib import Path as _Path

    target = tmp_path / "learning_progress.json"
    target.write_text(json.dumps({"courses": {}}), encoding="utf-8")
    calls = {"n": 0}
    real_replace = _Path.replace

    def flaky_replace(self, dst):
        calls["n"] += 1
        if calls["n"] <= 2:
            err = PermissionError(13, "Permission denied")
            err.winerror = 5
            raise err
        return real_replace(self, dst)

    monkeypatch.setattr(_Path, "replace", flaky_replace)
    progress_io.save_progress(
        target, {"courses": {"course": {"items": {"retry-ok": {"homework_status": "saved"}}}}}
    )
    assert calls["n"] == 3
    items = json.loads(target.read_text(encoding="utf-8"))["courses"]["course"]["items"]
    assert "retry-ok" in items


def test_write_progress_atomic_gives_up_after_winerror5_retries(tmp_path, monkeypatch) -> None:
    """WinError 5 一直占着时，重试耗尽后应原样抛出、且不留临时文件。"""
    from pathlib import Path as _Path

    target = tmp_path / "learning_progress.json"
    target.write_text(json.dumps({"courses": {}}), encoding="utf-8")
    calls = {"n": 0}

    def always_denied(self, dst):
        calls["n"] += 1
        err = PermissionError(13, "Permission denied")
        err.winerror = 5
        raise err

    monkeypatch.setattr(_Path, "replace", always_denied)
    with pytest.raises(PermissionError):
        progress_io.save_progress(
            target, {"courses": {"course": {"items": {"never": {"homework_status": "saved"}}}}}
        )
    assert calls["n"] == 10
    assert json.loads(target.read_text(encoding="utf-8")) == {"courses": {}}
    assert list(tmp_path.glob("*.tmp")) == []
