"""P0-1 更新器竞态修复的回归测试（2026-11-21）。

覆盖四件事（对应任务 1/2/3/4/5）：
1. 并发两次更新（手动 + 后台自动）只真正下载一次，共用同一把 "hot-update" 锁；
2. 下载用唯一临时名，两次调用拿到的临时名不同；
3. os.replace 首次失败（文件被占用）时指数退避重试 0.5s/1s/2s；
4. WinError 32 不再原样贴给用户，统一换成中文可操作提示；
5. 清理临时文件的 unlink 失败（文件被占用）不炸掉整个更新流程。
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import threading
import time
import zipfile
from pathlib import Path

import pytest

from services import auto_updater as au
from update import version_manager
from web_desktop import actions

VERSION = "0.12.1"


def _fake_portable_zip(version: str = VERSION) -> bytes:
    # Fixed ZipInfo date_time: writestr(str) stamps the current time
    # (second precision), so a rebuild 0.6 s later across a second
    # boundary changes the bytes/sha256 and the product correctly
    # rejects it -> flaky test. Pinning the timestamp makes every
    # rebuild byte-identical.
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        for name, data in (
            ("system/StudyCheck.exe", b"fake exe"),
            ("system/version.json", json.dumps({"version": version}, ensure_ascii=False).encode()),
        ):
            bundle.writestr(zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0)), data)
    return buffer.getvalue()


class _FakeResponse:
    """够 ``prepare_hot_update`` / ``download_update`` 用的最小响应体。"""

    def __init__(self, payload: bytes):
        self._payload = payload
        self._pos = 0
        self.headers = {"Content-Length": str(len(payload))}

    def read(self, size: int = -1) -> bytes:
        if self._pos >= len(self._payload):
            return b""
        end = len(self._payload) if size is None or size < 0 else min(len(self._payload), self._pos + size)
        chunk = self._payload[self._pos:end]
        self._pos = end
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _locked_error() -> PermissionError:
    """WinError 32 的等价物：文件正被另一程序占用。"""
    err = PermissionError(13, "另一个程序正在使用文件，进程无法访问。")
    err.winerror = 32  # type: ignore[attr-defined]
    return err


@pytest.fixture
def zip_bytes() -> bytes:
    return _fake_portable_zip()


@pytest.fixture
def manifest(zip_bytes: bytes) -> dict:
    return {
        "remote_version": VERSION,
        "portable_url": f"https://example.com/StudyCheck-{VERSION}-portable.zip",
        "portable_sha256": hashlib.sha256(zip_bytes).hexdigest(),
    }


@pytest.fixture
def served(monkeypatch, zip_bytes: bytes):
    """把更新下载接到内存里的假包上；返回下载调用记录。"""
    calls: list[str] = []

    def _fake_urlopen(request, timeout, *, delay: float = 0.0):
        calls.append(str(getattr(request, "full_url", request)))
        if delay:
            time.sleep(delay)
        return _FakeResponse(zip_bytes)

    monkeypatch.setattr(actions, "_update_urlopen", _fake_urlopen)
    monkeypatch.setenv("STUDYCHECK_SELF_CHECK_SKIP", "1")
    return calls


def test_unique_download_names_differ() -> None:
    first = actions._unique_download_path(Path("updates/staging/0.12.1.zip"))
    second = actions._unique_download_path(Path("updates/staging/0.12.1.zip"))
    assert first != second
    assert first.name.startswith("0.12.1.zip.")
    assert first.name.endswith(".download")
    assert second.name.startswith("0.12.1.zip.")
    assert second.name.endswith(".download")


def test_remove_quietly_survives_locked_and_missing_files(tmp_path: Path) -> None:
    target = tmp_path / "0.12.1.zip.download"
    target.write_bytes(b"partial")
    # Windows 上文件被打开时 unlink 会报 PermissionError（WinError 32）；
    # 清理失败不该炸掉更新流程。
    with target.open("rb"):
        actions._remove_quietly(target)  # 不抛异常就是通过
    actions._remove_quietly(tmp_path / "not-there.download")  # 缺失也不抛


def test_concurrent_manual_and_auto_download_only_once(monkeypatch, tmp_path: Path, manifest, served) -> None:
    """手动更新与后台自动更新同时跑：只下载一次，两边都拿到成功结果。"""
    base = tmp_path / "base"
    monkeypatch.setattr(version_manager, "resolve_base_for_exe", lambda: base)
    monkeypatch.setattr(version_manager, "default_base_dir", lambda: base)
    # 让下载慢一点，保证第二个调用进来时第一个还在下载（否则测不到并发）
    def _slow_urlopen(request, timeout):
        served.append(str(getattr(request, "full_url", request)))
        time.sleep(0.6)
        return _FakeResponse(_fake_portable_zip())

    monkeypatch.setattr(actions, "_update_urlopen", _slow_urlopen)

    barrier = threading.Barrier(2)
    results: dict[str, object] = {}
    errors: dict[str, BaseException] = {}

    def _manual() -> None:
        barrier.wait()
        try:
            results["manual"] = actions.prepare_hot_update(dict(manifest), base=base)
        except BaseException as exc:  # noqa: BLE001 - 记下来再断言
            errors["manual"] = exc

    def _auto() -> None:
        barrier.wait()
        try:
            # 后台自动更新的真实入口：_default_prepare → actions.prepare_hot_update
            results["auto"] = au._default_prepare(dict(manifest))
        except BaseException as exc:  # noqa: BLE001 - 记下来再断言
            errors["auto"] = exc

    manual_thread = threading.Thread(target=_manual, name="manual-update")
    auto_thread = threading.Thread(target=_auto, name="auto-update")
    manual_thread.start()
    auto_thread.start()
    manual_thread.join(timeout=30)
    auto_thread.join(timeout=30)
    assert not manual_thread.is_alive() and not auto_thread.is_alive()
    assert errors == {}, errors
    assert isinstance(results.get("manual"), dict) and results["manual"]["mode"] == "hot"
    assert isinstance(results.get("auto"), dict) and results["auto"]["mode"] == "hot"
    assert results["manual"]["version"] == VERSION
    assert results["auto"]["version"] == VERSION
    # 只真正下载了一次：第二条路径等的是第一条的结果，不是自己又下一遍
    assert len(served) == 1, served
    # staging 里没有残留的临时下载文件
    staging = base / "updates" / "staging"
    assert (staging / f"{VERSION}.zip").exists()
    assert list(staging.glob("*.download")) == []


def test_replace_retries_after_first_permission_error(monkeypatch, tmp_path: Path, manifest, served) -> None:
    """os.replace 首次因文件被占用失败：退避 0.5s 后重试一次即成功。"""
    base = tmp_path / "base"
    real_replace = os.replace
    calls: list[str] = []
    delays: list[float] = []

    def _flaky_replace(src, dst):
        calls.append(str(dst))
        if str(dst).endswith(f"{VERSION}.zip") and len([c for c in calls if c.endswith(f"{VERSION}.zip")]) == 1:
            raise _locked_error()
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", _flaky_replace)
    monkeypatch.setattr(time, "sleep", lambda seconds: delays.append(seconds))

    result = actions.prepare_hot_update(dict(manifest), base=base)
    assert result["mode"] == "hot"
    assert result["version"] == VERSION
    assert len([c for c in calls if c.endswith(f"{VERSION}.zip")]) == 2
    assert delays == [0.5]


def test_replace_exhausted_maps_winerror32_to_friendly_message(monkeypatch, tmp_path: Path, manifest, served) -> None:
    """os.replace 三次重试都失败：报中文可操作提示，不贴原始 WinError 32。"""
    base = tmp_path / "base"
    real_replace = os.replace
    delays: list[float] = []

    def _always_locked(src, dst):
        if str(dst).endswith(f"{VERSION}.zip"):
            raise _locked_error()
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", _always_locked)
    monkeypatch.setattr(time, "sleep", lambda seconds: delays.append(seconds))

    with pytest.raises(ValueError) as excinfo:
        actions.prepare_hot_update(dict(manifest), base=base)
    assert delays == [0.5, 1.0, 2.0]
    message = str(excinfo.value)
    assert "正被占用" in message
    assert "关闭正在运行的 StudyCheck" in message
    assert "WinError 32" not in message
    assert "另一个程序正在使用文件" not in message


def test_download_update_locked_replace_maps_to_friendly_message(monkeypatch, tmp_path: Path, zip_bytes: bytes) -> None:
    """安装包链路（download_update）同样：目标文件被占用时报中文提示。"""
    monkeypatch.setattr(actions.path_context, "USER_DATA_DIR", tmp_path)
    monkeypatch.setattr(actions, "_update_urlopen", lambda request, timeout: _FakeResponse(zip_bytes))
    real_replace = os.replace
    delays: list[float] = []

    def _always_locked(src, dst):
        if str(dst).endswith("StudyCheckSetup-update.exe"):
            raise _locked_error()
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", _always_locked)
    monkeypatch.setattr(time, "sleep", lambda seconds: delays.append(seconds))

    manifest = {
        "download_url": "https://example.com/StudyCheckSetup-update.exe",
        "sha256": hashlib.sha256(zip_bytes).hexdigest(),
        "file_name": "StudyCheckSetup-update.exe",
    }
    with pytest.raises(ValueError) as excinfo:
        actions.download_update(dict(manifest))
    assert delays == [0.5, 1.0, 2.0]
    message = str(excinfo.value)
    assert "正被占用" in message
    assert "关闭正在运行的 StudyCheck" in message
    assert "WinError 32" not in message
