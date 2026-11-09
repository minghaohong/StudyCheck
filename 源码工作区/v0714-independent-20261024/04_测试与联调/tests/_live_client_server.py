"""真实学生端服务的启动器（供端到端测试用，不参与 pytest 收集）。

做两件事：

1. 按环境变量 ``STUDYCHECK_USER_DATA_DIR`` 指向的临时目录启动真实
   ``web_desktop_app.StudyCheckHandler``，**不打开窗口**；
2. 把监听端口打到 stdout 第一行，测试进程读走后再继续跑。

这样跑的是真实路由、真实业务代码，而不是替换成 stub。
"""

from __future__ import annotations

import json
import os
import sys
from http.server import ThreadingHTTPServer
from pathlib import Path


def main() -> int:
    client_root = os.environ.get("SC_CLIENT_ROOT", "").strip()
    if client_root:
        sys.path.insert(0, client_root)
    token = os.environ.get("SC_SESSION_TOKEN", "live-ui-token")
    user_data = os.environ.get("STUDYCHECK_USER_DATA_DIR", "").strip()
    if not user_data:
        print("missing STUDYCHECK_USER_DATA_DIR", file=sys.stderr)
        return 2
    Path(user_data).mkdir(parents=True, exist_ok=True)

    import web_desktop_app  # noqa: E402

    # 允许测试预置一份「升级已完成」的摘要，用来验证首次引导文案。
    preset = os.environ.get("SC_FIRST_RUN_PRESET", "").strip()
    if preset:
        data_dir = Path(user_data) / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        (data_dir / "first_run_state.json").write_text(preset, encoding="utf-8")

    server = ThreadingHTTPServer(("127.0.0.1", 0), web_desktop_app.StudyCheckHandler)
    server.session_token = token  # type: ignore[attr-defined]
    server.daemon_threads = True
    print(json.dumps({"port": server.server_address[1], "token": token}), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
