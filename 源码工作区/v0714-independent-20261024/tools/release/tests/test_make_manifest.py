# -*- coding: utf-8 -*-
"""make_manifest.py 的 4 例验收（M2 / SC-02）＋既有字段保留 1 例。

跑法（在 v0714 项目根目录）：
    py -3.14 -m pytest tools/release/tests/test_make_manifest.py -v

用例全部在 tmp_path 里造假产物、通过子进程调真实脚本入口，
不碰仓库里的 VERSION、构建产物与线上清单。
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "make_manifest.py"
VERSION = "0.12.1"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_tree(base: Path, *, version: str = VERSION, app_version: str = VERSION,
               package_version: str = VERSION,
               effective_version: str | None = None) -> dict[str, Path]:
    """造一套最小产物树：VERSION / _build_version.py / exe / portable zip。

    SC-15：dev 通道下 VERSION 文件仍写基线（version），产物文件名、
    包内标记与 APP_VERSION 用生效版本（effective_version，如 0.13.0-dev.2）。
    """
    effective = effective_version or version
    version_file = base / "VERSION"
    version_file.write_text(version + "\n", encoding="utf-8")
    build_version_file = base / "storage" / "_build_version.py"
    build_version_file.parent.mkdir(parents=True, exist_ok=True)
    build_version_file.write_text(f'APP_VERSION = "{app_version}"\n', encoding="utf-8")
    installer = base / f"StudyCheckSetup-v{effective}.exe"
    installer_bytes = b"fake-installer-bytes-" + effective.encode()
    installer.write_bytes(installer_bytes)
    portable = base / f"StudyCheck-v{effective}-portable.zip"
    with zipfile.ZipFile(portable, "w") as archive:
        archive.writestr(
            "system/version.json",
            json.dumps({"version": package_version}, ensure_ascii=False),
        )
        archive.writestr("system/StudyCheck.exe", b"fake-exe")
    return {
        "version_file": version_file,
        "build_version_file": build_version_file,
        "installer": installer,
        "portable": portable,
        "installer_sha256": _sha256(installer_bytes),
        "installer_size": len(installer_bytes),
        "output": base / "update_manifest.json",
    }


def _run(tree: dict[str, Path], *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            sys.executable, str(SCRIPT),
            "--version-file", str(tree["version_file"]),
            "--build-version-file", str(tree["build_version_file"]),
            "--installer", str(tree["installer"]),
            "--portable", str(tree["portable"]),
            "--output", str(tree["output"]),
            *extra,
        ],
        capture_output=True, text=True, timeout=120,
    )


def test_consistent_passes_and_writes_manifest(tmp_path: Path):
    """1. 一致通过：三处版本一致，产物齐全，退出 0 并写出正确清单。"""
    tree = _make_tree(tmp_path)
    result = _run(tree)
    assert result.returncode == 0, result.stderr + result.stdout
    payload = json.loads(tree["output"].read_text(encoding="utf-8"))
    assert payload["version"] == VERSION
    assert payload["channel"] == "stable"
    assert payload["file_name"] == f"StudyCheckSetup-v{VERSION}.exe"
    assert payload["sha256"] == tree["installer_sha256"]
    assert payload["file_size_bytes"] == tree["installer_size"]
    assert payload["portable_url"] == (
        f"https://xn--0trse316ksta.top/updates/StudyCheck-v{VERSION}-portable.zip"
    )
    assert payload["portable_fallback_url"] == (
        "https://github.com/minghaohong/StudyCheck/releases/download"
        f"/v{VERSION}/StudyCheck-v{VERSION}-portable.zip"
    )
    assert payload["portable_sha256"] == _sha256(tree["portable"].read_bytes())
    assert payload["portable_size_bytes"] == tree["portable"].stat().st_size


def test_version_mismatch_fails(tmp_path: Path):
    """2. 版本不一致：包内版本标记是旧版，退出非 0，且不写清单。"""
    tree = _make_tree(tmp_path, package_version="0.12.0")
    result = _run(tree)
    assert result.returncode != 0
    assert not tree["output"].exists()


def test_build_version_mismatch_fails(tmp_path: Path):
    """2b. 版本不一致（另一处）：_build_version.py 的 APP_VERSION 不同，退出非 0。"""
    tree = _make_tree(tmp_path, app_version="0.12.0")
    result = _run(tree)
    assert result.returncode != 0
    assert not tree["output"].exists()


def test_sha_mismatch_fails(tmp_path: Path):
    """3. sha 不一致：现有清单的 sha256 与产物算出的不同，退出非 0 且不覆盖。"""
    tree = _make_tree(tmp_path)
    before = {
        "version": VERSION,
        "download_url": "https://example.invalid/StudyCheckSetup-v0.12.1.exe",
        "sha256": "0" * 64,
        "file_size_bytes": 123,
    }
    tree["output"].write_text(json.dumps(before), encoding="utf-8")
    result = _run(tree)
    assert result.returncode != 0
    assert json.loads(tree["output"].read_text(encoding="utf-8")) == before


def test_missing_artifact_fails(tmp_path: Path):
    """4. 产物缺失：安装包文件不存在，退出非 0，且不写清单。"""
    tree = _make_tree(tmp_path)
    tree["installer"].unlink()
    result = _run(tree)
    assert result.returncode != 0
    assert not tree["output"].exists()


def test_existing_fields_are_preserved(tmp_path: Path):
    """既有字段只补不改：download_url / changelog / force_update / updated_at 原值保留。"""
    tree = _make_tree(tmp_path)
    before = {
        "version": VERSION,
        "download_url": "https://xn--0trse316ksta.top/updates/StudyCheckSetup-v0.12.1.exe",
        "fallback_url": "https://github.com/minghaohong/StudyCheck/releases/download/v0.12.1/StudyCheckSetup-v0.12.1.exe",
        "file_name": f"StudyCheckSetup-v{VERSION}.exe",
        "sha256": tree["installer_sha256"],
        "file_size_bytes": tree["installer_size"],
        "changelog": "v0.12.1 原有更新说明",
        "force_update": False,
        "updated_at": "2026-11-21 18:18:26+08:00",
    }
    tree["output"].write_text(json.dumps(before, ensure_ascii=False), encoding="utf-8")
    result = _run(tree)
    assert result.returncode == 0, result.stderr + result.stdout
    payload = json.loads(tree["output"].read_text(encoding="utf-8"))
    for key, value in before.items():
        assert payload[key] == value, f"既有字段 {key} 被改动"
    assert payload["portable_url"].endswith(f"StudyCheck-v{VERSION}-portable.zip")
    assert payload["portable_sha256"] == _sha256(tree["portable"].read_bytes())
    assert payload["portable_size_bytes"] > 0


# ------------------------------------------------------------------ SC-15 dev 通道
DEV_BASE = "0.13.0"
DEV_VERSION = "0.13.0-dev.2"


def test_dev_consistent_passes_and_writes_channel_dev(tmp_path: Path):
    """SC-15-1：dev 一致通过：基线 0.13.0 + 生效版 0.13.0-dev.2，写出 channel=dev 的清单。"""
    tree = _make_tree(
        tmp_path,
        version=DEV_BASE,
        effective_version=DEV_VERSION,
        app_version=DEV_VERSION,
        package_version=DEV_VERSION,
    )
    result = _run(tree, "--channel", "dev", "--dev-version", DEV_VERSION)
    assert result.returncode == 0, (result.stdout or "") + (result.stderr or "")
    payload = json.loads(tree["output"].read_text(encoding="utf-8"))
    assert payload["version"] == DEV_VERSION
    assert payload["channel"] == "dev"
    assert payload["file_name"] == f"StudyCheckSetup-v{DEV_VERSION}.exe"
    assert payload["portable_url"] == (
        f"https://xn--0trse316ksta.top/updates/StudyCheck-v{DEV_VERSION}-portable.zip"
    )
    assert payload["portable_sha256"] == _sha256(tree["portable"].read_bytes())


def test_dev_version_not_based_on_version_fails(tmp_path: Path):
    """SC-15-2：dev 版本基线不是 VERSION：退出非 0，且不写清单。"""
    tree = _make_tree(
        tmp_path,
        version=DEV_BASE,
        effective_version="0.12.9-dev.1",
        app_version="0.12.9-dev.1",
        package_version="0.12.9-dev.1",
    )
    result = _run(tree, "--channel", "dev", "--dev-version", "0.12.9-dev.1")
    assert result.returncode != 0
    assert not tree["output"].exists()


def test_channel_mismatch_with_existing_manifest_fails(tmp_path: Path):
    """SC-15-3：已有清单是 stable 通道，dev 构建不覆盖：退出非 0，原清单不动。"""
    tree = _make_tree(
        tmp_path,
        version=DEV_BASE,
        effective_version=DEV_VERSION,
        app_version=DEV_VERSION,
        package_version=DEV_VERSION,
    )
    before = {"version": DEV_VERSION, "channel": "stable"}
    tree["output"].write_text(json.dumps(before), encoding="utf-8")
    result = _run(tree, "--channel", "dev", "--dev-version", DEV_VERSION)
    assert result.returncode != 0
    assert json.loads(tree["output"].read_text(encoding="utf-8")) == before
