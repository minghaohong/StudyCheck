from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from learning import course_adoption, progress_io, video_items
from services import douyin_service, video_service
from storage import runtime_utils
from workflows import course_view


LogCallback = Callable[[str], None]
ProgressCallback = Callable[[str], None]


def _cleanup_day_key(day_key: str | None) -> str:
    normalized = video_items.day_key(day_key, safe_filename=runtime_utils.safe_filename)
    if normalized == video_items.LEARNING_ALL_DAYS_KEY or re.fullmatch(r"day\d{2,3}", normalized) is None:
        return ""
    return normalized


def validate_markdown_for_download(path: Path) -> None:
    if not path.exists():
        raise FileNotFoundError(f"md 文件不存在：{path}")
    if not path.is_file() or path.suffix.lower() not in {".md", ".markdown"}:
        raise ValueError("请选择 .md 或 .markdown 文件。")


def validate_cookie_file(cookie_mode: str, cookies_file: str) -> None:
    if cookie_mode != "file":
        return
    if not cookies_file:
        raise ValueError("请先选择登录信息文件。")
    if not Path(cookies_file).exists():
        raise FileNotFoundError(f"登录信息文件不存在：{cookies_file}")


def browser_process_names(cookie_mode: str) -> tuple[str, ...]:
    if cookie_mode == "edge":
        return ("msedge.exe",)
    if cookie_mode == "chrome":
        return ("chrome.exe",)
    return ()


def count_running_processes(process_names: tuple[str, ...], log_callback: LogCallback | None = None) -> int:
    if not process_names or os.name != "nt":
        return 0
    try:
        completed = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
            timeout=8,
        )
        output = completed.stdout.lower()
        return sum(output.count(f'"{name.lower()}"') for name in process_names)
    except Exception as exc:
        if log_callback is not None:
            log_callback(f"检测浏览器进程失败：{exc}")
        return 0


def kill_browser_processes(process_names: tuple[str, ...]) -> None:
    if not process_names or os.name != "nt":
        return
    for name in process_names:
        subprocess.run(
            ["taskkill", "/IM", name, "/F"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
            timeout=10,
        )


def preflight(context: dict[str, Any], log_callback: LogCallback | None = None) -> dict[str, Any]:
    """Run download checks that do not need UI access."""
    result: dict[str, Any] = {"ok": True, "context": context}
    try:
        result["storage_info"] = video_service.downloads_dir_info(str(context.get("storage_dir") or "") or None)
        markdown_path = Path(str(context.get("path") or ""))
        day_key = str(context.get("day_key") or video_items.LEARNING_ALL_DAYS_KEY)
        cookie_mode = str(context.get("cookie_mode") or "")
        cookies_file = str(context.get("cookies_file") or "")
        markdown_video_items = course_view.effective_video_items(markdown_path)
        try:
            course = course_view.get_learning_course(markdown_path, sync=False)
        except Exception as exc:
            if log_callback is not None:
                log_callback(f"下载前暂时无法读取已清理链接保护状态，将在正式下载时再次校验：{exc}")
        else:
            markdown_video_items = video_service.filter_cleanup_protected_video_items(course, markdown_video_items)
            markdown_video_items = video_service.pending_download_items(markdown_path, course, markdown_video_items, day_key)
        normalized_day = video_items.day_key(day_key, safe_filename=runtime_utils.safe_filename)
        if normalized_day != video_items.LEARNING_ALL_DAYS_KEY:
            markdown_video_items = [
                item
                for item in markdown_video_items
                if video_items.day_key(item.get("day_key"), safe_filename=runtime_utils.safe_filename) == normalized_day
            ]
        douyin_links = [str(item.get("url") or "") for item in markdown_video_items if video_service.is_douyin_url(str(item.get("url") or ""))]
        result["douyin_link_count"] = len(douyin_links)
        if douyin_links:
            cookies_file_path = Path(cookies_file).expanduser().resolve() if cookie_mode == "file" and cookies_file else None
            cookie_info = video_service.load_douyin_cookie_dict_with_source(cookies_file_path, "", try_common_browsers=False)
            cookies = cookie_info.get("cookies") if isinstance(cookie_info.get("cookies"), dict) else {}
            valid_cookies, missing_cookies = video_service.validate_douyin_cookies(cookies)
            if not valid_cookies and not cookies_file_path and cookie_mode in {"edge", "chrome"}:
                browser_names = browser_process_names(cookie_mode)
                browser_count = count_running_processes(browser_names, log_callback)
                if browser_count > 0:
                    result["process_names"] = browser_names
                    result["browser_retry_reason"] = "视频平台登录信息被浏览器占用，关闭浏览器后可以重新读取。"
                else:
                    cookie_info = video_service.load_douyin_cookie_dict_with_source(
                        None,
                        cookie_mode,
                        try_common_browsers=False,
                    )
                    cookies = cookie_info.get("cookies") if isinstance(cookie_info.get("cookies"), dict) else {}
                    valid_cookies, missing_cookies = video_service.validate_douyin_cookies(cookies)
            result["douyin_cookie_ok"] = valid_cookies
            result["douyin_cookie_missing"] = missing_cookies
            result["douyin_cookie_source"] = str(cookie_info.get("source") or cookies_file_path or douyin_service.DOUYIN_COOKIES_PATH)
            result["douyin_cookie_errors"] = list(cookie_info.get("errors") or [])
            result["douyin_cookie_live_ok"] = False
            result["douyin_unavailable_results"] = []
            if valid_cookies:
                failed_ready_results: list[dict[str, Any]] = []
                for link in douyin_links:
                    ready = video_service.verify_douyin_download_ready(link, cookies)
                    if ready.get("non_video_direct_link"):
                        continue
                    if video_service.is_non_retryable_video_inactive_reason(ready.get("failure_reason")):
                        result["douyin_unavailable_results"].append({**ready, "url": link})
                        continue
                    if ready.get("ok"):
                        result["douyin_cookie_live_result"] = ready
                        result["douyin_cookie_live_ok"] = True
                        break
                    failed_ready_results.append(ready)
                if not result["douyin_cookie_live_ok"] and not failed_ready_results and result["douyin_unavailable_results"]:
                    result["douyin_cookie_live_ok"] = True
                    result["douyin_all_links_unavailable"] = True
                elif not result["douyin_cookie_live_ok"] and failed_ready_results:
                    non_refreshable_result = next(
                        (item for item in failed_ready_results if not item.get("needs_cookie_refresh")),
                        None,
                    )
                    result["douyin_cookie_live_result"] = non_refreshable_result or failed_ready_results[0]
                    result["douyin_cookie_ok"] = False
                    for ready in failed_ready_results:
                        result["douyin_cookie_errors"].append(
                            str(ready.get("detail") or ready.get("error") or "抖音登录状态无法获取视频详情。")
                        )
                    if all(item.get("needs_cookie_refresh") for item in failed_ready_results):
                        result["force_cookie_capture"] = True
                    else:
                        result["douyin_cookie_not_refreshable"] = True
            if not valid_cookies and cookie_mode != "file":
                error_text = "\n".join(str(item) for item in result["douyin_cookie_errors"])
                retry_processes: list[str] = []
                if "edge:" in error_text and ("cookie database" in error_text.lower() or "could not copy" in error_text.lower()):
                    retry_processes.append("msedge.exe")
                if "chrome:" in error_text and ("cookie database" in error_text.lower() or "could not copy" in error_text.lower()):
                    retry_processes.append("chrome.exe")
                if retry_processes:
                    result["process_names"] = tuple(retry_processes)
                    result["browser_retry_reason"] = "视频平台登录信息被浏览器占用，关闭浏览器后可以重新读取。"
        process_names = tuple(result.get("process_names") or browser_process_names(str(context.get("cookie_mode") or "")))
        result["process_names"] = process_names
        result["running_count"] = count_running_processes(process_names, log_callback)
    except Exception as exc:
        result = {"ok": False, "context": context, "error": str(exc)}
    return result


def close_browser_then_check(
    context: dict[str, Any],
    process_names: tuple[str, ...],
    browser_label: str,
    log_callback: LogCallback | None = None,
) -> dict[str, Any]:
    try:
        kill_browser_processes(process_names)
        time.sleep(1.5)
        remaining = count_running_processes(process_names, log_callback)
        return {"ok": True, "context": context, "browser_label": browser_label, "remaining": remaining}
    except Exception as exc:
        return {"ok": False, "context": context, "browser_label": browser_label, "error": str(exc)}


def download_learning_videos(
    markdown_path: Path,
    day_key: str,
    cookie_mode: str,
    cookies_file: str,
    download_douyin: bool = True,
    progress_callback: ProgressCallback | None = None,
    only_urls: list[str] | None = None,
    force_redownload: bool = False,
) -> dict[str, Any]:
    """Download Bilibili/Douyin videos for the selected learning scope.

    ``only_urls`` / ``force_redownload`` 是给「单卡下载」和「没声音/坏文件强制重下」
    用的，默认关闭，行为与整批下载完全一致。
    """
    browser_cookie_mode = "" if cookie_mode == "file" else cookie_mode
    course = course_view.get_learning_course(markdown_path, sync=True)
    # 下载范围必须与导入/首页同源：课程册只下 task_config.video_tasks 里的必学卡，
    # 不能再按 md 原文重新扫链接（V10 实测会多出目录/候选的 12 条）。
    markdown_video_items = course_view.effective_video_items(markdown_path, course.get("task_config"))
    markdown_video_items = video_service.filter_cleanup_protected_video_items(course, markdown_video_items)
    result = video_service.download_learning_videos(
        markdown_path,
        course=course,
        markdown_video_items=markdown_video_items,
        day_key=day_key,
        cookies_from_browser=browser_cookie_mode,
        cookies_file=cookies_file,
        download_douyin=download_douyin,
        progress_callback=progress_callback,
        only_urls=only_urls,
        force_redownload=force_redownload,
    )
    record_learning_download_results(markdown_path, result)
    return result


def record_learning_download_results(markdown_path: Path, download_result: dict[str, Any]) -> dict[str, Any]:
    markdown_path = Path(markdown_path).resolve()
    course_view.get_learning_course(markdown_path, sync=True)
    progress = progress_io.load_progress(course_view.LEARNING_PROGRESS_PATH)
    courses = progress.get("courses") if isinstance(progress.get("courses"), dict) else {}
    course_key = course_adoption.resolve_course_key(courses, markdown_path)
    course = courses.get(course_key) if isinstance(courses, dict) else None
    if not isinstance(course, dict):
        return course_view.get_learning_course(markdown_path, sync=True)
    items = course.setdefault("items", {})
    if not isinstance(items, dict):
        items = {}
        course["items"] = items

    for result in download_result.get("results", []):
        url = str(result.get("url") or "")
        if not url:
            continue
        video_id = runtime_utils.learning_video_id(url)
        existing_item = items.get(video_id)
        if isinstance(existing_item, dict) and video_service.is_cleanup_protected_learning_item(existing_item):
            continue
        item = items.setdefault(video_id, {"url": url, "completed": False, "files": []})
        if not isinstance(item, dict):
            continue
        if result.get("inactive"):
            item["active"] = False
            item["inactive_reason"] = str(result.get("skip_reason") or "inactive")
            item["inactive_detail"] = str(result.get("detail") or result.get("error") or "")
            item["inactive_suggestion"] = str(result.get("suggestion") or "")
            continue
        item["active"] = True
        item.pop("inactive_reason", None)
        item.pop("inactive_detail", None)
        item.pop("inactive_suggestion", None)
        for key in ("title", "day_key", "day_label", "task_dir"):
            if result.get(key):
                item[key] = result.get(key)
        result_files = list(result.get("files", []))
        # 失败次数必须落盘：批处理是按「有没有本地文件」挑待下载项的，失败不计数，
        # 同一条就会每批都被重新挑中 —— 现场「第 63 条一直下不下来，界面一直在下」。
        if result.get("error") and not result_files:
            try:
                attempts = int(float(item.get("download_failed_attempts") or 0)) + 1
            except (TypeError, ValueError):
                attempts = 1
            item["download_failed_attempts"] = attempts
            item["download_last_error"] = str(result.get("error") or "")[:300]
            item["download_last_failed_at"] = runtime_utils.now_text()
        elif result_files:
            # 成功一次就把失败计数清零：偶发网络问题不该永久挂着。
            item["download_failed_attempts"] = 0
            item.pop("download_last_error", None)
            item.pop("download_last_failed_at", None)
        existing_files = item.setdefault("files", [])
        if not isinstance(existing_files, list):
            existing_files = []
            item["files"] = existing_files
        for file_path in result_files:
            if file_path and file_path not in existing_files:
                existing_files.append(file_path)

    course["updated_at"] = runtime_utils.now_text()
    progress_io.save_progress(course_view.LEARNING_PROGRESS_PATH, progress)
    return course_view.get_learning_course(markdown_path, sync=True)


def delete_learning_course_videos(markdown_path: Path, day_key: str | None = None) -> dict[str, Any]:
    normalized_day = _cleanup_day_key(day_key)
    if not normalized_day:
        return {"ok": False, "error": video_service.CLEANUP_CONCRETE_DAY_ERROR}

    markdown_path = Path(markdown_path).resolve()
    if not markdown_path.exists():
        return {"ok": False, "error": f"md 文件不存在：{markdown_path}"}
    progress_path = course_view.LEARNING_PROGRESS_PATH
    progress = progress_io.load_progress(progress_path)
    courses = progress.get("courses") if isinstance(progress.get("courses"), dict) else {}
    course_key = course_adoption.resolve_course_key(courses, markdown_path)
    progress_course = courses.get(course_key) if isinstance(courses, dict) else None
    progress_items = progress_course.get("items") if isinstance(progress_course, dict) else None
    if not isinstance(progress_items, dict):
        return {"ok": False, "error": "找不到对应学习进度，未开始本地作业数据清理。"}
    if not course_view._items_for_cleanup_day(progress_course, normalized_day):
        return {"ok": False, "error": video_service.cleanup_day_not_found_error(normalized_day)}

    requested_at = runtime_utils.now_text()
    course_view._mark_cleanup_pending(progress_course, normalized_day, requested_at)
    try:
        progress_io.save_progress(progress_path, progress)
    except Exception as exc:
        return {"ok": False, "error": f"本地作业数据清理意图保存失败，未删除任何文件：{exc}"}

    result = video_service.delete_learning_course_videos(
        markdown_path,
        course=progress_course,
        day_key=normalized_day,
    )
    if not result.get("ok"):
        cleanup_error = str(result.get("error") or "; ".join(str(error) for error in result.get("errors", [])) or "目录删除失败")
        course_view._set_cleanup_error(progress_course, normalized_day, cleanup_error)
        try:
            progress_io.save_progress(progress_path, progress)
        except Exception:
            pass
        return {**result, "ok": False, "error": cleanup_error}

    course_view._finalize_cleanup(progress_course, normalized_day, runtime_utils.now_text())
    try:
        progress_io.save_progress(progress_path, progress)
    except Exception as exc:
        return {
            **result,
            "ok": False,
            "error": f"本地目录已删除，但最终清理状态保存失败：{exc}",
            "progress_updated": False,
        }

    result["progress_updated"] = True
    return result
