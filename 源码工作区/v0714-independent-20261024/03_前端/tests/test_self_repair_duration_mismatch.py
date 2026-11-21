# -*- coding: utf-8 -*-
"""v0.12.1 体检缺口修复的回归护栏（2026-11-21）。

收尾报告④-②挖出的真 bug：旧进度副本一保存就把磁盘卡片的片长清零
（284 跌回 3），而体检经 task_config 声明读数，清零完全不可见。
本文件锁住三条修复：

1. ``progress_io._merge_current_item_state`` 保护合并片长，只防 0 覆盖正数；
2. 体检新增 ``duration_mismatch``（卡上 0、配置有声明），与 ``duration_gap``
   是不同的问题数；
3. ``repair`` 的 ``duration_gap`` 分支一次调用清完 281（多轮循环到补 0）。
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from learning import duration_backfill, file_locator, progress_io, progress_store, self_repair
from workflows import runtime_context

BILI_A = "https://www.bilibili.com/video/BV1nkpm6bEPJ/"
BILI_B = "https://www.bilibili.com/video/BV1nkpm6bEPJ/?p=2"


@pytest.fixture()
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    data = tmp_path / "data"
    data.mkdir()
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    db = data / "homework.db"
    progress = data / "learning_progress.json"
    progress.write_text(json.dumps({"version": 2, "courses": {}}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(progress_store, "LEARNING_PROGRESS_PATH", progress)
    monkeypatch.setattr(runtime_context, "DB_PATH", db)
    monkeypatch.setattr(runtime_context, "DOWNLOADS_DIR", downloads)
    monkeypatch.setattr(runtime_context, "DATA_DIR", data)
    return {"data": data, "progress": progress, "db": db, "downloads": downloads}


def _write_task_config(
    tmp_path: Path, md: Path, tasks: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> Path:
    """写一份有效的 task_config（与 test_self_repair_and_version_takeover 同源）。"""
    from storage import runtime_utils, submission_store

    config_dir = tmp_path / "learning_task_configs"
    config_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(runtime_context, "LEARNING_TASK_CONFIG_DIR", config_dir)
    path = config_dir / f"{runtime_utils.learning_course_key(md)}_{runtime_context.LEARNING_TASK_CONFIG_NAME}"
    path.write_text(
        json.dumps(
            {
                "source_policy": runtime_context.LEARNING_TASK_CONFIG_SOURCE_POLICY,
                "generated_by": "codex",
                "source_content_key": runtime_utils.learning_course_content_key(
                    md, submission_store.file_sha256
                ),
                "video_tasks": tasks,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


def _mismatch_item(result: dict[str, Any]) -> dict[str, Any]:
    return next(item for item in result["items"] if item["id"] == "duration_mismatch")


def _duration_item(result: dict[str, Any]) -> dict[str, Any]:
    return next(item for item in result["items"] if item["id"] == "duration_gap")


# --------------------------------------------------------------------------- #
# 1. 保护合并：旧副本保存不能把磁盘片长清零
# --------------------------------------------------------------------------- #


def test_save_progress_keeps_disk_duration_when_stale_copy_is_zero(tmp_path: Path) -> None:
    """旧副本（片长全 0）存一次，磁盘上 284 张卡的片长必须还在。"""
    path = tmp_path / "learning_progress.json"
    disk = {"courses": {"k1": {"title": "课", "content_key": "c_abcdef123456", "items": {
        "v1": {"index": 1, "title": "第1集", "url": "u1", "video_duration_seconds": 284},
        "v2": {"index": 2, "title": "第2集", "url": "u2", "video_duration_seconds": 41},
    }}}}
    progress_io.save_progress(path, copy.deepcopy(disk))
    stale = copy.deepcopy(disk)
    stale["courses"]["k1"]["items"]["v1"]["video_duration_seconds"] = 0
    stale["courses"]["k1"]["items"]["v2"]["video_duration_seconds"] = 0
    progress_io.save_progress(path, stale)
    saved = progress_io.load_progress(path)
    assert saved["courses"]["k1"]["items"]["v1"]["video_duration_seconds"] == 284
    assert saved["courses"]["k1"]["items"]["v2"]["video_duration_seconds"] == 41


def test_save_progress_prefers_outgoing_positive_duration(tmp_path: Path) -> None:
    """出方向已有更新的正数时以出方向为准，不许拿磁盘值无条件覆盖。"""
    path = tmp_path / "learning_progress.json"
    disk = {"courses": {"k1": {"title": "课", "content_key": "c_abcdef123456", "items": {
        "v1": {"index": 1, "title": "第1集", "url": "u1", "video_duration_seconds": 284},
    }}}}
    progress_io.save_progress(path, copy.deepcopy(disk))
    outgoing = copy.deepcopy(disk)
    outgoing["courses"]["k1"]["items"]["v1"]["video_duration_seconds"] = 100
    progress_io.save_progress(path, outgoing)
    saved = progress_io.load_progress(path)
    assert saved["courses"]["k1"]["items"]["v1"]["video_duration_seconds"] == 100


def test_save_progress_keeps_disk_duration_when_outgoing_key_missing(tmp_path: Path) -> None:
    """出方向连字段都没有（缺失按 0 计），磁盘正数同样要保住。"""
    path = tmp_path / "learning_progress.json"
    disk = {"courses": {"k1": {"title": "课", "content_key": "c_abcdef123456", "items": {
        "v1": {"index": 1, "title": "第1集", "url": "u1", "video_duration_seconds": 284},
    }}}}
    progress_io.save_progress(path, copy.deepcopy(disk))
    outgoing = copy.deepcopy(disk)
    del outgoing["courses"]["k1"]["items"]["v1"]["video_duration_seconds"]
    progress_io.save_progress(path, outgoing)
    saved = progress_io.load_progress(path)
    assert saved["courses"]["k1"]["items"]["v1"]["video_duration_seconds"] == 284


# --------------------------------------------------------------------------- #
# 2. 新体检项 duration_mismatch：卡上 0、配置有声明
# --------------------------------------------------------------------------- #


def test_scan_flags_card_config_duration_mismatch(
    isolated: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """配置已声明、卡上是 0 —— 体检要报出来，且不能和 duration_gap 混着数。"""
    md = tmp_path / "c.md"
    md.write_text("# 课", encoding="utf-8")
    _write_task_config(
        tmp_path, md,
        [{"url": BILI_A, "video_duration_seconds": 200},
         {"url": BILI_B, "video_duration_seconds": 41}],
        monkeypatch,
    )
    courses = {
        "k1": {
            "title": "课一",
            "markdown_path": str(md),
            "content_key": "c.md_abcdef123456",
            "items": {
                # 卡上 0、配置有声明：mismatch 要报，duration_gap 不报（配置算有效）。
                "v1": {"url": BILI_A, "index": 1, "video_duration_seconds": 0},
                "v2": {"url": BILI_B, "index": 2, "video_duration_seconds": 0},
                # 卡值与配置一致：两项都不报。
                "v3": {"url": BILI_A, "index": 3, "video_duration_seconds": 200},
                # 无链接、无视频卡：两项都不计。
                "no-url": {"url": "", "index": 4, "video_duration_seconds": 0},
                "no-video": {"url": "", "index": 5, "no_video": True},
            },
        }
    }
    isolated["progress"].write_text(
        json.dumps({"version": 2, "courses": courses}, ensure_ascii=False), encoding="utf-8"
    )
    result = self_repair.scan()
    assert _mismatch_item(result)["count"] == 2
    assert "2 张卡" in _mismatch_item(result)["detail"]
    assert _duration_item(result)["count"] == 0, "配置已声明的不能再算片长缺失"


def test_repair_syncs_config_duration_to_mismatched_cards(
    isolated: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """mismatch 的修复只补空值：配置声明同步回卡片，已有片长的卡一律不动。"""
    md = tmp_path / "c.md"
    md.write_text("# 课", encoding="utf-8")
    _write_task_config(
        tmp_path, md,
        [{"url": BILI_A, "video_duration_seconds": 200},
         {"url": BILI_B, "video_duration_seconds": 41}],
        monkeypatch,
    )
    courses = {
        "k1": {
            "title": "课一",
            "markdown_path": str(md),
            "content_key": "c.md_abcdef123456",
            "items": {
                "v1": {"url": BILI_A, "index": 1, "video_duration_seconds": 0},
                "v2": {"url": BILI_B, "index": 2, "video_duration_seconds": 0},
                "v3": {"url": BILI_A, "index": 3, "video_duration_seconds": 999},
            },
        }
    }
    isolated["progress"].write_text(
        json.dumps({"version": 2, "courses": courses}, ensure_ascii=False), encoding="utf-8"
    )
    result = self_repair.repair(only=["duration_mismatch"], use_codex=False)
    step = next(step for step in result["steps"] if step["id"] == "duration_mismatch")
    assert step["status"] == "done"
    assert step["fixed"] == 2
    saved = json.loads(isolated["progress"].read_text(encoding="utf-8"))
    items = saved["courses"]["k1"]["items"]
    assert items["v1"]["video_duration_seconds"] == 200
    assert items["v2"]["video_duration_seconds"] == 41
    assert items["v3"]["video_duration_seconds"] == 999, "已有片长的卡不能被配置覆盖"
    assert _mismatch_item(self_repair.scan())["count"] == 0


# --------------------------------------------------------------------------- #
# 3. repair 一次清完：205 张卡（超过单轮 200 上限）一次调用补完
# --------------------------------------------------------------------------- #


def test_repair_fills_more_than_200_durations_in_one_call(
    isolated: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """单次 repair 必须清完 205 张卡，不许再要点第二次。"""
    md = tmp_path / "c.md"
    md.write_text("# 课", encoding="utf-8")
    task_dir = isolated["downloads"] / "k1" / "Day01" / "Video001"
    task_dir.mkdir(parents=True)
    (task_dir / "video.mp4").write_bytes(b"\0" * 1024)
    courses = {
        "k1": {
            "title": "课一",
            "markdown_path": str(md),
            "content_key": "c.md_abcdef123456",
            "download_dir": str(isolated["downloads"] / "k1"),
            "items": {
                f"v{i:03d}": {
                    "url": f"https://example.com/v{i}",
                    "index": i,
                    "title": f"第{i}集",
                    "day_key": "2026-11-04",
                    "task_dir": str(task_dir),
                    "files": [],
                    "video_duration_seconds": 0,
                }
                for i in range(1, 206)
            },
        }
    }
    isolated["progress"].write_text(
        json.dumps({"version": 2, "courses": courses}, ensure_ascii=False), encoding="utf-8"
    )
    monkeypatch.setattr(duration_backfill, "_probe_duration", lambda item, path: 41)

    assert _duration_item(self_repair.scan())["count"] == 205
    result = self_repair.repair(only=["duration_gap"], use_codex=False)
    step = next(step for step in result["steps"] if step["id"] == "duration_gap")
    assert step["status"] == "done"
    assert step["fixed"] == 205, "205 张卡一次调用必须全补上（单轮上限 200）"
    saved = json.loads(isolated["progress"].read_text(encoding="utf-8"))
    assert all(
        item["video_duration_seconds"] == 41
        for item in saved["courses"]["k1"]["items"].values()
    )
    assert _duration_item(self_repair.scan())["count"] == 0
    assert result["summary"]["before"].get("duration_gap") == 205
    assert result["summary"]["after"].get("duration_gap", 0) == 0


# --------------------------------------------------------------------------- #
# 4. unknown 拆分：预算耗尽 vs 探针失败
# --------------------------------------------------------------------------- #


def _touch(path: Path, size: int = 1024) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0" * size)
    return path


def test_backfill_unknown_splits_budget_exhausted_and_probe_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """预算耗尽与探针失败是两回事：前者下一轮能探到，后者再探也一样。"""
    media = _touch(tmp_path / "v.mp4")

    def _first_existing(item: dict[str, Any]) -> Path | None:
        return media

    monkeypatch.setattr(file_locator, "first_existing_video_file", _first_existing)
    monkeypatch.setattr(duration_backfill, "_probe_duration", lambda item, path: 41)
    course = {
        "items": {
            f"id{i}": {"title": f"卡{i}", "url": f"u{i}", "video_duration_seconds": 0}
            for i in range(5)
        }
    }
    stats = duration_backfill.backfill_course_from_media(course, max_probes=2)
    assert stats["probed"] == 2
    assert stats["filled"] == 2
    assert stats["unknown"] == 3
    assert stats["unknown_budget_exhausted"] == 3
    assert stats["unknown_probe_failed"] == 0
    assert stats["unknown"] == stats["unknown_budget_exhausted"] + stats["unknown_probe_failed"]

    monkeypatch.setattr(duration_backfill, "_probe_duration", lambda item, path: 0)
    course2 = {"items": {"a": {"title": "卡", "url": "u1", "video_duration_seconds": 0}}}
    stats2 = duration_backfill.backfill_course_from_media(course2)
    assert stats2["filled"] == 0
    assert stats2["unknown"] == 1
    assert stats2["unknown_probe_failed"] == 1
    assert stats2["unknown_budget_exhausted"] == 0


# --------------------------------------------------------------------------- #
# 5. 口径统一：无链接卡不计入缺失（视图 7 vs 体检 6 的差 1 根因）
# --------------------------------------------------------------------------- #


def test_course_view_and_state_agree_with_check_durations_on_no_url_card(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """无链接卡在视图与状态快照里都不算缺失，与体检同口径。"""
    from learning import repair_durations
    from web_desktop import state as state_module
    from workflows import course_view

    md = tmp_path / "c.md"
    md.write_text("# 课", encoding="utf-8")
    course = {
        "title": "课一",
        "content_key": "c.md_abcdef123456",
        "items": {
            "v1": {"index": 1, "title": "第一集", "url": "u1", "video_duration_seconds": 41, "day_key": "day1"},
            "v2": {"index": 2, "title": "第二集", "url": "u2", "video_duration_seconds": 0, "day_key": "day1"},
            # 无链接卡：体检不计，视图/快照以前会计（差 1 的根因）。
            "nu": {"index": 3, "title": "无链接卡", "url": "", "video_duration_seconds": 0, "day_key": "day1"},
        },
    }
    task_config = {"video_tasks": [{"url": "u1", "video_duration_seconds": 41}]}
    monkeypatch.setattr(
        course_view, "_download_dir_for_course", lambda markdown, course, course_key="": tmp_path / "dl"
    )
    monkeypatch.setattr(course_view, "_existing_media_files", lambda item, task_dir: [])
    monkeypatch.setattr(course_view, "_collect_asset_files_under", lambda task_dir: [])
    monkeypatch.setattr(course_view, "_task_dir_from_item", lambda item: None)
    monkeypatch.setattr(course_view.progress_store, "recover_watch_state_from_log", lambda item, task_dir: False)

    view, _changed = course_view._build_course_view(md, course, "key-a", task_config)
    assert view["duration_missing_count"] == 1
    assert view["duration_missing_item_ids"] == ["v2"]

    declared_by_url = repair_durations.declared_seconds_by_url(task_config)
    state_items = state_module._course_items(course, declared_by_url)
    state_missing = [item["id"] for item in state_items if item.get("duration_missing")]
    assert state_missing == ["v2"]
