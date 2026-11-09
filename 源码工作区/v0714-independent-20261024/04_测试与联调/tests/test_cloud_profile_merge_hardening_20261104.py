"""云端快照合并加固：时间归一、观看汇总、逐卡自查维度、并发写不丢更新。

这些用例直接压 ``student_profile_store``，不经过 HTTP，也不需要真实服务器。
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

import pytest

RECEIVER = Path(__file__).resolve().parents[2] / "02_后端" / "receiver"
if str(RECEIVER) not in sys.path:
    sys.path.insert(0, str(RECEIVER))

from student_profile_store import (  # noqa: E402
    bind_profile,
    init_profile_tables,
    save_snapshot,
    watch_summary_is_complete,
)


@pytest.fixture()
def database(tmp_path):
    path = tmp_path / "review.sqlite"
    init_profile_tables(path)
    bind_profile(path, "测试学生", "测试学校")
    return path


def _save(database, cards):
    return save_snapshot(
        database,
        "测试学生",
        "测试学校",
        "12345678",
        {"progress": {"courses": {"course": {"items": cards}}}},
    )


def _cards(database):
    import json
    import sqlite3

    with sqlite3.connect(database) as connection:
        row = connection.execute("SELECT snapshot_json FROM student_cloud_profiles").fetchone()
    snapshot = json.loads(row[0])
    return snapshot["progress"]["courses"]["course"]["items"]


def _session(session_id, *, watched, position, duration=600, updated_at="2026-11-04 12:00:00"):
    return {
        "id": session_id,
        "duration_seconds": duration,
        "watched_seconds": watched,
        "max_position_seconds": position,
        "last_position_seconds": position,
        "updated_at": updated_at,
    }


def test_unpadded_hour_is_not_treated_as_newer(database):
    """「2026-11-04 9:00:00」按字典序比 12:00 更大，但实际更早。"""
    _save(database, {"card-a": {"homework_status": "saved", "homework_updated_at": "2026-11-04 12:00:00"}})
    _save(database, {"card-a": {"homework_status": "not_started", "homework_updated_at": "2026-11-04 9:00:00"}})
    assert _cards(database)["card-a"]["homework_status"] == "saved"


def test_iso_and_space_separator_are_compared_as_time(database):
    """带 T 的 ISO 写法与空格写法混用时，不能用字符串比大小。"""
    _save(database, {"card-a": {"homework_status": "saved", "homework_updated_at": "2026-11-04T12:00:00"}})
    _save(database, {"card-a": {"homework_status": "not_started", "homework_updated_at": "2026-11-04 9:30:00"}})
    assert _cards(database)["card-a"]["homework_status"] == "saved"

    _save(database, {"card-a": {"homework_status": "completed", "homework_updated_at": "2026-11-04T13:00:00"}})
    assert _cards(database)["card-a"]["homework_status"] == "completed"


def test_unparsable_time_never_wins(database):
    _save(database, {"card-a": {"homework_status": "saved", "homework_updated_at": "2026-11-04 12:00:00"}})
    _save(database, {"card-a": {"homework_status": "not_started", "homework_updated_at": "昨晚"}})
    assert _cards(database)["card-a"]["homework_status"] == "saved"


def test_two_devices_half_watch_merge_into_completed_summary(database):
    """两台设备各看一半：会话合并后汇总必须重算，否则教师端永远显示没看完。"""
    _save(database, {"card-a": {
        "watch_sessions": {"s1": _session("s1", watched=300, position=300, updated_at="2026-11-04 12:00:00")},
        "watch_summary": {"duration_seconds": 600, "effective_watch_ratio": 0.5, "max_position_ratio": 0.5},
    }})
    _save(database, {"card-a": {
        "watch_sessions": {"s2": _session("s2", watched=300, position=600, updated_at="2026-11-04 13:00:00")},
        "watch_summary": {"duration_seconds": 600, "effective_watch_ratio": 0.5, "max_position_ratio": 0.5},
    }})
    card = _cards(database)["card-a"]
    assert set(card["watch_sessions"]) == {"s1", "s2"}
    summary = card["watch_summary"]
    assert summary["session_count"] == 2
    assert summary["effective_watch_ratio"] == 1.0
    assert summary["max_position_ratio"] == 1.0
    assert watch_summary_is_complete(summary) is True


def test_same_session_keeps_newer_snapshot_of_it(database):
    """同一 session 被旧设备重传时，不能被更早的记录覆盖。"""
    _save(database, {"card-a": {"watch_sessions": {
        "s1": _session("s1", watched=480, position=600, updated_at="2026-11-04 13:00:00")
    }}})
    _save(database, {"card-a": {"watch_sessions": {
        "s1": _session("s1", watched=60, position=60, updated_at="2026-11-04 9:00:00")
    }}})
    session = _cards(database)["card-a"]["watch_sessions"]["s1"]
    assert session["watched_seconds"] == 480
    assert session["max_position_seconds"] == 600


def test_self_check_state_is_protected_by_its_own_timestamp(database):
    """自查状态有自己的时间字段，不能被另一维度的新时间顺手改掉。"""
    _save(database, {"card-a": {
        "self_check_status": "checked",
        "self_check_updated_at": "2026-11-04 12:00:00",
        "self_check_submission_id": "sub-1",
        "completed": True,
        "completion_state_updated_at": "2026-11-04 12:00:00",
    }})
    _save(database, {"card-a": {
        "self_check_status": "unchecked",
        "self_check_updated_at": "2026-11-04 9:00:00",
        "completed": True,
        "completion_state_updated_at": "2026-11-04 13:00:00",
    }})
    card = _cards(database)["card-a"]
    assert card["self_check_status"] == "checked"
    assert card["self_check_submission_id"] == "sub-1"
    assert card["completion_state_updated_at"] == "2026-11-04 13:00:00"


def test_concurrent_devices_do_not_lose_each_others_cards(database):
    """四台设备同时写同一个档案：读-改-写必须在同一个事务里。"""
    errors: list[BaseException] = []

    def worker(prefix: str) -> None:
        try:
            for index in range(8):
                save_snapshot(
                    database,
                    "测试学生",
                    "测试学校",
                    "12345678",
                    {"progress": {"courses": {"course": {"items": {
                        f"{prefix}-{index}": {"homework_status": "saved", "homework_updated_at": "2026-11-04 12:00:00"}
                    }}}}},
                )
        except BaseException as exc:  # noqa: BLE001 - 测试里要把异常带出来
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(prefix,)) for prefix in ("a", "b", "c", "d")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert errors == []
    cards = _cards(database)
    expected = {f"{prefix}-{index}" for prefix in ("a", "b", "c", "d") for index in range(8)}
    assert expected.issubset(set(cards)), f"丢了 {sorted(expected - set(cards))}"


def test_avatar_survives_concurrent_progress_sync(database):
    import base64

    image = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xd9").decode("ascii")
    save_snapshot(database, "测试学生", "测试学校", "12345678", {"avatar_data_url": image})
    _save(database, {"card-a": {"homework_status": "saved"}})
    import json
    import sqlite3

    with sqlite3.connect(database) as connection:
        snapshot = json.loads(connection.execute("SELECT snapshot_json FROM student_cloud_profiles").fetchone()[0])
    assert snapshot["avatar_data_url"] == image
    assert snapshot["progress"]["courses"]["course"]["items"]["card-a"]["homework_status"] == "saved"
