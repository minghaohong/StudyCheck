from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from learning import progress_store, video_items
from storage import path_context
from storage import runtime_utils


VIDEO_EXTENSIONS = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".flv", ".ts"}


def first_existing_learning_file(item: dict[str, Any]) -> Path | None:
    for key in ("files", "asset_files"):
        for raw_path in item.get(key, []):
            path = path_context.normalize_runtime_path(str(raw_path))
            if path.exists() and path.is_file():
                return path
    return None


def first_existing_video_file(item: dict[str, Any]) -> Path | None:
    """Resolve a playable file and recover from stale/missing cached file lists."""
    for raw_path in item.get("files", []):
        path = path_context.normalize_runtime_path(str(raw_path))
        if path.is_file() and path.suffix.lower() in VIDEO_EXTENSIONS:
            return path
    task_dir_text = str(item.get("task_dir") or "").strip()
    if not task_dir_text:
        return None
    task_dir = path_context.normalize_runtime_path(task_dir_text)
    if not task_dir.is_dir():
        return None
    candidates = sorted(
        (path for path in task_dir.rglob("*") if path.is_file() and path.suffix.lower() in VIDEO_EXTENSIONS),
        key=lambda path: (path.stat().st_mtime, path.stat().st_size),
        reverse=True,
    )
    return candidates[0] if candidates else None


def _newest_nonempty_video(directory: Path) -> Path | None:
    """目录里最新、最大的非空视频；没有返回 None。"""
    try:
        if not directory.is_dir():
            return None
        candidates = sorted(
            (path for path in directory.rglob("*") if path.is_file() and path.suffix.lower() in VIDEO_EXTENSIONS),
            key=lambda path: (path.stat().st_mtime, path.stat().st_size),
            reverse=True,
        )
    except (OSError, RuntimeError):
        return None
    for path in candidates:
        try:
            if path.stat().st_size > 0:
                return path
        except OSError:
            continue
    return None


def _sibling_task_dir_matches(item: dict[str, Any], candidate: Path) -> bool:
    """同名任务目录的 task.json 身份校验：有就核对，没有不拦。

    task.json 里有 url/video_id 且卡上也有时必须一致，否则这个目录属于
    别的任务，不能把它的视频算到这张卡头上。
    """
    task_json = candidate / "task.json"
    try:
        if not task_json.is_file():
            return True
        payload = json.loads(task_json.read_text(encoding="utf-8-sig", errors="replace"))
    except (OSError, ValueError):
        return True
    if not isinstance(payload, dict):
        return True
    for key in ("video_id", "url"):
        want = str(item.get(key) or "").strip()
        got = str(payload.get(key) or "").strip()
        if want and got and want != got:
            return False
    return True


def _unique_sibling_video(day_dir: Path, number: int, item: dict[str, Any], exclude: Path | None) -> Path | None:
    """标题改过导致规范目录名对不上的兜底：同天目录下找 VideoNNN_* 同名目录。

    只认编号相同、含非空视频、且 task.json 身份不冲突的目录；恰好一个才
    返回，多个时不猜（宁可显示待下载，也别把别的任务视频算进来）。
    """
    try:
        if not day_dir.is_dir():
            return None
        siblings = [
            path for path in day_dir.iterdir()
            if path.is_dir() and re.fullmatch(rf"Video{number:03d}(?:_.*)?", path.name)
        ]
    except (OSError, RuntimeError):
        return None
    if exclude is not None:
        try:
            siblings = [path for path in siblings if path.resolve() != exclude.resolve()]
        except (OSError, RuntimeError):
            pass
    found: list[Path] = []
    for sibling in sorted(siblings, key=lambda path: path.name):
        if not _sibling_task_dir_matches(item, sibling):
            continue
        video = _newest_nonempty_video(sibling)
        if video is not None:
            found.append(video)
    return found[0] if len(found) == 1 else None


def first_existing_video_file_in_rebuilt_dir(item: dict[str, Any], download_dir: Path) -> Path | None:
    """在按当前下载根重建的规范任务目录里找视频。

    只补 ``first_existing_video_file`` 够不着的那一种：卡上记的 ``task_dir``
    是旧机器 / 旧数据目录的绝对路径（或干脆为空），文件却被外部工具按规范
    布局补进了 ``<download_dir>/DayNN/VideoNNN_标题/video.mp4``。目录名算法
    与 ``services.video_service.learning_task_dir`` 的回退分支完全一致
    （``day_dir_name`` + ``video_dir_name``），只是这里不依赖 video_service，
    避免循环引用。

    与体检 ``self_repair._unregistered_media`` 的候选目录是同一口径，区别有二：
    只读不登记（不写进度），且 0 字节空壳不算已下载（空壳在规范目录里也只会
    被重下覆盖，不该先骗界面说「已下载」）。任何磁盘异常都返回 None，
    不把单卡的扫描失败扩散成整页打不开。
    """
    try:
        root = Path(download_dir)
    except (TypeError, ValueError):
        return None
    try:
        if not root.is_dir():
            return None
    except OSError:
        return None
    try:
        day_key = video_items.day_key(item.get("day_key"), safe_filename=runtime_utils.safe_filename)
        title = str(item.get("title") or "").strip()
        number = int(item.get("video_number") or item.get("index") or 1)
        rebuilt = (
            root
            / video_items.day_dir_name(day_key, safe_filename=runtime_utils.safe_filename)
            / video_items.video_dir_name(number, title or f"Video {number}", safe_filename=runtime_utils.safe_filename)
        )
    except (TypeError, ValueError, OSError):
        return None
    # 与已登记的 task_dir 是同一目录时不用重复扫 —— first_existing_video_file
    # 已经扫过它了，再扫一遍只是浪费一次 rglob；但同名目录仍可能有视频
    # （标题改过），所以这时只跳过精确目录、不跳过同名目录兜底。
    recorded = str(item.get("task_dir") or "").strip()
    if recorded:
        try:
            if rebuilt.resolve() == path_context.normalize_runtime_path(recorded).resolve():
                return _unique_sibling_video(rebuilt.parent, number, item, exclude=rebuilt)
        except (OSError, RuntimeError):
            pass
    found = _newest_nonempty_video(rebuilt)
    if found is not None:
        return found
    # 标题被重新解析改过：规范目录名对不上，磁盘目录仍是旧标题。按编号在
    # 同天目录里找唯一的同名任务目录（2026-12-10 樊浩轩报告）。
    return _unique_sibling_video(rebuilt.parent, number, item, exclude=rebuilt)


def homework_dir_for_item(markdown_path: Path, item: dict[str, Any]) -> Path | None:
    task_dir_text = str(item.get("task_dir") or "").strip()
    if not task_dir_text:
        return None
    task_dir = path_context.normalize_runtime_path(task_dir_text)
    if not task_dir.exists():
        return None
    homework_dir = progress_store.homework_dir(markdown_path, task_dir)
    homework_dir.mkdir(parents=True, exist_ok=True)
    return homework_dir


def day_video_dir(course: dict[str, Any], day_key: str, fallback_dir: Path) -> Path:
    """返回某个学习日的视频目录。

    优先用该天视频实际所在的目录（历史课程里可能不叫 ``DayNN``），其次用规范
    的 ``DayNN`` 目录，最后才退回整个课程目录。回退到课程根目录会让不同天的
    提交内容哈希变成同一份，云端会把它当成重复提交，所以只在别无选择时使用。
    """
    target = path_context.normalize_runtime_path(str(course.get("download_dir") or fallback_dir))
    if day_key == video_items.LEARNING_ALL_DAYS_KEY:
        return target
    raw_items = course.get("items")
    if isinstance(raw_items, dict):
        raw_items = list(raw_items.values())
    if not isinstance(raw_items, list):
        raw_items = []
    day_dirs = [
        path_context.normalize_runtime_path(str(item.get("task_dir") or "")).parent
        for item in raw_items
        if isinstance(item, dict)
        and video_items.day_key(item.get("day_key"), safe_filename=runtime_utils.safe_filename) == day_key
        and item.get("task_dir")
    ]
    existing_day_dirs = [path for path in day_dirs if path.exists()]
    if existing_day_dirs:
        return existing_day_dirs[0]
    canonical = target / video_items.day_dir_name(day_key, safe_filename=runtime_utils.safe_filename)
    if canonical.exists():
        return canonical
    return target
