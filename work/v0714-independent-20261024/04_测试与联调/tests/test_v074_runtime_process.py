# -*- coding: utf-8 -*-
"""v0.7.4 客户端启动器「真实运行」验收。

前面的热更新测试验的是决策函数；这一套验的是**启动器真的会怎么做**：

1. 指针指向别的版本时，真的用子进程把新版本拉起来（不是只返回个字符串）；
2. 拉起时带上 HANDOFF 环境变量；已经交接过一次就不再拉（防止互相拉起死循环）；
3. 目标 exe 不存在时不交接，程序照常往下走（不能把学生卡在空指针上）；
4. 上次启动没起来的遗留标记，会真的写进 current.json 的 fail_count（文件级验证）。

子进程是真的 subprocess.Popen（用一层薄封装记录下来，便于断言环境与目标）。
"""

from __future__ import annotations

import subprocess
import sys
import types
from pathlib import Path

import pytest
from tests._layout import client_root

APP_ROOT = client_root()
sys.path.insert(0, str(APP_ROOT))

import client_launcher  # noqa: E402
from update import version_manager as vm  # noqa: E402


class PopenRecorder:
    """记录调用参数，同时真的把子进程拉起来（只跑立即结束的命令）。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def __call__(self, args, **kwargs):
        self.calls.append({"args": list(args), "env": dict(kwargs.get("env") or {})})
        return subprocess.Popen(args, **kwargs)


@pytest.fixture()
def recorder(monkeypatch):
    rec = PopenRecorder()
    # 只替换 client_launcher 命名空间里的 subprocess 引用：
    # 直接改全局 subprocess.Popen 会把测试框架自身的子进程调用全记下来。
    monkeypatch.setattr(client_launcher, "subprocess", types.SimpleNamespace(Popen=rec))
    return rec


@pytest.fixture()
def app_base(tmp_path, monkeypatch):
    base = vm.ensure_layout(tmp_path / "app")
    monkeypatch.setenv("STUDYCHECK_APP_BASE", str(base.base))

    old_dir = base.base / "versions" / "0.7.3"
    (old_dir / "system").mkdir(parents=True)
    old_exe = old_dir / "system" / "StudyCheck.exe"
    old_exe.write_text("old", encoding="utf-8")

    new_dir = base.base / "versions" / "0.7.4"
    (new_dir / "system").mkdir(parents=True)
    new_exe = new_dir / "system" / "StudyCheck.exe"
    new_exe.write_text("new", encoding="utf-8")

    vm.activate(base.base, "0.7.3")
    return base, old_exe, new_exe


def _freeze(monkeypatch, exe: Path):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe), raising=False)
    monkeypatch.setattr(sys, "argv", [str(exe), "-c", "pass"], raising=False)


def _stub_ui(monkeypatch):
    """把界面入口换成记录器：验证「有没有真的走到启动界面这一步」。"""
    calls: list[str] = []
    module = types.SimpleNamespace(main=lambda: calls.append("ui"))
    monkeypatch.setitem(sys.modules, "web_desktop_app", module)
    return calls


def test_launcher_really_spawns_new_version(app_base, monkeypatch, recorder):
    """指针指向 0.7.4、当前进程是 0.7.3 → 真拉起 0.7.4 并退出自己。"""
    base, old_exe, new_exe = app_base
    # 先把真实 python 记下来：_freeze 之后 sys.executable 会被改成假 exe
    python_exe = sys.executable
    vm.atomic_write_json(
        base.current_json,
        {
            "version": "0.7.4",
            "path": str(new_exe.parent),
            # 用真实 python 当"新版本"，配合 -c pass 立即退出，避免子进程挂住
            "exe": python_exe,
            "previous": {"version": "0.7.3", "path": str(old_exe.parent)},
            "fail_count": 0,
        },
    )
    _freeze(monkeypatch, old_exe)
    monkeypatch.setattr(client_launcher, "_hot_update_base", lambda: base.base)
    started = _stub_ui(monkeypatch)

    client_launcher.main()

    assert len(recorder.calls) == 1, "必须真的拉起一次新版本"
    assert recorder.calls[0]["args"][0] == python_exe
    # 交接必须带 HANDOFF 标记，否则新版本会反过来再拉一次
    assert recorder.calls[0]["env"].get("STUDYCHECK_HANDOFF") == "1"
    # 自己不启动界面
    assert started == []


def test_handoff_is_skipped_when_already_handed_off(app_base, monkeypatch, recorder):
    """已经交接过一次，不能无限互相拉起。"""
    base, old_exe, new_exe = app_base
    vm.atomic_write_json(
        base.current_json,
        {"version": "0.7.4", "path": str(new_exe.parent), "exe": sys.executable, "previous": {}, "fail_count": 0},
    )
    _freeze(monkeypatch, old_exe)
    monkeypatch.setenv("STUDYCHECK_HANDOFF", "1")
    monkeypatch.setattr(client_launcher, "_hot_update_base", lambda: base.base)
    started = _stub_ui(monkeypatch)

    client_launcher.main()
    assert recorder.calls == []
    assert started == ["ui"]


def test_missing_target_exe_falls_through_to_ui(app_base, monkeypatch, recorder):
    """指针指向的版本整个没了 —— 不能卡住，照常启动当前程序。

    （只删 exe 不算：版本目录里还能找到同名入口，那是应该正常交接的。）
    """
    base, old_exe, new_exe = app_base
    vm.atomic_write_json(
        base.current_json,
        {
            "version": "0.7.9",
            "path": str(base.base / "versions" / "0.7.9"),
            "exe": str(base.base / "versions" / "0.7.9" / "system" / "StudyCheck.exe"),
            "previous": {},
            "fail_count": 0,
        },
    )
    _freeze(monkeypatch, old_exe)
    monkeypatch.setattr(client_launcher, "_hot_update_base", lambda: base.base)
    started = _stub_ui(monkeypatch)

    client_launcher.main()
    assert recorder.calls == []
    assert started == ["ui"]


def test_leftover_start_marker_is_recorded_on_disk(app_base, monkeypatch, recorder):
    """上次没起来留下的标记，必须真的落到 current.json 的 fail_count 里。"""
    base, old_exe, _new_exe = app_base
    vm.atomic_write_json(
        base.current_json,
        {"version": "0.7.3", "path": str(old_exe.parent), "exe": str(old_exe), "previous": {}, "fail_count": 0},
    )
    vm.mark_start_begin(base.base)  # 上次启动留下的、没被清掉的标记

    _freeze(monkeypatch, old_exe)
    monkeypatch.setattr(client_launcher, "_hot_update_base", lambda: base.base)
    started = _stub_ui(monkeypatch)

    client_launcher.main()

    current = vm.read_current(base.base)
    assert current["fail_count"] == 1, "遗留标记应当记一次失败"
    # 旧标记已被消费，并换成"本次启动"的新标记（下次没起来还能再记一次）
    fresh = vm.consume_start_marker(base.base)
    assert fresh.get("version") == "0.7.3"
    assert vm.consume_start_marker(base.base) == {}
    assert started == ["ui"]


def test_self_check_command_returns_zero():
    """`StudyCheck.exe --self-check` 在真实环境下必须返回 0（否则热更新永远过不了自检）。"""
    result = subprocess.run(
        [sys.executable, "client_launcher.py", "--self-check"],
        cwd=str(APP_ROOT),
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, f"自检失败：{result.stdout}{result.stderr}"
    assert "self-check ok" in (result.stdout or "")
