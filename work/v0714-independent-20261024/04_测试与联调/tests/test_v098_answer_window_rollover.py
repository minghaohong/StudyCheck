"""v0.9.8 作答窗口「隔天回来」不再永久锁死。

学生昨天看完视频、没来得及写完，今天回来时旧窗口早已过期。旧逻辑会一直拿那条
过期窗口算，于是他一打开播放页就被告知「窗口已结束」，重看视频也解不开——这正是
截图里「视频已看完 100%，右侧却写不能作答」的成因。

新口径：
* 同一天内的多个窗口仍然取最早一次，重播不延长（v0.7.13 规则不放宽）；
* 手上只剩「上一个自然日」的旧窗口时，重新看完视频可以开今天的新窗口，并标记
  ``reopenable``，让页面告诉学生怎么自救。
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from services import playback_service  # noqa: E402


MD_TEXT = """# 第1天 Codex 功能课

## 学习材料

- 视频：理解界面区域和任务状态 https://example.com/v1
"""


def _yesterday_ts() -> float:
    """昨天同一时刻（保证跨自然日），返回时间戳。"""
    return (datetime.now() - timedelta(days=1)).timestamp()


def _sessions(tmp_path: Path, rows: dict[str, dict]) -> Path:
    path = tmp_path / "playback_sessions.json"
    path.write_text(json.dumps({"sessions": rows}, ensure_ascii=False), encoding="utf-8")
    return path


def _record(md: Path, *, started: float, expires: float, video_id: str = "v1") -> dict:
    return {
        "markdown_path": str(md),
        "day_key": "day01",
        "video_id": video_id,
        "title": "理解界面区域和任务状态",
        "learning_session_started_at": started,
        "learning_session_expires_at": expires,
        "learning_session_duration_seconds": 1200,
    }


def _state(tmp_path: Path, md: Path, sessions_path: Path) -> dict:
    return playback_service.answer_window_state(
        sessions_path, md, "day01", video_id="v1"
    )


def test_stale_window_from_yesterday_is_frozen_and_not_reopenable(tmp_path: Path) -> None:
    """v0.9.9 纠正：隔天旧窗口仍然过期，页面可访问但不自动续时。"""
    md = tmp_path / "day01.md"
    md.write_text(MD_TEXT, encoding="utf-8")
    started = _yesterday_ts()
    sessions = _sessions(tmp_path, {"a" * 32: _record(md, started=started, expires=started + 1200)})

    state = _state(tmp_path, md, sessions)
    assert state["enabled"] is True
    assert state["frozen"] is True, "旧窗口当然已经过期"
    assert state["reopenable"] is False, "单视频限时是已批准规则，隔天不能自动发新窗口"
    assert "申请老师放行" in state["frozen_text"]
    assert "重新看完本视频" not in state["frozen_text"], "不能承诺自动重开"


def test_same_day_expired_window_is_not_reopenable(tmp_path: Path) -> None:
    md = tmp_path / "day01.md"
    md.write_text(MD_TEXT, encoding="utf-8")
    now = time.time()
    # 1 秒前刚过期：一定落在今天（除非在零点后 1 秒内跑测试，可忽略）。
    sessions = _sessions(
        tmp_path, {"b" * 32: _record(md, started=now - 1201, expires=now - 1)}
    )

    state = _state(tmp_path, md, sessions)
    assert state["frozen"] is True
    assert state["reopenable"] is False, "同一天内重播不许延长，这条不能被顺手放宽"
    assert "申请老师放行" in state["frozen_text"]


def test_today_window_wins_over_yesterday_leftover(tmp_path: Path) -> None:
    md = tmp_path / "day01.md"
    md.write_text(MD_TEXT, encoding="utf-8")
    now = time.time()
    old_start = _yesterday_ts()
    sessions = _sessions(
        tmp_path,
        {
            "a" * 32: _record(md, started=old_start, expires=old_start + 1200),
            "c" * 32: _record(md, started=now - 60, expires=now + 1140),
        },
    )

    state = _state(tmp_path, md, sessions)
    assert state["frozen"] is False
    assert state["reopenable"] is False
    assert state["expires_at"] == pytest.approx(now + 1140, abs=2)


def test_rewatching_after_yesterday_does_not_open_a_new_window(tmp_path: Path) -> None:
    """v0.9.9 纠正：隔天重看不发新窗口，保留原过期记录（续时走教师审批）。"""
    md = tmp_path / "day01.md"
    md.write_text(MD_TEXT, encoding="utf-8")
    old_start = _yesterday_ts()
    sessions_path = _sessions(
        tmp_path, {"a" * 32: _record(md, started=old_start, expires=old_start + 1200)}
    )

    store = playback_service.PlaybackSessionStore(sessions_path)
    record = {
        "markdown_path": str(md),
        "day_key": "day01",
        "video_id": "v1",
        "learning_session_duration_seconds": 1200,
    }
    reused = store.create_learning_session(record)
    assert abs(float(reused["learning_session_expires_at"]) - (old_start + 1200)) < 2, (
        "不得自动续时：过期时间必须还是昨天那条"
    )
    assert abs(float(reused["learning_session_started_at"]) - old_start) < 2
    store.remember("e" * 32, reused)

    state = _state(tmp_path, md, sessions_path)
    assert state["frozen"] is True, "重看视频不能解锁作答"
    assert state["reopenable"] is False


def test_rewatching_same_day_keeps_the_original_window(tmp_path: Path) -> None:
    md = tmp_path / "day01.md"
    md.write_text(MD_TEXT, encoding="utf-8")
    now = time.time()
    sessions_path = _sessions(
        tmp_path, {"d" * 32: _record(md, started=now - 300, expires=now + 900)}
    )
    store = playback_service.PlaybackSessionStore(sessions_path)
    record = {
        "markdown_path": str(md),
        "day_key": "day01",
        "video_id": "v1",
        "learning_session_duration_seconds": 1200,
    }
    reused = store.create_learning_session(record)
    assert abs(float(reused["learning_session_expires_at"]) - (now + 900)) < 5, "同日重看不得续命"
