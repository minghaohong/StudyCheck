#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R1 全功能联调启动器：在隔离目录拉起「真实 0.9.10 源码」的本地服务。

与 main() 的差别只有两点（都是测试需要，不是行为改变）：
  1. 会话令牌固定为已知值，允许外部驱动全部业务端点（真实 UI 从地址栏拿到）；
  2. 不创建 webview/Edge 窗口，服务线程常驻直到被 kill。

数据目录 = 本文件所在包根的 user_data/（隔离副本，绝不指向开发者的 03_前端）。
端口写入 _test_port.txt，供驱动脚本读取。
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

PKG = Path(__file__).resolve().parent
sys.path.insert(0, str(PKG))

SESSION_TOKEN = "e2e-fixed-session-token-0910"

import web_desktop_app as wda  # noqa: E402
from storage import submission_store  # noqa: E402
from workflows import runtime_context  # noqa: E402


def main() -> None:
    for d in ("config", "data", "downloads", "reports", "logs", "runtime", "imports"):
        (PKG / "user_data" / d).mkdir(parents=True, exist_ok=True)

    startup = wda.startup_storage_check.ensure_startup_storage_ready()
    print("storage_check:", startup)
    # 与 main() 相同：先升级保留的旧库，再接收任何自检任务
    submission_store.init_db(runtime_context.DB_PATH, runtime_context.ensure_dirs)

    server = wda.ThreadingHTTPServer(("127.0.0.1", 0), wda.StudyCheckHandler)
    server.session_token = SESSION_TOKEN  # 唯一差别：令牌已知
    port = int(server.server_address[1])
    server.playback = None  # 打开视频页不在本轮范围；open_course_item 会得到明确错误
    threading.Thread(target=server.serve_forever, daemon=True).start()
    wda.start_outbox_worker()

    (PKG / "_test_port.txt").write_text(str(port), encoding="utf-8")
    print(f"READY port={port} db={runtime_context.DB_PATH}")
    sys.stdout.flush()
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
