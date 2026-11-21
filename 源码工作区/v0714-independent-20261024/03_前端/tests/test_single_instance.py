"""单实例互斥锁回归（2026-11-20 现场 P0）。

现场：学生双击两次，两个 StudyCheck.exe 都绑上 8765，WebView2 数据目录共用，
请求在两个实例间串台 → 「127.0.0.1 未发送任何数据」。端口探活有竞态，
本测试守进程级互斥体这条真正的防线。

不 mock 锁本身——用真实的 OS 原语验证「第二个拿不到、释放后能再拿到」。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from storage import single_instance  # noqa: E402


def test_second_acquire_fails_while_first_guard_alive(tmp_path: Path):
    """第一个实例持有锁时，第二个实例必须拿不到（返回 None）。"""
    guard = single_instance.acquire_instance_lock(tmp_path / "instance.lock")
    try:
        if guard is None:
            pytest.skip("本机无法创建单实例锁（权限/沙箱），放行是设计内行为")
        second = single_instance.acquire_instance_lock(tmp_path / "instance.lock")
        assert second is None, "已有实例时第二个进程必须被拒绝，否则两个窗口共用 WebView2 数据会串台"
    finally:
        if guard is not None:
            guard.release()


def test_lock_reacquirable_after_release(tmp_path: Path):
    """第一个实例正常退出（释放 guard）后，新实例应能重新拿到锁。"""
    first = single_instance.acquire_instance_lock(tmp_path / "instance.lock")
    if first is None:
        pytest.skip("本机无法创建单实例锁（权限/沙箱），放行是设计内行为")
    first.release()
    second = single_instance.acquire_instance_lock(tmp_path / "instance.lock")
    try:
        assert second is not None, "进程退出后锁必须自动释放，否则软件再打不开"
    finally:
        if second is not None:
            second.release()


def test_guard_release_is_idempotent(tmp_path: Path):
    """guard.release() 调多次不能报错——退出路径可能重复调用。"""
    guard = single_instance.acquire_instance_lock(tmp_path / "instance.lock")
    if guard is None:
        pytest.skip("本机无法创建单实例锁（权限/沙箱），放行是设计内行为")
    guard.release()
    guard.release()


def test_main_checks_instance_lock_before_startup(monkeypatch, tmp_path: Path):
    """main 必须在任何初始化前检查互斥锁；拿不到就直接返回，绝不建服务/WebView。"""
    import web_desktop_app

    called: list[str] = []
    monkeypatch.setattr(single_instance, "acquire_instance_lock", lambda *a, **k: None)
    monkeypatch.setattr(web_desktop_app, "_notify_already_running", lambda: called.append("notify"))
    monkeypatch.setattr(web_desktop_app, "_already_running", lambda: called.append("probe") or False)
    monkeypatch.setattr(
        web_desktop_app.startup_storage_check,
        "ensure_startup_storage_ready",
        lambda: called.append("storage"),
    )
    monkeypatch.setattr(web_desktop_app.actions, "prepare_first_run", lambda: called.append("first_run"))

    monkeypatch.setattr(sys, "argv", ["StudyCheck.exe"])
    web_desktop_app.main()

    assert called == ["notify"], (
        f"拿不到锁时应在建服务前就退出，实际走到了 {called}"
    )
