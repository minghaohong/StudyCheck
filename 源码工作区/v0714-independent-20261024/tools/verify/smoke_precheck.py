#!/usr/bin/env python
"""SC-21 冒烟前置预检（无 GUI）。

本脚本只做“能不能开始冒烟”的结构性检查，不冒充 GUI 冒烟结果：
1. 检查冒烟清单、发版门禁清单、候选包前置文件是否可读；
2. 检查清单 11 步完整、每步字段完整；
3. 检查版本一致（候选版本 / 03_前端/VERSION / update_manifest.json）；
4. 检查核心入口文件语法可编译；
5. 检查客户端必需依赖可导入、pytest 命令可用；
6. 探活桌面 UI 本地端口（127.0.0.1:8765，只探不启动）；
7. 可选 `--with-tests` 跑学生端轻量测试（默认不跑，避免预检变全量 CI）；
8. 输出 JSON + Markdown 证据（含命令、退出码、耗时），退出码 0/1。

用法：
    py -3.14 tools/verify/smoke_precheck.py --version 0.13.0
    py -3.14 tools/verify/smoke_precheck.py --version 0.13.0 --out docs/evidence/SC-21

硬纪律：不启动安装器、不启动客户端、不删用户数据、不改业务配置。
"""
from __future__ import annotations

import argparse
import http.client
import json
import py_compile
import socket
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
VERSION_FILE = WORKSPACE / "03_前端" / "VERSION"
MANIFEST = WORKSPACE / "03_前端" / "update_manifest.json"

DESKTOP_UI_PORT = 8765

STEPS = (
    "S01 安装", "S02 首启引导", "S03 导入 MD", "S04 在线播放",
    "S05 下载播放", "S06 作答", "S07 自查", "S08 提交",
    "S09 回执", "S10 检查更新", "S11 一键反馈",
)

# 每步必须齐的字段（任务文件要求）
STEP_FIELDS = ("目的", "前置条件", "操作", "期望", "证据", "失败", "判定")

CORE_FILES = (
    WORKSPACE / "03_前端" / "web_desktop_app.py",
    WORKSPACE / "03_前端" / "desktop_app.py",
    WORKSPACE / "03_前端" / "app_logging.py",
    WORKSPACE / "03_前端" / "services" / "telemetry_sink.py",
    WORKSPACE / "03_前端" / "web_ui_probe" / "app.js",
    WORKSPACE / "03_前端" / "web_ui_probe" / "core" / "support.js",
)

# 03_前端/requirements.txt 里的客户端必需依赖
REQUIRED_DEPS = ("requests", "imageio_ffmpeg")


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


def checklist_fields(text: str) -> tuple[bool, dict[str, list[str]]]:
    """每步是否齐 7 个字段。按 '## N. Sxx ' 切段粗查。"""
    missing: dict[str, list[str]] = {}
    for step in STEPS:
        idx = text.find(step)
        if idx < 0:
            missing[step] = list(STEP_FIELDS)
            continue
        # 截到下一个 '## ' 标题为止
        end = text.find("\n## ", idx + 1)
        chunk = text[idx:end if end > 0 else len(text)]
        absent = [f for f in STEP_FIELDS if f not in chunk]
        if absent:
            missing[step] = absent
    return not missing, missing


def version_check(candidate: str) -> dict[str, object]:
    version_file = VERSION_FILE.read_text(encoding="utf-8-sig").strip() if VERSION_FILE.exists() else ""
    manifest_version = ""
    if MANIFEST.exists():
        try:
            manifest_version = str(json.loads(MANIFEST.read_text(encoding="utf-8-sig")).get("version", "")).strip()
        except Exception as exc:  # noqa: BLE001 - 只记录，不中断预检
            manifest_version = f"<解析失败: {exc}>"
    detail = (
        f"candidate={candidate or '<空>'}; "
        f"03_前端/VERSION={version_file or '<缺失>'}; "
        f"update_manifest.json version={manifest_version or '<缺失>'}"
    )
    ok = bool(candidate) and candidate == version_file == manifest_version
    return {
        "name": "版本一致（候选版本 / VERSION / update_manifest.json）",
        "path": str(VERSION_FILE),
        "status": "PASS" if ok else "BLOCKED",
        "detail": detail + ("；三处一致" if ok else "；三处不一致——发版前需先打版本戳"),
    }


def port_probe(port: int, timeout: float = 2.0) -> dict[str, object]:
    """只探活，不启动。先用 netstat 确认有无监听（只读），再做 TCP 直连：
    - 无监听 = 端口空闲，PASS（TCP 直连超时只记为观测，不改结论）；
    - 有监听且 /api/health 200 = 客户端在跑，PASS；
    - 有监听但 health 不通 = 疑似被其他进程占用，BLOCKED。"""
    name = f"桌面 UI 端口探活 127.0.0.1:{port}"
    path = f"127.0.0.1:{port}"
    listening = False
    try:
        cp = subprocess.run(
            ["netstat", "-ano"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=10,
        )
        listening = any(
            f":{port}" in line and "LISTENING" in line.upper()
            for line in (cp.stdout or "").splitlines()
        )
    except Exception:
        listening = False
    if not listening:
        tcp_note = ""
        try:
            sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
            sock.close()
            tcp_note = "；TCP 直连意外接通（netstat 未见监听，疑似瞬时占用）"
        except ConnectionRefusedError:
            tcp_note = "；TCP 直连被拒"
        except TimeoutError:
            tcp_note = "；TCP 直连超时（本机回环疑似被拦截，仅作观测）"
        except OSError as exc:
            tcp_note = f"；TCP 直连异常 {type(exc).__name__}"
        return {
            "name": name,
            "path": path,
            "status": "PASS",
            "detail": f"FREE（netstat 无监听，端口空闲，客户端未运行——属预期，未启动程序{tcp_note}）",
        }
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        conn.request("GET", "/api/health")
        resp = conn.getresponse()
        resp.read()
        conn.close()
        ok = resp.status == 200
        return {
            "name": name,
            "path": path,
            "status": "PASS" if ok else "BLOCKED",
            "detail": f"LISTENING，/api/health HTTP {resp.status}" + ("（客户端在跑）" if ok else "（端口被占用但 health 不通）"),
        }
    except Exception as exc:  # noqa: BLE001 - 只记录，不中断预检
        return {
            "name": name,
            "path": path,
            "status": "BLOCKED",
            "detail": f"LISTENING，但 /api/health 不通: {type(exc).__name__}: {exc}",
        }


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
    started_at = datetime.now()
    started_perf = time.perf_counter()
    parser = argparse.ArgumentParser(description="SC-21 冒烟前置预检（无 GUI）")
    parser.add_argument("--version", default="", help="候选版本；留空读取 03_前端/VERSION")
    parser.add_argument("--out", default=str(OUT_DEFAULT), help="证据输出目录")
    parser.add_argument("--with-tests", action="store_true", help="附加学生端 pytest 轻量复跑")
    args = parser.parse_args()

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    version = args.version.strip()
    if not version:
        version = VERSION_FILE.read_text(encoding="utf-8-sig").strip() if VERSION_FILE.exists() else ""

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

    fields_ok, fields_missing = checklist_fields(checklist_text)
    checks.append({
        "name": "冒烟清单每步字段完整（目的/前置条件/操作/期望/证据/失败看/判定）",
        "path": str(CHECKLIST),
        "status": "PASS" if fields_ok else "BLOCKED",
        "detail": "missing=" + json.dumps(fields_missing, ensure_ascii=False),
    })

    gate_text = GATE.read_text(encoding="utf-8-sig", errors="replace") if GATE.exists() else ""
    gate_ok = "8 条发版门禁" in gate_text and "P0 快速否决项" in gate_text
    checks.append({
        "name": "发版门禁 P0 清单结构",
        "path": str(GATE),
        "status": "PASS" if gate_ok else "BLOCKED",
        "detail": "需要包含 8 条发版门禁与 P0 快速否决项",
    })

    checks.append(version_check(version))
    checks.append(port_probe(DESKTOP_UI_PORT))

    dep_import = ", ".join(REQUIRED_DEPS)
    dep = run(
        [sys.executable, "-c", f"import {dep_import}; print('deps-ok')"],
        WORKSPACE, timeout=60,
    )
    checks.append({
        "name": "客户端必需依赖可导入（requests / imageio_ffmpeg）",
        "path": str(WORKSPACE / "03_前端" / "requirements.txt"),
        "status": "PASS" if dep["exit_code"] == 0 else "FAIL",
        "detail": dep,
    })

    pytest_ver = run([sys.executable, "-m", "pytest", "--version"], WORKSPACE, timeout=30)
    checks.append({
        "name": "测试命令可用（pytest --version）",
        "path": str(WORKSPACE / "03_前端" / "tests"),
        "status": "PASS" if pytest_ver["exit_code"] == 0 else "BLOCKED",
        "detail": pytest_ver,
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

    conclusion = "PASS" if all(c["status"] == "PASS" for c in checks) else "BLOCKED"
    exit_code = 0 if conclusion == "PASS" else 1
    duration_s = round(time.perf_counter() - started_perf, 3)
    command = " ".join([sys.executable] + sys.argv)

    result = {
        "schema": "studycheck.smoke_precheck.v1",
        "generated_at": started_at.isoformat(timespec="seconds"),
        "command": command,
        "exit_code": exit_code,
        "duration_s": duration_s,
        "version": version,
        "workspace": str(WORKSPACE),
        "conclusion": conclusion,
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
        "## 运行记录",
        "",
        f"- 命令：`{command}`",
        f"- 退出码：{exit_code}",
        f"- 耗时：{duration_s} s",
        "",
        "## 检查结果",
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
        "## 原始输出",
        "",
        "```json",
        json.dumps({
            "conclusion": result["conclusion"],
            "exit_code": exit_code,
            "duration_s": duration_s,
            "json": str(json_path),
            "markdown": str(md_path),
        }, ensure_ascii=False),
        "```",
        "",
        "## 说明",
        "",
        "- 本脚本只做无 GUI 结构性预检；GUI 11 步仍需真机执行，GUI 真跑结论仍为 BLOCKED（本次未执行）。",
        "- 原始 JSON：`" + str(json_path) + "`",
    ]
    md_path.write_text("\n".join(lines), encoding="utf-8", newline="\n")

    print(json.dumps({
        "conclusion": result["conclusion"],
        "exit_code": exit_code,
        "duration_s": duration_s,
        "json": str(json_path),
        "markdown": str(md_path),
    }, ensure_ascii=False))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
