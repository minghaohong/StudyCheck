"""旧版学习记录迁移（2026-11-04，清单 A1 骨架）。

只验证「确定安全」的部分：结构归一、同作业名归并、幂等、先备份、干跑不落地。
真数据搬迁（跨目录、重建观看会话）没有样本，明确不在本轮范围。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from learning import legacy_migration  # noqa: E402


def _write(tmp_path: Path, payload: dict) -> Path:
    path = tmp_path / "learning_progress.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_list_items_are_converted_and_fields_filled(tmp_path) -> None:
    path = _write(tmp_path, {
        "courses": {
            "old-key": {
                "markdown_path": "C:/courses/电路基础.md",
                "items": [
                    {"id": "video-0001", "completed": True,
                     "watch_sessions": {"s1": {"watched_seconds": 600, "duration_seconds": 600}}},
                    {"video_id": "video-0002", "homework_status": "saved"},
                ],
            }
        }
    })

    report = legacy_migration.migrate_progress(path)

    assert report["ok"] is True and report["skipped"] is False
    course = _read(path)["courses"]["old-key"]
    items = course["items"]
    assert isinstance(items, dict)
    assert set(items) == {"video-0001", "video-0002"}
    # 真数据必须原样保留
    assert items["video-0001"]["completed"] is True
    assert items["video-0001"]["watch_sessions"]["s1"]["watched_seconds"] == 600
    assert items["video-0002"]["homework_status"] == "saved"
    # 结构字段补齐
    assert items["video-0002"]["id"] == "video-0002"
    assert items["video-0001"]["day_key"] == "undated"
    assert items["video-0001"]["active"] is True


def test_duplicate_courses_are_reported_but_not_merged_by_default(tmp_path) -> None:
    """同名课程默认不合并：0.9.11.2 真实数据里合并会丢 387 张卡、2 张已完成。"""
    path = _write(tmp_path, {
        "courses": {
            "old-path-key": {
                "markdown_path": "C:/old/电路基础.md",
                "items": {
                    "video-0001": {"id": "video-0001", "completed": True},
                    "video-0002": {"id": "video-0002", "completed": True},
                },
            },
            "new-path-key": {
                "markdown_path": "D:/new/电路基础.md",
                "updated_at": "2026-11-04 12:00:00",
                "items": {"video-0003": {"id": "video-0003"}},
            },
        }
    })

    report = legacy_migration.migrate_progress(path)

    courses = _read(path)["courses"]
    assert set(courses) == {"old-path-key", "new-path-key"}, "默认不能动课程的键"
    assert courses["old-path-key"]["items"]["video-0001"]["completed"] is True
    groups = report["duplicate_groups"]
    assert len(groups) == 1 and groups[0]["item_counts"] == [2, 1]


def test_merge_is_available_when_explicitly_requested(tmp_path) -> None:
    path = _write(tmp_path, {
        "courses": {
            "old-path-key": {
                "markdown_path": "C:/old/电路基础.md",
                "items": {
                    "video-0001": {"id": "video-0001", "completed": False, "homework_status": "not_started"},
                    "video-0002": {"id": "video-0002", "completed": True},
                },
            },
            "new-path-key": {
                "markdown_path": "D:/new/电路基础.md",
                "updated_at": "2026-11-04 12:00:00",
                "items": {
                    "video-0001": {"id": "video-0001", "completed": True, "homework_status": "saved"},
                    "video-0003": {"id": "video-0003", "completed": True},
                },
            },
        }
    })

    report = legacy_migration.migrate_progress(path, merge_duplicates=True)

    courses = _read(path)["courses"]
    assert set(courses) == {"new-path-key"}, "显式要求合并时才归并"
    items = courses["new-path-key"]["items"]
    assert set(items) == {"video-0001", "video-0002", "video-0003"}
    # 旧档案不能覆盖新档案已有的卡
    assert items["video-0001"]["completed"] is True
    assert items["video-0001"]["homework_status"] == "saved"
    assert report["courses_merged"][0]["kept"] == "new-path-key"


def test_second_run_is_idempotent(tmp_path) -> None:
    path = _write(tmp_path, {"courses": {"k": {"markdown_path": "C:/x/课程.md", "items": []}}})
    first = legacy_migration.migrate_progress(path)
    second = legacy_migration.migrate_progress(path)

    assert first["ok"] is True and first["skipped"] is False
    assert second["ok"] is True and second["skipped"] is True
    assert second["version"] == legacy_migration.MIGRATION_VERSION


def test_dry_run_does_not_touch_the_file(tmp_path) -> None:
    payload = {"courses": {"k": {"markdown_path": "C:/x/课程.md", "items": [
        {"id": "v1"}
    ]}}}
    path = _write(tmp_path, payload)
    before = path.read_text(encoding="utf-8")

    report = legacy_migration.migrate_progress(path, dry_run=True)

    assert report["dry_run"] is True
    assert report["items_fixed"] >= 1
    assert path.read_text(encoding="utf-8") == before, "干跑不能写文件"


def test_backup_is_written_before_migration(tmp_path) -> None:
    payload = {"courses": {"k": {"markdown_path": "C:/x/课程.md", "items": [
        {"id": "v1", "completed": True}
    ]}}}
    path = _write(tmp_path, payload)

    report = legacy_migration.migrate_progress(path)

    backup = Path(report["backup"])
    assert backup.is_file()
    assert json.loads(backup.read_text(encoding="utf-8")) == payload
    # 备份里没有 migration 段，说明是迁移前的原样
    assert "migration" not in json.loads(backup.read_text(encoding="utf-8"))


def test_missing_file_is_reported_not_raised(tmp_path) -> None:
    report = legacy_migration.migrate_progress(tmp_path / "nope.json")
    assert report["ok"] is False and report["reason"] == "progress_missing"
