"""播放页交互回归：**「按暂停要按好几次」** 与空转上报（2026-11-12 复核 P05）。

两个独立成因，都会让学生觉得「点了没反应」：

A. 播放/暂停按钮里的图标随播放状态重绘，而 ``syncPlayerControls`` 绑在
   ``timeupdate`` 上——播放中每秒触发约 4 次，每次都换 ``innerHTML``。
   如果 mousedown 落在 ``<path>`` 上、mouseup 之前它被换掉，这次 click 就
   不会派发到 ``<button>``。修法两条一起上：
     * 图标对指针透明（``pointer-events:none``），点击目标永远是按钮本身；
     * 只有「是否暂停」真的变了才重绘。

B. 观看证据上报原来固定每 10 秒发一次，不看累计秒数涨没涨。暂停、缓冲、
   后台标签页时照样发，每次都要后端写 ``watch_log.json`` / ``task.json``，
   和视频读盘抢 I/O。现在 30 秒 + 累计涨够 5 秒才发。

这些是渲染进 HTML 的字符串，所以直接断言生成结果；不启动浏览器。
"""
from __future__ import annotations

from services import playback_page_service


def _render() -> str:
    page = {
        "title": "测试视频",
        "video_url": "/api/playback/stream?t=tok",
        "complete_url": "/api/playback/complete",
        "progress_url": "/api/playback/progress",
        "homework_save_url": "/api/homework/save",
        "attachment_upload_url": "/api/homework/attachment",
        "attachment_delete_url": "/api/homework/attachment/delete",
        "output_hint": "",
        "homework_fields_html": "",
        "question_jump_html": "",
        "draft_key": "draft@1",
        "session_id": "sess-1",
        "initial_watched_seconds": 12.5,
        "initial_last_position_seconds": 12.5,
        "initial_completed": "false",
        "declared_video_duration_seconds": "41",
    }
    return playback_page_service.render_player_page(page)


def test_player_icons_do_not_swallow_clicks() -> None:
    """图标不能吃掉指针事件，否则图标重绘会导致点击落空。"""
    html = _render()
    assert ".pc-btn svg, .pc-btn svg * { pointer-events: none; }" in html


def test_play_icon_only_repaints_when_paused_state_changes() -> None:
    """必须带 `lastPausedRendered` 幂等判断，不能再无条件重写 innerHTML。"""
    html = _render()
    assert "lastPausedRendered" in html
    # 旧写法（无条件重排）必须消失：它在一次 timeupdate 里就把节点换掉。
    assert "playerPlayIcon.innerHTML = video.paused" not in html


def test_progress_report_is_throttled_by_time_and_growth() -> None:
    """上报节流必须同时有「30 秒间隔」和「涨够 5 秒」两道闸。"""
    html = _render()
    assert "REPORT_INTERVAL_SECONDS = 30" in html
    assert "REPORT_MIN_GROWTH_SECONDS = 5" in html
    assert "totalWatchedNow - lastReportWatched < REPORT_MIN_GROWTH_SECONDS" in html
    # 旧的「每 10 秒无条件发」必须消失
    assert "if (now - lastReport >= 10) {" not in html


def test_pause_event_still_flushes_evidence() -> None:
    """节流之后，暂停时必须主动补发一次，否则最后几秒观看会丢。"""
    html = _render()
    assert "sendEvidence('pause')" in html
    assert "sendEvidence('close', true)" in html
