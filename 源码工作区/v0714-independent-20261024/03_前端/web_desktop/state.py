from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from learning import (
    day_submit_store,
    file_locator,
    first_run,
    progress_authority,
    progress_io,
    progress_store,
    repair_durations,
    video_items,
)
from storage import config_store, path_context, runtime_utils, submission_store
from services import video_service
from workflows import assignment_sync, runtime_context


def _json_object(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (FileNotFoundError, OSError, UnicodeError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _parse_stamp(value: Any) -> datetime | None:
    """把进度里的各种时间文本解析成 datetime；认不出就返回 None。

    现场同一份进度里混着三种写法：``2026-11-12 23:30:00``（本地 now_text）、
    ``2026-11-12 23:30:00.123456``（完成态时间戳）、
    ``2026-11-12T23:30:00+08:00``（云档案 ISO）。直接字符串比较时，
    空格(0x20) < ``T``(0x54)，本地时间永远「早于」云端时间，于是
    「刚自查完又被判成答案已修改」——这正是学生反馈的那个卡点。
    """
    text = str(value or "").strip()
    if not text:
        return None
    normalized = text.replace("T", " ")
    if normalized.endswith("Z"):
        normalized = normalized[:-1]
    # ISO 带时区偏移时直接按带偏移解析，比较前统一成 naive 本地时间不可靠，
    # 这里只保留到秒并丢弃偏移：两边的写入方都是本机时钟，偏移一致。
    if "+" in normalized[10:]:
        normalized = normalized.split("+", 1)[0]
    for pattern in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(normalized, pattern)
        except ValueError:
            continue
    return None


def _checked_after(checked_at: Any, saved_at: Any) -> bool:
    """「自查时间」是否不早于「作业最后保存时间」。认不出时间就按旧行为做字符串比较。"""
    checked = _parse_stamp(checked_at)
    saved = _parse_stamp(saved_at)
    if checked is not None and saved is not None:
        return checked >= saved
    return str(checked_at or "") >= str(saved_at or "")


def _self_check_status_for(raw: dict[str, Any]) -> str:
    """逐卡自查状态：本地指纹记录优先，其次用云档案带回的显式字段。

    本地 ``self_check_state/*.json`` 存了作业内容指纹，判断「改过没」最准；
    换台设备时这份文件不在，只能看进度卡上的 ``self_check_status``，
    否则学生在新电脑上会看到所有卡都「未自查」，教师端也拿不到状态。
    """
    saved_at = str(raw.get("homework_updated_at") or "")
    checked = day_submit_store._read_self_check_state(raw, {})
    if checked.get("passed") is True:
        checked_at = str(checked.get("checked_at") or "")
        return "checked" if _checked_after(checked_at, saved_at) else "stale"
    status = str(raw.get("self_check_status") or "")
    if status == "checked":
        checked_at = str(raw.get("self_check_updated_at") or "")
        return "checked" if _checked_after(checked_at, saved_at) else "stale"
    if status in ("stale", "unchecked"):
        return status
    return "unchecked"


def _course_items(course: dict[str, Any], declared_by_url: dict[str, int] | None = None, *, diagnostics: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    source = course.get("items")
    if not isinstance(source, dict):
        return []
    declared_by_url = declared_by_url or {}
    # Y02：打开课程时自动重扫下载状态。卡上记的 task_dir 是旧机器 / 旧数据目录
    # 的绝对路径（或为空）时，只扫它就认不出外部按规范布局补进来的视频——
    # 体检 _unregistered_media 能认出来，靠的就是多扫一个按当前下载根重建的
    # 规范目录。这里在快照里补同一口径：只读磁盘现态，不写进度、不删文件。
    download_dir = str(course.get("download_dir") or "").strip()
    items: list[dict[str, Any]] = []
    for item_id, raw in source.items():
        if not isinstance(raw, dict) or raw.get("active") is False:
            continue
        summary = progress_store.watch_summary(raw)
        try:
            has_video = file_locator.first_existing_video_file(raw) is not None
            if not has_video and download_dir:
                has_video = file_locator.first_existing_video_file_in_rebuilt_dir(raw, Path(download_dir)) is not None
        except Exception as exc:  # noqa: BLE001 - 单卡重扫失败只记一条，不许整页打不开
            if diagnostics is not None:
                diagnostics.setdefault("rescan_errors", []).append(
                    {"id": str(item_id), "error": f"{type(exc).__name__}: {exc}"}
                )
            has_video = False
        url_text = str(raw.get("url") or "").strip()
        # 「能在线看」必须与后端放行口径一致：``actions.open_course_item`` 只对
        # **抖音**走在线播放（套壳监控、不落盘），B 站没有在线分支。
        # 以前这里只判「有 url 且本地没文件」，于是 B 站卡也显示「在线学习」，
        # 学生一点就弹「视频尚未下载，请先使用下载功能」——
        # 现场截图（微信 2026-11-12 21:49）就是这个。
        online = bool(url_text) and not has_video and not bool(raw.get("no_video")) and video_service.is_douyin_url(url_text)
        needs_download = bool(url_text) and not has_video and not bool(raw.get("no_video")) and not online
        self_check_status = _self_check_status_for(raw)
        # 「没声音」是落盘时就定了的：下载校验只把 no_audio_stream 写进 warnings，
        # 文件本身当合格下载收下，而 local_exists 之后又永远跳过重下——
        # 不把标记暴露到界面，这条视频就永久静音（台账 7.2）。
        quality = raw.get("video_quality") if isinstance(raw.get("video_quality"), dict) else {}
        quality_warnings = [str(value) for value in (quality.get("warnings") or []) if str(value).strip()]
        audio_missing = bool(has_video) and "no_audio_stream" in quality_warnings
        declared = repair_durations.declared_seconds_for_url(declared_by_url, raw.get("url"))
        local_duration = int(float(raw.get("video_duration_seconds") or 0) or 0)
        items.append(
            {
                "id": str(item_id),
                "index": int(raw.get("index") or 0),
                "title": str(raw.get("title") or f"视频 {raw.get('index') or ''}").strip(),
                "day_key": str(raw.get("day_key") or "undated"),
                "day_label": str(raw.get("day_label") or "未分组"),
                "completed": bool(raw.get("completed")),
                "downloaded": has_video or bool(raw.get("asset_files")),
                "online": online,
                "needs_download": needs_download,
                "playback_mode": "local" if has_video else ("online" if online else ("download" if needs_download else "none")),
                "no_video": bool(raw.get("no_video")),
                "homework_status": str(raw.get("homework_status") or "not_started"),
                "self_check_status": self_check_status,
                "watch_seconds": int(float(summary.get("effective_watch_seconds") or 0)),
                "watch_ratio": max(0.0, min(float(summary.get("effective_watch_ratio") or 0), 1.0)),
                # 片长缺失要能在卡片上标出来：声明 0 会让门槛回退 1200 秒，
                # 学生看到的是「明明看完了却不动」，必须给出可解释的标记。
                "declared_seconds": declared or local_duration,
                # 与体检 _check_durations 同口径：没有链接的卡没有「片长」这个概念，
                # 不计入缺失（否则快照会比体检多 1）；卡上声明字段也算已知片长。
                "duration_missing": bool(
                    str(raw.get("url") or "").strip()
                    and not raw.get("no_video")
                    and not declared
                    and not int(float(raw.get("declared_seconds") or raw.get("declared_video_duration_seconds") or 0) or 0)
                    and local_duration <= 0
                ),
                "audio_missing": audio_missing,
                "quality_warnings": quality_warnings[:8],
            }
        )
    # 标题按自然序兜底：index 全是 0（接续/历史数据）时，纯字符串排序会把
    # 「视频 10」排到「视频 2」前面，看起来就是「md 排序乱了」。
    ordered = sorted(items, key=lambda item: (item["index"], runtime_utils.natural_sort_key(item["title"])))
    # 「第几个 / 共几个」按展示顺序编号：学生问的「这是多少个视频以内的第几个」
    # 指的就是这个数，必须与列表顺序一致，不能拿 index 充当（接续来的卡 index 常为 0）。
    position = 0
    for item in ordered:
        if item.get("no_video"):
            continue
        position += 1
        item["position"] = position
    for item in ordered:
        item["video_total"] = position
    return ordered


def _course_task_config(markdown_path: str) -> dict[str, Any]:
    """只读地取当前课程的 task_config；缺失或失效都返回空字典。

    ``snapshot()`` 是页面刷新的主路径，任何异常都不能让它整页报错——
    缺配置时界面应该显示「片长/结构未知，可重新解析」，而不是白屏。
    """
    text = str(markdown_path or "").strip()
    if not text:
        return {}
    try:
        return runtime_context.load_task_config(Path(text))
    except Exception:
        return {}


def _missing_markdown_courses(progress: dict[str, Any], current_markdown_path: str) -> list[dict[str, str]]:
    """列出「进度还在、任务源文件已经不在了」的课程。

    现场实测：113 门课里有 13 门 md 已被删或被挪走。它们不会报错，只会
    「点不开」，学生看到的是空白页面，完全不知道该怎么办。这里把名字收集起来，
    界面就能说清「哪几门课需要重新导入」，而不是一句「打开失败」。
    """
    courses = progress.get("courses")
    if not isinstance(courses, dict):
        return []
    current = str(Path(current_markdown_path).resolve(strict=False)) if current_markdown_path else ""
    missing: list[dict[str, str]] = []
    for course in courses.values():
        if not isinstance(course, dict) or course.get("archived_at"):
            continue
        raw = str(course.get("markdown_path") or "").strip()
        if not raw:
            continue
        try:
            resolved = str(Path(raw).resolve(strict=False))
        except (OSError, ValueError):
            resolved = raw
        if current and resolved == current:
            continue
        try:
            if Path(raw).is_file():
                continue
        except OSError:
            # 网络盘/已拔出的移动硬盘：当成「暂时读不到」，比整页报错好。
            pass
        missing.append({"title": str(course.get("title") or Path(raw).stem), "markdown_path": raw})
    return missing


def _latest_course(progress: dict[str, Any], preferred_path: str) -> dict[str, Any]:
    courses = progress.get("courses")
    if not isinstance(courses, dict):
        return {}
    candidates = [course for course in courses.values() if isinstance(course, dict) and not course.get("archived_at")]
    if preferred_path:
        preferred = str(Path(preferred_path).resolve(strict=False))
        for course in candidates:
            raw_path = str(course.get("markdown_path") or "").strip()
            if raw_path and str(Path(raw_path).resolve(strict=False)) == preferred:
                return course
    return max(candidates, key=lambda course: str(course.get("updated_at") or ""), default={})


def _calendar_day(value: object) -> str:
    text = str(value or "").strip()[:10]
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return ""


def _result_rows(submissions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把提交记录映射成结果卡片数据。

    单独抽出来是为了能脱离 sqlite 直接测字段语义（见
    tests/test_result_row_identity.py）：``submission_id`` 必须是**本地** id，
    否则按快照字段调撤销/重试接口会『找不到这条提交记录』。
    """
    result_rows: list[dict[str, Any]] = []
    for row in submissions[:20]:
        try:
            check = json.loads(str(row.get("self_check_json") or "{}"))
        except (TypeError, json.JSONDecodeError):
            check = {}
        try:
            cloud_receipt = json.loads(str(row.get("cloud_receipt_json") or "{}"))
        except (TypeError, json.JSONDecodeError):
            cloud_receipt = {}
        local_status = str(row.get("status") or "")
        check_status = str(check.get("status") or "")
        if not check_status:
            check_status = "passed" if check.get("passed") is True else ("failed" if local_status == "self_check_failed" else "")
        result_rows.append({
            "id": str(row.get("id") or ""),
            # 语义分离，别再混用：
            #   submission_id       —— **本地**提交 id，撤销 / 重试 / 补传接口认的就是它；
            #   cloud_submission_id —— 云端回执里的 id，只用于诊断与教师端对账。
            # 旧实现把 submission_id 写成云端回执 id，导致按快照字段调
            # /api/submission/withdraw 必然『找不到这条提交记录』。前端按钮传的
            # 一直是 row.id，所以学生侧没炸，但接口语义是错的。
            "submission_id": str(row.get("id") or ""),
            "cloud_submission_id": str(cloud_receipt.get("submission_id") or ""),
            "assignment_name": str(row.get("assignment_name") or ""),
            "learning_day_key": str(check.get("learning_day_key") or ""),
            "learning_day_label": str(check.get("learning_day_label") or ""),
            "status": local_status,
            "cloud_status": str(row.get("cloud_status") or ("submitted" if local_status == "submitted" else "")),
            "cloud_submitted_at": str(row.get("cloud_submitted_at") or ""),
            "submission_version": int(cloud_receipt.get("version") or check.get("submission_version") or 1),
            "check_status": check_status,
            "updated_at": str(row.get("updated_at") or row.get("created_at") or ""),
            "passed": check.get("passed") is True,
            "summary": str(check.get("summary") or "暂无评价摘要"),
            "grade": str(check.get("grade") or ""),
            "score": check.get("score"),
            "issues": [str(value) for value in check.get("issues") or []],
            "suggestions": [str(value) for value in check.get("suggestions") or []],
            # 旧代码读的是 ``review_report_path``，而表里根本没有这一列（真实列名是
            # ``review_upload_json_path``）→ 永远取到空串 → 结果卡片上的
            # 「打开报告目录」按钮从来没出现过。改用真实列名。
            "report_path": str(row.get("review_upload_json_path") or ""),
            # 撤销误传：界面上要能区分「已撤销」与「从没交过」，
            # 也要说清云端是否曾经收到过这一次。
            "withdrawn_at": str(row.get("withdrawn_at") or ""),
            "withdrawn_reason": str(row.get("withdrawn_reason") or ""),
            "previous_cloud_status": str(row.get("previous_cloud_status") or ""),
        })
    return result_rows


def _study_activity(items: list[dict[str, Any]], submissions: list[dict[str, Any]]) -> dict[str, Any]:
    activity: dict[str, dict[str, Any]] = {}
    for item in items:
        day = _calendar_day(item.get("day_key"))
        if not day:
            continue
        watched = max(0, int(item.get("watch_seconds") or 0))
        active = watched > 0 or item.get("homework_status") not in {"", "not_started", None}
        if not active:
            continue
        row = activity.setdefault(day, {"date": day, "watch_seconds": 0, "completed": 0, "submissions": 0})
        row["watch_seconds"] += watched
        row["completed"] += int(bool(item.get("completed")))
    for submission in submissions:
        day = _calendar_day(submission.get("updated_at") or submission.get("created_at"))
        if not day:
            continue
        row = activity.setdefault(day, {"date": day, "watch_seconds": 0, "completed": 0, "submissions": 0})
        row["submissions"] += 1
    active_days = sorted(activity)
    streak = 0
    cursor = date.today()
    active_set = set(active_days)
    if cursor.isoformat() not in active_set:
        cursor -= timedelta(days=1)
    while cursor.isoformat() in active_set:
        streak += 1
        cursor -= timedelta(days=1)
    return {"total_days": len(active_days), "streak_days": streak, "days": [activity[key] for key in active_days]}


def _download_summary(course: dict[str, Any], items: list[dict[str, Any]], diagnostics: dict[str, Any] | None = None) -> dict[str, Any]:
    """打开课程时现算的下载数：已下载 / 失败 / 待下载。

    口径（与上次下载跑出来的旧数无关，每次快照都按磁盘现态重算）：
    * ``downloaded``：本地已有非空视频文件（已含重建规范目录里扫到的）；
    * ``failed``：没文件、且已连续失败到上限（``is_exhausted_download_attempt``，
      失败满 3 次且有最后一次报错）——仍是失败，不是「待下载」；
    * ``pending``：没文件、也没到失败上限，等下载或等外部补齐。
    无视频作业卡不计入总数。重扫失败不静默沿用旧数：``error`` / ``rescan_error_count``
    非空时界面必须把失败原样展示出来。
    """
    by_id = {str(item.get("id")): item for item in items if isinstance(item, dict)}
    source = course.get("items")
    raw_items = source.items() if isinstance(source, dict) else []
    downloaded = failed = pending = 0
    total_videos = 0
    for item_id, raw in raw_items:
        if not isinstance(raw, dict) or raw.get("active") is False or raw.get("no_video"):
            continue
        total_videos += 1
        view = by_id.get(str(item_id))
        if view is not None and view.get("downloaded"):
            downloaded += 1
        elif video_service.is_exhausted_download_attempt(raw):
            failed += 1
        else:
            pending += 1
    errors = list((diagnostics or {}).get("rescan_errors") or [])
    summary: dict[str, Any] = {
        "total_videos": total_videos,
        "downloaded": downloaded,
        "failed": failed,
        "pending": pending,
        "rescan_error_count": len(errors),
        "rescan_errors": errors[:5],
        "error": str(errors[0].get("error") or "") if errors else "",
        "scanned_at": runtime_utils.now_text(),
    }
    return summary


def snapshot() -> dict[str, Any]:
    """Return a read-only UI snapshot without synchronizing or rewriting progress."""
    ui_state = _json_object(path_context.UI_STATE_PATH)
    progress = progress_io.load_progress(path_context.DATA_DIR / "learning_progress.json")
    course = _latest_course(progress, str(ui_state.get("learning_md_path") or "").strip())
    markdown_path = str(course.get("markdown_path") or ui_state.get("learning_md_path") or "").strip()
    task_config = _course_task_config(markdown_path)
    declared_by_url = repair_durations.declared_seconds_by_url(task_config)
    diagnostics: dict[str, Any] = {}
    items = _course_items(course, declared_by_url, diagnostics=diagnostics)
    baseline_total = int(course.get("baseline_total_count") or 0) if course.get("adoption_reason") == "same_course_watch_only" else 0
    baseline_completed = int(course.get("baseline_completed_count") or 0) if baseline_total else 0
    completed = sum(1 for item in items if item["completed"]) + min(baseline_total, max(0, baseline_completed))
    total = len(items) + max(0, baseline_total)
    watch_seconds = sum(int(item["watch_seconds"]) for item in items)
    duration_missing_ids = [item["id"] for item in items if item.get("duration_missing")]
    # 换机器 / 换用户名存下的旧绝对路径要先按 user_data 结构重映射，
    # 否则界面会报「源文件已不在原位置」——而文件就在本机 imports/ 里。
    located_markdown = path_context.locate_markdown(markdown_path) if markdown_path else Path("")
    markdown_missing = bool(markdown_path) and not located_markdown.is_file()
    if located_markdown.is_file():
        markdown_path = str(located_markdown)
    days: list[dict[str, str]] = []
    seen_days: set[str] = set()
    for item in items:
        day_key = str(item.get("day_key") or video_items.LEARNING_UNDATED_DAY_KEY)
        if day_key in seen_days:
            continue
        seen_days.add(day_key)
        days.append({"key": day_key, "label": str(item.get("day_label") or video_items.day_label(day_key))})
    try:
        submissions = submission_store.list_submissions_by_student(
            runtime_context.DB_PATH,
            str(ui_state.get("student_name") or "").strip(),
        )
    except Exception:
        submissions = []
    result_rows = _result_rows(submissions)
    study_activity = _study_activity(items, submissions)
    assignments: list[dict[str, Any]] = []
    cache_path = assignment_sync.default_cache_path()
    if cache_path and cache_path.exists():
        cached = _json_object(cache_path)
        cache_matches_profile = (
            str(cached.get("student_id") or "").strip() == str(ui_state.get("student_name") or "").strip()
            and str(cached.get("school_name") or "").strip() == str(ui_state.get("school_name") or "").strip()
        )
        for raw in (cached.get("assignments") or []) if cache_matches_profile else []:
            if not isinstance(raw, dict):
                continue
            assignments.append({
                "assignment_id": str(raw.get("assignment_id") or ""),
                "title": str(raw.get("title") or "未命名任务"),
                "task_version": int(raw.get("task_version") or 1),
                "priority": int(raw.get("priority") or 50),
                "deadline_at": str(raw.get("deadline_at") or ""),
                "opens_at": str(raw.get("opens_at") or ""),
                "status": str(raw.get("status") or "published"),
                "estimated_minutes": int(raw.get("estimated_minutes") or raw.get("duration_minutes") or 0),
                "local_path": str(raw.get("local_path") or ""),
                "groups": raw.get("groups") if isinstance(raw.get("groups"), list) else [],
            })
    pending_cloud = [row for row in submissions if str(row.get("status") or "") in {"self_check_passed", "cloud_submit_skipped", "cloud_submit_failed"}]
    return {
        "app": {"name": "StudyCheck", "version": config_store.APP_VERSION},
        "profile": {
            "student_name": str(ui_state.get("student_name") or "").strip(),
            "school_name": str(ui_state.get("school_name") or "").strip(),
            "recovery_code": str(ui_state.get("cloud_recovery_code") or "").strip(),
            "cloud_updated_at": str(ui_state.get("cloud_profile_updated_at") or "").strip(),
            "avatar_data_url": str(ui_state.get("avatar_data_url") or ""),
        },
        "course": {
            "title": str(course.get("title") or (Path(markdown_path).stem if markdown_path else "")).strip(),
            "markdown_path": markdown_path,
            "updated_at": str(course.get("updated_at") or ""),
            "completed_count": completed,
            "total_count": total,
            "percent": int(completed / total * 100) if total else 0,
            "watch_seconds": watch_seconds,
            "items": items,
            "days": days,
            # ---- 数据完整度：界面据此提示「重新解析课程 / 重新导入 md」----
            # 只在「有课程但结构不完整」时给 true，没导入课程时不该报警。
            "markdown_missing": markdown_missing,
            "task_config_missing": bool(markdown_path) and not bool(task_config.get("video_tasks")),
            "duration_missing_count": len(duration_missing_ids),
            "duration_missing_item_ids": duration_missing_ids[:200],
            # 打开课程时现算的下载数（Y02）：已下载 / 失败 / 待下载，按磁盘现态
            # 重算，不沿用上次下载跑出来的旧数；重扫失败时 error 非空。
            "download_summary": _download_summary(course, items, diagnostics),
            # 其它「进度还在、源文件已丢」的课程：只给标题与路径，界面据此提示重新导入。
            "missing_markdown_courses": _missing_markdown_courses(progress, markdown_path)[:20],
            # 权威进度：观看/作业/自查/云端四个口径一次给全，「第几个」也在这里算，
            # 前端不再自己数，避免又多出第五个口径。
            "authority": progress_authority.course_progress_authority(course),
        },
        "results": result_rows,
        "study_activity": study_activity,
        "assignments": assignments,
        "sync_queue": {"pending_count": len(pending_cloud), "submission_ids": [str(row.get("id") or "") for row in pending_cloud]},
        # 新版本首次启动做过结构适配时，页面要解释一次「升级后你的记录长什么样」。
        # 只读：acknowledge 由 POST 接口负责，页面刷新不会重复迁移。
        "first_run": first_run.notice(path_context.DATA_DIR, config_store.APP_VERSION),
        "capabilities": {
            "read_state": True,
            "import_task": True,
            "download": True,
            "playback": True,
            "homework": True,
            "self_check": True,
            "cloud_submit": True,
        },
    }
