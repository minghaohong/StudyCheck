#!/usr/bin/env python
"""SC-22 干净机矩阵：候选包预检 + 矩阵模板生成 + 真机结果汇总。

口径来源（只认这三处，冲突时以任务书为准）：
1. 任务书：`文件库/板块交付/20261125_任务书/03_冯思语_任务书_v2_20261125.md`
   F6（SC-22）：6 个虚拟机快照 M1–M6，每个候选版本出一份《矩阵报告》：
   6 行 x 冒烟 11 步，结论为通过/不通过/阻塞，附反馈编号；
   任何 P0 不通过即否决发版。
   F5（SC-21）：11 步为 安装 → 首启引导 → 导入 MD → 在线播放 →
   下载播放 → 作答 → 自查 → 提交 → 回执 → 检查更新 → 一键反馈。
2. 核查表：`plans/SC-22-verify.md`（4 条验收，源头同上）。
3. 版本/清单约定：与 `tools/release/make_manifest.py` 一致——
   `03_前端/VERSION` 是唯一版本权威；包内版本标记是便携包里的
   `system/version.json`；安装包 `StudyCheckSetup-v<ver>.exe`、
   便携包 `StudyCheck-v<ver>-portable.zip`，在 `<root>/release*/` 下找；
   清单是 `03_前端/update_manifest.json`。

注意：任务简报里写的“Hyper-V 4 + 实机 2”与任务书原文不一致。
任务书 F6 写的是“6 个虚拟机快照”，本工具与计划文档一律按任务书
（M1–M6 六快照）执行，差异已写进计划文档 §0。

状态词只用这四个，不许自造：PASS / FAIL / BLOCKED / NOT RUN。
本工具从不编造结果：没跑过的格子就是 NOT RUN，缺东西就是 BLOCKED。

用法（在 v0714 工程根目录下跑，Python 3.10+）：
    py -3 tools/verify/clean_machine_matrix.py --help
    py -3 tools/verify/clean_machine_matrix.py --precheck --version 0.13.0
    py -3 tools/verify/clean_machine_matrix.py --plan --version 0.13.0
    py -3 tools/verify/clean_machine_matrix.py --record <矩阵结果.json>

退出码：0 全部通过/模板已生成/汇总结论为 GO；
        1 有 FAIL 或 BLOCKED，或汇总结论不是 GO；
        2 用法错误/输入文件非法。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
DEV_VERSION_RE = re.compile(r"^(\d+\.\d+\.\d+)-dev\.(\d+)$")
APP_VERSION_RE = re.compile(r"""APP_VERSION\s*=\s*["']([^"']+)["']""")
VERSION_MARKER = "system/version.json"
STATUSES = ("PASS", "FAIL", "BLOCKED", "NOT RUN")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FRONTEND = PROJECT_ROOT / "03_前端"
VERSION_FILE = FRONTEND / "VERSION"
BUILD_VERSION_FILE = FRONTEND / "storage" / "_build_version.py"
MANIFEST_FILE = FRONTEND / "update_manifest.json"
# 启动前置文件不在 v0714 工程里，在仓库根（D:\Dev\StudyCheck）：
# scripts/bootstrap.ps1、requirements-lock.txt、docs/smoke_checklist.md、
# docs/release_gate.md。往上找带 scripts/bootstrap.ps1 的祖先目录。
REPO_ROOT = PROJECT_ROOT
BOOTSTRAP_FILE = REPO_ROOT / "scripts" / "bootstrap.ps1"
LOCK_FILE = REPO_ROOT / "requirements-lock.txt"
SMOKE_CHECKLIST = REPO_ROOT / "docs" / "smoke_checklist.md"
RELEASE_GATE = REPO_ROOT / "docs" / "release_gate.md"


def find_repo_root(start: Path) -> Path:
    """从 v0714 工程根往上找仓库根：带 scripts/bootstrap.ps1 的祖先目录。"""
    node = start
    for _ in range(4):
        if (node / "scripts" / "bootstrap.ps1").is_file():
            return node
        if node.parent == node:
            break
        node = node.parent
    return start

# 11 步冒烟（任务书 F5 原文顺序；每步的“操作/期望现象/出错时看什么日志”
# 以 SC-21 的 docs/smoke_checklist.md 为准，该文件尚未合入真源）。
STEPS: list[dict] = [
    {"id": "S01", "name": "安装"},
    {"id": "S02", "name": "首启引导"},
    {"id": "S03", "name": "导入 MD"},
    {"id": "S04", "name": "在线播放"},
    {"id": "S05", "name": "下载播放"},
    {"id": "S06", "name": "作答"},
    {"id": "S07", "name": "自查"},
    {"id": "S08", "name": "提交"},
    {"id": "S09", "name": "回执"},
    {"id": "S10", "name": "检查更新"},
    {"id": "S11", "name": "一键反馈"},
]

# 6 台机器（任务书 F6 原文）。注意：这里的 M1–M6 是矩阵机器号，不要和
# 洪铭浩的任务卡 M1–M9 混淆；F6 提到的依赖“洪铭浩的 M2”是任务卡 M2
# （补清单便携包地址），不是这台 M2 机器。
MACHINES: list[dict] = [
    {
        "id": "M1",
        "name": "Win11 管理员英文名",
        "os": "Windows 11",
        "account": "本地管理员，英文用户名",
        "install_method": "安装包 StudyCheckSetup-v<ver>.exe，管理员运行",
        "data_dir": "程序目录下 user_data/（日志 user_data/logs/、回执 user_data/reports/）；执行时核对实际落点",
        "network": "直连",
        "focus": "基线全流程；管理员权限下安装、启动、更新均正常",
    },
    {
        "id": "M2",
        "name": "Win11 非管理员中文名",
        "os": "Windows 11",
        "account": "标准用户（非管理员），中文用户名",
        "install_method": "安装包 exe，标准用户运行；或便携包解压即用",
        "data_dir": "程序目录下 user_data/；执行时核对实际落点",
        "network": "直连",
        "focus": "中文路径下安装/数据落点/权限不足时的提示是否对症",
    },
    {
        "id": "M3",
        "name": "Win10 无 WebView2",
        "os": "Windows 10（未装 WebView2 Runtime）",
        "account": "本地管理员",
        "install_method": "安装包 exe；首启时按提示处理 WebView2 缺失",
        "data_dir": "程序目录下 user_data/；执行时核对实际落点",
        "network": "直连",
        "focus": "无 WebView2 时首启提示是否明确、能否引导安装或降级",
    },
    {
        "id": "M4",
        "name": "Defender＋国产杀软",
        "os": "Windows 11（Defender 开启＋一款国产杀软）",
        "account": "本地管理员",
        "install_method": "安装包 exe；杀软拦截时按提示加白后重试",
        "data_dir": "程序目录下 user_data/；执行时核对实际落点",
        "network": "直连",
        "focus": "安装包/启动是否被误报拦截；加白后能否正常跑全流程",
    },
    {
        "id": "M5",
        "name": "代理＋限速 1Mbps",
        "os": "Windows 11",
        "account": "本地管理员",
        "install_method": "便携包解压即用（或安装包，二选一并注明）",
        "data_dir": "程序目录下 user_data/；执行时核对实际落点",
        "network": "系统代理开启，下行限速 1Mbps",
        "focus": "S10 检查更新在代理下能否拉到清单、超时重试表现；S05 下载播放在限速下能否完成",
    },
    {
        "id": "M6",
        "name": "4GB 内存从上一正式版升级",
        "os": "Windows 11，内存 4GB",
        "account": "本地管理员",
        "install_method": "先装上一正式版（当前为 0.12.1），再用候选包热更新/覆盖升级",
        "data_dir": "沿用上一正式版的 user_data/；升级前后核对学习进度与作答",
        "network": "直连",
        "focus": "升级后数据保留（进度/作答与升级前一致）；低内存下启动与播放是否可用；失败回退是否生效",
    },
]

# 单台预算：smoke_checklist.md:27 预算合计 570 秒；验收要求单次 ≤15 分钟。
BUDGET_SECONDS_PER_MACHINE = 570
LIMIT_SECONDS_PER_MACHINE = 900


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_version() -> str:
    if not VERSION_FILE.is_file():
        raise FileNotFoundError(f"找不到 VERSION 文件：{VERSION_FILE}")
    return VERSION_FILE.read_text(encoding="utf-8-sig").strip()


def read_build_version() -> str:
    if not BUILD_VERSION_FILE.is_file():
        raise FileNotFoundError(f"找不到 _build_version.py：{BUILD_VERSION_FILE}")
    match = APP_VERSION_RE.search(BUILD_VERSION_FILE.read_text(encoding="utf-8-sig"))
    if not match:
        raise ValueError(f"storage/_build_version.py 里没有 APP_VERSION：{BUILD_VERSION_FILE}")
    return match.group(1).strip()


def sha256_of(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest(), path.stat().st_size


def find_release_artifact(filename: str) -> Path | None:
    """在 <root>/release*/ 下找构建产物（与 make_manifest.py 同一约定）。"""
    candidates: list[Path] = []
    for release_dir in sorted(PROJECT_ROOT.glob("release*")):
        if not release_dir.is_dir():
            continue
        target = release_dir / filename
        if target.is_file():
            candidates.append(target)
    if not candidates:
        return None
    return sorted(candidates)[0]


def read_package_version(zip_path: Path) -> str:
    if not zip_path.is_file():
        raise FileNotFoundError(f"找不到便携包：{zip_path}")
    try:
        with zipfile.ZipFile(zip_path) as archive:
            try:
                raw = archive.read(VERSION_MARKER)
            except KeyError:
                raise ValueError(f"便携包里没有版本标记 {VERSION_MARKER}：{zip_path}")
            bad = archive.testzip()
            if bad is not None:
                raise ValueError(f"便携包内文件损坏：{bad}")
    except zipfile.BadZipFile as exc:
        raise ValueError(f"便携包不是合法 zip：{zip_path}（{exc}）")
    try:
        payload = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"包内版本标记 {VERSION_MARKER} 不是合法 JSON：{exc}")
    version = str(payload.get("version") or "").strip()
    if not version:
        raise ValueError(f"包内版本标记 {VERSION_MARKER} 里没有 version 字段")
    return version


def read_manifest(manifest_file: Path) -> dict:
    if not manifest_file.is_file():
        raise FileNotFoundError(f"找不到清单：{manifest_file}")
    try:
        payload = json.loads(manifest_file.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"清单不是合法 JSON：{manifest_file}（{exc}）")
    if not isinstance(payload, dict):
        raise ValueError(f"清单不是 JSON 对象：{manifest_file}")
    return payload


def check_prereqs() -> list[dict]:
    """启动前置文件存在性。缺失 = BLOCKED，不编造。"""
    items = [
        ("bootstrap.ps1", BOOTSTRAP_FILE, "干净机装环境用，一条命令建虚拟环境+装依赖"),
        ("requirements-lock.txt", LOCK_FILE, "依赖锁文件，版本与 CI 一致"),
        ("docs/smoke_checklist.md", SMOKE_CHECKLIST,
         "SC-21 的 11 步冒烟清单（操作/期望现象/出错时看什么日志）；尚未合入真源，执行前须先合入"),
        ("docs/release_gate.md", RELEASE_GATE,
         "SC-21 的发版门禁清单（P0 清单出处）；尚未合入真源，执行前须先合入"),
    ]
    results = []
    for name, path, note in items:
        results.append({
            "name": name,
            "path": str(path),
            "exists": path.is_file(),
            "status": "PASS" if path.is_file() else "BLOCKED",
            "note": note if path.is_file() else f"缺失：{note}",
        })
    return results


def precheck(version: str, installer_arg: str, portable_arg: str,
             manifest_arg: str, channel: str) -> tuple[dict, int]:
    """候选包预检。返回 (报告, 退出码)。"""
    checks: list[dict] = []

    def add(name: str, status: str, detail: str) -> None:
        checks.append({"name": name, "status": status, "detail": detail})
        print(f"[{status}] {name}：{detail}")

    print(f"候选版本           = {version}")
    print(f"通道               = {channel}")
    if not VERSION_RE.match(version) and not DEV_VERSION_RE.match(version):
        add("候选版本格式", "FAIL", f"{version!r} 不是 X.Y.Z 或 X.Y.Z-dev.N 形式")
        return {"version": version, "checks": checks, "verdict": "FAIL"}, 1

    try:
        source_version = read_version()
    except (FileNotFoundError, OSError) as exc:
        add("源码 VERSION", "BLOCKED", str(exc))
        source_version = ""
    else:
        print(f"源码 VERSION        = {source_version}")
        if source_version != version:
            base = DEV_VERSION_RE.match(version)
            if base and base.group(1) == source_version:
                add("源码 VERSION", "PASS", f"VERSION({source_version}) 是 dev 版基线，生效版本 {version}")
            else:
                add("源码 VERSION", "BLOCKED",
                    f"VERSION 仍为 {source_version}，与候选版本 {version} 不一致：候选版尚未切版本或尚未构建")
        else:
            add("源码 VERSION", "PASS", f"VERSION 与候选版本一致：{version}")

    try:
        build_version = read_build_version()
    except (FileNotFoundError, ValueError, OSError) as exc:
        add("APP_VERSION", "BLOCKED", str(exc))
    else:
        print(f"APP_VERSION         = {build_version}")
        if build_version != version:
            add("APP_VERSION", "BLOCKED",
                f"APP_VERSION({build_version}) 与候选版本({version})不一致：构建会打出与候选标记不同的版本")
        else:
            add("APP_VERSION", "PASS", f"APP_VERSION 与候选版本一致：{version}")

    installer = Path(installer_arg) if installer_arg else find_release_artifact(
        f"StudyCheckSetup-v{version}.exe")
    if installer is None or not installer.is_file():
        add("安装包", "BLOCKED",
            f"找不到 StudyCheckSetup-v{version}.exe（--installer 指定，或放在 {PROJECT_ROOT}/release*/ 下）")
        installer_info: dict = {"path": "", "sha256": "", "size_bytes": None, "status": "BLOCKED"}
    else:
        digest, size = sha256_of(installer)
        print(f"installer          = {installer}")
        print(f"installer.sha256   = {digest}")
        print(f"installer.size     = {size}")
        add("安装包", "PASS", f"{installer.name}（{size} 字节，sha256 {digest[:16]}…）")
        installer_info = {"path": str(installer), "sha256": digest,
                          "size_bytes": size, "status": "PASS"}

    portable = Path(portable_arg) if portable_arg else find_release_artifact(
        f"StudyCheck-v{version}-portable.zip")
    if portable is None or not portable.is_file():
        add("便携包", "BLOCKED",
            f"找不到 StudyCheck-v{version}-portable.zip（--portable 指定，或放在 {PROJECT_ROOT}/release*/ 下）")
        portable_info: dict = {"path": "", "sha256": "", "size_bytes": None,
                               "status": "BLOCKED", "package_version": ""}
    else:
        digest, size = sha256_of(portable)
        print(f"portable           = {portable}")
        print(f"portable.sha256    = {digest}")
        print(f"portable.size      = {size}")
        portable_info = {"path": str(portable), "sha256": digest,
                         "size_bytes": size, "status": "PASS", "package_version": ""}
        try:
            package_version = read_package_version(portable)
        except (FileNotFoundError, ValueError, OSError) as exc:
            add("包内版本标记", "FAIL", str(exc))
            portable_info["status"] = "FAIL"
        else:
            print(f"包内版本标记       = {package_version}")
            portable_info["package_version"] = package_version
            if package_version != version:
                add("包内版本标记", "FAIL",
                    f"包内版本标记({package_version}) 与候选版本({version})不一致：便携包不是该候选版本的构建产物")
                portable_info["status"] = "FAIL"
            else:
                add("包内版本标记", "PASS", f"system/version.json 的 version 与候选版本一致：{version}")

    manifest_file = Path(manifest_arg) if manifest_arg else MANIFEST_FILE
    try:
        manifest = read_manifest(manifest_file)
    except (FileNotFoundError, ValueError, OSError) as exc:
        add("更新清单", "BLOCKED", str(exc))
        manifest_info: dict = {"path": str(manifest_file), "version": "",
                               "status": "BLOCKED"}
    else:
        manifest_version = str(manifest.get("version") or "").strip()
        print(f"manifest.version   = {manifest_version or '(空)'}")
        manifest_info = {"path": str(manifest_file), "version": manifest_version,
                         "status": "PASS"}
        if manifest_version != version:
            add("更新清单", "BLOCKED",
                f"清单仍为 {manifest_version or '(空)'}，未同步到候选版本 {version}：只在正式发布时同步清单，"
                "M3–M6 的热更新用例须等清单同步后才能跑")
            manifest_info["status"] = "BLOCKED"
        else:
            problems = []
            if installer_info["status"] == "PASS":
                if manifest.get("sha256") and manifest["sha256"] != installer_info["sha256"]:
                    problems.append("安装包 sha256 与清单不一致")
                if manifest.get("file_size_bytes") and int(manifest["file_size_bytes"]) != installer_info["size_bytes"]:
                    problems.append("安装包大小与清单不一致")
            if portable_info["status"] == "PASS":
                if manifest.get("portable_sha256") and manifest["portable_sha256"] != portable_info["sha256"]:
                    problems.append("便携包 sha256 与清单不一致")
                if manifest.get("portable_size_bytes") and int(manifest["portable_size_bytes"]) != portable_info["size_bytes"]:
                    problems.append("便携包大小与清单不一致")
            if problems:
                add("更新清单", "FAIL", "；".join(problems))
                manifest_info["status"] = "FAIL"
            else:
                add("更新清单", "PASS", f"清单 version 与候选版本一致，哈希/大小无冲突：{version}")

    for item in check_prereqs():
        add(f"前置文件 {item['name']}", item["status"], item["note"])

    failed = [c for c in checks if c["status"] == "FAIL"]
    blocked = [c for c in checks if c["status"] == "BLOCKED"]
    verdict = "PASS" if not failed and not blocked else ("FAIL" if failed else "BLOCKED")
    print(f"预检结论：{verdict}（PASS {len(checks) - len(failed) - len(blocked)} / "
          f"FAIL {len(failed)} / BLOCKED {len(blocked)}，共 {len(checks)} 项）")
    report = {
        "version": version,
        "channel": channel,
        "checks": checks,
        "installer": installer_info,
        "portable": portable_info,
        "manifest": manifest_info,
        "source_version": source_version,
        "verdict": verdict,
        "checked_at": now_iso(),
    }
    return report, 0 if verdict == "PASS" else 1


def new_matrix(version: str, channel: str, precheck_report: dict | None) -> dict:
    """生成 6 行 x 11 步矩阵模板：全部 NOT RUN，候选包信息如实填入。"""
    candidate = {
        "version": version,
        "channel": channel,
        "commit": "",
        "installer": {"expected_name": f"StudyCheckSetup-v{version}.exe"},
        "portable": {"expected_name": f"StudyCheck-v{version}-portable.zip"},
        "manifest": {"path": str(MANIFEST_FILE)},
        "status": "BLOCKED",
    }
    if precheck_report is not None:
        candidate["installer"].update({
            "path": precheck_report["installer"].get("path", ""),
            "sha256": precheck_report["installer"].get("sha256", ""),
            "size_bytes": precheck_report["installer"].get("size_bytes"),
            "status": precheck_report["installer"].get("status", "BLOCKED"),
        })
        candidate["portable"].update({
            "path": precheck_report["portable"].get("path", ""),
            "sha256": precheck_report["portable"].get("sha256", ""),
            "size_bytes": precheck_report["portable"].get("size_bytes"),
            "status": precheck_report["portable"].get("status", "BLOCKED"),
            "package_version": precheck_report["portable"].get("package_version", ""),
        })
        candidate["manifest"].update({
            "version": precheck_report["manifest"].get("version", ""),
            "status": precheck_report["manifest"].get("status", "BLOCKED"),
        })
        candidate["source_version"] = precheck_report.get("source_version", "")
        candidate["status"] = precheck_report["verdict"]
    machines = []
    for spec in MACHINES:
        machines.append({
            "id": spec["id"],
            "name": spec["name"],
            "os": spec["os"],
            "account": spec["account"],
            "install_method": spec["install_method"],
            "data_dir": spec["data_dir"],
            "network": spec["network"],
            "focus": spec["focus"],
            "snapshot_id": "",
            "operator": "",
            "started_at": "",
            "finished_at": "",
            "elapsed_seconds": None,
            "budget_seconds": BUDGET_SECONDS_PER_MACHINE,
            "steps": [
                {"id": step["id"], "name": step["name"], "status": "NOT RUN",
                 "p0": False, "feedback_id": "", "evidence": "", "note": ""}
                for step in STEPS
            ],
        })
    matrix = {
        "schema_version": 1,
        "tool": "tools/verify/clean_machine_matrix.py",
        "candidate": candidate,
        "generated_at": now_iso(),
        "generated_by": f"clean_machine_matrix.py --plan --version {version}",
        "sources": {
            "task_book": "文件库/板块交付/20261125_任务书/03_冯思语_任务书_v2_20261125.md（F6 SC-22、F5 SC-21）",
            "verify_table": "plans/SC-22-verify.md",
            "machine_spec_note": "任务书 F6 原文为 6 个虚拟机快照 M1–M6；任务简报所写 Hyper-V 4 + 实机 2 与任务书不一致，以任务书为准",
        },
        "machines": machines,
        "summary": summarize(machines),
        "p0_open": [],
        "verdict": "BLOCKED",
        "signatures": {
            "executor": "",
            "independent_reviewer": "",
            "quality": "",
            "release": "",
        },
        "signature_rules": [
            "独立复跑人不得与首执人相同",
            "质量签字与发版签字不得为同一人",
            "P0 清单以 SC-21 docs/release_gate.md 为准；该文件未合入真源前，P0 项逐格待确认，任何 FAIL 均按否决发版处理（从严）",
        ],
    }
    matrix["summary"] = summarize(machines)
    return matrix


def summarize(machines: list[dict]) -> dict:
    total = passed = failed = blocked = not_run = 0
    for machine in machines:
        for step in machine["steps"]:
            total += 1
            if step["status"] == "PASS":
                passed += 1
            elif step["status"] == "FAIL":
                failed += 1
            elif step["status"] == "BLOCKED":
                blocked += 1
            else:
                not_run += 1
    return {"total": total, "passed": passed, "failed": failed,
            "blocked": blocked, "not_run": not_run}


def compute_verdict(matrix: dict) -> tuple[str, list[str]]:
    """汇总结论。P0 未核清前从严：任何 FAIL 都否决发版。"""
    p0_open: list[str] = []
    failed: list[str] = []
    blocked_or_not_run = False
    for machine in matrix["machines"]:
        for step in machine["steps"]:
            cell = f"{machine['id']}/{step['id']} {step['name']}"
            if step["status"] == "FAIL":
                failed.append(cell)
                if step.get("p0"):
                    p0_open.append(cell)
            elif step["status"] in ("BLOCKED", "NOT RUN"):
                blocked_or_not_run = True
    if p0_open:
        return "NO-GO", p0_open
    if failed:
        # P0 清单未确认前，任何 FAIL 都按否决处理（从严，见计划文档 §3）。
        return "NO-GO", failed
    if blocked_or_not_run:
        return "BLOCKED", []
    return "GO", []


def validate_record(matrix: dict) -> list[str]:
    """校验一份填好的矩阵结果：结构、状态词、快照号、用时。"""
    problems: list[str] = []
    if matrix.get("schema_version") != 1:
        problems.append(f"schema_version 不是 1：{matrix.get('schema_version')!r}")
    machines = matrix.get("machines")
    if not isinstance(machines, list) or len(machines) != 6:
        problems.append(f"machines 必须是 6 台，当前 {len(machines) if isinstance(machines, list) else '不是列表'}")
        return problems
    expected_ids = [m["id"] for m in MACHINES]
    snapshot_ids: list[str] = []
    for machine, expected in zip(machines, expected_ids):
        if machine.get("id") != expected:
            problems.append(f"机器顺序/编号不对：期望 {expected}，实际 {machine.get('id')!r}")
        steps = machine.get("steps")
        if not isinstance(steps, list) or len(steps) != 11:
            problems.append(f"{expected} 的 steps 必须是 11 步，当前 {len(steps) if isinstance(steps, list) else '不是列表'}")
            continue
        for step, spec in zip(steps, STEPS):
            if step.get("id") != spec["id"]:
                problems.append(f"{expected} 步骤顺序不对：期望 {spec['id']}，实际 {step.get('id')!r}")
            if step.get("status") not in STATUSES:
                problems.append(f"{expected}/{step.get('id')} 状态词非法：{step.get('status')!r}（只许 PASS/FAIL/BLOCKED/NOT RUN）")
            if step.get("status") == "PASS" and not step.get("evidence"):
                problems.append(f"{expected}/{step.get('id')} 判 PASS 但 evidence 为空：PASS 必须有证据")
            if step.get("status") == "PASS" and step.get("p0") and not step.get("feedback_id"):
                problems.append(f"{expected}/{step.get('id')} 是 P0 且已 PASS，但 feedback_id 为空")
        snapshot = str(machine.get("snapshot_id") or "")
        if snapshot:
            if snapshot in snapshot_ids:
                problems.append(f"快照号重复：{snapshot}")
            snapshot_ids.append(snapshot)
        elapsed = machine.get("elapsed_seconds")
        if elapsed is not None:
            if not isinstance(elapsed, (int, float)) or elapsed < 0:
                problems.append(f"{expected} 的 elapsed_seconds 非法：{elapsed!r}")
            elif elapsed > LIMIT_SECONDS_PER_MACHINE:
                problems.append(f"{expected} 用时 {elapsed}s 超过单台上限 {LIMIT_SECONDS_PER_MACHINE}s（验收要求单次 ≤15 分钟）")
    return problems


def render_markdown(matrix: dict) -> str:
    candidate = matrix["candidate"]
    summary = matrix["summary"]
    lines = [
        f"# 干净机矩阵报告：{candidate['version']}（{candidate.get('channel', 'stable')}）",
        "",
        f"> 生成时间：{matrix.get('generated_at', '')}｜工具：{matrix.get('tool', '')}",
        f"> 结论：**{matrix.get('verdict', '')}**｜"
        f"共 {summary['total']} 格：PASS {summary['passed']} / FAIL {summary['failed']} / "
        f"BLOCKED {summary['blocked']} / NOT RUN {summary['not_run']}",
        "",
        "## 候选包",
        "",
        f"- 版本：{candidate['version']}｜源码 VERSION：{candidate.get('source_version', '') or '（未读到）'}",
        f"- 安装包：{candidate['installer'].get('expected_name', '')}｜"
        f"状态 {candidate['installer'].get('status', '')}｜"
        f"路径 {candidate['installer'].get('path') or '（无）'}｜"
        f"sha256 {candidate['installer'].get('sha256') or '（无）'}",
        f"- 便携包：{candidate['portable'].get('expected_name', '')}｜"
        f"状态 {candidate['portable'].get('status', '')}｜"
        f"路径 {candidate['portable'].get('path') or '（无）'}｜"
        f"sha256 {candidate['portable'].get('sha256') or '（无）'}｜"
        f"包内版本标记 {candidate['portable'].get('package_version') or '（无）'}",
        f"- 更新清单：{candidate['manifest'].get('path', '')}｜"
        f"清单版本 {candidate['manifest'].get('version') or '（无）'}｜"
        f"状态 {candidate['manifest'].get('status', '')}",
        "",
        "## 矩阵（6 行 x 11 步）",
        "",
        "| 机器 | " + " | ".join(f"{s['id']} {s['name']}" for s in STEPS) + " |",
        "|---|---|" + "---|" * (len(STEPS) - 1),
    ]
    for machine in matrix["machines"]:
        cells = []
        for step in machine["steps"]:
            mark = {"PASS": "✅ PASS", "FAIL": "❌ FAIL",
                    "BLOCKED": "⛔ BLOCKED", "NOT RUN": "— NOT RUN"}.get(step["status"], step["status"])
            if step.get("feedback_id"):
                mark += f"（{step['feedback_id']}）"
            cells.append(mark)
        lines.append(f"| {machine['id']} {machine['name']} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "## 签字栏",
        "",
        f"- 执行人：{matrix.get('signatures', {}).get('executor') or '待填'}",
        f"- 独立复跑人（不得与首执人相同）：{matrix.get('signatures', {}).get('independent_reviewer') or '待填'}",
        f"- 质量签字（冯思语）：{matrix.get('signatures', {}).get('quality') or '待填'}",
        f"- 发版签字（不得与质量签字为同一人）：{matrix.get('signatures', {}).get('release') or '待填'}",
        "",
        "## 口径",
        "",
        "- 机器口径出处：任务书 `03_冯思语_任务书_v2_20261125.md` F6（6 个虚拟机快照 M1–M6）；"
        "任务简报所写 Hyper-V 4 + 实机 2 与任务书不一致，以任务书为准。",
        "- 步骤口径出处：任务书 F5（11 步）；每步的操作/期望现象/出错时看什么日志以 SC-21 的 "
        "`docs/smoke_checklist.md` 为准，该文件尚未合入真源。",
        "- P0 未核清前从严：任何 FAIL 均按否决发版处理；P0 清单以 SC-21 `docs/release_gate.md` 为准。",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    global PROJECT_ROOT, FRONTEND, VERSION_FILE, BUILD_VERSION_FILE
    global MANIFEST_FILE, REPO_ROOT, BOOTSTRAP_FILE, LOCK_FILE, SMOKE_CHECKLIST, RELEASE_GATE
    parser = argparse.ArgumentParser(
        description="SC-22 干净机矩阵：候选包预检 + 矩阵模板生成 + 真机结果汇总")
    parser.add_argument("--version", default="",
                        help="候选版本（如 0.13.0）；留空读 03_前端/VERSION")
    parser.add_argument("--channel", choices=["stable", "dev"], default="stable")
    parser.add_argument("--installer", default="", help="安装包 exe 路径；留空在 release*/ 下按版本查找")
    parser.add_argument("--portable", default="", help="便携包 zip 路径；留空在 release*/ 下按版本查找")
    parser.add_argument("--manifest", default="", help="更新清单路径；留空用 03_前端/update_manifest.json")
    parser.add_argument("--root", default=str(PROJECT_ROOT), help="v0714 工程根目录")
    parser.add_argument("--precheck", action="store_true", help="只做候选包预检（默认动作）")
    parser.add_argument("--plan", action="store_true", help="生成 6 行矩阵模板（Markdown + JSON）")
    parser.add_argument("--record", default="", help="汇总一份已填好的矩阵结果 JSON，输出报告")
    parser.add_argument("--out", default="", help="输出目录；留空用 docs/evidence/SC-22")
    args = parser.parse_args(argv)

    PROJECT_ROOT = Path(args.root).resolve()
    FRONTEND = PROJECT_ROOT / "03_前端"
    VERSION_FILE = FRONTEND / "VERSION"
    BUILD_VERSION_FILE = FRONTEND / "storage" / "_build_version.py"
    MANIFEST_FILE = FRONTEND / "update_manifest.json"
    REPO_ROOT = find_repo_root(PROJECT_ROOT)
    BOOTSTRAP_FILE = REPO_ROOT / "scripts" / "bootstrap.ps1"
    LOCK_FILE = REPO_ROOT / "requirements-lock.txt"
    SMOKE_CHECKLIST = REPO_ROOT / "docs" / "smoke_checklist.md"
    RELEASE_GATE = REPO_ROOT / "docs" / "release_gate.md"

    try:
        version = args.version or read_version()
    except (FileNotFoundError, OSError) as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 2

    out_dir = Path(args.out) if args.out else REPO_ROOT / "docs" / "evidence" / "SC-22"

    if args.record:
        record_file = Path(args.record)
        if not record_file.is_file():
            print(f"[错误] 找不到结果文件：{record_file}", file=sys.stderr)
            return 2
        try:
            matrix = json.loads(record_file.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError as exc:
            print(f"[错误] 结果文件不是合法 JSON：{record_file}（{exc}）", file=sys.stderr)
            return 2
        problems = validate_record(matrix)
        if not isinstance(matrix.get("candidate"), dict) or not matrix["candidate"].get("version"):
            problems.append("结果文件缺少 candidate.version")
        if problems:
            for item in problems:
                print(f"[错误] {item}", file=sys.stderr)
            return 1
        matrix["summary"] = summarize(matrix["machines"])
        verdict, p0_open = compute_verdict(matrix)
        matrix["verdict"] = verdict
        matrix["p0_open"] = p0_open
        out_dir.mkdir(parents=True, exist_ok=True)
        json_path = out_dir / f"clean-machine-matrix-{matrix['candidate']['version']}.json"
        md_path = out_dir / f"clean-machine-matrix-{matrix['candidate']['version']}.md"
        json_path.write_text(json.dumps(matrix, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        md_path.write_text(render_markdown(matrix), encoding="utf-8")
        print(f"汇总结论：{verdict}")
        if p0_open:
            print("未解决 P0：")
            for item in p0_open:
                print(f"  - {item}")
        print(f"已写入：{json_path}")
        print(f"已写入：{md_path}")
        return 0 if verdict == "GO" else 1

    report, code = precheck(version, args.installer, args.portable,
                            args.manifest, args.channel)
    if args.plan:
        matrix = new_matrix(version, args.channel, report)
        out_dir.mkdir(parents=True, exist_ok=True)
        json_path = out_dir / f"clean-machine-matrix-{version}.json"
        md_path = out_dir / f"clean-machine-matrix-{version}.md"
        json_path.write_text(json.dumps(matrix, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        md_path.write_text(render_markdown(matrix), encoding="utf-8")
        print(f"已写入矩阵模板：{json_path}")
        print(f"已写入矩阵模板：{md_path}")
        print(f"矩阵：6 行 x 11 步 = {matrix['summary']['total']} 格，"
              f"NOT RUN {matrix['summary']['not_run']} 格，结论 {matrix['verdict']}")
        return 0
    return code


if __name__ == "__main__":
    sys.exit(main())
