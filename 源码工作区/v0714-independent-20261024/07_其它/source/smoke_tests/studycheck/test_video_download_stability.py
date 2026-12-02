from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

from learning import video_items
from services import video_service


def _item(url: str, number: int) -> dict[str, object]:
    return {
        "url": url,
        "title": f"视频 {number}",
        "day_key": "day01",
        "day_label": "第 1 天",
        "video_number": number,
    }


def test_online_mode_skips_douyin_without_cookie_or_network(tmp_path: Path, monkeypatch) -> None:
    markdown_path = tmp_path / "course.md"
    markdown_path.write_text("test", encoding="utf-8")
    original_downloads = video_service.downloads_dir()
    cookie_reads: list[bool] = []
    try:
        video_service.set_downloads_dir(tmp_path / "downloads")
        monkeypatch.setattr(
            video_service,
            "load_douyin_cookie_dict_with_source",
            lambda *_args, **_kwargs: cookie_reads.append(True),
        )
        result = video_service.download_learning_videos(
            markdown_path,
            course={"title": "course", "items": []},
            markdown_video_items=[_item("https://www.douyin.com/video/12345678901", 1)],
            day_key=video_items.LEARNING_ALL_DAYS_KEY,
            download_douyin=False,
        )
    finally:
        video_service.set_downloads_dir(original_downloads)

    assert result["ok"] is True
    assert result["failed_count"] == 0
    assert result["online_count"] == 1
    assert result["retryable"] is False
    assert result["suggestion"] == ""
    assert result["results"][0]["skip_reason"] == "online_stream"
    assert result["results"][0]["engine"] == "online-player"
    assert cookie_reads == []


def test_mixed_course_downloads_bilibili_and_keeps_douyin_online(tmp_path: Path, monkeypatch) -> None:
    markdown_path = tmp_path / "mixed.md"
    markdown_path.write_text("test", encoding="utf-8")
    original_downloads = video_service.downloads_dir()

    class FakeYoutubeDL:
        def __init__(self, options):
            self.options = options

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def extract_info(self, _url, download=True):
            assert download is True
            output = Path(self.options["outtmpl"].replace("%(ext)s", "mp4"))
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(b"video")
            return {"title": "Bilibili", "filepath": str(output)}

    fake_yt_dlp = SimpleNamespace(YoutubeDL=FakeYoutubeDL)
    try:
        video_service.set_downloads_dir(tmp_path / "downloads")
        monkeypatch.setattr(video_service, "check_downloader_available", lambda: {"ok": True})
        monkeypatch.setitem(sys.modules, "yt_dlp", fake_yt_dlp)
        result = video_service.download_learning_videos(
            markdown_path,
            course={"title": "mixed", "items": []},
            markdown_video_items=[
                _item("https://www.douyin.com/video/12345678901", 1),
                _item("https://www.bilibili.com/video/BVtest", 2),
            ],
            day_key=video_items.LEARNING_ALL_DAYS_KEY,
            download_douyin=False,
        )
    finally:
        video_service.set_downloads_dir(original_downloads)

    assert result["ok"] is True
    assert result["failed_count"] == 0
    assert result["online_count"] == 1
    assert result["downloaded_or_existing_count"] == 1
    assert len(result["results"]) == 2
    local = next(item for item in result["results"] if item.get("files"))
    assert Path(local["files"][0]).is_file()


def test_explicit_douyin_download_remains_backward_compatible(tmp_path: Path, monkeypatch) -> None:
    markdown_path = tmp_path / "legacy.md"
    markdown_path.write_text("test", encoding="utf-8")
    original_downloads = video_service.downloads_dir()
    cookies = {"ttwid": "a", "odin_tt": "b", "passport_csrf_token": "c"}
    called: list[str] = []

    def fake_download(url, task_dir, *_args, **_kwargs):
        called.append(url)
        output = Path(task_dir) / "video.mp4"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"video")
        return {"ok": True, "files": [str(output)], "attempts": 1}

    try:
        video_service.set_downloads_dir(tmp_path / "downloads")
        monkeypatch.setattr(
            video_service,
            "load_douyin_cookie_dict_with_source",
            lambda *_args, **_kwargs: {"cookies": cookies, "source": "test", "errors": []},
        )
        monkeypatch.setattr(
            video_service,
            "verify_douyin_download_ready",
            lambda url, _cookies: {"ok": True, "download_url": url},
        )
        monkeypatch.setattr(video_service, "download_douyin_learning_item", fake_download)
        result = video_service.download_learning_videos(
            markdown_path,
            course={"title": "legacy", "items": []},
            markdown_video_items=[_item("https://www.douyin.com/video/12345678901", 1)],
            day_key=video_items.LEARNING_ALL_DAYS_KEY,
        )
    finally:
        video_service.set_downloads_dir(original_downloads)

    assert result["ok"] is True
    assert result["online_count"] == 0
    assert called == ["https://www.douyin.com/video/12345678901"]


def test_douyin_without_cookie_uses_public_browser_fallback(tmp_path: Path, monkeypatch) -> None:
    markdown_path = tmp_path / "public.md"
    markdown_path.write_text("test", encoding="utf-8")
    original_downloads = video_service.downloads_dir()
    calls: list[str] = []

    def fake_public(url, task_dir, _emit):
        calls.append(url)
        output = Path(task_dir) / "1234567890123456789.mp4"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"public-video")
        return {"ok": True, "files": [str(output)], "title": "public", "attempts": 1}

    try:
        video_service.set_downloads_dir(tmp_path / "downloads")
        monkeypatch.setattr(
            video_service,
            "load_douyin_cookie_dict_with_source",
            lambda *_args, **_kwargs: {"cookies": {}, "source": "none", "errors": []},
        )
        monkeypatch.setattr(video_service, "download_douyin_via_public_browser", fake_public)
        result = video_service.download_learning_videos(
            markdown_path,
            course={"title": "public", "items": []},
            markdown_video_items=[_item("https://www.douyin.com/video/1234567890123456789", 1)],
            day_key=video_items.LEARNING_ALL_DAYS_KEY,
        )
    finally:
        video_service.set_downloads_dir(original_downloads)

    assert result["ok"] is True
    assert result["failed_count"] == 0
    assert result["results"][0]["engine"] == "douyin-public-browser"
    assert Path(result["results"][0]["files"][0]).is_file()
    assert calls == ["https://www.douyin.com/video/1234567890123456789"]


def test_douyin_public_browser_failure_keeps_actionable_login_error(tmp_path: Path, monkeypatch) -> None:
    markdown_path = tmp_path / "public-fail.md"
    markdown_path.write_text("test", encoding="utf-8")
    original_downloads = video_service.downloads_dir()
    try:
        video_service.set_downloads_dir(tmp_path / "downloads")
        monkeypatch.setattr(
            video_service,
            "load_douyin_cookie_dict_with_source",
            lambda *_args, **_kwargs: {"cookies": {}, "source": "none", "errors": []},
        )
        monkeypatch.setattr(
            video_service,
            "download_douyin_via_public_browser",
            lambda *_args, **_kwargs: {"ok": False, "detail": "需要安全验证", "files": []},
        )
        result = video_service.download_learning_videos(
            markdown_path,
            course={"title": "public", "items": []},
            markdown_video_items=[_item("https://www.douyin.com/video/1234567890123456789", 1)],
            day_key=video_items.LEARNING_ALL_DAYS_KEY,
        )
    finally:
        video_service.set_downloads_dir(original_downloads)

    assert result["ok"] is False
    assert result["failed_count"] == 1
    assert "公开浏览器回退：需要安全验证" in result["results"][0]["detail"]
    assert "Edge/Chrome" in result["results"][0]["suggestion"]
