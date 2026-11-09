"""云端快照裁剪与本地字段保护（2026-11-04，0.9.11.2 平移兼容）。

真实 0.9.11.2 档案实测 18 MB（106 门课、2200+ 卡片），其中学生笔记 6.3 MB、
课程解析缓存 2.7 MB、本机绝对路径 2.7 MB —— 这些都不该上传：
既会顶到接口上限，也会把学生笔记和本机路径送到云端。

裁剪后约 1 MB。同时必须保证「云端快照回写本地」不会把本机的 task_dir/files
覆盖掉，否则换机同步一次就找不到视频文件。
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

from learning import progress_io  # noqa: E402
from workflows import cloud_profile  # noqa: E402


def _big_progress() -> dict:
    """按 0.9.11.2 的真实结构造一份「大」档案。"""
    items = {}
    for index in range(1, 201):
        items[f"video-{index:04d}"] = {
            "id": f"video-{index:04d}",
            "video_number": index,
            "index": index,
            "title": f"第 {index} 张卡",
            "day_key": f"day{1 + index // 50:02d}",
            "day_label": "第 1 天",
            "url": "https://www.bilibili.com/video/BV1xx411c7mD",
            "active": True,
            "task_dir": "C:/Users/someone/AppData/Local/StudyCheck/downloads/Day01/Video001_" + "x" * 60,
            "files": ["C:/Users/someone/AppData/Local/StudyCheck/downloads/Day01/video.mp4"],
            "asset_files": ["C:/Users/someone/AppData/Local/StudyCheck/downloads/Day01/a.pdf"],
            "note": "学生的课堂笔记" * 240,
            "completed": index % 3 == 0,
            "completed_at": "2026-11-04 10:00:00",
            "completion_state_updated_at": "2026-11-04 10:00:00.000000",
            "homework_status": "saved",
            "homework_updated_at": "2026-11-04 11:00:00",
            "homework_state_updated_at": "2026-11-04 11:00:00.000000",
            "homework_attachment_count": 1,
            "self_check_status": "checked",
            "self_check_updated_at": "2026-11-04 12:00:00.000000",
            "self_check_submission_id": "sub-1",
            "self_check_content_sha256": "a" * 64,
            "watch_sessions": {"s1": {"duration_seconds": 600, "watched_seconds": 600,
                                      "max_position_seconds": 600, "updated_at": "2026-11-04 10:00:00"}},
            "watch_summary": {
                "duration_seconds": 600, "effective_watch_seconds": 600,
                "effective_watch_ratio": 1.0, "max_position_seconds": 600,
                "max_position_ratio": 1.0, "last_position_seconds": 600,
                "session_count": 1, "last_event_at": "2026-11-04 10:00:00",
                "supervision_mode": "standard", "low_supervision_seconds": 0,
                "low_supervision_required_seconds": 0, "low_supervision_eligible": False,
                "internal_cache": "x" * 500,
            },
        }
    return {
        "courses": {
            "course-key": {
                "markdown_path": "C:/Users/someone/课程/电路基础.md",
                "title": "电路基础",
                "updated_at": "2026-11-04 12:00:00",
                "content_key": "abc123",
                "task_config": {"homework_fields": [{"key": "q1", "label": "解释电阻"}] * 50},
                "items": items,
            }
        }
    }


def _size(payload: dict) -> int:
    return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def test_snapshot_is_dramatically_smaller() -> None:
    progress = _big_progress()
    slim = cloud_profile.build_cloud_snapshot(progress)

    assert _size(slim) < _size(progress) * 0.35, (
        f"裁剪效果不足：{_size(progress)} → {_size(slim)}"
    )


def test_snapshot_drops_notes_paths_and_task_config() -> None:
    slim = cloud_profile.build_cloud_snapshot(_big_progress())
    course = slim["courses"]["course-key"]
    item = course["items"]["video-0001"]

    assert "task_config" not in course
    assert "note" not in item
    assert "task_dir" not in item
    assert "files" not in item
    assert "asset_files" not in item
    # 观看汇总里的冗余缓存字段也要去掉
    assert "internal_cache" not in item["watch_summary"]


def test_snapshot_keeps_everything_teachers_and_merge_need() -> None:
    slim = cloud_profile.build_cloud_snapshot(_big_progress())
    course = slim["courses"]["course-key"]
    item = course["items"]["video-0001"]

    assert course["markdown_path"].endswith("电路基础.md"), "教师端靠文件名匹配课程"
    assert course["updated_at"] == "2026-11-04 12:00:00"
    for key in ("id", "video_number", "title", "day_key", "url", "completed",
                "homework_status", "homework_updated_at", "self_check_status",
                "self_check_content_sha256", "watch_sessions"):
        assert key in item, f"云端合并/教师端需要 {key}"
    assert item["watch_summary"]["effective_watch_ratio"] == 1.0
    assert item["watch_summary"]["max_position_ratio"] == 1.0


def test_snapshot_keeps_progress_marker() -> None:
    progress = _big_progress()
    progress["courses"]["course-key"]["last_progress_marker"] = {"position_index": 12, "course_card_count": 200}
    slim = cloud_profile.build_cloud_snapshot(progress)
    assert slim["courses"]["course-key"]["last_progress_marker"]["position_index"] == 12


def test_snapshot_tolerates_garbage() -> None:
    assert cloud_profile.build_cloud_snapshot(None) == {"courses": {}}
    assert cloud_profile.build_cloud_snapshot({"courses": {"bad": "text"}}) == {"courses": {}}


def test_cloud_writeback_keeps_local_paths(tmp_path) -> None:
    """云端快照回写本地时，不能把本机 task_dir/files/task_config 抹掉。"""
    path = tmp_path / "learning_progress.json"
    path.write_text(json.dumps({
        "courses": {
            "course-key": {
                "markdown_path": "C:/本地/电路基础.md",
                "task_dir": "C:/本地/downloads/Day01",
                "files": ["C:/本地/downloads/Day01/video.mp4"],
                "task_config": {"homework_fields": []},
                "updated_at": "2026-11-03 09:00:00",
                "items": {"video-0001": {"completed": False}},
            }
        }
    }, ensure_ascii=False), encoding="utf-8")

    # 云端回来的快照（已裁剪，没有本机字段）
    cloud = {"courses": {"course-key": {
        "markdown_path": "C:/本地/电路基础.md",
        "updated_at": "2026-11-04 12:00:00",
        "items": {"video-0001": {"completed": True, "completed_at": "2026-11-04 12:00:00"}},
    }}}
    progress_io.save_progress(path, cloud)

    course = json.loads(path.read_text(encoding="utf-8"))["courses"]["course-key"]
    assert course["task_dir"] == "C:/本地/downloads/Day01"
    assert course["files"] == ["C:/本地/downloads/Day01/video.mp4"]
    assert course["task_config"] == {"homework_fields": []}
    assert course["updated_at"] == "2026-11-04 12:00:00", "更新更晚的时间要保留"
    assert course["items"]["video-0001"]["completed"] is True
