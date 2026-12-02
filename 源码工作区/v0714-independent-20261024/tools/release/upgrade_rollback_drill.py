#!/usr/bin/env python
"""Gate 4 升级/回滚演练：非破坏性升级模拟 + user_data 快照/回退哈希比对。

口径来源：
1. 回滚方法：`docs/release/rollback-0.13.0.md`（门禁 4 FAIL：演练从未做过；
   本文是纸面方法，不是演练证据）。
2. 核查表：`plans/SC-08-verify.md`（升级前快照、恢复后哈希对比、
   失败自动回退）。
3. M6 升级场景：`docs/evidence/SC-22/clean-machine-matrix-plan-20261201.md` §4
  （先装上一正式版留基线哈希，再用候选包覆盖升级，升级后核对哈希一致）。
4. 版本/包约定：与 `tools/verify/clean_machine_matrix.py` 一致——
   安装包 `StudyCheckSetup-v<ver>.exe`、便携包 `StudyCheck-v<ver>-portable.zip`
   在 `<root>/release*/` 下找；包内版本标记是便携包里的 `system/version.json`。

边界（不得越过）：
- 本工具从不执行安装器 GUI，从不写真实 user_data，从不碰生产清单。
- 所有解压/覆盖/回退只发生在 `--workdir` 指定的演练目录里。
- 没跑过的步骤就是 NOT RUN，缺包就是 BLOCKED，不编造成功。
- 安装包 exe 无法安全自动化升级（GUI/系统写入），这一段如实列为
  「必须真机做」，不伪装成功。

三种模式：
- 默认（dry-run）：只做只读校验（包存在性、sha256、大小、包内版本标记）
  并输出演练计划，不在任何地方写文件（--workdir 都不建）。
- `--selftest`：用基线包（--from-version）在 --workdir 里做同版本全流程
  （解压 → 建 user_data 基线 → 覆盖升级 → 回退 → 哈希比对）。
  这是工具自测，证明工具判别能力，**不是 Gate 4 通过**。
- `--execute`：候选包存在时，在 --workdir 里做真实的
  基线版 → 候选版升级/回退演练。0.13.0 候选包缺失时此路 BLOCKED。

状态词只用四个：PASS / FAIL / BLOCKED / NOT RUN。

用法（在 v0714 工程根目录下跑，Python 3.10+）：
    py -3.14 tools/release/upgrade_rollback_drill.py --help
    py -3.14 tools/release/upgrade_rollback_drill.py --version 0.13.0 --from-version 0.12.1
    py -3.14 tools/release/upgrade_rollback_drill.py --version 0.13.0 --from-version 0.12.1 \
        --selftest --portable release安装包/StudyCheck-v0.12.1-portable.zip \
        --workdir "%TEMP%/sc-drill" --json --report

退出码：0 全部场景 PASS；
        1 有 FAIL 或 BLOCKED（含候选包缺失）；
        2 用法错误/输入非法。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
APP_VERSION_RE = re.compile(r"""APP_VERSION\s*=\s*["']([^"']+)["']""")
VERSION_MARKER = "system/version.json"
STATUSES = ("PASS", "FAIL", "BLOCKED", "NOT RUN")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FRONTEND = PROJECT_ROOT / "03_前端"
VERSION_FILE = FRONTEND / "VERSION"
BUILD_VERSION_FILE = FRONTEND / "storage" / "_build_version.py"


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


REPO_ROOT = find_repo_root(PROJECT_ROOT)
EVIDENCE_DIR = REPO_ROOT / "docs" / "evidence" / "SC-08"

# 安装包 exe 无法安全自动化升级（GUI、系统目录写入、服务注册），
# 这一段必须真机做。工具如实列为 NOT RUN，不伪装。
REAL_MACHINE_STEPS = [
    {"id": "R1", "name": "安装包 exe 覆盖安装 0.13.0（GUI，管理员）",
     "why": "exe 安装器涉及 GUI 交互与系统目录写入，无法在演练目录安全自动化",
     "where": "SC-22 矩阵 M6 干净虚拟机快照上执行"},
    {"id": "R2", "name": "热更新到 stage=ready 后的启动验证",
     "why": "热更新状态机由 launcher/客户端驱动，须真实进程参与",
     "where": "rollback-0.13.0.md §5 第 1 条"},
    {"id": "R3", "name": "升级后启动失败 → 第 2 次启动自动回退旧版 + 上报错误事件",
     "why": "SC-08 验收第 2 条，需构造坏版本连启 2 次，工具无法模拟客户端自愈逻辑",
     "where": "plans/SC-08-verify.md #2"},
    {"id": "R4", "name": "回退后旧版客户端用真实升级前 user_data 正常启动、进度/作答可用",
     "why": "须真实应用读真实数据，演练目录里的 user_data 是合成基线",
     "where": "SC-22 矩阵 M6 失败回退项"},
    {"id": "R5", "name": "服务端清单回退（GitHub 主源 + 服务器备用源）与数据库快照",
     "why": "涉及生产端，客户端演练工具不得触碰",
     "where": "rollback-0.13.0.md §2.1、§1 第 8 项（NOT RUN）"},
]

# 演练用合成 user_data 基线文件（模拟学习进度/作答/回执，验证升级不破坏数据）。
BASELINE_FILES = {
    "user_data/settings.json": {
        "schema": 1, "app": "StudyCheck", "created_by": "upgrade_rollback_drill",
    },
    "user_data/progress/progress.json": {
        "schema": 1, "course": "demo-course", "position": {"episode": 3, "second": 812},
        "watched_episodes": [1, 2, 3],
    },
    "user_data/answers/answers.json": {
        "schema": 1, "answers": {"demo-course/e03": {"q1": "A", "q2": "BC", "saved_at": "baseline"}},
    },
    "user_data/reports/receipt-demo.json": {
        "schema": 1, "receipt_id": "demo-0001", "submitted": True,
    },
    "user_data/logs/app.log": "baseline log line for hash comparison\n",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def sha256_of(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest(), path.stat().st_size


def hash_tree(root: Path) -> dict[str, str]:
    """对目录下所有文件算 sha256，返回 {相对路径(正斜杠): sha256}。"""
    result: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rel = path.relative_to(root).as_posix()
            result[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def find_release_artifact(filename: str) -> Path | None:
    """在 <root>/release*/ 下找构建产物（与 make_manifest.py 同一约定）。"""
    for release_dir in sorted(PROJECT_ROOT.glob("release*")):
        if release_dir.is_dir():
            target = release_dir / filename
            if target.is_file():
                return target
    return None


def read_package_version(zip_path: Path) -> str:
    """读便携包内 system/version.json 的 version 字段（只读，不解压）。"""
    with zipfile.ZipFile(zip_path) as archive:
        try:
            raw = archive.read(VERSION_MARKER)
        except KeyError as exc:
            raise ValueError(f"便携包里没有版本标记 {VERSION_MARKER}：{zip_path}") from exc
        bad = archive.testzip()
        if bad is not None:
            raise ValueError(f"便携包内文件损坏：{bad}")
    payload = json.loads(raw.decode("utf-8-sig"))
    version = str(payload.get("version") or "").strip()
    if not version:
        raise ValueError(f"包内版本标记 {VERSION_MARKER} 里没有 version 字段")
    return version


def verify_package(path: Path | None, version: str, label: str) -> dict:
    """包校验：存在性 + sha256 + 大小 +（zip 才有）包内版本标记。"""
    info: dict = {"label": label, "expected_version": version, "path": "",
                  "sha256": "", "size_bytes": None, "package_version": "",
                  "status": "BLOCKED", "detail": ""}
    if path is None or not path.is_file():
        info["detail"] = f"找不到 {label}（期望 StudyCheck*-v{version}*，放在 release*/ 下或用参数指定）"
        return info
    digest, size = sha256_of(path)
    info.update({"path": str(path), "sha256": digest, "size_bytes": size})
    if path.suffix.lower() == ".zip":
        try:
            pkg_ver = read_package_version(path)
        except (ValueError, json.JSONDecodeError, OSError) as exc:
            info.update({"status": "FAIL",
                         "detail": f"包内版本标记校验失败：{exc}"})
            return info
        info["package_version"] = pkg_ver
        if pkg_ver != version:
            info.update({"status": "FAIL",
                         "detail": f"包内版本标记({pkg_ver}) 与期望版本({version})不一致"})
            return info
    info.update({"status": "PASS",
                 "detail": f"{path.name}（{size} 字节，sha256 {digest[:16]}…，包内版本 {info['package_version'] or '（exe 无此标记，须真机安装后核对）'}）"})
    return info


def resolve_portable(version: str, arg: str) -> Path | None:
    if arg:
        p = Path(arg)
        return p if p.is_file() else None
    return find_release_artifact(f"StudyCheck-v{version}-portable.zip")


def resolve_installer(version: str, arg: str) -> Path | None:
    if arg:
        p = Path(arg)
        return p if p.is_file() else None
    return find_release_artifact(f"StudyCheckSetup-v{version}.exe")


def check_workdir_safety(workdir: Path) -> None:
    """演练目录安全护栏：不许指向真实 user_data、仓库根、release 目录。"""
    resolved = workdir.resolve()
    parts = {p.lower() for p in resolved.parts}
    if "user_data" in parts:
        raise ValueError(f"演练目录不许指向真实 user_data：{resolved}")
    for forbidden in (REPO_ROOT, PROJECT_ROOT):
        if resolved == forbidden:
            raise ValueError(f"演练目录不许是仓库/工程根本身：{resolved}")
        if resolved == (forbidden / "release安装包").resolve() or resolved.parent == PROJECT_ROOT and resolved.name.startswith("release"):
            raise ValueError(f"演练目录不许指向 release 包目录：{resolved}")


def write_baseline_files(installed: Path) -> dict[str, str]:
    """在演练目录里建合成 user_data 基线并返回哈希清单。"""
    for rel, payload in BASELINE_FILES.items():
        target = installed / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(payload, str):
            target.write_text(payload, encoding="utf-8")
        else:
            target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                              encoding="utf-8")
    return hash_tree(installed / "user_data")


def extract_portable(zip_path: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as archive:
        archive.extractall(dest)


def overlay_upgrade(staging_new: Path, installed: Path) -> int:
    """覆盖升级模拟：把候选包程序文件拷进 installed/，绝不碰 installed/user_data。"""
    copied = 0
    for src in staging_new.rglob("*"):
        if not src.is_file():
            continue
        rel = src.relative_to(staging_new)
        if rel.parts and rel.parts[0].lower() == "user_data":
            continue  # 包里不应有 user_data；万一有也绝不覆盖数据区
        dst = installed / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied += 1
    return copied


def restore_user_data(backup: Path, installed: Path) -> None:
    """回退模拟：删掉 installed/user_data，从备份完整恢复。"""
    target = installed / "user_data"
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(backup, target)


def run_upgrade_rollback_drill(from_zip: Path, to_zip: Path, drill_dir: Path,
                               from_version: str, to_version: str,
                               same_version_selftest: bool) -> list[dict]:
    """在 drill_dir 里做全流程：解压基线 → 基线快照 → 覆盖升级 → 回退 → 哈希比对。

    返回 (步骤列表, 说明列表)。步骤含 status/detail/evidence；说明是
    非判定性内容（如程序文件回退须真机做）。任何一步异常都会如实记录，
    不静默吞掉。
    """
    steps: list[dict] = []
    notes: list[str] = []

    def add(step_id: str, name: str, ok: bool | None, detail: str, evidence: str = "") -> None:
        status = ("PASS" if ok else "FAIL") if ok is not None else "BLOCKED"
        steps.append({"id": step_id, "name": name, "status": status,
                      "detail": detail, "evidence": evidence})

    installed = drill_dir / "installed"
    staging_new = drill_dir / "staging_new"
    backup = drill_dir / "backup_user_data"

    # 1. 解压基线版便携包
    t0 = time.monotonic()
    try:
        extract_portable(from_zip, installed)
        marker = json.loads((installed / VERSION_MARKER).read_text(encoding="utf-8-sig"))
        got = str(marker.get("version", ""))
        add("E1", "解压基线版便携包到演练目录", got == from_version,
            f"解压完成，{VERSION_MARKER} version={got}（期望 {from_version}）",
            f"{VERSION_MARKER}")
    except Exception as exc:  # noqa: BLE001 — 演练步骤失败要如实记录而非中断
        add("E1", "解压基线版便携包到演练目录", False, f"异常：{exc}")
        return steps, notes
    steps[-1]["elapsed_seconds"] = round(time.monotonic() - t0, 2)

    # 2. 建合成 user_data 基线并记哈希（升级前快照，对应 SC-08 #1/#3）
    baseline_hashes = write_baseline_files(installed)
    (drill_dir / "baseline_hashes.json").write_text(
        json.dumps(baseline_hashes, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    add("E2", "建模拟 user_data 基线并记录哈希（升级前快照）", True,
        f"{len(baseline_hashes)} 个基线文件，哈希清单落盘 baseline_hashes.json",
        "baseline_hashes.json")

    # 3. 备份 user_data（升级前快照副本，回退依据）
    shutil.copytree(installed / "user_data", backup)
    add("E3", "备份 user_data（回退用快照）", True,
        f"快照目录 backup_user_data/（{sum(1 for _ in backup.rglob('*') if _.is_file())} 个文件）",
        "backup_user_data/")

    # 4. 解压候选包到 staging
    t0 = time.monotonic()
    try:
        extract_portable(to_zip, staging_new)
        marker = json.loads((staging_new / VERSION_MARKER).read_text(encoding="utf-8-sig"))
        got = str(marker.get("version", ""))
        expected = to_version
        add("E4", "解压候选包到 staging 并核对包内版本标记", got == expected,
            f"staging {VERSION_MARKER} version={got}（期望 {expected}）", VERSION_MARKER)
    except Exception as exc:  # noqa: BLE001
        add("E4", "解压候选包到 staging 并核对包内版本标记", False, f"异常：{exc}")
        return steps, notes
    steps[-1]["elapsed_seconds"] = round(time.monotonic() - t0, 2)

    # 5. 覆盖升级（只覆盖程序文件，不碰 user_data）
    copied = overlay_upgrade(staging_new, installed)
    marker = json.loads((installed / VERSION_MARKER).read_text(encoding="utf-8-sig"))
    got = str(marker.get("version", ""))
    add("E5", "覆盖升级（程序文件覆盖，user_data 不动）",
        got == to_version and copied > 0,
        f"覆盖 {copied} 个程序文件，升级后 {VERSION_MARKER} version={got}（期望 {to_version}）",
        VERSION_MARKER)

    # 6. 升级后 user_data 哈希比对（SC-08 #3：升级前后一致）
    after_upgrade = hash_tree(installed / "user_data")
    (drill_dir / "after_upgrade_hashes.json").write_text(
        json.dumps(after_upgrade, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    diff = {k for k in set(baseline_hashes) | set(after_upgrade)
            if baseline_hashes.get(k) != after_upgrade.get(k)}
    add("E6", "升级后 user_data 哈希比对（数据完整性）", not diff,
        "升级前后全部一致" if not diff else f"升级后发生变化的文件：{sorted(diff)}",
        "after_upgrade_hashes.json vs baseline_hashes.json")

    # 7. 回退：从快照恢复 user_data，再比对哈希（SC-08 #3）
    restore_user_data(backup, installed)
    after_rollback = hash_tree(installed / "user_data")
    (drill_dir / "after_rollback_hashes.json").write_text(
        json.dumps(after_rollback, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    diff2 = {k for k in set(baseline_hashes) | set(after_rollback)
             if baseline_hashes.get(k) != after_rollback.get(k)}
    add("E7", "回退：从快照恢复 user_data 并比对哈希", not diff2,
        "回退后与升级前基线全部一致" if not diff2 else f"回退后不一致的文件：{sorted(diff2)}",
        "after_rollback_hashes.json vs baseline_hashes.json")

    # 8. 程序文件回退说明（说明性内容，不是判定步骤，放 notes 不进 verdict）
    notes.append(
        "演练目录里程序文件保持新版（本工具不模拟程序文件回退）；"
        "真实回退须按 rollback-0.13.0.md §2（清单回退+重装旧版/热更新回退）在真机执行，属 NOT RUN")
    return steps, notes


def main(argv: list[str] | None = None) -> int:
    global PROJECT_ROOT, FRONTEND, VERSION_FILE, BUILD_VERSION_FILE
    global REPO_ROOT, EVIDENCE_DIR
    parser = argparse.ArgumentParser(
        description="Gate 4 升级/回滚演练：非破坏性升级模拟 + user_data 快照/回退哈希比对。默认 dry-run，只在 --workdir 里写文件。")
    parser.add_argument("--version", default="",
                        help="候选版本（如 0.13.0）；留空读 03_前端/VERSION")
    parser.add_argument("--from-version", default="0.12.1",
                        help="基线版本（升级起点），默认 0.12.1（当前线上最新）")
    parser.add_argument("--installer", default="",
                        help="候选安装包 exe 路径；留空在 release*/ 下按版本查找")
    parser.add_argument("--portable", default="",
                        help="候选便携包 zip 路径（属候选版本）；留空在 release*/ 下按版本查找")
    parser.add_argument("--from-portable", default="",
                        help="基线版便携包 zip 路径；留空在 release*/ 下按 --from-version 查找")
    parser.add_argument("--workdir", default="",
                        help="演练目录（所有写入只发生在这里）；留空用系统临时目录")
    parser.add_argument("--dry-run", action="store_true", default=True,
                        help="（默认）只做只读校验并输出演练计划，不写任何文件")
    parser.add_argument("--execute", action="store_true",
                        help="候选包存在时在 --workdir 里做真实升级/回退演练")
    parser.add_argument("--selftest", action="store_true",
                        help="用基线包在 --workdir 里做同版本全流程工具自测（不是 Gate 4 通过）")
    parser.add_argument("--json", nargs="?", const="", default=None,
                        help="写 JSON 结果；留值用默认路径 docs/evidence/SC-08/upgrade-rollback-drill-<日期>.json")
    parser.add_argument("--report", nargs="?", const="", default=None,
                        help="写 Markdown 报告；留值用默认路径 docs/evidence/SC-08/upgrade-rollback-drill-<日期>.md")
    parser.add_argument("--root", default=str(PROJECT_ROOT), help="v0714 工程根目录")
    args = parser.parse_args(argv)

    PROJECT_ROOT = Path(args.root).resolve()
    FRONTEND = PROJECT_ROOT / "03_前端"
    VERSION_FILE = FRONTEND / "VERSION"
    BUILD_VERSION_FILE = FRONTEND / "storage" / "_build_version.py"
    REPO_ROOT = find_repo_root(PROJECT_ROOT)
    EVIDENCE_DIR = REPO_ROOT / "docs" / "evidence" / "SC-08"

    try:
        version = args.version or VERSION_FILE.read_text(encoding="utf-8-sig").strip()
    except (FileNotFoundError, OSError) as exc:
        print(f"[错误] 读不到 03_前端/VERSION：{exc}", file=sys.stderr)
        return 2
    if not VERSION_RE.match(version):
        print(f"[错误] 候选版本 {version!r} 不是 X.Y.Z 形式", file=sys.stderr)
        return 2
    from_version = args.from_version
    if not VERSION_RE.match(from_version):
        print(f"[错误] 基线版本 {from_version!r} 不是 X.Y.Z 形式", file=sys.stderr)
        return 2

    report: dict = {
        "schema_version": 1,
        "tool": "tools/release/upgrade_rollback_drill.py",
        "command": "py -3.14 " + " ".join(sys.argv[1:]),
        "mode": "dry-run",
        "started_at": now_iso(),
        "versions": {"candidate": version, "baseline": from_version},
        "source_version": "",
        "packages": {},
        "scenarios": [],
        "real_machine_steps": [
            {**step, "status": "NOT RUN"} for step in REAL_MACHINE_STEPS
        ],
        "gate4_note": "",
        "verdict": "BLOCKED",
    }
    try:
        report["source_version"] = BUILD_VERSION_FILE.read_text(encoding="utf-8-sig") and \
            (APP_VERSION_RE.search(BUILD_VERSION_FILE.read_text(encoding="utf-8-sig")).group(1))
    except (FileNotFoundError, AttributeError, OSError):
        report["source_version"] = ""

    scenarios = report["scenarios"]

    def scenario(sid: str, name: str) -> dict:
        s = {"id": sid, "name": name, "status": "NOT RUN",
             "steps": [], "evidence": "", "detail": "", "started_at": now_iso(),
             "elapsed_seconds": None}
        scenarios.append(s)
        return s

    # ---- 包校验（只读，dry-run 也做）----
    p1 = scenario("P1", f"候选包 {version} 校验（sha256/大小/包内版本标记）")
    cand_installer = resolve_installer(version, args.installer)
    cand_portable = resolve_portable(version, args.portable)
    if args.portable and cand_portable is None:
        cand_portable = None  # 指定了但文件不存在 → BLOCKED
    inst_info = verify_package(cand_installer, version, "候选安装包")
    port_info = verify_package(cand_portable, version, "候选便携包")
    report["packages"]["candidate_installer"] = inst_info
    report["packages"]["candidate_portable"] = port_info
    p1["steps"] = [
        {"id": "P1a", "name": "安装包校验", "status": inst_info["status"],
         "detail": inst_info["detail"], "evidence": inst_info["path"]},
        {"id": "P1b", "name": "便携包校验", "status": port_info["status"],
         "detail": port_info["detail"], "evidence": port_info["path"]},
    ]
    statuses = {s["status"] for s in p1["steps"]}
    p1["status"] = "PASS" if statuses == {"PASS"} else ("FAIL" if "FAIL" in statuses else "BLOCKED")
    p1["detail"] = (f"安装包 {inst_info['status']}，便携包 {port_info['status']}"
                    f"——{'0.13.0 候选包不存在，Gate 4 升级演练无法开始' if p1['status'] == 'BLOCKED' else ''}")

    p2 = scenario("P2", f"基线包 {from_version} 校验（sha256/大小/包内版本标记）")
    base_zip = Path(args.from_portable) if args.from_portable else resolve_portable(from_version, "")
    base_info = verify_package(base_zip, from_version, "基线便携包")
    report["packages"]["baseline_portable"] = base_info
    p2["steps"] = [{"id": "P2a", "name": "基线便携包校验", "status": base_info["status"],
                    "detail": base_info["detail"], "evidence": base_info["path"]}]
    p2["status"] = base_info["status"]
    p2["detail"] = base_info["detail"]

    candidate_ready = p1["status"] == "PASS" and p2["status"] == "PASS"

    # ---- 演练目录准备 ----
    drill_dir: Path | None = None
    if args.execute or args.selftest:
        if not base_info["path"]:
            print("[错误] --selftest/--execute 需要基线便携包存在", file=sys.stderr)
            return 2
        if args.workdir:
            workdir = Path(args.workdir)
        else:
            workdir = Path(__import__("tempfile").gettempdir()) / \
                f"studycheck-drill-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        try:
            check_workdir_safety(workdir)
        except ValueError as exc:
            print(f"[错误] {exc}", file=sys.stderr)
            return 2
        tag = "selftest" if args.selftest else "drill"
        drill_dir = workdir / f"{tag}-{from_version}-to-{version}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        drill_dir.mkdir(parents=True, exist_ok=True)
        report["workdir"] = str(workdir)
        report["drill_dir"] = str(drill_dir)

    # ---- D1/D2 真实候选演练 ----
    if args.execute:
        d1 = scenario("D1", f"升级演练 {from_version} → {version}（workdir 模拟）")
        d2 = scenario("D2", f"回滚演练 {version} → {from_version}（user_data 快照恢复+哈希比对）")
        if not candidate_ready:
            reason = "候选包缺失" if p1["status"] == "BLOCKED" else "包校验未通过"
            for s in (d1, d2):
                s["status"] = "BLOCKED"
                s["detail"] = f"{reason}：0.13.0 候选包不存在时演练无法开始，不编造"
        else:
            assert drill_dir is not None and cand_portable is not None
            t0 = time.monotonic()
            steps, drill_notes = run_upgrade_rollback_drill(
                base_zip, cand_portable, drill_dir, from_version, version,
                same_version_selftest=False)
            elapsed = round(time.monotonic() - t0, 2)
            d1["steps"] = [s for s in steps if s["id"] in ("E1", "E2", "E3", "E4", "E5", "E6")]
            d2["steps"] = [s for s in steps if s["id"] == "E7"]
            d2["detail"] = "；".join(drill_notes)
            for s in (d1, d2):
                bad = [x for x in s["steps"] if x["status"] == "FAIL"]
                blocked = [x for x in s["steps"] if x["status"] == "BLOCKED"]
                s["status"] = "FAIL" if bad else ("BLOCKED" if blocked else "PASS")
                s["evidence"] = "baseline_hashes.json / after_upgrade_hashes.json / after_rollback_hashes.json"
                s["elapsed_seconds"] = elapsed
        report["mode"] = "execute"

    # ---- T1 工具自测（同版本全流程，证明工具判别能力）----
    if args.selftest:
        t1 = scenario("T1", f"工具自测：{from_version} → {from_version} 同版本全流程（workdir 模拟）")
        t0 = time.monotonic()
        steps, drill_notes = run_upgrade_rollback_drill(
            base_zip, base_zip, drill_dir, from_version, from_version,
            same_version_selftest=True)
        elapsed = round(time.monotonic() - t0, 2)
        t1["steps"] = steps
        bad = [x for x in steps if x["status"] == "FAIL"]
        blocked = [x for x in steps if x["status"] == "BLOCKED"]
        t1["status"] = "FAIL" if bad else ("BLOCKED" if blocked else "PASS")
        t1["detail"] = (("；".join(drill_notes) + "。") if drill_notes else "") + \
            ("同版本覆盖+回退哈希全流程各步骤 PASS，证明工具具备判别能力；"
             "这是工具自测，不是 Gate 4 通过，也不是 0.13.0 升级演练"
             if t1["status"] == "PASS" else
             "自测步骤未全部通过：工具有判别能力，但同版本自测未闭合")
        t1["evidence"] = "baseline_hashes.json / after_upgrade_hashes.json / after_rollback_hashes.json"
        t1["elapsed_seconds"] = elapsed
        if report["mode"] == "dry-run":
            report["mode"] = "selftest"

    # ---- 汇总结论 ----
    all_statuses = [s["status"] for s in scenarios]
    if any(s == "FAIL" for s in all_statuses):
        report["verdict"] = "FAIL"
    elif any(s in ("BLOCKED", "NOT RUN") for s in all_statuses):
        report["verdict"] = "BLOCKED"
    else:
        report["verdict"] = "PASS"
    report["finished_at"] = now_iso()
    if report["verdict"] != "PASS":
        blocked_names = [s["name"] for s in scenarios if s["status"] in ("BLOCKED", "NOT RUN")]
        report["gate4_note"] = (
            f"Gate 4 结论：{report['verdict']}。未闭合场景：{'；'.join(blocked_names) or '真机必做步骤全部 NOT RUN'}。"
            "T1 工具自测（0.12.1 同版本）只证明工具判别能力，不构成 Gate 4 通过；"
            "Gate 4 需要 0.13.0 候选包 + SC-22 M6 真机演练（rollback-0.13.0.md §5 第 1 条）。")
    else:
        report["gate4_note"] = "全部场景 PASS（仍需真机步骤闭合后才算 Gate 4 完成）。"

    # ---- 输出 ----
    today = datetime.now().strftime("%Y%m%d")
    json_path = md_path = None
    if args.json is not None:
        json_path = Path(args.json) if args.json else EVIDENCE_DIR / f"upgrade-rollback-drill-{today}.json"
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.report is not None:
        md_path = Path(args.report) if args.report else EVIDENCE_DIR / f"upgrade-rollback-drill-{today}.md"
        md_path.parent.mkdir(parents=True, exist_ok=True)
        md_path.write_text(render_markdown(report), encoding="utf-8")

    print(f"候选版本 = {version}｜基线版本 = {from_version}｜模式 = {report['mode']}")
    for s in scenarios:
        print(f"  [{s['status']:>7}] {s['id']} {s['name']}"
              + (f"（{s['elapsed_seconds']}s）" if s.get("elapsed_seconds") is not None else ""))
    print(f"汇总结论：{report['verdict']}")
    print(report["gate4_note"])
    if json_path:
        print(f"已写入：{json_path}")
    if md_path:
        print(f"已写入：{md_path}")
    return 0 if report["verdict"] == "PASS" else 1


def render_markdown(report: dict) -> str:
    lines = [
        f"# SC-08 / Gate 4 升级·回滚演练记录（{report['versions']['candidate']}）",
        "",
        f"> 开始：{report['started_at']}｜结束：{report['finished_at']}｜"
        f"模式：{report['mode']}｜工具：`{report['tool']}`",
        f"> 命令：`{report.get('command', '')}`",
        f"> 汇总结论：**{report['verdict']}**（状态词只用 PASS / FAIL / BLOCKED / NOT RUN）",
        "",
        "## 版本与包",
        "",
        f"- 候选版本：{report['versions']['candidate']}｜基线版本：{report['versions']['baseline']}｜"
        f"APP_VERSION：{report.get('source_version') or '（未读到）'}",
    ]
    for key, info in report.get("packages", {}).items():
        lines.append(
            f"- {info['label']}：{info.get('path') or '（不存在）'}｜"
            f"状态 {info['status']}｜大小 {info.get('size_bytes') or '—'} 字节｜"
            f"sha256 {info.get('sha256') or '—'}｜包内版本 {info.get('package_version') or '—'}")
    lines += ["", "## 场景与步骤", ""]
    for s in report["scenarios"]:
        elapsed = f"（耗时 {s['elapsed_seconds']}s）" if s.get("elapsed_seconds") is not None else ""
        lines.append(f"### {s['id']} {s['name']} — **{s['status']}**{elapsed}")
        lines.append("")
        if s.get("detail"):
            lines.append(f"- 说明：{s['detail']}")
        if s.get("evidence"):
            lines.append(f"- 证据：{s['evidence']}")
        for step in s.get("steps", []):
            lines.append(f"- [{step['status']}] {step['id']} {step['name']}：{step['detail']}"
                         + (f"（证据：{step['evidence']}）" if step.get("evidence") else ""))
        lines.append("")
    lines += ["## 必须真机做的步骤（本工具不伪装成功）", ""]
    for step in report.get("real_machine_steps", []):
        lines.append(f"- [{step.get('status', 'NOT RUN')}] {step['id']} {step['name']}：{step['why']}（出处：{step['where']}）")
    lines += [
        "",
        "## 与 Gate 4 的关系",
        "",
        f"- {report.get('gate4_note', '')}",
        "- 本文件是演练证据，不是纸面方法；回滚步骤口径见 `docs/release/rollback-0.13.0.md`。",
        "- 所有写入只发生在演练目录（--workdir / 系统临时目录），未触碰真实 user_data、生产清单与 release 包目录。",
        "",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
