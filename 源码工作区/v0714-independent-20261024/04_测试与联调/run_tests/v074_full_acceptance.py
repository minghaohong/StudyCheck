# -*- coding: utf-8 -*-
"""v0.7.4 一键全量验收：前端、后端、联动、真实运行，一条命令跑完。

分四层，缺一层都不算"可交付"：

1. **后端**（Django）：`manage.py test`
2. **前端**（客户端 Python + JS）：`pytest tests` + `node --test tests/frontend`
3. **联动**（真实 HTTP + 真进程）：run_tests 下的 *_it.py 联调脚本
4. **真实运行**：起真 Django 进程走 HTTP（`v074_server_it.py`）+
   客户端 `--self-check` 真跑（在 pytest 里）

用法：
    python run_tests/v074_full_acceptance.py            # 全跑
    python run_tests/v074_full_acceptance.py --skip-it  # 只跑单元与前端

退出码 0 表示全绿；非 0 表示有失败，并打印失败的分层。
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path


# Windows 的默认控制台经常是 GBK，无法输出验收汇总里的勾叉符号。
# 强制以 UTF-8 输出并在不支持 reconfigure 的宿主中安全降级，避免所有
# 测试已跑完却在最后打印汇总时崩溃、丢失真实结果。
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

ROOT = Path(__file__).resolve().parents[1]


def _web_root() -> Path:
    candidates = (
        ROOT / "source" / "cloud_services" / "homework_web",
        ROOT.parent / "02_后端" / "homework_web",
    )
    for candidate in candidates:
        if (candidate / "manage.py").is_file():
            return candidate
    raise FileNotFoundError(f"找不到后端源码目录；已检查：{', '.join(map(str, candidates))}")


WEB_ROOT = _web_root()

DEFAULT_PY = r"C:\Users\hong2\.workbuddy\binaries\python\envs\default\Scripts\python.exe"
PYTEST_PY = r"C:\Users\hong2\.workbuddy\binaries\python\envs\py314-test\Scripts\python.exe"
NODE = r"C:\Users\hong2\.workbuddy\binaries\node\versions\22.22.2-6\node.exe"

# （脚本, 用哪个解释器）。v074_server_it 要真起 Django 进程，必须用装了
# Django 的 default 环境；其余联调跑本地服务与 receiver，用 py314-test。
IT_SCRIPTS = (
    ("v060_it.py", "PYTEST_PY"),
    ("v060_local_it.py", "PYTEST_PY"),
    ("v070_receiver_it.py", "PYTEST_PY"),
    ("v071_it.py", "PYTEST_PY"),
    ("v072_mastered_it.py", "PYTEST_PY"),
    ("v072_redo_it.py", "PYTEST_PY"),
    ("v072_multiday_it.py", "PYTEST_PY"),
    ("v074_server_it.py", "DEFAULT_PY"),
)

PASSED_PATTERNS = (
    r"(\d+)\s*项通过",
    r"通过\s*(\d+)\s*项",
    r"(\d+)\s*/\s*\d+\s*通过",
    r"(\d+)\s+passed",
)
FAILED_PATTERNS = (
    r"(\d+)\s*项失败",
    r"失败\s*(\d+)\s*项",
    r"\d+\s*/\s*(\d+)\s*通过",  # 分母是总数，仅在有失败时才有意义，见下方校正
    r"(\d+)\s+failed",
)


class Stage:
    def __init__(self, name: str) -> None:
        self.name = name
        self.passed = 0
        self.failed = 0
        self.detail = ""
        self.ok = False
        self.seconds = 0.0


def _run(command: list[str], cwd: Path, timeout: int = 900) -> tuple[int, str]:
    try:
        completed = subprocess.run(
            command,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
    except subprocess.TimeoutExpired:
        return 124, f"超时（>{timeout}s）"
    return completed.returncode, (completed.stdout or "") + (completed.stderr or "")


def _digits(text: str, *patterns: str) -> int:
    """在各脚本五花八门的结尾格式里取数：取所有匹配中的最大值，避免误报少。"""
    import re

    best = 0
    for pattern in patterns:
        for match in re.finditer(pattern, text):
            best = max(best, int(match.group(1)))
    return best


def stage_backend() -> Stage:
    stage = Stage("后端 Django")
    started = time.time()
    code, output = _run(
        [DEFAULT_PY, "manage.py", "test", "--parallel", "1"],
        WEB_ROOT,
        timeout=1200,
    )
    stage.seconds = time.time() - started
    total = _digits(output, r"Ran (\d+) tests?")
    stage.passed = total if code == 0 else 0
    stage.failed = 0 if code == 0 else total
    stage.ok = code == 0
    stage.detail = f"{total} 项" if total else output.strip().splitlines()[-1][:120]
    return stage


def stage_client_python() -> Stage:
    stage = Stage("前端 Python（客户端）")
    started = time.time()
    code, output = _run([PYTEST_PY, "-m", "pytest", "tests", "-q"], ROOT, timeout=900)
    stage.seconds = time.time() - started
    stage.passed = _digits(output, r"(\d+) passed")
    stage.failed = _digits(output, r"(\d+) failed")
    stage.ok = code == 0
    stage.detail = output.strip().splitlines()[-1][:120] if output else "无输出"
    return stage


def stage_client_js() -> Stage:
    stage = Stage("前端 JS（模块）")
    started = time.time()
    code, output = _run([NODE, "--test", "tests/frontend/*.test.js"], ROOT, timeout=300)
    stage.seconds = time.time() - started
    stage.passed = _digits(output, r"# pass (\d+)")
    stage.failed = _digits(output, r"# fail (\d+)")
    stage.ok = code == 0 and stage.failed == 0
    stage.detail = f"pass {stage.passed} / fail {stage.failed}"
    return stage


def stage_integration(skip: bool) -> Stage:
    stage = Stage("联动（真实 HTTP + 真进程）")
    if skip:
        stage.ok = True
        stage.detail = "已跳过"
        return stage
    started = time.time()
    for script, env_key in IT_SCRIPTS:
        interpreter = DEFAULT_PY if env_key == "DEFAULT_PY" else PYTEST_PY
        code, output = _run([interpreter, f"run_tests/{script}"], ROOT, timeout=600)
        passed = _digits(output, *PASSED_PATTERNS)
        failed = _digits(output, r"(\d+)\s*项失败", r"失败\s*(\d+)\s*项", r"(\d+)\s+failed")
        if code == 0:
            stage.passed += passed or 1
            stage.detail += f"{script.replace('_it.py', '')}:{passed or 'ok'} "
        else:
            stage.failed += max(failed, 1)
            stage.detail += f"{script}:FAIL "
            tail = [line for line in output.strip().splitlines() if line.strip()][-1:]
            if tail:
                stage.detail += f"({tail[0][:40]}) "
    stage.seconds = time.time() - started
    stage.ok = stage.failed == 0
    return stage


def main() -> int:
    skip_it = "--skip-it" in sys.argv
    only_it = "--only-it" in sys.argv
    if only_it:
        stages = [stage_integration(False)]
    else:
        stages = [
            stage_backend(),
            stage_client_python(),
            stage_client_js(),
            stage_integration(skip_it),
        ]

    print()
    print("=" * 72)
    print("v0.7.5 全量验收汇总")
    print("=" * 72)
    total_passed = total_failed = 0
    for stage in stages:
        total_passed += stage.passed
        total_failed += stage.failed
        flag = "✅" if stage.ok else "❌"
        print(f"{flag} {stage.name:<22} 通过 {stage.passed:<5} 失败 {stage.failed:<4} {stage.seconds:6.1f}s  {stage.detail[:60]}")
    print("-" * 72)
    print(f"合计：通过 {total_passed} 项，失败 {total_failed} 项")
    print()
    print("全部通过 ✅" if total_failed == 0 else "存在失败项 ❌（见上表）")
    return 0 if total_failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
