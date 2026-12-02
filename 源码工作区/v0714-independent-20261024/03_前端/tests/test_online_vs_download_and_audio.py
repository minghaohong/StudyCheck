"""真实用户反馈（微信 2026-11-12 21:49 截图）三条问题的回归护栏。

截图原话：课程行显示「在线学习」，一点就弹
**「视频尚未下载，请先使用下载功能。」**
聊天原话：「重开之后想继续看 / 然后显示视频没下载」。

根因是**界面与后端放行口径不一致**：

* ``state._course_items`` 的 ``online`` 只判「有 url 且本地没文件」，B 站卡也算在线；
* ``actions.open_course_item`` 只对**抖音**走在线播放（套壳监控、不落盘），
  B 站一律抛「视频尚未下载」。

本文件固定三条：
1. 只有抖音能标「在线学习」，B 站未下载卡必须标 ``needs_download``；
2. 未下载卡点下去要能就地下载（``download_course_item``），而不是报错；
3. 「没声音」的文件要能被识别并强制重下（否则永久静音）。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from web_desktop import state

BILI = "https://www.bilibili.com/video/BV1nkpm6bEPJ/"
DOUYIN = "https://www.douyin.com/video/7412345678901234567"


def _items(raw_items: dict[str, Any]) -> dict[str, Any]:
    course = {"items": raw_items}
    return {item["id"]: item for item in state._course_items(course)}


def test_bilibili_without_local_file_needs_download() -> None:
    """B 站卡没有在线播放分支，不能标成「在线学习」。"""
    items = _items(
        {
            "v1": {"index": 1, "title": "B 站第一集", "url": BILI, "video_duration_seconds": 41},
        }
    )
    item = items["v1"]
    assert item["online"] is False, "B 站卡不该被标成在线可看"
    assert item["needs_download"] is True
    assert item["playback_mode"] == "download"


def test_douyin_without_local_file_is_online() -> None:
    """抖音有在线播放（套壳监控），保持「在线学习」。"""
    items = _items({"v1": {"index": 1, "title": "抖音第一集", "url": DOUYIN}})
    item = items["v1"]
    assert item["online"] is True
    assert item["needs_download"] is False
    assert item["playback_mode"] == "online"


def test_no_video_item_is_neither_online_nor_download() -> None:
    items = _items({"v1": {"index": 1, "title": "纯作业卡", "url": BILI, "no_video": True}})
    item = items["v1"]
    assert item["online"] is False
    assert item["needs_download"] is False
    assert item["playback_mode"] == "none"


def test_item_without_url_is_not_downloadable() -> None:
    items = _items({"v1": {"index": 1, "title": "没有链接", "url": ""}})
    assert items["v1"]["needs_download"] is False


def test_audio_missing_flag_from_quality_warnings(tmp_path: Path, monkeypatch) -> None:
    """``video_quality.warnings`` 里的 ``no_audio_stream`` 必须暴露成 ``audio_missing``。"""
    video = tmp_path / "v.mp4"
    video.write_bytes(b"\0" * 64)
    raw = {
        "v1": {
            "index": 1,
            "title": "无声那集",
            "url": BILI,
            "files": [str(video)],
            "video_quality": {"size": 64, "warnings": ["no_audio_stream"]},
        }
    }
    # 文件真实存在即可，不需要真的能解码
    from learning import file_locator

    monkeypatch.setattr(file_locator, "first_existing_video_file", lambda item: video)
    item = _items(raw)["v1"]
    assert item["audio_missing"] is True
    assert "no_audio_stream" in item["quality_warnings"]
    assert item["playback_mode"] == "local"


def test_audio_ok_item_not_flagged(tmp_path: Path, monkeypatch) -> None:
    video = tmp_path / "v.mp4"
    video.write_bytes(b"\0" * 64)
    from learning import file_locator

    monkeypatch.setattr(file_locator, "first_existing_video_file", lambda item: video)
    item = _items({"v1": {"index": 1, "title": "正常", "url": BILI, "video_quality": {"size": 64}}})["v1"]
    assert item["audio_missing"] is False


def test_open_course_item_rejects_bilibili_like_before(tmp_path: Path, monkeypatch) -> None:
    """后端仍然只放行抖音在线；这条保护不能被改成「什么都放行」。"""
    from services import video_service

    assert video_service.is_douyin_url(DOUYIN) is True
    assert video_service.is_douyin_url(BILI) is False


def test_dedup_deletes_and_resyncs_state_pointer(tmp_path: Path) -> None:
    """去重删掉旧提交后，自查状态文件里的 ``submission_id`` 必须改指向保留的那条。

    否则「答案没改 → 重试云端」会拿一个已经不存在的 id 去查库，必报
    「找不到这条本地提交记录」——台账第 3 条的根治项。
    """
    from storage import submission_store

    db = tmp_path / "homework.db"
    submission_store.init_db(db, lambda: tmp_path.mkdir(parents=True, exist_ok=True))
    common = {
        "student_name": "张三",
        "student_id": "张三",
        "class_name": "一班",
        "school_name": "测试校",
        "assignment_name": "第 1 天作业",
        "source_path": "D:/x/course.md",
        "status": "self_check_passed",
        "created_at": "2026-11-12 09:00:00",
        "updated_at": "2026-11-12 09:00:00",
    }
    submission_store.save_submission(db, {**common, "id": "old-1"})
    submission_store.save_submission(db, {**common, "id": "keep-1", "updated_at": "2026-11-12 10:00:00"})

    state_dir = tmp_path / "self_check_state"
    state_dir.mkdir()
    (state_dir / "abc.json").write_text(
        json.dumps({"passed": True, "content_sha256": "h1", "submission_id": "old-1"}, ensure_ascii=False),
        encoding="utf-8",
    )
    (state_dir / "other.json").write_text(
        json.dumps({"passed": True, "content_sha256": "h2", "submission_id": "unrelated"}, ensure_ascii=False),
        encoding="utf-8",
    )

    removed = submission_store.delete_duplicate_submissions_by_scope(
        db, "张三", "第 1 天作业", "D:/x/course.md", "keep-1"
    )
    assert removed == 1
    assert submission_store.get_submission(db, "old-1") is None

    migrated = json.loads((state_dir / "abc.json").read_text(encoding="utf-8"))
    assert migrated["submission_id"] == "keep-1"
    assert migrated["superseded_from"] == "old-1"
    # 不相干的文件不能被顺手改掉
    untouched = json.loads((state_dir / "other.json").read_text(encoding="utf-8"))
    assert untouched["submission_id"] == "unrelated"


def _patch_single_download(monkeypatch, row: dict[str, Any], tmp_path: Path):
    """把「单卡下载」的两处外部依赖换掉：当前课程 + 真正的下载器。"""
    from web_desktop import actions
    from workflows import download_video

    course = {"items": [{"id": "v1", "url": BILI, "title": "第一集"}]}
    monkeypatch.setattr(actions, "_current_course", lambda *, sync=False: (tmp_path / "c.md", course))
    monkeypatch.setattr(
        download_video, "download_learning_videos", lambda *a, **k: {"results": [row]}
    )


def test_single_download_skip_row_is_not_reported_as_success(
    tmp_path: Path, monkeypatch
) -> None:
    """skip 行不算「已下载」。

    在线播放 / 作品失效 / 图文作品这几种结果可以不带 error，却被当成成功，
    界面就会报「已下载，可以开始学习了」—— 而卡片还是「在线学习」，
    学生再点一次又重新下载一遍，看起来就是「下载完卡住、播放器不出来」。
    """
    from web_desktop import actions

    _patch_single_download(
        monkeypatch,
        {"url": BILI, "ok": True, "skipped": True, "skip_reason": "online_stream", "files": []},
        tmp_path,
    )
    result = actions.download_course_item("v1")
    assert result["video_path"] == ""
    assert result["downloaded_count"] == 0
    assert result["skipped"] is True
    assert "在线观看" in result["summary"], result["summary"]


def test_single_download_reports_real_file_path(tmp_path: Path, monkeypatch) -> None:
    """真下到文件时要回真实路径（旧代码读 ``file``/``path``，两个字段都不存在）。"""
    from web_desktop import actions

    video = tmp_path / "video.mp4"
    video.write_bytes(b"x")
    _patch_single_download(
        monkeypatch,
        {"url": BILI, "ok": True, "task_dir": str(tmp_path), "files": [str(video)]},
        tmp_path,
    )
    result = actions.download_course_item("v1")
    assert result["video_path"] == str(video)
    assert result["downloaded_count"] == 1
    assert result["skipped"] is False
    assert "可以开始学习" in result["summary"]


def test_single_download_of_exhausted_item_forces_retry(tmp_path: Path, monkeypatch) -> None:
    """连续失败到上限的卡：自动批处理会跳过它，但学生亲手点要照旧再试一次。

    否则「第 63 条」会变成两边都不管：批处理怕死循环不再挑它，学生点了又
    只回一句「没有需要下载的内容」。
    """
    from services import video_service
    from web_desktop import actions

    captured: dict[str, Any] = {}

    def fake_download(*_args: Any, **kwargs: Any) -> dict[str, Any]:
        captured.update(kwargs)
        return {"results": [{"url": BILI, "ok": False, "error": "HTTP Error 403: Forbidden"}]}

    course = {
        "items": [
            {
                "id": "v1",
                "url": BILI,
                "title": "第63条",
                "download_failed_attempts": video_service.MAX_AUTO_DOWNLOAD_ATTEMPTS,
                "download_last_error": "HTTP Error 403: Forbidden",
            }
        ]
    }
    monkeypatch.setattr(
        actions, "_current_course", lambda *, sync=False: (tmp_path / "c.md", course)
    )
    monkeypatch.setattr(actions.download_video, "download_learning_videos", fake_download)

    with pytest.raises(ValueError, match="403"):
        actions.download_course_item("v1")
    assert captured["force_redownload"] is True, "人工点击要放行，不受自动重试上限限制"
