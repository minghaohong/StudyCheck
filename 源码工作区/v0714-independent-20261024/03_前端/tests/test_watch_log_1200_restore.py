# -*- coding: utf-8 -*-
"""只恢复加载不能复活 watch_log.json 里的 1200 兜底事件（X17 P10 follow-up）。

背景（郑仰博报告 Z3，2026-11-30）：播放器拿不到真实时长时会回退 1200 秒
兜底并写进 ``watch_log.json`` 事件。P10 修好了 progress 里的会话与 summary
并落了盘，但日志里的 1200 旧事件没动；``recover_watch_state_from_log``
恢复时按 ``max()`` 合并，会把已修好的分母再抬回去——打开课程页的那条路
（course_view :1023）因为恢复后紧接着修，还能盖住；只恢复、不修复的
加载（例如 course_view :845 的索引同步）没有第二道防线，1200 会直接复活。

本文件锁住：恢复出来的分母先按声明片长单向钳制再合并，修好的值不再复活；
位置与已看秒数是真实测量值，照常合并；声明未知时不钳、不猜。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from learning import progress_store


def _write_watch_log(task_dir: Path, events: list[dict[str, Any]]) -> None:
    task_dir.mkdir(parents=True, exist_ok=True)
    (task_dir / "watch_log.json").write_text(
        json.dumps(
            {"schema_version": 1, "video_id": "v1", "events": events},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _event(
    *,
    session_id: str = "s1",
    event: str = "progress",
    at: str = "2026-11-30 10:00:00",
    duration: float = 1200,
    watched: float = 701,
    position: float = 701,
) -> dict[str, Any]:
    return {
        "event": event,
        "at": at,
        "session_id": session_id,
        "duration_seconds": duration,
        "watched_seconds": watched,
        "position_seconds": position,
    }


def _repaired_item(
    *,
    declared: int | None,
    duration: float,
    max_position: float = 701,
    watched: float = 701,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "watch_sessions": {
            "s1": {
                "session_id": "s1",
                "started_at": "2026-11-30 09:00:00",
                "updated_at": "2026-11-30 09:30:00",
                "last_event": "progress",
                "duration_seconds": duration,
                "watched_seconds": watched,
                "max_position_seconds": max_position,
                "last_position_seconds": max_position,
            }
        },
    }
    if declared is not None:
        item["video_duration_seconds"] = declared
    return item


def test_restore_only_load_does_not_resurrect_1200_for_737_card(tmp_path: Path) -> None:
    """737 的卡：已修好的分母 737 不能被日志里的 1200 抬回去。"""
    task_dir = tmp_path / "task"
    _write_watch_log(task_dir, [_event(duration=1200, watched=701, position=701)])
    item = _repaired_item(declared=737, duration=737, max_position=701, watched=701)

    assert progress_store.recover_watch_state_from_log(item, task_dir) is True
    session = item["watch_sessions"]["s1"]
    assert session["duration_seconds"] == 737
    assert item["watch_summary"]["duration_seconds"] == 737


def test_restore_only_load_does_not_resurrect_1200_for_1199_card(tmp_path: Path) -> None:
    """1199 的卡：差 1 秒在容差内，summary 的单向校正盖不住，必须由恢复侧钳住。"""
    task_dir = tmp_path / "task"
    _write_watch_log(task_dir, [_event(duration=1200, watched=1199, position=1199)])
    item = _repaired_item(declared=1199, duration=1199, max_position=1199, watched=1199)

    assert progress_store.recover_watch_state_from_log(item, task_dir) is True
    session = item["watch_sessions"]["s1"]
    assert session["duration_seconds"] == 1199
    assert item["watch_summary"]["duration_seconds"] == 1199


def test_restore_still_merges_real_positions(tmp_path: Path) -> None:
    """钳制只动分母：日志里的真实位置与已看秒数照常合并进来。"""
    task_dir = tmp_path / "task"
    _write_watch_log(task_dir, [_event(duration=1200, watched=701, position=701)])
    item = _repaired_item(declared=737, duration=737, max_position=500, watched=500)

    assert progress_store.recover_watch_state_from_log(item, task_dir) is True
    session = item["watch_sessions"]["s1"]
    assert session["duration_seconds"] == 737
    assert session["max_position_seconds"] == 701
    assert session["watched_seconds"] == 701
    assert session["last_position_seconds"] == 701


def test_restore_without_declared_duration_is_unchanged(tmp_path: Path) -> None:
    """声明未知时不钳、不猜：恢复行为与修前一致（1200 照常合进来，等修链处理）。"""
    task_dir = tmp_path / "task"
    _write_watch_log(task_dir, [_event(duration=1200, watched=701, position=701)])
    item = _repaired_item(declared=None, duration=737, max_position=701, watched=701)

    assert progress_store.recover_watch_state_from_log(item, task_dir) is True
    assert item["watch_sessions"]["s1"]["duration_seconds"] == 1200


def test_restore_keeps_within_tolerance_duration(tmp_path: Path) -> None:
    """容差内的分母不许动：750 与声明 737 差 13 秒（容差 max(5%, 30s)），不是脏值。"""
    task_dir = tmp_path / "task"
    _write_watch_log(task_dir, [_event(duration=750, watched=650, position=650)])
    item = _repaired_item(declared=737, duration=700, max_position=650, watched=650)

    assert progress_store.recover_watch_state_from_log(item, task_dir) is True
    assert item["watch_sessions"]["s1"]["duration_seconds"] == 750


def test_restore_is_idempotent(tmp_path: Path) -> None:
    """恢复两次：第二次无事可做，分母仍是 1199。"""
    task_dir = tmp_path / "task"
    _write_watch_log(task_dir, [_event(duration=1200, watched=1199, position=1199)])
    item = _repaired_item(declared=1199, duration=1199, max_position=1199, watched=1199)

    assert progress_store.recover_watch_state_from_log(item, task_dir) is True
    assert progress_store.recover_watch_state_from_log(item, task_dir) is False
    assert item["watch_sessions"]["s1"]["duration_seconds"] == 1199
    assert item["watch_summary"]["duration_seconds"] == 1199


def test_restore_clamps_overshoot_position_with_fallback_duration(tmp_path: Path) -> None:
    """1200 兜底事件里超过片长的位置也是脏的：位置 1250 随分母一起钳到声明 1199。"""
    task_dir = tmp_path / "task"
    _write_watch_log(task_dir, [_event(duration=1200, watched=1199, position=1250)])
    item = _repaired_item(declared=1199, duration=1199, max_position=1199, watched=1199)

    assert progress_store.recover_watch_state_from_log(item, task_dir) is True
    session = item["watch_sessions"]["s1"]
    assert session["duration_seconds"] == 1199
    assert session["max_position_seconds"] == 1199
    assert session["last_position_seconds"] == 1199
