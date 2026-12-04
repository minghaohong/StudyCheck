"""抖音时长自补测试（2026-12-04，item01 补丁 B）：导入期平台补长 + 无本地文件时先问平台。

本文件固定三条口径（与 B 站导入期补长同口径）：

1. 只补「真的没有」的卡，已有声明值一律不动；
2. 取不到就留 0，**不许**写 1200、**不许**估算；每次回填写清来源；
3. 抖音无会话时取不到是真实结果（2026-12-04 MING 实测：页内嵌 JSON 只有
   JS 校验壳、aweme/detail 403、yt-dlp 报需 Cookie），函数返回 0、不抛错。

全部用注入 fetcher，不联网、不依赖真实抖音/B 站。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from learning import duration_backfill, file_locator


def _touch(path: Path, size: int = 1024) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0" * size)
    return path


def _patch_media(monkeypatch, mapping: dict[str, Path | None], *, probe=None) -> None:
    """让 ``first_existing_video_file`` 按标题返回预置文件（None = 无本地文件）。"""

    def _first_existing(item: dict[str, Any]) -> Path | None:
        return mapping.get(str(item.get("title") or ""))

    monkeypatch.setattr(file_locator, "first_existing_video_file", _first_existing)

    if probe is not None:
        from services import douyin_browser_download

        monkeypatch.setattr(douyin_browser_download, "probe_video", probe)


DY_URL = "https://www.douyin.com/video/7374696816656403766"
DY_URL_2 = "https://www.douyin.com/video/7374698534412553535"
DY_NOTE_URL = "https://www.douyin.com/note/7374696816656403766"
BV_URL = "https://www.bilibili.com/video/BV1tDsgzxECr/?p=1"


@pytest.mark.parametrize("url,expected", [
    (DY_URL, "7374696816656403766"),
    ("https://www.douyin.com/video/7374696816656403766?previous_page=app_code_link", "7374696816656403766"),
    ("https://m.douyin.com/video/7374696816656403766", "7374696816656403766"),
    ("https://www.iesdouyin.com/video/7374696816656403766", "7374696816656403766"),
    (DY_NOTE_URL, ""),
    ("https://v.douyin.com/abcDEF1/", ""),
    (BV_URL, ""),
    ("", ""),
])
def test_extract_douyin_video_id(url, expected):
    assert duration_backfill.extract_douyin_video_id(url) == expected


@pytest.mark.parametrize("html,expected", [
    ('{"video":{"download_addr":{"duration":173000}}}', 173),
    ('{"video":{"download_addr":{"duration":173}}}', 173),
    ('{"video":{"duration":252}}', 252),
    ('{"video":{"download_addr":{"duration":0}}}', 0),
    ("<html><body></body></html>", 0),  # JS 校验壳：无时长字段
    ("", 0),
])
def test_douyin_seconds_from_page_html(html, expected):
    assert duration_backfill._douyin_seconds_from_page_html(html) == expected


def test_fetch_douyin_duration_prefers_page_json(monkeypatch):
    monkeypatch.delenv("STUDYCHECK_DOUYIN_COOKIE_FILE", raising=False)
    monkeypatch.delenv("STUDYCHECK_DOUYIN_COOKIE_BROWSER", raising=False)
    html = '{"aweme_detail":{"video":{"download_addr":{"duration":173000}}}}'
    assert duration_backfill.fetch_douyin_duration_seconds(
        "7374696816656403766", page_fetcher=lambda url: html
    ) == 173


def test_fetch_douyin_duration_uses_ytdlp_when_injected(monkeypatch):
    monkeypatch.delenv("STUDYCHECK_DOUYIN_COOKIE_FILE", raising=False)
    monkeypatch.delenv("STUDYCHECK_DOUYIN_COOKIE_BROWSER", raising=False)
    assert duration_backfill.fetch_douyin_duration_seconds(
        "7374696816656403766",
        page_fetcher=lambda url: "",
        ytdlp_fetcher=lambda url: {"duration": 200},
    ) == 200


def test_fetch_douyin_duration_returns_zero_without_session(monkeypatch):
    # 无会话、无注入：三条路都取不到是真实结果，返回 0、不抛错、不写 1200。
    monkeypatch.delenv("STUDYCHECK_DOUYIN_COOKIE_FILE", raising=False)
    monkeypatch.delenv("STUDYCHECK_DOUYIN_COOKIE_BROWSER", raising=False)
    assert duration_backfill.fetch_douyin_duration_seconds(
        "7374696816656403766", page_fetcher=lambda url: ""
    ) == 0


def test_fetch_platform_duration_douyin_branch():
    assert duration_backfill.fetch_platform_duration_seconds(
        DY_URL, douyin_fetcher=lambda video_id: 173
    ) == 173
    assert duration_backfill.fetch_platform_duration_seconds(DY_NOTE_URL) == 0
    assert duration_backfill.fetch_platform_duration_seconds("https://example.com/x") == 0


def test_fill_missing_durations_douyin_and_cache():
    calls: list[str] = []

    def _douyin(video_id: str) -> int:
        calls.append(video_id)
        return 173

    tasks = [
        {"title": "抖音一", "url": DY_URL, "video_duration_seconds": 0, "watch_required_seconds": 0},
        {"title": "抖音二", "url": DY_URL, "video_duration_seconds": 0, "watch_required_seconds": 0},
        {"title": "抖音三", "url": DY_URL_2, "video_duration_seconds": 0, "watch_required_seconds": 0},
        {"title": "图文", "url": DY_NOTE_URL, "video_duration_seconds": 0},
        {"title": "已有", "url": DY_URL, "video_duration_seconds": 600, "watch_required_seconds": 600},
    ]
    stats = duration_backfill.fill_missing_durations_from_platform(
        tasks, douyin_fetcher=_douyin
    )
    assert stats["filled"] == 3
    assert stats["douyin_queried"] == 2  # 同一作品 id 只请求一次
    assert stats["not_applicable"] == 1  # 图文不参与
    assert calls == ["7374696816656403766", "7374698534412553535"]
    assert tasks[0]["video_duration_seconds"] == 173
    assert tasks[0]["watch_required_seconds"] == 173
    assert tasks[1]["video_duration_seconds"] == 173
    assert tasks[2]["video_duration_seconds"] == 173
    assert tasks[3]["video_duration_seconds"] == 0
    assert tasks[4]["video_duration_seconds"] == 600  # 已有声明不动


def test_fill_missing_durations_douyin_failure_leaves_zero():
    stats = duration_backfill.fill_missing_durations_from_platform(
        [{"title": "抖音", "url": DY_URL, "video_duration_seconds": 0}],
        douyin_fetcher=lambda video_id: 0,
    )
    assert stats["filled"] == 0
    assert stats["failed"] == 1


def test_backfill_no_media_asks_platform_first(monkeypatch):
    _patch_media(monkeypatch, {"无本地文件": None})
    course = {"items": {
        "a": {"title": "无本地文件", "url": DY_URL, "video_duration_seconds": 0},
    }}
    stats = duration_backfill.backfill_course_from_media(
        course, platform_fetcher=lambda url: 173
    )
    assert stats["platform_filled"] == 1
    assert stats["no_media"] == 0
    assert course["items"]["a"]["video_duration_seconds"] == 173
    assert stats["filled_source_by_url"] == {DY_URL: "platform"}


def test_backfill_platform_failure_still_counts_no_media(monkeypatch):
    _patch_media(monkeypatch, {"无本地文件": None})
    course = {"items": {
        "a": {"title": "无本地文件", "url": DY_URL, "video_duration_seconds": 0},
    }}
    stats = duration_backfill.backfill_course_from_media(
        course, platform_fetcher=lambda url: 0
    )
    assert stats["platform_filled"] == 0
    assert stats["platform_failed"] == 1
    assert stats["no_media"] == 1
    assert course["items"]["a"]["video_duration_seconds"] == 0  # 绝不写 1200


def test_backfill_platform_lookup_can_be_disabled(monkeypatch):
    _patch_media(monkeypatch, {"无本地文件": None})
    course = {"items": {
        "a": {"title": "无本地文件", "url": DY_URL, "video_duration_seconds": 0},
    }}
    stats = duration_backfill.backfill_course_from_media(
        course, platform_fetcher=lambda url: 173, platform_lookup=False
    )
    assert stats["platform_filled"] == 0
    assert stats["platform_failed"] == 0
    assert stats["no_media"] == 1
    assert course["items"]["a"]["video_duration_seconds"] == 0
