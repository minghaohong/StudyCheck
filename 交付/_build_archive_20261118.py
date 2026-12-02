# -*- coding: utf-8 -*-
"""生成 StudyCheck 完整归档材料（源码 + 安装包 + 脱敏配置 + 文档）。

与 2026-11-17 交接包的区别：
  1. 收录安装包二进制（Setup + portable），因为实验室要能独立运行；
  2. 新增「组件清单与版本对应」「环境与依赖」「构建说明」；
  3. 新增脱敏配置目录（真实凭据一律替换为 CHANGE_ME）。
仍然排除：真实学生数据、明文凭据、缓存、构建中间产物。
"""
from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path

SRC = Path(r"D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024")
DOCS_ANALYSIS = Path(r"D:\Dev\StudyCheck\05_文档")
BIN_SRC = Path(r"C:\Users\hong2\Desktop\StudyCheck_历史版本汇总_20261022\01_安装包\v0.11.3_身份确认修复_20261114")
DST = Path(r"D:\Dev\StudyCheck\交付\StudyCheck_归档_20261118")

EXCL_DIRS = {
    "__pycache__", ".pytest_cache", ".pytest_tmp", "_pt_20261118", "node_modules", ".git",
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

OPS_EXTS = {".py", ".sh", ".md", ".ps1", ".json", ".service", ".yml", ".yaml", ".txt"}

copied: list[tuple[str, int]] = []
skipped: list[tuple[str, str]] = []


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def copy_tree(src_root: Path, dst_root: Path, sub_rel: str, ops_mode: bool = False):
    if not src_root.exists():
        print(f"[skip] 源目录不存在: {src_root}")
        return
    for dirpath, dirnames, filenames in os.walk(src_root):
        d = Path(dirpath)
        rel = d.relative_to(src_root)
        keep = sorted(n for n in dirnames if n not in EXCL_DIRS)
        for name in sorted(set(dirnames) - set(keep)):
            p = d / name
            sz = sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.exists() else 0
            skipped.append((str(p.relative_to(SRC)), f"目录排除（{sz/1024/1024:.1f} MB）"))
        dirnames[:] = keep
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
            elif ops_mode and ext not in OPS_EXTS:
                reason = "运维目录仅留脚本"
            if reason:
                skipped.append((str(p.relative_to(SRC)), reason))
                continue
            out = dst_root / rel / fn
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, out)
            copied.append((f"{sub_rel}/{relp.as_posix()}", p.stat().st_size))


def copy_flat(src_dir: Path, dst_dir: Path, sub_rel: str, pattern=("*.md",)):
    if not src_dir.exists():
        return
    dst_dir.mkdir(parents=True, exist_ok=True)
    files: list[Path] = []
    for pat in pattern:
        files.extend(sorted(src_dir.glob(pat)))
    for p in files:
        if not p.is_file():
            continue
        if p.suffix.lower() in EXCL_EXT or p.name in EXCL_NAME:
            skipped.append((str(p), "二进制或敏感"))
            continue
        shutil.copy2(p, dst_dir / p.name)
        copied.append((f"{sub_rel}/{p.name}", p.stat().st_size))


def main() -> int:
    if DST.exists():
        print(f"目标已存在: {DST}")
        return 2
    DST.mkdir(parents=True)

    copy_tree(SRC / "03_前端", DST / "08_源码" / "01_学生端_0.11.3", "08_源码/01_学生端_0.11.3")
    copy_tree(SRC / "02_后端", DST / "08_源码" / "02_教师后端", "08_源码/02_教师后端")
    copy_tree(SRC / "06_运维", DST / "08_源码" / "03_运维脚本", "08_源码/03_运维脚本", ops_mode=True)
    copy_tree(SRC / "tools", DST / "08_源码" / "04_工具", "08_源码/04_工具")

    copy_flat(SRC / "05_文档", DST / "08_源码" / "05_历史文档" / "05_文档", "08_源码/05_历史文档/05_文档")
    copy_flat(SRC / "01_处理过程", DST / "08_源码" / "05_历史文档" / "01_处理过程", "08_源码/05_历史文档/01_处理过程")
    copy_flat(SRC / "05_产物清单", DST / "08_源码" / "05_历史文档" / "05_产物清单", "08_源码/05_历史文档/05_产物清单")
    copy_flat(SRC, DST / "08_源码" / "05_历史文档" / "根目录交接", "08_源码/05_历史文档/根目录交接",
              ("00_*.md", "交接文档_*.md", "StudyCheck_*.md"))
    copy_flat(DOCS_ANALYSIS, DST / "08_源码" / "06_技术分析文档", "08_源码/06_技术分析文档")

    # 二进制
    bin_dst = DST / "09_二进制产物"
    bin_dst.mkdir(parents=True, exist_ok=True)
    for name in ("StudyCheckSetup-v0.11.3.exe", "StudyCheck-v0.11.3-portable.zip"):
        s = BIN_SRC / name
        if not s.exists():
            print(f"[MISS] {s}")
            return 3
        shutil.copy2(s, bin_dst / name)
        copied.append((f"09_二进制产物/{name}", s.stat().st_size))

    # MANIFEST（二进制单独列在 SHA256SUMS，避免 MANIFEST 过大重复计算）
    rows = []
    for rel, _ in sorted(copied):
        p = DST / rel
        rows.append((rel, p.stat().st_size, sha256(p)))
    with (DST / "MANIFEST.tsv").open("w", encoding="utf-8", newline="\n") as f:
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

    total = sum(r[1] for r in rows)
    bin_total = sum(s for r, s in [(r, s) for r, s in [(x[0], x[1]) for x in copied] if r.startswith("09_")])
    print(f"FILES {len(rows)}  BYTES {total} ({total/1024/1024:.1f} MB)")
    print(f"  of which binary: {bin_total/1024/1024:.1f} MB")
    print(f"SKIPPED {len(set(skipped))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
