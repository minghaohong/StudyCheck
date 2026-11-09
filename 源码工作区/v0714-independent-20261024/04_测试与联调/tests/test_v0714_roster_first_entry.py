"""Pre-created roster students may enter without exposing cloud history."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from storage import path_context  # noqa: E402
from web_desktop import actions  # noqa: E402
from workflows import cloud_profile  # noqa: E402


def test_precreated_profile_allows_local_entry_without_cloud_history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(path_context, "UI_STATE_PATH", tmp_path / "ui_state.json")
    monkeypatch.setattr(actions, "_load_ui_state", lambda: {})

    def existing_profile(_name: str, _school: str, _code: str):
        raise cloud_profile.CloudProfileError("RECOVERY_CODE_REQUIRED", "已有云端档案")

    monkeypatch.setattr(cloud_profile, "bind_and_sync", existing_profile)
    result = actions.save_profile("张智文", "广州工商学院")
    assert result["cloud_recovery_required"] is True
    assert result["recovery_code"] == ""
    assert result["restored_course_count"] == 0
    assert '"student_name": "张智文"' in path_context.UI_STATE_PATH.read_text(encoding="utf-8")


def test_wrong_supplied_recovery_code_still_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(path_context, "UI_STATE_PATH", tmp_path / "ui_state.json")
    monkeypatch.setattr(actions, "_load_ui_state", lambda: {})
    monkeypatch.setattr(
        cloud_profile, "bind_and_sync",
        lambda *_: (_ for _ in ()).throw(cloud_profile.CloudProfileError("RECOVERY_CODE_INVALID", "恢复码不正确")),
    )
    with pytest.raises(cloud_profile.CloudProfileError):
        actions.save_profile("张智文", "广州工商学院", "WRONG")
    assert not path_context.UI_STATE_PATH.exists()
