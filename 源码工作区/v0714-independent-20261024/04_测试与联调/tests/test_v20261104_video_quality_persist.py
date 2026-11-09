"""下载完成后把媒体检查结果写进课程任务记录（2026-11-04）。

学生报「没声音 / 播不动」时，光有下载返回值不够：返回值在界面上滚过去就没了。
这里验证质量结果会落到对应卡片的 `video_quality` 上，并且**只写质量字段**，
不改观看进度与作业状态。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from learning import progress_store  # noqa: E402
from services import video_service  # noqa: E402
from storage import runtime_utils  # noqa: E402

BILI = "https://www.bilibili.com/video/BV1xx411c7mD"


@pytest.fixture()
def course(tmp_path, monkeypatch):
    markdown = tmp_path / "电路基础.md"
    markdown.write_text("# 电路基础\n", encoding="utf-8")
    video = tmp_path / "video-0001.mp4"
    video.write_bytes(b"\x00" * 2048)
    progress_path = tmp_path / "learning_progress.json"
    key = runtime_utils.learning_course_key(markdown.resolve())
    progress_path.write_text(
        json.dumps({
            "courses": {
                key: {
                    "markdown_path": str(markdown),
                    "items": {
                        "video-0001": {
                            "id": "video-0001",
                            "url": BILI,
                            "completed": True,
                            "completed_at": "2026-11-04 10:00:00",
                            "homework_status": "saved",
                            "homework_updated_at": "2026-11-04 10:05:00",
                        }
                    },
                }
            }
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(progress_store, "LEARNING_PROGRESS_PATH", progress_path)
    return {"markdown": markdown, "video": video, "progress_path": progress_path, "key": key}


def _item(course) -> dict:
    payload = json.loads(course["progress_path"].read_text(encoding="utf-8"))
    return payload["courses"][course["key"]]["items"]["video-0001"]


def test_record_video_quality_writes_only_quality_fields(course) -> None:
    quality = {"checked_at": "2026-11-04 12:00:00", "result": "ok", "has_video": True,
               "has_audio": True, "duration": 600.0, "warnings": []}

    written = progress_store.record_video_quality(course["markdown"], {BILI: quality})

    assert written == 1
    item = _item(course)
    assert item["video_quality"] == quality
    # 观看与作业状态不能被动到
    assert item["completed"] is True
    assert item["completed_at"] == "2026-11-04 10:00:00"
    assert item["homework_status"] == "saved"
    assert item["homework_updated_at"] == "2026-11-04 10:05:00"


def test_record_video_quality_ignores_unknown_urls(course) -> None:
    assert progress_store.record_video_quality(
        course["markdown"], {"https://www.bilibili.com/video/OTHER": {"result": "ok"}}
    ) == 0
    assert "video_quality" not in _item(course)


def test_download_result_attaches_quality_and_persists(course) -> None:
    messages: list[str] = []
    completed = [{
        "url": BILI,
        "ok": True,
        "engine": "bilibili-ytdlp",
        "files": [str(course["video"])],
        "task_dir": str(course["video"].parent),
    }]

    video_service._attach_and_store_quality(course["markdown"], completed, messages.append)

    quality = completed[0]["quality"]
    assert quality["checked_at"]
    assert quality["size"] == 2048
    assert quality["download_engine"] == "bilibili-ytdlp"
    assert quality["source_files"] == [str(course["video"])]
    # 假 mp4 探测不出视频流：结果不能写成 ok
    assert quality["result"] in {"probe_partial", "probe_failed"}
    assert "no_audio_stream" in quality["warnings"]

    assert _item(course)["video_quality"]["size"] == 2048
    assert any("写入课程任务记录" in message for message in messages)


def test_skipped_items_are_not_reprobed(course) -> None:
    completed = [{
        "url": BILI, "ok": True, "skipped": True, "skip_reason": "local_exists",
        "files": [str(course["video"])],
    }]
    video_service._attach_and_store_quality(course["markdown"], completed, lambda _m: None)

    assert "quality" not in completed[0]
    assert "video_quality" not in _item(course)
