from pathlib import Path

from learning.md_parser import extract_video_items
from services.video_service import _filter_learning_items_by_day
from storage.runtime_utils import learning_video_id


def test_explicit_bilibili_parts_are_distinct_and_day_scoped(tmp_path: Path) -> None:
    md = tmp_path / "个人课程.md"
    md.write_text(
        "# 个人课程\n"
        "## Day01\n"
        "- 第 1 集 https://www.bilibili.com/video/BV1Xa4y1k7LU/?p=1\n"
        "## Day02\n"
        "- 第 2 集 https://www.bilibili.com/video/BV1Xa4y1k7LU/?p=2\n",
        encoding="utf-8",
    )
    items = extract_video_items(md)
    assert len(items) == 2
    assert [item["day_key"] for item in items] == ["day01", "day02"]
    assert [item["url"] for item in items] == [
        "https://www.bilibili.com/video/BV1Xa4y1k7LU/?p=1",
        "https://www.bilibili.com/video/BV1Xa4y1k7LU/?p=2",
    ]
    assert learning_video_id(items[0]["url"]) != learning_video_id(items[1]["url"])
    assert [item["url"] for item in _filter_learning_items_by_day(items, "day01")] == [items[0]["url"]]
    assert [item["url"] for item in _filter_learning_items_by_day(items, "day02")] == [items[1]["url"]]


def test_day_download_passes_explicit_part_to_yt_dlp(tmp_path: Path, monkeypatch) -> None:
    import sys
    from types import SimpleNamespace
    from services import video_service

    md = tmp_path / "course.md"
    md.write_text(
        "# 课程\n## Day01\n- https://www.bilibili.com/video/BV1Xa4y1k7LU/?p=1\n"
        "## Day02\n- https://www.bilibili.com/video/BV1Xa4y1k7LU/?p=2\n",
        encoding="utf-8",
    )
    items = extract_video_items(md)
    calls = []

    class FakeYoutubeDL:
        def __init__(self, options):
            self.options = options
        def __enter__(self):
            return self
        def __exit__(self, *_):
            return False
        def extract_info(self, url, download):
            calls.append((url, download, self.options["noplaylist"]))
            path = Path(self.options["outtmpl"].replace("%(ext)s", "mp4"))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"video-test")
            return {"title": "part", "_filename": str(path)}

    monkeypatch.setitem(sys.modules, "yt_dlp", SimpleNamespace(YoutubeDL=FakeYoutubeDL))
    monkeypatch.setattr(video_service, "check_downloader_available", lambda: {"ok": True})
    monkeypatch.setattr(video_service, "course_download_dir", lambda *_: tmp_path / "downloads")
    monkeypatch.setattr(video_service, "pending_download_items", lambda _md, _course, selected, _day: selected)
    monkeypatch.setattr(video_service, "filter_cleanup_protected_video_items", lambda _course, selected: selected)
    monkeypatch.setattr(video_service, "learning_task_dir", lambda _root, _item, _course_item, index: tmp_path / "downloads" / str(index))
    monkeypatch.setattr(video_service, "existing_local_files_for_item", lambda *_: [])
    monkeypatch.setattr(video_service, "bundled_ffmpeg_path", lambda: None)
    monkeypatch.setattr(video_service, "_run_adaptive_download_pool", lambda selected, _workers, worker, _lookup, _emit: [worker(i, item) for i, item in enumerate(selected, 1)])
    result = video_service.download_learning_videos(
        md, course={"items": []}, markdown_video_items=items, day_key="day02"
    )
    assert result["ok"]
    assert result["downloaded_or_existing_count"] == 1
    assert calls == [("https://www.bilibili.com/video/BV1Xa4y1k7LU/?p=2", True, True)]
