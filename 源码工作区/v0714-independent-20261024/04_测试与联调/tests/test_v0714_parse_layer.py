# -*- coding: utf-8 -*-
"""v0.7.14 解析层（方案 D/B）单测：默认关闭、响应嗅探、错误码、缓存、降级链。

跑法：``pytest tests/test_v0714_parse_layer.py -q``
不依赖外网：方案 D 用本地 mock HTTP 服务；方案 B 用注入 fetcher（签名仍用 vendor
真实 XBogus 实现）。
"""
from __future__ import annotations

import json
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from services.douyin_dl.config import (  # noqa: E402
    DEFAULT_CONFIG,
    load_config,
    parse_api_config,
    parse_api_enabled,
    parse_chain_order,
)
from services.douyin_dl.engine.b_fast import (  # noqa: E402
    AUTH_REQUIRED,
    BFastSource,
)
from services.douyin_dl.engine.parse_cache import ParseCache  # noqa: E402
from services.douyin_dl.engine.parse_chain import (  # noqa: E402
    APluginSource,
    ParseChain,
    build_default_chain,
)
from services.douyin_dl.engine.third_party import (  # noqa: E402
    PARSE_API_DISABLED,
    PARSE_API_SCHEMA,
    PARSE_FAILED,
    RATE_LIMITED,
    VIDEO_GONE,
    ParseSource,
    extract_aweme_id,
)

URL = "https://www.douyin.com/video/7641387402447146274"


# ---------------------------------------------------------------------------
# 本地 mock HTTP：方案 D 的真实 HTTP 测试（成功/超时/404/429/401/字段缺失）
# ---------------------------------------------------------------------------
class _MockHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        from urllib.parse import parse_qs, urlparse

        parsed = urlparse(self.path)
        if parsed.path != "/parse":
            # 健康探测（probe）走这里
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")
            return
        case = (parse_qs(parsed.query).get("case") or ["success"])[0]
        if case == "timeout":
            time.sleep(1.5)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")
            return
        status, payload = {
            "success": (200, {
                "data": {"video": {"play_addr": {"url_list": ["https://cdn.example/video.mp4"]}},
                         "desc": "d案例标题", "duration": 123000, "aweme_id": "7641387402447146274"},
            }),
            "schema": (200, {"data": {"nothing": 1}}),
            "404": (404, {"detail": "not found"}),
            "429": (429, {"detail": "too many requests"}),
            "401": (401, {"detail": "unauthorized"}),
        }.get(case, (200, {}))
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # 静音
        pass


@pytest.fixture()
def mock_api():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield base
    finally:
        server.shutdown()
        server.server_close()


def _source(base: str, tmp_path: Path, case: str = "success", **overrides) -> ParseSource:
    config = {
        "enabled": True,
        "endpoint": f"{base}/parse?case={case}",
        "health_probe_url": f"{base}/health",
        "url_param": "url",
        "timeout_seconds": 2.0,
        "cache_ttl_seconds": 1800,
        "cache_path": str(tmp_path / "parse-cache.json"),
        **overrides,
    }
    return ParseSource(config)


# ---------------------------------------------------------------------------
# 1) 默认关闭：不发任何第三方请求
# ---------------------------------------------------------------------------
def test_default_config_parse_api_disabled():
    api = parse_api_config(DEFAULT_CONFIG)
    assert api["enabled"] is False
    assert api["endpoint"] == ""
    assert parse_api_enabled(DEFAULT_CONFIG) is False
    cfg = load_config(None)
    assert cfg["parse_api"]["enabled"] is False
    assert parse_chain_order(cfg) == ["parse_api", "b_fast", "a_plugin"]


def test_disabled_source_makes_no_request(tmp_path):
    calls: list[str] = []

    def fetcher(url, headers, timeout):
        calls.append(url)
        raise AssertionError("默认关闭时不应发请求")

    source = ParseSource({"enabled": False, "endpoint": ""}, fetcher=fetcher,
                         cache=ParseCache(tmp_path / "c.json"))
    out = source.resolve(URL)
    assert out["ok"] is False
    assert out["error_code"] == PARSE_API_DISABLED
    assert calls == []


# ---------------------------------------------------------------------------
# 2) 响应结构嗅探（三种常见形态 + field_path）
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("payload", [
    {"data": {"video": {"play_addr": {"url_list": ["https://cdn.example/a.mp4"]}}}},
    {"data": {"video_url": "https://cdn.example/b.mp4"}},
    {"aweme_detail": {"video": {"play_addr": {"url_list": ["https://cdn.example/c.mp4"]}}}},
])
def test_autodetect_response_shapes(tmp_path, payload):
    source = ParseSource({"enabled": True, "endpoint": "http://example/parse",
                          "cache_path": str(tmp_path / "c.json")},
                         fetcher=lambda url, headers, timeout: (200, json.dumps(payload)),
                         cache=ParseCache(tmp_path / "c.json"))
    out = source.resolve(URL)
    assert out["ok"] is True
    assert out["play_addr"].startswith("https://cdn.example/")
    assert out["headers"]["Referer"] == "https://www.douyin.com/"


def test_field_path_override(tmp_path):
    payload = {"result": {"media": {"mp4": "https://cdn.example/d.mp4"}}}
    source = ParseSource({"enabled": True, "endpoint": "http://example/parse",
                          "field_path": ["result", "media", "mp4"],
                          "cache_path": str(tmp_path / "c.json")},
                         fetcher=lambda url, headers, timeout: (200, json.dumps(payload)),
                         cache=ParseCache(tmp_path / "c.json"))
    assert source.resolve(URL)["play_addr"] == "https://cdn.example/d.mp4"


# ---------------------------------------------------------------------------
# 3) 真实 HTTP：成功 / 超时 / 404 / 429 / 401 / 字段缺失
# ---------------------------------------------------------------------------
def test_mock_http_success(mock_api, tmp_path):
    out = _source(mock_api, tmp_path).resolve(URL)
    assert out["ok"] is True
    assert out["play_addr"] == "https://cdn.example/video.mp4"
    assert out["title"] == "d案例标题"
    assert out["duration"] == 123.0
    assert out["aweme_id"] == "7641387402447146274"


def test_mock_http_timeout(mock_api, tmp_path):
    out = _source(mock_api, tmp_path, case="timeout", timeout_seconds=0.3).resolve(URL)
    assert out["ok"] is False
    assert out["error_code"] == PARSE_FAILED
    assert "超时" in out["error"]


def test_mock_http_404(mock_api, tmp_path):
    out = _source(mock_api, tmp_path, case="404").resolve(URL)
    assert out["ok"] is False and out["error_code"] == VIDEO_GONE


def test_mock_http_429(mock_api, tmp_path):
    out = _source(mock_api, tmp_path, case="429").resolve(URL)
    assert out["ok"] is False and out["error_code"] == RATE_LIMITED


def test_mock_http_401(mock_api, tmp_path):
    out = _source(mock_api, tmp_path, case="401").resolve(URL)
    assert out["ok"] is False and out["error_code"] == AUTH_REQUIRED


def test_mock_http_schema_missing(mock_api, tmp_path):
    out = _source(mock_api, tmp_path, case="schema").resolve(URL)
    assert out["ok"] is False and out["error_code"] == PARSE_API_SCHEMA


# ---------------------------------------------------------------------------
# 4) TTL 缓存：命中不重复请求；过期刷新
# ---------------------------------------------------------------------------
def test_cache_hit_skips_second_request(tmp_path):
    calls = {"n": 0}

    def fetcher(url, headers, timeout):
        if "url=" in url:
            calls["n"] += 1
        return 200, json.dumps({"data": {"video_url": "https://cdn.example/x.mp4"}})

    cache = ParseCache(tmp_path / "cache.json", ttl_seconds=1800)
    source = ParseSource({"enabled": True, "endpoint": "http://example/parse",
                          "cache_ttl_seconds": 1800}, fetcher=fetcher, cache=cache)
    first = source.resolve(URL)
    second = source.resolve(URL)
    assert first["ok"] and second["ok"]
    assert second["from_cache"] is True
    assert calls["n"] == 1
    assert (tmp_path / "cache.json").is_file()


def test_cache_ttl_expiry_refetches(tmp_path):
    calls = {"n": 0}
    now = {"t": 1000.0}

    def fetcher(url, headers, timeout):
        if "url=" in url:
            calls["n"] += 1
        return 200, json.dumps({"data": {"video_url": "https://cdn.example/x.mp4"}})

    cache = ParseCache(tmp_path / "cache.json", ttl_seconds=10, clock=lambda: now["t"])
    source = ParseSource({"enabled": True, "endpoint": "http://example/parse",
                          "cache_ttl_seconds": 10}, fetcher=fetcher, cache=cache,
                         clock=lambda: now["t"])
    source.resolve(URL)
    now["t"] += 11
    source.resolve(URL)
    assert calls["n"] == 2


# ---------------------------------------------------------------------------
# 5) 降级链：D→B→A、失败原因、source_trace
# ---------------------------------------------------------------------------
class _FakeSource:
    def __init__(self, name, *, ok=False, error_code="", play_addr="https://cdn.example/ok.mp4"):
        self.name = name
        self._ok = ok
        self._error_code = error_code
        self._play_addr = play_addr
        self.calls = 0

    def health(self):
        return True

    def resolve(self, url):
        self.calls += 1
        if self._ok:
            return {"ok": True, "play_addr": self._play_addr, "aweme_id": extract_aweme_id(url),
                    "title": "t", "duration": 1, "headers": {}, "cookies": {},
                    "error_code": "", "error": "", "source": self.name, "elapsed_ms": 1.0}
        return {"ok": False, "play_addr": "", "aweme_id": extract_aweme_id(url),
                "error_code": self._error_code, "error": self.name + " failed",
                "source": self.name, "elapsed_ms": 1.0}


def test_chain_degrades_d_to_b(tmp_path):
    d = _FakeSource("parse_api", error_code=PARSE_FAILED)
    b = _FakeSource("b_fast", ok=True)
    a = _FakeSource("a_plugin", error_code=PARSE_FAILED)
    chain = ParseChain({"parse_api": d, "b_fast": b, "a_plugin": a},
                       order=["parse_api", "b_fast", "a_plugin"],
                       cache=ParseCache(tmp_path / "cache.json"))
    out = chain.resolve(URL)
    assert out["ok"] is True and out["source"] == "b_fast"
    assert [t["source"] for t in out["source_trace"]] == ["parse_api", "b_fast"]
    assert d.calls == 1 and b.calls == 1 and a.calls == 0


def test_chain_degrades_b_to_a_and_hints_public_mode(tmp_path):
    d = _FakeSource("parse_api", error_code=PARSE_API_DISABLED)
    b = _FakeSource("b_fast", error_code=AUTH_REQUIRED)
    a = _FakeSource("a_plugin", ok=True)
    chain = ParseChain({"parse_api": d, "b_fast": b, "a_plugin": a}, cache=ParseCache(tmp_path / "c.json"))
    out = chain.resolve(URL)
    assert out["ok"] is True and out["source"] == "a_plugin"
    assert [t["source"] for t in out["source_trace"]] == ["parse_api", "b_fast", "a_plugin"]
    assert [t["error_code"] for t in out["source_trace"]] == [PARSE_API_DISABLED, AUTH_REQUIRED, ""]


def test_chain_video_gone_stops_fallback(tmp_path):
    d = _FakeSource("parse_api", error_code=VIDEO_GONE)
    b = _FakeSource("b_fast", ok=True)
    chain = ParseChain({"parse_api": d, "b_fast": b}, cache=ParseCache(tmp_path / "c.json"))
    out = chain.resolve(URL)
    assert out["ok"] is False and out["error_code"] == VIDEO_GONE
    assert b.calls == 0


def test_chain_cache_hit_returns_cache_source(tmp_path):
    d = _FakeSource("parse_api", ok=True)
    chain = ParseChain({"parse_api": d}, order=["parse_api"], cache=ParseCache(tmp_path / "c.json"))
    first = chain.resolve(URL)
    second = chain.resolve(URL)
    assert first["ok"] and first["cached"] is False
    assert second["ok"] and second["cached"] is True and second["source"] == "cache"
    assert d.calls == 1


# ---------------------------------------------------------------------------
# 6) 方案 B：Cookie 健康判定 / 签名 / 失效降级
# ---------------------------------------------------------------------------
def test_b_fast_cookie_missing_auth_required():
    calls: list[str] = []

    def fetcher(url, headers, timeout):
        calls.append(url)
        raise AssertionError("缺 Cookie 时不应发请求")

    source = BFastSource(cookies={"ttwid": "x"}, fetcher=fetcher)
    health = source.cookie_health()
    assert health["cookie_ok"] is False
    assert set(health["missing"]) == {"odin_tt", "passport_csrf_token"}
    out = source.resolve(URL)
    assert out["ok"] is False and out["error_code"] == AUTH_REQUIRED
    assert out["needs_cookie"] is True and calls == []


def test_b_fast_signed_url_and_play_addr():
    captured: dict[str, str] = {}
    detail = {
        "aweme_detail": {
            "aweme_id": "7641387402447146274",
            "desc": "B路径标题",
            "video": {"play_addr": {"url_list": ["https://cdn.example/b.mp4"]}},
        }
    }

    def fetcher(url, headers, timeout):
        captured["url"] = url
        captured["cookie"] = headers.get("Cookie", "")
        return 200, json.dumps(detail, ensure_ascii=False)

    cookies = {"ttwid": "t", "odin_tt": "o", "passport_csrf_token": "p", "msToken": "m"}
    source = BFastSource(cookies=cookies, fetcher=fetcher)
    out = source.resolve(URL)
    assert out["ok"] is True
    assert out["play_addr"] == "https://cdn.example/b.mp4"
    assert out["title"] == "B路径标题"
    assert out["source"] == "b_fast"
    assert "X-Bogus=" in captured["url"]
    assert "aweme_id=7641387402447146274" in captured["url"]
    assert "ttwid=t" in captured["cookie"]


def test_b_fast_401_invalidates_and_degrades():
    source = BFastSource(cookies={"ttwid": "t", "odin_tt": "o", "passport_csrf_token": "p"},
                         fetcher=lambda url, headers, timeout: (401, ""))
    out = source.resolve(URL)
    assert out["ok"] is False and out["error_code"] == AUTH_REQUIRED
    assert source.health() is False
    assert source.cookie_health()["invalidated_after_detail"] is True


def test_b_fast_404_video_gone():
    source = BFastSource(cookies={"ttwid": "t", "odin_tt": "o", "passport_csrf_token": "p"},
                         fetcher=lambda url, headers, timeout: (404, ""))
    out = source.resolve(URL)
    assert out["ok"] is False and out["error_code"] == VIDEO_GONE


# ---------------------------------------------------------------------------
# 7) 默认链构建：D 默认关闭但仍在链上（会给出 PARSE_API_DISABLED 轨迹），B/A 兜底
# ---------------------------------------------------------------------------
def test_default_chain_disabled_d_degrades_to_a(tmp_path, monkeypatch):
    a_payload = {"ok": True, "stream_url": "https://cdn.example/a.mp4", "video_id": "7641387402447146274",
                 "title": "A路径", "user_agent": "UA/1.0", "cache_hit": False}

    def fake_a(url, timeout):
        return a_payload

    cfg = load_config(None)
    cfg["parse_api"]["enabled"] = False
    cfg["parse_api"]["cache_path"] = str(tmp_path / "cache.json")
    chain = build_default_chain(cfg, cookies={}, a_resolver=fake_a)
    chain.cache = ParseCache(tmp_path / "cache.json")
    out = chain.resolve(URL)
    assert out["ok"] is True and out["source"] == "a_plugin"
    trace = {t["source"]: t["error_code"] for t in out["source_trace"]}
    assert trace["parse_api"] == PARSE_API_DISABLED
    assert trace["b_fast"] == AUTH_REQUIRED
    assert "无登录公开模式" in out["ui_hint"]


# ---------------------------------------------------------------------------
# 8) supervisor 复验后补：配置 cache_path 必须贯穿；跳过源原因必须具体
# ---------------------------------------------------------------------------
def test_build_default_chain_honors_config_cache_path(tmp_path):
    cache_file = tmp_path / "custom" / "parse-cache.json"
    cfg = load_config(None)
    cfg["parse_api"]["cache_path"] = str(cache_file)
    chain = build_default_chain(cfg, cookies={}, a_resolver=lambda url, timeout: {
        "ok": True, "stream_url": "https://cdn.example/a.mp4", "video_id": "7641387402447146274",
        "title": "A", "user_agent": "UA/1.0"})
    out = chain.resolve(URL)
    assert out["ok"] is True
    assert cache_file.is_file(), "parse_api.cache_path 未贯穿到 ParseCache(path=...)"
    assert str(chain.cache.path) == str(cache_file)


def test_skip_trace_detail_explains_why_slow(tmp_path):
    """未登录时 trace 必须说明 B 为什么被跳过（AUTH_REQUIRED + 缺哪些 Cookie）。"""
    cfg = load_config(None)
    cfg["parse_api"]["enabled"] = False
    cfg["parse_api"]["cache_path"] = str(tmp_path / "c.json")
    chain = build_default_chain(cfg, cookies={}, a_resolver=lambda url, timeout: {
        "ok": True, "stream_url": "https://cdn.example/a.mp4", "video_id": "7641387402447146274",
        "title": "A", "user_agent": "UA/1.0"})
    out = chain.resolve(URL)
    assert out["ok"] is True
    trace = {item["source"]: item for item in out["source_trace"]}
    assert trace["parse_api"]["error_code"] == PARSE_API_DISABLED
    assert "未启用" in trace["parse_api"]["detail"]
    assert trace["b_fast"]["error_code"] == AUTH_REQUIRED
    assert "Cookie 缺少" in trace["b_fast"]["detail"]
    assert "ttwid" in trace["b_fast"]["detail"]

def test_parse_cache_path_does_not_collide_with_plugin_cache():
    """解析层缓存与 headless 插件缓存必须是两个文件（schema 不同，复用会互相覆盖）。"""
    from services.douyin_dl.engine.parse_cache import default_cache_path

    path = default_cache_path()
    assert path.name == "douyin_parse_chain.json"
    assert path.name != "douyin_parse.json"