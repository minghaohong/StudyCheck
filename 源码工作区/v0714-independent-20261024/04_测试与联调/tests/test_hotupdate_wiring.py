# -*- coding: utf-8 -*-
"""热更新"接线"部分的测试：清单解析、更新路径选择、启动决策的一次性迁移。

这部分不测网络，只测决策：
- 清单带便携包 → 走热更新；没带或校验码非法 → 回落安装包；
- 老式安装（不在 versions 目录下）也能被迁移到用户目录的新版本。
"""

import sys

import pytest

# 以前这里硬编码 ``../source/debug``（v0.7.4 的旧目录结构），在当前工作区不存在，
# 单独跑这个文件时 ``from workflows import ...`` 直接失败；只有全量跑、靠别的用例
# 先把 03_前端 插进 sys.path 才侥幸通过。改成和其余用例一样的解析方式。
from tests._layout import client_root  # noqa: E402

sys.path.insert(0, str(client_root()))

from workflows import update_check  # noqa: E402
from update import version_manager as vm  # noqa: E402


MANIFEST_BASE = {
    "version": "0.7.5",
    "download_url": "https://example.invalid/StudyCheckSetup-v0.7.5.exe",
    "file_name": "StudyCheckSetup-v0.7.5.exe",
    "sha256": "a" * 64,
}


def _manifest(**extra):
    payload = dict(MANIFEST_BASE)
    payload.update(extra)
    return update_check.UpdateManifest(**{
        "remote_version": payload["version"],
        "download_url": payload["download_url"],
        "file_name": payload["file_name"],
        "sha256": payload["sha256"],
        "changelog": "",
        "force_update": False,
        "newer": True,
        **{
            key: value
            for key, value in extra.items()
            if key in {
                "portable_url",
                "portable_fallback_url",
                "portable_sha256",
                "portable_size_bytes",
                "fallback_url",
                "file_size_bytes",
            }
        },
    })


# ---------------------------------------------------------------------------
# 清单解析
# ---------------------------------------------------------------------------


def test_manifest_without_portable_package_is_not_hot_ready():
    manifest = _manifest()
    assert manifest.portable_url == ""
    assert manifest.hot_update_ready is False
    assert manifest.portable_urls() == ()


def test_manifest_with_valid_portable_package_is_hot_ready():
    manifest = _manifest(
        portable_url="https://example.invalid/portable.zip",
        portable_sha256="b" * 64,
    )
    assert manifest.hot_update_ready is True
    assert manifest.portable_urls() == ("https://example.invalid/portable.zip",)


def test_manifest_portable_urls_dedupes_and_orders():
    manifest = _manifest(
        portable_url="https://a.invalid/p.zip",
        portable_fallback_url="https://a.invalid/p.zip",
        portable_sha256="c" * 64,
    )
    assert manifest.portable_urls() == ("https://a.invalid/p.zip",)


def test_parse_manifest_exposes_portable_fields():
    payload = dict(MANIFEST_BASE)
    payload.update(
        {
            "portable_url": "https://example.invalid/p.zip",
            "portable_fallback_url": "https://mirror.invalid/p.zip",
            "portable_sha256": "d" * 64,
            "portable_size_bytes": 12345,
        }
    )
    import json
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "manifest.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        manifest = update_check.fetch_update_manifest(path.as_uri())
    assert manifest.portable_url == "https://example.invalid/p.zip"
    assert manifest.portable_fallback_url == "https://mirror.invalid/p.zip"
    assert manifest.portable_sha256 == "d" * 64
    assert manifest.portable_size_bytes == 12345
    assert manifest.hot_update_ready is True


def test_parse_manifest_drops_portable_when_sha_invalid():
    """便携包缺校验码时不能让整份清单失效，静默回落安装包即可。"""
    import json
    import tempfile
    from pathlib import Path

    payload = dict(MANIFEST_BASE)
    payload.update({"portable_url": "https://example.invalid/p.zip", "portable_sha256": "not-a-sha"})
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "manifest.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        manifest = update_check.fetch_update_manifest(path.as_uri())
    assert manifest.portable_url == ""
    assert manifest.hot_update_ready is False
    # 主安装包字段不受影响
    assert manifest.download_url == MANIFEST_BASE["download_url"]


# ---------------------------------------------------------------------------
# 一次性迁移：老式安装也能接上新版本
# ---------------------------------------------------------------------------


def test_resolve_base_prefers_versions_layout(tmp_path):
    base = vm.ensure_layout(tmp_path / "userapp")
    _, exe = _make_version(base.base, "0.7.5")
    assert vm.resolve_base_for_exe(exe) == base.base.resolve()


def test_resolve_base_migrates_legacy_install_to_user_dir(tmp_path, monkeypatch):
    """装在 Program Files 的老 exe，也要能被交接给用户目录下的新版本。"""
    legacy_root = tmp_path / "Program Files" / "StudyCheck"
    (legacy_root / "system").mkdir(parents=True)
    legacy_exe = legacy_root / "system" / "StudyCheck.exe"
    legacy_exe.write_text("old", encoding="utf-8")

    user_base = vm.ensure_layout(tmp_path / "localappdata" / "StudyCheck")
    _, new_exe = _make_version(user_base.base, "0.7.5")
    vm.activate(user_base.base, "0.7.5")

    monkeypatch.setenv("STUDYCHECK_APP_BASE", str(user_base.base))
    resolved = vm.resolve_base_for_exe(legacy_exe)
    assert resolved == user_base.base.resolve()

    plan = vm.startup_plan(user_base.base, str(legacy_exe))
    assert plan["action"] == "handoff"
    assert plan["target"] == str(new_exe)


def test_resolve_base_returns_none_without_pointer(tmp_path, monkeypatch):
    legacy_root = tmp_path / "Program Files" / "StudyCheck"
    (legacy_root / "system").mkdir(parents=True)
    legacy_exe = legacy_root / "system" / "StudyCheck.exe"
    legacy_exe.write_text("old", encoding="utf-8")

    empty_base = vm.ensure_layout(tmp_path / "localappdata" / "StudyCheck")
    monkeypatch.setenv("STUDYCHECK_APP_BASE", str(empty_base.base))
    assert vm.resolve_base_for_exe(legacy_exe) is None


def test_resolve_base_ignores_pointer_to_missing_exe(tmp_path, monkeypatch):
    """指针指向的 exe 不存在时不能迁移，否则会把学生卡在启动不了的状态。"""
    legacy_root = tmp_path / "Program Files" / "StudyCheck"
    (legacy_root / "system").mkdir(parents=True)
    legacy_exe = legacy_root / "system" / "StudyCheck.exe"
    legacy_exe.write_text("old", encoding="utf-8")

    user_base = vm.ensure_layout(tmp_path / "localappdata" / "StudyCheck")
    vm.atomic_write_json(
        user_base.current_json,
        {"version": "0.7.5", "exe": str(user_base.base / "versions" / "0.7.5" / "system" / "StudyCheck.exe")},
    )
    monkeypatch.setenv("STUDYCHECK_APP_BASE", str(user_base.base))
    assert vm.resolve_base_for_exe(legacy_exe) is None


def _make_version(base, version):
    directory = base / "versions" / version
    (directory / "system").mkdir(parents=True, exist_ok=True)
    exe = directory / "system" / "StudyCheck.exe"
    exe.write_text("fake", encoding="utf-8")
    return directory, exe
