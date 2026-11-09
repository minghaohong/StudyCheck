#!/usr/bin/env python
"""提交前的快速自检（2026-11-09 接管时加入）。

一次跑完三件事，目标 < 2 分钟：
1. 版本一致性（`verify_version.py`）；
2. 后端 Django 自检 + 3 组不联网测试（作业基线 / 卡片进度 / 分组）；
3. 前端 3 项回归（课程册导入、显式提交材料、权威计时）；
4. 可选：真实提交链路（`--with-submit`，起一个临时 receiver，跑「跳过自查直接提交」）。

全量 `manage.py test dashboard` 超过 5 分钟且含联网用例，**不作为提交门槛**；
需要跑全量时用 `--full`（会明确提示耗时）。

用法：
    py -3.14 tools/verify/verify_all.py
    py -3.14 tools/verify/verify_all.py --full
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
BACKEND = WORKSPACE / "02_后端" / "homework_web"
FRONTEND_TESTS = WORKSPACE / "04_测试与联调" / "tests"
VERIFY_VERSION = Path(__file__).with_name("verify_version.py")

BACKEND_MODULES = [
    "dashboard.tests_homework_baseline",
    "dashboard.tests_card_progress",
    "dashboard.tests_groups",
]
FRONTEND_FILES = [
    "test_v0714_v10_course_book.py",
    "test_v20261105_explicit_submit_material.py",
    "test_v20261109_learning_timer.py",
]


def run(label: str, args: list[str], cwd: Path, env_extra: dict[str, str] | None = None, timeout: int = 240) -> bool:
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    started = time.perf_counter()
    print(f"\n=== {label}")
    try:
        completed = subprocess.run(args, cwd=str(cwd), env=env, timeout=timeout, capture_output=True, text=True)
    except subprocess.TimeoutExpired:
        print(f"[超时] {label} 超过 {timeout}s")
        return False
    except FileNotFoundError as exc:
        print(f"[跳过] {label}: {exc}")
        return False
    elapsed = time.perf_counter() - started
    tail = (completed.stdout or "").strip().splitlines()[-3:]
    for line in tail:
        print("   ", line)
    if completed.returncode != 0:
        print(f"[失败] {label}（exit {completed.returncode}, {elapsed:.1f}s）")
        err = (completed.stderr or "").strip().splitlines()[-5:]
        for line in err:
            print("   ", line)
        return False
    print(f"[通过] {label}（{elapsed:.1f}s）")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="StudyCheck 快速自检")
    parser.add_argument("--full", action="store_true", help="额外跑后端全量测试（较慢，含联网用例）")
    parser.add_argument("--with-submit", action="store_true", help="额外跑真实提交链路（起临时 receiver，约 15s）")
    parser.add_argument("--submit-md", default="", help="配合 --with-submit 指定作业 MD；留空用脚本默认值")
    args = parser.parse_args()

    py = sys.executable or "python"
    started = time.perf_counter()
    results: list[tuple[str, bool]] = []

    results.append(("版本一致性", run("版本一致性", [py, str(VERIFY_VERSION)], WORKSPACE)))

    django_env = {"DJANGO_SETTINGS_MODULE": "homework_web.settings"}
    results.append(
        ("后端 manage.py check", run("后端 manage.py check", [py, "manage.py", "check"], BACKEND, django_env, timeout=120))
    )
    results.append(
        (
            "后端 3 组测试",
            run("后端 3 组测试", [py, "manage.py", "test", *BACKEND_MODULES, "-v", "0"], BACKEND, django_env, timeout=240),
        )
    )
    results.append(
        (
            "前端 3 项回归",
            run("前端 3 项回归", [py, "-m", "pytest", *FRONTEND_FILES, "-q"], FRONTEND_TESTS, timeout=240),
        )
    )
    if args.with_submit:
        submit_script = Path(__file__).with_name("e2e_submit_no_codex.py")
        submit_args = [py, str(submit_script), "--cards", "1"]
        if args.submit_md:
            submit_args += ["--md", args.submit_md]
        results.append(("提交链路（真实 receiver）", run("提交链路（真实 receiver）", submit_args, WORKSPACE, timeout=300)))
    if args.full:
        print("\n[提示] --full 会跑后端全量测试，可能超过 5 分钟并访问网络")
        results.append(
            (
                "后端全量测试",
                run("后端全量测试", [py, "manage.py", "test", "dashboard", "-v", "0"], BACKEND, django_env, timeout=900),
            )
        )

    elapsed = time.perf_counter() - started
    print("\n==== 汇总 ====")
    for label, ok in results:
        print(f"{'通过' if ok else '失败'}  {label}")
    failed = [label for label, ok in results if not ok]
    print(f"用时 {elapsed:.1f}s")
    if failed:
        print("未通过：" + "、".join(failed))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
