"""yt-dlp 就绪判断必须按实际跑的那批条目算，不能只按 pending 算。

背景（2026-12-03 陈钰莹 39 集视觉课）：33 集已下、6 集反复失败；
重试时那 6 条非抖音视频报“视频下载组件没有准备好。”，换热点也没用。
根因：download_learning_videos 里 has_non_douyin_links 是按 pending_items
算的，而下载池跑的是 selected_items。pending 会排除已耗尽
（download_failed_attempts >= 3 且有 last_error）和已有本地文件的条目，
所以一批里只剩耗尽的非抖音条目时，pending 里没有非抖音链接，
yt_dlp 根本不会被导入，剩下的条目走到逐条分支就误报组件没准备好——
即使 yt-dlp 装得好好的。修法：按 selected_items 判断。
"""

import sys
from pathlib import Path
from types import SimpleNamespace

from learning.md_parser import extract_video_items
from services import video_service

BILI_URL = "https://www.bilibili.com/video/BV1Xa4y1k7LU/?p=1"
DOUYIN_URL = "https://www.douyin.com/video/7312345678901234567"


class FakeYoutubeDL:
    """只落一个假 mp4，证明 yt-dlp 分支真的跑到了。"""

    def __init__(self, options):
        self.options = options

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def extract_info(self, url, download):
        path = Path(self.options["outtmpl"].replace("%(ext)s", "mp4"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"video-test")
        return {"title": "part", "_filename": str(path)}


def _patch_common(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "yt_dlp", SimpleNamespace(YoutubeDL=FakeYoutubeDL))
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


def _exhausted_item(url):
    return {"url": url, "download_failed_attempts": 3, "download_last_error": "上次下载失败"}


def _no_not_ready(result):
    rows = result.get("results", [])
    assert not any(row.get("error") == "视频下载组件没有准备好。" for row in rows), result


def test_exhausted_bilibili_item_still_reaches_yt_dlp(tmp_path, monkeypatch):
    """pending 为空（仅剩一条已耗尽的 B 站视频）时也不能误报组件没准备好。"""
    md = tmp_path / "course.md"
    md.write_text("# 课程\n## Day01\n- %s\n" % BILI_URL, encoding="utf-8")
    items = extract_video_items(md)
    assert len(items) == 1
    _patch_common(monkeypatch, tmp_path)
    result = video_service.download_learning_videos(
        md,
        course={"items": [_exhausted_item(BILI_URL)]},
        markdown_video_items=items,
        day_key="day01",
    )
    _no_not_ready(result)
    assert result["ok"]
    assert result["downloaded_or_existing_count"] == 1
    assert result["results"][0]["files"], result


def test_mixed_day_with_only_douyin_pending_still_imports_yt_dlp(tmp_path, monkeypatch):
    """pending 里只有抖音条目、已耗尽的 B 站条目在 selected 里时同样不能误报。"""
    md = tmp_path / "course.md"
    md.write_text(
        "# 课程\n## Day01\n- %s\n- %s\n" % (BILI_URL, DOUYIN_URL),
        encoding="utf-8",
    )
    items = extract_video_items(md)
    assert len(items) == 2
    _patch_common(monkeypatch, tmp_path)
    result = video_service.download_learning_videos(
        md,
        course={"items": [_exhausted_item(BILI_URL), {"url": DOUYIN_URL}]},
        markdown_video_items=items,
        day_key="day01",
        download_douyin=False,
    )
    _no_not_ready(result)
    by_url = {row.get("url"): row for row in result.get("results", [])}
    assert by_url[BILI_URL]["ok"] is True
    assert by_url[DOUYIN_URL].get("skip_reason") == "online_stream"


def test_genuinely_missing_yt_dlp_reports_unavailable_with_detail(tmp_path, monkeypatch):
    """yt-dlp 真缺失时，整批应直接报“组件不可用。”并带上真实原因，而不是逐条报没准备好。"""
    md = tmp_path / "course.md"
    md.write_text("# 课程\n## Day01\n- %s\n" % BILI_URL, encoding="utf-8")
    items = extract_video_items(md)
    monkeypatch.setitem(sys.modules, "yt_dlp", None)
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
    result = video_service.download_learning_videos(
        md,
        course={"items": []},
        markdown_video_items=items,
        day_key="day01",
    )
    assert result["ok"] is False
    assert result["error"] == "视频下载组件不可用。"
    assert str(result.get("detail") or "").strip(), result
    _no_not_ready(result)
