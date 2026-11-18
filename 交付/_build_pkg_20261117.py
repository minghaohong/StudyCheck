# -*- coding: utf-8 -*-
"""生成 StudyCheck 技术交接包（源码留档，剔除数据/二进制/密钥）。"""
from __future__ import annotations

import hashlib
import os
import shutil
import sys
from pathlib import Path

SRC = Path(r"D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024")
DOCS_ANALYSIS = Path(r"D:\Dev\StudyCheck\05_文档")
DST = Path(r"D:\Dev\StudyCheck\交付\StudyCheck_技术交接包_20261117")

EXCL_DIRS = {
    "__pycache__", ".pytest_cache", ".pytest_tmp", "node_modules", ".git",
    "user_data", "dist", "build", "muse-v0917-inspection",
    "studycheck-wechat-ops", "_orphaned_20261029", "runtime",
    "lineage-calibration-20261107", "live-merge-20261104",
    "release安装包", "media", "staticfiles", ".idea", ".vscode",
}
EXCL_EXT = {
    ".pyc", ".pyo", ".exe", ".dll", ".zip", ".7z", ".rar", ".mp4", ".mp3",
    ".wav", ".sqlite3", ".db", ".log", ".bin", ".lock", ".pem", ".key",
    ".p12", ".msi", ".node", ".so", ".dylib",
}
EXCL_NAME = {
    ".env",
    "personal_episode_lineage.json",              # 含学生名单
    "personal_homework_baseline_20261106.json",   # 含学生增量明细
    "student_roster.csv",                         # 88 名真实学生姓名
    "StudyCheck_微信标准备注与分类_20261101_修订版.md",  # 含真实学生姓名
}
EXCL_PREFIX = ("build_log",)

# 运维目录：保留可读脚本、发行清单与变更记录
OPS_EXTS = {".py", ".sh", ".md", ".ps1", ".json", ".service", ".yml", ".yaml", ".txt"}
OPS_ALLOW: set[str] = set()

copied: list[tuple[str, int]] = []
skipped: list[tuple[str, str]] = []


def copy_tree(src_root: Path, dst_root: Path, sub_rel: str, ops_mode: bool = False):
    for dirpath, dirnames, filenames in os.walk(src_root):
        d = Path(dirpath)
        rel = d.relative_to(src_root)
        dirnames[:] = sorted(n for n in dirnames if n not in EXCL_DIRS)
        for name in dirnames:
            if name in EXCL_DIRS:
                skipped.append((str((d / name).relative_to(SRC)), "目录排除"))
        for fn in sorted(filenames):
            p = d / fn
            relp = p.relative_to(src_root)
            ext = p.suffix.lower()
            reason = None
            if fn in EXCL_NAME:
                reason = "敏感/个人信息"
            elif any(fn.startswith(x) for x in EXCL_PREFIX):
                reason = "构建日志"
            elif ext in EXCL_EXT:
                reason = f"二进制或数据({ext})"
            elif ops_mode and ext not in OPS_EXTS and fn not in OPS_ALLOW:
                reason = "运维目录仅留脚本"
            if reason:
                skipped.append((str(relp), reason))
                continue
            out = dst_root / rel / fn
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, out)
            copied.append((str(Path(sub_rel) / relp), p.stat().st_size))


def copy_flat(src_dir: Path, dst_dir: Path, sub_rel: str, pattern: tuple[str, ...] = ("*.md",)):
    if not src_dir.exists():
        return
    dst_dir.mkdir(parents=True, exist_ok=True)
    files: list[Path] = []
    for pat in pattern:
        files.extend(sorted(src_dir.glob(pat)))
    for p in files:
        if not p.is_file():
            continue
        if p.suffix.lower() in EXCL_EXT:
            skipped.append((str(p), "二进制或数据"))
            continue
        if p.name in EXCL_NAME:
            skipped.append((str(p), "敏感/个人信息"))
            continue
        shutil.copy2(p, dst_dir / p.name)
        copied.append((str(Path(sub_rel) / p.name), p.stat().st_size))


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    if DST.exists():
        print(f"目标已存在，先移走: {DST}")
        return 2
    DST.mkdir(parents=True)

    copy_tree(SRC / "03_前端", DST / "src" / "01_学生端_v0.11.3", "src/01_学生端_v0.11.3")
    copy_tree(SRC / "02_后端", DST / "src" / "02_教师后端", "src/02_教师后端")
    copy_tree(SRC / "06_运维", DST / "src" / "03_运维脚本", "src/03_运维脚本", ops_mode=True)
    copy_tree(SRC / "tools", DST / "src" / "04_工具", "src/04_工具")

    copy_flat(SRC / "05_文档", DST / "src" / "05_历史文档" / "05_文档", "src/05_历史文档/05_文档")
    copy_flat(SRC / "01_处理过程", DST / "src" / "05_历史文档" / "01_处理过程", "src/05_历史文档/01_处理过程")
    copy_flat(SRC / "05_产物清单", DST / "src" / "05_历史文档" / "05_产物清单", "src/05_历史文档/05_产物清单")
    copy_flat(SRC, DST / "src" / "05_历史文档" / "根目录交接", "src/05_历史文档/根目录交接", ("00_*.md", "交接文档_*.md", "StudyCheck_*.md"))
    copy_flat(DOCS_ANALYSIS, DST / "src" / "06_技术分析文档", "src/06_技术分析文档")

    # MANIFEST
    rows = []
    for rel, _ in sorted(copied):
        p = DST / rel
        rows.append((rel, p.stat().st_size, sha256(p)))
    tsv = DST / "MANIFEST.tsv"
    with tsv.open("w", encoding="utf-8", newline="\n") as f:
        f.write("path\tsize_bytes\tsha256\n")
        for rel, size, h in rows:
            f.write(f"{rel}\t{size}\t{h}\n")
    with (DST / "MANIFEST.sha256").open("w", encoding="utf-8", newline="\n") as f:
        for rel, _, h in rows:
            f.write(f"{h}  {rel}\n")

    with (DST / "COPY_LOG.tsv").open("w", encoding="utf-8", newline="\n") as f:
        f.write("excluded_path\treason\n")
        for rel, reason in sorted(set(skipped)):
            f.write(f"{rel}\t{reason}\n")

    total = sum(s for _, _, s in rows) if False else sum(r[1] for r in rows)
    print(f"FILES {len(rows)}  BYTES {total}  ({total/1024/1024:.1f} MB)")
    print(f"SKIPPED {len(set(skipped))} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
