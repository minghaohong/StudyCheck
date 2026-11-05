"""作答窗口「过期即冻结该视频编辑」语义回归。

历史说明：v0.7.11 曾把窗口过期降级成 warn，但当时的窗口是「整日一个」，
过期就等于整天不能改、也不能交，死锁没有消失。v0.7.14 起窗口改成
**每个视频独立 20 分钟**（观看核验后才开启），过期只冻结这个视频的编辑与
自查入口；已保存答案仍可参加按天自查与提交，因此它不再出现在整日 blockers 里。
本文件钉住这一半语义；窗口的开启条件见 test_v0713_answer_window_rules.py。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from tests.test_v079_learning_flow import _controller, _get, _open, isolated, local_server  # noqa: E402,F401
from workflows import submit_review  # noqa: E402


def _expire_window(controller, record) -> None:
    record["learning_session_expires_at"] = time.time() - 60
    record["learning_session_duration_seconds"] = 1200
    controller.sessions.write_sessions()


def test_expired_window_freezes_that_video_but_not_day_submission(isolated: dict) -> None:
    """窗口过期：冻结该视频的编辑与自查入口，但不把整天的提交判死。

    v0.7.14 起作答窗口按「每个视频」独立计量，过期只影响这个视频能不能再改；
    已保存的答案仍可参加按天自查与提交，否则「先做完再统一提交」的学生会被卡死。
    """
    from web_desktop import actions

    controller = _controller(isolated)
    _token, record = _open(controller, isolated)
    controller.complete_video(record, {"event": "complete", "duration_seconds": 100.0,
                                       "watched_seconds": 100.0, "position_seconds": 100.0})
    _expire_window(controller, record)

    readiness = actions.submit_readiness("day01")
    windows = {item["video_id"]: item for item in readiness["answer_windows"]}
    window = windows[isolated["video_id"]]
    assert window["enabled"] is True and window["frozen"] is True
    window_check = next(check for check in readiness["checks"]
                        if check["code"] == f"answer_window:{isolated['video_id']}")
    assert window_check["level"] == "info" and "已结束" in window_check["detail"]

    # v0.8.7：窗口过期只冻结该视频的作答，不再拦提交 —— 这里必须放行。
    submit_review.ensure_learning_window_open(
        {
            "learning_md_path": str(isolated["markdown_path"]),
            "learning_day_key": "day01",
            "learning_video_id": isolated["video_id"],
        }
    )


def test_v06_overview_does_not_block_day_on_frozen_window(isolated: dict, local_server: dict) -> None:
    """「还差什么才能提交」面板里，窗口过期只影响单视频编辑，不作为 block。"""
    controller = local_server["controller"]
    now = time.time()
    controller.sessions.remember(
        "y" * 32,
        {
            "markdown_path": str(isolated["markdown_path"]),
            "video_id": isolated["video_id"],
            "video_path": "",
            "title": "电阻",
            "day_key": "day01",
            "learning_session_started_at": now - 1800,
            "learning_session_expires_at": now - 600,
            "learning_session_duration_seconds": 1200,
        },
    )
    status, payload = _get(local_server["base"], "/api/v06/overview?day_key=day01", local_server["token"])
    assert status == 200 and payload["ok"] is True
    local = payload["local"]
    assert local["checked"] is True
    assert not any((item.get("code") or "").endswith("ANSWER_WINDOW") for item in local["blockers"]), (
        "过期窗口不是整日提交的阻塞项"
    )


def test_window_is_absolute_across_edits_and_attachments(isolated: dict) -> None:
    """填写、修改、上传附件共用同一个绝对窗口：任何一次作答动作都不刷新截止时刻。"""
    controller = _controller(isolated)
    _token, record = _open(controller, isolated)
    opened = controller.complete_video(record, {"event": "complete", "duration_seconds": 100.0,
                                                "watched_seconds": 100.0, "position_seconds": 100.0})["answer_window"]
    time.sleep(1.1)
    controller.save_homework(record, {"question_1": "第一次"})
    controller.upload_attachment(
        record, {"field_key": "question_1", "file_name": "a.txt", "content": b"x", "content_type": "text/plain"}
    )
    controller.save_homework(record, {"question_1": "修改后"})
    window = controller.answer_window(record)
    assert window["expires_at"] == pytest.approx(opened["expires_at"], rel=0, abs=0.001)
    assert window["started_at"] == pytest.approx(opened["started_at"], rel=0, abs=0.001)
