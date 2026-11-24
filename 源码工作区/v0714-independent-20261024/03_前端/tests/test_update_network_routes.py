"""更新链路双路容错回归测试（2026-11-24）。

覆盖 _update_urlopen 的三条路径：
1. 直连可用 → 只用直连，不碰系统代理；
2. 直连失败、系统代理可用 → 自动切代理拿到响应；
3. 两路都失败 → 报错同时带上「直连」「系统代理」两路原因，便于学生/管理员诊断。

背景：校园网里服务器域名 :443 常在 TCP 层被拦、GitHub 直连时好时坏，
而系统代理反而通；但代理没启动时直连又可用。旧实现强制单路直连导致
「更新未完成：网络或代理不可用」，学生端连清单都取不到。
"""

from __future__ import annotations

import urllib.request

import pytest

from web_desktop import actions


class _FakeResponse:
    def __init__(self, payload: bytes = b"ok"):
        self._payload = payload

    def read(self, *_args, **_kwargs):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class _FlakyOpener:
    """模拟某条网络路：能通就返回响应，不能通就抛指定异常。"""

    def __init__(self, result):
        self._result = result
        self.opened = 0

    def open(self, _request, timeout=None):
        self.opened += 1
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


def _patch_openers(monkeypatch, direct_result, proxy_result):
    direct = _FlakyOpener(direct_result)
    proxy = _FlakyOpener(proxy_result)
    created = []

    def fake_build_opener(handler=None):
        # 直连路用空 ProxyHandler({}) 构造；系统代理路不传 handler。
        is_direct = handler is not None and isinstance(handler, urllib.request.ProxyHandler)
        created.append("direct" if is_direct else "proxy")
        return direct if is_direct else proxy

    monkeypatch.setattr(urllib.request, "build_opener", fake_build_opener)
    return direct, proxy, created


def test_direct_success_does_not_touch_proxy(monkeypatch):
    direct, proxy, created = _patch_openers(monkeypatch, _FakeResponse(b"direct-ok"), RuntimeError("proxy down"))
    request = urllib.request.Request("https://example.com/update_manifest.json")
    response = actions._update_urlopen(request, 5)
    assert response.read() == b"direct-ok"
    assert direct.opened == 1
    assert proxy.opened == 0
    assert created == ["direct", "proxy"]


def test_direct_failure_falls_back_to_system_proxy(monkeypatch):
    direct, proxy, _created = _patch_openers(
        monkeypatch, OSError("直连 TCP 层被拦"), _FakeResponse(b"proxy-ok")
    )
    request = urllib.request.Request("https://example.com/StudyCheckSetup.exe")
    response = actions._update_urlopen(request, 5)
    assert response.read() == b"proxy-ok"
    assert direct.opened == 1
    assert proxy.opened == 1


def test_both_routes_fail_keeps_both_reasons(monkeypatch):
    _patch_openers(
        monkeypatch,
        OSError("直连 connection reset"),
        OSError("系统代理 7897 拒绝连接"),
    )
    request = urllib.request.Request("https://example.com/update_manifest.json")
    with pytest.raises(ValueError) as exc:
        actions._update_urlopen(request, 5)
    message = str(exc.value)
    assert "直连" in message and "connection reset" in message
    assert "系统代理" in message and "7897" in message
    assert "离线安装包" in message


def test_value_error_is_not_masked_by_route_switch(monkeypatch):
    """不可通过换路解决的 ValueError 应原样上抛，而不是被包装成双路失败。"""
    _patch_openers(monkeypatch, ValueError("invalid request payload"), _FakeResponse(b"should-not-use"))
    request = urllib.request.Request("https://example.com/update_manifest.json")
    with pytest.raises(ValueError, match="invalid request payload"):
        actions._update_urlopen(request, 5)
