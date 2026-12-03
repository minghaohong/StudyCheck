# -*- coding: utf-8 -*-
"""观看数据修复必须真正落盘（P10，2026-12-03 郑仰博报告 Z3）。

报告现象（0.12.1，2026-11-30）：接口报告已将 1200 秒分母改为 737 秒、
1199 秒，并调整 56 张卡的播放位置；但后续独立体检仍发现原来的 2 条异常
——「接口报告完成，但复检未通过」。

根因（已在 HEAD 代码上证实，见 P10_VERIFICATION.md）：

1. ``fix_dirty_watch`` 只改内存里 ``watch_summary`` 的字段，从不动
   ``watch_sessions[]``；
2. ``repair()`` 收尾经 ``progress_io.save_progress`` 落盘，而它的
   ``_merge_current_item_state`` → ``_merge_watch_state`` 会把磁盘值按
   ``max()`` 合并回来：有会话时 ``_merge_watch_session`` 对三个度量键取
   max（磁盘 1200 压过内存里修好的值），再按会话重算 summary；无会话时
   summary 分支只在出方向 ``last_event_at`` 更新时才采用出方向（修复没动
   它）。于是内存里报的 fixed 数是真的、盘上还是 1200，独立复检（重新读盘）
   必然还报同一批异常。

本文件锁住：修复后磁盘上的会话与 summary 真的变了、独立复检通过、
学习状态（completed/答案/作业）一行不动。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from learning import progress_io, progress_store, self_repair
from services import video_service
from storage import runtime_utils, submission_store
from workflows import course_view, runtime_context

MD_TEXT = """# AI技能视频与图文学习任务

### Day01

V001 / 第一课：认识 AI 技能
学习视频｜V001｜00:12:17｜讲师甲
https://www.bilibili.com/video/BV1nkpm6bEPJ/
1. 说出本课的三个要点。
"""

URL_A = "https://www.bilibili.com/video/BV1nkpm6bEPJ/"
URL_B = "https://www.bilibili.com/video/BV1nkpm6bEPJ/?p=2"
URL_C = "https://www.bilibili.com/video/BV1nkpm6bEPJ/?p=3"
URL_D = "https://www.bilibili.com/video/BV1nkpm6bEPJ/?p=4"


def _session(*, duration, max_position, last_position=None, watched=41.0):
    return {
        "session_id": "s1",
        "duration_seconds": duration,
        "max_position_seconds": max_position,
        "last_position_seconds": max_position if last_position is None else last_position,
        "watched_seconds": watched,
        "updated_at": "2026-11-01 00:00:00",
    }


def _summary(*, duration, max_position, watched=41.0):
    return {
        "session_count": 1,
        "duration_seconds": duration,
        "effective_watch_seconds": watched,
        "effective_watch_ratio": round(min(1.0, watched / duration), 4) if duration else 0,
        "max_position_seconds": max_position,
        "max_position_ratio": round(min(1.0, max_position / duration), 4) if duration else 0,
        "last_position_seconds": max_position,
        "last_event_at": "2026-11-01 00:00:00",
        "supervision_mode": "standard",
    }


@pytest.fixture
def _env(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    config_dir = tmp_path / "learning_task_configs"
    config_dir.mkdir(parents=True, exist_ok=True)
    progress_path = data / "learning_progress.json"
    db = data / "homework.db"
    md = tmp_path / "ai-skills.md"
    md.write_text(MD_TEXT, encoding="utf-8")

    monkeypatch.setattr(progress_store, "LEARNING_PROGRESS_PATH", progress_path)
    monkeypatch.setattr(course_view, "LEARNING_PROGRESS_PATH", progress_path)
    monkeypatch.setattr(progress_store, "LEARNING_TASK_CONFIG_DIR", config_dir)
    monkeypatch.setattr(runtime_context, "LEARNING_TASK_CONFIG_DIR", config_dir)
    monkeypatch.setattr(runtime_context, "DB_PATH", db)
    monkeypatch.setattr(runtime_context, "DOWNLOADS_DIR", downloads)
    monkeypatch.setattr(runtime_context, "DATA_DIR", data)
    monkeypatch.setattr(video_service, "CURRENT_DOWNLOADS_DIR", downloads)

    # 有效 task_config：三张脏卡的声明片长分别是 737 / 1199 / 600 秒。
    config_path = config_dir / (
        f"{runtime_utils.learning_course_key(md)}_{runtime_context.LEARNING_TASK_CONFIG_NAME}"
    )
    config_path.write_text(
        json.dumps(
            {
                "source_policy": runtime_context.LEARNING_TASK_CONFIG_SOURCE_POLICY,
                "generated_by": "codex",
                "source_content_key": runtime_utils.learning_course_content_key(
                    md, submission_store.file_sha256
                ),
                "video_tasks": [
                    {"video_id": "V001", "title": "第一课", "url": URL_A, "video_duration_seconds": 737},
                    {"video_id": "V002", "title": "第二课", "url": URL_B, "video_duration_seconds": 1199},
                    {"video_id": "V003", "title": "第三课", "url": URL_C, "video_duration_seconds": 600},
                    {"video_id": "V004", "title": "第四课", "url": URL_D, "video_duration_seconds": 300},
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    course_key = runtime_utils.learning_course_key(md)
    items = {
        # v1：会话分母 1200、声明 737（差 463，超出 5%/30 秒容差）。
        "v1": {
            "index": 1, "title": "第一课", "url": URL_A,
            "video_duration_seconds": 737,
            "watch_sessions": {"s1": _session(duration=1200, max_position=701)},
            "watch_summary": _summary(duration=1200, max_position=701),
        },
        # v2：会话分母 1200、声明 1199（差 1 秒，在容差内；但 1200 是兜底脏值不是探针误差）。
        "v2": {
            "index": 2, "title": "第二课", "url": URL_B,
            "video_duration_seconds": 1199,
            "watch_sessions": {"s1": _session(duration=1200, max_position=1199, watched=1199)},
            "watch_summary": _summary(duration=1200, max_position=1199, watched=1199),
        },
        # v3：只有 summary、没有会话（旧数据形态），分母 1200、声明 600。
        "v3": {
            "index": 3, "title": "第三课", "url": URL_C,
            "video_duration_seconds": 600,
            "watch_summary": _summary(duration=1200, max_position=500, watched=500),
        },
        # v4：干净对照卡（已完成），修复前后必须一字节不动。
        "v4": {
            "index": 4, "title": "第四课", "url": URL_D,
            "video_duration_seconds": 300, "completed": True,
            "completed_at": "2026-11-20 10:00:00",
            "answers": {"q1": "已作答"},
            "watch_sessions": {"s1": _session(duration=300, max_position=300, watched=300)},
            "watch_summary": _summary(duration=300, max_position=300, watched=300),
        },
    }
    progress = {
        "version": 2,
        "courses": {
            course_key: {
                "title": "AI技能视频与图文学习任务",
                "markdown_path": str(md),
                "content_key": runtime_utils.learning_course_content_key(
                    md, submission_store.file_sha256
                ),
                "download_dir": "",
                "items": items,
            }
        },
    }
    progress_path.write_text(json.dumps(progress, ensure_ascii=False), encoding="utf-8")
    return {"md": md, "progress_path": progress_path, "course_key": course_key,
            "before": copy.deepcopy(progress)}


def _dirty_count(scan_result):
    return next(
        (int(item.get("count") or 0) for item in scan_result.get("items") or []
         if item.get("id") == "dirty_watch"),
        -1,
    )


def _reload(env):
    return progress_io.load_progress(env["progress_path"])


def test_dirty_watch_repair_persists_to_disk(_env):
    """复现：修复后磁盘上的会话分母与 summary 必须真的是 737 / 1199 / 600。"""
    env = _env
    assert _dirty_count(self_repair.scan()) == 3

    result = self_repair.repair(use_codex=False, only=["dirty_watch"])

    assert result["ok"] is True
    saved = _reload(env)
    items = saved["courses"][env["course_key"]]["items"]
    # v1：会话与 summary 一起落到 737；位置 701 < 737 不动。
    assert items["v1"]["watch_sessions"]["s1"]["duration_seconds"] == 737
    assert items["v1"]["watch_summary"]["duration_seconds"] == 737
    assert items["v1"]["watch_summary"]["max_position_seconds"] == 701
    # v2：容差内的 1200 脏值也要落到 1199（兜底值不是探针误差）。
    assert items["v2"]["watch_sessions"]["s1"]["duration_seconds"] == 1199
    assert items["v2"]["watch_summary"]["duration_seconds"] == 1199
    # v3：无会话的卡只改 summary，分母落到 600。
    assert items["v3"]["watch_summary"]["duration_seconds"] == 600
    assert items["v3"]["watch_summary"]["max_position_seconds"] == 500


def test_dirty_watch_recheck_passes_after_repair(_env):
    """验收标准是独立复检通过，不是接口自报完成：重新体检 dirty_watch 必须为 0。"""
    env = _env
    result = self_repair.repair(use_codex=False, only=["dirty_watch"])
    # after 只列仍需修复的项：dirty_watch 不在其中即为 0。
    assert result["summary"]["after"].get("dirty_watch", 0) == 0
    assert _dirty_count(self_repair.scan()) == 0


def test_dirty_watch_repair_does_not_rewrite_learning_state(_env):
    """修复只动度量字段：完成状态、答案、作业字段一行不动。"""
    env = _env
    before_items = env["before"]["courses"][env["course_key"]]["items"]
    self_repair.repair(use_codex=False, only=["dirty_watch"])
    after_items = _reload(env)["courses"][env["course_key"]]["items"]
    for video_id, before in before_items.items():
        after = after_items[video_id]
        for key in ("completed", "completed_at", "answers", "homework_status",
                    "submission_status", "index", "title", "url"):
            assert after.get(key) == before.get(key), (video_id, key)
    # 干净对照卡 v4 不动：会话逐字节一致；summary 只允许 int→float 这类
    # 存盘重算带来的数值表示差异（save_progress 的合并会重算 summary），
    # 各度量值本身必须一致。
    assert after_items["v4"]["watch_sessions"] == before_items["v4"]["watch_sessions"]
    for key, value in before_items["v4"]["watch_summary"].items():
        after_value = after_items["v4"]["watch_summary"][key]
        if isinstance(value, (int, float)):
            assert float(after_value) == float(value), key
        else:
            assert after_value == value, key


def test_dirty_watch_repair_is_idempotent(_env):
    """修完再修一次：第二次修复无事可做，复检仍为 0。"""
    env = _env
    self_repair.repair(use_codex=False, only=["dirty_watch"])
    second = self_repair.repair(use_codex=False, only=["dirty_watch"])
    assert _dirty_count(self_repair.scan()) == 0
    assert second["summary"]["before"].get("dirty_watch", 0) == 0
