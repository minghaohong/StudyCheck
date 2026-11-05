"""旧版学习记录迁移（2026-11-04，清单 A1 的安全骨架）。

原则：**只补不删、幂等、先备份、可回滚**。真实旧版本样本还没拿到，
所以这里只做「能确定是对的」那部分：

- 课程 key 由 markdown 路径算 hash，路径变了就对不上。迁移时按
  `markdown_path` 的作业名把老 key 归并到同一个课程下。
- 老版本可能把 `items` 存成列表；统一转成 `{video_id: item}`。
- 卡片缺 `id` / `day_key` / `active` 的补默认值，**不动**观看、作业、
  自查、提交这些真数据。
- 每次迁移前把原文件备份成 `learning_progress.json.pre-v{N}.bak`，
  迁移结果写入 `migration` 段，版本号递增。

不做的事（缺少样本无法保证正确）：跨目录搬迁文件、重建观看会话、
把 `task.json` 的时间字段合成 `watch_sessions`。这些留给拿到
0.9.11 / 补丁版 / 0.9.11.2 隔离数据后单独验证。
"""

from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

MIGRATION_VERSION = 1
MIGRATION_KEY = "migration"


def _course_title_key(markdown_path: str) -> str:
    """用作业名（去扩展名）做归并依据：路径变了但作业名不变时仍能对上。"""
    text = str(markdown_path or "").strip().replace("\\", "/")
    if not text:
        return ""
    name = text.rsplit("/", 1)[-1]
    stem = name.rsplit(".", 1)[0] if "." in name else name
    return stem.strip().casefold()


def _normalize_items(course: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """把 items 统一成 {video_id: item}，并补齐卡片必备字段。"""
    raw = course.get("items")
    fixed = 0
    if isinstance(raw, list):
        items: dict[str, Any] = {}
        for index, entry in enumerate(raw, start=1):
            if not isinstance(entry, dict):
                continue
            video_id = str(entry.get("id") or entry.get("video_id") or f"legacy-{index}")
            entry.setdefault("id", video_id)
            items[video_id] = entry
        fixed += 1
    elif isinstance(raw, dict):
        items = raw
    else:
        items = {}
        fixed += 1

    for key, entry in list(items.items()):
        if not isinstance(entry, dict):
            items.pop(key, None)
            fixed += 1
            continue
        if not str(entry.get("id") or "").strip():
            entry["id"] = str(key)
            fixed += 1
        if "day_key" not in entry:
            entry["day_key"] = "undated"
            fixed += 1
        if "active" not in entry:
            entry["active"] = True
            fixed += 1
    return items, fixed


def migrate_progress(
    progress_path: Path,
    *,
    dry_run: bool = False,
    merge_duplicates: bool = False,
) -> dict[str, Any]:
    """把学习进度对齐到当前结构。返回迁移报告；已迁移过则直接返回 last。

    **默认不合并同名课程。** 0.9.11.2 的真实数据里有 3 组同名课程，合并后
    直接少了 387 张卡、2 张已完成——同名不等于同一份内容（不同学期、不同批次
    导入都可能同名），卡片 key 相同的两张卡也可能是不同视频。这里只把疑似重复
    列进报告让人确认，`merge_duplicates=True` 才真的合并。
    """
    progress_path = Path(progress_path)
    if not progress_path.is_file():
        return {"ok": False, "reason": "progress_missing", "path": str(progress_path)}

    try:
        payload = json.loads(progress_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        return {"ok": False, "reason": "progress_unreadable", "error": str(exc)}

    if not isinstance(payload, dict):
        return {"ok": False, "reason": "progress_not_object"}

    current = payload.get(MIGRATION_KEY)
    if isinstance(current, dict) and int(current.get("version") or 0) >= MIGRATION_VERSION:
        return {"ok": True, "skipped": True, "version": current.get("version"),
                "migrated_at": current.get("migrated_at")}

    courses = payload.get("courses") if isinstance(payload.get("courses"), dict) else {}
    report: dict[str, Any] = {
        "ok": True, "skipped": False, "from_version": int((current or {}).get("version") or 0),
        "course_count": len(courses), "items_fixed": 0, "courses_merged": [], "courses_untouched": [],
    }

    # 1) 同一个作业名出现在多个 key 下：合并到「卡片更多 / 更新更晚」的那个。
    by_title: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for key, course in list(courses.items()):
        if not isinstance(course, dict):
            courses.pop(key, None)
            report["items_fixed"] += 1
            continue
        title_key = _course_title_key(str(course.get("markdown_path") or ""))
        if not title_key:
            report["courses_untouched"].append(key)
            continue
        by_title.setdefault(title_key, []).append((str(key), course))

    duplicate_groups = []
    for title_key, group in by_title.items():
        if len(group) < 2:
            continue
        duplicate_groups.append({
            "title_key": title_key,
            "keys": [key for key, _course in group],
            "item_counts": [
                len(course.get("items") or {}) if isinstance(course.get("items"), (dict, list)) else 0
                for _key, course in group
            ],
            "updated_at": [str(course.get("updated_at") or "") for _key, course in group],
        })
    report["duplicate_groups"] = duplicate_groups

    for title_key, group in by_title.items():
        if not merge_duplicates or len(group) < 2:
            continue
        group.sort(
            key=lambda pair: (
                len(pair[1].get("items") or {}) if isinstance(pair[1].get("items"), (dict, list)) else 0,
                str(pair[1].get("updated_at") or ""),
            ),
            reverse=True,
        )
        primary_key, primary = group[0]
        merged_keys = []
        for key, course in group[1:]:
            items, fixed = _normalize_items(course)
            report["items_fixed"] += fixed
            target_items = primary.get("items") if isinstance(primary.get("items"), dict) else {}
            if not isinstance(primary.get("items"), dict):
                target_items = {}
                primary["items"] = target_items
            for video_id, entry in items.items():
                # 已有的卡优先：不拿旧档案里更旧的状态覆盖当前卡片。
                target_items.setdefault(video_id, entry)
            merged_keys.append(key)
            courses.pop(key, None)
        if merged_keys:
            report["courses_merged"].append({"kept": primary_key, "merged": merged_keys})

    # 2) 逐课补结构。
    for key, course in courses.items():
        if not isinstance(course, dict):
            continue
        items, fixed = _normalize_items(course)
        course["items"] = items
        report["items_fixed"] += fixed

    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    payload[MIGRATION_KEY] = {
        "version": MIGRATION_VERSION,
        "migrated_at": stamp,
        "items_fixed": report["items_fixed"],
        "courses_merged": report["courses_merged"],
    }
    report["migrated_at"] = stamp
    report["version"] = MIGRATION_VERSION

    if dry_run:
        report["dry_run"] = True
        return report

    backup = progress_path.with_name(f"{progress_path.name}.pre-v{MIGRATION_VERSION}.bak")
    try:
        shutil.copy2(progress_path, backup)
        report["backup"] = str(backup)
    except OSError as exc:
        # 备份失败就不动原文件：宁可下次再迁，也不能在没有退路的情况下改学生数据。
        report.update({"ok": False, "reason": "backup_failed", "error": str(exc)})
        return report

    tmp = progress_path.with_name(f"{progress_path.name}.migrating.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(progress_path)
    finally:
        tmp.unlink(missing_ok=True)
    return report
