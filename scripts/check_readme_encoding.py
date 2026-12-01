# -*- coding: utf-8 -*-
"""SC-45-4 回归检查：README 类文件统一 UTF-8（无 BOM、零乱码）。

范围（与 SC-45-4 验收口径一致）：
  - 仓根 README.md
  - 源码工作区/v0714-independent-20261024/ 下所有 README* 文件
    （含 03_前端/README.md、README_RELEASE_STUDENT.md）

逐文件检查：
  1. 无 UTF-8 BOM（仓库 md 口径：421 个跟踪 md 仅 3 个带 BOM，余皆无 BOM）
  2. 全文 strict UTF-8 解码通过
  3. U+FFFD（替换字符）数量为 0
  4. 无双重编码 mojibake 特征（UTF-8 字节被误读为 Latin-1/CP1252 的残留、
     以及 GBK 替换残留“锟斤拷”）
  5. 无连续 3 个以上的 '?'（2026-11-05 损坏模式：汉字整段变 '?'）

用法：
  python scripts/check_readme_encoding.py [--root D:\\Dev\\StudyCheck]
通过返回 0，任一文件不通过返回 1；输出逐文件结果与汇总。
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# 双重编码残留：UTF-8 字节被误读为 Latin-1/CP1252 后留下的特征序列，
# 以及 GBK 解码失败残留“锟斤拷”(U+951F U+65A4 U+62F7)。
MOJIBAKE_RE = re.compile(
    r"\u00c3[\u0080-\u00bf]"  # Ã + 后续字节，如 Ã©
    r"|\u00e2\u20ac(?:\u0153|\u009d|\u009c|\u0098|\u0099|\u201c|\u201d)"  # â€ + 引号/破折号残片
    r"|\u00e6[\u009c-\u009f]"  # æ + ...
    r"|\u00f0\u009f"  # ðŸ（emoji 双重编码）
    r"|\u951f\u65a4\u62f7"  # 锟斤拷
)
QUESTION_RUN_RE = re.compile(r"\?{3,}")

SCOPE_PREFIX = "源码工作区/v0714-independent-20261024/"


def readme_files(root: Path):
    """优先用 git 跟踪清单（只查入库文件）；git 不可用时退回文件系统遍历。"""
    try:
        out = subprocess.run(
            ["git", "ls-files"], cwd=root, capture_output=True,
            text=True, encoding="utf-8", timeout=30,
        )
        names = out.stdout.splitlines()
    except Exception:
        names = []
    files = []
    if names:
        for name in names:
            name = name.strip()
            base = name.rsplit("/", 1)[-1].lower()
            if not (base.startswith("readme") or base.startswith("readme_")):
                continue
            if name == "README.md" or name.startswith(SCOPE_PREFIX):
                files.append(root / name)
    else:
        root_readme = root / "README.md"
        if root_readme.is_file():
            files.append(root_readme)
        files.extend(
            p for p in (root / SCOPE_PREFIX).rglob("README*")
            if p.is_file() and p.name.lower().startswith("readme")
        )
    return sorted(set(files))


def check(path: Path, root: Path):
    rel = str(path.relative_to(root))
    b = path.read_bytes()
    problems = []
    if b.startswith(b"\xef\xbb\xbf"):
        problems.append("BOM")
    try:
        s = b.decode("utf-8")
    except UnicodeDecodeError as e:
        problems.append(f"UTF8-DECODE-FAIL byte {e.start}: {e.reason}")
        s = b.decode("utf-8", errors="replace")
    if s.count("\ufffd"):
        problems.append(f"U+FFFD x{s.count(chr(0xfffd))}")
    hits = list(MOJIBAKE_RE.finditer(s))
    if hits:
        lines = sorted({s.count("\n", 0, m.start()) + 1 for m in hits})
        problems.append(f"mojibake x{len(hits)} lines {lines}")
    qlines = [
        i for i, line in enumerate(s.splitlines(), 1)
        if QUESTION_RUN_RE.search(line)
    ]
    if qlines:
        problems.append(f"'?' runs lines {qlines}")
    return rel, len(b), len(s.splitlines()), problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(REPO_ROOT))
    args = ap.parse_args()
    root = Path(args.root)
    files = readme_files(root)
    print(f"scanned {len(files)} README files under {root}")
    bad = 0
    for f in files:
        rel, nbytes, nlines, problems = check(f, root)
        if problems:
            bad += 1
            print(f"[BAD] {rel} | {nbytes}B {nlines} lines | " + "; ".join(problems))
        else:
            print(f"[OK ] {rel} | {nbytes}B {nlines} lines")
    print(f"TOTAL {len(files)} BAD {bad}")
    print("PASS" if bad == 0 else "FAIL")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
