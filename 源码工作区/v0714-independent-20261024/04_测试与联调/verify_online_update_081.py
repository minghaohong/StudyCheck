# -*- coding: utf-8 -*-
"""线上更新通道实测：用真实公网清单跑一遍「检查更新 → 下载 → 校验 → 解压 → 自检 → 待生效」。

这是上线后的回归工具，不是单元测试：它真的会从 update_manifest.json 指定的
主通道下载便携包（约 148 MB），并在临时目录里完成热更新预置，全程不碰真实
安装目录（通过 STUDYCHECK_APP_BASE 指向临时根）。

用法（在 03_前端 目录下）：
    python ../04_测试与联调/verify_online_update_081.py

输出全部为中文，最后一行是 PASS / FAIL 结论。
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

CLIENT_ROOT = Path(__file__).resolve().parents[1] / "03_前端"
sys.path.insert(0, str(CLIENT_ROOT))

from storage import config_store  # noqa: E402
from workflows import update_check  # noqa: E402
from web_desktop import actions as web_actions  # noqa: E402


def main() -> int:
    base = Path(tempfile.gettempdir()) / "sc-online-update-verify"
    if base.exists():
        shutil.rmtree(base, ignore_errors=True)
    os.environ["STUDYCHECK_APP_BASE"] = str(base)
    print(f"[1/6] 临时安装根：{base}")

    request = update_check.resolve_manifest_url()
    print(f"[2/6] 清单地址：{request.manifest_url}")
    manifest = update_check.fetch_update_manifest(request.manifest_url)
    print(
        f"      本机版本 v{config_store.APP_VERSION} / 线上版本 v{manifest.remote_version}"
        f" / newer={manifest.newer}"
    )
    print(f"      主通道：{manifest.download_url}")
    print(f"      兜底通道：{manifest.fallback_url}")
    if not manifest.portable_urls():
        print("FAIL: 清单没有便携包地址，热更新不可用。")
        return 1
    print(f"      便携包：{manifest.portable_urls()[0]}（{manifest.portable_size_bytes} 字节）")

    payload = {
        "remote_version": manifest.remote_version,
        "download_url": manifest.download_url,
        "fallback_url": manifest.fallback_url,
        "file_name": manifest.file_name,
        "sha256": manifest.sha256,
        "changelog": manifest.changelog,
        "force_update": manifest.force_update,
        "portable_url": manifest.portable_url,
        "portable_fallback_url": manifest.portable_fallback_url,
        "portable_sha256": manifest.portable_sha256,
        "portable_size_bytes": manifest.portable_size_bytes,
    }

    events: list[str] = []
    started = time.time()
    print("[3/6] 开始下载并预置（真实公网，约 148 MB）……")
    try:
        result = web_actions.prepare_hot_update(payload, progress_callback=events.append)
    except Exception as exc:  # noqa: BLE001 - 冒烟脚本要打印真实失败原因
        print(f"FAIL: 热更新预置失败：{type(exc).__name__}: {exc}")
        print("      进度事件：")
        for line in events[-10:]:
            print(f"        - {line}")
        return 1

    elapsed = time.time() - started
    print(f"[4/6] 预置完成，用时 {elapsed:.1f}s")
    for line in events[-6:]:
        print(f"      · {line}")

    # prepare_hot_update 返回的 pending 是 pending.json 的内容（dict），
    # 落盘路径固定在安装根的 pending.json，不要拿返回值去当路径用。
    pending_path = base / "pending.json"
    if not pending_path.exists():
        print(f"FAIL: 没有生成 pending.json（{pending_path}）")
        return 1
    pending = json.loads(pending_path.read_text(encoding="utf-8"))
    print(f"[5/6] pending.json：{json.dumps(pending, ensure_ascii=False)[:300]}")

    checks = {
        "mode=hot": result.get("mode") == "hot",
        "版本一致": str(result.get("version")) == str(manifest.remote_version),
        "exe 存在": Path(result.get("exe", "")).exists(),
        "pending 标记 ok": pending.get("ok") is True,
        "pending 版本一致": str(pending.get("version")) == str(manifest.remote_version),
        "自检通过": "self-check passed" in json.dumps(pending, ensure_ascii=False),
        # 主通道不可用时必须能看到「切换备用下载源」的进度事件，
        # 否则说明只试了一个源就放弃（本轮修的就是这个问题）。
        "多源回落生效": (len(manifest.portable_urls()) == 1)
        or any("切换备用下载源" in line for line in events),
    }
    print("[6/6] 结果核对：")
    for name, ok in checks.items():
        print(f"      {'PASS' if ok else 'FAIL'}  {name}")

    ok_all = all(checks.values())
    print("PASS: 线上热更新链路可用。" if ok_all else "FAIL: 热更新链路存在不通过项。")
    if not ok_all:
        print(f"      版本目录：{base / 'versions'}")
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
