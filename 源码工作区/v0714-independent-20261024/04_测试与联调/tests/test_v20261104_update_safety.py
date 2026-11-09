# -*- coding: utf-8 -*-
"""在线更新的安全边界：不能把正在稳定运行的版本改炸。

真实事故形态（都在这里钉住）：

1. 同名版本重新下载时，原地删掉版本目录 → 正在跑的程序文件被抽走；
2. 指针切到一个只有半份文件的目录 → 下次启动直接失败；
3. 清理旧版本时把 current / previous 删了 → 既回不去也起不来；
4. 更新包里有 ``../`` 或绝对路径 → 文件被写到版本目录外面；
5. 更新包是解压炸弹 → 磁盘被写满。

约定：任何一步失败都不改 ``current.json``，学生继续用当前版本。
"""

from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path

import pytest

from tests._layout import client_root

APP_ROOT = client_root()
sys.path.insert(0, str(APP_ROOT))

from update import version_manager as vm  # noqa: E402
from web_desktop import actions  # noqa: E402


def _make_version(base: Path, version: str, *, with_exe: bool = True) -> Path:
    directory = base / "versions" / version
    (directory / "system").mkdir(parents=True, exist_ok=True)
    if with_exe:
        (directory / "system" / "StudyCheck.exe").write_text(f"exe-{version}", encoding="utf-8")
    return directory


@pytest.fixture()
def update_env(tmp_path, monkeypatch):
    base = vm.ensure_layout(tmp_path / "app")
    monkeypatch.setenv("STUDYCHECK_APP_BASE", str(base.base))
    monkeypatch.setenv("STUDYCHECK_SELF_CHECK_SKIP", "1")
    _make_version(base.base, "0.9.11")
    vm.activate(base.base, "0.9.11")
    return base.base


# ---------------------------------------------------------------------------
# 版本目录：不许覆盖正在用的
# ---------------------------------------------------------------------------
def test_register_refuses_to_overwrite_running_version(update_env):
    """同名版本正在运行：拒绝原地覆盖，而不是把它删了重写。"""
    source = update_env / "source"
    (source / "system").mkdir(parents=True)
    (source / "system" / "StudyCheck.exe").write_text("new", encoding="utf-8")

    with pytest.raises(vm.VersionManagerError) as excinfo:
        vm.register_version(update_env, "0.9.11", source)

    assert "正在使用" in str(excinfo.value)
    running_exe = update_env / "versions" / "0.9.11" / "system" / "StudyCheck.exe"
    assert running_exe.read_text(encoding="utf-8") == "exe-0.9.11", "运行中的文件被改动了"


def test_register_refuses_to_overwrite_rollback_target(update_env):
    """previous 是唯一回滚目标，同样不能覆盖。"""
    _make_version(update_env, "0.9.12")
    vm.activate(update_env, "0.9.12")  # previous 变成 0.9.11

    source = update_env / "source"
    (source / "system").mkdir(parents=True)
    (source / "system" / "StudyCheck.exe").write_text("new", encoding="utf-8")

    with pytest.raises(vm.VersionManagerError):
        vm.register_version(update_env, "0.9.11", source)
    assert (update_env / "versions" / "0.9.11" / "system" / "StudyCheck.exe").exists()


def test_register_allows_a_new_version(update_env):
    source = update_env / "source"
    (source / "system").mkdir(parents=True)
    (source / "system" / "StudyCheck.exe").write_text("new", encoding="utf-8")

    info = vm.register_version(update_env, "0.9.13", source)

    assert info["ready"] is True
    assert Path(info["path"]).is_dir()
    assert vm.read_current(update_env)["version"] == "0.9.11", "登记新版本不应切换指针"


# ---------------------------------------------------------------------------
# 指针：不许指向没有程序的目录
# ---------------------------------------------------------------------------
def test_activate_refuses_version_without_exe(update_env):
    _make_version(update_env, "0.9.14", with_exe=False)

    with pytest.raises(vm.InvalidVersionError) as excinfo:
        vm.activate(update_env, "0.9.14")

    assert "StudyCheck.exe" in str(excinfo.value)
    assert vm.read_current(update_env)["version"] == "0.9.11", "拒绝后指针必须保持原样"


def test_startup_plan_ignores_pending_without_exe(update_env):
    """pending 指向的版本没 exe：启动时不能激活它。"""
    _make_version(update_env, "0.9.15", with_exe=False)
    vm.write_pending(update_env, "0.9.15", ok=True)

    plan = vm.startup_plan(update_env, update_env / "versions" / "0.9.11" / "system" / "StudyCheck.exe")

    assert plan["action"] == "continue", plan
    assert vm.read_current(update_env)["version"] == "0.9.11"


# ---------------------------------------------------------------------------
# 清理：不许删当前与回滚目标
# ---------------------------------------------------------------------------
def test_cleanup_never_deletes_current_or_previous(update_env):
    for version in ("0.9.10", "0.9.9", "0.9.8", "0.9.7"):
        _make_version(update_env, version)
    _make_version(update_env, "0.9.12")
    vm.activate(update_env, "0.9.12")  # current 0.9.12 / previous 0.9.11

    removed = vm.cleanup_versions(update_env, keep=1)

    assert (update_env / "versions" / "0.9.12").is_dir(), "当前版本被删了"
    assert (update_env / "versions" / "0.9.11").is_dir(), "回滚目标被删了"
    assert removed, "应该至少清掉一个旧版本"


def test_cleanup_does_nothing_without_pointer(tmp_path):
    """没有 current.json：说不清哪个版本在跑，一个都不删。"""
    base = vm.ensure_layout(tmp_path / "bare")
    _make_version(base.base, "0.9.1")
    _make_version(base.base, "0.9.2")

    assert vm.cleanup_versions(base.base, keep=1) == []
    assert (base.base / "versions" / "0.9.1").is_dir()
    assert (base.base / "versions" / "0.9.2").is_dir()


# ---------------------------------------------------------------------------
# 解压：拒绝穿越 / 绝对路径 / 符号链接 / 炸弹
# ---------------------------------------------------------------------------
def _zip_bytes(entries: list[tuple[str, bytes]], *, symlink: str | None = None) -> Path:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        for name, data in entries:
            bundle.writestr(name, data)
        if symlink:
            info = zipfile.ZipInfo(symlink)
            info.external_attr = (0o120777 << 16)
            bundle.writestr(info, "/etc/passwd")
    path = Path(f"payload-{abs(hash(str(entries)))}.zip")
    path = Path.cwd() / path
    path.write_bytes(buffer.getvalue())
    return path


def test_safe_extract_rejects_parent_traversal(tmp_path):
    archive = _zip_bytes([("../escape.txt", b"x"), ("system/StudyCheck.exe", b"exe")])
    try:
        with pytest.raises(ValueError) as excinfo:
            actions._safe_extract_zip(archive, tmp_path / "target")
        assert "越界" in str(excinfo.value)
        assert not (tmp_path / "escape.txt").exists()
    finally:
        archive.unlink(missing_ok=True)


def test_safe_extract_rejects_absolute_path(tmp_path):
    archive = _zip_bytes([("/abs/evil.txt", b"x")])
    try:
        with pytest.raises(ValueError) as excinfo:
            actions._safe_extract_zip(archive, tmp_path / "target")
        assert "绝对路径" in str(excinfo.value)
    finally:
        archive.unlink(missing_ok=True)


def test_safe_extract_rejects_symlink(tmp_path):
    archive = _zip_bytes([("system/StudyCheck.exe", b"exe")], symlink="system/link")
    try:
        with pytest.raises(ValueError) as excinfo:
            actions._safe_extract_zip(archive, tmp_path / "target")
        assert "符号链接" in str(excinfo.value)
    finally:
        archive.unlink(missing_ok=True)


def test_safe_extract_rejects_oversize(tmp_path):
    archive = _zip_bytes([("system/big.bin", b"0" * 5000)])
    try:
        with pytest.raises(ValueError) as excinfo:
            actions._safe_extract_zip(archive, tmp_path / "target", max_bytes=1000)
        assert "安全上限" in str(excinfo.value)
    finally:
        archive.unlink(missing_ok=True)


def test_safe_extract_writes_nested_files(tmp_path):
    archive = _zip_bytes([
        ("system/StudyCheck.exe", b"exe"),
        ("system/config/settings.json", b'{"v": 1}'),
    ])
    try:
        written = actions._safe_extract_zip(archive, tmp_path / "target")
        assert written == 3 + len('{"v": 1}')
        assert (tmp_path / "target" / "system" / "StudyCheck.exe").read_bytes() == b"exe"
        assert (tmp_path / "target" / "system" / "config" / "settings.json").is_file()
    finally:
        archive.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# 集成：恶意包不能让当前版本受一点影响
# ---------------------------------------------------------------------------
def test_prepare_hot_update_with_traversal_keeps_running_version(update_env, monkeypatch):
    archive_bytes = io.BytesIO()
    with zipfile.ZipFile(archive_bytes, "w") as bundle:
        bundle.writestr("system/StudyCheck.exe", "fake")
        bundle.writestr("../outside.txt", "evil")
    payload = archive_bytes.getvalue()
    digest = __import__("hashlib").sha256(payload).hexdigest()

    class _Response:
        def __init__(self) -> None:
            self._body = payload
            self.headers = {"Content-Length": str(len(payload))}

        def read(self, size: int = -1):
            if not self._body:
                return b""
            chunk, self._body = self._body[:size], self._body[size:]
            return chunk

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(actions, "_update_urlopen", lambda request, timeout: _Response())
    current_before = vm.read_current(update_env)

    with pytest.raises(ValueError):
        actions.prepare_hot_update({
            "remote_version": "0.9.20",
            "portable_url": "https://example.invalid/pkg.zip",
            "portable_sha256": digest,
        })

    assert vm.read_current(update_env) == current_before, "更新失败后 current.json 被改动"
    running = update_env / "versions" / "0.9.11" / "system" / "StudyCheck.exe"
    assert running.read_text(encoding="utf-8") == "exe-0.9.11"
    assert not (update_env / "outside.txt").exists()
