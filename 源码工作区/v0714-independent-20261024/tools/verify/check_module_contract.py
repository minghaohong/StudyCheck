#!/usr/bin/env python
"""模块契约自检：每个模块的 docstring 是否讲清「对外接口 / 职责边界 / 我不做什么」。

背景（2026-11-18，学习 A 的产品源码后加的）
------------------------------------------
A 的模块能做到"10 分钟看懂 25 个文件"，靠的是每个模块开头就写清：
对外有哪几个接口、这个模块只负责哪一段、界面不许直连服务端。
我们的约定其实一样，但**没有强制**，覆盖不齐：想读一个模块要先翻 CHANGELOG 才知道它管什么。

这个脚本把那条约定变成可度量的数字，而不是靠自觉：
  1. DOC       有模块 docstring 且不少于 40 字；
  2. INTERFACE 提到对外接口/入口（接口、端点、/api、入口、命令行、路由、回调）；
  3. BOUNDARY  写了职责边界（只负责、只做、只写、只处理、不碰、边界、职责）；
  4. NON_GOAL  写了"不做什么"（不做、不负责、禁止、不保证、不会、不要）。

注意：这是**启发式**检查，命中关键词不等于写得好，漏词也不等于没写边界。
它的价值在趋势：覆盖率只能升不能降。

用法：
    py -3.14 tools/verify/check_module_contract.py
    py -3.14 tools/verify/check_module_contract.py --summary
    py -3.14 tools/verify/check_module_contract.py --json out/module_contract.json
    py -3.14 tools/verify/check_module_contract.py --fail-under 60 --strict

退出码：0 通过（或未开严格模式）；1 严格模式下不达标；2 有文件解析失败。
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "03_前端"

# 参与检查的包；顶层散件单独列（它们是入口脚本，同样该写清职责）。
PACKAGES = ("services", "learning", "desktop", "storage", "workflows", "web_desktop")
TOP_LEVEL = ("app.py", "client_launcher.py", "desktop_app.py", "web_desktop_app.py")

MIN_DOC_CHARS = 40
MIN_FILE_LINES = 30

INTERFACE_WORDS = (
    "接口", "端点", "/api", "入口", "命令行", "cli", "路由", "回调", "对外",
    "参数", "返回", "调用方", "用法", "谁调我", "函数",
)
BOUNDARY_WORDS = (
    "只负责", "只做", "只写", "只处理", "只读", "只保证", "不碰", "边界", "职责",
    "归这一层", "本模块", "这一层", "不直接", "不允许",
)
NON_GOAL_WORDS = (
    "不做", "不负责", "禁止", "不保证", "不会", "不要", "不支持", "我不做", "既不", "不能",
)

GRADE_FULL = "完整"
GRADE_PARTIAL = "部分"
GRADE_MISSING = "缺"


def iter_modules(root: Path) -> list[Path]:
    files: list[Path] = []
    for package in PACKAGES:
        directory = root / package
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob("*.py")):
            if any(part in {"__pycache__", "node_modules", "system"} for part in path.parts):
                continue
            if path.name == "__init__.py":
                continue
            files.append(path)
    for name in TOP_LEVEL:
        path = root / name
        if path.is_file():
            files.append(path)
    return files


def module_docstring(path: Path) -> str:
    source = path.read_text(encoding="utf-8-sig")
    return ast.get_docstring(ast.parse(source), clean=True) or ""


def inspect(path: Path, root: Path) -> dict:
    relative = path.relative_to(root).as_posix()
    try:
        lines = len(path.read_text(encoding="utf-8-sig").splitlines())
    except OSError as exc:
        return {"file": relative, "error": str(exc)}
    if lines < MIN_FILE_LINES:
        return {"file": relative, "skipped": True, "lines": lines}
    try:
        doc = module_docstring(path)
    except (SyntaxError, UnicodeDecodeError) as exc:
        return {"file": relative, "error": f"{type(exc).__name__}: {exc}", "lines": lines}

    lowered = doc.lower()
    has_doc = len(doc.strip()) >= MIN_DOC_CHARS
    checks = {
        "doc": has_doc,
        "interface": any(word in lowered for word in INTERFACE_WORDS),
        "boundary": any(word in lowered for word in BOUNDARY_WORDS),
        "non_goal": any(word in lowered for word in NON_GOAL_WORDS),
    }
    score = sum(1 for hit in checks.values() if hit)
    grade = GRADE_FULL if score == 4 else (GRADE_PARTIAL if score >= 2 else GRADE_MISSING)
    missing = [name for name, hit in checks.items() if not hit]
    return {
        "file": relative,
        "lines": lines,
        "score": score,
        "grade": grade,
        "missing": missing,
        "doc_chars": len(doc.strip()),
    }


def render(rows: list[dict], top: int) -> str:
    ok = [row for row in rows if row.get("grade") == GRADE_FULL]
    partial = [row for row in rows if row.get("grade") == GRADE_PARTIAL]
    missing = [row for row in rows if row.get("grade") == GRADE_MISSING]
    skipped = [row for row in rows if row.get("skipped")]
    errors = [row for row in rows if row.get("error")]
    graded = len(ok) + len(partial) + len(missing)
    rate = (len(ok) / graded * 100) if graded else 0.0

    lines = [
        f"检查目录：{FRONTEND}",
        f"参与检查 {graded} 个模块（跳过 {len(skipped)} 个小文件），解析失败 {len(errors)} 个",
        f"完整 {len(ok)} · 部分 {len(partial)} · 缺 {len(missing)} → 契约完整率 {rate:.1f}%",
        "",
        "| 模块 | 行数 | 分数 | 缺什么 |",
        "|---|---|---|---|",
    ]
    worst = sorted(missing + partial, key=lambda row: (row["score"], -row["lines"]))[:top]
    for row in worst:
        lines.append(f"| `{row['file']}` | {row['lines']} | {row['score']}/4 | {'、'.join(row['missing'])} |")
    if errors:
        lines.append("")
        lines.append("解析失败：")
        for row in errors[:10]:
            lines.append(f"- `{row['file']}`：{row['error']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="模块 docstring 契约自检")
    parser.add_argument("--root", default=str(FRONTEND), help="03_前端 目录")
    parser.add_argument("--top", type=int, default=15, help="列出最差的 N 个模块")
    parser.add_argument("--summary", action="store_true", help="只打统计行，不列清单")
    parser.add_argument("--json", help="把明细写到这个 JSON 文件")
    parser.add_argument("--fail-under", type=float, default=None, help="完整率低于这个百分比就判失败")
    parser.add_argument("--strict", action="store_true", help="有任何一个模块不满分就判失败")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    if not root.is_dir():
        raise SystemExit(f"[错误] 找不到源码目录：{root}")

    rows = [inspect(path, root) for path in iter_modules(root)]
    graded = [row for row in rows if "grade" in row]
    ok = [row for row in graded if row["grade"] == GRADE_FULL]
    rate = (len(ok) / len(graded) * 100) if graded else 0.0

    print(render(rows, 0 if args.summary else args.top))

    if args.json:
        target = Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps({"root": str(root), "full_rate": round(rate, 2), "rows": rows}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"\n明细已写入：{target}")

    errors = [row for row in rows if row.get("error")]
    if args.strict and len(ok) != len(graded):
        print(f"\n[失败] 严格模式下有 {len(graded) - len(ok)} 个模块未写全契约。")
        return 1
    if args.fail_under is not None and rate < args.fail_under:
        print(f"\n[失败] 契约完整率 {rate:.1f}% 低于门槛 {args.fail_under}%。")
        return 1
    if errors:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
