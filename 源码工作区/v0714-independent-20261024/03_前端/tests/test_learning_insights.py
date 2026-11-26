# -*- coding: utf-8 -*-
"""本地按时率洞察（M4 SC-04a）：build_learning_insights 与 do_GET 新分支。

只测纯函数（snapshot 显式注入，不读本机真实状态）：
1. 集键是 BV:Pn，比例取本机 watch_summary；
2. 回执时间只落在上报标记指向的那一集上；
3. 空分母 / 无截止时间时按时率是「未设置」而不是 0；
4. 多门课程不过滤时返回 needs_manual_match；
5. 截止时间从任务 MD 里解析，截止前收到的才算按时。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from web_desktop_app import build_learning_insights  # noqa: E402

ASSIGNMENT = "Codex课程完整实施手册_V11_第1周_自由安排_20261025.md"
OTHER_ASSIGNMENT = "光学技术路线B.md"
BV_URL = "https://www.bilibili.com/video/BV1sqNb6TEss/?p={number}"


def _item(number, *, ratio=0.0):
    effective = round(600.0 * ratio, 2)
    return {
        "id": f"video-{number:04d}",
        "url": BV_URL.format(number=number),
        "video_number": number,
        "title": f"第 {number} 张卡",
        "active": True,
        "watch_summary": {
            "duration_seconds": 600.0,
            "effective_watch_seconds": effective,
            "effective_watch_ratio": ratio,
            "max_position_seconds": effective,
            "max_position_ratio": ratio,
        },
    }


def _snapshot(items, *, marker=None, assignment=ASSIGNMENT, extra_courses=None):
    course = {
        "markdown_path": f"C:/不存在的目录/{assignment}",
        "items": {item["id"]: item for item in items},
    }
    if marker is not None:
        course["last_progress_marker"] = marker
    courses = {"course-key": course}
    if extra_courses:
        courses.update(extra_courses)
    return {
        "profile": {"student_name": "张三", "school_name": "示例学校"},
        "progress": {"courses": courses},
    }


def test_returns_episodes_with_keys_and_ratios():
    snapshot = _snapshot(
        [_item(1, ratio=1.0), _item(2, ratio=0.0)],
        marker={"video_id": "video-0001", "marked_at": "2026-11-04 12:00:00"},
    )

    payload = build_learning_insights({"assignment_title": ASSIGNMENT}, snapshot=snapshot)

    assert payload["ok"] is True
    assert payload["source"] == "local"
    student = payload["students"][0]
    assert student["student_name"] == "张三"
    assert student["school_name"] == "示例学校"
    assert student["total_episodes"] == 2
    by_key = {episode["key"]: episode for episode in student["episodes"]}
    assert by_key["BV1SQNB6TESS:P1"]["effective_watch_ratio"] == 1.0
    assert by_key["BV1SQNB6TESS:P1"]["max_position_ratio"] == 1.0
    # 回执时间只落在标记指向的那一集上，别集不借用。
    assert by_key["BV1SQNB6TESS:P1"]["received_at"] == "2026-11-04 12:00:00"
    assert by_key["BV1SQNB6TESS:P2"]["received_at"] is None
    # 任务 MD 不存在、读不到截止时间：无法判定按时，按时率是「未设置」。
    assert student["on_time_rate"] == "未设置"
    assert by_key["BV1SQNB6TESS:P1"]["on_time"] is None


def test_empty_denominator_returns_unset_not_zero():
    item = _item(1)
    del item["url"]

    payload = build_learning_insights({"assignment_title": ASSIGNMENT}, snapshot=_snapshot([item]))

    student = payload["students"][0]
    assert student["total_episodes"] == 0
    assert student["unkeyed_items"] == 1
    assert student["on_time_rate"] == "未设置"


def test_multiple_courses_without_filter_needs_manual_match():
    other_course = {
        "markdown_path": f"C:/不存在的目录/{OTHER_ASSIGNMENT}",
        "items": {"video-0001": _item(1)},
    }
    snapshot = _snapshot([_item(1)], extra_courses={"course-key-2": other_course})

    payload = build_learning_insights({}, snapshot=snapshot)

    assert payload["ok"] is False
    assert payload["error"] == "needs_manual_match"
    assert payload["candidates"] == sorted([OTHER_ASSIGNMENT, ASSIGNMENT])


def test_assignment_title_filter_is_exact():
    other_course = {
        "markdown_path": f"C:/不存在的目录/{OTHER_ASSIGNMENT}",
        "items": {"video-0001": _item(1)},
    }
    snapshot = _snapshot([_item(1), _item(2)], extra_courses={"course-key-2": other_course})

    payload = build_learning_insights({"assignment_title": OTHER_ASSIGNMENT}, snapshot=snapshot)

    assert payload["ok"] is True
    assert payload["students"][0]["assignment_title"] == OTHER_ASSIGNMENT
    assert payload["students"][0]["total_episodes"] == 1


def test_deadline_from_markdown_and_on_time(tmp_path):
    md_path = tmp_path / ASSIGNMENT
    md_path.write_text("# 作业\n\n截止时间：2026-11-10 23:59\n", encoding="utf-8")
    snapshot = _snapshot(
        [_item(1, ratio=1.0), _item(2, ratio=1.0)],
        marker={"video_id": "video-0001", "marked_at": "2026-11-04 12:00:00"},
    )
    snapshot["progress"]["courses"]["course-key"]["markdown_path"] = str(md_path)

    payload = build_learning_insights({"assignment_title": ASSIGNMENT}, snapshot=snapshot)

    student = payload["students"][0]
    assert student["effective_deadline"] == "2026-11-10T23:59:00Z"
    by_key = {episode["key"]: episode for episode in student["episodes"]}
    assert by_key["BV1SQNB6TESS:P1"]["on_time"] is True
    # 看完了但没有回执：不算按时。
    assert by_key["BV1SQNB6TESS:P2"]["on_time"] is False
    assert student["on_time_count"] == 1
    assert student["on_time_rate"] == 0.5
