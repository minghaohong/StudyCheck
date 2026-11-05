"""普通代理隔离、短链接失败恢复及旧误标记录的业务回归。"""
import asyncio
import os
import urllib.request
from pathlib import Path

import pytest

from services import douyin_service, video_service
from workflows import course_view, download_video
from studycheck.parse_download import scenario


@pytest.fixture
def proxy_environment(monkeypatch):
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(key, "http://127.0.0.1:1")
    def application_environment():
        return {key: value for key, value in os.environ.items() if key != "PYTEST_CURRENT_TEST"}
    before = application_environment()
    yield
    assert application_environment() == before, "视频请求不能改变 Codex 继承的环境"


def test_short_link_failure_recovery_and_old_inactive_record(scenario, proxy_environment, monkeypatch):
    app, state, douyin, bili = scenario
    app._learning_md_load_worker(app._current_learning_md(), True)
    # 模拟旧版误标并实际保存进度，后续完整下载入口必须重新尝试。
    download_video.record_learning_download_results(app._current_learning_md(), {"results": [
        {"url": douyin, "inactive": True, "skip_reason": "non_video_direct_link", "detail": "旧版未找到编号"}
    ]})
    path = app._current_learning_md()
    # 使用分享短链接，而非直接编号，贯通真实 resolve/verify 代码。
    original_resolve = douyin_service.resolve_douyin_download_target
    short = "https://v.douyin.com/isolated/"
    monkeypatch.setattr(douyin_service, "resolve_douyin_download_target", lambda url: original_resolve(short))
    monkeypatch.setattr(video_service, "verify_douyin_download_ready", douyin_service.verify_download_ready)
    monkeypatch.setattr(douyin_service, "validate_cookies", lambda cookies: (True, []))
    async def detail(*args):
        return {"aweme_id": "7537646348951129390", "video": {"play_addr": {"url_list": ["https://example.invalid/video.mp4"]}}}
    monkeypatch.setattr(douyin_service, "_fetch_douyin_video_detail", detail)
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def geturl(self): return "https://www.douyin.com/video/7537646348951129390"
        def read(self): return b"<html></html>"
    def transport(opener, request, *args, **kwargs):
        assert not any(isinstance(h, urllib.request.ProxyHandler) and h.proxies for h in opener.handlers)
        if state["offline"]:
            raise urllib.error.URLError("SSL UNEXPECTED_EOF_WHILE_READING")
        return Response()
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", transport)
    import yt_dlp
    original_init = yt_dlp.YoutubeDL.__init__
    def init(downloader, options):
        assert options.get("proxy") == "", "B站下载必须显式禁用代理"
        original_init(downloader, options)
    monkeypatch.setattr(yt_dlp.YoutubeDL, "__init__", init)
    app.start_video_download()
    assert state["bili"] == 1 and state["douyin"] == 0
    course = course_view.get_learning_course(path, sync=True)
    item = next(i for i in course["items"] if i["url"] == douyin)
    assert item.get("active", True) and not item.get("inactive_reason")
    assert any("请求失败" in str(m) for m in app.messages)
    state["offline"] = False
    app.start_video_download()
    assert state["douyin"] == 1 and state["bili"] == 1
    assert len(list(video_service.downloads_dir().rglob("*.mp4"))) == 2


def test_empty_page_is_retryable_not_inactive(monkeypatch, proxy_environment):
    monkeypatch.setattr(douyin_service, "_extract_douyin_video_ids_from_page", lambda url: [])
    result = douyin_service.resolve_douyin_download_target("https://v.douyin.com/test/")
    assert result["failure_reason"] == "video_link_unresolved"
    assert result["retryable"] and not result.get("non_video_direct_link")


def test_douyin_api_session_does_not_inherit_proxy(proxy_environment):
    # 验证真实第三方客户端及媒体下载共用的 session，不替换 session 类。
    with douyin_service._douyin_downloader_import_context():
        from core.api_client import DouyinAPIClient
        async def check():
            async with DouyinAPIClient({}, proxy="") as client:
                session = await client.get_session()
                assert session.trust_env is False
                assert not client.proxy
        asyncio.run(check())
