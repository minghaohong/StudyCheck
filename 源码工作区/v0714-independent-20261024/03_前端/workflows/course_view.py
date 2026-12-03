from __future__ import annotations

import json
import re
from copy import deepcopy
from pathlib import Path
from typing import Any, Callable

from learning import course_adoption, md_parser, progress_authority, progress_io, progress_store, repair_durations, video_items
from services import video_service
from storage import path_context, runtime_utils, submission_store, write_guard
from storage.file_lock import FileLockTimeout
from workflows import runtime_context


VIDEO_MEDIA_EXTENSIONS = {
    ".mp4",
    ".mkv",
    ".webm",
    ".flv",
    ".mov",
    ".avi",
    ".m4v",
}
ASSET_EXTENSIONS = VIDEO_MEDIA_EXTENSIONS | {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".gif",
    ".json",
}
INTERNAL_DOWNLOAD_NAMES = {
    "task.json",
    "task_config.json",
    "video_index.json",
    "video_notes.md",
    "watch_log.json",
    "student_work.json",
    "student_work.md",
    "download_log.txt",
    "download_manifest.jsonl",
}
LEARNING_TASK_CONFIG_NAME = "task_config.json"
TASK_SUBDIRS = (
    "reproduction",
    "screenshots",
    "calculations",
    "ab_test",
    "codex_review",
    "submit",
    "homework",
)

LEARNING_PROGRESS_PATH = runtime_context.DATA_DIR / "learning_progress.json"


def _best_effort_write(what: str, action: Callable[..., Any], *args: Any, **kwargs: Any) -> bool:
    """在课程目录里写「可再生副本」时，失败不能拦住整页。

    课程下载目录经常整体只读：md 从微信/共享盘/只读课程包导入、被网盘设为「仅在线」、
    或者上一轮杀软正在扫描。而这些文件（task.json / video_index.json / task_config.json /
    review_requirements.md / download_log.txt / video_notes.md）全都是**可再生的副本或缓存**，
    真值在 user_data 与分析链路里，写不进去只影响人工查看，不该让「导入 md / 刷新清单」
    直接报错——现场表现就是一句没有路径的 `[Errno 13] Permission denied`。

    ``FileLockTimeout`` 也一起吃掉：另一个窗口正在写同一个 JSON 时，页面刷新不该失败。
    """
    try:
        action(*args, **kwargs)
        return True
    except (OSError, FileLockTimeout) as exc:
        write_guard.note_warning(f"{what}写入失败，已跳过（不影响自查与提交）：{exc}")
        return False


def _ensure_task_dirs(task_dir: Path) -> bool:
    """建这一张卡的目录与子目录；失败只警示一次，清单照常出。"""
    try:
        task_dir.mkdir(parents=True, exist_ok=True)
        for subdir in TASK_SUBDIRS:
            (task_dir / subdir).mkdir(parents=True, exist_ok=True)
        return True
    except OSError as exc:
        write_guard.note_warning(f"视频目录 {task_dir} 创建失败，已跳过本轮写入：{exc}")
        return False


def configured_video_items(task_config: dict[str, Any] | None) -> list[dict[str, Any]]:
    """把 ``task_config.video_tasks`` 规范成统一的视频任务条目。

    课程册配置里的 ``video_tasks`` 是「唯一任务源」：它已经剔除了目录示例和抖音
    候选卡（V10 实测 180 张必学卡，而 md 原文能扫出 192 条链接）。这里只做归一，
    不重新解析原文，避免下载/导入/首页三处各算一套。
    """
    entries = task_config.get("video_tasks") if isinstance(task_config, dict) else None
    if not isinstance(entries, list):
        return []
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("url") or "").strip()
        if not url or url in seen:
            continue
        seen.add(url)
        raw_day = str(entry.get("day_key") or "").strip()
        day_key = (
            video_items.day_key(raw_day, safe_filename=runtime_utils.safe_filename)
            if raw_day
            else video_items.LEARNING_UNDATED_DAY_KEY
        )
        items.append(
            {
                "url": url,
                "day_key": day_key,
                "day_label": str(entry.get("day_label") or video_items.day_label(day_key)),
                "title": str(entry.get("title") or f"视频 {index}")[:120],
                "video_number": int(entry.get("video_number") or index),
                "card_id": str(entry.get("card_id") or ""),
                # 观看门槛按这一集的实际时长走：缺了这几个字段，播放器只能退回云端
                # 统一下限（1200 秒），3 分钟的短片会被判成“还没看完”。
                "video_duration_seconds": int(entry.get("video_duration_seconds") or 0),
                "watch_required_seconds": int(entry.get("watch_required_seconds") or 0),
                "task_tier": str(entry.get("task_tier") or ""),
                "estimated_task_minutes": int(entry.get("estimated_task_minutes") or 0),
                "answer_window_minutes": int(entry.get("answer_window_minutes") or 0),
            }
        )
    return items


def effective_video_items(
    markdown_path: Path,
    task_config: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """下载 / 导入 / 首页展示共用的视频任务源。

    优先级：当前生效 ``task_config.video_tasks`` → md 原文解析（单卡 md 没有
    ``video_tasks`` 时才走兜底）。**不要**在别处直接调用
    ``md_parser.extract_video_items`` 来选下载范围，否则课程册会多下载目录/候选。
    """
    if task_config is None:
        try:
            task_config = runtime_context.load_task_config(Path(markdown_path))
        except Exception:
            task_config = None
    items = configured_video_items(task_config)
    if items:
        return items
    return md_parser.extract_video_items(markdown_path)


def _day_sort_value(day_key: str) -> int:
    if day_key == video_items.LEARNING_UNDATED_DAY_KEY:
        return 9999
    digits = "".join(ch for ch in str(day_key) if ch.isdigit())
    return int(digits) if digits else 9000


def _collect_media_files_under(path: Path) -> list[Path]:
    if not path.exists():
        return []
    candidates = [path] if path.is_file() else [candidate for candidate in path.rglob("*") if candidate.is_file()]
    files = [
        candidate.resolve()
        for candidate in candidates
        if candidate.suffix.lower() in VIDEO_MEDIA_EXTENSIONS
    ]
    return sorted(files, key=lambda candidate: (candidate.stat().st_mtime if candidate.exists() else 0, str(candidate)))


def _is_asset_file(path: Path) -> bool:
    suffix = path.suffix.lower()
    if suffix not in ASSET_EXTENSIONS:
        return False
    if path.name in INTERNAL_DOWNLOAD_NAMES:
        return False
    if suffix == ".json" and not path.name.endswith("_data.json"):
        return False
    return True


def _collect_asset_files_under(path: Path) -> list[Path]:
    if not path.exists():
        return []
    candidates = [path] if path.is_file() else [candidate for candidate in path.rglob("*") if candidate.is_file()]
    files = [candidate.resolve() for candidate in candidates if _is_asset_file(candidate)]
    return sorted(files, key=lambda candidate: (candidate.stat().st_mtime if candidate.exists() else 0, str(candidate)))


def _is_path_inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _build_existing_task_dir_index(download_dir: Path) -> dict[str, Path]:
    index: dict[str, Path] = {}
    if not download_dir.exists():
        return index
    for task_json in download_dir.rglob("task.json"):
        task_dir = task_json.parent
        try:
            import json

            payload = json.loads(task_json.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            continue
        if isinstance(payload, dict):
            url = str(payload.get("url") or "").strip()
            if url and url not in index:
                index[url] = task_dir
    for notes_path in download_dir.rglob("video_notes.md"):
        task_dir = notes_path.parent
        try:
            text = notes_path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for raw_url in text.split():
            url = raw_url.strip().rstrip(").,，。;；、")
            if url.startswith(("http://", "https://")) and url not in index:
                index[url] = task_dir
    return index


def _existing_media_files(item: dict[str, Any], task_dir: Path | None) -> list[str]:
    merged: list[str] = []
    for raw_path in item.get("files", []):
        if not raw_path:
            continue
        path = Path(str(raw_path))
        if path.exists() and path.is_file() and path.suffix.lower() in VIDEO_MEDIA_EXTENSIONS:
            resolved = str(path.resolve())
            if resolved not in merged:
                merged.append(resolved)
    if not merged and task_dir is not None:
        for path in _collect_media_files_under(task_dir):
            resolved = str(path)
            if resolved not in merged:
                merged.append(resolved)
    return merged


def _task_status(item: dict[str, Any], has_video_files: bool, has_asset_files: bool, watch_summary: dict[str, Any]) -> str:
    if item.get("completed"):
        return "completed"
    if has_video_files and watch_summary.get("effective_watch_seconds"):
        return "learning"
    if has_video_files:
        return "downloaded"
    if has_asset_files:
        return "asset_downloaded"
    return "created"


def _task_dir_from_item(item: dict[str, Any]) -> Path | None:
    text = str(item.get("task_dir") or "").strip()
    if not text:
        return None
    return path_context.normalize_runtime_path(text)


def _is_cleaned_submitted_item(item: dict[str, Any]) -> bool:
    return item.get("local_data_cleaned") is True and item.get("submission_status") == "submitted"


def _is_cleanup_protected_item(item: dict[str, Any]) -> bool:
    return item.get("local_data_cleanup_pending") is True or _is_cleaned_submitted_item(item)


def _items_for_cleanup_day(course: dict[str, Any], day_key: str) -> list[dict[str, Any]]:
    items = course.get("items") if isinstance(course.get("items"), dict) else {}
    return [
        item
        for item in items.values()
        if isinstance(item, dict)
        and video_items.day_key(item.get("day_key"), safe_filename=runtime_utils.safe_filename) == day_key
    ]


def _mark_cleanup_pending(course: dict[str, Any], day_key: str, requested_at: str) -> None:
    for item in _items_for_cleanup_day(course, day_key):
        item.update(
            {
                "active": False,
                "submission_status": "submitted",
                "local_data_cleanup_pending": True,
                "local_data_cleanup_requested_at": requested_at,
            }
        )
        item.pop("local_data_cleanup_error", None)


def _set_cleanup_error(course: dict[str, Any], day_key: str, error: str) -> None:
    for item in _items_for_cleanup_day(course, day_key):
        item["active"] = False
        item["local_data_cleanup_pending"] = True
        item["local_data_cleanup_error"] = error


def _finalize_cleanup(course: dict[str, Any], day_key: str, cleaned_at: str) -> None:
    for item in _items_for_cleanup_day(course, day_key):
        item.update(
            {
                "active": False,
                "completed": False,
                "completed_at": "",
                "completion_state_updated_at": "",
                "files": [],
                "asset_files": [],
                "watch_sessions": {},
                "watch_summary": {},
                "homework_status": "not_started",
                "homework_updated_at": "",
                "homework_state_updated_at": "",
                "homework_files": {},
                "homework_attachment_count": 0,
                "submission_status": "submitted",
                "local_data_cleaned": True,
                "local_data_cleaned_at": cleaned_at,
                "task_dir": "",
            }
        )
        for key in (
            "local_data_cleanup_pending",
            "local_data_cleanup_requested_at",
            "local_data_cleanup_error",
            "saved_homework_files",
        ):
            item.pop(key, None)


def _protect_cleanup_items(course: dict[str, Any]) -> bool:
    items = course.get("items") if isinstance(course.get("items"), dict) else {}
    changed = False
    for item in items.values():
        if not isinstance(item, dict) or not _is_cleanup_protected_item(item):
            continue
        if item.get("active") is not False:
            item["active"] = False
            changed = True
    return changed


def _write_cleanup_manifest(
    markdown_path: Path, day_key: str, result: dict[str, Any]
) -> str:
    """把一次视频清理的结果落成 JSONL 清单，便于事后追溯「删了什么」。

    磁盘删除不可逆，至少要知道删过哪些文件（9.21：可回滚/可追溯）。
    返回错误文本（空串表示成功），由调用方并入 errors。
    """
    try:
        logs_dir = Path(path_context.LOGS_DIR)
        logs_dir.mkdir(parents=True, exist_ok=True)
        record = {
            "at": runtime_utils.now_text(),
            "markdown": str(markdown_path),
            "day_key": day_key,
            "deleted_count": int(result.get("deleted_count") or 0),
            "freed_bytes": int(result.get("freed_bytes") or 0),
            "deleted_files": list(result.get("deleted_files") or []),
            "deleted_dirs": list(result.get("deleted_dirs") or []),
        }
        with (logs_dir / "video_cleanup_log.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        return ""
    except Exception as exc:  # noqa: BLE001
        # 清单写失败不阻断已完成的清理，但必须让调用方看到，不能吞掉。
        return f"清理清单写入失败：{type(exc).__name__}: {exc}"


def _recover_pending_cleanups(markdown_path: Path, progress: dict[str, Any], course: dict[str, Any]) -> list[str]:
    pending_days = sorted(
        {
            video_items.day_key(item.get("day_key"), safe_filename=runtime_utils.safe_filename)
            for item in course.get("items", {}).values()
            if isinstance(item, dict) and item.get("local_data_cleanup_pending") is True
        }
    )
    errors: list[str] = []
    for day_key in pending_days:
        # 删前复核：只有该日所有条目都确实已提交，才允许删除本地视频。
        # pending 标记可能来自旧的/并发的进度合并，不能盲信它（9.21：先验后删）。
        day_items = _items_for_cleanup_day(course, day_key)
        not_submitted = [
            item for item in day_items
            if str(item.get("submission_status") or "") != "submitted"
        ]
        if not_submitted:
            error = f"该日仍有 {len(not_submitted)} 个视频未确认提交，已跳过删除"
            _set_cleanup_error(course, day_key, error)
            errors.append(f"{video_items.day_label(day_key)}清理恢复已跳过：{error}")
            try:
                progress_io.save_progress(LEARNING_PROGRESS_PATH, progress)
            except Exception as exc:
                errors.append(f"{video_items.day_label(day_key)}清理状态保存失败：{exc}")
            continue
        result = video_service.delete_learning_course_videos(markdown_path, course=course, day_key=day_key)
        if not result.get("ok"):
            error = str(result.get("error") or "; ".join(str(value) for value in result.get("errors", [])) or "目录删除失败")
            _set_cleanup_error(course, day_key, error)
            errors.append(f"{video_items.day_label(day_key)}清理恢复失败：{error}")
            try:
                progress_io.save_progress(LEARNING_PROGRESS_PATH, progress)
            except Exception as exc:
                errors.append(f"{video_items.day_label(day_key)}清理错误状态保存失败：{exc}")
            continue

        manifest_error = _write_cleanup_manifest(markdown_path, day_key, result)
        if manifest_error:
            errors.append(f"{video_items.day_label(day_key)}{manifest_error}")

        items = course.get("items") if isinstance(course.get("items"), dict) else {}
        snapshots = {
            video_id: deepcopy(item)
            for video_id, item in items.items()
            if isinstance(item, dict)
            and video_items.day_key(item.get("day_key"), safe_filename=runtime_utils.safe_filename) == day_key
        }
        _finalize_cleanup(course, day_key, runtime_utils.now_text())
        try:
            progress_io.save_progress(LEARNING_PROGRESS_PATH, progress)
        except Exception as exc:
            for video_id, snapshot in snapshots.items():
                items[video_id] = snapshot
            error = f"最终清理状态保存失败：{exc}"
            _set_cleanup_error(course, day_key, error)
            errors.append(f"{video_items.day_label(day_key)}清理恢复失败：{error}")
    return errors


def _course_from_progress(markdown_path: Path) -> tuple[dict[str, Any], dict[str, Any], str]:
    progress = progress_io.load_progress(LEARNING_PROGRESS_PATH)
    courses = progress.get("courses") if isinstance(progress.get("courses"), dict) else {}
    course_key = runtime_utils.learning_course_key(markdown_path)
    content_key = runtime_utils.learning_course_content_key(markdown_path, submission_store.file_sha256)
    # 改名/换路径后按新 key 查不到，会误抛 KeyError 并让 get_learning_course 新建
    # 一门课；先按正文摘要认领已有课程，复用同一个 key。
    course_key = course_adoption.reuse_course_key_by_content(
        courses, course_key=course_key, content_key=content_key
    )
    course = courses.get(course_key) if isinstance(courses, dict) else None
    if not isinstance(course, dict):
        raise KeyError("学习进度里没有当前 md 的课程记录。")
    return progress, course, course_key


def _task_config_from_progress_course(course: dict[str, Any]) -> dict[str, Any] | None:
    task_config = course.get("task_config")
    if isinstance(task_config, dict) and task_config.get("homework_fields"):
        recovered = dict(task_config)
        recovered["_runtime_task_config_source"] = "progress"
        return recovered
    return None


def _ensure_course_progress(markdown_path: Path, task_config: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], str]:
    progress = progress_io.load_progress(LEARNING_PROGRESS_PATH)
    courses = progress.get("courses") if isinstance(progress.get("courses"), dict) else {}
    if not isinstance(courses, dict):
        courses = {}
        progress["courses"] = courses
    course_key = runtime_utils.learning_course_key(markdown_path)
    content_key = runtime_utils.learning_course_content_key(markdown_path, submission_store.file_sha256)
    # 与 _course_from_progress / import_md 同一口径：按正文摘要复用已有课程的 key，
    # 否则 get_learning_course 走到这条兜底路径时又会按新 key 新建一门课。
    course_key = course_adoption.reuse_course_key_by_content(
        courses, course_key=course_key, content_key=content_key
    )
    course = courses.get(course_key) if isinstance(courses, dict) else None
    replaced_content = course_adoption.archive_replaced_course(
        courses, course_key, content_key, runtime_utils.now_text()
    )
    if replaced_content:
        course = None
    video_entries = effective_video_items(markdown_path, task_config)
    if not isinstance(course, dict):
        directory_name = course_key
        if replaced_content:
            directory_name = f"{course_key}_{runtime_utils.short_hash(content_key)}"
        default_download_dir = str(video_service.downloads_dir() / directory_name)
        # 换文件名 / 换课程册都会换 course_key，新课程默认是空 items，
        # 学生看到「更新完进度全没了」。这里先认领旧课程的进度再建。
        adopted = course_adoption.adopt_previous_course(
            courses,
            new_key=course_key,
            content_key=content_key,
            video_ids={
                runtime_utils.learning_video_id(str(entry.get("url") or ""))
                for entry in video_entries
                if str(entry.get("url") or "")
            },
            new_download_dir=default_download_dir,
            now_text=runtime_utils.now_text(),
            new_markdown_path=str(markdown_path),
            new_title=str(task_config.get("course_title") or markdown_path.stem),
        )
        course = {
            "markdown_path": str(markdown_path),
            "content_key": content_key,
            "title": str(task_config.get("course_title") or markdown_path.stem),
            "download_dir": str(adopted.get("download_dir") if adopted else default_download_dir),
            "items": dict(adopted.get("items") or {}) if adopted else {},
            "updated_at": runtime_utils.now_text(),
            "task_config": {key: value for key, value in task_config.items() if not str(key).startswith("_runtime_")},
        }
        if adopted:
            for field in ("adopted_from", "adopted_at", "adoption_reason",
                          "adopted_item_count", "adopted_completed_count",
                          "baseline_total_count", "baseline_completed_count"):
                course[field] = adopted[field]
        courses[course_key] = course
    else:
        course_adoption.repair_existing_course(
            courses,
            course_key=course_key,
            content_key=content_key,
            video_ids={
                runtime_utils.learning_video_id(str(entry.get("url") or ""))
                for entry in video_entries if str(entry.get("url") or "")
            },
            new_download_dir=str(course.get("download_dir") or video_service.downloads_dir() / course_key),
            now_text=runtime_utils.now_text(),
            new_markdown_path=str(markdown_path),
            new_title=str(task_config.get("course_title") or markdown_path.stem),
        )
    course["markdown_path"] = str(markdown_path)
    course["content_key"] = content_key
    course["title"] = str(task_config.get("course_title") or markdown_path.stem)
    course["task_config"] = {key: value for key, value in task_config.items() if not str(key).startswith("_runtime_")}
    items = course.setdefault("items", {})
    if not isinstance(items, dict):
        items = {}
        course["items"] = items
    _protect_cleanup_items(course)
    active_ids: set[str] = set()
    # 课程册以 task_config.video_tasks 为唯一任务源（配置已剔除目录/候选卡）。
    for index, video_item in enumerate(video_entries, start=1):
        url = str(video_item.get("url") or "")
        if not url:
            continue
        video_id = runtime_utils.learning_video_id(url)
        active_ids.add(video_id)
        item = items.setdefault(video_id, {})
        item.setdefault("completed", False)
        item.setdefault("files", [])
        item["index"] = index
        item["url"] = url
        item["day_key"] = str(video_item.get("day_key") or video_items.LEARNING_UNDATED_DAY_KEY)
        item["day_label"] = str(video_item.get("day_label") or video_items.day_label(item["day_key"]))
        item["title"] = str(video_item.get("title") or item.get("title") or f"视频 {index}")
        item["video_number"] = int(video_item.get("video_number") or item.get("video_number") or index)
        if _is_cleanup_protected_item(item):
            item["active"] = False
            continue
        if video_service.is_non_retryable_video_inactive_reason(item.get("inactive_reason")):
            item["active"] = False
        else:
            item["active"] = True
            item.pop("inactive_reason", None)
            item.pop("inactive_detail", None)
            item.pop("inactive_suggestion", None)
    if not active_ids and task_config.get("homework_fields"):
        no_video_id = runtime_utils.learning_video_id(f"studycheck://no-video/{course_key}")
        item = items.setdefault(no_video_id, {})
        item.update(
            {
                "index": 1,
                "url": "",
                "day_key": video_items.LEARNING_UNDATED_DAY_KEY,
                "day_label": "无视频任务",
                "title": str(task_config.get("course_title") or markdown_path.stem),
                "video_number": 0,
                "no_video": True,
                "active": True,
            }
        )
        item.setdefault("completed", False)
        item.setdefault("files", [])
        active_ids.add(no_video_id)
    else:
        for video_id, item in items.items():
            if isinstance(item, dict) and item.get("no_video") and video_id not in active_ids:
                item["active"] = False
    for video_id, item in list(items.items()):
        if isinstance(item, dict) and video_id not in active_ids:
            item["active"] = False
    course["updated_at"] = runtime_utils.now_text()
    progress_io.save_progress(LEARNING_PROGRESS_PATH, progress)
    return progress, course, course_key


def _download_dir_for_course(markdown_path: Path, course: dict[str, Any], *, course_key: str = "") -> Path:
    """课程下载目录。**不要在这里另写一份实现**。

    这里原来有一份「旧绝对路径还能用就继续用」的抢救逻辑，而真正执行下载/删除的
    ``video_service.course_download_dir`` 是另一份、没有抢救分支。结果是界面显示
    「已下载」，下载/索引却按全新空目录判断 → 「每次进来都要重新下载」。
    现在两份合并成 ``video_service.course_download_dir`` 一处，这里只做转调。
    """
    return video_service.course_download_dir(markdown_path, course, course_key=course_key)


def _ensure_content_matches(markdown_path: Path, course: dict[str, Any]) -> None:
    expected_content_key = runtime_utils.learning_course_content_key(markdown_path, submission_store.file_sha256)
    if course.get("content_key") not in ("", None, expected_content_key):
        raise ValueError("学习进度缓存不是当前 md 内容，需要重新同步。")
    if str(course.get("markdown_path") or "") not in ("", str(markdown_path)):
        raise ValueError("学习进度缓存路径不是当前 md，需要重新同步。")


def _repair_item_days_from_markdown(
    markdown_path: Path,
    course: dict[str, Any],
    task_config: dict[str, Any] | None = None,
) -> bool:
    """重新探测每个视频的学习日，修复历史课程里过时的分天归属。

    早先的版本只认阿拉伯数字天标题（``第1天`` / ``Day1``），遇到 ``第一天`` 这类
    写法时会把整个课程的视频都塞进 day01。分天归属直接决定「这一天能不能单独
    提交」，归属错了就会变成「必须所有天数一起完成才能交」。这里只更新
    ``day_key`` / ``day_label``，视频、作业、附件目录一律原地不动。

    课程册（task_config 带 ``video_tasks``）以配置里的分天为准：卡片标题里的
    「第1节 / 第一课 / 第X讲」会被 ``detect_day_from_line`` 误认成学习日，如果
    不采信配置，179 个任务会被重新打散成 124/9/1/1/44 这种假天数。
    """
    config_day_by_url: dict[str, tuple[str, str]] = {}
    if isinstance(task_config, dict):
        for entry in task_config.get("video_tasks") or []:
            if not isinstance(entry, dict):
                continue
            url = str(entry.get("url") or "").strip()
            day_value = str(entry.get("day_key") or "").strip()
            if not url or not day_value:
                continue
            day_key = video_items.day_key(day_value, safe_filename=runtime_utils.safe_filename)
            if day_key == video_items.LEARNING_ALL_DAYS_KEY:
                continue
            config_day_by_url[url] = (
                day_key,
                str(entry.get("day_label") or video_items.day_label(day_key)),
            )
    try:
        parsed_items = effective_video_items(markdown_path, task_config)
    except Exception:
        parsed_items = []
    day_by_url: dict[str, tuple[str, str]] = {}
    for entry in parsed_items:
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("url") or "").strip()
        if not url or url in day_by_url:
            continue
        day_key = video_items.day_key(entry.get("day_key"), safe_filename=runtime_utils.safe_filename)
        if day_key == video_items.LEARNING_ALL_DAYS_KEY:
            continue
        day_by_url[url] = (day_key, str(entry.get("day_label") or video_items.day_label(day_key)))
    # 配置里的分天优先于 md 的逐行猜测（课程册专用）。
    day_by_url.update(config_day_by_url)
    if not day_by_url:
        return False
    changed = False
    for item in (course.get("items") or {}).values():
        if not isinstance(item, dict) or _is_cleanup_protected_item(item):
            continue
        target = day_by_url.get(str(item.get("url") or "").strip())
        if not target:
            continue
        day_key, day_label = target
        if str(item.get("day_key") or "") == day_key:
            continue
        item["day_key"] = day_key
        item["day_label"] = day_label
        changed = True
    return changed


def _backfill_declared_durations(course: dict[str, Any], declared_by_url: dict[str, int]) -> bool:
    """把 task_config 里声明的真实片长补回每张卡的 item 上。

    现场实测（2026-11-12，真实 user_data）：12618 张在用的卡，``video_duration_seconds``
    **一个都没有**——老解析器写 0，``import_md`` 又会主动把 0 清掉。后果是一整条链
    全部失效：

    * 播放器算门槛时拿不到片长 → 回退 1200 秒兜底门槛；
    * 自查的「播放器已完成」判定要求落库时长≈声明片长，声明是 0 → 永远不成立；
    * 汇总层拿不到声明值 → 被 1200 撑坏的比例没法还原。

    task_config 里其实写着（``video_tasks[].video_duration_seconds``），这里补回去。
    只在当前值为 0 时填，绝不动已有值。
    """
    if not declared_by_url:
        return False
    items = course.get("items") if isinstance(course.get("items"), dict) else {}
    changed = False
    for item in items.values():
        if not isinstance(item, dict):
            continue
        declared = repair_durations.declared_seconds_for_url(declared_by_url, item.get("url"))
        if not declared:
            continue
        try:
            current = int(float(item.get("video_duration_seconds") or 0))
        except (TypeError, ValueError):
            current = 0
        if current <= 0:
            item["video_duration_seconds"] = int(declared)
            changed = True
        try:
            required = int(float(item.get("watch_required_seconds") or 0))
        except (TypeError, ValueError):
            required = 0
        if required <= 0:
            item["watch_required_seconds"] = int(declared)
            changed = True
    return changed


def _sync_course_structure(markdown_path: Path, course: dict[str, Any], course_key: str, task_config: dict[str, Any]) -> bool:
    download_dir = _download_dir_for_course(markdown_path, course, course_key=course_key)
    # 课程目录可能整体只读；建不出来就只警示，页面仍要能打开（已下载的内容照样可读）。
    _best_effort_write("课程下载目录", download_dir.mkdir, parents=True, exist_ok=True)
    changed = _repair_item_days_from_markdown(markdown_path, course, task_config)
    # 声明片长必须落到 item 上，否则播放门槛回退 1200 秒、自查的完成判定永远不成立。
    declared_by_url = repair_durations.declared_seconds_by_url(task_config)
    if _backfill_declared_durations(course, declared_by_url):
        changed = True
    sync_time = str(course.get("updated_at") or runtime_utils.now_text())
    if course.get("download_dir") != str(download_dir):
        course["download_dir"] = str(download_dir)
        changed = True
    index_items: list[dict[str, Any]] = []
    existing_task_dirs = _build_existing_task_dir_index(download_dir)

    for video_id, item in sorted(course.get("items", {}).items(), key=lambda pair: int(pair[1].get("index") or 0)):
        if not isinstance(item, dict):
            continue
        if _is_cleanup_protected_item(item):
            item["active"] = False
            continue
        if not item.get("active", True):
            continue
        index = int(item.get("index") or 0)
        video_number = int(item.get("video_number") or index or 1)
        title = str(item.get("title") or f"视频 {index or video_number}")
        day_key = video_items.day_key(item.get("day_key"), safe_filename=runtime_utils.safe_filename)
        day_label = str(item.get("day_label") or video_items.day_label(day_key))
        if item.get("video_number") != video_number:
            item["video_number"] = video_number
            changed = True
        expected_task_dir = download_dir / video_items.day_dir_name(day_key, safe_filename=runtime_utils.safe_filename) / video_items.video_dir_name(video_number, title, safe_filename=runtime_utils.safe_filename)
        matched_existing_task_dir = existing_task_dirs.get(str(item.get("url") or ""))
        task_dir_text = str(item.get("task_dir") or "").strip()
        if not task_dir_text:
            task_dir = matched_existing_task_dir or expected_task_dir
            item["task_dir"] = str(task_dir)
            changed = True
        else:
            task_dir = path_context.resolve_task_path(task_dir_text)
            found_video_files = _collect_media_files_under(task_dir)
            found_asset_files = _collect_asset_files_under(task_dir)
            has_saved_homework = bool(item.get("homework_files")) or (
                task_dir.exists() and any((task_dir / subdir).exists() and any((task_dir / subdir).iterdir()) for subdir in TASK_SUBDIRS)
            )
            empty_old_task_dir = not item.get("files") and not found_video_files and not found_asset_files and not has_saved_homework
            outside_current_download_dir = not _is_path_inside(task_dir, download_dir)
            # 旧 task_dir 指向别的盘/旧电脑（路径已不存在），学生把视频手动拷到当前
            # 下载根下某个目录，却没带 task.json / video_notes.md，索引查不到它。
            # 用 item["files"] 记的旧文件名在下载根下递归找同名视频，认回其所在目录，
            # 避免 task_dir 落到 expected 空目录、files 被清空、界面反复要求重下。
            # 只认视频后缀，作业/答案目录不会误命中；命中第一个就停。
            if outside_current_download_dir and not matched_existing_task_dir:
                legacy_names = {Path(str(f)).name for f in (item.get("files") or []) if str(f).strip()}
                if legacy_names:
                    for candidate in download_dir.rglob("*"):
                        if (
                            candidate.is_file()
                            and candidate.name in legacy_names
                            and candidate.suffix.lower() in VIDEO_MEDIA_EXTENSIONS
                        ):
                            matched_existing_task_dir = candidate.parent
                            break
            # 第二级：学生手动拷贝时把视频改了名（第一级同名匹配落空）。
            # 只有当下载根下【恰好一个】目录装着视频，且该目录名/相对路径或其中的
            # 视频文件名带当前集编号（VideoNNN / LNNN）时才认回；一旦出现第 2 个
            # 视频目录立即停扫并放弃，宁可要求重下也绝不把 A 集视频认成 B 集。
            if outside_current_download_dir and not matched_existing_task_dir:
                number_pattern = re.compile(
                    rf"(?<![0-9])(?:Video|L)0*{video_number}(?![0-9])", re.IGNORECASE
                )
                candidate_dirs: list[Path] = []
                for candidate in download_dir.rglob("*"):
                    if not candidate.is_file() or candidate.suffix.lower() not in VIDEO_MEDIA_EXTENSIONS:
                        continue
                    parent = candidate.parent
                    if parent not in candidate_dirs:
                        candidate_dirs.append(parent)
                        if len(candidate_dirs) >= 2:
                            break
                if len(candidate_dirs) == 1:
                    only_dir = candidate_dirs[0]
                    try:
                        name_text = " ".join(only_dir.relative_to(download_dir).parts)
                    except ValueError:
                        name_text = only_dir.name
                    try:
                        name_text += " " + " ".join(
                            child.name for child in only_dir.iterdir()
                            if child.is_file() and child.suffix.lower() in VIDEO_MEDIA_EXTENSIONS
                        )
                    except OSError:
                        pass
                    if number_pattern.search(name_text):
                        matched_existing_task_dir = only_dir
            if outside_current_download_dir or (
                empty_old_task_dir and (task_dir.name != expected_task_dir.name or not _is_path_inside(task_dir, download_dir))
            ):
                task_dir = matched_existing_task_dir or expected_task_dir
                item["task_dir"] = str(task_dir)
                changed = True

        task_dir_ready = _ensure_task_dirs(task_dir)
        if task_dir_ready:
            notes_path = task_dir / "video_notes.md"
            if not notes_path.exists():
                _best_effort_write(
                    "video_notes.md ",
                    notes_path.write_text,
                    video_items.notes_template(title, str(item.get("url") or "")),
                    encoding="utf-8",
                )

        media_files = _existing_media_files(item, task_dir)
        asset_files = [
            str(path)
            for path in _collect_asset_files_under(task_dir)
            if path.suffix.lower() not in VIDEO_MEDIA_EXTENSIONS
        ]
        if progress_store.recover_watch_state_from_log(item, task_dir):
            changed = True
        if item.get("files") != media_files:
            item["files"] = media_files
            changed = True
        if item.get("asset_files") != asset_files:
            item["asset_files"] = asset_files
            changed = True
        watch_summary = progress_store.watch_summary(item)
        if item.get("watch_summary") != watch_summary:
            item["watch_summary"] = watch_summary
            changed = True

        has_video_files = bool(item.get("files"))
        has_asset_files = bool(item.get("asset_files"))
        task_payload = {
            "schema_version": 1,
            "course_title": course.get("title", markdown_path.stem),
            "markdown_path": str(markdown_path),
            "task_config": task_config,
            "video_id": video_id,
            "video_number": video_number,
            "index": index,
            "title": title,
            "url": item.get("url", ""),
            "day_key": day_key,
            "day_label": day_label,
            "status": _task_status(item, has_video_files, has_asset_files, watch_summary),
            "completed": bool(item.get("completed")),
            "completed_at": item.get("completed_at", ""),
            "watch_summary": watch_summary,
            "homework_status": item.get("homework_status", "not_started"),
            "homework_updated_at": item.get("homework_updated_at", ""),
            "homework_files": item.get("homework_files", {}),
            "video_files": item.get("files", []),
            "asset_files": item.get("asset_files", []),
            "folders": {subdir: str(task_dir / subdir) for subdir in TASK_SUBDIRS},
            "updated_at": sync_time,
        }
        if task_dir_ready:
            _best_effort_write(
                "task.json ", runtime_utils.write_json_if_changed, task_dir / "task.json", task_payload
            )
        index_items.append(
            {
                "video_id": video_id,
                "video_number": video_number,
                "index": index,
                "title": title,
                "url": item.get("url", ""),
                "day_key": day_key,
                "day_label": day_label,
                "task_dir": str(task_dir),
                "completed": bool(item.get("completed")),
                "watch_summary": watch_summary,
                # 播放器按 item 里的时长判定观看门槛；不投影出去就只能退回云端 1200 秒。
                "video_duration_seconds": int(item.get("video_duration_seconds") or 0),
                "watch_required_seconds": int(item.get("watch_required_seconds") or 0),
                "task_tier": str(item.get("task_tier") or ""),
                "estimated_task_minutes": int(item.get("estimated_task_minutes") or 0),
                "answer_window_minutes": int(item.get("answer_window_minutes") or 0),
                "homework_status": item.get("homework_status", "not_started"),
                "homework_updated_at": item.get("homework_updated_at", ""),
                "homework_files": item.get("homework_files", {}),
                "file_count": len(item.get("files", [])),
                "asset_count": len(item.get("asset_files", [])),
            }
        )

    _best_effort_write(
        "video_index.json ",
        runtime_utils.write_json_if_changed,
        download_dir / "video_index.json",
        {
            "schema_version": 1,
            "course_key": course_key,
            "course_title": course.get("title", markdown_path.stem),
            "markdown_path": str(markdown_path),
            "download_dir": str(download_dir),
            "task_config": task_config,
            "generated_at": sync_time,
            "items": index_items,
        },
    )
    task_config_sidecar = {key: value for key, value in task_config.items() if not str(key).startswith("_runtime_")}
    _best_effort_write(
        "task_config.json ",
        runtime_utils.write_json_if_changed,
        download_dir / LEARNING_TASK_CONFIG_NAME,
        task_config_sidecar,
    )
    review_requirements_path = runtime_context.ensure_review_requirements(markdown_path)
    try:
        review_text = review_requirements_path.read_text(encoding="utf-8")
        sidecar_review_path = download_dir / runtime_context.LEARNING_REVIEW_REQUIREMENTS_NAME
        if not sidecar_review_path.exists() or sidecar_review_path.read_text(encoding="utf-8", errors="ignore") != review_text:
            sidecar_review_path.write_text(review_text, encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 - 副本写不进只影响人工查看
        write_guard.note_warning(f"review_requirements.md 课程目录副本写入失败，已跳过：{exc}")
    log_path = download_dir / "download_log.txt"
    if not log_path.exists():
        _best_effort_write(
            "download_log.txt ",
            log_path.write_text,
            f"{runtime_utils.now_text()} task structure initialized for {markdown_path}\n",
            encoding="utf-8",
        )
    return changed


def _d1_duration_resolution(
    item: dict[str, Any], declared_by_url: dict[str, int]
) -> tuple[int, bool, str]:
    """D1/D2：门槛分母按 配置 duration → video.duration → 平台接口 解析。

    取不到就返回 ``duration_unknown=True``，绝不猜、绝不拿
    ``watch_required_seconds``（门槛）当分母，也没有任何固定秒数兜底。
    判定只信视频声明片长；这个函数不读、不写任何观看事实。
    """
    declared = repair_durations.declared_seconds_for_url(declared_by_url, item.get("url"))
    if declared > 0:
        return int(declared), False, "config"
    video_duration = int(float(item.get("video_duration_seconds") or 0))
    if video_duration > 0:
        return video_duration, False, "video.duration"
    platform_duration = int(float(item.get("platform_duration_seconds") or 0))
    if platform_duration > 0:
        return platform_duration, False, "platform"
    return 0, True, "unknown"


def _build_course_view(markdown_path: Path, course: dict[str, Any], course_key: str, task_config: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    items: list[dict[str, Any]] = []
    changed = False
    # 存量观看时长自愈：把被「作答窗口/墙钟」污染的 duration 拉回 md 声明片长（41 秒卡被记成 1200
    # 的那种）。逐卡只改内存（③），循环结束后一次性回写（④），任何异常都不许影响开课。
    declared_by_url = repair_durations.declared_seconds_by_url(task_config)
    repair_changes: list[dict[str, Any]] = []
    days: dict[str, dict[str, Any]] = {}
    cleanup_protected_urls: list[str] = []
    cleanup_protected_url_set: set[str] = set()
    for raw_item in course.get("items", {}).values():
        if not isinstance(raw_item, dict) or not _is_cleanup_protected_item(raw_item):
            continue
        protected_url = str(raw_item.get("url") or "").strip()
        if protected_url and protected_url not in cleanup_protected_url_set:
            cleanup_protected_urls.append(protected_url)
            cleanup_protected_url_set.add(protected_url)
        cleaned_day_key = video_items.day_key(
            raw_item.get("day_key") or video_items.LEARNING_UNDATED_DAY_KEY,
            safe_filename=runtime_utils.safe_filename,
        )
        days.setdefault(
            cleaned_day_key,
            {
                "key": cleaned_day_key,
                "label": raw_item.get("day_label") or video_items.day_label(cleaned_day_key),
                "total_count": 0,
                "completed_count": 0,
            },
        )
    for video_id, item in course.get("items", {}).items():
        if not isinstance(item, dict):
            continue
        if _is_cleanup_protected_item(item):
            item["active"] = False
            continue
        is_link_issue = video_service.is_non_retryable_video_inactive_reason(item.get("inactive_reason"))
        if not item.get("active", True) and not is_link_issue:
            continue
        is_active = bool(item.get("active", True)) and not is_link_issue
        task_dir = _task_dir_from_item(item)
        media_files = _existing_media_files(item, task_dir)
        asset_files = [
            str(path)
            for path in (_collect_asset_files_under(task_dir) if task_dir is not None else [])
            if path.suffix.lower() not in VIDEO_MEDIA_EXTENSIONS
        ]
        if task_dir is not None and progress_store.recover_watch_state_from_log(item, task_dir):
            changed = True
        # 时序（错一步就等于白修）：必须在 recover_watch_state_from_log 之后 —— watch_log.json
        # 里还留着 duration_seconds=1200 的旧事件，恢复逻辑按 max() 合并会把 41 抬回 1200；
        # 也必须在下面重算 watch_summary 之前 —— 否则学生要退出重进才看到修好的比例。
        # D1/D2/D5：条件触发——只有解析出真实声明片长才动手；分母未知就如实标
        # duration_unknown，不猜、不回落 watch_required_seconds（门槛）。
        declared, duration_unknown, duration_source = _d1_duration_resolution(item, declared_by_url)
        if declared:
            try:
                repair_changes.extend(
                    repair_durations.repair_item_watch_durations(item, declared, video_id=str(video_id))
                )
            except Exception as exc:  # noqa: BLE001 - 单卡修失败跳过，不能连累其它卡
                write_guard.note_warning(f"观看时长自愈失败，已跳过该卡（{video_id}）：{exc}")
        if item.get("files") != media_files:
            item["files"] = media_files
            changed = True
        if item.get("asset_files") != asset_files:
            item["asset_files"] = asset_files
            changed = True
        watch_summary = progress_store.watch_summary(item)
        if item.get("watch_summary") != watch_summary:
            item["watch_summary"] = watch_summary
            changed = True
        day_key = str(item.get("day_key") or video_items.LEARNING_UNDATED_DAY_KEY)
        day_label = str(item.get("day_label") or video_items.day_label(day_key))
        items.append(
            {
                "id": video_id,
                "markdown_path": str(markdown_path),
                "index": int(item.get("index") or 0),
                "url": item.get("url", ""),
                "title": item.get("title", "") or f"视频 {item.get('index', '')}",
                "day_key": day_key,
                "day_label": day_label,
                "active": is_active,
                "completed": bool(item.get("completed")),
                "files": media_files,
                "asset_files": asset_files,
                "task_dir": item.get("task_dir", ""),
                "video_number": int(item.get("video_number") or item.get("index") or 0),
                "watch_summary": watch_summary,
                "homework_status": item.get("homework_status", "not_started"),
                "homework_updated_at": item.get("homework_updated_at", ""),
                "homework_files": item.get("homework_files", {}),
                "inactive_reason": item.get("inactive_reason", ""),
                "inactive_detail": item.get("inactive_detail", ""),
                "inactive_suggestion": item.get("inactive_suggestion", ""),
                "no_video": bool(item.get("no_video")),
                "video_duration_seconds": int(item.get("video_duration_seconds") or 0),
                # 声明片长单列一份：学生端要能一眼看出「这张卡到底知不知道多长」。
                # 0 就是缺失（既没有 md 声明、也没探到本地文件），不是「0 秒」。
                "declared_seconds": int(declared or 0),
                # D2：分母未知与「0 秒片长」是两回事；未知绝不写 0、绝不回落 required。
                "duration_unknown": bool(duration_unknown),
                "duration_source": str(duration_source),
                # 与体检 _check_durations 同口径：没有链接的卡没有「片长」这个概念，
                # 不计入缺失（否则视图会比体检多 1）；卡上声明字段也算已知片长。
                "duration_missing": bool(
                    str(item.get("url") or "").strip()
                    and not item.get("no_video")
                    and not int(declared or 0)
                    and not int(item.get("declared_seconds") or item.get("declared_video_duration_seconds") or 0)
                    and not int(item.get("video_duration_seconds") or 0)
                ),
                "watch_required_seconds": int(item.get("watch_required_seconds") or 0),
                "task_tier": str(item.get("task_tier") or ""),
                "estimated_task_minutes": int(item.get("estimated_task_minutes") or 0),
                "answer_window_minutes": int(item.get("answer_window_minutes") or 0),
                # 下载失败计数必须出现在视图里：挑「这批要下哪几条」用的是这份视图，
                # 视图不带这三个字段，反复失败的那条就永远不会被停掉 —— 现场
                # 「第 63 条一直在下、整批永远结束不了」就是这么来的。
                "download_failed_attempts": int(item.get("download_failed_attempts") or 0),
                "download_last_error": str(item.get("download_last_error") or ""),
                "download_last_failed_at": str(item.get("download_last_failed_at") or ""),
            }
        )
    items.sort(key=lambda item: item["index"])
    repair_persisted = True
    if repair_changes:
        # 必须在调用方 save_progress 之前落盘：save_progress 同样按 max() 合并磁盘旧值，
        # 磁盘不改的话一次保存就把 1200 复活。
        try:
            repair_durations.patch_course_changes(LEARNING_PROGRESS_PATH, course_key, repair_changes)
            changed = True
        except Exception as exc:  # noqa: BLE001 - 回写失败绝不能让学生打不开课程
            # 回写失败时磁盘仍是 1200，而内存已被自愈改成 41：此时若让调用方
            # save_progress，它按 max() 合并会把 1200 复活、覆盖掉内存里修好的值。
            # 所以标记「本次修复未落盘」，并在返回前撤销 changed，让学生下次开课时
            # 再触发一次自愈——宁可这次不持久化，也不能把脏值写回磁盘。
            repair_persisted = False
            write_guard.note_warning(f"观看时长自愈回写失败，已跳过（本次仍按修复后的值展示）：{exc}")

    for item in items:
        if not item.get("active", True):
            continue
        day_key = str(item.get("day_key") or video_items.LEARNING_UNDATED_DAY_KEY)
        day = days.setdefault(
            day_key,
            {
                "key": day_key,
                "label": item.get("day_label") or video_items.day_label(day_key),
                "total_count": 0,
                "completed_count": 0,
            },
        )
        day["total_count"] += 1
        if item.get("completed"):
            day["completed_count"] += 1

    active_items = [item for item in items if item.get("active", True)]
    video_items_count = sum(1 for item in active_items if not item.get("no_video"))
    no_video_task = bool(active_items) and video_items_count == 0
    completed_count = sum(1 for item in active_items if item["completed"])
    total_count = len(active_items)
    # 片长缺失是自查判定失效的头号根因（声明 0 → 分母回退 1200 → 学生永远到不了
    # 阈值），必须让界面能看见、能一键补，而不是只在报告里出现一次。
    duration_missing_ids = [
        str(item["id"]) for item in active_items if item.get("duration_missing")
    ]
    download_dir = str(_download_dir_for_course(markdown_path, course, course_key=course_key))
    view = {
        "key": course_key,
        "markdown_path": str(markdown_path),
        "content_key": course.get("content_key") or runtime_utils.learning_course_content_key(markdown_path, submission_store.file_sha256),
        "restored_from_course_key": course.get("restored_from_course_key", ""),
        # 换文件名/换课程册后自动接续旧进度时，这里给界面一句可展示的说明；
        # 没认领过就是空串，前端不必判断。
        "adopted_from": course.get("adopted_from", ""),
        "adoption_notice": course_adoption.adoption_notice(course),
        "title": course.get("title", markdown_path.stem),
        "download_dir": download_dir,
        "task_config": task_config,
        "task_config_runtime_source": task_config.get("_runtime_task_config_source", ""),
        "task_config_path": str(runtime_context.task_config_path_for_markdown(markdown_path)),
        "items": items,
        "cleanup_protected_urls": cleanup_protected_urls,
        "days": sorted(days.values(), key=lambda day: _day_sort_value(str(day["key"]))),
        "completed_count": completed_count,
        "total_count": total_count,
        "video_count": video_items_count,
        "no_video_task": no_video_task,
        "percent": int(completed_count / total_count * 100) if total_count else 0,
        # ---- 数据完整度（界面据此提示「重新解析 / 补片长」）----
        "duration_missing_count": len(duration_missing_ids),
        "duration_missing_item_ids": duration_missing_ids[:200],
        "task_config_missing": not bool((task_config or {}).get("video_tasks")),
        # 旧绝对路径（别的用户名/别的机器）先重映射到本机 user_data，再判存在。
        "markdown_missing": not path_context.locate_markdown(markdown_path).exists(),
        # 权威进度（第几个 / 共几个）：与首页同源，避免两处各算一套。
        "authority": progress_authority.course_progress_authority({"items": items}),
    }
    # 自愈回写失败时，内存已修、磁盘未修，二者不一致；此时任何 save_progress 都会
    # 用磁盘 1200 覆盖内存 41。撤销 changed，让调用方跳过本次 save，下次开课再自愈。
    if not repair_persisted and repair_changes:
        changed = False
    return view, changed


def get_learning_course(markdown_path: Path, *, sync: bool = True) -> dict[str, Any]:
    markdown_path = markdown_path.resolve()
    if not markdown_path.is_file():
        # G1（P11）：与 load_task_config 同一口径。记录里的路径指向旧用户
        # 目录时，先归一化到真实文件，后面的 content_key 认领、
        # _ensure_content_matches 才能按真实文件算；找不到时保持原路径。
        markdown_path = path_context.locate_markdown(markdown_path)
    markdown_migrated = False
    try:
        progress, course, course_key = _course_from_progress(markdown_path)
    except KeyError:
        task_config = runtime_context.load_task_config(markdown_path)
        progress, course, course_key = _ensure_course_progress(markdown_path, task_config)
    # G1（P11）：记录里的 markdown_path 若仍指向旧机器/旧用户目录，但定位
    # 到的真实文件正文摘要与课程 content_key 一致，说明是同一份 md 换了
    # 位置：只改路径字段，items/completed 一行不动。必须放在
    # _ensure_content_matches 之前，否则它会因路径不一致直接判「需要重新
    # 同步」。摘要对不上时绝不迁移（同名不同内容的文件不能认错）。
    recorded = str(course.get("markdown_path") or "")
    if recorded and recorded != str(markdown_path):
        expected = runtime_utils.learning_course_content_key(markdown_path, submission_store.file_sha256)
        if str(course.get("content_key") or "") == expected:
            course["markdown_path"] = str(markdown_path)
            course["updated_at"] = runtime_utils.now_text()
            markdown_migrated = True
    try:
        task_config = runtime_context.load_task_config(markdown_path)
        _ensure_content_matches(markdown_path, course)
    except Exception:
        recovered_config = _task_config_from_progress_course(course)
        if recovered_config is None:
            raise
        task_config = runtime_context.restore_task_config_from_progress(markdown_path, recovered_config)
    protected_changed = _protect_cleanup_items(course)
    cleanup_errors = _recover_pending_cleanups(markdown_path, progress, course)
    if cleanup_errors:
        protected_changed = True
    if sync:
        try:
            if _sync_course_structure(markdown_path, course, course_key, task_config):
                course["updated_at"] = runtime_utils.now_text()
        except Exception as exc:
            if not cleanup_errors:
                raise
            cleanup_errors.append(f"清理恢复后的课程目录同步失败：{exc}")
        if protected_changed:
            course["updated_at"] = runtime_utils.now_text()
        try:
            progress_io.save_progress(LEARNING_PROGRESS_PATH, progress)
        except Exception as exc:
            if not cleanup_errors:
                raise
            cleanup_errors.append(f"清理恢复后的课程状态保存失败：{exc}")
    view, changed = _build_course_view(markdown_path, course, course_key, task_config)
    if cleanup_errors:
        view["local_data_cleanup_errors"] = cleanup_errors
    # G1（P11）：播放页走 sync=False，不进上面的保存分支；路径迁移后必须
    # 在这里落盘，否则下次打开还是旧路径。
    if changed or protected_changed or markdown_migrated:
        try:
            progress_io.save_progress(LEARNING_PROGRESS_PATH, progress)
        except Exception as exc:
            if not cleanup_errors:
                raise
            cleanup_errors.append(f"课程视图状态保存失败：{exc}")
            view["local_data_cleanup_errors"] = cleanup_errors
    return view
