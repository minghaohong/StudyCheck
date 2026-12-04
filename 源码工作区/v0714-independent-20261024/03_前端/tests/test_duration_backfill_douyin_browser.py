"""抖音真浏览器核查测试（2026-12-04，补丁 D）：远端核对的 live 链加真浏览器一步。

背景：裸 HTTP 拉抖音作品页只能拿到 JS 校验壳（无内嵌 JSON），而下载器
的 Playwright 真浏览器执行 JS 后能读到 aweme_detail——同一批视频，
核对工具报远端 0/N，磁盘上却躺着 275/276 个 .mp4。本文件固定新链的口径：

1. 链路顺序：页内嵌 JSON → 真浏览器（无 Cookie）→ yt-dlp（仅有会话时）；
2. 真浏览器默认不开（``browser=False``）：导入/回填期不擅自启动浏览器，
   远端核对（resolve_douyin）才传 True；
3. 取不到就返回 0、不抛错、不写 1200；图文/音乐（NON_VIDEO_WORK）也是 0；
4. 环境变量 STUDYCHECK_DOUYIN_BROWSER=off 是逃生口（不启动浏览器）。

全部用注入 fetcher，不联网、不启动真实浏览器。
"""
from __future__ import annotations

import pytest

from learning import duration_backfill

VIDEO_ID = "7374696816656403766"


def _browser_ok(url):
    assert "7374696816656403766" in url
    return {"ok": True, "duration_seconds": 173}


def test_browser_step_runs_when_page_json_fails(monkeypatch):
    monkeypatch.delenv("STUDYCHECK_DOUYIN_BROWSER", raising=False)
    assert duration_backfill.fetch_douyin_duration_seconds(
        VIDEO_ID, page_fetcher=lambda url: "",
        browser=True, browser_fetcher=_browser_ok,
    ) == 173


def test_browser_step_reports_source(monkeypatch):
    monkeypatch.delenv("STUDYCHECK_DOUYIN_BROWSER", raising=False)
    seconds, source = duration_backfill.fetch_douyin_duration_seconds(
        VIDEO_ID, page_fetcher=lambda url: "",
        browser=True, browser_fetcher=_browser_ok, return_source=True,
    )
    assert (seconds, source) == (173, "browser")


def test_page_source_label(monkeypatch):
    monkeypatch.delenv("STUDYCHECK_DOUYIN_BROWSER", raising=False)
    html = '{"aweme_detail":{"video":{"download_addr":{"duration":173000}}}}'
    assert duration_backfill.fetch_douyin_duration_seconds(
        VIDEO_ID, page_fetcher=lambda url: html, return_source=True
    ) == (173, "page")


def test_page_json_beats_browser(monkeypatch):
    # 页内嵌 JSON 拿到时长时，不启动浏览器（注入的 browser_fetcher 会炸）。
    monkeypatch.delenv("STUDYCHECK_DOUYIN_BROWSER", raising=False)

    def _must_not_run(url):
        raise AssertionError("browser must not run when page JSON works")

    html = '{"aweme_detail":{"video":{"download_addr":{"duration":173000}}}}'
    assert duration_backfill.fetch_douyin_duration_seconds(
        VIDEO_ID, page_fetcher=lambda url: html,
        browser=True, browser_fetcher=_must_not_run,
    ) == 173


def test_browser_off_by_default(monkeypatch):
    # 默认不开浏览器：页内嵌 JSON 失败、无会话时返回 0（不启动真实浏览器）。
    monkeypatch.delenv("STUDYCHECK_DOUYIN_BROWSER", raising=False)
    monkeypatch.delenv("STUDYCHECK_DOUYIN_COOKIE_FILE", raising=False)
    monkeypatch.delenv("STUDYCHECK_DOUYIN_COOKIE_BROWSER", raising=False)
    assert duration_backfill.fetch_douyin_duration_seconds(
        VIDEO_ID, page_fetcher=lambda url: ""
    ) == 0


def test_browser_failure_returns_zero(monkeypatch):
    monkeypatch.delenv("STUDYCHECK_DOUYIN_BROWSER", raising=False)

    def _boom(url):
        raise RuntimeError("browser down")

    assert duration_backfill.fetch_douyin_duration_seconds(
        VIDEO_ID, page_fetcher=lambda url: "",
        browser=True, browser_fetcher=_boom,
    ) == 0


def test_browser_non_video_work_returns_zero(monkeypatch):
    # 图文/音乐作品：浏览器返回 NON_VIDEO_WORK，没有片长，记 0、不抛错。
    monkeypatch.delenv("STUDYCHECK_DOUYIN_BROWSER", raising=False)
    assert duration_backfill.fetch_douyin_duration_seconds(
        VIDEO_ID, page_fetcher=lambda url: "",
        browser=True,
        browser_fetcher=lambda url: {"ok": False, "error_code": "NON_VIDEO_WORK",
                                     "duration_seconds": 0},
    ) == 0


def test_browser_env_off_disables_browser(monkeypatch):
    monkeypatch.setenv("STUDYCHECK_DOUYIN_BROWSER", "off")
    assert duration_backfill.fetch_douyin_duration_seconds(
        VIDEO_ID, page_fetcher=lambda url: "",
        browser=True, browser_fetcher=_browser_ok,
    ) == 0


def test_browser_seconds_value_accepted(monkeypatch):
    # browser_fetcher 直接回秒数也认（与 yt-dlp 注入同口径）。
    monkeypatch.delenv("STUDYCHECK_DOUYIN_BROWSER", raising=False)
    assert duration_backfill.fetch_douyin_duration_seconds(
        VIDEO_ID, page_fetcher=lambda url: "",
        browser=True, browser_fetcher=lambda url: 200,
    ) == 200


def test_browser_invalid_duration_returns_zero(monkeypatch):
    # 浏览器回了超限/非法时长：validate 拦下，返回 0。
    monkeypatch.delenv("STUDYCHECK_DOUYIN_BROWSER", raising=False)
    assert duration_backfill.fetch_douyin_duration_seconds(
        VIDEO_ID, page_fetcher=lambda url: "",
        browser=True,
        browser_fetcher=lambda url: {"ok": True, "duration_seconds": 99999},
    ) == 0
