"""权威进度：把「第几个 / 共几个」算在一个地方。

现场反馈（2026-11-12，学生原话）：

    每个视频自查上传后能删除上传，这是多少个视频以内的第几个视频，
    或者是有什么方案可以对齐真正的进度，在后端对齐。

也就是说，学生在页面上看到的「进度」和他在做的事情对不上：他不知道当前
处理的是第几个视频、一共几个，也不知道上传之后进度到底有没有前进。

「进度」在系统里其实有四个不同口径，各自服务于不同的判定：

===============  =========================================  ==================
口径             判定依据                                   谁在用
===============  =========================================  ==================
观看完成          ``item.completed``                         播放器 / 自查硬校验
作业填写          ``homework_status`` 不是 not_started      作业表单
自查通过          ``self_check_status == "checked"``         自查链路
云端收件          ``cloud_status`` 有值                      提交中心 / 教师端
===============  =========================================  ==================

它们天然不相等（可以先看后写、也可以写完没自查）。混用就会出现
「我明明做了 10 个，界面说 3 个」。本模块不再发明第五个口径，而是**一次给全**，
并明确「第 N 个」按界面展示顺序（index + 标题自然序）推进，取第一个还没看完的卡。

为什么「第 N 个」按观看完成算，而不是按自查通过算：
    学生的心理模型是「往下学」，一集看完就往下走；自查往往是攒一批再交。
    如果按自查算，卡在同一集反复重查时会显示「第 3 个」不动，看起来像丢了进度。
"""

from __future__ import annotations

from typing import Any

UNDATED_DAY_KEY = "undated"


def _as_int(value: Any) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


def _sort_key(item: dict[str, Any]) -> tuple[Any, ...]:
    from storage import runtime_utils

    return (
        _as_int(item.get("index")),
        runtime_utils.natural_sort_key(str(item.get("title") or "")),
    )


def _items_with_ids(course: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """进度里的 items 是 ``{id: item}``，课程视图里是 ``[item]``；两种都要能认。"""
    raw = course.get("items")
    pairs: list[tuple[str, dict[str, Any]]] = []
    if isinstance(raw, dict):
        for key, value in raw.items():
            if isinstance(value, dict):
                pairs.append((str(value.get("id") or key), value))
    elif isinstance(raw, list):
        for value in raw:
            if isinstance(value, dict):
                pairs.append((str(value.get("id") or ""), value))
    return [(identifier, item) for identifier, item in pairs if item.get("active") is not False]


def _active_items(course: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for _identifier, item in _items_with_ids(course)]


def _homework_done(item: dict[str, Any]) -> bool:
    status = str(item.get("homework_status") or "").strip().lower()
    return bool(status) and status not in {"not_started", "draft", "unknown"}


def _self_check_done(item: dict[str, Any]) -> bool:
    return str(item.get("self_check_status") or "").strip().lower() == "checked"


def course_progress_authority(course: dict[str, Any]) -> dict[str, Any]:
    """按课程 items 计算权威进度快照（只读，不改任何字段）。"""
    pairs = sorted(_items_with_ids(course), key=lambda pair: _sort_key(pair[1]))
    video_pairs = [(identifier, item) for identifier, item in pairs if not item.get("no_video")]
    video_items = [item for _identifier, item in video_pairs]
    total = len(video_items)
    completed = sum(1 for item in video_items if item.get("completed"))
    homework_done = sum(1 for item in video_items if _homework_done(item))
    checked = sum(1 for item in video_items if _self_check_done(item))

    next_id = ""
    next_item: dict[str, Any] | None = None
    next_number = 0
    for position, (identifier, item) in enumerate(video_pairs, start=1):
        if item.get("completed"):
            continue
        next_id = identifier
        next_item = item
        next_number = position
        break

    if total and next_item is None:
        position_text = f"共 {total} 个视频，已全部看完"
    elif next_item is not None:
        position_text = f"第 {next_number} / 共 {total} 个视频"
    else:
        position_text = "本课程还没有视频"

    return {
        "video_total": total,
        "video_completed": completed,
        "homework_done": homework_done,
        "self_check_done": checked,
        # 1-based：下一个要看的视频是第几个；0 表示全部看完或没有视频。
        "next_video_number": next_number,
        "next_video_id": next_id,
        "next_video_title": str((next_item or {}).get("title") or ""),
        "next_day_key": str((next_item or {}).get("day_key") or ""),
        "position_text": position_text,
    }


def item_position(course: dict[str, Any], item_id: str) -> dict[str, Any]:
    """某个视频是第几个（1-based）。用于「已提交：第 3 个 / 共 121 个」。"""
    pairs = sorted(_items_with_ids(course), key=lambda pair: _sort_key(pair[1]))
    videos = [(identifier, item) for identifier, item in pairs if not item.get("no_video")]
    wanted = str(item_id or "").strip()
    total = len(videos)
    for position, (identifier, _item) in enumerate(videos, start=1):
        if identifier and identifier == wanted:
            return {
                "number": position,
                "total": total,
                "text": f"第 {position} / 共 {total} 个视频" if total else "本课程还没有视频",
            }
    return {"number": 0, "total": total, "text": ""}


def day_progress_authority(course: dict[str, Any], day_key: str) -> dict[str, Any]:
    """某一天内的权威进度：第几个 / 共几个（按展示顺序）。"""
    wanted_day = str(day_key or "").strip()
    items = sorted(_active_items(course), key=_sort_key)
    day_items = [
        item
        for item in items
        if not item.get("no_video")
        and str(item.get("day_key") or UNDATED_DAY_KEY) == wanted_day
    ]
    total = len(day_items)
    completed = sum(1 for item in day_items if item.get("completed"))
    return {
        "day_key": wanted_day,
        "video_total": total,
        "video_completed": completed,
        "position_text": f"第 {completed} / 共 {total} 个视频已看完" if total else "本日没有视频",
    }
