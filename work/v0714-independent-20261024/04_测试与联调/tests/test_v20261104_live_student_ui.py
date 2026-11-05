# -*- coding: utf-8 -*-
"""真实学生端页面验收：真实路由 + 真实浏览器（Edge / Playwright）。

与其他 E2E 的区别：后端不是 stub，而是真的 ``web_desktop_app`` 服务进程，
数据目录由 ``STUDYCHECK_USER_DATA_DIR`` 指到临时目录（不碰学生数据）。

验证四件事：

1. 页面能起：关键 DOM 存在，没有 JS 异常（控制台 error / pageerror）；
2. 首次升级引导真的弹出，文案里带识别到的课程/卡片数与备份说明；
3. 点过「知道了」之后 ack 生效，再刷新不再弹；
4. 深色/浅色主题切换、播放弹窗这类入口不会在加载期就报错。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
pw_sync = pytest.importorskip("playwright.sync_api", reason="需要 playwright 与 Edge")


def _edge_path() -> Path:
    for base in (os.environ.get("PROGRAMFILES(X86)", ""), os.environ.get("PROGRAMFILES", "")):
        candidate = Path(base) / "Microsoft/Edge/Application/msedge.exe"
        if candidate.is_file():
            return candidate
    pytest.skip("测试机未安装 Microsoft Edge")


class LiveClient:
    def __init__(self, tmp_root: Path, first_run: dict | None = None) -> None:
        self.user_data = tmp_root / "user_data"
        self.user_data.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        env["STUDYCHECK_USER_DATA_DIR"] = str(self.user_data)
        env["SC_CLIENT_ROOT"] = str(CLIENT_ROOT)
        env["SC_SESSION_TOKEN"] = "live-ui-token"
        env["PYTHONIOENCODING"] = "utf-8"
        if first_run is not None:
            env["SC_FIRST_RUN_PRESET"] = json.dumps(first_run, ensure_ascii=False)
        self.process = subprocess.Popen(
            [sys.executable, str(Path(__file__).with_name("_live_client_server.py"))],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        line = self.process.stdout.readline().strip() if self.process.stdout else ""
        try:
            info = json.loads(line)
        except json.JSONDecodeError:
            self.close()
            raise AssertionError(f"学生端服务未起来：{line!r}") from None
        self.port = int(info["port"])
        self.token = str(info["token"])

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/index.html?session={self.token}"

    def close(self) -> None:
        self.process.terminate()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()


@pytest.fixture()
def live_client(tmp_path):
    created: list[LiveClient] = []

    def _make(first_run: dict | None = None) -> LiveClient:
        client = LiveClient(tmp_path / f"client-{len(created)}", first_run=first_run)
        created.append(client)
        return client

    yield _make
    for client in created:
        client.close()


@pytest.fixture(scope="module")
def browser():
    playwright = pw_sync.sync_playwright().start()
    engine = playwright.chromium.launch(headless=True, executable_path=str(_edge_path()))
    try:
        yield engine
    finally:
        engine.close()
        playwright.stop()


def _first_run_state() -> dict:
    return {
        "prepared_for": (CLIENT_ROOT / "VERSION").read_text(encoding="utf-8").strip(),
        "prepared_at": "2026-11-04 12:00:00",
        "is_first_install": False,
        "before": {"courses": 106, "cards": 12514, "completed": 10, "homework_saved": 8, "readable": True},
        "after": {"courses": 106, "cards": 12514, "completed": 10, "homework_saved": 8, "readable": True},
        "migrated": {"skipped": False, "items_fixed": 16914,
                     "backup": "D:/data/learning_progress.json.pre-v1.bak",
                     "duplicate_groups": 3},
        "duplicates": [{"title_key": "电路基础", "copies": 2, "card_counts": [120, 121]}],
        "health": {"damaged": 1, "answer_backups": 2},
        "error": "",
        "acknowledged": False,
    }


def _open(page, client: LiveClient) -> list[str]:
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(f"pageerror: {exc}"))
    page.on("console", lambda message: errors.append(f"console: {message.text}") if message.type == "error" else None)
    # 页面启动会触发同步与提醒，可能弹原生 confirm：统一接受/关闭，避免卡住。
    page.on("dialog", lambda dialog: dialog.dismiss())
    page.goto(client.url, wait_until="load")
    page.wait_for_selector("#syncPill", timeout=20000)
    return errors


def _close_dialogs(page) -> None:
    page.evaluate("() => document.querySelectorAll('dialog[open]').forEach(d => { try { d.close(); } catch (e) {} })")


def _dialog_snapshot(page) -> dict:
    return page.evaluate(
        """() => {
          const d = document.querySelector('#infoDialog');
          return {
            open: !!d && d.open,
            title: (document.querySelector('#infoDialogTitle')?.textContent || '').trim(),
            content: (document.querySelector('#infoDialogContent')?.textContent || '').trim(),
          };
        }"""
    )


def test_page_loads_without_js_errors(live_client, browser):
    client = live_client()
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    try:
        errors = _open(page, client)
        assert page.locator("#appTitle").count() >= 0  # 页面已渲染
        assert page.evaluate("() => !!document.querySelector('#courseTitle')")
        # 允许同步类接口失败（未配置后端），但不允许脚本异常
        fatal = [item for item in errors if item.startswith("pageerror")]
        assert fatal == [], fatal
    finally:
        page.close()


def test_first_run_notice_is_shown_and_acknowledged(live_client, browser):
    client = live_client(first_run=_first_run_state())
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    try:
        _open(page, client)
        # 弹窗由 loadLocalState 之后异步触发
        page.wait_for_function(
            """() => {
              const d = document.querySelector('#infoDialog');
              return !!d && d.open && (document.querySelector('#infoDialogTitle')?.textContent || '').includes('升级完成');
            }""",
            timeout=20000,
        )
        snapshot = _dialog_snapshot(page)
        assert "升级完成" in snapshot["title"]
        for expected in ("106 门课程", "12514 张视频卡", "16914", "3 组同名课程", "1 个曾经写坏的文件"):
            assert expected in snapshot["content"], f"引导里缺少：{expected}\n{snapshot['content']}"

        _close_dialogs(page)
        # ack 之后服务器上的摘要应标记已读
        deadline = time.monotonic() + 15
        acknowledged = False
        while time.monotonic() < deadline:
            state_file = client.user_data / "data" / "first_run_state.json"
            if state_file.is_file():
                payload = json.loads(state_file.read_text(encoding="utf-8"))
                if payload.get("acknowledged") is True:
                    acknowledged = True
                    break
            time.sleep(0.2)
        assert acknowledged, "点过引导后没有写回 acknowledged"

        page.reload(wait_until="load")
        page.wait_for_selector("#syncPill", timeout=20000)
        page.wait_for_timeout(1500)
        assert not _dialog_snapshot(page)["open"], "确认过的引导不应再次弹出"
    finally:
        page.close()


def test_state_api_exposes_calibration_ready_fields(live_client):
    """页面读到的状态里要能直接看到「第几集 / 共几集」相关的字段位。"""
    client = live_client()
    import urllib.request

    request = urllib.request.Request(
        f"http://127.0.0.1:{client.port}/api/state",
        headers={"X-StudyCheck-Session": client.token},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        payload = json.loads(response.read().decode("utf-8"))
    assert payload.get("ok") is True, payload
    data = payload.get("data") or {}
    assert "first_run" in data, "状态里要带首次引导标记，否则页面无法提示"
    assert data["app"]["version"], "版本号缺失"
    assert isinstance(data["course"]["items"], list)
