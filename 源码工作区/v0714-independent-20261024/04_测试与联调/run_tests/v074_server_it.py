# -*- coding: utf-8 -*-
"""v0.7.4 服务端真实 HTTP 联调（真起 gunicorn/runserver，不用 Django TestClient）。

Django 自带的 TestClient 走的是内存通道，绕过了 WSGI、静态文件与中间件里
跟真实部署相关的部分。本脚本用 `manage.py runserver` 起一个真进程，再走
真实 HTTP 验证"上线那一刻会碰到的东西"：

1. `/health/` 返回 200 且 `degraded=false`、迁移与依赖都 ok；
2. 未登录访问教师页 → 302（不是 500）；
3. `/static/css/homework-web.css` 能取到，且含 v0.7.3 的 day-matrix 样式；
4. 端口被占用 / 服务起不来时明确报错，不静默"通过"。

用法：
    python run_tests/v074_server_it.py
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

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

results: list[tuple[bool, str]] = []


def check(ok: bool, label: str) -> None:
    results.append((bool(ok), label))
    print(("  [PASS] " if ok else "  [FAIL] ") + label)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for_server(base: str, timeout: float = 60.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(base + "/health/", timeout=3) as response:
                if response.status == 200:
                    return True
        except (urllib.error.URLError, OSError):
            time.sleep(0.6)
    return False


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """不跟随重定向：否则 302 会被追成登录页的 200，看不出有没有做权限拦截。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirect)


def get(base: str, path: str, timeout: float = 10.0, follow: bool = True):
    request = urllib.request.Request(base + path)
    opener = urllib.request.build_opener() if follow else _NO_REDIRECT_OPENER
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def main() -> int:
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    os.environ["DJANGO_SETTINGS_MODULE"] = "homework_web.settings"
    env = dict(os.environ)
    # 用一份全新的临时库跑：本机开发库可能没迁移过，那样 health 会报 pending，
    # 验出来的不是代码问题而是环境脏。上线前的验收必须是"刚迁移完"的状态。
    temp_dir = Path(tempfile.mkdtemp(prefix="studycheck-it-"))
    env["DJANGO_DATABASE_PATH"] = str(temp_dir / "it.sqlite3")
    env["REVIEW_DATABASE_PATH"] = str(temp_dir / "review_results.db")
    env["SUBMISSION_FILES_DIR"] = str(temp_dir / "submission_files")
    try:
        migrated = subprocess.run(
            [sys.executable, "manage.py", "migrate", "--noinput"],
            cwd=str(WEB_ROOT),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        check(migrated.returncode == 0, "临时库迁移成功（模拟上线后的库状态）")
    finally:
        pass
    process = subprocess.Popen(
        [sys.executable, "manage.py", "runserver", f"127.0.0.1:{port}", "--noreload"],
        cwd=str(WEB_ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        print("A. 服务启动")
        if not wait_for_server(base):
            check(False, "服务在 60 秒内没有就绪")
            return 1
        check(True, f"服务在 {port} 端口就绪")

        print("B. 健康检查")
        status, body = get(base, "/health/")
        check(status == 200, f"/health/ 返回 {status}")
        try:
            payload = json.loads(body.decode("utf-8"))
        except ValueError:
            payload = {}
        check(payload.get("ok") is True, "health ok=true")
        check(payload.get("degraded") is False, "degraded=false（无静默降级）")
        check(payload.get("migrations", {}).get("state") == "ok", "迁移状态 ok")
        check(payload.get("dependencies", {}).get("state") == "ok", "依赖状态 ok")

        print("C. 页面与权限")
        status, _ = get(base, "/teacher/", follow=False)
        check(status == 302, f"教师页未登录必须 302 跳登录（实际 {status}）")
        status, _ = get(base, "/student/", follow=False)
        check(status == 302, f"学生页未登录必须 302 跳登录（实际 {status}）")

        print("D. 静态资源")
        status, body = get(base, "/static/css/homework-web.css")
        check(status == 200, f"样式文件返回 {status}")
        css = body.decode("utf-8", errors="ignore")
        check("day-matrix" in css, "样式含 day-matrix（v0.7.3 学习日矩阵）")
        check("ops-panel--matrix" in css, "样式含矩阵面板类")
    finally:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()

    passed = sum(1 for ok, _ in results if ok)
    failed = len(results) - passed
    print()
    print("=" * 60)
    print(f"服务端真实 HTTP 联调：{passed} 项通过，{failed} 项失败")
    print("全部通过" if failed == 0 else "存在失败项")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
