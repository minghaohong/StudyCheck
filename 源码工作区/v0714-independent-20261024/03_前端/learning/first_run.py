"""新版本首次启动的「自我适配」与一次性引导。

学生升级到一个新版本后，本机可能还躺着老结构的学习记录（`items` 是列表、
卡片没有 `id`、`day_key`、同一个作业散在多个 key 下）。这些数据不能靠
「打开页面时顺手改一改」来处理——页面是只读的，而且学生答到一半时改文件
风险最高。所以安排在**启动阶段做一次**：

1. 判断是不是这个版本第一次启动（``prepared_for`` 与当前版本比较）；
2. 是的话跑一次结构迁移（幂等、迁移前先备份、默认不合并同名课程）；
3. 统计这次识别到什么：多少门课、多少张卡、修了多少结构、有几组同名课程
   需要人工确认、有没有损坏过的答案文件；
4. 把摘要存下来，学生第一次打开页面时看到一次「升级已完成」的说明，
   点过之后不再打扰（``acknowledged``）。

失败不阻断启动：迁移出错只把错误写进摘要，学生学习记录保持原样，
旧版本仍然可以打开同一份数据。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from learning import legacy_migration

STATE_FILENAME = "first_run_state.json"
MAX_LISTED_GROUPS = 5


def _state_file(data_dir: Path) -> Path:
    return Path(data_dir) / STATE_FILENAME


def _read_state(data_dir: Path) -> dict[str, Any]:
    try:
        payload = json.loads(_state_file(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _write_state(data_dir: Path, payload: dict[str, Any]) -> None:
    path = _state_file(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def _progress_summary(progress_path: Path) -> dict[str, Any]:
    """只统计、不修改：课程数 / 卡片数 / 已完成 / 已保存作业。"""
    try:
        payload = json.loads(Path(progress_path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError):
        return {"courses": 0, "cards": 0, "completed": 0, "homework_saved": 0, "readable": False}
    courses = payload.get("courses") if isinstance(payload, dict) else None
    if not isinstance(courses, dict):
        return {"courses": 0, "cards": 0, "completed": 0, "homework_saved": 0, "readable": True}
    cards = completed = homework_saved = 0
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
            if str(item.get("homework_status") or "") in ("saved", "completed"):
                homework_saved += 1
    return {
        "courses": len(courses),
        "cards": cards,
        "completed": completed,
        "homework_saved": homework_saved,
        "readable": True,
    }


def _damaged_files(data_dir: Path) -> dict[str, int]:
    """数一下曾经写坏过、被自动保留现场的文件，提醒老师去看一眼。"""
    root = Path(data_dir)
    damaged = backup = 0
    try:
        for path in root.rglob("*.damaged"):
            if path.is_file():
                damaged += 1
        for path in root.rglob("student_work.json.bak"):
            if path.is_file():
                backup += 1
    except OSError:
        pass
    return {"damaged": damaged, "answer_backups": backup}


def _duplicate_hint(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """同名课程只提示，不合并：同名不等于同一份内容。"""
    hinted = []
    for group in groups[:MAX_LISTED_GROUPS]:
        counts = group.get("item_counts") or []
        hinted.append({
            "title_key": str(group.get("title_key") or ""),
            "copies": len(group.get("keys") or []),
            "card_counts": counts,
        })
    return hinted


def prepare(app_version: str, data_dir: Path, progress_path: Path) -> dict[str, Any]:
    """新版本首次启动时执行一次结构适配，返回给界面看的摘要。

    已经为这个版本准备过就直接返回上次的摘要（不重复迁移）。
    """
    version = str(app_version or "").strip()
    state = _read_state(data_dir)
    if version and str(state.get("prepared_for") or "") == version:
        return state

    before = _progress_summary(progress_path)
    report: dict[str, Any] = {}
    error = ""
    if Path(progress_path).is_file():
        try:
            report = legacy_migration.migrate_progress(Path(progress_path))
        except Exception as exc:  # noqa: BLE001 - 迁移失败不能让软件起不来
            error = f"{type(exc).__name__}: {exc}"
        else:
            # migrate_progress 对「文件读不出来/不是对象」是返回 ok=False 而不是抛异常：
            # 它刻意不覆盖坏文件（留着能人工抢救），但这里必须把原因报出来，
            # 否则学生会以为「升级成功」，实际记录一点没适配。
            if isinstance(report, dict) and report.get("ok") is False:
                reason = str(report.get("reason") or "")
                if reason and reason != "progress_missing":
                    detail = str(report.get("error") or reason)
                    error = f"{reason}: {detail}" if detail != reason else reason
    after = _progress_summary(progress_path)

    duplicates = report.get("duplicate_groups") if isinstance(report.get("duplicate_groups"), list) else []
    summary = {
        "prepared_for": version,
        "prepared_at": report.get("migrated_at") or "",
        "is_first_install": before["courses"] == 0 and after["courses"] == 0,
        "before": before,
        "after": after,
        "migrated": {
            "skipped": bool(report.get("skipped")),
            "items_fixed": int(report.get("items_fixed") or 0),
            "backup": str(report.get("backup") or ""),
            "duplicate_groups": len(duplicates),
        },
        "duplicates": _duplicate_hint(duplicates),
        "health": _damaged_files(data_dir),
        "error": error,
        "acknowledged": False,
    }
    _write_state(data_dir, summary)
    return summary


def notice(data_dir: Path, app_version: str) -> dict[str, Any] | None:
    """还没被学生确认过的升级摘要；没有就返回 None。

    版本不匹配时也返回：升级后第一次打开页面必须能看到说明，而不是
    因为「状态文件是上个版本写的」就静默跳过。
    """
    state = _read_state(data_dir)
    if not state:
        return None
    if state.get("acknowledged") is True:
        return None
    if str(state.get("prepared_for") or "") != str(app_version or "").strip():
        return None
    return state


def acknowledge(data_dir: Path, app_version: str) -> dict[str, Any]:
    """学生看过引导。只改 acknowledged，不动摘要内容（便于事后追溯）。"""
    state = _read_state(data_dir)
    if not state:
        return {"ok": False, "reason": "no_notice"}
    if str(state.get("prepared_for") or "") != str(app_version or "").strip():
        return {"ok": False, "reason": "version_mismatch"}
    state["acknowledged"] = True
    _write_state(data_dir, state)
    return {"ok": True}
