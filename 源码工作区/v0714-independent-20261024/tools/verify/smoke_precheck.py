#!/usr/bin/env python
"""SC-21 冒烟前置预检（无 GUI）。

本脚本只做“能不能开始冒烟”的结构性检查，不冒充 GUI 冒烟结果：
1. 检查冒烟清单、发版门禁清单、候选包前置文件是否可读；
2. 检查核心入口文件语法可编译；
3. 可选 `--with-tests` 跑学生端轻量测试（默认不跑，避免预检变全量 CI）；
4. 输出 JSON + Markdown 证据，退出码 0/1。

用法：
    py -3.14 tools/verify/smoke_precheck.py --version 0.13.0
    py -3.14 tools/verify/smoke_precheck.py --version 0.13.0 --out docs/evidence/SC-21
"""
from __future__ import annotations

import argparse
import json
import os
import py_compile
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
WORKSPACE = Path(__file__).resolve().parents[2]
OUT_DEFAULT = ROOT / "docs" / "evidence" / "SC-21"

CHECKLIST = ROOT / "docs" / "smoke_checklist.md"
GATE = ROOT / "docs" / "release_gate.md"
BOOTSTRAP = ROOT / "scripts" / "bootstrap.ps1"
LOCKFILE = ROOT / "requirements-lock.txt"

STEPS = (
    "S01 安装", "S02 首启引导", "S03 导入 MD", "S04 在线播放",
    "S05 下载播放", "S06 作答", "S07 自查", "S08 提交",
    "S09 回执", "S10 检查更新", "S11 一键反馈",
)

CORE_FILES = (
    WORKSPACE / "03_前端" / "web_desktop_app.py",
    WORKSPACE / "03_前端" / "desktop_app.py",
    WORKSPACE / "03_前端" / "app_logging.py",
    WORKSPACE / "03_前端" / "services" / "telemetry_sink.py",
    WORKSPACE / "03_前端" / "web_ui_probe" / "app.js",
    WORKSPACE / "03_前端" / "web_ui_probe" / "core" / "support.js",
)


def file_check(path: Path, purpose: str) -> dict[str, object]:
    ok = path.is_file() and path.stat().st_size > 0
    return {
        "name": purpose,
        "path": str(path),
        "status": "PASS" if ok else "BLOCKED",
        "detail": f"exists={path.exists()}, size={path.stat().st_size if path.exists() else 0}",
    }


def checklist_steps(text: str) -> tuple[bool, list[str]]:
    missing: list[str] = []
    for step in STEPS:
        if step not in text:
            missing.append(step)
    return not missing, missing


def run(cmd: list[str], cwd: Path, timeout: int = 60) -> dict[str, object]:
    started = time.perf_counter()
    try:
        cp = subprocess.run(
            cmd, cwd=str(cwd), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
        return {
            "cmd": " ".join(cmd),
            "cwd": str(cwd),
            "exit_code": cp.returncode,
            "duration_s": round(time.perf_counter() - started, 3),
            "stdout_tail": "\n".join((cp.stdout or "").splitlines()[-20:]),
            "stderr_tail": "\n".join((cp.stderr or "").splitlines()[-20:]),
        }
    except Exception as exc:
        return {
            "cmd": " ".join(cmd), "cwd": str(cwd), "exit_code": 127,
            "duration_s": round(time.perf_counter() - started, 3),
            "stdout_tail": "", "stderr_tail": f"{type(exc).__name__}: {exc}",
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="SC-21 冒烟前置预检（无 GUI）")
    parser.add_argument("--version", default="", help="候选版本；留空读取 03_前端/VERSION")
    parser.add_argument("--out", default=str(OUT_DEFAULT), help="证据输出目录")
    parser.add_argument("--with-tests", action="store_true", help="附加学生端 pytest 轻量复跑")
    args = parser.parse_args()

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    version = args.version.strip()
    if not version:
        version_file = WORKSPACE / "03_前端" / "VERSION"
        version = version_file.read_text(encoding="utf-8-sig").strip() if version_file.exists() else ""

    checks: list[dict[str, object]] = []
    checks.append(file_check(CHECKLIST, "冒烟清单 docs/smoke_checklist.md"))
    checks.append(file_check(GATE, "发版门禁 docs/release_gate.md"))
    checks.append(file_check(BOOTSTRAP, "干净机 bootstrap"))
    checks.append(file_check(LOCKFILE, "依赖锁 requirements-lock.txt"))

    checklist_text = CHECKLIST.read_text(encoding="utf-8-sig", errors="replace") if CHECKLIST.exists() else ""
    steps_ok, missing_steps = checklist_steps(checklist_text)
    checks.append({
        "name": "冒烟清单 11 步完整",
        "path": str(CHECKLIST),
        "status": "PASS" if steps_ok else "BLOCKED",
        "detail": "missing=" + json.dumps(missing_steps, ensure_ascii=False),
    })

    gate_text = GATE.read_text(encoding="utf-8-sig", errors="replace") if GATE.exists() else ""
    gate_ok = "8 条发版门禁" in gate_text and "P0 快速否决项" in gate_text
    checks.append({
        "name": "发版门禁 P0 清单结构",
        "path": str(GATE),
        "status": "PASS" if gate_ok else "BLOCKED",
        "detail": "需要包含 8 条发版门禁与 P0 快速否决项",
    })

    compile_results: list[dict[str, object]] = []
    for path in CORE_FILES:
        if not path.exists():
            compile_results.append({"path": str(path), "status": "BLOCKED", "detail": "文件缺失"})
            continue
        try:
            if path.suffix == ".py":
                py_compile.compile(str(path), doraise=True)
                compile_results.append({"path": str(path), "status": "PASS", "detail": "py_compile OK"})
            else:
                cp = run(["node", "--check", str(path)], WORKSPACE / "03_前端", timeout=20)
                compile_results.append({
                    "path": str(path),
                    "status": "PASS" if cp["exit_code"] == 0 else "FAIL",
                    "detail": cp["stderr_tail"] or cp["stdout_tail"] or "node --check OK",
                })
        except Exception as exc:
            compile_results.append({"path": str(path), "status": "FAIL", "detail": str(exc)})

    compile_ok = all(item["status"] == "PASS" for item in compile_results)
    checks.append({
        "name": "核心入口语法预检",
        "path": str(WORKSPACE / "03_前端"),
        "status": "PASS" if compile_ok else "FAIL",
        "detail": compile_results,
    })

    tests: dict[str, object] | None = None
    if args.with_tests:
        tests = run(
            [sys.executable, "-m", "pytest", "03_前端/tests", "-q"],
            WORKSPACE, timeout=120,
        )
        checks.append({
            "name": "学生端轻量测试",
            "path": str(WORKSPACE / "03_前端" / "tests"),
            "status": "PASS" if tests["exit_code"] == 0 else "FAIL",
            "detail": tests,
        })

    result = {
        "schema": "studycheck.smoke_precheck.v1",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "version": version,
        "workspace": str(WORKSPACE),
        "conclusion": "PASS" if all(c["status"] == "PASS" for c in checks) else "BLOCKED",
        "checks": checks,
    }

    stamp = datetime.now().strftime("%Y%m%d")
    json_path = out_dir / f"smoke-precheck-{stamp}.json"
    md_path = out_dir / f"smoke-precheck-{stamp}.md"
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")

    lines = [
        "# SC-21 冒烟前置预检（无 GUI）",
        "",
        f"- 时间：{result['generated_at']}",
        f"- 候选版本：{version}",
        f"- 结论：**{result['conclusion']}**",
        "",
        "| 检查 | 状态 | 说明 |",
        "|---|---|---|",
    ]
    for item in checks:
        detail = item["detail"]
        if isinstance(detail, (dict, list)):
            detail = json.dumps(detail, ensure_ascii=False)
        lines.append(f"| {item['name']} | {item['status']} | {detail} |")
    lines += [
        "",
        "## 说明",
        "",
        "- 本脚本只做无 GUI 结构性预检；GUI 11 步仍需真机执行。",
        "- 原始 JSON：`" + str(json_path) + "`",
    ]
    md_path.write_text("\n".join(lines), encoding="utf-8", newline="\n")

    print(json.dumps({
        "conclusion": result["conclusion"],
        "json": str(json_path),
        "markdown": str(md_path),
    }, ensure_ascii=False))
    return 0 if result["conclusion"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
