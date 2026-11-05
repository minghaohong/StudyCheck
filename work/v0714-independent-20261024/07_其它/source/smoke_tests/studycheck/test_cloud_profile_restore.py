import threading
import urllib.error
from pathlib import Path
from types import SimpleNamespace

from learning import progress_io, progress_store
from workflows import cloud_profile, runtime_context


def test_profile_request_retries_transient_network_failure(monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(
        runtime_context,
        "load_config",
        lambda: SimpleNamespace(backend_base_url="https://offline.invalid", backend_api_token="token"),
    )
    monkeypatch.setattr(cloud_profile.time, "sleep", lambda _seconds: None)

    def offline(request, timeout):
        calls.append((request.full_url, timeout))
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(cloud_profile.urllib.request, "urlopen", offline)
    try:
        cloud_profile._request({"action": "bind"})
    except ConnectionError as exc:
        assert "本地学习仍可继续" in str(exc)
    else:
        raise AssertionError("网络连接失败应返回可操作的离线提示")
    assert len(calls) == 2


def test_second_device_restores_and_merges_progress(tmp_path: Path, monkeypatch, receiver_module) -> None:
    database = tmp_path / "receiver.db"
    receiver_module.init_db(database)
    receiver_module.init_profile_tables(database)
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
    monkeypatch.setattr(runtime_context, "load_config", lambda: SimpleNamespace(backend_base_url=base, backend_api_token="student-token"))

    first_path = tmp_path / "device-one" / "learning_progress.json"
    monkeypatch.setattr(progress_store, "LEARNING_PROGRESS_PATH", first_path)
    progress_io.save_progress(first_path, {"courses": {"course-a": {"items": {"v1": {"completed": True, "completed_at": "2026-10-12T10:00:00+08:00"}}}}})
    try:
        first = cloud_profile.bind_and_sync("测试学生", "测试学校")
        assert first["created"] is True

        second_path = tmp_path / "device-two" / "learning_progress.json"
        monkeypatch.setattr(progress_store, "LEARNING_PROGRESS_PATH", second_path)
        second = cloud_profile.bind_and_sync("测试学生", "测试学校", first["recovery_code"])
        restored = progress_io.load_progress(second_path)
        assert second["restored_course_count"] == 1
        assert restored["courses"]["course-a"]["items"]["v1"]["completed"] is True
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
