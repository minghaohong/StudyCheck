from __future__ import annotations

import importlib.util
import ipaddress
import os
import socket
import sys
import tempfile
from pathlib import Path
from types import ModuleType
from typing import Iterator

import pytest


WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
SOURCE_ROOT = next(
    path for path in (WORKSPACE_ROOT / "debug", WORKSPACE_ROOT / "debug版本") if path.is_dir()
)
CLOUD_ROOT = WORKSPACE_ROOT / "cloud_services"
SYSTEM_TEMP = Path(tempfile.gettempdir()).resolve()

sys.dont_write_bytecode = True
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))


PROTECTED_PATHS = (
    SOURCE_ROOT / "user_data",
    CLOUD_ROOT / "data",
    WORKSPACE_ROOT / "release",
    WORKSPACE_ROOT / "release安装包",
    Path(r"D:\StudyCheck"),
    Path.home() / "Desktop" / "StudyCheck",
    Path.home() / "Desktop" / "软件开发",
)

SENSITIVE_ENV_NAMES = (
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "TOTAL_REVIEW_API_KEY",
    "TOTAL_REVIEW_BASE_URL",
    "TOTAL_REVIEW_API_TYPE",
    "WECOM_SEND_MODE",
    "WECOM_CORP_ID",
    "WECOM_AGENT_ID",
    "WECOM_AGENT_SECRET",
    "WECOM_TO_USER",
    "RECEIVER_BASE_URL",
    "RECEIVER_ADMIN_TOKEN",
)


def _fingerprint(path: Path) -> tuple[object, ...]:
    if not path.exists():
        return ("missing",)
    root_stat = path.stat()
    if path.is_file():
        return ("file", root_stat.st_size, root_stat.st_mtime_ns)
    entries: list[tuple[str, str, int, int]] = []
    for current_root, directory_names, file_names in os.walk(path, followlinks=False):
        current = Path(current_root)
        for name in sorted(directory_names):
            item = current / name
            try:
                stat = item.stat()
            except FileNotFoundError:
                # Runtime package managers may atomically replace temporary
                # directories while the protected-tree snapshot is walking.
                continue
            entries.append(("d", item.relative_to(path).as_posix(), 0, stat.st_mtime_ns))
        for name in sorted(file_names):
            item = current / name
            try:
                stat = item.stat()
            except FileNotFoundError:
                continue
            entries.append(("f", item.relative_to(path).as_posix(), stat.st_size, stat.st_mtime_ns))
    return ("directory", root_stat.st_mtime_ns, *entries)


def _is_loopback(host: object) -> bool:
    text = str(host).strip().strip("[]")
    if text.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(text).is_loopback
    except ValueError:
        return False


@pytest.fixture(scope="session", autouse=True)
def verify_protected_paths_unchanged() -> Iterator[None]:
    before = {path: _fingerprint(path) for path in PROTECTED_PATHS}
    yield
    after = {path: _fingerprint(path) for path in PROTECTED_PATHS}
    changed = [str(path) for path in PROTECTED_PATHS if before[path] != after[path]]
    assert not changed, "冒烟测试改动了受保护目录：" + "、".join(changed)


@pytest.fixture(autouse=True)
def isolated_process_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in SENSITIVE_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)

    original_connect = socket.socket.connect
    original_create_connection = socket.create_connection

    def guarded_connect(sock: socket.socket, address: object) -> object:
        host = address[0] if isinstance(address, tuple) and address else ""
        if not _is_loopback(host):
            raise RuntimeError(f"冒烟测试禁止访问外网：{host}")
        return original_connect(sock, address)  # type: ignore[arg-type]

    def guarded_create_connection(address: tuple[str, int], *args: object, **kwargs: object) -> socket.socket:
        if not _is_loopback(address[0]):
            raise RuntimeError(f"冒烟测试禁止访问外网：{address[0]}")
        return original_create_connection(address, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket, "create_connection", guarded_create_connection)
    if os.getenv("SMOKE_INJECT_VIDEO_PREFLIGHT_FAILURE") == "1":
        from workflows import download_video

        monkeypatch.setattr(
            download_video,
            "preflight",
            lambda *args, **kwargs: {"ok": False, "injected_failure": True},
        )
    yield


@pytest.fixture(autouse=True)
def isolated_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # Keep the fixture away from test-owned paths such as ``tmp_path/runtime``;
    # startup-storage tests deliberately assert that those paths do not exist.
    root = (tmp_path / "_studycheck_isolated_runtime").resolve()
    try:
        root.relative_to(SYSTEM_TEMP)
    except ValueError as exc:
        raise AssertionError(f"测试目录不在系统临时目录：{root}") from exc

    user_data = root / "user_data"
    config = user_data / "config"
    data = user_data / "data"
    downloads = user_data / "downloads"
    reports = user_data / "reports"
    logs = user_data / "logs"
    user_runtime = user_data / "runtime"
    task_configs = data / "learning_task_configs"
    for path in (config, data, downloads, reports, logs, user_runtime, task_configs):
        path.mkdir(parents=True, exist_ok=True)

    from learning import progress_store
    from services import codex_cli_runtime, codex_service, video_service
    from storage import path_context
    from workflows import course_view, import_md, runtime_context

    path_values = {
        "USER_DATA_DIR": user_data,
        "CONFIG_DIR": config,
        "DATA_DIR": data,
        "DOWNLOADS_DIR": downloads,
        "REPORTS_DIR": reports,
        "LOGS_DIR": logs,
        "USER_RUNTIME_DIR": user_runtime,
        "LEARNING_TASK_CONFIG_DIR": task_configs,
        "DB_PATH": data / "homework.db",
        "CONFIG_PATH": config / "settings.json",
        "CLIENT_CONFIG_PATH": config / "client_settings.json",
        "UI_STATE_PATH": config / "ui_state.json",
    }
    for name, value in path_values.items():
        monkeypatch.setattr(path_context, name, value)
        if hasattr(runtime_context, name):
            monkeypatch.setattr(runtime_context, name, value)

    progress_path = data / "learning_progress.json"
    monkeypatch.setattr(progress_store, "LEARNING_PROGRESS_PATH", progress_path)
    monkeypatch.setattr(progress_store, "LEARNING_TASK_CONFIG_DIR", task_configs)
    monkeypatch.setattr(import_md, "LEARNING_PROGRESS_PATH", progress_path)
    monkeypatch.setattr(import_md, "LEARNING_TASK_CONFIG_DIR", task_configs)
    monkeypatch.setattr(course_view, "LEARNING_PROGRESS_PATH", progress_path)
    monkeypatch.setattr(codex_service, "REPORTS_DIR", reports)
    monkeypatch.setattr(codex_cli_runtime, "CODEX_INVOCATION_LOG_PATH", logs / "codex_invocations.jsonl")
    monkeypatch.setattr(video_service, "DEFAULT_DOWNLOADS_DIR", downloads)
    monkeypatch.setattr(video_service, "CURRENT_DOWNLOADS_DIR", downloads)
    return root


def load_module(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载模块：{path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def receiver_module() -> ModuleType:
    return load_module("smoke_receiver_server", CLOUD_ROOT / "receiver" / "receiver_server.py")


@pytest.fixture(scope="session")
def reporter_module() -> ModuleType:
    return load_module("smoke_report_worker", CLOUD_ROOT / "reporter" / "report_worker.py")


@pytest.fixture
def review_payload() -> dict[str, object]:
    return {
        "upload_id": "smoke-upload-001",
        "source": "smoke-test",
        "schema_version": "1.0",
        "batch": {
            "batch_id": "smoke-batch-001",
            "class_name": "测试班",
            "school_name": "测试学校",
            "assignment_name": "隔离冒烟作业",
            "assignment_id": "smoke-assignment-001",
            "learning_day_key": "day01",
            "learning_day_label": "第1天",
            "learning_day_index": 1,
            "learning_total_days": 2,
            "is_final_learning_day": False,
            "checked_at": "2026-08-20T12:00:00+08:00",
            "task_start_date": "2026-08-20",
            "task_end_date": "2026-08-21",
        },
        "results": [
            {
                "student_id": "SMOKE-001",
                "student_name": "测试学生",
                "score": 88,
                "max_score": 100,
                "status": "passed",
                "summary": "冒烟测试通过。",
                "issues": [],
                "extra": {"synthetic": True},
            }
        ],
    }
