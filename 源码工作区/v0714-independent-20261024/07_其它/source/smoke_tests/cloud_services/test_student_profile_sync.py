from pathlib import Path
import sys
import json
import threading
import urllib.error
import urllib.request

import pytest


RECEIVER_DIR = Path(__file__).resolve().parents[2] / "cloud_services" / "receiver"
sys.path.insert(0, str(RECEIVER_DIR))

from student_profile_store import (  # noqa: E402
    MAX_SNAPSHOT_BYTES,
    ProfileSyncError,
    bind_profile,
    init_profile_tables,
    save_snapshot,
)


def test_first_bind_sync_and_second_device_restore(tmp_path: Path) -> None:
    database = tmp_path / "review.db"
    init_profile_tables(database)
    first = bind_profile(database, "张三", "示例学校")
    assert first["created"] is True
    assert first["recovery_code"].startswith("SC-")

    snapshot = {"progress": {"courses": {"course-a": {"items": {"video-1": {"completed": True}}}}}}
    saved = save_snapshot(database, "张三", "示例学校", first["recovery_code"], snapshot)
    assert saved["snapshot"] == snapshot

    restored = bind_profile(database, "张三", "示例学校", first["recovery_code"].lower())
    assert restored["created"] is False
    assert restored["snapshot"] == snapshot


def test_existing_identity_requires_correct_recovery_code(tmp_path: Path) -> None:
    database = tmp_path / "review.db"
    init_profile_tables(database)
    bind_profile(database, "李四", "示例学校")
    with pytest.raises(ProfileSyncError) as missing:
        bind_profile(database, "李四", "示例学校")
    assert missing.value.code == "RECOVERY_CODE_REQUIRED"
    with pytest.raises(ProfileSyncError) as invalid:
        bind_profile(database, "李四", "示例学校", "SC-WRONG-CODE")
    assert invalid.value.code == "RECOVERY_CODE_INVALID"


def test_snapshot_size_is_bounded(tmp_path: Path) -> None:
    database = tmp_path / "review.db"
    init_profile_tables(database)
    first = bind_profile(database, "王五", "示例学校")
    with pytest.raises(ProfileSyncError) as oversized:
        save_snapshot(database, "王五", "示例学校", first["recovery_code"], {"data": "x" * MAX_SNAPSHOT_BYTES})
    assert oversized.value.code == "SNAPSHOT_TOO_LARGE"


def test_http_bind_sync_and_restore(tmp_path: Path, receiver_module) -> None:
    database = tmp_path / "receiver.db"
    receiver_module.init_db(database)
    init_profile_tables(database)
    config = receiver_module.ReceiverConfig(
        host="127.0.0.1", port=0, database_path=database,
        api_token="student-token", admin_token="admin-token",
        auto_close_after_final=False, auto_close_time="10:00",
        auto_close_check_interval_seconds=300,
    )
    server = receiver_module.ReceiverHTTPServer(("127.0.0.1", 0), receiver_module.ReceiverHandler)
    server.config = config
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def post(payload):
        request = urllib.request.Request(
            base + "/api/student-profile",
            data=json.dumps(payload, ensure_ascii=False).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer student-token"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read())

    try:
        first = post({"action": "bind", "student_name": "赵六", "school_name": "示例学校"})
        code = first["recovery_code"]
        snapshot = {"progress": {"courses": {"c1": {"items": {"v1": {"completed": True}}}}}}
        assert post({"action": "sync", "student_name": "赵六", "school_name": "示例学校", "recovery_code": code, "snapshot": snapshot})["snapshot"] == snapshot
        restored = post({"action": "bind", "student_name": "赵六", "school_name": "示例学校", "recovery_code": code})
        assert restored["snapshot"] == snapshot
        with pytest.raises(urllib.error.HTTPError) as denied:
            post({"action": "bind", "student_name": "赵六", "school_name": "示例学校", "recovery_code": "SC-BAD"})
        assert denied.value.code == 403
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
