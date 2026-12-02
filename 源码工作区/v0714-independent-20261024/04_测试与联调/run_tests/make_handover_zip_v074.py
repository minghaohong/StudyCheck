# -*- coding: utf-8 -*-
"""生成 StudyCheck v0.7.4 全量交接包。

结构：

    00_交接说明_START_HERE.md      先看这个
    01_处理过程/                   版本说明、测试报告、验收报告、变化对比
    02_后端/                       cloud_services 全量源码（含测试）
    03_前端/                       debug 全量源码（含热更新模块与测试）
    04_测试与联调/                  tests/ 与 run_tests/ 脚本
    05_产物清单/                   安装包与便携包的哈希、大小、位置（不含二进制）
    06_运维/                       上线与回滚手册

红线：不含密钥种子（user_data/config/*.json）、正式数据库、学生附件、*.env、
构建中间产物与随包下载的 Node 运行时。
"""

import hashlib
import json
import os
import pathlib
import zipfile

ROOT = pathlib.Path(
    r"C:\Users\hong2\WorkBuddy\2026-10-22-00-23-37\StudyCheck\StudyCheck_全量接管包_20261022"
)
OUT = pathlib.Path(
    r"C:\Users\hong2\Desktop\StudyCheck_历史版本汇总_20261022\02_完整交付包与源码包"
    r"\StudyCheck_v0.7.4_全量交接_20261022.zip"
)
ARC = "StudyCheck_v0.7.4_全量交接_20261022"

EXCLUDE_DIRS = {
    "__pycache__", "build", "dist", ".pytest_cache", ".git",
    "release安装包", "_superseded", "node_modules", ".workbuddy",
}
EXCLUDE_PREFIXES = (
    "source/debug/system/runtime",   # 构建期下载的便携 Node 运行时，非源码
    "source/debug/system/vendor/douyin-downloader",
    "run_tests/_it",
    "run_tests/__pycache__",
    "source/release",
)
EXCLUDE_FILES = {
    "source/debug/user_data/config/settings.json",        # 含后端地址与令牌
    "source/debug/user_data/config/client_settings.json",
}
EXCLUDE_SUFFIX = {".pyc", ".pyo", ".log", ".sqlite3", ".db", ".env", ".exe", ".zip"}


def rel_posix(path: pathlib.Path) -> str:
    return path.relative_to(ROOT).as_posix()


def arcname(path: pathlib.Path) -> str:
    rel = rel_posix(path)
    if rel.startswith("source/cloud_services/"):
        return ARC + "/02_后端/" + rel[len("source/cloud_services/"):]
    if rel.startswith("source/debug/"):
        return ARC + "/03_前端/" + rel[len("source/debug/"):]
    if rel.startswith("tests/"):
        return ARC + "/04_测试与联调/tests/" + rel[len("tests/"):]
    if rel.startswith("run_tests/"):
        return ARC + "/04_测试与联调/run_tests/" + rel[len("run_tests/"):]
    if rel.startswith("docs/"):
        return ARC + "/01_处理过程/" + rel[len("docs/"):]
    return ARC + "/07_其它/" + rel


def product_note() -> str:
    archive_dir = pathlib.Path(
        r"C:\Users\hong2\Desktop\StudyCheck_历史版本汇总_20261022"
    )
    installer = archive_dir / "01_安装包" / "StudyCheckSetup-v0.7.4.exe"
    portable = archive_dir / "01_安装包" / "StudyCheck-v0.7.4-portable.zip"
    delivery = archive_dir / "02_完整交付包与源码包" / "StudyCheck_v0.7.4_全量交付_20261022.zip"
    rows = []
    for label, path in (
        ("安装包", installer),
        ("热更新便携包", portable),
        ("全量交付包（源码）", delivery),
    ):
        if path.exists():
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            rows.append(f"| {label} | `{path.name}` | {path.stat().st_size:,} | `{sha}` |")
        else:
            rows.append(f"| {label} | `{path.name}` | 缺失 | — |")
    manifest = ROOT / "source" / "debug" / "update_manifest.json"
    payload = json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() else {}
    return "\n".join(
        [
            "# v0.7.4 产物清单",
            "",
            "> 二进制产物太大不放在交接包里，位置与哈希如下（都已在历史归档目录中）。",
            "",
            "| 类别 | 文件 | 字节 | SHA256 |",
            "|---|---|---|---|",
            *rows,
            "",
            "## 更新清单关键字段（`source/debug/update_manifest.json`）",
            "",
            "```json",
            json.dumps(
                {k: v for k, v in payload.items() if k != "changelog"},
                ensure_ascii=False,
                indent=2,
            ),
            "```",
            "",
            "## 校验方式",
            "",
            "```python",
            "import hashlib, pathlib",
            "p = pathlib.Path(r'C:\\Users\\hong2\\Desktop\\StudyCheck_历史版本汇总_20261022\\01_安装包\\StudyCheckSetup-v0.7.4.exe')",
            "print(hashlib.sha256(p.read_bytes()).hexdigest())",
            "```",
        ]
    )


def main() -> None:
    files: list[pathlib.Path] = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS]
        for name in filenames:
            full = pathlib.Path(dirpath) / name
            rel = rel_posix(full)
            if rel.startswith(EXCLUDE_PREFIXES):
                continue
            if rel in EXCLUDE_FILES or full.suffix.lower() in EXCLUDE_SUFFIX:
                continue
            if "交接" in rel and rel.endswith(".md") and rel.startswith("docs/交接"):
                continue  # 交接说明单独放根目录
            files.append(full)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    if OUT.exists():
        OUT.unlink()

    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr(
            ARC + "/00_交接说明_START_HERE.md",
            (ROOT / "docs" / "交接_START_HERE_v074.md").read_text(encoding="utf-8"),
        )
        zf.writestr(ARC + "/05_产物清单/产物哈希与位置.md", product_note())
        zf.writestr(
            ARC + "/06_运维/上线与回滚操作手册.md",
            (ROOT / "docs" / "运维_上线与回滚手册_v074.md").read_text(encoding="utf-8"),
        )
        for path in sorted(files):
            zf.write(path, arcname(path))

    print("FILES=%d" % (len(files) + 3))
    print("ZIP_MB=%.1f" % (OUT.stat().st_size / 1024 / 1024))
    print("OUT=%s" % OUT)
    print("SHA256=%s" % hashlib.sha256(OUT.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
