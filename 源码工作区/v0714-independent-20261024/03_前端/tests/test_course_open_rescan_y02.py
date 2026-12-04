"""Y02：打开 / 重启课程时自动重扫下载状态（铭浩 2026-12-04 00:21 拍板）。

复现场景（陈钰莹 2026-12-03 报告 §七.2，视觉学习第一期 39 集）：
上次下载跑完是「33 已下载、6 失败」，6 个视频随后由外部工具补齐为
``video.mp4`` 放进规范任务目录；再打开课程，界面仍显示旧的 33/6，
要点「重新体检」才刷新。

根因（已在 HEAD 代码上证实）：
* 旧的下载汇总文案（``web_desktop_app.py:1989`` 的「已下载 X 项，Y 项失败」）
  只在下载动作跑完时写一次，页面加载（``loadLocalState`` → ``/api/state``）
  从不重算；
* 快照 ``state._course_items`` 只认卡上记的 ``files`` 与已登记的 ``task_dir``，
  卡上 ``task_dir`` 是旧机器绝对路径（或为空）时，规范目录里的新文件认不出来；
  体检 ``self_repair._unregistered_media`` 能认出来，靠的是多扫一个按当前
  下载根重建的规范目录 —— 快照里缺的正是这一口径。

修复（只读重扫，不写进度、不删文件）：
* ``learning.file_locator.first_existing_video_file_in_rebuilt_dir``：按当前
  下载根重建规范目录并找非空视频（与 ``learning_task_dir`` 回退分支同算法）；
* ``web_desktop.state``：快照每卡多扫重建目录；``course.download_summary``
  每次快照按磁盘现态现算（已下载 / 失败 / 待下载），重扫失败时 ``error`` 非空；
* ``web_ui_probe/app.js``：``loadLocalState`` 每次渲染该汇总（打开课程、
  软件重启后首次加载、「刷新状态」都走这条路）。

本文件全部用 pytest 临时目录与合成数据，无真实网络访问。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from learning import file_locator, video_items
from storage import runtime_utils
from web_desktop import state

BILI = "https://www.bilibili.com/video/BV1nkpm6bEPJ/"


def _rebuilt_dir(download_dir: Path, *, day_key: str, number: int, title: str) -> Path:
    """与学习任务目录规范算法一致的期望路径（测试侧独立算一遍，不抄实现）。"""
    return (
        download_dir
        / video_items.day_dir_name(day_key, safe_filename=runtime_utils.safe_filename)
        / video_items.video_dir_name(number, title, safe_filename=runtime_utils.safe_filename)
    )


def _y02_course(tmp_path: Path, *, downloaded: int = 33, externally_completed: int = 6) -> tuple[dict[str, Any], Path]:
    """Y02 旧态夹具：39 集里 33 集已在登记目录、6 集失败满 3 次、文件只在重建目录。

    6 个外部补齐的视频：卡上 ``files`` 为空、``task_dir`` 指向不存在的旧机器
    路径、失败计数已到上限；真实非空 ``video.mp4`` 只放在重建规范目录里。
    """
    download_dir = tmp_path / "downloads" / "visual-1"
    items: dict[str, Any] = {}
    # 报告里的 6 集标题，放在后 6 集（34–39）上：前 33 集是已登记的已下载。
    titles = {
        34: "图像读取与显示",
        35: "图像色彩空间转换",
        36: "图像对象的创建与赋值",
        37: "OpenCV 自带颜色表操作",
        38: "图像像素的逻辑操作",
        39: "轮廓发现",
    }
    for index in range(1, downloaded + externally_completed + 1):
        title = titles.get(index, f"视频 {index}")
        video_id = f"v{index:02d}"
        if index <= downloaded:
            task_dir = tmp_path / "downloads" / "visual-1" / "Day01" / f"Video{index:03d}_{title}"
            video = task_dir / "video.mp4"
            video.parent.mkdir(parents=True, exist_ok=True)
            video.write_bytes(b"\x00" * 128)
            items[video_id] = {
                "index": index,
                "video_number": index,
                "title": title,
                "day_key": "day01",
                "url": f"{BILI}{index}",
                "files": [str(video)],
                "task_dir": str(task_dir),
            }
        else:
            rebuilt = _rebuilt_dir(download_dir, day_key="day01", number=index, title=title)
            video = rebuilt / "video.mp4"
            video.parent.mkdir(parents=True, exist_ok=True)
            video.write_bytes(b"\x00" * 1024)
            items[video_id] = {
                "index": index,
                "video_number": index,
                "title": title,
                "day_key": "day01",
                "url": f"{BILI}{index}",
                "files": [],
                # 旧机器绝对路径：磁盘上不存在，旧实现到此为止就认不出来了。
                "task_dir": str(tmp_path / "old-machine" / "D" / "Users" / "someone" / f"Video{index:03d}_{title}"),
                "download_failed_attempts": 3,
                "download_last_error": "视频下载组件没有准备好",
            }
    course = {
        "title": "视觉学习第一期",
        "markdown_path": str(tmp_path / "visual-1.md"),
        "download_dir": str(download_dir),
        "items": items,
    }
    return course, download_dir


def test_open_course_rescans_externally_completed_videos(tmp_path: Path) -> None:
    """核心场景：外部补齐的 6 集，打开课程就应显示已下载，不再是 33/6。"""
    course, _ = _y02_course(tmp_path)
    items = {item["id"]: item for item in state._course_items(course)}
    assert len(items) == 39
    for index in (34, 35, 36, 37, 38, 39):
        item = items[f"v{index:02d}"]
        assert item["downloaded"] is True, f"第 {index} 集外部已补齐，打开课程仍显示未下载"
        assert item["needs_download"] is False
        assert item["playback_mode"] == "local"
    summary = state._download_summary(course, list(items.values()))
    assert summary["total_videos"] == 39
    assert summary["downloaded"] == 39, "重扫后应为 39 已下载，不再是旧的 33"
    assert summary["failed"] == 0, "6 集文件已在，失败数应归零，不再是旧的 6"
    assert summary["pending"] == 0
    assert summary["error"] == ""


def test_summary_counts_failed_only_when_file_still_missing(tmp_path: Path) -> None:
    """失败数的口径：没文件且失败满 3 次才算失败；有文件就不算。"""
    course, _ = _y02_course(tmp_path)
    # 拿掉其中 1 集的重建目录文件：它应重新回到「失败」，其余 5 集仍是已下载。
    missing = _rebuilt_dir(
        Path(course["download_dir"]), day_key="day01", number=34, title="图像读取与显示"
    ) / "video.mp4"
    missing.unlink()
    items = list(state._course_items(course))
    summary = state._download_summary(course, items)
    assert summary == {
        "total_videos": 39,
        "downloaded": 38,
        "failed": 1,
        "pending": 0,
        "rescan_error_count": 0,
        "rescan_errors": [],
        "error": "",
        "scanned_at": summary["scanned_at"],
    }


def test_zero_byte_shell_in_rebuilt_dir_is_not_downloaded(tmp_path: Path) -> None:
    """0 字节空壳不算已下载：重建目录里只有一个空壳时，仍应显示待下载/失败。"""
    download_dir = tmp_path / "downloads" / "visual-1"
    rebuilt = _rebuilt_dir(download_dir, day_key="day01", number=2, title="图像读取与显示")
    shell = rebuilt / "video.mp4"
    shell.parent.mkdir(parents=True, exist_ok=True)
    shell.write_bytes(b"")
    course = {
        "title": "视觉学习第一期",
        "markdown_path": str(tmp_path / "visual-1.md"),
        "download_dir": str(download_dir),
        "items": {
            "v02": {
                "index": 2,
                "video_number": 2,
                "title": "图像读取与显示",
                "day_key": "day01",
                "url": f"{BILI}2",
                "files": [],
                "task_dir": str(tmp_path / "old-machine" / "Video002_xxx"),
                "download_failed_attempts": 3,
                "download_last_error": "视频下载组件没有准备好",
            }
        },
    }
    items = {item["id"]: item for item in state._course_items(course)}
    assert items["v02"]["downloaded"] is False
    assert items["v02"]["needs_download"] is True
    summary = state._download_summary(course, list(items.values()))
    assert (summary["downloaded"], summary["failed"], summary["pending"]) == (0, 1, 0)


def test_rescan_failure_is_reported_not_silently_reused(tmp_path: Path, monkeypatch) -> None:
    """重扫失败要如实显示失败：单卡扫描抛错时页面不崩、汇总带 error。"""
    course, _ = _y02_course(tmp_path)

    def _boom(item: dict[str, Any], download_dir: Path) -> Path | None:
        raise OSError("磁盘不可读（模拟）")

    monkeypatch.setattr(file_locator, "first_existing_video_file_in_rebuilt_dir", _boom)
    diagnostics: dict[str, Any] = {}
    items = list(state._course_items(course, diagnostics=diagnostics))
    summary = state._download_summary(course, items, diagnostics)
    assert summary["rescan_error_count"] == 6
    assert "磁盘不可读" in summary["error"]
    assert summary["downloaded"] == 33, "扫失败的 6 集不算已下载，也不静默沿用旧数"
    assert summary["failed"] == 6, "扫失败的 6 集仍按失败计数，如实展示"


def test_plain_paths_still_work_and_no_video_items_excluded(tmp_path: Path) -> None:
    """回归护栏：登记目录里的文件照常认；无视频作业卡不计入总数。"""
    download_dir = tmp_path / "downloads" / "visual-1"
    task_dir = download_dir / "Day01" / "Video001_x"
    video = task_dir / "video.mp4"
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(b"\x00" * 64)
    course = {
        "title": "视觉学习第一期",
        "markdown_path": str(tmp_path / "visual-1.md"),
        "download_dir": str(download_dir),
        "items": {
            "v01": {
                "index": 1,
                "video_number": 1,
                "title": "x",
                "day_key": "day01",
                "url": f"{BILI}1",
                "files": [str(video)],
                "task_dir": str(task_dir),
            },
            "v02": {
                "index": 2,
                "video_number": 2,
                "title": "y",
                "day_key": "day01",
                "url": f"{BILI}2",
                "files": [],
                # 与 v01 各自独立的空任务目录：共用目录会把 v01 的文件算到 v02 头上。
                "task_dir": str(download_dir / "Day01" / "Video002_y"),
            },
            "v03": {
                "index": 3,
                "video_number": 3,
                "title": "纯作业卡",
                "day_key": "day01",
                "url": f"{BILI}3",
                "no_video": True,
            },
        },
    }
    items = {item["id"]: item for item in state._course_items(course)}
    assert items["v01"]["downloaded"] is True
    assert items["v02"]["downloaded"] is False
    assert items["v02"]["needs_download"] is True
    summary = state._download_summary(course, list(items.values()))
    assert (summary["total_videos"], summary["downloaded"], summary["failed"], summary["pending"]) == (2, 1, 0, 1)


def test_rebuilt_dir_lookup_skips_recorded_dir_and_missing_dir(tmp_path: Path) -> None:
    """file_locator 回退查找的边界：已登记目录不再重复扫；目录不存在返回 None。"""
    download_dir = tmp_path / "downloads" / "visual-1"
    task_dir = download_dir / "Day01" / "Video002_x"
    video = task_dir / "video.mp4"
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(b"\x00" * 64)
    item = {
        "index": 2,
        "video_number": 2,
        "title": "x",
        "day_key": "day01",
        "url": f"{BILI}2",
        "files": [],
        "task_dir": str(task_dir),
    }
    # 重建目录与已登记目录是同一个：回退查找直接返回 None（主查找已扫过）。
    assert file_locator.first_existing_video_file_in_rebuilt_dir(item, download_dir) is None
    # 下载根不存在：返回 None，不抛错。
    assert file_locator.first_existing_video_file_in_rebuilt_dir(item, tmp_path / "no-such-dir") is None
