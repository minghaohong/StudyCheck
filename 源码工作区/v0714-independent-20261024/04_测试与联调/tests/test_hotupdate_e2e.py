# -*- coding: utf-8 -*-
"""热更新端到端（离线）：下载便携包 → 校验 → 解压 → 登记 → 自检 → 待激活。

关键约束（都是"错了会坑学生"的）：

1. 整个过程**不能动 current.json** —— 学生正在答题时更新必须无感；
2. SHA-256 对不上必须拒绝，且不能留下半截的 .download；
3. 自检不过必须写 pending(ok=False)，这样启动时不会误激活；
4. user_data 必须留在版本目录之外（换版本不能丢作业和答案）。
"""

from __future__ import annotations

import hashlib
import io
import os
import sys
import zipfile
from pathlib import Path

import pytest
from tests._layout import client_root

APP_ROOT = client_root()
sys.path.insert(0, str(APP_ROOT))

from web_desktop import actions  # noqa: E402
from update import version_manager as vm  # noqa: E402


class _FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body
        self.headers = {"Content-Length": str(len(body))}

    def read(self, size: int = -1) -> bytes:
        if not self._body:
            return b""
        chunk, self._body = self._body[:size], self._body[size:]
        return chunk

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *args) -> bool:
        return False


def build_portable_zip(version: str = "0.7.5", *, extra_root_dir: bool = False) -> bytes:
    """造一个便携包：system/StudyCheck.exe + system/config/settings.json。"""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        prefix = f"StudyCheck-{version}/" if extra_root_dir else ""
        zf.writestr(f"{prefix}system/StudyCheck.exe", "fake-exe")
        zf.writestr(f"{prefix}system/config/settings.json", '{"v": "%s"}' % version)
    return buffer.getvalue()


@pytest.fixture()
def hot_env(tmp_path, monkeypatch):
    base = vm.ensure_layout(tmp_path / "app")
    monkeypatch.setenv("STUDYCHECK_APP_BASE", str(base.base))
    monkeypatch.setenv("STUDYCHECK_SELF_CHECK_SKIP", "1")
    # 当前正在用的版本
    current_dir = base.base / "versions" / "0.7.4"
    (current_dir / "system").mkdir(parents=True)
    (current_dir / "system" / "StudyCheck.exe").write_text("old", encoding="utf-8")
    vm.activate(base.base, "0.7.4")
    return base


def test_prepare_hot_update_does_not_touch_current_pointer(hot_env, monkeypatch):
    payload = build_portable_zip()
    sha = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr("web_desktop.actions._update_urlopen", lambda *a, **k: _FakeResponse(payload))

    result = actions.prepare_hot_update(
        {"remote_version": "0.7.5", "portable_url": "https://example.invalid/p.zip", "portable_sha256": sha}
    )

    assert result["mode"] == "hot"
    assert result["version"] == "0.7.5"
    # 当前指针没变 —— 学生继续用 0.7.4
    assert vm.read_current(hot_env.base)["version"] == "0.7.4"
    # pending 已就绪，下次启动才激活
    pending = vm.read_pending(hot_env.base)
    assert pending["version"] == "0.7.5"
    assert pending["ok"] is True
    # 新版本目录已就位
    assert (hot_env.base / "versions" / "0.7.5" / "system" / "StudyCheck.exe").exists()


def test_prepare_hot_update_rejects_bad_checksum(hot_env, monkeypatch):
    payload = build_portable_zip()
    monkeypatch.setattr("web_desktop.actions._update_urlopen", lambda *a, **k: _FakeResponse(payload))

    with pytest.raises(ValueError, match="校验失败"):
        actions.prepare_hot_update(
            {"remote_version": "0.7.5", "portable_url": "https://example.invalid/p.zip", "portable_sha256": "0" * 64}
        )
    # 不能留下半截下载文件
    assert not list((hot_env.base / "updates" / "staging").glob("*.download"))
    assert vm.read_pending(hot_env.base) == {}


def test_prepare_hot_update_requires_portable_fields(hot_env):
    with pytest.raises(ValueError, match="缺少便携更新包"):
        actions.prepare_hot_update({"remote_version": "0.7.5"})


def test_prepare_hot_update_unwraps_single_root_dir(hot_env, monkeypatch):
    """便携包把所有内容包在一层目录里时，必须剥掉这层再登记。"""
    payload = build_portable_zip(extra_root_dir=True)
    sha = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr("web_desktop.actions._update_urlopen", lambda *a, **k: _FakeResponse(payload))

    result = actions.prepare_hot_update(
        {"remote_version": "0.7.5", "portable_url": "https://example.invalid/p.zip", "portable_sha256": sha}
    )
    # 不能出现 versions/0.7.5/StudyCheck-0.7.5/system/... 这种套娃
    assert (hot_env.base / "versions" / "0.7.5" / "system" / "StudyCheck.exe").exists()
    assert result["exe"].endswith("StudyCheck.exe")


def test_user_data_stays_outside_version_dir(hot_env, monkeypatch):
    """换版本不能换数据目录，否则作业和下载的视频全丢。"""
    payload = build_portable_zip()
    sha = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr("web_desktop.actions._update_urlopen", lambda *a, **k: _FakeResponse(payload))
    actions.prepare_hot_update(
        {"remote_version": "0.7.5", "portable_url": "https://example.invalid/p.zip", "portable_sha256": sha}
    )
    assert hot_env.user_data_dir == hot_env.base / "user_data"
    assert not (hot_env.base / "versions" / "0.7.5" / "user_data").exists()


def test_failed_self_check_marks_pending_not_ok(hot_env, monkeypatch):
    """自检不过：写 pending(ok=False)，启动时不会误激活。"""
    payload = build_portable_zip()
    sha = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr("web_desktop.actions._update_urlopen", lambda *a, **k: _FakeResponse(payload))
    monkeypatch.delenv("STUDYCHECK_SELF_CHECK_SKIP", raising=False)

    class _Fail:
        returncode = 1
        stdout = "missing dll"
        stderr = ""

    monkeypatch.setattr("subprocess.run", lambda *a, **k: _Fail())

    with pytest.raises(ValueError, match="自检未通过"):
        actions.prepare_hot_update(
            {"remote_version": "0.7.5", "portable_url": "https://example.invalid/p.zip", "portable_sha256": sha}
        )
    pending = vm.read_pending(hot_env.base)
    assert pending["ok"] is False
    assert vm.read_current(hot_env.base)["version"] == "0.7.4"


def test_pending_ok_false_is_ignored_at_startup(hot_env, monkeypatch):
    """上面那条失败记录不能被启动流程当成可用版本。"""
    vm.write_pending(hot_env.base, "0.7.5", ok=False)
    current_exe = hot_env.base / "versions" / "0.7.4" / "system" / "StudyCheck.exe"
    plan = vm.startup_plan(hot_env.base, str(current_exe))
    assert plan["action"] == "continue"
    assert vm.read_current(hot_env.base)["version"] == "0.7.4"


def test_next_start_activates_pending_version(hot_env, monkeypatch):
    payload = build_portable_zip()
    sha = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr("web_desktop.actions._update_urlopen", lambda *a, **k: _FakeResponse(payload))
    actions.prepare_hot_update(
        {"remote_version": "0.7.5", "portable_url": "https://example.invalid/p.zip", "portable_sha256": sha}
    )

    current_exe = hot_env.base / "versions" / "0.7.4" / "system" / "StudyCheck.exe"
    plan = vm.startup_plan(hot_env.base, str(current_exe))
    assert plan["action"] == "handoff"
    assert plan["version"] == "0.7.5"
    # 激活后 previous 指向旧版本，出问题还能回来
    assert vm.read_current(hot_env.base)["previous"]["version"] == "0.7.4"
