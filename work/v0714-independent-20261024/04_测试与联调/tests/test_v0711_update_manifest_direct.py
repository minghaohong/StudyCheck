"""v0.7.11：检查更新清单也必须直连，不能继承 Windows 系统代理。

背景：``web_desktop/actions.py`` 的更新包下载早已改成空 ``ProxyHandler({})``
直连；但 ``workflows.update_check.fetch_update_manifest()`` 之前仍用
``urllib.request.urlopen``，在 Windows 会读 WinINET 系统代理。学生机开着
127.0.0.1:7897 这类本地代理、而代理没启动或不通时，连"检查更新"都直接失败。

这两个用例锁住：
1. 环境里挂着死代理时，fetch_update_manifest 仍然能取到清单，
   且不再走默认的 ``urllib.request.urlopen``（旧实现会在死代理上卡住/失败）；
2. 它实际使用的 opener 带了显式的空 ``ProxyHandler``（即直连），
   不是系统代理。
"""

from __future__ import annotations

import json
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from tests._layout import client_root

APP_ROOT = client_root()
sys.path.insert(0, str(APP_ROOT))

from web_desktop import actions  # noqa: E402,F401  （fetch_update_manifest 内部会用到它）
from workflows import update_check  # noqa: E402


MANIFEST = {
    "version": "9.9.9",
    "download_url": "https://example.com/StudyCheckSetup-v9.9.9.exe",
    "file_name": "StudyCheckSetup-v9.9.9.exe",
    "sha256": "a" * 64,
    "changelog": "direct-connection manifest",
}
DEAD_PROXY = "http://127.0.0.1:9"


class _ManifestHandler(BaseHTTPRequestHandler):
    """只回一份固定 manifest 的本地 HTTP 服务，模拟公网清单地址。"""

    def do_GET(self) -> None:  # noqa: N802 - http.server 回调名
        body = json.dumps(MANIFEST).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:  # 测试里不要刷屏
        return


@pytest.fixture()
def manifest_url() -> str:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ManifestHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/update_manifest.json"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _poison_with_dead_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    """把环境变量代理指向必然连不上的端口，并去掉 localhost 绕过。"""
    monkeypatch.setenv("http_proxy", DEAD_PROXY)
    monkeypatch.setenv("HTTP_PROXY", DEAD_PROXY)
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)


def test_fetch_update_manifest_works_with_dead_system_proxy(
    monkeypatch: pytest.MonkeyPatch, manifest_url: str
) -> None:
    _poison_with_dead_proxy(monkeypatch)
    # 旧实现走的就是默认 opener（这里把默认 urlopen 打成必失败）：
    # 只有真正复用 actions._update_urlopen 的直连 opener，本用例才可能通过。
    def _forbidden(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("fetch_update_manifest 不能再用默认的 urllib.request.urlopen")

    monkeypatch.setattr(urllib.request, "urlopen", _forbidden)

    manifest = update_check.fetch_update_manifest(manifest_url)

    assert manifest.remote_version == "9.9.9"
    assert manifest.changelog == "direct-connection manifest"
    assert manifest.file_name == "StudyCheckSetup-v9.9.9.exe"
    assert manifest.newer is True


def test_fetch_update_manifest_opener_bypasses_system_proxy(
    monkeypatch: pytest.MonkeyPatch, manifest_url: str
) -> None:
    captured: dict[str, tuple[object, ...]] = {}
    real_build_opener = urllib.request.build_opener

    def spy_build_opener(*handlers: object) -> object:
        captured["handlers"] = handlers
        return real_build_opener(*handlers)

    monkeypatch.setattr(urllib.request, "build_opener", spy_build_opener)
    _poison_with_dead_proxy(monkeypatch)

    manifest = update_check.fetch_update_manifest(manifest_url)

    assert manifest.remote_version == "9.9.9"
    proxy_handlers = [
        handler
        for handler in captured["handlers"]
        if isinstance(handler, urllib.request.ProxyHandler)
    ]
    assert proxy_handlers, "fetch_update_manifest 应通过带 ProxyHandler 的显式 opener 取值"
    assert proxy_handlers[-1].proxies == {}, "检查更新必须显式绕过系统代理（空 ProxyHandler 直连）"
