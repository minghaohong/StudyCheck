"""抖音真浏览器核查的远端核对测试（2026-12-04，补丁 D）。

resolve_douyin 的 live 链：页内嵌 JSON → 真浏览器（默认开）→ yt-dlp
（仅有会话时）。fixture/离线模式走不到 live，不启动浏览器。
全部用注入 + monkeypatch（页内嵌 JSON 固定返回 0，模拟 JS 校验壳），
不联网、不启动真实浏览器。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

TOOLS_ROOT = CLIENT_ROOT.parent / "tools" / "verify"
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))

import check_episode_md  # noqa: E402
from learning import duration_backfill  # noqa: E402

VIDEO_ID = "7374696816656403766"

VALID_DY_MD = """# 控样｜逐集作业

## 逐集学习任务

- P001 激光焊接第 1 讲｜02:53｜https://www.douyin.com/video/7374696816656403766
  - 题目：第 1 讲：结合本集内容，说明一个核心概念并给出可验证的操作步骤。
"""


def _remote(tmp_path: Path, **kwargs):
    return check_episode_md.RemoteResolver(cache_dir=tmp_path / "cache", **kwargs)


def _shell_page(monkeypatch):
    # 页内嵌 JSON 固定取不到（模拟 JS 校验壳）。
    monkeypatch.setattr(
        duration_backfill, "_fetch_douyin_duration_via_page", lambda *a, **k: 0
    )


def test_resolve_douyin_browser_live_no_cookie(tmp_path, monkeypatch):
    _shell_page(monkeypatch)
    resolver = _remote(
        tmp_path,
        douyin_browser_fetcher=lambda url: {"ok": True, "duration_seconds": 173},
    )
    assert resolver.resolve_douyin(VIDEO_ID) == (173, "live-browser")


def test_resolve_douyin_browser_result_is_cached(tmp_path, monkeypatch):
    _shell_page(monkeypatch)
    resolver = _remote(
        tmp_path,
        douyin_browser_fetcher=lambda url: {"ok": True, "duration_seconds": 173},
    )
    assert resolver.resolve_douyin(VIDEO_ID) == (173, "live-browser")
    # 第二次用离线解析器读缓存：浏览器结果已写入 24h 缓存，不再联网。
    offline = check_episode_md.RemoteResolver(cache_dir=tmp_path / "cache", offline=True)
    assert offline.resolve_douyin(VIDEO_ID) == (173, "cache")


def test_resolve_douyin_browser_disabled_reports_unavailable(tmp_path, monkeypatch):
    _shell_page(monkeypatch)
    resolver = _remote(tmp_path, douyin_browser=False)
    seconds, source = resolver.resolve_douyin(VIDEO_ID)
    assert seconds is None
    assert "douyin-live-unavailable" in source


def test_resolve_douyin_browser_failure_reports_unavailable(tmp_path, monkeypatch):
    _shell_page(monkeypatch)

    def _boom(url):
        raise RuntimeError("browser down")

    resolver = _remote(tmp_path, douyin_browser_fetcher=_boom)
    seconds, source = resolver.resolve_douyin(VIDEO_ID)
    assert seconds is None
    assert "douyin-live-unavailable" in source


def test_resolve_douyin_browser_non_video_reports_unavailable(tmp_path, monkeypatch):
    _shell_page(monkeypatch)
    resolver = _remote(
        tmp_path,
        douyin_browser_fetcher=lambda url: {"ok": False, "error_code": "NON_VIDEO_WORK",
                                            "duration_seconds": 0},
    )
    seconds, source = resolver.resolve_douyin(VIDEO_ID)
    assert seconds is None
    assert "douyin-live-unavailable" in source


def test_check_file_douyin_browser_source(tmp_path, monkeypatch):
    _shell_page(monkeypatch)
    path = tmp_path / "browser-dy.md"
    path.write_text(VALID_DY_MD, encoding="utf-8")
    resolver = _remote(
        tmp_path,
        douyin_browser_fetcher=lambda url: {"ok": True, "duration_seconds": 173},
    )
    result = check_episode_md.check_file(path, resolver)
    assert result["remote_checks"][0]["ok"] is True
    assert result["remote_checks"][0]["source"] == "live-browser"
    assert result["remote_checks"][0]["remote_seconds"] == 173
    assert [e for e in result["errors"] if "远端" in e] == []
