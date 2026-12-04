from __future__ import annotations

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
    # 已经扫过它了，再扫一遍只是浪费一次 rglob。
    recorded = str(item.get("task_dir") or "").strip()
    if recorded:
        try:
            if rebuilt.resolve() == path_context.normalize_runtime_path(recorded).resolve():
                return None
        except (OSError, RuntimeError):
            pass
    try:
        if not rebuilt.is_dir():
            return None
        candidates = sorted(
            (path for path in rebuilt.rglob("*") if path.is_file() and path.suffix.lower() in VIDEO_EXTENSIONS),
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
