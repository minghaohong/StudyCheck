# -*- coding: utf-8 -*-
"""G 板块：抖音在线播放（套壳监控）离线单元测试。

覆盖：直链提取（playAddr/og:video/video src + 转义）、非抖音拒绝、
空链接拒绝、失败降级统一结构（不访问外网）。
"""

from __future__ import annotations

from pathlib import Path

from services import douyin_online
from services import playback_page_service


def _build_page(play_addr: str = "", og: str = "", video_src: str = "") -> str:
    parts = []
    if play_addr:
        parts.append(f'<script>window._ROUTER_DATA = {{"playAddr":"{play_addr}"}};</script>')
    if og:
        parts.append(f'<meta property="og:video:url" content="{og}">')
    if video_src:
        parts.append(f'<video class="player" src="{video_src}"></video>')
    return "<html><head>" + "".join(parts) + "</head><body></body></html>"


def test_unescape_play_addr_with_unicode_escapes() -> None:
    page = _build_page(play_addr=r"https:\u002f\u002faweme.snssdk.com\u002fvideo.mp4?foo=1\u0026bar=2")
    assert douyin_online._extract_stream_url_from_html(page) == "https://aweme.snssdk.com/video.mp4?foo=1&bar=2"


def test_og_video_extraction() -> None:
    page = _build_page(og="https://v3-web.douyinvod.com/video/abc.mp4")
    assert douyin_online._extract_stream_url_from_html(page) == "https://v3-web.douyinvod.com/video/abc.mp4"


def test_video_src_extraction() -> None:
    page = _build_page(video_src="https://v3-web.douyinvod.com/video/xyz.mp4")
    assert douyin_online._extract_stream_url_from_html(page) == "https://v3-web.douyinvod.com/video/xyz.mp4"


def test_play_addr_priority_over_video_src() -> None:
    page = _build_page(play_addr=r"https:\u002f\u002faweme.snssdk.com\u002f1.mp4",
                       video_src="https://v3-web.douyinvod.com/2.mp4")
    assert douyin_online._extract_stream_url_from_html(page) == "https://aweme.snssdk.com/1.mp4"


def test_no_stream_in_plain_html() -> None:
    assert douyin_online._extract_stream_url_from_html("<html></html>") == ""


def test_rejects_non_douyin_url() -> None:
    result = douyin_online.resolve_online_stream("https://www.bilibili.com/video/BV1xx")
    assert result.get("ok") is False
    assert result.get("failure_reason") == "video_link_unresolved"


def test_rejects_empty_url() -> None:
    result = douyin_online.resolve_online_stream("")
    assert result.get("ok") is False


def test_douyin_url_failure_is_retryable_structure() -> None:
    result = douyin_online.resolve_online_stream("https://www.douyin.com/video/7123456789012345678")
    assert isinstance(result, dict)
    assert "ok" in result
    # 禁网环境下走到降级结构，且必须是可重试的"服务不可用"，不是作业不合格
    if result.get("ok") is False:
        assert result.get("retryable") is True
        assert "不合格" not in str(result.get("error") or "")


def test_looks_like_douyin() -> None:
    assert douyin_online._looks_like_douyin("https://www.douyin.com/video/123")
    assert douyin_online._looks_like_douyin("https://v.douyin.com/abc/")
    assert not douyin_online._looks_like_douyin("https://www.bilibili.com/video/BV1")


def test_official_page_auto_completes_after_server_timer_is_eligible() -> None:
    source = Path(playback_page_service.__file__).read_text(encoding="utf-8")
    assert "serverEligible && officialOpened && !sent" in source
    assert "official_page_server_eligible" in source


def test_playback_controller_uses_resolved_stream_for_monitoring(monkeypatch, tmp_path):
    from desktop.playback_controller import PlaybackController

    monkeypatch.setattr(douyin_online, "resolve_online_stream", lambda *_args, **_kwargs: {
        "ok": True, "stream_url": "https://cdn.example/video.mp4", "source": "official_page",
    })
    monkeypatch.setattr("desktop.playback_controller.video_service.is_douyin_url", lambda _url: True)
    monkeypatch.setattr("desktop.playback_controller.webbrowser.open", lambda _url: None)
    controller = PlaybackController(
        sessions_path=tmp_path / "sessions.json",
        log_callback=lambda _message: None,
        run_on_ui=lambda *args: None,
        refresh_learning_list=lambda: None,
    )
    monkeypatch.setattr(controller, "ensure_server", lambda: "http://127.0.0.1:1234")
    controller.open_player(tmp_path / "task.md", {"id": "d1", "title": "抖音课", "url": "https://www.douyin.com/video/1"})
    record = next(iter(controller.sessions.tokens.values()))
    assert record["online_mode"] is False
    assert record["online_stream_url"] == "https://cdn.example/video.mp4"


def test_playback_controller_marks_official_fallback_as_unmonitored(monkeypatch, tmp_path):
    from desktop.playback_controller import PlaybackController

    monkeypatch.setattr(douyin_online, "resolve_online_stream", lambda *_args, **_kwargs: {"ok": False})
    monkeypatch.setattr("desktop.playback_controller.video_service.is_douyin_url", lambda _url: True)
    monkeypatch.setattr("desktop.playback_controller.webbrowser.open", lambda _url: None)
    controller = PlaybackController(
        sessions_path=tmp_path / "sessions.json",
        log_callback=lambda _message: None,
        run_on_ui=lambda *args: None,
        refresh_learning_list=lambda: None,
    )
    monkeypatch.setattr(controller, "ensure_server", lambda: "http://127.0.0.1:1234")
    controller.open_player(tmp_path / "task.md", {"id": "d1", "title": "抖音课", "url": "https://www.douyin.com/video/1"})
    record = next(iter(controller.sessions.tokens.values()))
    assert record["online_mode"] is True
    assert record["stream_source"] == "official_page_fallback"
    assert "online_stream_url" not in record


def test_downloaded_douyin_uses_local_player_and_starts_authoritative_timer(monkeypatch, tmp_path):
    from desktop.playback_controller import PlaybackController

    markdown_path = tmp_path / "task.md"
    markdown_path.write_text("# 抖音本地学习任务", encoding="utf-8")
    video_path = tmp_path / "downloaded.mp4"
    video_path.write_bytes(b"isolated-video-fixture")
    timer_calls = []
    monkeypatch.setattr(
        douyin_online,
        "resolve_online_stream",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("本地视频不得再次解析在线播放地址")),
    )
    monkeypatch.setattr(
        "desktop.playback_controller.assignment_sync.cached_rule_for_assignment",
        lambda _name: {"assignment_id": "assignment-douyin", "min_learning_seconds": 1200},
    )
    monkeypatch.setattr(
        "desktop.playback_controller.learning_timer.on_learning_start",
        lambda student_id, required_seconds, assignment_key: timer_calls.append(
            (student_id, required_seconds, assignment_key)
        ) or {"ok": True, "eligible": False, "effective_seconds": 0, "required_seconds": required_seconds},
    )
    controller = PlaybackController(
        sessions_path=tmp_path / "sessions.json",
        log_callback=lambda _message: None,
        run_on_ui=lambda *args: None,
        refresh_learning_list=lambda: None,
        student_context_provider=lambda: {"student_id": "测试学校::测试学生", "assignment_name": "抖音任务"},
    )
    monkeypatch.setattr(controller, "ensure_server", lambda: "http://127.0.0.1:1234")

    controller.open_player(
        markdown_path,
        {"id": "d1", "title": "抖音本地课", "url": "https://www.douyin.com/video/1"},
        video_path,
        open_browser=False,
    )

    record = next(iter(controller.sessions.tokens.values()))
    assert record["video_path"] == str(video_path.resolve())
    assert not record.get("online_mode")
    assert record["required_seconds"] == 1200
    assert timer_calls == [("测试学校::测试学生", 1200, "assignment-douyin")]
    assert record["authoritative_timer"]["eligible"] is False
