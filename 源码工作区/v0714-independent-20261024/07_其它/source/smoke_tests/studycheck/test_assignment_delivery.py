from __future__ import annotations

import hashlib
from datetime import datetime, timezone

import pytest

from learning.assignment_delivery import (
    AssignmentDocumentError,
    assignment_display,
    save_assignment_markdown,
    sorted_assignments,
)


def _assignment(text: str = "# 作业\n内容\n", filename: str = "task.md", **extra):
    return {
        "title": "测试作业",
        "source_markdown": text,
        "source_filename": filename,
        "source_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        **extra,
    }


def test_hash_mismatch_is_rejected_without_file(tmp_path):
    payload = _assignment()
    payload["source_sha256"] = "0" * 64
    with pytest.raises(AssignmentDocumentError, match="完整性校验失败"):
        save_assignment_markdown(payload, tmp_path)
    assert not (tmp_path / "task.md").exists()


def test_same_name_different_content_never_overwrites(tmp_path):
    original = tmp_path / "task.md"
    original.write_text("# 学生已有内容\n", encoding="utf-8")
    with pytest.raises(AssignmentDocumentError, match="没有覆盖"):
        save_assignment_markdown(_assignment(), tmp_path)
    assert original.read_text(encoding="utf-8") == "# 学生已有内容\n"


@pytest.mark.parametrize("filename", ["../task.md", "folder/task.md", "task.exe", "bad?.md"])
def test_unsafe_filename_is_rejected(tmp_path, filename):
    with pytest.raises(AssignmentDocumentError, match="文件名不安全"):
        save_assignment_markdown(_assignment(filename=filename), tmp_path)


def test_existing_identical_file_is_reused(tmp_path):
    first = save_assignment_markdown(_assignment(), tmp_path)
    second = save_assignment_markdown(_assignment(), tmp_path)
    assert first["created"] is True
    assert second["created"] is False
    assert second["path"] == first["path"]


def test_priority_deadline_order_and_readable_states():
    now = datetime(2026, 10, 11, 10, tzinfo=timezone.utc)
    normal = {"title": "普通", "priority": 50, "deadline_at": "2026-10-11T12:00:00Z"}
    urgent = {"title": "紧急", "priority": 100, "priority_label": "紧急"}
    upcoming = {"title": "稍后", "priority": 10, "opens_at": "2026-10-11T11:00:00Z"}
    closed = {"title": "截止", "priority": 5, "deadline_at": "2026-10-11T09:00:00Z"}
    assert [item["title"] for item in sorted_assignments([closed, normal, urgent], now)] == ["紧急", "普通", "截止"]
    assert "尚未开放" in assignment_display(upcoming, now)["availability"]
    assert "已截止" in assignment_display(closed, now)["availability"]
    assert "截止" in assignment_display(normal, now)["availability"]
