# -*- coding: utf-8 -*-
"""新版本首次启动的自动适配与一次性引导。

要求（都是「不能让老学生记录出问题」）：

1. 旧结构（items 是列表、卡片没有 id/day_key）能被补齐，内容不改；
2. 同一个版本只适配一次，不重复迁移；
3. 同名课程只统计不合并（真实 0.9.11.2 数据里合并会丢 387 张卡）；
4. 迁移失败不阻断启动，原文件保持原样；
5. 引导只弹一次，确认后不再打扰。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from learning import first_run  # noqa: E402


def _write_progress(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _legacy_payload() -> dict:
    """模拟 0.9.11 之前的结构：items 是列表，卡片没有 id / day_key。"""
    return {
        "courses": {
            "key-a": {
                "markdown_path": "C:/tasks/电路基础.md",
                "items": [
                    {"video_number": 1, "title": "电流", "completed": True},
                    {"video_number": 2, "title": "电压", "homework_status": "saved"},
                ],
            }
        }
    }


def test_first_run_aligns_legacy_items_and_reports(tmp_path):
    data_dir = tmp_path / "data"
    progress = data_dir / "learning_progress.json"
    _write_progress(progress, _legacy_payload())

    summary = first_run.prepare("0.9.15", data_dir, progress)

    assert summary["prepared_for"] == "0.9.15"
    assert summary["before"]["cards"] == 2
    assert summary["after"]["cards"] == 2
    assert summary["after"]["completed"] == 1
    assert summary["migrated"]["items_fixed"] > 0
    assert summary["error"] == ""
    assert summary["acknowledged"] is False

    migrated = json.loads(progress.read_text(encoding="utf-8"))
    items = migrated["courses"]["key-a"]["items"]
    assert isinstance(items, dict), "items 必须被规范成字典，否则后续按 id 索引会崩"
    assert all("id" in card for card in items.values())
    assert all("day_key" in card for card in items.values())
    # 内容不能变
    assert [card["title"] for card in items.values()] == ["电流", "电压"]
    assert any(card["completed"] for card in items.values())


def test_same_version_does_not_migrate_twice(tmp_path):
    data_dir = tmp_path / "data"
    progress = data_dir / "learning_progress.json"
    _write_progress(progress, _legacy_payload())

    first = first_run.prepare("0.9.15", data_dir, progress)
    second = first_run.prepare("0.9.15", data_dir, progress)

    assert second["prepared_for"] == "0.9.15"
    assert second["prepared_at"] == first["prepared_at"], "同版本重复启动不应再迁移一次"


def test_new_version_migrates_again(tmp_path):
    data_dir = tmp_path / "data"
    progress = data_dir / "learning_progress.json"
    _write_progress(progress, _legacy_payload())
    first_run.prepare("0.9.15", data_dir, progress)

    second = first_run.prepare("0.9.16", data_dir, progress)

    assert second["prepared_for"] == "0.9.16"
    assert second["acknowledged"] is False, "新版本要重新提示一次"


def test_duplicate_courses_are_reported_but_not_merged(tmp_path):
    data_dir = tmp_path / "data"
    progress = data_dir / "learning_progress.json"
    _write_progress(progress, {
        "courses": {
            "old-key": {
                "markdown_path": "C:/a/电路基础.md",
                "items": {"video-0001": {"id": "video-0001", "completed": True}},
            },
            "new-key": {
                "markdown_path": "D:/b/电路基础.md",
                "items": {"video-0002": {"id": "video-0002"}},
            },
        }
    })

    summary = first_run.prepare("0.9.15", data_dir, progress)

    assert summary["migrated"]["duplicate_groups"] == 1
    assert summary["duplicates"][0]["card_counts"] == [1, 1]
    courses = json.loads(progress.read_text(encoding="utf-8"))["courses"]
    assert set(courses) == {"old-key", "new-key"}, "同名课程默认不能合并"
    assert courses["old-key"]["items"]["video-0001"]["completed"] is True


def test_broken_file_does_not_break_startup(tmp_path):
    data_dir = tmp_path / "data"
    progress = data_dir / "learning_progress.json"
    data_dir.mkdir(parents=True)
    progress.write_text("{ broken json", encoding="utf-8")

    summary = first_run.prepare("0.9.15", data_dir, progress)

    assert summary["error"], "损坏文件要把原因记下来"
    assert progress.read_text(encoding="utf-8") == "{ broken json", "损坏文件不能被覆盖"


def test_missing_progress_marks_first_install(tmp_path):
    data_dir = tmp_path / "data"
    summary = first_run.prepare("0.9.15", data_dir, data_dir / "learning_progress.json")

    assert summary["is_first_install"] is True
    assert summary["after"]["courses"] == 0
    assert summary["error"] == ""


def test_notice_is_shown_once_then_acknowledged(tmp_path):
    data_dir = tmp_path / "data"
    progress = data_dir / "learning_progress.json"
    _write_progress(progress, _legacy_payload())
    first_run.prepare("0.9.15", data_dir, progress)

    assert first_run.notice(data_dir, "0.9.15") is not None
    assert first_run.acknowledge(data_dir, "0.9.15")["ok"] is True
    assert first_run.notice(data_dir, "0.9.15") is None

    # 再次启动（同版本）不会再弹
    first_run.prepare("0.9.15", data_dir, progress)
    assert first_run.notice(data_dir, "0.9.15") is None


def test_notice_ignores_other_versions(tmp_path):
    data_dir = tmp_path / "data"
    progress = data_dir / "learning_progress.json"
    _write_progress(progress, _legacy_payload())
    first_run.prepare("0.9.15", data_dir, progress)

    assert first_run.notice(data_dir, "0.9.16") is None, "别的版本写的摘要不能拿来展示"


def test_health_counts_damaged_answer_files(tmp_path):
    data_dir = tmp_path / "data"
    progress = data_dir / "learning_progress.json"
    _write_progress(progress, _legacy_payload())
    broken = data_dir / "course" / "day01" / "homework" / "student_work.json.damaged"
    broken.parent.mkdir(parents=True)
    broken.write_text("{}", encoding="utf-8")
    backup = data_dir / "course" / "day01" / "homework" / "student_work.json.bak"
    backup.write_text("{}", encoding="utf-8")

    summary = first_run.prepare("0.9.15", data_dir, progress)

    assert summary["health"]["damaged"] == 1
    assert summary["health"]["answer_backups"] == 1


def test_acknowledge_without_prepare_is_safe(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    assert first_run.acknowledge(data_dir, "0.9.15")["ok"] is False


def _real_legacy_progress() -> Path | None:
    """本机真实 0.9.11.2 数据（如果这台机器上装过）。"""
    import os

    base = os.environ.get("LOCALAPPDATA", "").strip()
    if not base:
        return None
    candidate = Path(base) / "StudyCheck" / "user_data" / "data" / "learning_progress.json"
    return candidate if candidate.is_file() else None


@pytest.mark.skipif(_real_legacy_progress() is None, reason="本机没有 0.9.11.2 的真实数据")
def test_real_legacy_data_survives_first_run_without_loss(tmp_path):
    """拿真实 0.9.11.2 档案的副本跑一次首次适配：课程/卡片/已完成一个都不能少。

    这条是「不要把稳定运行的版本改炸」的直接证据：真实数据的结构差异最大，
    如果适配会丢卡，学生一升级就没了。
    """
    import shutil

    source = _real_legacy_progress()
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    progress = data_dir / "learning_progress.json"
    shutil.copy2(source, progress)

    def counts(path: Path) -> tuple[int, int, int]:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
        courses = payload.get("courses") or {}
        cards = 0
        completed = 0
        for course in courses.values():
            if not isinstance(course, dict):
                continue
            items = course.get("items")
            entries = items.values() if isinstance(items, dict) else (items if isinstance(items, list) else [])
            for item in entries:
                if not isinstance(item, dict):
                    continue
                cards += 1
                if item.get("completed") is True:
                    completed += 1
        return len(courses), cards, completed

    before = counts(progress)
    summary = first_run.prepare("0.9.15", data_dir, progress)
    after = counts(progress)

    assert after == before, f"首次适配后数据变了：{before} -> {after}"
    assert summary["error"] == "", summary["error"]
    assert summary["after"]["cards"] == before[1]
    # 同名课程只提示不合并
    assert summary["migrated"]["duplicate_groups"] >= 0
    dup_paths = list(data_dir.glob("*.pre-v1.bak"))
    assert dup_paths, "适配前必须留一份备份"
