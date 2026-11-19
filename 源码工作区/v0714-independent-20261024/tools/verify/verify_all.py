#!/usr/bin/env python
"""提交前的快速自检（2026-11-09 接管时加入）。

一次跑完三件事，目标 < 2 分钟：
1. 版本一致性（`verify_version.py`）；
2. 后端 Django 自检 + 5 组不联网测试（作业基线 / 卡片进度 / 分组 /
   作业下发真 LiveServer 联调 / v0.7.4 上线验收）；
3. 前端 3 项回归（课程册导入、显式提交材料、权威计时）；
4. 可选：真实提交链路（`--with-submit`，起一个临时 receiver，跑「跳过自查直接提交」）；
5. 播放链路 13 条（`03_前端/tests/playback_suite`：9 条业务 + 21 条播放器 JS + 1 条控件计数
   + 1 条未绑定回调语义，会真起本地播放服务，user_data 指向临时目录）；
6. 每轮都会打印「模块契约覆盖率」（`check_module_contract.py`）——**默认只统计不阻断**，
   要当门槛用就加 `--contract-min <百分比>`（例如 `--contract-min 60`）。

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
FRONTEND = WORKSPACE / "03_前端"
FRONTEND_TESTS = WORKSPACE / "04_测试与联调" / "tests"
VERIFY_VERSION = Path(__file__).with_name("verify_version.py")
VERIFY_CONTRACT = Path(__file__).with_name("check_module_contract.py")
CHECK_NO_JUNCTION = Path(__file__).with_name("check_no_junction.py")

BACKEND_MODULES = [
    "dashboard.tests_homework_baseline",
    "dashboard.tests_card_progress",
    "dashboard.tests_groups",
    # 2026-11-19：这两组过去因 `project_layout` 只在联调运行器目录里而在
    # `manage.py test` 下整模块收集失败（45 条验收从未跑过）。补齐入口后必须
    # 进门槛，否则"文件在、门禁不跑"还会重演。
    "dashboard.tests_assignment_delivery",
    "dashboard.tests_v074_server_runtime",
]
FRONTEND_FILES = [
    "test_v0714_v10_course_book.py",
    "test_v20261105_explicit_submit_material.py",
    "test_v20261109_learning_timer.py",
]


def run(
    label: str,
    args: list[str],
    cwd: Path,
    env_extra: dict[str, str] | None = None,
    timeout: int = 240,
    allow_codes: tuple[int, ...] = (0,),
) -> bool:
    """跑一条子命令。``allow_codes`` 用来放行"通过但有警告"的退出码（见 verify_version 的 2）。"""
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
    if completed.returncode not in allow_codes:
        print(f"[失败] {label}（exit {completed.returncode}, {elapsed:.1f}s）")
        err = (completed.stderr or "").strip().splitlines()[-5:]
        for line in err:
            print("   ", line)
        return False
    note = "" if completed.returncode == 0 else f"，exit {completed.returncode} 为允许的警告"
    print(f"[通过] {label}（{elapsed:.1f}s{note}）")
    return True


def contract_rate(py: str, minimum: float | None = None) -> tuple[bool, str]:
    """跑模块契约检查，只取统计行。``minimum`` 为空时永远不判失败（仅统计）。"""
    print("\n=== 模块契约覆盖率")
    args = [py, str(VERIFY_CONTRACT), "--summary"]
    if minimum is not None:
        args += ["--fail-under", str(minimum)]
    try:
        completed = subprocess.run(args, cwd=str(WORKSPACE), capture_output=True, text=True, timeout=120)
    except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
        print(f"[跳过] 模块契约覆盖率：{exc}")
        return False, ""
    summary = next((line for line in (completed.stdout or "").splitlines() if "契约完整率" in line), "")
    print("    " + (summary or "(没有读到统计行)"))
    if minimum is None:
        print("    （仅统计，不阻断；要当门槛请加 --contract-min）")
        return True, summary
    if completed.returncode != 0:
        print(f"[失败] 契约完整率低于门槛 {minimum}%")
        return False, summary
    print("[通过] 契约完整率达到门槛")
    return True, summary


def main() -> int:
    parser = argparse.ArgumentParser(description="StudyCheck 快速自检")
    parser.add_argument("--full", action="store_true", help="额外跑后端全量测试（较慢，含联网用例）")
    parser.add_argument("--with-submit", action="store_true", help="额外跑真实提交链路（起临时 receiver，约 15s）")
    parser.add_argument("--submit-md", default="", help="配合 --with-submit 指定作业 MD；留空用脚本默认值")
    parser.add_argument(
        "--contract-min",
        type=float,
        default=None,
        help="模块契约完整率的门槛（百分比）；不给则只统计不阻断",
    )
    args = parser.parse_args()

    py = sys.executable or "python"
    started = time.perf_counter()
    results: list[tuple[str, bool]] = []

    # 抬版之后、发版之前，manifest 必然还指向上一版（exit 2 = 通过但有警告），不能算失败。
    results.append(("版本一致性", run("版本一致性", [py, str(VERIFY_VERSION)], WORKSPACE, allow_codes=(0, 2))))

    django_env = {"DJANGO_SETTINGS_MODULE": "homework_web.settings"}
    results.append(
        ("后端 manage.py check", run("后端 manage.py check", [py, "manage.py", "check"], BACKEND, django_env, timeout=120))
    )
    results.append(
        (
            "后端 5 组测试",
            run("后端 5 组测试", [py, "manage.py", "test", *BACKEND_MODULES, "-v", "0"], BACKEND, django_env, timeout=240),
        )
    )
    results.append(
        (
            "前端 3 项回归",
            run("前端 3 项回归", [py, "-m", "pytest", *FRONTEND_FILES, "-q"], FRONTEND_TESTS, timeout=240),
        )
    )
    # 播放链路：11-17 批次那套用例原本只随 zip 交付、没进库，11-19 收编到这里单独跑一轮；
    # 20:40 补 1 条「未绑定补时回调必须 404 而非 500」。
    # 它会真起本地播放 HTTP 服务，conftest 负责把 user_data 指到临时目录（不碰真人数据）。
    results.append(
        (
            "播放链路 13 条",
            run("播放链路 13 条", [py, "-m", "pytest", "tests/playback_suite", "-q"], FRONTEND, timeout=300),
        )
    )

    # ADR-006 守门：仓库内部不允许出现 junction/symlink（2s 内跑完）
    results.append(("仓库内无 junction", run("仓库内无 junction", [py, str(CHECK_NO_JUNCTION)], WORKSPACE)))

    contract_ok, contract_summary = contract_rate(py, args.contract_min)
    if args.contract_min is not None:
        results.append((f"模块契约覆盖率≥{args.contract_min:g}%", contract_ok))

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
