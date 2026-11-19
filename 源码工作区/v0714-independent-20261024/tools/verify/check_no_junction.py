#!/usr/bin/env python
"""仓库内禁止出现 junction / symlink（ADR-006 的守门员）。

背景
----
ADR-006 定的规矩：项目内部只用真实路径。理由有三个都踩过：
1. Windows 建 symlink 需要管理员；junction 会被部分杀软拦截；
2. git 对 reparse point 的处理在 Windows 上不稳定（会把目录当成普通目录整棵跟踪）；
3. 运行时如果通过链接读写 `user_data`，学生数据的真实位置就变得不可审计。

本脚本扫 `03_前端`、`02_后端`、`04_测试与联调`、`tools`，任何 reparse point 都算失败。
注意：它**不检查**仓库外的东西（比如 WorkBuddy 工作区的视图联接——那是给人看的入口，
不参与运行时，见 ADR-014）。

用法：
    py -3.14 tools/verify/check_no_junction.py

退出码：0 干净；1 发现链接。
"""
from __future__ import annotations

import ctypes
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
SCAN_ROOTS = ("03_前端", "02_后端", "04_测试与联调", "tools")

# reparse point 位（FILE_ATTRIBUTE_REPARSE_POINT）
REPARSE_FLAG = 0x400


def is_reparse_point(path: Path) -> bool:
    try:
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
    except OSError:
        return False
    if attrs == -1:  # INVALID_FILE_ATTRIBUTES
        return False
    return bool(attrs & REPARSE_FLAG)


def scan() -> list[Path]:
    found: list[Path] = []
    for root_name in SCAN_ROOTS:
        root = PROJECT / root_name
        if not root.is_dir():
            continue
        for path in root.rglob("*"):
            if any(part in {"__pycache__", "node_modules", ".venv", ".venv-studycheck", ".venv-studycheck-e-test", ".pytest_tmp", "user_data"} for part in path.parts):
                # .pytest_tmp：pytest tmp_path 工厂自己会建 "current" 符号链接，属于测试机制不是项目数据路径
                # user_data：运行时数据目录，若真被换成链接属于另一起事故，单独排查
                continue
            if is_reparse_point(path):
                found.append(path)
    return found


def main() -> int:
    if sys.platform != "win32":
        print("非 Windows 环境，本检查不适用。")
        return 0
    found = scan()
    if found:
        print(f"[失败] 仓库内发现 {len(found)} 个 junction/symlink（违反 ADR-006）：")
        for path in found[:20]:
            print(f"  - {path}")
        return 1
    print(f"通过：{', '.join(SCAN_ROOTS)} 内没有 junction/symlink（ADR-006）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
