# -*- coding: utf-8 -*-
"""v0.9.13 云端同步失败根因回归：代理兜底失效与错误归类。

背景（2026-10-29 定位）：学生端弹「云端同步部分完成」——
- 身份：暂时无法连接学习平台云端……
- 任务：同步失败

根因一（身份）：``services.http_compat.urlopen`` 的「无代理直连兜底」复用了
被 ``ProxyHandler.proxy_open`` 改写过的 ``Request``（``req.host`` 已变成代理
地址、原主机塞进 ``req._tunnel_host``），所谓直连实际仍在拨本地梯子代理；
梯子节点抽风（CONNECT 502）时两条路一起挂，被报成「暂时无法连接」。
兜底必须按原始 URL 重建请求；官方后端域名同时改为直连优先。

根因二（任务）：``syncTeacherAssignments`` 并发去重/异常路径返回 ``null``，
``syncCloudNow`` 把 ``null`` 当失败，弹出笼统的「任务：同步失败」，真实原因
被吞掉；``refresh_assignment_rules`` 还可能给出空 error 文案。

根因三（归类）：云端 200 响应里带 error_code 的业务错误（如
RECOVERY_CODE_REQUIRED）被压成 ValueError 丢码；非 JSON 响应（代理拦截页）
被误报成「暂时无法连接」。

本文件覆盖以上三类修复的回归。
"""

from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

import services.http_compat as http_compat  # noqa: E402
from learning.assignment_client import AssignmentClient, AssignmentClientError  # noqa: E402
from workflows import assignment_sync, cloud_profile, runtime_context  # noqa: E402


# ---------------------------------------------------------------------------
# 测试基建
# ---------------------------------------------------------------------------
class _StubHandler(BaseHTTPRequestHandler):
    """按类属性 ``status`` / ``content_type`` / ``body`` 回一个固定响应。"""

    status = 200
    content_type = "application/json"
    body = b"{}"

    def log_message(self, *args):  # 静默
        pass

    def _respond(self):
        self.send_response(self.status)
        self.send_header("Content-Type", self.content_type)
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        self.wfile.write(self.body)

    def do_GET(self):
        self._respond()

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self._respond()


def _start_stub(handler_cls) -> tuple[ThreadingHTTPServer, str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


@pytest.fixture()
def stub_ready(monkeypatch):
    """让 stub（127.0.0.1）永远走直连，不受测试机代理环境影响。"""
    monkeypatch.setattr(
        http_compat, "DIRECT_FIRST_HOSTS",
        frozenset(set(http_compat.DIRECT_FIRST_HOSTS) | {"127.0.0.1"}),
    )


def _fake_config(base_url: str):
    class _Cfg:
        backend_base_url = base_url
        backend_api_token = "test-token"

    return _Cfg()


# ---------------------------------------------------------------------------
# http_compat：直连兜底必须重建请求对象
# ---------------------------------------------------------------------------
def test_direct_fallback_rebuilds_request_after_proxy_mutation(monkeypatch):
    """代理失败后换路重试：兜底请求必须指向原主机，而不是被改写后的代理地址。"""
    captured = {}

    def fake_urlopen(request, timeout=None):
        # 模拟 ProxyHandler.proxy_open + Request.set_proxy 的改写
        request.host = "127.0.0.1:64955"
        request._tunnel_host = "example.com"
        raise urllib.error.URLError("Tunnel connection failed: 502 Bad Gateway")

    def fake_direct(request, timeout=None):
        captured["request"] = request
        return object()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(http_compat._DIRECT_OPENER, "open", fake_direct)

    http_compat.urlopen(urllib.request.Request("https://example.com/api/x"))

    fallback = captured["request"]
    assert fallback.host == "example.com", "兜底请求仍指向被改写后的代理地址"
    assert not fallback._tunnel_host, "兜底请求仍带着代理隧道状态"
    assert fallback.full_url == "https://example.com/api/x"


def test_backend_host_prefers_direct_then_proxy(monkeypatch):
    """官方后端域名直连优先；其余域名保持系统代理优先。"""
    calls = []

    def fake_direct(request, timeout=None):
        calls.append("direct")
        return object()

    def fake_system(request, timeout=None):
        calls.append("system")
        return object()

    monkeypatch.setattr(urllib.request, "urlopen", fake_system)
    monkeypatch.setattr(http_compat._DIRECT_OPENER, "open", fake_direct)

    http_compat.urlopen(urllib.request.Request("https://xn--0trse316ksta.top/studycheck-api/api/status"))
    assert calls == ["direct"], "后端域名应直连优先，不先碰可能抽风的本地代理"

    http_compat.urlopen(urllib.request.Request("https://example.com/anything"))
    assert calls == ["direct", "system"], "非后端域名仍应系统代理优先"


def test_backend_host_falls_back_to_proxy_when_direct_fails(monkeypatch):
    """直连失败（如只允许代理出境的网络）时仍可换系统代理完成请求。"""
    calls = []

    def fake_direct(request, timeout=None):
        calls.append("direct")
        raise urllib.error.URLError("no route")

    def fake_system(request, timeout=None):
        calls.append("system")
        assert request.host == "xn--0trse316ksta.top", "兜底请求必须指向原主机"
        return "proxy-response"

    monkeypatch.setattr(urllib.request, "urlopen", fake_system)
    monkeypatch.setattr(http_compat._DIRECT_OPENER, "open", fake_direct)

    result = http_compat.urlopen(urllib.request.Request("https://xn--0trse316ksta.top/health/"))
    assert result == "proxy-response"
    assert calls == ["direct", "system"]


# ---------------------------------------------------------------------------
# cloud_profile：错误归类（业务错误码 / 非 JSON 响应 / 真断网）
# ---------------------------------------------------------------------------
def test_profile_business_error_code_kept(monkeypatch, stub_ready):
    """200 + ok:false + error_code → CloudProfileError 带码，不是网络错误。"""
    body = json.dumps(
        {"ok": False, "error_code": "RECOVERY_CODE_REQUIRED", "message": "该姓名和学校已有云端档案，请输入恢复码。"}
    ).encode("utf-8")
    handler = type("H", (_StubHandler,), {"status": 200, "body": body})
    server, url = _start_stub(handler)
    monkeypatch.setattr(runtime_context, "load_config", lambda: _fake_config(url))
    try:
        with pytest.raises(cloud_profile.CloudProfileError) as excinfo:
            cloud_profile._request({"action": "bind", "student_name": "x", "school_name": "y"})
        assert excinfo.value.code == "RECOVERY_CODE_REQUIRED"
        assert "恢复码" in str(excinfo.value)
    finally:
        server.shutdown()


def test_profile_http_error_code_kept(monkeypatch, stub_ready):
    """HTTP 403 + error_code（真实服务端行为）→ CloudProfileError 带码。"""
    body = json.dumps(
        {"ok": False, "error_code": "RECOVERY_CODE_REQUIRED", "message": "该姓名和学校已有云端档案，请输入恢复码。"}
    ).encode("utf-8")
    handler = type("H", (_StubHandler,), {"status": 403, "body": body})
    server, url = _start_stub(handler)
    monkeypatch.setattr(runtime_context, "load_config", lambda: _fake_config(url))
    try:
        with pytest.raises(cloud_profile.CloudProfileError) as excinfo:
            cloud_profile._request({"action": "bind", "student_name": "x", "school_name": "y"})
        assert excinfo.value.code == "RECOVERY_CODE_REQUIRED"
    finally:
        server.shutdown()


def test_profile_ok_false_without_code_is_value_error(monkeypatch, stub_ready):
    """200 + ok:false 无 error_code：保持旧行为（ValueError 带服务端 message）。"""
    body = json.dumps({"ok": False, "message": "云端拒绝了这次请求。"}).encode("utf-8")
    handler = type("H", (_StubHandler,), {"status": 200, "body": body})
    server, url = _start_stub(handler)
    monkeypatch.setattr(runtime_context, "load_config", lambda: _fake_config(url))
    try:
        with pytest.raises(ValueError) as excinfo:
            cloud_profile._request({"action": "bind", "student_name": "x", "school_name": "y"})
        assert not isinstance(excinfo.value, cloud_profile.CloudProfileError)
        assert "云端拒绝了这次请求。" in str(excinfo.value)
    finally:
        server.shutdown()


def test_profile_non_json_response_not_called_cannot_connect(monkeypatch, stub_ready):
    """代理拦截页（200 HTML）不能再报「暂时无法连接」——响应明明已经到了。"""
    handler = type("H", (_StubHandler,), {"status": 200, "content_type": "text/html",
                                          "body": b"<html><body>interception</body></html>"})
    server, url = _start_stub(handler)
    monkeypatch.setattr(runtime_context, "load_config", lambda: _fake_config(url))
    try:
        with pytest.raises(ConnectionError) as excinfo:
            cloud_profile._request({"action": "bind", "student_name": "x", "school_name": "y"})
        assert "暂时无法连接" not in str(excinfo.value)
        assert "无法识别的内容" in str(excinfo.value)
    finally:
        server.shutdown()


def test_profile_real_network_error_keeps_original_message(monkeypatch):
    """真断网（两条路都不通）仍报原文案「暂时无法连接学习平台云端」。"""

    def dead_urlopen(request, timeout=None):
        raise urllib.error.URLError("refused")

    def dead_direct(request, timeout=None):
        raise urllib.error.URLError("refused")

    monkeypatch.setattr(urllib.request, "urlopen", dead_urlopen)
    monkeypatch.setattr(http_compat._DIRECT_OPENER, "open", dead_direct)
    monkeypatch.setattr(runtime_context, "load_config", lambda: _fake_config("https://xn--0trse316ksta.top/studycheck-api"))
    with pytest.raises(ConnectionError) as excinfo:
        cloud_profile._request({"action": "bind", "student_name": "x", "school_name": "y"})
    assert "暂时无法连接学习平台云端" in str(excinfo.value)


def test_profile_old_code_retries_trial_code_after_global_reset(monkeypatch, tmp_path):
    """后台统一改码后，旧客户端不能因保存着旧码而显示成零进度。"""
    calls = []

    def fake_request(payload):
        calls.append(dict(payload))
        if payload.get("action") == "bind" and payload.get("recovery_code") == "OLD-CODE":
            raise cloud_profile.CloudProfileError("RECOVERY_CODE_INVALID", "恢复码不正确。")
        if payload.get("action") == "bind":
            return {"ok": True, "recovery_code": "12345678", "snapshot": {"progress": {"courses": {}}}}
        return {"ok": True, "updated_at": "now"}

    monkeypatch.setattr(cloud_profile, "_request", fake_request)
    monkeypatch.setattr(cloud_profile.progress_io, "save_progress", lambda *args, **kwargs: None)
    monkeypatch.setattr(cloud_profile.progress_io, "load_progress", lambda *args: {"courses": {}})
    monkeypatch.setattr(cloud_profile, "_cache_answer_windows", lambda *args: [])
    monkeypatch.setattr(cloud_profile, "_local_answer_windows", lambda *args: [])
    monkeypatch.setattr(cloud_profile.cloud_status, "list_remote_status_items", lambda *args: [])

    result = cloud_profile.bind_and_sync("学生", "学校", "OLD-CODE")

    bind_calls = [item for item in calls if item.get("action") == "bind"]
    assert [item.get("recovery_code") for item in bind_calls] == ["OLD-CODE", "12345678"]
    assert result["recovery_code"] == "12345678"


# ---------------------------------------------------------------------------
# 任务链路：error 文案不能为空，网络类异常要归为 network
# ---------------------------------------------------------------------------
def test_refresh_assignment_rules_error_never_empty(monkeypatch, tmp_path):
    """str(exc) 为空的异常（如裸 TimeoutError）不能产出空 error 文案。"""

    def boom(self):
        raise TimeoutError()

    monkeypatch.setattr(AssignmentClient, "refresh_cache", boom)
    result = assignment_sync.refresh_assignment_rules(
        base_url="http://127.0.0.1:9", student_id="生", school_name="校",
        cache_path=tmp_path / "cache.json",
    )
    assert result["ok"] is False
    assert str(result["error"]).strip(), "error 文案不能为空，否则界面只剩「同步失败」"


def test_assignment_client_read_timeout_classified_as_network(monkeypatch):
    """读响应体阶段的超时（不包在 URLError 里）也要归类为 network 且文案非空。"""
    class _BrokenResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            raise TimeoutError()

    monkeypatch.setattr("learning.assignment_client.compat_urlopen", lambda request, timeout=None: _BrokenResponse())
    client = AssignmentClient("http://127.0.0.1:9", "生", school_name="校")
    with pytest.raises(AssignmentClientError) as excinfo:
        client.fetch_assignments()
    assert excinfo.value.code == "network"
    assert str(excinfo.value).strip()


def test_assignment_client_network_message_nonempty_for_bare_oserror(monkeypatch):
    class _BrokenResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            raise OSError()

    monkeypatch.setattr("learning.assignment_client.compat_urlopen", lambda request, timeout=None: _BrokenResponse())
    client = AssignmentClient("http://127.0.0.1:9", "生", school_name="校")
    with pytest.raises(AssignmentClientError) as excinfo:
        client.fetch_assignments()
    assert excinfo.value.code == "network"
    assert "无法连接作业服务" in str(excinfo.value)
    assert str(excinfo.value).strip() != "无法连接作业服务：", "空 message 异常必须补异常名"
