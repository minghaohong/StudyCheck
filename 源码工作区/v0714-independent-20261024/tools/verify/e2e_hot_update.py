#!/usr/bin/env python
"""热更新端到端验证：真实下载 → 校验 → 解压 → 登记 → 自检 → 写 pending（不激活）。

为什么要有这个脚本
------------------
`services/auto_updater.py` 的调度逻辑有单测，但「下载→生效」这条链路一直没跑过真包
（欠账 19）：线上没有比当前源码更新的版本可测，而且 `prepare_hot_update` 原来没有
base 注入，真跑会写进正式 `%LOCALAPPDATA%\\StudyCheck` 并可能写 pending。

这个脚本用**真实便携包**（默认取 `交付/StudyCheck_归档_20261118/09_二进制产物/` 里的
v0.11.3 包），起一个本机 HTTP 服务模拟更新源，把 base 和 user_data 都指到临时目录，
跑完断言四件事：

1. `versions/<版本>/StudyCheck.exe` 真的落地；
2. `pending.json` 是 ok=true 且版本正确；
3. `current.json` **没有**被改（运行中绝不激活）；
4. 同一版本再跑一轮**不会重新下载**（pending 已就绪）。

用法：
    py -3.14 tools/verify/e2e_hot_update.py                 # 真跑自检（默认，最接近生产）
    py -3.14 tools/verify/e2e_hot_update.py --skip-self-check
    py -3.14 tools/verify/e2e_hot_update.py --package D:\\path\\StudyCheck-v0.11.3-portable.zip

退出码：0 全部通过；1 有断言失败；2 环境不满足（找不到包 / 起不了服务）。
"""
from __future__ import annotations

import argparse
import hashlib
import http.server
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]        # 源码工作区/v0714-independent-20261024
FRONTEND = PROJECT / "03_前端"
REPO_ROOT = PROJECT.parents[1]                        # 仓库根（本 checkout 顶层）
DEFAULT_PACKAGE = REPO_ROOT / "交付" / "StudyCheck_归档_20261118" / "09_二进制产物" / "StudyCheck-v0.11.3-portable.zip"

if str(FRONTEND) not in sys.path:
    sys.path.insert(0, str(FRONTEND))


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def package_version(path: Path) -> str:
    """从便携包里读 system/version.json 的版本号（登记时校验的就是它）。"""
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if name.rstrip("/").endswith("system/version.json") and name.count("/") <= 2:
                payload = json.loads(archive.read(name).decode("utf-8-sig"))
                version = str(payload.get("version") or "").strip()
                if version:
                    return version
    raise SystemExit(f"[环境不满足] 便携包里没有可读的 system/version.json：{path}")


def serve(directory: Path) -> tuple[http.server.ThreadingHTTPServer, int]:
    handler = lambda *args, **kwargs: http.server.SimpleHTTPRequestHandler(  # noqa: E731
        *args, directory=str(directory), **kwargs
    )
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]


def check(condition: bool, label: str, detail: str = "") -> bool:
    print(f"{'通过' if condition else '失败'}  {label}{('：' + detail) if detail and not condition else ''}")
    return condition


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="热更新端到端验证（不激活）")
    parser.add_argument("--package", default=str(DEFAULT_PACKAGE), help="真实便携包路径")
    parser.add_argument("--skip-self-check", action="store_true", help="跳过 exe 自检（离线/杀软拦截时用）")
    args = parser.parse_args(argv)

    package = Path(args.package)
    if not package.is_file():
        print(f"[环境不满足] 找不到便携包：{package}")
        return 2
    version = package_version(package)
    digest = sha256_of(package)
    size = package.stat().st_size
    print(f"用包：{package.name}（{size / 1024 / 1024:.1f} MB，版本 {version}，sha256 {digest[:12]}…）")

    os.environ.setdefault("STUDYCHECK_AUTO_UPDATE", "0")  # 别让脚本自己触发后台线程

    from services import auto_updater
    from update import version_manager
    from web_desktop import actions

    base = Path(tempfile.mkdtemp(prefix="studycheck-e2e-base-"))
    user_data = Path(tempfile.mkdtemp(prefix="studycheck-e2e-userdata-"))
    server = None
    failures = 0
    try:
        server, port = serve(package.parent)
        url = f"http://127.0.0.1:{port}/{package.name}"
        manifest = {
            "remote_version": version,
            "newer": True,
            "hot_update_ready": True,
            "portable_url": url,
            "portable_fallback_url": "",
            "portable_sha256": digest,
        }

        if args.skip_self_check:
            os.environ["STUDYCHECK_SELF_CHECK_SKIP"] = "1"

        print("\n=== 第一轮：自动更新应下载并预置")
        started = time.time()
        state = auto_updater.run_once(
            current_version="0.0.1",
            fetch_manifest=lambda: manifest,
            prepare=lambda m: actions.prepare_hot_update(m, base=base),
            pending_version=lambda: str(version_manager.read_pending(base).get("version") or ""),
            user_data_dir=user_data,
            now=time.time(),
        )
        elapsed = time.time() - started
        print(f"    阶段={state['stage']} 用时={elapsed:.1f}s")

        failures += not check(state["stage"] == auto_updater.STAGE_READY, "阶段应为 ready", state.get("message", ""))

        # 便携包把 exe 放在 system/ 下，用 register_version 同一个查找器，别写死路径
        registered_dir = version_manager.version_dir(base, version)
        exe = version_manager._find_exe(registered_dir)
        failures += not check(exe is not None and exe.is_file(), f"版本目录落地 StudyCheck.exe（{version}）",
                              "在 " + str(registered_dir) + " 下没找到可执行文件")

        pending = version_manager.read_pending(base)
        failures += not check(bool(pending.get("ok")) and pending.get("version") == version,
                              "pending.json 已写 ok=true", json.dumps(pending, ensure_ascii=False)[:200])

        current = version_manager.read_current(base)
        failures += not check(not current.get("version"), "current.json 未被激活（运行中不改指针）",
                              json.dumps(current, ensure_ascii=False)[:200])

        print("\n=== 第二轮：同版本已就绪，不应重新下载")
        server.shutdown()
        server.server_close()
        server = None
        second = auto_updater.run_once(
            current_version="0.0.1",
            fetch_manifest=lambda: manifest,
            prepare=lambda m: (_ for _ in ()).throw(AssertionError("不该再下载")),
            pending_version=lambda: str(version_manager.read_pending(base).get("version") or ""),
            user_data_dir=user_data,
            now=time.time() + 7 * 3600,  # 越过 6 小时检查间隔
        )
        failures += not check(second["stage"] == auto_updater.STAGE_READY, "第二轮仍是 ready", second.get("message", ""))
        failures += not check("上次已经下载完成" in str(second.get("message") or ""), "第二轮命中「已下载」分支",
                              str(second.get("message")))

        print("\n=== 状态文案")
        text = auto_updater.describe(second)
        print("    " + text)
        failures += not check(version in text and "下次启动" in text, "文案能说清「哪个版本、何时生效」", text)
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        shutil.rmtree(base, ignore_errors=True)
        shutil.rmtree(user_data, ignore_errors=True)
        os.environ.pop("STUDYCHECK_SELF_CHECK_SKIP", None)

    print("\n==== 汇总 ====")
    if failures:
        print(f"失败 {failures} 项")
        return 1
    print("全部通过（下载→校验→解压→登记→自检→pending，未激活）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
