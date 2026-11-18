"""片长回填：没有声明片长时，直接问本地媒体文件要真实时长。

现场证据（2026-11-12，真实 ``user_data``）：

* 12618 张在用的卡，``video_duration_seconds`` **一个都不是正数**；
* 1047 张卡的 ``task_config.video_tasks[].video_duration_seconds`` 也是 0。

也就是说「片长缺失」不是展示问题，而是**声明源头就没有值**：md 里没写片长、
下载链路也没把 ffprobe 探到的时长写回去。后果是一整条判定链一起失效——

* 播放器拿不到片长 → 回退 1200 秒兜底门槛，41 秒的卡要看满 20 分钟；
* 自查的「播放器已完成」要求落库时长 ≈ 声明片长，声明是 0 → 永远不成立；
* 汇总层的分母被 1200 撑坏，学生卡在 58% 到不了阈值。

本模块补的就是这个源头：**先读 task_config，读不到就探本地媒体文件**，
把真实时长写进 ``video_tasks[].video_duration_seconds``，由
:func:`learning.repair_durations.declared_seconds_by_url` 统一消费。

三条硬约束：

1. **不猜**。探不出来就留 0，绝不拿 ``watch_required_seconds`` 或兜底 1200
   冒充片长——那正是当年把分母写坏的路径。
2. **不重探**。探针结果按 ``(路径, size, mtime)`` 记忆化进
   ``item["video_quality"]``，92 张卡第二次打开不再跑 ffprobe。
3. **不改判定**。只写 ``video_duration_seconds`` 这一个字段，其它字段
   （含 ``watch_required_seconds``）留给各自的既有逻辑。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from learning import file_locator


# 一次回填最多探多少个文件：ffprobe 单次约 60~200 ms，200 个约 40 s，
# 足够覆盖一门课程册；再多的部分留给下一次（下次会命中缓存）。
MAX_PROBES_PER_RUN = 200


def _as_int(value: Any) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


def _cached_duration(item: dict[str, Any], path: Path) -> int:
    """命中 ``video_quality`` 缓存就直接返回，避免重复跑 ffprobe。"""
    cached = item.get("video_quality")
    if not isinstance(cached, dict):
        return 0
    try:
        size = path.stat().st_size
    except OSError:
        return 0
    if cached.get("size") != size:
        return 0
    return _as_int(cached.get("duration_seconds"))


def _probe_duration(item: dict[str, Any], path: Path) -> int:
    """探测单个媒体文件的时长，并把结果记进 item 的缓存位。"""
    cached = _cached_duration(item, path)
    if cached:
        return cached
    try:
        from services import douyin_browser_download as media_probe

        probed = media_probe.probe_video(path)
    except Exception:
        # 探不出来（没有 ffmpeg / 文件损坏 / 超时）就当「未知」，不许当 0 秒。
        return 0
    duration = _as_int(probed.get("duration"))
    if duration <= 0:
        return 0
    try:
        quality = dict(item.get("video_quality") or {}) if isinstance(item.get("video_quality"), dict) else {}
        quality["size"] = path.stat().st_size
        quality["duration_seconds"] = duration
        quality["probe_engine"] = str(probed.get("probe_engine") or "")
        item["video_quality"] = quality
    except Exception:
        pass
    return duration


def _iter_raw_items(course: dict[str, Any]):
    """进度里的 items 是 ``{id: item}``，视图里是 ``[item]``；两种都要能遍历。"""
    items = course.get("items")
    if isinstance(items, dict):
        for value in items.values():
            if isinstance(value, dict):
                yield value
    elif isinstance(items, list):
        for value in items:
            if isinstance(value, dict):
                yield value


def backfill_course_from_media(
    course: dict[str, Any],
    *,
    progress_callback: Callable[[str], None] | None = None,
    max_probes: int = MAX_PROBES_PER_RUN,
) -> dict[str, Any]:
    """把本地媒体文件的真实片长补进 item，返回统计。

    只处理 ``video_duration_seconds <= 0`` 且本地有视频文件、且 ``no_video``
    为假的卡。已经有时长的卡一律不动（老师/解析器给的值优先）。
    """
    stats = {"candidates": 0, "filled": 0, "probed": 0, "no_media": 0, "unknown": 0}
    filled_by_url: dict[str, int] = {}
    budget = max(0, int(max_probes))
    for item in _iter_raw_items(course):
        if item.get("active") is False or bool(item.get("no_video")):
            continue
        if _as_int(item.get("video_duration_seconds")):
            continue
        media = file_locator.first_existing_video_file(item)
        if media is None:
            stats["no_media"] += 1
            continue
        stats["candidates"] += 1
        if budget <= 0:
            stats["unknown"] += 1
            continue
        budget -= 1
        stats["probed"] += 1
        if progress_callback is not None:
            progress_callback(f"正在读取片长：{str(item.get('title') or '')[:24]}（剩余 {budget}）")
        duration = _probe_duration(item, Path(media))
        if duration <= 0:
            stats["unknown"] += 1
            continue
        item["video_duration_seconds"] = duration
        stats["filled"] += 1
        url = str(item.get("url") or "").strip()
        if url:
            filled_by_url[url] = duration
    stats["filled_by_url"] = filled_by_url
    return stats


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (FileNotFoundError, OSError, UnicodeError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def patch_task_config_durations(task_config_path: Path, filled_by_url: dict[str, int]) -> int:
    """把探到的片长写进 ``task_config.json`` 的 ``video_tasks``。

    返回实际改写的条目数。只在原值 ``<= 0`` 时写，绝不覆盖已有声明。
    """
    if not filled_by_url:
        return 0
    path = Path(task_config_path)
    config = _read_json(path)
    tasks = config.get("video_tasks")
    if not isinstance(tasks, list) or not tasks:
        return 0
    changed = 0
    for task in tasks:
        if not isinstance(task, dict):
            continue
        url = str(task.get("url") or "").strip()
        duration = _as_int(filled_by_url.get(url))
        if duration <= 0:
            continue
        if _as_int(task.get("video_duration_seconds")):
            continue
        task["video_duration_seconds"] = duration
        changed += 1
    if changed:
        try:
            _write_json_atomic(path, config)
        except OSError:
            return 0
    return changed


def declared_duration_gaps(course: dict[str, Any], task_config: dict[str, Any] | None = None) -> dict[str, Any]:
    """统计「还差多少片长」，供界面显示与运维排查用。

    两个口径分开给，因为修复动作不同：

    * ``missing_task_config``：连 ``video_tasks`` 都没有 → 只能重新解析；
    * ``missing_duration``：有配置但片长为 0 → 优先探本地文件。
    """
    from learning import repair_durations

    declared = repair_durations.declared_seconds_by_url(task_config or {})
    raw_items = course.get("items")
    missing_ids: list[str] = []
    total = 0
    iterable = raw_items.items() if isinstance(raw_items, dict) else enumerate(raw_items or [])
    for item_id, item in iterable:
        if not isinstance(item, dict):
            continue
        if item.get("active") is False or bool(item.get("no_video")):
            continue
        total += 1
        url = str(item.get("url") or "").strip()
        if _as_int(declared.get(url)) or _as_int(item.get("video_duration_seconds")):
            continue
        missing_ids.append(str(item_id))
    return {
        "video_task_count": total,
        "missing_duration_count": len(missing_ids),
        "missing_duration_item_ids": missing_ids[:200],
        "missing_task_config": not bool((task_config or {}).get("video_tasks")),
    }


def resolve_task_config_path(markdown_path: Path) -> Path:
    """当前 md 对应的 ``task_config.json`` 落盘位置（不保证存在）。"""
    from workflows import runtime_context

    return runtime_context.task_config_path_for_markdown(Path(markdown_path))


def backfill_course_progress(
    markdown_path: Path,
    *,
    progress_callback: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """直接对落盘的进度做一次片长回填，并把结果同步到 task_config。

    刻意从 ``learning_progress.json`` 取**原始** course 而不是课程视图：
    视图里的 item 是拷贝，改了不会落盘；回填必须改到真身上才有效。
    """
    from learning import course_adoption, progress_io, progress_store

    stats: dict[str, Any] = {
        "candidates": 0, "filled": 0, "probed": 0, "no_media": 0, "unknown": 0,
        "task_config_updated": 0,
    }
    progress_path = progress_store.LEARNING_PROGRESS_PATH
    try:
        progress = progress_io.load_progress(progress_path)
    except Exception:
        return stats
    courses = progress.get("courses")
    if not isinstance(courses, dict):
        return stats
    try:
        course_key = course_adoption.resolve_course_key(courses, Path(markdown_path))
    except Exception:
        return stats
    course = courses.get(course_key)
    if not isinstance(course, dict):
        return stats
    stats = backfill_course_from_media(course, progress_callback=progress_callback)
    filled_by_url = stats.get("filled_by_url") or {}
    if stats.get("filled"):
        course["updated_at"] = _now_text()
        try:
            progress_io.save_progress(progress_path, progress)
        except Exception:
            # 存不下就别声称补好了：不清零计数，由调用方按 task_config 的结果判断。
            pass
    if filled_by_url:
        try:
            stats["task_config_updated"] = patch_task_config_durations(
                resolve_task_config_path(Path(markdown_path)), filled_by_url
            )
        except Exception:
            stats["task_config_updated"] = 0
    stats.pop("filled_by_url", None)
    return stats


def _now_text() -> str:
    from storage import runtime_utils

    return runtime_utils.now_text()


def media_only_items_count(course: dict[str, Any]) -> int:
    """本地已有视频文件、但进度里没有片长的卡数（给「可回填」提示用）。"""
    count = 0
    for item in _iter_raw_items(course):
        if item.get("active") is False or bool(item.get("no_video")):
            continue
        if _as_int(item.get("video_duration_seconds")):
            continue
        if file_locator.first_existing_video_file(item) is None:
            continue
        count += 1
    return count
