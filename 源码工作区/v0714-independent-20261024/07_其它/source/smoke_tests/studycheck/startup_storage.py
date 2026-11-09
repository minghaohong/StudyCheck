from __future__ import annotations

import json
from pathlib import Path

import pytest

from storage.startup_storage_check import StartupStorageCheckError, ensure_startup_storage_ready


def _write_state(path: Path, passed: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"storage_check_passed": passed}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _assert_no_check_files(user_data_dir: Path) -> None:
    if not user_data_dir.exists() or not user_data_dir.is_dir():
        return
    assert not list(user_data_dir.glob(".studycheck-storage-check-*.tmp"))


def test_first_start_checks_storage_and_marks_passed(tmp_path: Path) -> None:
    user_data_dir = tmp_path / "runtime" / "user_data"
    state_path = tmp_path / "runtime" / "system" / "startup_state.json"
    _write_state(state_path, False)

    checked = ensure_startup_storage_ready(user_data_dir, state_path)

    assert checked is True
    assert json.loads(state_path.read_text(encoding="utf-8")) == {"storage_check_passed": True}
    _assert_no_check_files(user_data_dir)


def test_passed_state_skips_later_checks(tmp_path: Path) -> None:
    user_data_dir = tmp_path / "runtime" / "user_data"
    state_path = tmp_path / "runtime" / "system" / "startup_state.json"
    _write_state(state_path, True)

    checked = ensure_startup_storage_ready(user_data_dir, state_path)

    assert checked is False
    assert not user_data_dir.exists()


def test_update_reset_to_false_runs_check_again(tmp_path: Path) -> None:
    user_data_dir = tmp_path / "runtime" / "user_data"
    state_path = tmp_path / "runtime" / "system" / "startup_state.json"
    _write_state(state_path, True)
    assert ensure_startup_storage_ready(user_data_dir, state_path) is False

    _write_state(state_path, False)
    assert ensure_startup_storage_ready(user_data_dir, state_path) is True

    assert json.loads(state_path.read_text(encoding="utf-8")) == {"storage_check_passed": True}
    _assert_no_check_files(user_data_dir)


def test_failed_check_does_not_mark_passed_or_leave_temp_data(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "runtime"
    user_data_dir = runtime_dir / "user_data"
    user_data_dir.parent.mkdir(parents=True, exist_ok=True)
    user_data_dir.write_text("not-a-directory", encoding="utf-8")
    state_path = runtime_dir / "system" / "startup_state.json"
    _write_state(state_path, False)

    with pytest.raises(StartupStorageCheckError, match="无法在数据目录创建测试文件"):
        ensure_startup_storage_ready(user_data_dir, state_path)

    assert json.loads(state_path.read_text(encoding="utf-8")) == {"storage_check_passed": False}
    assert user_data_dir.read_text(encoding="utf-8") == "not-a-directory"


def test_invalid_state_is_treated_as_not_checked(tmp_path: Path) -> None:
    user_data_dir = tmp_path / "runtime" / "user_data"
    state_path = tmp_path / "runtime" / "system" / "startup_state.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text("{broken", encoding="utf-8")

    assert ensure_startup_storage_ready(user_data_dir, state_path) is True
    assert json.loads(state_path.read_text(encoding="utf-8")) == {"storage_check_passed": True}
    _assert_no_check_files(user_data_dir)


def test_desktop_startup_stops_before_single_instance_lock_when_check_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import desktop_app

    events: list[str] = []

    class DummyRoot:
        def withdraw(self) -> None:
            events.append("withdraw")

        def destroy(self) -> None:
            events.append("destroy")

    def fail_check() -> bool:
        events.append("check")
        raise StartupStorageCheckError("isolated failure")

    monkeypatch.setattr(desktop_app.startup_storage_check, "ensure_startup_storage_ready", fail_check)
    monkeypatch.setattr(desktop_app.tk, "Tk", DummyRoot)
    monkeypatch.setattr(
        desktop_app.messagebox,
        "showerror",
        lambda title, message, parent=None: events.append(f"error:{title}:{message}"),
    )
    monkeypatch.setattr(desktop_app, "acquire_single_instance_lock", lambda: events.append("lock") or True)

    desktop_app.main()

    assert events == [
        "check",
        "withdraw",
        "error:软件无法保存数据:isolated failure",
        "destroy",
    ]
