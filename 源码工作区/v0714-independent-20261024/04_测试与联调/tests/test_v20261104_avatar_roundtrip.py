"""头像跨设备回读的端到端验证（2026-11-04）。

链路：学生 A 设备设置头像 → 云端保存 → 学生 B 设备绑定同一身份 → 回读头像。

既要验证「回读得到」，也要验证两条容易被忽略的破坏路径：

- 新设备没有任何头像时同步，**不能**把云端已有头像清空；
- 非法头像（不是 JPEG、超大、伪 base64）被拒绝时，原头像必须原样保留。
"""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

RECEIVER = Path(__file__).resolve().parents[2] / "02_后端" / "receiver"
if str(RECEIVER) not in sys.path:
    sys.path.insert(0, str(RECEIVER))

from learning import progress_io, progress_store  # noqa: E402
from student_profile_store import (  # noqa: E402
    ProfileSyncError,
    bind_profile,
    init_profile_tables,
    save_answer_windows,
    save_avatar,
    save_snapshot,
)
from workflows import cloud_profile  # noqa: E402


JPEG = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xe0" + b"x" * 64 + b"\xff\xd9").decode("ascii")


@pytest.fixture()
def database(tmp_path):
    path = tmp_path / "review.sqlite"
    init_profile_tables(path)
    bind_profile(path, "测试学生", "测试学校")
    return path


def _snapshot(database) -> dict:
    import sqlite3

    with sqlite3.connect(database) as connection:
        return json.loads(connection.execute("SELECT snapshot_json FROM student_cloud_profiles").fetchone()[0])


# ---------------------------------------------------------------------------
# 一、云端存储侧：换个设备还读得到
# ---------------------------------------------------------------------------

def test_avatar_survives_rebind_from_another_device(database):
    """第一台设备设头像，第二台设备绑定后必须读到同一张图。"""
    save_avatar(database, "测试学生", "测试学校", "12345678", JPEG)
    rebound = bind_profile(database, "测试学生", "测试学校", "12345678")
    assert rebound["snapshot"]["avatar_data_url"] == JPEG


def test_sync_without_avatar_does_not_erase_existing_one(database):
    """新设备同步进度时带空头像：不能把别人的头像抹掉。"""
    save_avatar(database, "测试学生", "测试学校", "12345678", JPEG)
    save_snapshot(database, "测试学生", "测试学校", "12345678", {
        "avatar_data_url": "",
        "progress": {"courses": {"course": {"items": {"card-a": {"homework_status": "saved"}}}}},
    })
    snapshot = _snapshot(database)
    assert snapshot["avatar_data_url"] == JPEG
    assert snapshot["progress"]["courses"]["course"]["items"]["card-a"]["homework_status"] == "saved"


def test_invalid_avatar_is_rejected_and_previous_one_kept(database):
    save_avatar(database, "测试学生", "测试学校", "12345678", JPEG)
    for bad in (
        "data:image/png;base64," + base64.b64encode(b"\x89PNG").decode("ascii"),
        "data:image/jpeg;base64,not-a-real-base64!!",
        "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff" + b"x" * (200 * 1024)).decode("ascii"),
        "",
    ):
        with pytest.raises(ProfileSyncError):
            save_avatar(database, "测试学生", "测试学校", "12345678", bad)
    assert _snapshot(database)["avatar_data_url"] == JPEG


def test_avatar_upload_keeps_progress_and_answer_windows(database):
    save_snapshot(database, "测试学生", "测试学校", "12345678", {
        "progress": {"courses": {"course": {"items": {"card-a": {
            "completed": True, "completion_state_updated_at": "2026-11-04 12:00:00"
        }}}}}
    })
    windows = [{
        "markdown_sha256": "a" * 64, "video_id": "video-0001",
        "started_at": 1_700_000_000.0, "expires_at": 1_700_007_200.0,
    }]
    save_answer_windows(database, "测试学生", "测试学校", "12345678", windows)

    save_avatar(database, "测试学生", "测试学校", "12345678", JPEG)

    snapshot = _snapshot(database)
    assert snapshot["avatar_data_url"] == JPEG
    assert snapshot["progress"]["courses"]["course"]["items"]["card-a"]["completed"] is True
    assert snapshot["answer_windows"] == windows


# ---------------------------------------------------------------------------
# 二、客户端侧：绑定后真的写到本机界面状态
# ---------------------------------------------------------------------------

def test_bind_and_sync_writes_remote_avatar_to_local_ui_state(tmp_path, monkeypatch):
    """换机绑定时，云端头像必须落到本地 UI 状态，学生才看得见。"""
    ui_state_path = tmp_path / "ui_state.json"
    requests: list[dict] = []

    def fake_request(payload):
        requests.append(payload)
        if payload["action"] == "bind":
            return {
                "created": False,
                "recovery_code": "12345678",
                "snapshot": {"avatar_data_url": JPEG, "progress": {"courses": {}}},
                "updated_at": "2026-11-04 12:00:00",
            }
        return {"ok": True, "updated_at": "2026-11-04 12:05:00"}

    monkeypatch.setattr(cloud_profile, "_request", fake_request)
    monkeypatch.setattr(cloud_profile, "_cache_answer_windows", lambda *a, **k: [])
    monkeypatch.setattr(cloud_profile.cloud_status, "list_remote_status_items", lambda *a, **k: [])
    monkeypatch.setattr(cloud_profile.runtime_context, "UI_STATE_PATH", ui_state_path)
    monkeypatch.setattr(cloud_profile.progress_io, "save_progress", lambda *a, **k: None)
    monkeypatch.setattr(cloud_profile.progress_io, "load_progress", lambda *a, **k: {"courses": {}})

    result = cloud_profile.bind_and_sync("测试学生", "测试学校", "12345678")

    assert result["recovery_code"] == "12345678"
    assert json.loads(ui_state_path.read_text(encoding="utf-8"))["avatar_data_url"] == JPEG
    sync_payload = next(item for item in requests if item["action"] == "sync")
    assert sync_payload["snapshot"]["avatar_data_url"] == JPEG


def test_bind_without_remote_avatar_does_not_send_empty_avatar(tmp_path, monkeypatch):
    """远端没有头像时，sync 里不要带空 avatar 字段（旧代码会借此清空云端头像）。"""
    ui_state_path = tmp_path / "ui_state.json"
    requests: list[dict] = []

    def fake_request(payload):
        requests.append(payload)
        if payload["action"] == "bind":
            return {"created": False, "recovery_code": "12345678",
                    "snapshot": {"progress": {"courses": {}}}, "updated_at": "2026-11-04 12:00:00"}
        return {"ok": True}

    monkeypatch.setattr(cloud_profile, "_request", fake_request)
    monkeypatch.setattr(cloud_profile, "_cache_answer_windows", lambda *a, **k: [])
    monkeypatch.setattr(cloud_profile.cloud_status, "list_remote_status_items", lambda *a, **k: [])
    monkeypatch.setattr(cloud_profile.runtime_context, "UI_STATE_PATH", ui_state_path)
    monkeypatch.setattr(cloud_profile.progress_io, "save_progress", lambda *a, **k: None)
    monkeypatch.setattr(cloud_profile.progress_io, "load_progress", lambda *a, **k: {"courses": {}})

    cloud_profile.bind_and_sync("测试学生", "测试学校", "12345678")

    sync_payload = next(item for item in requests if item["action"] == "sync")
    assert "avatar_data_url" not in sync_payload["snapshot"]
    assert not ui_state_path.exists() or "avatar_data_url" not in json.loads(
        ui_state_path.read_text(encoding="utf-8"))
