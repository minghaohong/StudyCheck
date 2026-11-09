from __future__ import annotations

import sys
from pathlib import Path

RECEIVER = Path(__file__).resolve().parents[2] / "02_后端" / "receiver"
if str(RECEIVER) not in sys.path:
    sys.path.insert(0, str(RECEIVER))

from student_profile_store import bind_profile, init_profile_tables, save_snapshot, save_avatar


def test_old_device_does_not_erase_newer_card_or_other_cards(tmp_path):
    database = tmp_path / "review.sqlite"
    init_profile_tables(database)
    bind_profile(database, "测试学生", "测试学校")
    save_snapshot(database, "测试学生", "测试学校", "12345678", {
        "progress": {"courses": {"course": {"items": {
            "card-a": {"homework_status": "saved", "homework_updated_at": "2026-11-04 12:00:00"},
            "card-b": {"homework_status": "saved", "homework_updated_at": "2026-11-04 12:00:00"},
        }}}}
    })
    result = save_snapshot(database, "测试学生", "测试学校", "12345678", {
        "progress": {"courses": {"course": {"items": {
            "card-a": {"homework_status": "not_started", "homework_updated_at": "2026-11-03 12:00:00"},
            "card-c": {"homework_status": "saved", "homework_updated_at": "2026-11-04 13:00:00"},
        }}}}
    })
    cards = result["snapshot"]["progress"]["courses"]["course"]["items"]
    assert cards["card-a"]["homework_status"] == "saved"
    assert set(cards) == {"card-a", "card-b", "card-c"}


def test_avatar_update_keeps_existing_progress(tmp_path):
    import base64

    database = tmp_path / "review.sqlite"
    init_profile_tables(database)
    bind_profile(database, "测试学生", "测试学校")
    save_snapshot(database, "测试学生", "测试学校", "12345678", {
        "progress": {"courses": {"course": {"items": {"card-a": {"homework_status": "saved"}}}}}
    })
    image = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xd9").decode("ascii")
    result = save_avatar(database, "测试学生", "测试学校", "12345678", image)
    assert result["snapshot"]["avatar_data_url"] == image
    assert result["snapshot"]["progress"]["courses"]["course"]["items"]["card-a"]["homework_status"] == "saved"
