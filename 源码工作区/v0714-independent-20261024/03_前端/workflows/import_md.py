from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from learning import course_adoption, md_parser, progress_io, task_store, video_items
from services import video_service
from storage import path_context, runtime_utils, submission_store
from workflows import course_view, runtime_context


MARKDOWN_SUFFIXES = {".md", ".markdown"}
LEARNING_TASK_CONFIG_NAME = "task_config.json"
LEARNING_REVIEW_REQUIREMENTS_NAME = "review_requirements.md"
LEARNING_TASK_CONFIG_SOURCE_POLICY = "md-codex-explicit-v3"
LEARNING_PROGRESS_PATH = runtime_context.DATA_DIR / "learning_progress.json"
LEARNING_TASK_CONFIG_DIR = runtime_context.LEARNING_TASK_CONFIG_DIR


def task_store_context() -> task_store.TaskStoreContext:
    return task_store.TaskStoreContext(
        downloads_dir=video_service.downloads_dir(),
        task_config_dir=LEARNING_TASK_CONFIG_DIR,
        task_config_name=LEARNING_TASK_CONFIG_NAME,
        review_requirements_name=LEARNING_REVIEW_REQUIREMENTS_NAME,
        safe_filename=runtime_utils.safe_filename,
        learning_course_key=runtime_utils.learning_course_key,
        learning_course_content_key=lambda path: runtime_utils.learning_course_content_key(path, submission_store.file_sha256),
        now_text=runtime_utils.now_text,
        format_requirement_item=lambda entry, primary_key: "",
        learning_task_requirements_from_config=lambda config: {},
        load_valid_task_config_cache=lambda markdown_path, config_path: None,
    )


def validate_markdown_path(path: Path) -> None:
    """Validate the user-selected learning task markdown file."""
    if not path.exists():
        raise FileNotFoundError(f"md 文件不存在：{path}")
    if not path.is_file() or path.suffix.lower() not in MARKDOWN_SUFFIXES:
        raise ValueError("请选择 .md 或 .markdown 文件。")


def restore_last_markdown_path(state: dict[str, Any]) -> Path | None:
    """Find the most recent valid markdown task without returning a bare '.' path.

    判定统一走 :func:`path_context.locate_markdown`：换机器、换用户名存下的旧
    绝对路径先按 user_data 结构接回本机，再按文件名在 ``imports/`` 兜底。
    以前直接 ``Path(text).exists()``，路径一漂移首页就报「原文件不在原位置」。
    """
    learning_md_text = str(state.get("learning_md_path") or "").strip()
    if learning_md_text and learning_md_text not in {".", "./", ".\\"}:
        candidate = path_context.locate_markdown(learning_md_text)
        if candidate.is_file() and candidate.suffix.lower() in MARKDOWN_SUFFIXES:
            return candidate

    progress = progress_io.load_progress(LEARNING_PROGRESS_PATH)
    courses = progress.get("courses", {}) if isinstance(progress, dict) else {}
    sorted_courses = sorted(
        (course for course in courses.values() if isinstance(course, dict)),
        key=lambda course: str(course.get("updated_at") or ""),
        reverse=True,
    )
    for course in sorted_courses:
        candidate_text = str(course.get("markdown_path") or "").strip()
        if not candidate_text:
            continue
        candidate = path_context.locate_markdown(candidate_text)
        if candidate.is_file() and candidate.suffix.lower() in MARKDOWN_SUFFIXES:
            return candidate
    return None


def repoint_same_content_courses(
    courses: dict[str, Any],
    content_key: str,
    new_path: Path,
    *,
    current_key: str = "",
) -> int:
    """同一份内容换了位置重新导入时，把还指向旧路径的课程记录一起改过来。

    现场（2026-11-20）：C 盘装不下，学生把任务 md 挪到 D 盘重新导入，
    旧记录仍指向 C 盘那个已经不存在的路径，首页照样报「源文件已不在原位置」，
    看起来像"导入失败"，其实只是记录没跟着搬家。

    判定只用 ``content_key``：内容哈希相同才算同一份任务，绝不按文件名猜
    —— 两门课可能同名，指向错了会把别人的答案带进来。
    旧文件仍然存在时不动它：学生可能真的想保留两份。
    """
    if not content_key:
        return 0
    moved = 0
    for key, course in (courses or {}).items():
        if key == current_key or not isinstance(course, dict):
            continue
        if str(course.get("content_key") or "") != content_key:
            continue
        old_text = str(course.get("markdown_path") or "").strip()
        # 只看「记录指向的位置」本身能不能读到：不按文件名兜底到 imports，
        # 因为刚导入的那份就在 imports 里，兜底会把旧记录也判成"还活着"。
        if old_text and path_context.normalize_runtime_path(old_text).is_file():
            continue
        course["markdown_path"] = str(new_path)
        course["updated_at"] = runtime_utils.now_text()
        moved += 1
    return moved


def load_message(path: Path) -> str:
    """Return the user-facing status for cache reuse vs. Codex parsing."""
    try:
        expected_content_key = runtime_utils.learning_course_content_key(path, submission_store.file_sha256)
        has_invalid_cache = False
        ctx = task_store_context()
        config_paths = [
            task_store.task_config_path_for_markdown(ctx, path),
            task_store.task_config_sidecar_path_for_markdown(ctx, path),
        ]
        for config_path in config_paths:
            if not config_path.exists():
                continue
            try:
                raw = json.loads(config_path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    continue
                if raw.get("source_policy") != LEARNING_TASK_CONFIG_SOURCE_POLICY:
                    has_invalid_cache = True
                    continue
                if str(raw.get("source_content_key") or "") != expected_content_key:
                    has_invalid_cache = True
                    continue
            except Exception:
                continue
            return "正在读取已有 Codex 解析结果..."
        if has_invalid_cache:
            return "md 内容已变化，正在调用 Codex 重新解析..."
    except Exception:
        pass
    return "正在调用 Codex 解析 md，首次导入可能需要几十秒到几分钟..."


def _ensure_course_progress_from_config(path: Path, task_config: dict[str, Any]) -> bool:
    path = path.resolve()
    progress = progress_io.load_progress(LEARNING_PROGRESS_PATH)
    courses = progress.setdefault("courses", {})
    if not isinstance(courses, dict):
        progress["courses"] = {}
        courses = progress["courses"]

    course_key = runtime_utils.learning_course_key(path)
    content_key = runtime_utils.learning_course_content_key(path, submission_store.file_sha256)
    # content_key 含文件名、course_key 含绝对路径哈希，改名/换目录后两者都变 →
    # 新建课程、进度清零。用与路径/文件名无关的末段摘要认领已有课程并复用其
    # course_key，让导入 / 加载 / 同步三条路径走同一个 key（公共函数在 course_adoption）。
    course_key = course_adoption.reuse_course_key_by_content(
        courses, course_key=course_key, content_key=content_key
    )
    replaced_content = course_adoption.archive_replaced_course(
        courses, course_key, content_key, runtime_utils.now_text()
    )
    course = courses.get(course_key)
    created = False
    # 「完整课程册」的 task_config 自带逐卡视频任务（video_tasks）；单卡 md 仍从原文提取。
    # 统一走 course_view.effective_video_items，保证导入/首页/下载用同一份任务源。
    video_entries = course_view.effective_video_items(path, task_config)
    if not isinstance(course, dict):
        directory_name = course_key
        if replaced_content:
            # 旧 task JSON 和视频仍在旧目录；新 MD 的同 URL 作业卡也必须物理隔离。
            directory_name = f"{course_key}_{runtime_utils.short_hash(content_key)}"
        default_download_dir = str(video_service.downloads_dir() / directory_name)
        # 重新导入一份改了名的 md（或换新版课程册）会得到新的 course_key，
        # 若不认领旧课程，学生看到的就是「进度清零」。见 learning/course_adoption.py。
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
            new_markdown_path=str(path),
            new_title=str(task_config.get("course_title") or path.stem),
        )
        course = {
            "markdown_path": str(path),
            "content_key": content_key,
            "title": str(task_config.get("course_title") or path.stem),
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
        created = True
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
            new_markdown_path=str(path),
            new_title=str(task_config.get("course_title") or path.stem),
        )

    course["markdown_path"] = str(path)
    course["content_key"] = content_key
    course["title"] = str(task_config.get("course_title") or path.stem)
    course["task_config"] = {key: value for key, value in task_config.items() if not str(key).startswith("_runtime_")}
    course.setdefault("download_dir", str(video_service.downloads_dir() / runtime_utils.learning_course_key(path)))
    items = course.setdefault("items", {})
    if not isinstance(items, dict):
        items = {}
        course["items"] = items

    active_ids: set[str] = set()
    for index, video_item in enumerate(video_entries, start=1):
        url = str(video_item.get("url") or "")
        video_id = runtime_utils.learning_video_id(url)
        active_ids.add(video_id)
        item = items.setdefault(video_id, {})
        item.setdefault("completed", False)
        item.setdefault("files", [])
        item["index"] = index
        item["url"] = url
        item["day_key"] = str(video_item.get("day_key") or "undated")
        item["day_label"] = str(video_item.get("day_label") or "")
        detected_title = str(video_item.get("title") or f"视频 {index}")
        current_title = str(item.get("title") or "")
        if not current_title or current_title.startswith(("视频 ", "Video ")):
            item["title"] = detected_title
        item["video_number"] = int(video_item.get("video_number") or index)
        # 时长与门槛必须落到课程项里：播放器判定看的是 item，不是 task_config。
        # 新解析器给出空值时必须**清掉**旧值：以前只在有新值时才覆盖，
        # 于是老数据里那条 0 / 1200 的脏门槛会一直留着，重新导入也修不好。
        for time_key in (
            "video_duration_seconds",
            "watch_required_seconds",
            "task_tier",
            "estimated_task_minutes",
            "answer_window_minutes",
        ):
            value = video_item.get(time_key)
            if value in (None, "", 0):
                item.pop(time_key, None)
            else:
                item[time_key] = value
        if item.get("local_data_cleanup_pending") is True or (
            item.get("local_data_cleaned") is True and item.get("submission_status") == "submitted"
        ):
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
        no_video_id = runtime_utils.learning_video_id(
            f"studycheck://no-video/{runtime_utils.learning_course_key(path)}"
        )
        item = items.setdefault(no_video_id, {})
        item.update(
            {
                "index": 1,
                "url": "",
                "day_key": video_items.LEARNING_UNDATED_DAY_KEY,
                "day_label": "无视频任务",
                "title": str(task_config.get("course_title") or path.stem),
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
    # 同一份内容换了位置重新导入（C 盘装不下挪到 D 盘）：把还指着旧路径的
    # 同内容课程记录一起改过来，否则首页仍报「源文件已不在原位置」。
    repoint_same_content_courses(
        courses, content_key, path, current_key=course_key
    )
    # 同一份 md 从不同路径导入会得到不同 course_key（key 含绝对路径哈希），
    # 课程列表因此多出好几门「同课」。按内容 sha256 把重复项移出列表，
    # 进度已由 adopt_previous_course 接续，这里只打归档标记、不删任何数据。
    course_adoption.archive_duplicate_content_courses(
        courses, keep_key=course_key, content_key=content_key, now_text=runtime_utils.now_text()
    )
    try:
        progress_io.save_progress(LEARNING_PROGRESS_PATH, progress)
    except Exception:
        if not any(
            isinstance(item, dict) and item.get("local_data_cleanup_pending") is True
            for item in items.values()
        ):
            raise
    return created


def initialize_course_from_cache(path: Path) -> dict[str, Any] | None:
    """Load a learning course only when the current markdown has a valid cache."""
    validate_markdown_path(path)
    try:
        task_config = runtime_context.load_task_config(path)
        # 旧版（v0.7.4~v0.7.7）对课程册只生成了「前 4.4% 节选」的半截配置：没有
        # video_tasks，179 张卡全被当成一天。这里让这种缓存失效，强制重新按卡片
        # 生成带分天的课程册配置，避免老用户升级后仍然「一天塞 100+ 视频」。
        if md_parser.analyze_markdown_structure(path).get("kind") == "course_archive" and not (
            task_config.get("video_tasks") or []
        ):
            return None
        _ensure_course_progress_from_config(path, task_config)
        progress = progress_io.load_progress(LEARNING_PROGRESS_PATH)
        courses = progress.get("courses") if isinstance(progress.get("courses"), dict) else {}
        course_key = runtime_utils.learning_course_key(path.resolve())
        expected_content_key = runtime_utils.learning_course_content_key(path.resolve(), submission_store.file_sha256)
        course_key = course_adoption.reuse_course_key_by_content(
            courses, course_key=course_key, content_key=expected_content_key
        )
        course = courses.get(course_key) if isinstance(courses, dict) else None
        # 缓存内容键含文件名段，改名后完整串不同但正文相同；只比末段摘要，
        # 不能因为文件名段不同就把有效缓存判失效、退回 Codex 重解析。
        if isinstance(course, dict) and course_adoption.content_digest_matches(
            str(course.get("content_key") or ""), expected_content_key
        ):
            result = course_view.get_learning_course(path, sync=True)
            result["task_config_runtime_source"] = "cache"
            _attach_import_summary(result)
            return result
    except Exception:
        return None
    return None


def _attach_import_summary(result: dict[str, Any]) -> dict[str, Any]:
    """Surface the import summary / warnings stored in the course task_config."""
    task_config = result.get("task_config") if isinstance(result.get("task_config"), dict) else {}
    summary = task_config.get("import_summary")
    if isinstance(summary, dict):
        result["import_summary"] = summary
    warnings = task_config.get("parse_warnings")
    result["import_warnings"] = [str(item) for item in warnings] if isinstance(warnings, list) else []
    return result


def initialize_course(path: Path, *, cancel_event: Any | None = None) -> dict[str, Any]:
    """Parse or load the task configuration for a learning markdown file."""
    cached_course = initialize_course_from_cache(path)
    if cached_course is not None:
        return cached_course
    from workflows import task_config_generate

    return task_config_generate.initialize_course(path, cancel_event=cancel_event)
