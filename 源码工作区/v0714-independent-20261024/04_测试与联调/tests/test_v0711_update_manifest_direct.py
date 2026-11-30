"""v0.7.11 → 0.12.2：检查更新清单走 ``services.http_compat`` 双路出口。

历史：旧实现用默认 ``urllib.request.urlopen``，Windows 会读死掉的系统代理；
随后改成强制空 ``ProxyHandler({})`` 直连，又把"代理可用但直连被拦"的学生挡住。
现行契约是 ``http_compat.urlopen``：非官方域名系统代理优先，建连失败自动换
显式直连 opener；官方域名反过来。HTTP 4xx/5xx 不换路重放。

这两个用例锁住：
1. 环境里挂着死代理时，fetch_update_manifest 仍能取到清单（双路兜底生效）；
2. 换路用的是显式空 ``ProxyHandler`` 的 opener，且换路前重建 Request，
   不会带着被 ProxyHandler 改写过的 host/_tunnel_host 去"直连"。
"""

from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from tests._layout import client_root

APP_ROOT = client_root()
sys.path.insert(0, str(APP_ROOT))

from services import http_compat  # noqa: E402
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
    # 当前契约：系统代理优先失败后，必须自动换 http_compat 的显式直连 opener。
    # 用 URLError 显式毒化默认路径，避免全量套件里前序 monkeypatch 影响系统代理判断。
    def dead_system_open(*_args: object, **_kwargs: object) -> object:
        raise urllib.error.URLError("dead system proxy")

    direct_calls: list[object] = []
    real_direct_open = http_compat._DIRECT_OPENER.open

    def spy_direct_open(*args: object, **kwargs: object) -> object:
        direct_calls.append(args)
        return real_direct_open(*args, **kwargs)

    monkeypatch.setattr(urllib.request, "urlopen", dead_system_open)
    monkeypatch.setattr(http_compat._DIRECT_OPENER, "open", spy_direct_open)

    manifest = update_check.fetch_update_manifest(manifest_url)
    assert direct_calls, "死代理下必须自动换显式直连 opener，不能只走系统代理"

    assert manifest.remote_version == "9.9.9"
    assert manifest.changelog == "direct-connection manifest"
    assert manifest.file_name == "StudyCheckSetup-v9.9.9.exe"
    assert manifest.newer is True


def test_fetch_update_manifest_opener_bypasses_system_proxy(
    monkeypatch: pytest.MonkeyPatch, manifest_url: str
) -> None:
    captured: dict[str, tuple[object, ...]] = {}
    real_clone = http_compat._clone_request

    def spy_clone(request: object) -> object:
        fresh = real_clone(request)
        captured["fresh"] = (fresh,)
        return fresh

    # 两个关键不变量：① http_compat 每次换路都重建 Request；② 直路用独立 opener，
    # 不是 urllib 的全局默认 opener（后者会读系统代理）。
    assert http_compat._DIRECT_OPENER is not getattr(urllib.request, "_opener", None)
    proxy_handlers = [
        handler
        for handler in http_compat._DIRECT_OPENER.handlers
        if isinstance(handler, urllib.request.ProxyHandler)
    ]
    assert all(not getattr(handler, "proxies", {}) for handler in proxy_handlers)

    monkeypatch.setattr(http_compat, "_clone_request", spy_clone)
    _poison_with_dead_proxy(monkeypatch)

    manifest = update_check.fetch_update_manifest(manifest_url)

    assert manifest.remote_version == "9.9.9"
    fresh = captured.get("fresh", (None,))[0]
    assert fresh is not None, "换路必须重建 Request，不能复用被代理改写过的对象"
    assert getattr(fresh, "host", "").startswith("127.0.0.1"), (
        f"重建后的 Request 仍指向代理：{getattr(fresh, 'host', '')!r}"
    )
    assert not getattr(fresh, "_tunnel_host", None), "重建后的 Request 不得残留 _tunnel_host"
