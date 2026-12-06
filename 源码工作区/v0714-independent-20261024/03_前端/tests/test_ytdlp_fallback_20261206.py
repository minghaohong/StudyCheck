"""公开浏览器失败后自动走 yt-dlp 回退（2026-12-06）。

背景：抖音下载 99.4% 走无 Cookie 公开浏览器回退；浏览器那条路失败后
（ENGINE_BROKEN / PARSE_FAILED / 超时等可重试失败）没有任何后续尝试，
直接记失败——用户只能手动用 yt-dlp 远程补（如陈钰莹的 6 个视频）。
修法：在无 Cookie 分支里，公开浏览器返回 retryable=True 时调
_download_douyin_via_ytdlp_fallback 再试一次；yt-dlp 也失败则保持原错误
分类不变。NON_VIDEO_WORK / VIDEO_GONE 不进回退（仍记“不适用”跳过）。
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from learning.md_parser import extract_video_items
from services import video_service
from services.douyin_dl.engine import base as dl_base

ENGINE_BROKEN_URL = "https://www.douyin.com/video/7003313604732701955"
NON_VIDEO_URL = "https://www.douyin.com/video/7324131180935138575"

CALLS: list = []
MODE = {"download": "ok", "health": True}


@pytest.fixture(autouse=True)
def _reset_fallback_state():
    CALLS.clear()
    MODE["download"] = "ok"
    MODE["health"] = True
    yield
    CALLS.clear()


class FakeYtDlpAdapter:
    """只落一个假 mp4，证明回退真的跑到了；mode 由 MODE 控制。"""

    def health(self):
        return MODE["health"]

    def download(self, task, emit):
        CALLS.append(("download", str(task.url)))
        outdir = Path(task.output_dir)
        if MODE["download"] == "ok":
            path = outdir / "7003313604732701955.mp4"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fake-video")
            return dl_base.DouyinResult(
                ok=True, url=task.url, source="yt_dlp", title="t",
                files=[str(path)], attempts=1,
            )
        return dl_base.DouyinResult(
            ok=False, url=task.url, source="yt_dlp",
            failure_reason="cookie_missing", retryable=True,
            error="fake auth required", error_code="AUTH_REQUIRED", attempts=1,
        )


def _public_browser_result(error_code, retryable):
    return {
        "ok": False,
        "engine": "douyin-public-browser",
        "failure_reason": "public_browser_download_failed",
        "error_code": error_code,
        "retryable": retryable,
        "error": "fake public browser failed: %s" % error_code,
        "detail": "fake detail",
        "suggestion": "fake suggestion",
        "files": [],
    }


def _patch_common(monkeypatch, tmp_path, public_result):
    monkeypatch.setitem(sys.modules, "yt_dlp", SimpleNamespace(YoutubeDL=object))
    monkeypatch.setattr(video_service, "check_downloader_available", lambda: {"ok": True})
    monkeypatch.setattr(video_service, "course_download_dir", lambda *_: tmp_path / "downloads")
    monkeypatch.setattr(video_service, "filter_cleanup_protected_video_items", lambda _course, selected: selected)
    monkeypatch.setattr(
        video_service,
        "learning_task_dir",
        lambda _root, _item, _course_item, index: tmp_path / "downloads" / str(index),
    )
    monkeypatch.setattr(video_service, "existing_local_files_for_item", lambda *_: [])
    monkeypatch.setattr(video_service, "bundled_ffmpeg_path", lambda: None)
    monkeypatch.setattr(
        video_service,
        "_run_adaptive_download_pool",
        lambda selected, _workers, worker, _lookup, _emit: [
            worker(i, item) for i, item in enumerate(selected, 1)
        ],
    )
    monkeypatch.setattr(
        video_service, "_load_cookie_info_cached",
        lambda *_: {"cookies": {}, "source": "test", "errors": []},
    )
    monkeypatch.setattr(
        video_service, "download_douyin_via_public_browser",
        lambda *_args, **_kwargs: dict(public_result),
    )
    import services.douyin_dl.engine.yt_dlp_source as ytdlp_module
    monkeypatch.setattr(ytdlp_module, "YtDlpSourceAdapter", FakeYtDlpAdapter)


def _run_one(tmp_path, monkeypatch, url, public_result):
    md = tmp_path / "course.md"
    md.write_text("# 课程\n## Day01\n- %s\n" % url, encoding="utf-8")
    items = extract_video_items(md)
    assert len(items) == 1
    _patch_common(monkeypatch, tmp_path, public_result)
    return video_service.download_learning_videos(
        md,
        course={"items": [{"url": url}]},
        markdown_video_items=items,
        day_key="day01",
    )


def test_public_browser_engine_broken_falls_back_to_ytdlp(tmp_path, monkeypatch):
    """公开浏览器 ENGINE_BROKEN 时，yt-dlp 回退成功即整条记成功。"""
    result = _run_one(tmp_path, monkeypatch, ENGINE_BROKEN_URL, _public_browser_result("ENGINE_BROKEN", True))
    assert result["ok"]
    row = result["results"][0]
    assert row["ok"] is True
    assert row["engine"] == "douyin-yt-dlp-fallback"
    assert row["files"], row
    assert CALLS == [("download", ENGINE_BROKEN_URL)]


def test_ytdlp_also_fails_keeps_original_error_code(tmp_path, monkeypatch):
    """yt-dlp 也失败时，保持公开浏览器原来的错误分类，不伪造成功、不改码。"""
    md = tmp_path / "course.md"
    md.write_text("# 课程\n## Day01\n- %s\n" % ENGINE_BROKEN_URL, encoding="utf-8")
    items = extract_video_items(md)
    _patch_common(monkeypatch, tmp_path, _public_browser_result("ENGINE_BROKEN", True))
    MODE["download"] = "fail"
    result = video_service.download_learning_videos(
        md,
        course={"items": [{"url": ENGINE_BROKEN_URL}]},
        markdown_video_items=items,
        day_key="day01",
    )
    row = result["results"][0]
    assert row["ok"] is False
    assert row["error_code"] == "ENGINE_BROKEN"
    assert row["failure_reason"] == "public_browser_download_failed"
    assert CALLS == [("download", ENGINE_BROKEN_URL)]


def test_non_video_work_never_tries_ytdlp(tmp_path, monkeypatch):
    """图文/音乐作品仍记“不适用”跳过，根本不调 yt-dlp。"""
    result = _run_one(tmp_path, monkeypatch, NON_VIDEO_URL, _public_browser_result("NON_VIDEO_WORK", False))
    assert result["ok"]
    row = result["results"][0]
    assert row["ok"] is True
    assert row.get("skipped") is True
    assert row.get("skip_reason") == "non_video_work"
    assert CALLS == []


def test_ytdlp_unavailable_skips_fallback(tmp_path, monkeypatch):
    """yt-dlp 不可用（health=False）时直接按原失败记录，不崩。"""
    md = tmp_path / "course.md"
    md.write_text("# 课程\n## Day01\n- %s\n" % ENGINE_BROKEN_URL, encoding="utf-8")
    items = extract_video_items(md)
    _patch_common(monkeypatch, tmp_path, _public_browser_result("ENGINE_BROKEN", True))
    MODE["health"] = False
    result = video_service.download_learning_videos(
        md,
        course={"items": [{"url": ENGINE_BROKEN_URL}]},
        markdown_video_items=items,
        day_key="day01",
    )
    row = result["results"][0]
    assert row["ok"] is False
    assert row["error_code"] == "ENGINE_BROKEN"
    assert CALLS == []
