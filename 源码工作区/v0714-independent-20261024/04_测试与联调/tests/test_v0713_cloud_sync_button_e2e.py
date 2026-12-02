"""v0.7.13 首页「同步云端」按钮端到端验收（C1–C5）。

真实链路
--------
系统 Microsoft Edge（Playwright headless）加载真实 ``03_前端/web_ui_probe``
页面与真实 ``app.js``；后端是**本地 127.0.0.1 随机端口**的 HTTP stub
（同一进程既服务静态资源，又实现 ``/api/state``、``/api/jobs/<id>`` 与五个
同步端点）。**不连接任何真实云端，不写真实 ``03_前端/user_data``**：每个用例
使用 ``tmp_path`` 下的独立 user_data，本地数据文件由 stub 显式落盘并哈希。

覆盖
----
- C1 全接口成功：五个同步接口按序各调一次 → 任务/提醒/待补交/提交状态/教师评分
  刷新后在 DOM 可见，按钮恢复；
- C2 部分失败：2 个接口 500 → 弹窗列出失败项、成功项仍生效、本地数据不丢；
  追加「全部接口失败」轮：本地数据文件哈希不变（云端失败不删本地数据）；
- C3 无身份：启动时自动打开身份窗口且不发任何同步请求；手动清空身份后点击
  按钮 → 只打开身份窗口、0 请求；
- C4 连续两次点击：只产生一轮同步（五个 POST 各 1 次、5 个 job、无并发重复）；
- C5 同步中：按钮 disabled + ``syncing`` 类 + 「同步中」文案；结束后恢复原状。

运行（py314-test 与系统 Python 3.14 都带有 playwright）::

    cd 04_测试与联调
    C:\\Users\\hong2\\.workbuddy\\binaries\\python\\envs\\py314-test\\Scripts\\python.exe ^
        -m pytest tests/test_v0713_cloud_sync_button_e2e.py -q

证据输出：``tmp\\qa-sync\\evidence``（截图 + 每个用例的请求日志 JSON）。
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import threading
import time
import urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
ASSET_DIR = CLIENT_ROOT / "web_ui_probe"
EVIDENCE_DIR = Path(
    os.environ.get(
        "QASYNC_EVIDENCE_DIR",
        r"C:\Users\hong2\Documents\deepseek-harness\default-workspace\tmp\qa-sync\evidence",
    )
)

# 按钮按此顺序调用；所有断言共用这一份真源。
SYNC_ENDPOINTS = (
    "/api/profile/sync",
    "/api/assignments/sync",
    "/api/cloud/retry-pending",
    "/api/cloud/status",
    "/api/reminders",
)

SYNC_POST_SET = frozenset(SYNC_ENDPOINTS)

# FakeBackend 向页面报告的应用版本号。版本号只写在这里一处：
# state_payload 里的 "app.version" 与下方 BrowserEnv 的 localStorage 预置脚本
# 都引用本常量，三处同源。预置脚本把同一版本写进 localStorage 的
# studycheckRepairScanVersion（见 app.js 的 REPAIR_SCAN_KEY），使页面加载后
# 2.5 秒的 autoScanAfterUpdate 提前返回、不再发出 POST /api/repair/scan——
# 否则该一次性自动体检会与 C3 的 reset_log→断言窗口竞态，导致间歇性失败
# （2026-12-02 调查与本修复证据：docs/evidence/SC-03/c3-fix-a-20261203.md）。
# 代价：E2E 不再覆盖“版本首次打开自动体检”这一触发，该触发另有覆盖：
# 源码工作区/v0714-independent-20261024/03_前端/tools/e2e_http_probe.py STEP 8b。
FAKE_APP_VERSION = "0.7.13"

pw_sync = pytest.importorskip(
    "playwright.sync_api",
    reason="需要 playwright；本机 py314-test 与系统 Python 3.14 已安装",
)


# ---------------------------------------------------------------------------
# 浏览器 / 静态资源
# ---------------------------------------------------------------------------
def _edge_path() -> Path:
    candidates = (
        Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("PROGRAMFILES", "")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Edge/Application/msedge.exe",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    pytest.skip("测试机未安装 Microsoft Edge，无法执行真实浏览器 E2E")


def _initial_store(identity_empty: bool = False) -> dict:
    """stub 的「本地数据」，同时是 /api/state 的数据源。"""
    return {
        "profile": {
            "student_name": "" if identity_empty else "E2E 学生",
            "school_name": "" if identity_empty else "E2E 学校",
        },
        "course": {
            "title": "【E2E】课程册",
            "markdown_path": "",
            "percent": 40,
            "completed_count": 2,
            "total_count": 5,
            "watch_seconds": 600,
        },
        "results": [
            {
                "id": "r-1",
                "submission_id": "s-1",
                "assignment_name": "【E2E】作业一",
                "summary": "本地已有自查结果",
                "check_status": "passed",
                "passed": True,
                "status": "self_check_passed",
                "cloud_status": "submitted",
                "updated_at": "2026-10-23 20:00",
            }
        ],
        "assignments": [],
        "sync_queue": {"pending_count": 2},
    }


class FakeBackend:
    """本地 HTTP 假后端：记录请求、注入失败、维护本地数据文件。"""

    def __init__(self, user_data_dir: Path, identity_empty: bool = False) -> None:
        self.user_data_dir = user_data_dir
        self.user_data_dir.mkdir(parents=True, exist_ok=True)
        self.local_data_path = user_data_dir / "local_data.json"
        self._lock = threading.Lock()
        self._requests: list[dict] = []
        self._fail: dict[str, int] = {}
        self._job_delay: dict[str, float] = {}
        self._jobs: dict[str, dict] = {}
        self._job_seq = 0
        self._inflight: dict[str, int] = {}
        self._max_inflight: dict[str, int] = {}
        self._store = _initial_store(identity_empty)
        self._assignment_added = False
        self._teacher_applied = False
        self.write_store()

    # -------- 本地数据文件 --------
    def write_store(self) -> None:
        self.local_data_path.write_text(
            json.dumps(self._store, ensure_ascii=False, sort_keys=True, indent=2),
            encoding="utf-8",
        )

    def store_snapshot(self) -> dict:
        return copy.deepcopy(self._store)

    def store_hash(self) -> str:
        return hashlib.sha256(self.local_data_path.read_bytes()).hexdigest()

    # -------- 请求记录 --------
    def note(self, method: str, path: str, status: int, job_id: str | None = None) -> None:
        with self._lock:
            self._requests.append(
                {
                    "method": method,
                    "path": path,
                    "status": status,
                    "at": round(time.monotonic(), 4),
                    "job_id": job_id,
                }
            )

    def requests(self) -> list[dict]:
        with self._lock:
            return [dict(item) for item in self._requests]

    def count(self, method: str, path: str) -> int:
        return sum(1 for item in self.requests() if item["method"] == method and item["path"] == path)

    def sync_post_paths(self) -> list[str]:
        return [item["path"] for item in self.requests() if item["method"] == "POST" and item["path"] in SYNC_POST_SET]

    def job_ids(self, route: str | None = None) -> list[str]:
        """本轮（reset_log 之后）由 POST 记录反推的 job id，避免把启动期 job 计入。"""
        return [
            str(item["job_id"])
            for item in self.requests()
            if item["method"] == "POST" and item.get("job_id") and (route is None or item["path"] == route)
        ]

    def max_inflight(self, route: str) -> int:
        with self._lock:
            return self._max_inflight.get(route, 0)

    def last_request_age(self) -> float | None:
        with self._lock:
            if not self._requests:
                return None
            return time.monotonic() - self._requests[-1]["at"]

    def reset_log(self) -> None:
        with self._lock:
            self._requests.clear()

    # -------- 失败 / 延迟注入 --------
    def fail(self, route: str, status: int = 500) -> None:
        self._fail[route] = status

    def clear_failures(self) -> None:
        self._fail.clear()

    def set_job_delay(self, route: str, seconds: float) -> None:
        self._job_delay[route] = seconds

    # -------- HTTP 分发 --------
    def handle(self, handler: SimpleHTTPRequestHandler, method: str) -> None:
        route = urllib.parse.urlparse(handler.path).path
        with self._lock:
            self._inflight[route] = self._inflight.get(route, 0) + 1
            self._max_inflight[route] = max(self._max_inflight.get(route, 0), self._inflight[route])
        try:
            status, payload, job_id = self._dispatch(method, route)
        finally:
            with self._lock:
                self._inflight[route] = max(0, self._inflight.get(route, 0) - 1)
        self.note(method, route, status, job_id)
        handler._reply(payload, status)  # type: ignore[attr-defined]

    def _dispatch(self, method: str, route: str) -> tuple[int, dict, str | None]:
        if method == "POST" and route == "/api/plan/sync":
            return 200, {"ok": True, "result": {"items": [], "new_batches": []}}, None
        if method == "POST" and route == "/api/schedule/status":
            return 200, {"ok": True, "result": {"has_confirmed": False, "needs_upload": False}}, None
        if method == "GET" and route == "/api/state":
            return 200, {"ok": True, "data": self.state_payload()}, None
        if method == "GET" and route.startswith("/api/jobs/"):
            job_id = route.rsplit("/", 1)[-1]
            with self._lock:
                job = self._jobs.get(job_id)
            if not job:
                return 404, {"ok": False, "error": f"未知任务 {job_id}"}, None
            if time.monotonic() < job["complete_at"]:
                return 200, {"ok": True, "job": {"status": "running", "message": "正在同步……"}}, None
            return 200, {"ok": True, "job": {"status": "completed", "message": "完成", "result": job["result"]}}, None
        if method == "POST" and route in SYNC_POST_SET:
            fail_status = self._fail.get(route)
            if fail_status:
                return fail_status, {"ok": False, "error": f"E2E 注入失败 {route}"}, None
            with self._lock:
                self._job_seq += 1
                job_id = f"job-{self._job_seq}"
                delay = self._job_delay.get(route, 0.0)
                result = self._apply_success(route)
                self._jobs[job_id] = {
                    "route": route,
                    "complete_at": time.monotonic() + delay,
                    "result": result,
                }
            return 200, {"ok": True, "job_id": job_id}, job_id
        return 404, {"ok": False, "error": f"未知接口 {route}"}, None

    def state_payload(self) -> dict:
        store = copy.deepcopy(self._store)
        return {
            "profile": store["profile"],
            "course": {**store["course"], "items": [], "days": []},
            "results": store["results"],
            "assignments": store["assignments"],
            "sync_queue": store["sync_queue"],
            "app": {"version": FAKE_APP_VERSION},
            "study_activity": {"days": [], "total_days": 0, "streak_days": 0},
            "task_config": {},
        }

    def _apply_success(self, route: str) -> dict:
        """同步成功时更新「本地数据」（模拟本地业务层把云端结果落盘）。"""
        if route == "/api/profile/sync":
            return {"ok": True}
        if route == "/api/assignments/sync":
            if not self._assignment_added:
                self._assignment_added = True
                self._store["assignments"].append(
                    {
                        "assignment_id": "a-e2e",
                        "title": "【E2E】老师新任务",
                        "task_version": 1,
                        "status": "published",
                        "priority": 70,
                        "opens_at": "2026-10-20T00:00:00",
                        "deadline_at": "2026-12-31T23:59:59",
                        "estimated_minutes": 30,
                        "local_path": "",
                        "groups": [],
                    }
                )
                self.write_store()
            return {"ok": True, "new_assignments": [], "errors": []}
        if route == "/api/cloud/retry-pending":
            self._store["sync_queue"]["pending_count"] = 0
            self.write_store()
            return {"ok": True, "processed": 2}
        if route == "/api/cloud/status":
            if not self._teacher_applied:
                self._teacher_applied = True
                self._store["results"][0].update(
                    {
                        "teacher_status": "approved",
                        "teacher_note": "E2E 教师评语：结构清晰",
                        "teacher_score": 88,
                        "final_score": 88,
                        "teacher_reviewer": "E2E 老师",
                        "teacher_updated_at": "2026-10-23 20:30",
                    }
                )
                self.write_store()
            return {
                "items": [
                    {
                        "submission_id": "s-1",
                        "cloud_status": "submitted",
                        "teacher_status": "approved",
                        "teacher_note": "E2E 教师评语：结构清晰",
                        "teacher_score": 88,
                        "final_score": 88,
                        "teacher_reviewer": "E2E 老师",
                        "teacher_updated_at": "2026-10-23 20:30",
                    }
                ]
            }
        if route == "/api/reminders":
            return {
                "ok": True,
                "date": "2026-10-23",
                "notifications": [{"notification_id": "n-1", "message": "老师提醒：请提交 day01 作业"}],
                "missing_assignments": [{"assignment_name": "【E2E】待补交作业"}],
            }
        raise AssertionError(f"未配置成功行为的接口：{route}")


def _make_handler(backend: FakeBackend, asset_dir: Path):
    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(asset_dir), **kwargs)

        def log_message(self, *_args):  # 静默
            return

        def _reply(self, payload: dict, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if urllib.parse.urlparse(self.path).path.startswith("/api/"):
                backend.handle(self, "GET")
                return
            super().do_GET()

        def do_POST(self) -> None:
            if urllib.parse.urlparse(self.path).path.startswith("/api/"):
                backend.handle(self, "POST")
                return
            self._reply({"ok": False, "error": "not found"}, 404)

    return Handler


# ---------------------------------------------------------------------------
# 浏览器环境
# ---------------------------------------------------------------------------
class BrowserEnv:
    def __init__(self, tmp_root: Path, identity_empty: bool = False) -> None:
        self.backend = FakeBackend(tmp_root / "user_data", identity_empty=identity_empty)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(self.backend, ASSET_DIR))
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.page_errors: list[str] = []
        self._playwright = pw_sync.sync_playwright().start()
        self.browser = self._playwright.chromium.launch(
            headless=True, executable_path=str(_edge_path())
        )
        self.page = self.browser.new_page(viewport={"width": 1440, "height": 1000})
        # 修复 A：导航前预置 localStorage。add_init_script 在 app.js 执行前运行，
        # 且对本页每次导航都生效；2.5 秒后 autoScanAfterUpdate 读到已见版本即返回。
        # 注意：脚本必须用立即执行函数（或裸语句）——裸箭头函数只会被求值、不会
        # 被调用，预置不生效（2026-12-03 MING 实测：三种形式逐一验证）。
        self.page.add_init_script(
            "(function () { try { localStorage.setItem('studycheckRepairScanVersion', '%s'); }"
            " catch (e) {} })();" % FAKE_APP_VERSION
        )
        self.page.on("pageerror", lambda exc: self.page_errors.append(str(exc)))
        self.page.goto(
            f"http://127.0.0.1:{self.server.server_port}/index.html?session=e2e",
            wait_until="load",
        )

    def close(self) -> None:
        try:
            self.browser.close()
        finally:
            try:
                self._playwright.stop()
            finally:
                self.server.shutdown()
                self.server.server_close()
                self.thread.join(timeout=5)


@pytest.fixture()
def env_factory(tmp_path):
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    created: list[BrowserEnv] = []

    def _make(identity_empty: bool = False) -> BrowserEnv:
        env = BrowserEnv(tmp_path, identity_empty=identity_empty)
        created.append(env)
        return env

    yield _make
    for env in created:
        env.close()


# ---------------------------------------------------------------------------
# 断言小工具
# ---------------------------------------------------------------------------
def wait_until(predicate, timeout: float = 30.0, interval: float = 0.05, message: str = ""):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(interval)
    raise AssertionError(message or "等待条件超时")


def wait_quiet(backend: FakeBackend, quiet: float = 1.0, timeout: float = 30.0) -> None:
    def _idle() -> bool:
        age = backend.last_request_age()
        return age is not None and age >= quiet

    wait_until(_idle, timeout=timeout, message="请求未在预期时间内停止（仍有后台请求）")


def close_open_dialogs(page) -> None:
    page.evaluate(
        "() => document.querySelectorAll('dialog[open]').forEach(d => { try { d.close(); } catch (e) {} })"
    )


def settle_boot(page, backend: FakeBackend, expect_sync: bool = True) -> None:
    if expect_sync:
        wait_until(lambda: backend.count("POST", "/api/profile/sync") >= 1, message="启动期未触发身份同步")
        wait_until(lambda: backend.count("POST", "/api/assignments/sync") >= 1, message="启动期未触发任务同步")
        wait_until(lambda: backend.count("POST", "/api/reminders") >= 1, message="启动期未触发提醒同步")
    else:
        wait_until(lambda: backend.count("GET", "/api/state") >= 1, message="页面未读取 /api/state")
    wait_quiet(backend, 1.2)
    close_open_dialogs(page)


def click_sync(page) -> None:
    close_open_dialogs(page)
    page.click("#cloudSyncButton")


def toast_text(page) -> str:
    return (page.locator("#toast").text_content() or "").strip()


def dialog_state(page) -> dict:
    return page.evaluate(
        """() => {
          const d = document.querySelector('#infoDialog');
          return {
            open: !!d.open,
            title: document.querySelector('#infoDialogTitle').textContent.trim(),
            content: document.querySelector('#infoDialogContent').textContent.trim(),
          };
        }"""
    )


def identity_open(page) -> bool:
    return bool(page.evaluate("() => document.querySelector('#identityDialog').open"))


def install_dialog_recorder(page) -> None:
    """记录本次会话里真正弹出过的提示框。

    提醒弹窗是「弹一次、关闭后不再重复弹」的产品行为，而测试里多处会主动
    ``close_open_dialogs``。所以不能到最后再去读 ``dialog.open``（那时早关了），
    而要在打开的那一刻留痕 —— 这样既保留「弹窗出现过」的行为断言，也不受
    关闭时机影响。
    """
    page.evaluate(
        """() => {
          window.__dialogLog = [];
          const record = () => {
            const d = document.querySelector('#infoDialog');
            if (!d || !d.open) return;
            const title = (document.querySelector('#infoDialogTitle')?.textContent || '').trim();
            const content = (document.querySelector('#infoDialogContent')?.textContent || '').trim();
            if (!title) return;
            const seen = window.__dialogLog.some(x => x.title === title && x.content === content);
            if (!seen) window.__dialogLog.push({title, content});
          };
          window.__dialogObserver && window.__dialogObserver.disconnect();
          window.__dialogObserver = new MutationObserver(record);
          window.__dialogObserver.observe(document.body, {
            subtree: true, childList: true, attributes: true, attributeFilter: ['open']
          });
          record();
        }"""
    )


def dialog_log(page) -> list[dict]:
    return list(page.evaluate("() => window.__dialogLog || []"))


def button_state(page) -> dict:
    return page.evaluate(
        """() => {
          const b = document.querySelector('#cloudSyncButton');
          return {disabled: b.disabled, syncing: b.classList.contains('syncing'), html: b.innerHTML};
        }"""
    )


def body_text(page) -> str:
    return page.evaluate("() => document.body.innerText")


def container_text(page, selector: str) -> str:
    """容器内全部文本（不依赖当前激活标签页，innerText 会漏掉未显示视图）。"""
    return page.evaluate(
        "selector => { const el = document.querySelector(selector); return el ? el.textContent : ''; }",
        selector,
    )


def wait_round_finished(page, backend: FakeBackend, expect_title: str | None = None) -> None:
    if expect_title:
        wait_until(
            lambda: expect_title in dialog_state(page)["title"],
            timeout=40,
            message=f"未出现预期弹窗标题：{expect_title}",
        )
    else:
        wait_until(
            lambda: "云端同步" in toast_text(page) or "部分完成" in dialog_state(page)["title"],
            timeout=40,
            message="同步轮次未结束",
        )
    wait_quiet(backend, 1.2)


def _dump(backend: FakeBackend, env: BrowserEnv, name: str) -> None:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    (EVIDENCE_DIR / f"{name}-requests.json").write_text(
        json.dumps(
            {
                "requests": backend.requests(),
                "page_errors": env.page_errors,
                "local_data_sha256": backend.store_hash(),
                "store": backend.store_snapshot(),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


# ---------------------------------------------------------------------------
# C1 全接口成功
# ---------------------------------------------------------------------------
def test_c1_all_sync_calls_succeed_and_refresh_ui(env_factory):
    env = env_factory()
    backend, page = env.backend, env.page
    install_dialog_recorder(page)
    settle_boot(page, backend)
    assert backend.count("POST", "/api/profile/sync") >= 1  # 启动期同步已发生
    backend.reset_log()

    click_sync(page)
    wait_round_finished(page, backend)

    # 1) 调用顺序：五个同步接口严格按序、各一次
    assert backend.sync_post_paths() == list(SYNC_ENDPOINTS), backend.sync_post_paths()
    assert backend.count("POST", "/api/plan/sync") == 1
    assert backend.count("POST", "/api/schedule/status") >= 1  # 同步后课表页会刷新本地状态
    for route in SYNC_ENDPOINTS:
        assert len(backend.job_ids(route)) == 1, f"{route} 期望 1 个 job，实际 {backend.job_ids(route)}"
    # 2) 每一轮结束后都会刷新 /api/state（任务同步后 / 补交后 / 最后统一刷新）
    assert backend.count("GET", "/api/state") >= 3, backend.requests()

    # 3) UI 可见：成功提示 + 老师任务 + 待补交徽标 + 教师评分 + 提醒弹窗
    assert "云端同步完成" in toast_text(page), toast_text(page)
    task_text = container_text(page, "#taskCenterList")
    result_text = container_text(page, "#resultList")
    assert "【E2E】老师新任务" in task_text, "任务中心未显示同步来的老师任务"
    assert page.evaluate("() => document.querySelector('#offlineQueueBadge').textContent.trim()") == "离线队列 0"
    assert "E2E 教师评语：结构清晰" in result_text, "结果区未显示教师评语"
    assert "确认通过" in result_text, "结果区未显示教师结论"
    status_overview = container_text(page, "#statusOverview")
    assert "云端已收件" in status_overview, status_overview
    # 提醒弹窗：断言「确实弹出过，且标题/内容指向具体作业」，而不是弹完被关掉后读 open。
    reminders = [item for item in dialog_log(page) if "提醒" in item["title"]]
    assert reminders, dialog_log(page)
    assert "老师发来作业提醒" in reminders[-1]["title"], reminders[-1]
    assert "day01" in reminders[-1]["content"], reminders[-1]
    assert "老师提醒：请提交 day01 作业" in reminders[-1]["content"], reminders[-1]

    # 4) 按钮恢复（C5 的收尾断言）
    state = button_state(page)
    assert state["disabled"] is False and state["syncing"] is False
    assert "同步中" not in state["html"]

    page.screenshot(path=str(EVIDENCE_DIR / "c1_success.png"))
    _dump(backend, env, "c1_success")
    assert env.page_errors == [], env.page_errors


# ---------------------------------------------------------------------------
# C2 部分失败 + 本地数据不丢
# ---------------------------------------------------------------------------
def test_c2_partial_failure_lists_items_and_keeps_local_data(env_factory):
    env = env_factory()
    backend, page = env.backend, env.page
    settle_boot(page, backend)
    before = backend.store_snapshot()
    before_ids = {row["id"] for row in before["results"]}
    backend.reset_log()

    # 身份 + 提醒失败；任务/补交/评分成功
    backend.fail("/api/profile/sync")
    backend.fail("/api/reminders")
    click_sync(page)
    wait_round_finished(page, backend, expect_title="云端同步部分完成")

    info = dialog_state(page)
    assert "身份：" in info["content"] and "/api/profile/sync" in info["content"], info["content"]
    assert "提醒：" in info["content"], info["content"]

    # 成功项仍生效
    assert "【E2E】老师新任务" in container_text(page, "#taskCenterList")
    assert page.evaluate("() => document.querySelector('#offlineQueueBadge').textContent.trim()") == "离线队列 0"
    assert "E2E 教师评语：结构清晰" in container_text(page, "#resultList")

    # 本地数据没有被删除/回退：旧结果、课程信息仍在
    after = backend.store_snapshot()
    assert {row["id"] for row in after["results"]} >= before_ids
    assert after["course"] == before["course"]
    assert any(item["assignment_id"] == "a-e2e" for item in after["assignments"])

    page.screenshot(path=str(EVIDENCE_DIR / "c2_partial_failure.png"))
    _dump(backend, env, "c2_partial_failure")

    # 追加：全部五个接口都失败时，本地数据文件字节级不变（云端失败不删本地数据）
    close_open_dialogs(page)
    backend.fail("/api/assignments/sync")
    backend.fail("/api/cloud/retry-pending")
    backend.fail("/api/cloud/status")
    backend.reset_log()
    hash_before = backend.store_hash()
    store_before_all_fail = backend.store_snapshot()
    click_sync(page)
    wait_round_finished(page, backend, expect_title="云端同步部分完成")

    info = dialog_state(page)
    assert "身份：" in info["content"] and "任务：" in info["content"] and "提醒：" in info["content"], info["content"]
    # 任务失败必须透出真实原因（接口名/报错），不能再只剩笼统的「任务：同步失败」。
    assert "/api/assignments/sync" in info["content"], info["content"]
    hash_after = backend.store_hash()
    assert hash_after == hash_before, "云端全部失败后本地数据文件被修改（应保持不变）"
    assert backend.store_snapshot() == store_before_all_fail, "云端全部失败后本地数据结构发生变化"
    # 本地数据仍显示在 UI：课程与既有结果都还在
    assert "【E2E】课程册" in container_text(page, "#courseTitle")
    assert "【E2E】作业一" in container_text(page, "#resultList")

    page.screenshot(path=str(EVIDENCE_DIR / "c2_all_failed_local_data_kept.png"))
    _dump(backend, env, "c2_all_failed")

    # 已知行为差异：补交/评分失败被 app.js 静默吞掉，不会出现在失败清单里
    assert "补交：" not in info["content"]
    assert "评分：" not in info["content"]


# ---------------------------------------------------------------------------
# C3 无身份
# ---------------------------------------------------------------------------
def test_c3_boot_without_identity_opens_dialog_and_sends_no_sync(env_factory):
    env = env_factory(identity_empty=True)
    backend, page = env.backend, env.page
    wait_until(lambda: backend.count("GET", "/api/state") >= 1, message="页面未读取 /api/state")
    wait_until(lambda: identity_open(page), timeout=10, message="无身份时未自动打开身份窗口")
    wait_quiet(backend, 0.8)

    for route in SYNC_ENDPOINTS:
        assert backend.count("POST", route) == 0, f"无身份时不应调用 {route}"
    assert page.evaluate("() => document.querySelector('#identityCancelButton').hidden") is True

    page.screenshot(path=str(EVIDENCE_DIR / "c3_boot_no_identity.png"))
    _dump(backend, env, "c3_boot_no_identity")


def test_c3_click_without_identity_opens_dialog_without_requests(env_factory):
    env = env_factory()
    backend, page = env.backend, env.page
    settle_boot(page, backend)
    close_open_dialogs(page)
    # 模拟用户把身份清空后点同步
    page.evaluate("() => { currentData.profile.student_name = ''; currentData.profile.school_name = ''; }")
    backend.reset_log()
    page.click("#cloudSyncButton")
    wait_until(lambda: identity_open(page), timeout=10, message="点击后未打开身份窗口")
    assert "请先确认姓名和学校" in toast_text(page), toast_text(page)
    assert backend.requests() == [], f"无身份时不应发出任何请求，实际：{backend.requests()}"

    page.screenshot(path=str(EVIDENCE_DIR / "c3_click_no_identity.png"))
    _dump(backend, env, "c3_click_no_identity")


# ---------------------------------------------------------------------------
# C4 连续点击不产生并发重复同步
# ---------------------------------------------------------------------------
def test_c4_double_click_triggers_single_round(env_factory):
    env = env_factory()
    backend, page = env.backend, env.page
    settle_boot(page, backend)
    backend.reset_log()

    # 同一个事件循环内连点两次，第二次必须被 disabled 守卫拦住
    page.evaluate(
        "() => { const b = document.querySelector('#cloudSyncButton'); b.click(); b.click(); }"
    )
    wait_round_finished(page, backend)

    assert backend.sync_post_paths() == list(SYNC_ENDPOINTS), backend.sync_post_paths()
    for route in SYNC_ENDPOINTS:
        assert backend.count("POST", route) == 1, f"{route} 被重复调用：{backend.count('POST', route)}"
        assert backend.max_inflight(route) == 1, f"{route} 出现并发重复请求"
    assert len(backend.job_ids()) == len(SYNC_ENDPOINTS), backend.job_ids()
    assert "云端同步完成" in toast_text(page)

    page.screenshot(path=str(EVIDENCE_DIR / "c4_double_click.png"))
    _dump(backend, env, "c4_double_click")


# ---------------------------------------------------------------------------
# C5 同步中状态与结束恢复
# ---------------------------------------------------------------------------
def test_c5_button_spins_and_restores(env_factory):
    env = env_factory()
    backend, page = env.backend, env.page
    settle_boot(page, backend)
    close_open_dialogs(page)
    original = button_state(page)
    assert original["disabled"] is False and original["syncing"] is False

    backend.reset_log()
    backend.set_job_delay("/api/profile/sync", 3.0)
    page.click("#cloudSyncButton")

    wait_until(
        lambda: button_state(page)["disabled"] is True,
        timeout=5,
        message="点击后按钮未立即禁用",
    )
    mid = button_state(page)
    assert mid["syncing"] is True, "同步中缺少 syncing 旋转样式类"
    assert "同步中" in mid["html"], mid["html"]
    page.screenshot(path=str(EVIDENCE_DIR / "c5_syncing.png"))

    wait_until(
        lambda: button_state(page)["disabled"] is False,
        timeout=60,
        message="同步结束后按钮未恢复",
    )
    final = button_state(page)
    assert final["syncing"] is False, "结束后 syncing 类未移除"
    assert final["html"] == original["html"], "按钮文案未恢复原状"
    page.screenshot(path=str(EVIDENCE_DIR / "c5_restored.png"))
    _dump(backend, env, "c5_spin_restore")
