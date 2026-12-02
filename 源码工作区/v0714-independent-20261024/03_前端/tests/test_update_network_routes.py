"""更新链路双路容错回归测试（2026-11-24）。

_update_urlopen 现在委托给 services.http_compat.urlopen（云端提交链路已在用的
成熟双路实现：官方域名直连优先、失败切系统代理、换路重建 Request、业务 4xx
不重放）。本测试守住更新链路的契约：

1. 底层双路成功 → 响应原样返回；
2. 底层双路都失败 → 包装成带可操作提示的 ValueError，且保留底层双路线索；
3. ValueError 原样上抛（URL 非法等换路解决不了的问题不被误包装）；
4. 确有单一 opener 双路兜底（http_compat 自身行为）覆盖校园网场景。

背景：校园网里服务器域名 :443 常在 TCP 层被拦、GitHub 直连时好时坏，
而系统代理反而通；旧实现强制单路直连导致「更新未完成：网络或代理不可用」。
"""

from __future__ import annotations

import urllib.error
import urllib.request

import pytest

from services import http_compat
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


def test_update_urlopen_delegates_success(monkeypatch):
    response = _FakeResponse(b"manifest-bytes")
    seen = {}

    def fake_urlopen(request, timeout=None):
        seen["timeout"] = timeout
        seen["url"] = request.full_url
        return response

    monkeypatch.setattr(http_compat, "urlopen", fake_urlopen)
    request = urllib.request.Request("https://xn--0trse316ksta.top/updates/update_manifest.json")
    got = actions._update_urlopen(request, 8)
    assert got is response
    assert seen == {
        "timeout": 8,
        "url": "https://xn--0trse316ksta.top/updates/update_manifest.json",
    }


def test_update_urlopen_wraps_both_routes_failure_with_actionable_hint(monkeypatch):
    def fake_urlopen(_request, timeout=None):
        raise urllib.error.URLError("直连网络失败：reset；系统代理也失败：7897 拒绝连接")

    monkeypatch.setattr(http_compat, "urlopen", fake_urlopen)
    request = urllib.request.Request("https://github.com/minghaohong/StudyCheck/releases/x.exe")
    with pytest.raises(ValueError) as exc:
        actions._update_urlopen(request, 20)
    message = str(exc.value)
    assert "网络或代理不可用" in message
    assert "直连" in message and "系统代理" in message  # 底层双路线索保留
    assert "离线安装包" in message  # 可操作提示


def test_update_urlopen_keeps_value_error_untouched(monkeypatch):
    def fake_urlopen(_request, timeout=None):
        raise ValueError("invalid request payload")

    monkeypatch.setattr(http_compat, "urlopen", fake_urlopen)
    request = urllib.request.Request("https://example.com/update_manifest.json")
    with pytest.raises(ValueError, match="invalid request payload"):
        actions._update_urlopen(request, 5)


def test_http_compat_direct_first_for_official_host(monkeypatch):
    """官方后端域名必须直连优先（校园网下系统代理常被拦）。"""
    calls = []

    def fake_direct(request, timeout=None):
        calls.append("direct")
        return _FakeResponse(b"direct-ok")

    def fake_sysproxy(request, timeout=None):
        calls.append("sysproxy")
        return _FakeResponse(b"proxy-ok")

    monkeypatch.setattr(http_compat, "_DIRECT_OPENER", type("O", (), {"open": staticmethod(fake_direct)})())
    monkeypatch.setattr(urllib.request, "urlopen", fake_sysproxy)
    request = urllib.request.Request("https://xn--0trse316ksta.top/updates/update_manifest.json")
    response = http_compat.urlopen(request, timeout=5)
    assert response.read() == b"direct-ok"
    assert calls == ["direct"]


def test_http_compat_falls_back_to_sysproxy_on_direct_failure(monkeypatch):
    """直连失败要能自动换系统代理（修的就是这条曾经缺失的路）。"""
    calls = []

    def fake_direct(_request, timeout=None):
        calls.append("direct")
        raise OSError("直连 TCP 层被拦")

    def fake_sysproxy(_request, timeout=None):
        calls.append("sysproxy")
        return _FakeResponse(b"proxy-ok")

    monkeypatch.setattr(http_compat, "_DIRECT_OPENER", type("O", (), {"open": staticmethod(fake_direct)})())
    monkeypatch.setattr(urllib.request, "urlopen", fake_sysproxy)
    request = urllib.request.Request("https://xn--0trse316ksta.top/updates/update_manifest.json")
    response = http_compat.urlopen(request, timeout=5)
    assert response.read() == b"proxy-ok"
    assert calls == ["direct", "sysproxy"]
