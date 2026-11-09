# -*- coding: utf-8 -*-
"""把 StudyCheck v0.7.2 交付目录打包成归档 zip（排除安装包副本、密钥种子、构建中间产物）"""
import os
import pathlib
import zipfile

ROOT = pathlib.Path(
    r"C:\Users\hong2\WorkBuddy\2026-10-22-00-23-37\StudyCheck\StudyCheck_全量接管包_20261022"
)
VERSION = "v0.7.2"
ARC_ROOT = f"StudyCheck_{VERSION}_全量交付_20261022"
OUT = pathlib.Path(
    r"C:\Users\hong2\Desktop\StudyCheck_历史版本汇总_20261022\02_完整交付包与源码包"
    f"\\{ARC_ROOT}.zip"
)

EXCLUDE_DIRS = {"__pycache__", "build", "dist", ".pytest_cache", ".git", "release安装包", "_superseded"}
# 构建时下载的便携 Node 运行时（prepare_portable_node.ps1 产物），不属于源码
EXCLUDE_PREFIXES = ("source/debug/system/runtime", "run_tests/_it")
EXCLUDE_FILES = {
    "source/debug/user_data/config/settings.json",
    "source/debug/user_data/config/client_settings.json",
}
EXCLUDE_SUFFIX = {".pyc", ".pyo", ".log", ".sqlite3", ".db", ".env"}


def rel_posix(p: pathlib.Path) -> str:
    return p.relative_to(ROOT).as_posix()


def main():
    files = []
    skipped = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS]
        for name in filenames:
            full = pathlib.Path(dirpath) / name
            rel = rel_posix(full)
            if rel.startswith(EXCLUDE_PREFIXES):
                skipped.append(rel)
                continue
            if rel in EXCLUDE_FILES or full.suffix.lower() in EXCLUDE_SUFFIX:
                skipped.append(rel)
                continue
            files.append(full)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    if OUT.exists():
        OUT.unlink()

    total = 0
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for f in sorted(files):
            arc = ARC_ROOT + "/" + rel_posix(f)
            zf.write(f, arc)
            total += f.stat().st_size

    print("FILES=%d" % len(files))
    print("RAW_MB=%.1f" % (total / 1024 / 1024))
    print("ZIP_MB=%.1f" % (OUT.stat().st_size / 1024 / 1024))
    print("OUT=%s" % OUT)
    print("SKIPPED=%d" % len(skipped))
    for s in skipped[:10]:
        print("  skip:", s)


if __name__ == "__main__":
    main()
