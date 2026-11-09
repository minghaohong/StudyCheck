#!/usr/bin/env python
"""版本一致性自检（2026-11-09 接管时加入）。

背景：`build_exe.ps1` 构建时只把版本写进 `storage/_build_version.py`，从不回写 `VERSION`，
于是出现过「VERSION=0.9.18 / _build_version=0.9.21 / 仓库 manifest=0.9.15 / 线上=0.9.21」四不像。

检查项：
1. `VERSION` 形如 X.Y.Z；
2. `storage/_build_version.py` 的 APP_VERSION 与 `VERSION` **必须**相同（硬错误，exit 1）；
3. `update_manifest.json` 的 version 与 `VERSION` 不同 → 警告（发布前才同步清单）；
   同版本时，若给了 `--installer`，校验 sha256 / 文件大小与清单一致（不一致为硬错误）。

用法：
    py -3.14 tools/verify/verify_version.py
    py -3.14 tools/verify/verify_version.py --installer "D:/rel/StudyCheckSetup-v0.9.21.exe" --strict

退出码：0 全部通过；1 硬错误；2 只有警告。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "03_前端"
VERSION_FILE = FRONTEND / "VERSION"
BUILD_VERSION_FILE = FRONTEND / "storage" / "_build_version.py"
MANIFEST_FILE = FRONTEND / "update_manifest.json"
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")


def read_version() -> str:
    if not VERSION_FILE.is_file():
        raise SystemExit(f"[错误] 找不到 {VERSION_FILE}")
    return VERSION_FILE.read_text(encoding="utf-8-sig").strip()


def read_build_version() -> str:
    if not BUILD_VERSION_FILE.is_file():
        raise SystemExit(f"[错误] 找不到 {BUILD_VERSION_FILE}")
    text = BUILD_VERSION_FILE.read_text(encoding="utf-8-sig")
    match = re.search(r'APP_VERSION\s*=\s*["\']([^"\']+)["\']', text)
    if not match:
        raise SystemExit("[错误] storage/_build_version.py 里没有 APP_VERSION")
    return match.group(1).strip()


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description="StudyCheck 版本一致性自检")
    parser.add_argument("--installer", default="", help="安装包路径，用于校验 manifest 的 sha256 与大小")
    parser.add_argument("--strict", action="store_true", help="把警告也当作失败")
    args = parser.parse_args()

    problems: list[str] = []
    warnings: list[str] = []

    version = read_version()
    print(f"VERSION            = {version}")
    if not VERSION_RE.match(version):
        problems.append(f"VERSION 不是 X.Y.Z 形式：{version!r}")

    build_version = read_build_version()
    print(f"_build_version.py  = {build_version}")
    if build_version != version:
        problems.append(f"APP_VERSION({build_version}) 与 VERSION({version}) 不一致：构建会打出与源标记不同的版本")

    manifest: dict = {}
    if MANIFEST_FILE.is_file():
        try:
            manifest = json.loads(MANIFEST_FILE.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError as exc:
            problems.append(f"update_manifest.json 不是合法 JSON：{exc}")
        else:
            manifest_version = str(manifest.get("version") or "")
            print(f"manifest.version   = {manifest_version or '(空)'}")
            if manifest_version != version:
                warnings.append(
                    f"manifest 仍是 {manifest_version or '(空)'}，与源码 {version} 不同；只在正式发布时同步清单"
                )
            else:
                for key in ("file_name", "sha256", "file_size_bytes"):
                    if not manifest.get(key):
                        problems.append(f"manifest.version 已等于 {version}，但缺少 {key}")
                if args.installer:
                    installer = Path(args.installer)
                    if not installer.is_file():
                        problems.append(f"--installer 指向的文件不存在：{installer}")
                    else:
                        digest = sha256_of(installer)
                        size = installer.stat().st_size
                        print(f"installer.sha256   = {digest}")
                        print(f"installer.size     = {size}")
                        if manifest.get("sha256") and digest != manifest["sha256"]:
                            problems.append("安装包 sha256 与 manifest 不一致")
                        if manifest.get("file_size_bytes") and size != int(manifest["file_size_bytes"]):
                            problems.append("安装包大小与 manifest 不一致")
                        expected_name = f"StudyCheckSetup-v{version}.exe"
                        if manifest.get("file_name") and manifest["file_name"] != expected_name:
                            warnings.append(f"manifest.file_name={manifest['file_name']} 与约定 {expected_name} 不同")
    else:
        warnings.append("仓库里没有 update_manifest.json（本地构建可能未生成）")

    for item in warnings:
        print(f"[警告] {item}")
    for item in problems:
        print(f"[错误] {item}")

    if problems:
        return 1
    if warnings and args.strict:
        return 1
    print("版本一致性：通过" if not warnings else "版本一致性：通过（有警告）")
    return 0 if not warnings else 2


if __name__ == "__main__":
    sys.exit(main())
