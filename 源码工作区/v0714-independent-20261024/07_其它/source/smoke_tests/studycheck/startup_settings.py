from __future__ import annotations

import json
import hashlib
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from desktop_app import HomeworkDesktopApp
from services import video_service
from storage import config_store, path_context, startup_storage_check, submission_store
from workflows import runtime_context
from workflows import update_check
from desktop.update_controller import UpdateController


class FakeVar:
    def __init__(self, value: Any = "") -> None:
        self.value = value

    def get(self) -> Any:
        return self.value

    def set(self, value: Any) -> None:
        self.value = value


class FakeEntry:
    def __init__(self, value: str = "") -> None:
        self.value = value
        self.state = "normal"

    def get(self) -> str:
        return self.value

    def cget(self, key: str) -> str:
        assert key == "state"
        return self.state

    def configure(self, **values: Any) -> None:
        if "state" in values:
            self.state = str(values["state"])

    def delete(self, _start: Any, _end: Any) -> None:
        self.value = ""

    def insert(self, _index: Any, value: str) -> None:
        self.value = value


class StartupSettingsHarness:
    _save_ui_state = HomeworkDesktopApp._save_ui_state
    _load_settings = HomeworkDesktopApp._load_settings
    _set_entry = HomeworkDesktopApp._set_entry
    _entry_value = staticmethod(HomeworkDesktopApp._entry_value)
    apply_learning_storage_dir = HomeworkDesktopApp.apply_learning_storage_dir
    refresh_learning_storage_text = HomeworkDesktopApp.refresh_learning_storage_text

    def __init__(self, storage_dir: Path) -> None:
        self.ui_state_save_after_id = None
        self.learning_md_path = FakeVar("")
        self.learning_storage_dir = FakeVar(str(storage_dir))
        self.learning_storage_text = FakeVar("")
        self.learning_day_scope = FakeVar("all")
        self.student_name = FakeEntry("测试学生")
        self.school_name = FakeEntry("测试学校")
        self.assignment_name = FakeEntry("")
        self.hide_operation_guide_on_startup = FakeVar(False)
        self.update_status_text = FakeVar("")
        self.learning_day_combobox = None
        self.student_profile_completed = True
        self.update_last_checked_date = "2026-09-02"
        self.update_last_notified_version = ""
        self.logs: list[str] = []
        self.user_logs: list[str] = []
        self.warnings: list[tuple[str, str]] = []
        self.errors: list[tuple[str, str]] = []
        self.learning_errors: list[str] = []

    def _current_learning_day_key(self) -> str:
        return str(self.learning_day_scope.get())

    def _append_log(self, text: str) -> None:
        self.logs.append(text)

    def _append_user_log(self, text: str) -> None:
        self.user_logs.append(text)

    def _show_warning(self, title: str, message: str) -> None:
        self.warnings.append((title, message))

    def _show_error(self, title: str, message: str) -> None:
        self.errors.append((title, message))

    def _set_learning_error(self, message: str) -> None:
        self.learning_errors.append(message)

    def _find_restorable_learning_md(self, _state: dict[str, Any]) -> None:
        return None

    def _set_assignment_name_from_md(self, _markdown_path: Path) -> None:
        raise AssertionError("本测试没有可恢复的 md，不应调用此方法")

    def _clear_learning_view_for_pending_md(self, _message: str) -> None:
        raise AssertionError("本测试没有可恢复的 md，不应调用此方法")


def _test_config() -> config_store.AppConfig:
    return config_store.AppConfig(
        school_name="测试学校",
        assignment_name="测试作业",
        codex_model="",
        backend_base_url="",
        backend_api_token="",
        update_manifest_url="",
        allow_submit_when_codex_unavailable=False,
    )


def test_save_then_restart_restores_learning_storage_dir(
    isolated_runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chosen_dir = isolated_runtime / "chosen-learning-storage"
    chosen_dir.mkdir()
    first_run = StartupSettingsHarness(chosen_dir)

    first_run._save_ui_state()
    saved_state = json.loads(runtime_context.UI_STATE_PATH.read_text(encoding="utf-8"))
    assert saved_state["learning_storage_dir"] == str(chosen_dir)

    monkeypatch.setattr(runtime_context, "load_config", _test_config)
    video_service.restore_downloads_dir(video_service.DEFAULT_DOWNLOADS_DIR)
    restarted = StartupSettingsHarness(video_service.DEFAULT_DOWNLOADS_DIR)
    restarted._load_settings()

    assert video_service.downloads_dir() == chosen_dir.resolve()
    assert restarted.learning_storage_dir.get() == str(chosen_dir.resolve())
    assert not restarted.learning_errors


def test_restart_keeps_invalid_storage_target_instead_of_silent_fallback(
    isolated_runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    blocked_parent = isolated_runtime / "blocked-parent"
    blocked_parent.write_text("不是目录", encoding="utf-8")
    invalid_dir = blocked_parent / "learning-storage"
    runtime_context.UI_STATE_PATH.write_text(
        json.dumps({"learning_storage_dir": str(invalid_dir)}, ensure_ascii=False),
        encoding="utf-8",
    )

    monkeypatch.setattr(runtime_context, "load_config", _test_config)
    video_service.restore_downloads_dir(video_service.DEFAULT_DOWNLOADS_DIR)
    restarted = StartupSettingsHarness(video_service.DEFAULT_DOWNLOADS_DIR)
    restarted._load_settings()

    assert video_service.downloads_dir() == invalid_dir.resolve()
    assert video_service.downloads_dir() != video_service.DEFAULT_DOWNLOADS_DIR
    assert restarted.learning_errors
    assert any(str(invalid_dir) in message for message in restarted.user_logs)


def test_default_startup_check_uses_user_config_and_rechecks_new_version(
    isolated_runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_data_dir = isolated_runtime / "startup-user-data"
    state_path = user_data_dir / "config" / "startup_state.json"
    monkeypatch.setattr(path_context, "USER_DATA_DIR", user_data_dir)
    monkeypatch.setattr(path_context, "STARTUP_STATE_PATH", state_path)
    monkeypatch.setattr(config_store, "APP_VERSION", "0.1.5")

    assert startup_storage_check.ensure_startup_storage_ready() is True
    assert json.loads(state_path.read_text(encoding="utf-8")) == {
        "storage_check_passed": True,
        "app_version": "0.1.5",
        "install_dir": startup_storage_check._normalized_install_dir(path_context.PACKAGE_DIR),
    }
    assert startup_storage_check.ensure_startup_storage_ready() is False

    monkeypatch.setattr(config_store, "APP_VERSION", "0.1.6")
    assert startup_storage_check.ensure_startup_storage_ready() is True
    assert json.loads(state_path.read_text(encoding="utf-8"))["app_version"] == "0.1.6"

    moved_install_dir = isolated_runtime / "moved" / "StudyCheck"
    assert startup_storage_check.ensure_startup_storage_ready(install_dir=moved_install_dir) is True
    moved_state = json.loads(state_path.read_text(encoding="utf-8"))
    assert moved_state["app_version"] == "0.1.6"
    assert moved_state["install_dir"] == startup_storage_check._normalized_install_dir(moved_install_dir)
    assert startup_storage_check.ensure_startup_storage_ready(install_dir=moved_install_dir) is False
    assert not list(user_data_dir.glob(".studycheck-storage-check-*.tmp"))


def test_database_initialization_failure_is_visible_to_user(
    isolated_runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[tuple[Any, ...]] = []

    class FakeRunner:
        def call_soon(self, callback: Any, *args: Any) -> None:
            events.append((callback, *args))

    harness = StartupSettingsHarness(video_service.DEFAULT_DOWNLOADS_DIR)
    harness.task_runner = FakeRunner()
    monkeypatch.setattr(submission_store, "init_db", lambda *_args: (_ for _ in ()).throw(OSError("数据库只读")))

    HomeworkDesktopApp._background_startup_init_worker(harness)  # type: ignore[arg-type]

    assert any("启动初始化数据库失败" in item for item in harness.logs)
    assert any("暂时不能保存或提交作业" in item for item in harness.user_logs)
    assert len(events) == 1
    assert events[0][1] == "本地数据初始化失败"


def test_broken_config_shows_warning_and_continues_with_defaults(
    isolated_runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(runtime_context, "load_config", lambda: (_ for _ in ()).throw(ValueError("配置 JSON 损坏")))
    harness = StartupSettingsHarness(video_service.DEFAULT_DOWNLOADS_DIR)

    harness._load_settings()

    assert harness.assignment_name.get() == ""
    assert harness.warnings
    assert harness.warnings[0][0] == "配置文件无法读取"
    assert "配置 JSON 损坏" in harness.warnings[0][1]


class _UpdateHandler(BaseHTTPRequestHandler):
    payload = b""

    def do_GET(self) -> None:  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Length", str(len(self.payload)))
        self.end_headers()
        self.wfile.write(self.payload)

    def log_message(self, _format: str, *_args: Any) -> None:
        return


def _serve_update_payload(payload: bytes) -> tuple[ThreadingHTTPServer, threading.Thread, str]:
    _UpdateHandler.payload = payload
    server = ThreadingHTTPServer(("127.0.0.1", 0), _UpdateHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, f"http://127.0.0.1:{server.server_port}/update"


class _UpdateRunner:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    def call_soon(self, callback: Any, *args: Any) -> None:
        self.calls.append((callback, *args))

    def set_var(self, variable: Any, value: Any) -> None:
        variable.set(value)


class _UpdateApp:
    def __init__(self) -> None:
        self.task_runner = _UpdateRunner()


class _UpdateFailureApp:
    def __init__(self) -> None:
        self.task_runner = _UpdateRunner()
        self.update_last_checked_date = "2026-10-06"
        self.update_status_text = FakeVar()
        self.saved = False
        self.user_logs: list[str] = []
        self.logs: list[str] = []

    def _save_ui_state(self) -> None:
        self.saved = True

    def _append_user_log(self, message: str) -> None:
        self.user_logs.append(message)

    def _append_log(self, message: str) -> None:
        self.logs.append(message)


def test_update_failure_does_not_suppress_the_next_automatic_retry() -> None:
    app = _UpdateFailureApp()
    controller = UpdateController(app)  # type: ignore[arg-type]

    controller._finish_failed("2026-10-07", "network timeout")

    assert app.update_last_checked_date == "2026-10-06"
    assert app.saved is True
    assert "检查失败" in app.update_status_text.get()
    assert any("network timeout" in item for item in app.logs)


def test_missing_manifest_setting_uses_official_update_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    config = config_store.AppConfig(
        school_name="StudyCheck",
        assignment_name="课程作业",
        codex_model="",
        backend_base_url=config_store.DEFAULT_BACKEND_BASE_URL,
        backend_api_token="",
        update_manifest_url="",
        allow_submit_when_codex_unavailable=False,
    )
    monkeypatch.setattr(update_check, "load_config", lambda: config)

    request = update_check.resolve_manifest_url()

    assert request.manifest_url == config_store.DEFAULT_UPDATE_MANIFEST_URL
    assert "/studycheck-api/api/update-manifest" not in request.manifest_url


def test_system_connection_replaces_legacy_token_without_overwriting_student_preferences(tmp_path: Path) -> None:
    user_config = tmp_path / "user-settings.json"
    client_config = tmp_path / "client-settings.json"
    system_config = tmp_path / "system-settings.json"
    user_config.write_text(json.dumps({
        "school_name": "旧版学校",
        "assignment_name": "学生自定义作业",
        "backend_base_url": "https://legacy.invalid/api",
        "backend_api_token": "legacy-token",
        "update_manifest_url": "https://legacy.invalid/manifest.json",
    }, ensure_ascii=False), encoding="utf-8")
    client_config.write_text(json.dumps({
        "school_name": "保留的学校",
        "codex_model": "student-choice",
        "backend_api_token": "even-older-client-token",
    }, ensure_ascii=False), encoding="utf-8")
    system_config.write_text(json.dumps({
        "backend_base_url": "https://official.example/api",
        "backend_api_token": "current-release-token",
        "update_manifest_url": "https://official.example/manifest.json",
        "school_name": "系统不应覆盖学校",
    }, ensure_ascii=False), encoding="utf-8")

    loaded = config_store.load_config(user_config, client_config, system_config)

    assert loaded.school_name == "保留的学校"
    assert loaded.assignment_name == "学生自定义作业"
    assert loaded.codex_model == "student-choice"
    assert loaded.backend_base_url == "https://official.example/api"
    assert loaded.backend_api_token == "current-release-token"
    assert loaded.update_manifest_url == "https://official.example/manifest.json"


def test_update_manifest_and_download_success_are_verified_in_isolation(
    isolated_runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    content = b"isolated installer bytes"
    manifest_payload = json.dumps(
        {
            "version": "0.1.6",
            "download_url": "PLACEHOLDER",
            "file_name": "StudyCheckSetup-v0.1.6.exe",
            "sha256": hashlib.sha256(content).hexdigest(),
            "changelog": "启动线路修复",
            "force_update": True,
        }
    ).encode("utf-8")
    server, thread, content_url = _serve_update_payload(content)
    try:
        manifest_payload = manifest_payload.replace(b"PLACEHOLDER", content_url.encode("utf-8"))
        _UpdateHandler.payload = manifest_payload
        manifest = update_check.fetch_update_manifest(content_url)
        # The endpoint returns the manifest first; serve the actual package
        # from the same local endpoint for the download worker below.
        assert manifest.remote_version == "0.1.6"
        assert manifest.sha256 == hashlib.sha256(content).hexdigest()
        assert manifest.force_update is True
        monkeypatch.setattr(update_check.urllib.request, "urlopen", lambda *_args, **_kwargs: _LocalResponse(content))
        target = isolated_runtime / "user_data" / "updates" / "StudyCheckSetup-v0.1.6.exe"
        target.parent.mkdir(parents=True, exist_ok=True)
        app = _UpdateApp()
        controller = UpdateController(app)  # type: ignore[arg-type]
        controller._download_worker(manifest, target)
        assert target.read_bytes() == content
        assert not target.with_suffix(target.suffix + ".part").exists()
        assert app.task_runner.calls and app.task_runner.calls[-1][0] == controller._finish_download
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


class _LocalResponse:
    def __init__(self, content: bytes, *, content_length: int | None = None) -> None:
        self.content = content
        self.headers = {"Content-Length": str(len(content) if content_length is None else content_length)}

    def __enter__(self) -> "_LocalResponse":
        return self

    def __exit__(self, *_args: Any) -> None:
        return

    def read(self, _size: int = -1) -> bytes:
        if self.content is None:
            return b""
        content, self.content = self.content, None  # type: ignore[assignment]
        return content


def test_update_checksum_failure_keeps_old_package_and_cleans_partial_file(
    isolated_runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = isolated_runtime / "user_data" / "updates" / "StudyCheckSetup-v0.1.6.exe"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"old verified package")
    manifest = update_check.UpdateManifest(
        remote_version="0.1.6",
        download_url="http://127.0.0.1/package",
        file_name=target.name,
        sha256="0" * 64,
        changelog="",
        force_update=False,
        newer=True,
    )
    monkeypatch.setattr(update_check.urllib.request, "urlopen", lambda *_args, **_kwargs: _LocalResponse(b"tampered package"))
    app = _UpdateApp()
    controller = UpdateController(app)  # type: ignore[arg-type]
    controller._download_worker(manifest, target)

    assert target.read_bytes() == b"old verified package"
    assert not target.with_suffix(target.suffix + ".part").exists()
    assert app.task_runner.calls and app.task_runner.calls[-1][0] == controller._finish_download_failed


def test_update_primary_failure_switches_to_fallback_source(
    isolated_runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    content = b"verified fallback installer"
    target = isolated_runtime / "user_data" / "updates" / "StudyCheckSetup-v0.5.0.exe"
    target.parent.mkdir(parents=True, exist_ok=True)
    manifest = update_check.UpdateManifest(
        remote_version="0.5.0",
        download_url="https://github.example/primary.exe",
        fallback_url="https://cloud.example/fallback.exe",
        file_name=target.name,
        sha256=hashlib.sha256(content).hexdigest(),
        changelog="",
        force_update=False,
        newer=True,
    )
    requested: list[str] = []

    def fake_urlopen(request, **_kwargs):
        requested.append(request.full_url)
        if "github.example" in request.full_url:
            raise TimeoutError("primary timeout")
        return _LocalResponse(content)

    monkeypatch.setattr(update_check.urllib.request, "urlopen", fake_urlopen)
    app = _UpdateApp()
    controller = UpdateController(app)  # type: ignore[arg-type]
    controller._download_worker(manifest, target)

    assert requested == [manifest.download_url, manifest.fallback_url]
    assert target.read_bytes() == content
    assert app.task_runner.calls[-1][0] == controller._finish_download


def test_update_resumes_existing_partial_download(
    isolated_runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    content = b"first-half-second-half"
    first_half = b"first-half-"
    target = isolated_runtime / "user_data" / "updates" / "StudyCheckSetup-v0.5.0.exe"
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(target.suffix + ".part")
    partial.write_bytes(first_half)
    manifest = update_check.UpdateManifest(
        remote_version="0.5.0",
        download_url="https://github.example/resume.exe",
        file_name=target.name,
        sha256=hashlib.sha256(content).hexdigest(),
        changelog="",
        force_update=False,
        newer=True,
    )

    class _PartialResponse(_LocalResponse):
        status = 206

    def fake_urlopen(request, **_kwargs):
        assert request.get_header("Range") == f"bytes={len(first_half)}-"
        return _PartialResponse(content[len(first_half):])

    monkeypatch.setattr(update_check.urllib.request, "urlopen", fake_urlopen)
    app = _UpdateApp()
    controller = UpdateController(app)  # type: ignore[arg-type]
    controller._download_worker(manifest, target)

    assert target.read_bytes() == content
    assert not partial.exists()
    assert app.task_runner.calls[-1][0] == controller._finish_download


def test_update_manifest_rejects_invalid_checksum_before_download(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = json.dumps(
        {
            "version": "0.1.8",
            "download_url": "https://example.invalid/StudyCheckSetup-v0.1.8.exe",
            "sha256": "not-a-sha256",
        }
    ).encode("utf-8")
    monkeypatch.setattr(update_check.urllib.request, "urlopen", lambda *_args, **_kwargs: _LocalResponse(payload))

    with pytest.raises(ValueError, match="invalid SHA-256"):
        update_check.fetch_update_manifest("https://example.invalid/update_manifest.json")


def test_update_oversize_package_is_rejected_and_partial_file_is_cleaned(
    isolated_runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = isolated_runtime / "user_data" / "updates" / "StudyCheckSetup-v0.1.8.exe"
    target.parent.mkdir(parents=True, exist_ok=True)
    manifest = update_check.UpdateManifest(
        remote_version="0.1.8",
        download_url="https://example.invalid/StudyCheckSetup-v0.1.8.exe",
        file_name=target.name,
        sha256=hashlib.sha256(b"small body").hexdigest(),
        changelog="",
        force_update=False,
        newer=True,
    )
    monkeypatch.setattr(
        update_check.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: _LocalResponse(b"small body", content_length=512 * 1024 * 1024 + 1),
    )
    app = _UpdateApp()
    controller = UpdateController(app)  # type: ignore[arg-type]

    controller._download_worker(manifest, target)

    assert not target.exists()
    assert not target.with_suffix(target.suffix + ".part").exists()
    assert app.task_runner.calls and app.task_runner.calls[-1][0] == controller._finish_download_failed
    assert "512 MiB" in str(app.task_runner.calls[-1][-1])


def test_github_release_primary_keeps_tencent_cloud_fallback_and_business_backend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = json.dumps(
        {
            "version": "0.5.0",
            "download_url": "https://github.com/minghaohong/StudyCheck/releases/download/v0.5.0/StudyCheckSetup-v0.5.0.exe",
            "fallback_url": "https://xn--0trse316ksta.top/updates/StudyCheckSetup-v0.5.0.exe",
            "file_name": "StudyCheckSetup-v0.5.0.exe",
            "sha256": "a" * 64,
            "file_size_bytes": 123456,
        }
    ).encode("utf-8")
    monkeypatch.setattr(update_check.urllib.request, "urlopen", lambda *_args, **_kwargs: _LocalResponse(payload))

    manifest = update_check.fetch_update_manifest(config_store.DEFAULT_UPDATE_MANIFEST_URL)

    assert manifest.download_urls() == (
        "https://github.com/minghaohong/StudyCheck/releases/download/v0.5.0/StudyCheckSetup-v0.5.0.exe",
        "https://xn--0trse316ksta.top/updates/StudyCheckSetup-v0.5.0.exe",
    )
    assert config_store.DEFAULT_BACKEND_BASE_URL == "https://xn--0trse316ksta.top/studycheck-api"
    assert config_store.DEFAULT_UPDATE_MANIFEST_URL == "https://xn--0trse316ksta.top/updates/update_manifest.json"
