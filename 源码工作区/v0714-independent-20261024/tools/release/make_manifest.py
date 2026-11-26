#!/usr/bin/env python
"""Generate `update_manifest.json` from build artifacts (M2 / SC-02).

Sources of truth (any mismatch -> exit non-zero, nothing is written):
1. `VERSION` (03_前端/VERSION) -- the single version authority;
2. `storage/_build_version.py` -- APP_VERSION baked into the client;
3. the in-package version marker `system/version.json` inside the
   portable zip (written by build_installer.ps1 into the packaged
   `system/` tree, so the installer payload and the portable zip
   carry the same marker);
4. sha256 + byte size computed from the actual artifacts
   (installer exe + portable zip) -- if the target manifest already
   carries these fields and they differ, that is also a failure.

What it writes (only into the manifest file given by --output):
- version / file_name / sha256 / file_size_bytes (installer);
- portable_url / portable_fallback_url / portable_sha256 /
  portable_size_bytes (hot-update package).
Existing fields are never rewritten: download_url / fallback_url /
changelog / force_update / updated_at keep their values, so the
11-24 decision "primary download source is the own server domain"
stays exactly as the release flow set it.

Portable URL convention (same as build_installer.ps1):
- primary:  https://xn--0trse316ksta.top/updates/StudyCheck-v<ver>-portable.zip
  (xn--0trse316ksta.top is the punycode form of 和美绣品.top)
- fallback: https://github.com/minghaohong/StudyCheck/releases/download/v<ver>/StudyCheck-v<ver>-portable.zip

Usage (defaults resolve under the v0714 project root):
    py -3.14 tools/release/make_manifest.py
    py -3.14 tools/release/make_manifest.py --check-only
    py -3.14 tools/release/make_manifest.py --installer <exe> --portable <zip> --output <manifest.json>

Exit codes: 0 ok; 1 any inconsistency / missing artifact / bad input.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path

VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
APP_VERSION_RE = re.compile(r"""APP_VERSION\s*=\s*["']([^"']+)["']""")
VERSION_MARKER = "system/version.json"

PRIMARY_BASE = "https://xn--0trse316ksta.top/updates"
FALLBACK_BASE = "https://github.com/minghaohong/StudyCheck/releases/download"

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FRONTEND = PROJECT_ROOT / "03_前端"


def _fail(message: str) -> int:
    print(f"[make_manifest] 错误：{message}", file=sys.stderr)
    return 1


def read_version(path: Path) -> str:
    if not path.is_file():
        raise FileNotFoundError(f"找不到 VERSION 文件：{path}")
    return path.read_text(encoding="utf-8-sig").strip()


def read_build_version(path: Path) -> str:
    if not path.is_file():
        raise FileNotFoundError(f"找不到 _build_version.py：{path}")
    match = APP_VERSION_RE.search(path.read_text(encoding="utf-8-sig"))
    if not match:
        raise ValueError(f"storage/_build_version.py 里没有 APP_VERSION：{path}")
    return match.group(1).strip()


def read_package_version(zip_path: Path) -> str:
    if not zip_path.is_file():
        raise FileNotFoundError(f"找不到便携包：{zip_path}")
    try:
        with zipfile.ZipFile(zip_path) as archive:
            try:
                raw = archive.read(VERSION_MARKER)
            except KeyError:
                raise ValueError(f"便携包里没有版本标记 {VERSION_MARKER}：{zip_path}")
    except zipfile.BadZipFile as exc:
        raise ValueError(f"便携包不是合法 zip：{zip_path}（{exc}）")
    try:
        payload = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"包内版本标记 {VERSION_MARKER} 不是合法 JSON：{exc}")
    version = str(payload.get("version") or "").strip()
    if not version:
        raise ValueError(f"包内版本标记 {VERSION_MARKER} 里没有 version 字段")
    return version


def sha256_of(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest(), path.stat().st_size


def find_release_artifact(version: str, filename: str) -> Path | None:
    """Look for a built artifact under <root>/release*/ (e.g. release装包)."""
    candidates: list[Path] = []
    for release_dir in sorted(PROJECT_ROOT.glob("release*")):
        if not release_dir.is_dir():
            continue
        target = release_dir / filename
        if target.is_file():
            candidates.append(target)
    if not candidates:
        return None
    return sorted(candidates)[0]


def build_manifest(
    version: str,
    installer: Path,
    portable: Path,
) -> tuple[dict, dict]:
    """Compute the manifest fields from the artifacts.

    Returns (fields, computed) where computed holds the raw
    sha256/size values used for the cross-checks.
    """
    installer_sha, installer_size = sha256_of(installer)
    portable_sha, portable_size = sha256_of(portable)
    fields = {
        "version": version,
        "file_name": installer.name,
        "sha256": installer_sha,
        "file_size_bytes": installer_size,
        "portable_url": f"{PRIMARY_BASE}/StudyCheck-v{version}-portable.zip",
        "portable_fallback_url": f"{FALLBACK_BASE}/v{version}/StudyCheck-v{version}-portable.zip",
        "portable_sha256": portable_sha,
        "portable_size_bytes": portable_size,
    }
    computed = {
        "installer_sha256": installer_sha,
        "installer_size": installer_size,
        "portable_sha256": portable_sha,
        "portable_size": portable_size,
    }
    return fields, computed


def check_existing_manifest(manifest: dict, version: str, fields: dict) -> list[str]:
    """Compare an existing manifest against computed values.

    Missing fields are fine (they will be filled in); present-but-
    different values are hard errors -- never silently overwrite a
    manifest that describes different bits.
    """
    problems: list[str] = []
    existing_version = str(manifest.get("version") or "").strip()
    if existing_version and existing_version != version:
        problems.append(
            f"清单 version={existing_version}，与 VERSION({version}) 不一致："
            "请先发版或用对应版本的构建产物重新生成"
        )
    for key in ("sha256", "file_size_bytes", "portable_sha256", "portable_size_bytes"):
        if manifest.get(key) in (None, ""):
            continue
        if str(manifest[key]) != str(fields[key]):
            problems.append(
                f"清单 {key}={manifest[key]}，与构建产物算出的 {fields[key]} 不一致"
            )
    if manifest.get("file_name") and manifest["file_name"] != fields["file_name"]:
        problems.append(
            f"清单 file_name={manifest['file_name']}，与安装包文件名 {fields['file_name']} 不一致"
        )
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="按构建产物生成更新清单（M2）")
    parser.add_argument("--version-file", default=str(FRONTEND / "VERSION"))
    parser.add_argument("--build-version-file", default=str(FRONTEND / "storage" / "_build_version.py"))
    parser.add_argument("--installer", default="", help="安装包 exe；留空按版本在 release*/ 下查找")
    parser.add_argument("--portable", default="", help="便携包 zip；留空按版本在 release*/ 下查找")
    parser.add_argument("--output", default=str(FRONTEND / "update_manifest.json"))
    parser.add_argument("--check-only", action="store_true", help="只校验不写文件")
    args = parser.parse_args(argv)

    version_file = Path(args.version_file)
    build_version_file = Path(args.build_version_file)
    output = Path(args.output)

    try:
        version = read_version(version_file)
    except (FileNotFoundError, OSError) as exc:
        return _fail(str(exc))
    print(f"VERSION            = {version}")
    if not VERSION_RE.match(version):
        return _fail(f"VERSION 不是 X.Y.Z 形式：{version!r}")

    try:
        build_version = read_build_version(build_version_file)
    except (FileNotFoundError, ValueError, OSError) as exc:
        return _fail(str(exc))
    print(f"_build_version.py  = {build_version}")
    if build_version != version:
        return _fail(
            f"APP_VERSION({build_version}) 与 VERSION({version}) 不一致："
            "构建会打出与源码标记不同的版本"
        )

    installer = Path(args.installer) if args.installer else None
    portable = Path(args.portable) if args.portable else None
    if installer is None:
        installer = find_release_artifact(version, f"StudyCheckSetup-v{version}.exe")
    if portable is None:
        portable = find_release_artifact(version, f"StudyCheck-v{version}-portable.zip")
    if installer is None or not installer.is_file():
        return _fail(
            f"找不到安装包产物 StudyCheckSetup-v{version}.exe"
            f"（--installer 指定路径，或放在 {PROJECT_ROOT}/release*/ 下）"
        )
    if portable is None or not portable.is_file():
        return _fail(
            f"找不到便携包产物 StudyCheck-v{version}-portable.zip"
            f"（--portable 指定路径，或放在 {PROJECT_ROOT}/release*/ 下）"
        )
    print(f"installer          = {installer}")
    print(f"portable           = {portable}")

    try:
        package_version = read_package_version(portable)
    except (FileNotFoundError, ValueError, OSError) as exc:
        return _fail(str(exc))
    print(f"包内版本标记       = {package_version}")
    if package_version != version:
        return _fail(
            f"包内版本标记({package_version}) 与 VERSION({version}) 不一致："
            "便携包不是当前版本的构建产物"
        )

    fields, computed = build_manifest(version, installer, portable)
    print(f"installer.sha256   = {computed['installer_sha256']}")
    print(f"installer.size     = {computed['installer_size']}")
    print(f"portable.sha256    = {computed['portable_sha256']}")
    print(f"portable.size      = {computed['portable_size']}")

    existing: dict = {}
    if output.is_file():
        try:
            existing = json.loads(output.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError as exc:
            return _fail(f"现有清单不是合法 JSON：{output}（{exc}）")
        if not isinstance(existing, dict):
            return _fail(f"现有清单不是 JSON 对象：{output}")
    problems = check_existing_manifest(existing, version, fields)
    if problems:
        for item in problems:
            print(f"[make_manifest] 错误：{item}", file=sys.stderr)
        return 1

    merged = dict(existing)
    merged.update(fields)
    if args.check_only:
        print(f"校验通过（--check-only，未写文件）：{output}")
        return 0
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(merged, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"已写入清单：{output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
