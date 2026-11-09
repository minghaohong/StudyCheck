"""云端档案的输入边界与错误码（2026-11-04，测试小组 T2）。

档案接口是学生端唯一会「写别人看不见的数据」的入口，边界必须明确：
超限、类型错、身份缺失、恢复码错、档案不存在（不能静默新建）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

RECEIVER = Path(__file__).resolve().parents[2] / "02_后端" / "receiver"
if str(RECEIVER) not in sys.path:
    sys.path.insert(0, str(RECEIVER))

import student_profile_store as store  # noqa: E402


@pytest.fixture()
def database(tmp_path):
    path = tmp_path / "review.sqlite"
    store.init_profile_tables(path)
    store.bind_profile(path, "测试学生", "测试学校")
    return path


def test_snapshot_over_limit_is_rejected_with_readable_error(database, monkeypatch) -> None:
    monkeypatch.setattr(store, "MAX_SNAPSHOT_BYTES", 1024)
    big = {"progress": {"courses": {"c": {"items": {"k": {"t": "x" * 2000}}}}}}

    with pytest.raises(store.ProfileSyncError) as excinfo:
        store.save_snapshot(database, "测试学生", "测试学校", "12345678", big)

    assert excinfo.value.code == "SNAPSHOT_TOO_LARGE"
    assert "MB" in str(excinfo.value) or "KB" in str(excinfo.value)


def test_snapshot_under_limit_is_accepted(database, monkeypatch) -> None:
    monkeypatch.setattr(store, "MAX_SNAPSHOT_BYTES", 4096)
    small = {"progress": {"courses": {"c": {"items": {"k": {"t": "x"}}}}}}

    result = store.save_snapshot(database, "测试学生", "测试学校", "12345678", small)

    assert result["snapshot"]["progress"]["courses"]["c"]["items"]["k"]["t"] == "x"


def test_non_object_snapshot_is_rejected(database) -> None:
    for bad in ([], "text", 42, None):
        with pytest.raises(store.ProfileSyncError) as excinfo:
            store.save_snapshot(database, "测试学生", "测试学校", "12345678", bad)
        assert excinfo.value.code == "INVALID_SNAPSHOT"


def test_identity_requires_both_fields(database) -> None:
    for name, school in (("", "测试学校"), ("测试学生", ""), ("  ", "  ")):
        with pytest.raises(store.ProfileSyncError) as excinfo:
            store.bind_profile(database, name, school)
        assert excinfo.value.code == "IDENTITY_REQUIRED"


def test_wrong_recovery_code_is_rejected(database) -> None:
    with pytest.raises(store.ProfileSyncError) as excinfo:
        store.bind_profile(database, "测试学生", "测试学校", "00000000")
    assert excinfo.value.code == "RECOVERY_CODE_INVALID"


def test_existing_profile_requires_recovery_code(database) -> None:
    with pytest.raises(store.ProfileSyncError) as excinfo:
        store.bind_profile(database, "测试学生", "测试学校", "")
    assert excinfo.value.code == "RECOVERY_CODE_REQUIRED"


def test_unknown_identity_with_code_never_creates_a_new_profile(database) -> None:
    """带恢复码查不到档案时不能静默新建：否则一个人会被拆成两份云端身份。"""
    with pytest.raises(store.ProfileSyncError) as excinfo:
        store.bind_profile(database, "另一个人", "测试学校", "12345678")
    assert excinfo.value.code == "IDENTITY_NOT_FOUND"

    created = store.bind_profile(database, "另一个人", "测试学校")
    assert created["created"] is True, "不带恢复码时才是首次建档"


def test_answer_windows_reject_invalid_shapes(database) -> None:
    for bad in ("text", 42, [{"markdown_sha256": "short"}]):
        if isinstance(bad, list):
            # 结构不完整的窗口会被过滤掉，但调用本身不应崩溃
            result = store.save_answer_windows(database, "测试学生", "测试学校", "12345678", bad)
            assert result["snapshot"]["answer_windows"] == []
        else:
            with pytest.raises(store.ProfileSyncError) as excinfo:
                store.save_answer_windows(database, "测试学生", "测试学校", "12345678", bad)
            assert excinfo.value.code == "INVALID_WINDOWS"


def test_answer_windows_have_an_upper_bound(database) -> None:
    windows = [
        {"markdown_sha256": "a" * 64, "video_id": f"v{i}", "started_at": 1.0 + i, "expires_at": 2.0 + i}
        for i in range(501)
    ]
    with pytest.raises(store.ProfileSyncError) as excinfo:
        store.save_answer_windows(database, "测试学生", "测试学校", "12345678", windows)
    assert excinfo.value.code == "INVALID_WINDOWS"
