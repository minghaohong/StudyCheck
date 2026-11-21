from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import shutil
import subprocess
import time
import uuid
import urllib.request
import zipfile
import base64
import webbrowser
from pathlib import Path
from typing import Any

from storage import path_context, runtime_utils
from workflows import cloud_profile, cloud_status, cloud_submit, codex_setup, course_view, day_submit, download_video, import_md, learning_progress, runtime_context, submission_bus, submit_review, update_check
from learning import day_submit_store, duration_backfill, file_locator, homework_field_scope, homework_store, progress_store, student_markdown, video_items
from learning import course_adoption, progress_authority, progress_io
from services import playback_service, resubmit_gate, single_flight, video_service
from storage import config_store, runtime_utils, submission_store, write_guard


MAX_MARKDOWN_BYTES = 2 * 1024 * 1024
MAX_UPDATE_BYTES = 512 * 1024 * 1024
MAX_UNPACKED_BYTES = 1024 * 1024 * 1024

# 问题备注表（金山文档共享表格）。写死在这里，前端只按「打开它」调用，
# 不接受任意 URL 参数，避免这个本地接口变成任意跳转的开口。
CONTACT_FORM_URL = "https://365.kdocs.cn/l/csBzPcokknSs"


def _safe_extract_zip(archive: Path, target: Path, *, max_bytes: int = MAX_UNPACKED_BYTES) -> int:
    """逐个成员解压更新包，拒绝路径穿越、绝对路径、符号链接与解压炸弹。

    ``ZipFile.extractall`` 会照着包里的路径写文件：包里有 ``../../`` 就能写到
    版本目录外面去。更新包虽然不是学生能改的，但下载源被人替换、或者打包脚本
    出错，都会落在「程序文件被写到别处」这种最难查的故障上。这里逐条校验：

    - 绝对路径（``/x``、``C:/x``）拒绝；
    - 任何 ``..`` 段拒绝；
    - 符号链接拒绝（Windows 上也能通过 external_attr 识别）；
    - 解压后总大小超过上限拒绝（防止一个几 MB 的包展开成几十 GB）。

    返回实际写出的字节数，方便把结果记进更新日志。
    """
    root = target.resolve()
    written = 0
    with zipfile.ZipFile(archive) as bundle:
        for info in bundle.infolist():
            name = info.filename.replace("\\", "/")
            if name.endswith("/"):
                continue
            if name.startswith("/") or (len(name) > 1 and name[1] == ":"):
                raise ValueError(f"更新包含绝对路径，已拒绝：{info.filename}")
            parts = [part for part in name.split("/") if part not in ("", ".")]
            if not parts or any(part == ".." for part in parts):
                raise ValueError(f"更新包含越界路径，已拒绝：{info.filename}")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise ValueError(f"更新包含符号链接，已拒绝：{info.filename}")
            destination = (root / Path(*parts)).resolve()
            if destination != root and root not in destination.parents:
                raise ValueError(f"更新目标路径越界，已拒绝：{info.filename}")
            written += int(info.file_size or 0)
            if written > max_bytes:
                raise ValueError("更新包解压后体积超过安全上限，已拒绝。")
            destination.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(info) as source, destination.open("wb") as sink:
                shutil.copyfileobj(source, sink)
    return written


def import_markdown(filename: str, content: str) -> dict[str, Any]:
    suffix = Path(filename).suffix.lower()
    if suffix not in import_md.MARKDOWN_SUFFIXES:
        raise ValueError("请选择 .md 或 .markdown 学习任务文件。")
    encoded = content.encode("utf-8")
    if not encoded:
        raise ValueError("学习任务文件为空。")
    if len(encoded) > MAX_MARKDOWN_BYTES:
        raise ValueError("学习任务文件不能超过 2 MB。")
    digest = hashlib.sha256(encoded).hexdigest()[:10]
    stem = runtime_utils.safe_filename(Path(filename).stem) or "learning-task"
    path_context.IMPORTS_DIR.mkdir(parents=True, exist_ok=True)
    target = path_context.IMPORTS_DIR / f"{stem}-{digest}{suffix}"
    if not target.exists() or target.read_bytes() != encoded:
        target.write_bytes(encoded)
    course = import_md.initialize_course(target)
    _remember_selected_task(target)
    return {
        "markdown_path": str(target),
        "title": str(course.get("title") or target.stem),
        "total_count": int(course.get("total_count") or 0),
        "task_config_source": str(course.get("task_config_runtime_source") or ""),
    }


def _remember_selected_task(markdown_path: Path) -> None:
    state: dict[str, Any] = {}
    try:
        raw = json.loads(path_context.UI_STATE_PATH.read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict):
            state = raw
    except (FileNotFoundError, OSError, UnicodeError, json.JSONDecodeError):
        pass
    state["learning_md_path"] = str(markdown_path)
    path_context.UI_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    path_context.UI_STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def open_course_item(item_id: str, playback: Any) -> dict[str, Any]:
    ui_state = _load_ui_state()
    markdown_text = str(ui_state.get("learning_md_path") or "").strip()
    if not markdown_text:
        raise ValueError("请先导入学习任务。")
    markdown_path = Path(markdown_text)
    import_md.validate_markdown_path(markdown_path)
    try:
        course = course_view.get_learning_course(markdown_path, sync=False)
    except (FileNotFoundError, KeyError, ValueError):
        # Preserve the original delegation path for legacy/import-in-progress
        # tasks that do not have a readable course cache yet.
        return download_video.download_learning_videos(
            markdown_path,
            day_key="all",
            cookie_mode="",
            cookies_file="",
            progress_callback=None,
            download_douyin=True,
        )
    item = next((entry for entry in course.get("items", []) if str(entry.get("id")) == str(item_id)), None)
    if not item:
        raise ValueError("课程项目不存在，请刷新课程清单。")
    if item.get("no_video"):
        return {"title": str(item.get("title") or "无视频作业"), "homework_only": True, "item_id": str(item_id)}
    video_path = file_locator.first_existing_video_file(item)
    if video_path is None:
        if file_locator.first_existing_learning_file({"asset_files": item.get("asset_files", [])}):
            raise ValueError("该项目是图文资料，不是可播放视频。")
        # G 板块：抖音链接在线播放（套壳监控，不落盘），无需先下载
        source_url = str(item.get("url") or "").strip()
        if source_url and video_service.is_douyin_url(source_url):
            try:
                player_url = playback.open_player(markdown_path, item, None, open_browser=False)
            except TypeError:
                playback.open_player(markdown_path, item, None)
                player_url = ""
            return {"title": str(item.get("title") or "学习视频"), "online": True, "player_url": player_url}
        raise ValueError("视频尚未下载，请先使用下载功能。")
    # 片长只认「下载下来的视频文件」自己报的数：读得到就反补到进度卡与 task_config，
    # 读不到就按未知处理，**绝不拿 20 分钟作答窗口兜底**（学生 2026-11-20 明确要求）。
    if int(float(item.get("video_duration_seconds") or 0)) <= 0:
        seconds = duration_backfill.ensure_item_duration(
            markdown_path, str(item_id), video_path=video_path
        )
        if seconds > 0:
            item["video_duration_seconds"] = seconds
            if int(float(item.get("declared_seconds") or 0)) <= 0:
                item["declared_seconds"] = seconds
    try:
        player_url = playback.open_player(markdown_path, item, video_path, open_browser=False)
    except TypeError:
        playback.open_player(markdown_path, item, video_path)
        player_url = ""
    return {"title": str(item.get("title") or "学习视频"), "video_path": str(video_path), "player_url": player_url}


def _course_item_or_raise(item_id: str) -> tuple[Path, dict[str, Any], dict[str, Any]]:
    markdown_path, course = _current_course()
    item = next(
        (entry for entry in course.get("items", []) if str(entry.get("id")) == str(item_id)),
        None,
    )
    if not isinstance(item, dict):
        raise ValueError("课程项目不存在，请刷新课程清单。")
    return markdown_path, course, item


def open_video_external(item_id: str) -> dict[str, Any]:
    """用系统默认播放器打开本地视频文件（内置播放器卡顿时的观看托底）。

    只打开文件，**不写任何观看记录**：外部播放器无法证明学生确实在看，
    更不能用「点了打开」补满时长。进度仍以软件内播放页的计时为准，
    这里明确把 ``watch_credit`` 标成 ``not_counted``，避免上层误用。
    """
    if os.name != "nt":
        raise ValueError("当前系统不支持一键调用系统播放器，请手动打开视频文件。")
    _markdown_path, _course, item = _course_item_or_raise(item_id)
    video_path = file_locator.first_existing_video_file(item)
    if video_path is None:
        raise ValueError("本地还没有这条视频文件，请先在软件里下载后再试。")
    if not video_path.is_file():
        raise ValueError("视频文件不存在，可能已被移动或删除，请重新下载。")
    try:
        os.startfile(str(video_path))  # noqa: S606 - 打开用户自己的本地视频文件
    except OSError as exc:
        raise ValueError(f"无法调用系统播放器：{exc}") from exc
    return {
        "opened": True,
        "video_path": str(video_path),
        "title": str(item.get("title") or ""),
        "watch_credit": "not_counted",
        "note": "系统播放器只用于继续观看；这段时长不计入软件内观看记录，需要计时请回到播放页。",
    }


def playback_diagnostics(item_id: str) -> dict[str, Any]:
    """给「卡顿 / 没声音 / 播不动」准备一份可复制的诊断信息。

    只读本地文件与已有进度，不做任何状态修改。媒体信息探测失败也照常返回，
    把失败原因写进 ``media.error``——正是排障时最需要的那一行。
    """
    import platform
    import sys

    _markdown_path, _course, item = _course_item_or_raise(item_id)
    video_path = file_locator.first_existing_video_file(item)
    summary = progress_store.watch_summary(item)
    media: dict[str, Any] = {}
    if video_path is None:
        media = {"error": "本地没有视频文件（可能只用在线播放，或尚未下载）"}
    elif not video_path.is_file():
        media = {"error": "记录里的视频文件已不存在，可能被移动或删除"}
    else:
        try:
            from services import douyin_browser_download as media_probe

            media = dict(media_probe.probe_video(video_path))
        except Exception as exc:  # noqa: BLE001 - 探测失败本身就是诊断结论
            media = {"error": f"媒体信息探测失败：{exc}"}
    return {
        "item_id": str(item_id),
        "title": str(item.get("title") or ""),
        "video_number": int(item.get("video_number") or item.get("index") or 0),
        "day_key": str(item.get("day_key") or ""),
        "file": {
            "path": str(video_path) if video_path else "",
            "exists": bool(video_path and video_path.is_file()),
            "size_bytes": video_path.stat().st_size if video_path and video_path.is_file() else 0,
        },
        "media": media,
        "watch": {
            "effective_watch_seconds": float(summary.get("effective_watch_seconds") or 0),
            "effective_watch_ratio": float(summary.get("effective_watch_ratio") or 0),
            "max_position_ratio": float(summary.get("max_position_ratio") or 0),
            "session_count": int(summary.get("session_count") or 0),
            "supervision_mode": str(summary.get("supervision_mode") or "standard"),
        },
        "runtime": {
            "os": platform.platform(),
            "python": sys.version.split()[0],
        },
        "playback": {
            "mode": "local_file" if video_path else ("online" if str(item.get("url") or "").strip() else "none"),
            "url": str(item.get("url") or ""),
        },
    }


def _load_ui_state() -> dict[str, Any]:
    try:
        payload = json.loads(path_context.UI_STATE_PATH.read_text(encoding="utf-8-sig"))
    except (FileNotFoundError, OSError, UnicodeError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


# ==== 主题偏好：从 localStorage 迁到服务端（P03「换背景重启又变回去」）====
# 现场：主题、强调色、自定义玻璃底图全部只存在 localStorage。而 localStorage 是按
# **origin** 隔离的（含端口）。启动时 8765 被占就退回随机端口，origin 一变，
# localStorage 就是空的 → 首帧又渲染默认主题；底图是 base64，撞到配额还会静默失败。
# 这里把偏好落成 user_data 下的一个独立 JSON（不动 ui_state，避免它被频繁写坏），
# 前端启动时以服务端为权威来源补齐 localStorage。
UI_PREFERENCES_PATH = path_context.DATA_DIR / "ui_preferences.json"
UI_PREFERENCES_MAX_BYTES = 6 * 1024 * 1024


def load_ui_preferences() -> dict[str, Any]:
    try:
        payload = json.loads(UI_PREFERENCES_PATH.read_text(encoding="utf-8-sig"))
    except (FileNotFoundError, OSError, UnicodeError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def save_ui_preferences(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("主题偏好格式错误。")
    cleaned: dict[str, Any] = {}
    theme = str(payload.get("theme") or "").strip()
    if theme:
        cleaned["theme"] = theme[:60]
    accent = str(payload.get("accent") or "").strip()
    if accent:
        cleaned["accent"] = accent[:40]
    accents = payload.get("accents")
    if isinstance(accents, dict):
        cleaned["accents"] = {
            str(key)[:60]: str(value)[:40]
            for key, value in list(accents.items())[:24]
            if str(value).strip()
        }
    themes = payload.get("custom_themes")
    if isinstance(themes, dict):
        cleaned["custom_themes"] = {
            str(key)[:60]: value for key, value in list(themes.items())[:12] if isinstance(value, dict)
        }
    encoded = json.dumps(cleaned, ensure_ascii=False)
    if len(encoded.encode("utf-8")) > UI_PREFERENCES_MAX_BYTES:
        # 超限时丢掉底图，只保留主题名与配色：宁可没有背景，也不能把偏好文件写爆。
        for entry in (cleaned.get("custom_themes") or {}).values():
            entry.pop("image", None)
        encoded = json.dumps(cleaned, ensure_ascii=False)
        if len(encoded.encode("utf-8")) > UI_PREFERENCES_MAX_BYTES:
            raise ValueError("主题数据过大，请换一张更小的底图。")
    UI_PREFERENCES_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = UI_PREFERENCES_PATH.with_name(f"{UI_PREFERENCES_PATH.name}.tmp")
    tmp_path.write_text(encoded, encoding="utf-8")
    tmp_path.replace(UI_PREFERENCES_PATH)
    return {"saved": True, "bytes": len(encoded.encode("utf-8"))}


def current_student_context() -> dict[str, str]:
    """Return the identity/assignment context used by playback evidence.

    The web desktop previously constructed ``PlaybackController`` without a
    context provider.  Consequently official-page Douyin heartbeats had no
    student id and never reached the authoritative learning timer.
    """
    state = _load_ui_state()
    markdown_text = str(state.get("learning_md_path") or "").strip()
    assignment_name = ""
    if markdown_text:
        assignment_name = runtime_utils.assignment_name_from_markdown_path(Path(markdown_text))
    return {
        "student_name": str(state.get("student_name") or "").strip(),
        "student_id": str(state.get("student_name") or "").strip(),
        "school_name": str(state.get("school_name") or "").strip(),
        "recovery_code": str(state.get("cloud_recovery_code") or "").strip(),
        "assignment_name": assignment_name,
    }


def download_current_course(progress_callback: Any | None = None) -> dict[str, Any]:
    ui_state = _load_ui_state()
    markdown_text = str(ui_state.get("learning_md_path") or "").strip()
    if not markdown_text:
        raise ValueError("请先导入学习任务。")
    markdown_path = Path(markdown_text)
    download_video.validate_markdown_for_download(markdown_path)
    try:
        course = course_view.get_learning_course(markdown_path, sync=False)
    except (FileNotFoundError, KeyError, ValueError):
        return download_video.download_learning_videos(
            markdown_path,
            day_key="all",
            cookie_mode="",
            cookies_file="",
            progress_callback=progress_callback,
        )
    active_items = [item for item in course.get("items", []) if item.get("active", True)]
    downloadable = [
        item for item in active_items
        if not item.get("no_video")
        and not item.get("files")
        and not item.get("asset_files")
    ]
    if not downloadable:
        message = "当前任务无需下载，可直接开始学习。"
        if progress_callback is not None:
            progress_callback(message)
        return {
            "ok": True,
            "summary": message,
            "results": [],
            "downloaded_count": 0,
            "failed_count": 0,
            "online_count": 0,
            "online": False,
            "skipped": True,
            "retryable": False,
            "suggestion": "",
        }
    return download_video.download_learning_videos(
        markdown_path,
        day_key="all",
        cookie_mode="",
        cookies_file="",
        progress_callback=progress_callback,
        download_douyin=True,
    )


def download_course_item(
    item_id: str,
    progress_callback: Any | None = None,
    *,
    force: bool = False,
) -> dict[str, Any]:
    """只下载指定的那一条视频（可以强制重下）。

    两个现场问题共用这一个入口：

    1. **「在线学习」点了报未下载**：B 站卡没有在线播放分支，以前按钮文案又说
       能在线看。现在这类卡直接走这里把它下下来，学生不用自己去猜「下载缺失内容」
       会下哪些。
    2. **「没声音 / 坏文件」永久修不好**：``download_learning_videos`` 命中
       ``local_exists`` 就跳过，全项目没有覆盖入口。``force=True`` 会把旧文件
       挪进 ``_trash`` 再重新拉——静音文件只有这一条路能修。
    """
    markdown_path, course = _current_course(sync=True)
    item = next((entry for entry in course.get("items", []) if str(entry.get("id")) == str(item_id)), None)
    if not isinstance(item, dict):
        raise ValueError("课程项目不存在，请刷新课程清单后重试。")
    if item.get("no_video"):
        raise ValueError("这是一条无视频的作业卡，不需要下载。")
    url = str(item.get("url") or "").strip()
    if not url:
        raise ValueError("这条卡片没有视频链接，无法下载。请重新导入任务文件。")
    if progress_callback:
        progress_callback(f"正在准备下载：{str(item.get('title') or '')[:24]}")

    # 连续失败到上限的那条，自动批处理会跳过它（否则整批一直在下、永远结束不了）。
    # 但学生是亲手点的这一条 —— 人的意志优先，这里当成「再试一次」放行。
    # 试到上限还没下下来的卡必然没有本地文件，所以强行重下不会毁掉已下好的东西。
    exhausted = video_service.is_exhausted_download_attempt(item)
    result = download_video.download_learning_videos(
        markdown_path,
        day_key="all",
        cookie_mode="",
        cookies_file="",
        progress_callback=progress_callback,
        only_urls=[url],
        force_redownload=force or exhausted,
    )
    rows = [row for row in (result.get("results") or []) if isinstance(row, dict)]
    # 「下载到了文件」才算成功。skip 行（在线播放 / 已失效 / 图文作品）也可能
    # 不带 error 字段，以前被当成成功，界面于是报「已下载，可以开始学习」，
    # 而卡片其实还是「在线学习」—— 学生再点一次又重新下载一遍，看起来就是卡住。
    saved_files: list[str] = []
    failed: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for row in rows:
        files = [str(path) for path in (row.get("files") or []) if str(path).strip()]
        if row.get("error") and not files:
            failed.append(row)
        elif files:
            saved_files.extend(files)
        else:
            skipped.append(row)
    if failed and not saved_files:
        raise ValueError(str(failed[0].get("error") or "下载失败，请检查网络后重试。"))
    if saved_files:
        summary = f"已下载：{str(item.get('title') or '这条视频')[:24]}，可以开始学习了。"
    elif skipped and not failed:
        reason = str(skipped[0].get("skip_reason") or "")
        summary = (
            "这条视频走在线观看，不需要下载，已直接打开在线播放。"
            if reason == "online_stream"
            else f"这条视频本次没有需要下载的内容（{reason or '已就绪'}）。"
        )
    else:
        summary = str(result.get("summary") or "下载完成。")
    return {
        "ok": True,
        "message": summary,
        "summary": summary,
        "item_id": str(item_id),
        "video_path": saved_files[0] if saved_files else "",
        "downloaded_count": len(saved_files),
        "skipped": not saved_files,
        "forced": bool(force),
        "failed_count": len(failed),
    }


def _task_config_backup(path: Path) -> Path | None:
    """把旧配置改名留档，返回备份路径；文件不存在返回 None。

    只改名不删除：重新解析失败时学生必须还能退回原来那份配置，
    否则「点了下按钮，课程就没了」是最不可接受的失败方式。
    """
    if not path.is_file():
        return None
    backup = path.with_name(f"{path.name}.bak-{runtime_utils.now_text().replace(':', '').replace(' ', '-')}")
    try:
        path.replace(backup)
    except OSError:
        return None
    return backup


def self_repair_scan(progress_callback: Any | None = None) -> dict[str, Any]:
    """升级后全量体检（只读）。学生点「体检」不会改变任何数据。"""
    from learning import self_repair

    result = self_repair.scan(progress_callback)
    summary = result.get("summary") or {}
    needs = int(summary.get("needs_repair") or 0)
    result["message"] = (
        f"体检完成：{summary.get('total')} 项里 {needs} 项需要处理"
        if needs
        else "体检完成：没有发现需要处理的问题。"
    )
    return result


def self_repair_run(
    progress_callback: Any | None = None,
    *,
    only: list[str] | None = None,
    use_codex: bool = True,
) -> dict[str, Any]:
    """按体检结论修复。本地能修的立即修，需要重解析的调本地 Codex CLI。"""
    from learning import self_repair

    return self_repair.repair(
        only=only, use_codex=use_codex, progress_callback=progress_callback
    )


def reparse_current_course(progress_callback: Any | None = None) -> dict[str, Any]:
    """重新解析当前课程的 task_config，并顺手补回缺失的片长。

    现场根因（2026-11-12）：12618 张在用的卡 ``video_duration_seconds`` 全为 0，
    声明源头也没有值。没有片长时：

    * 播放门槛回退 1200 秒兜底，41 秒的卡要看满 20 分钟；
    * 自查的「播放器已完成」永远不成立（要求落库时长≈声明片长）；
    * 汇总分母被 1200 撑坏，学生卡在 58% 到不了阈值。

    本动作按「先补、再重解析、最后重新同步」的顺序走，任何一步都不动作业与自查数据。
    """
    from learning import duration_backfill
    from workflows import task_config_generate

    ui_state = _load_ui_state()
    markdown_text = str(ui_state.get("learning_md_path") or "").strip()
    if not markdown_text:
        raise ValueError("请先导入学习任务。")
    markdown_path = Path(markdown_text)
    import_md.validate_markdown_path(markdown_path)

    if progress_callback:
        progress_callback("正在读取当前课程…")
    course_view.get_learning_course(markdown_path, sync=False)

    # 第一步：能探到本地媒体的先探。这一步不需要模型、不需要网络，速度最快，
    # 也是「片长缺失」最常见的原因（md 没写片长、下载时探到却没回落）。
    stats = duration_backfill.backfill_course_progress(markdown_path, progress_callback=progress_callback)

    # 第二步：整份重解析。旧配置先改名留档，失败就换回来。
    config_path = runtime_context.task_config_path_for_markdown(markdown_path)
    if progress_callback:
        progress_callback("正在重新解析课程结构（题面/分天/评分块）…")
    backup = _task_config_backup(config_path)
    try:
        result = task_config_generate.initialize_course(markdown_path)
    except Exception:
        if backup is not None and not config_path.exists():
            try:
                backup.replace(config_path)
            except OSError:
                pass
        raise

    # 第三步：解析完再补一次（新配置可能带来新的片长声明，也可能反过来需要探本地）。
    if progress_callback:
        progress_callback("正在写回片长与课程进度…")
    again = duration_backfill.backfill_course_progress(markdown_path, progress_callback=progress_callback)
    filled = int(stats.get("filled") or 0) + int(again.get("filled") or 0)
    final = course_view.get_learning_course(markdown_path, sync=True)

    missing = int(final.get("duration_missing_count") or 0)
    total = int(final.get("total_count") or 0)
    message = (
        f"重新解析完成：共 {total} 个视频，已补回片长 {filled} 个"
        + (f"，仍有 {missing} 个缺片长（需先下载视频，或在任务文件里补上时长）" if missing else "，片长已齐全")
    )
    return {
        "ok": True,
        "message": message,
        "markdown_path": str(markdown_path),
        "total_count": total,
        "duration_filled": filled,
        "duration_missing_count": missing,
        "duration_missing_item_ids": list(final.get("duration_missing_item_ids") or []),
        "probed": int(stats.get("probed") or 0) + int(again.get("probed") or 0),
        "task_config_source": str(result.get("task_config_runtime_source") or ""),
        "task_config_backup": str(backup) if backup else "",
        "import_warnings": list(result.get("import_warnings") or []),
    }



def save_profile(student_name: str, school_name: str, recovery_code: str = "") -> dict[str, Any]:
    """Confirm the student's local identity and bind it to the cloud profile."""
    student_name = student_name.strip()
    school_name = school_name.strip()
    if not student_name or not school_name:
        raise ValueError("姓名和学校都必须填写。")
    state = _load_ui_state()
    try:
        sync_result = cloud_profile.bind_and_sync(student_name, school_name, recovery_code)
    except cloud_profile.CloudProfileError as exc:
        if exc.code != "RECOVERY_CODE_REQUIRED" or recovery_code.strip():
            raise
        # An existing pre-created roster profile needs a code to read history,
        # but this must not block the student's name/school entry or teacher tasks.
        sync_result = {
            "created": False,
            "recovery_code": "",
            "restored_course_count": 0,
            "history_count": 0,
            "updated_at": "",
            "cloud_pending": True,
            "cloud_recovery_required": True,
            "cloud_message": "已进入学习平台，作业和提醒可正常同步。旧设备的云端学习进度尚未绑定；如需恢复历史记录，请在个人资料中补填本人恢复码。",
        }
    except ConnectionError as exc:
        sync_result = {
            "created": False,
            "recovery_code": recovery_code.strip().upper(),
            "restored_course_count": 0,
            "history_count": 0,
            "updated_at": "",
            "cloud_pending": True,
            "cloud_message": str(exc),
        }
    state.update({
        "student_name": student_name,
        "school_name": school_name,
        "student_profile_completed": True,
        "cloud_recovery_code": sync_result["recovery_code"],
        "cloud_profile_updated_at": sync_result["updated_at"],
        "cloud_profile_pending": bool(sync_result.get("cloud_pending")),
    })
    path_context.UI_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    path_context.UI_STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"student_name": student_name, "school_name": school_name, **sync_result}


def upload_avatar(data_url: str) -> dict[str, Any]:
    state = _load_ui_state()
    name = str(state.get("student_name") or "").strip()
    school = str(state.get("school_name") or "").strip()
    code = str(state.get("cloud_recovery_code") or "").strip()
    if not name or not school:
        raise ValueError("请先保存姓名和学校。")
    result = cloud_profile.upload_avatar(name, school, code, data_url)
    state["avatar_data_url"] = data_url
    path_context.UI_STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "updated_at": result.get("updated_at")}


def _current_course(*, sync: bool = False) -> tuple[Path, dict[str, Any]]:
    """读取当前课程。

    Web 界面里的作业表单、提交条件和附件查看都是已导入课程的
    本地只读操作，不应在 HTTP 请求线程中重新同步整份课程。虚拟机
    的磁盘和权限层较慢，旧逻辑会让一次「查看提交条件」连续扫描
    多次，最终被页面 30 秒超时中断。

    只有明确的导入/刷新入口才应传 ``sync=True``。
    """
    markdown_text = str(_load_ui_state().get("learning_md_path") or "").strip()
    if not markdown_text:
        raise ValueError("请先导入学习任务。")
    markdown_path = Path(markdown_text)
    import_md.validate_markdown_path(markdown_path)
    return markdown_path, course_view.get_learning_course(markdown_path, sync=sync)


def task_requirements() -> dict[str, str]:
    markdown_path, course = _current_course(sync=False)
    text = runtime_context.format_learning_task_requirements(markdown_path, max_items=50)
    return {"title": "结构化任务要求", "text": text or "当前任务没有额外结构化要求。"}


def homework_form(item_id: str) -> dict[str, Any]:
    markdown_path, course = _current_course()
    item = next((entry for entry in course.get("items", []) if str(entry.get("id")) == item_id), None)
    if not item:
        raise ValueError("课程项目不存在，请刷新课程清单。")
    course_fields = progress_store.homework_fields(markdown_path)

    # The generated task config stores homework_fields as one flat course-level
    # list, so a day-1 video used to ask for day-2/day-3 answers as well.
    # Re-scope the list to the learning day this video belongs to.
    day_key = str(item.get("day_key") or "")
    field_days = homework_field_scope.resolve_field_days_cached(
        markdown_path, course_fields, day_key or "day01"
    ) if day_key else {}
    fields = homework_field_scope.fields_for_day(course_fields, day_key, field_days) if day_key else course_fields
    fields = homework_field_scope.fields_for_video(fields, str(item.get("url") or ""))

    answers = learning_progress.load_video_homework(markdown_path, item_id)
    return {
        "item_id": item_id,
        "title": str(item.get("title") or "填写作业"),
        "day_key": day_key,
        "day_label": str(item.get("day_label") or ""),
        "fields": [
            {
                "key": str(field.get("key") or ""),
                "label": str(field.get("label") or field.get("key") or "作业内容"),
            }
            for field in fields
        ],
        "answers": {str(field.get("key") or ""): str(answers.get(str(field.get("key") or "")) or "") for field in fields},
        "attachments": answers.get("attachments") if isinstance(answers.get("attachments"), dict) else {},
        "field_scope": {
            "day_key": day_key,
            "day_field_count": len(fields),
            "course_field_count": len(course_fields),
            "hidden_count": len(course_fields) - len(fields),
        },
    }


def save_homework(item_id: str, answers: dict[str, Any]) -> dict[str, Any]:
    markdown_path, course = _current_course()
    # 视频核验完成后开始 20 分钟作答；到点后主界面也必须冻结，不能只在播放页拦。
    window = _require_answer_window_open(markdown_path, _day_key_for_item(course, item_id), item_id)
    result = learning_progress.save_video_homework(markdown_path, item_id, answers)
    result["answer_window"] = window
    _push_profile_best_effort()
    return result


def _push_profile_best_effort() -> None:
    state = _load_ui_state()
    try:
        cloud_profile.push_current(
            str(state.get("student_name") or ""),
            str(state.get("school_name") or ""),
            str(state.get("cloud_recovery_code") or ""),
        )
    except Exception:
        # Local learning must remain usable while offline; the next profile
        # sync retries the complete merged snapshot.
        return


def upload_homework_file(item_id: str, field_key: str, file_name: str, encoded: str, content_type: str) -> dict[str, Any]:
    try:
        content = base64.b64decode(encoded, validate=True)
    except Exception as exc:
        raise ValueError("附件内容无法读取。") from exc
    if not content or len(content) > 20 * 1024 * 1024:
        raise ValueError("单个附件必须在 20 MB 以内且不能为空。")
    markdown_path, course = _current_course()
    _require_answer_window_open(markdown_path, _day_key_for_item(course, item_id), item_id)
    return learning_progress.upload_homework_attachment(markdown_path, item_id, field_key, Path(file_name).name, content, content_type)


PREVIEWABLE_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".pdf",
    ".txt", ".md", ".c", ".h", ".csv", ".json", ".log",
}
MAX_PREVIEW_BYTES = 8 * 1024 * 1024


def remove_homework_file(item_id: str, field_key: str, saved_path: str) -> dict[str, Any]:
    markdown_path, course = _current_course()
    _require_answer_window_open(markdown_path, _day_key_for_item(course, item_id), item_id)
    return learning_progress.delete_homework_attachment(markdown_path, item_id, field_key, saved_path)


def preview_homework_file(item_id: str, field_key: str, saved_path: str) -> dict[str, Any]:
    """Return a bounded, read-only preview payload for one attachment."""
    markdown_path, course = _current_course()
    item = next((entry for entry in course.get("items", []) if str(entry.get("id")) == item_id), None)
    if not item:
        raise ValueError("课程项目不存在，请刷新课程清单。")
    relative = str(saved_path or "").strip().replace("\\", "/")
    if not relative or relative.startswith("/") or ".." in relative:
        raise ValueError("附件路径无效，已拒绝预览。")
    task_dir = path_context.normalize_runtime_path(str(item.get("task_dir") or ""))
    if not task_dir.exists():
        raise ValueError("当前视频任务目录不存在，请刷新视频列表。")
    task_config = progress_store.task_config(markdown_path)
    homework_dir = homework_store.homework_dir_from_config(
        task_config, task_dir, safe_filename=runtime_utils.safe_filename
    ).resolve()
    file_path = (homework_dir / relative).resolve(strict=False)
    try:
        file_path.relative_to(homework_dir)
    except ValueError:
        raise ValueError("附件路径不在作业目录内，已拒绝预览。")
    if not file_path.is_file():
        raise ValueError("附件文件不存在，可能已被删除。")
    size = file_path.stat().st_size
    if size > MAX_PREVIEW_BYTES:
        raise ValueError("附件超过 8 MB，暂不支持在线预览。")
    suffix = file_path.suffix.lower()
    if suffix not in PREVIEWABLE_SUFFIXES:
        raise ValueError(f"暂不支持预览 {suffix or '该类型'} 附件。")
    return {
        "field_key": str(field_key or ""),
        "file_name": file_path.name,
        "content_type": mimetypes.guess_type(file_path.name)[0] or "application/octet-stream",
        "size": size,
        "content_base64": base64.b64encode(file_path.read_bytes()).decode("ascii"),
    }


def open_contact_form() -> dict[str, str]:
    """用系统默认浏览器打开「问题备注表」。

    地址写死在这里、不接受前端传参——避免本地接口被当成「随便开个链接」的通道。
    pywebview/WebView2 窗口里 `target="_blank"` 不一定能开新窗口，所以统一走
    系统浏览器；浏览器打不开时把地址回给前端，由页面提示学生手动复制。
    """
    url = CONTACT_FORM_URL
    opened = False
    try:
        opened = bool(webbrowser.open(url, new=2))
    except Exception:
        opened = False
    if not opened and os.name == "nt":
        try:
            os.startfile(url)  # type: ignore[attr-defined]  # noqa: S606 - 打开固定常量地址
            opened = True
        except Exception:
            opened = False
    return {"url": url, "opened": "1" if opened else "0"}


def open_runtime_location(kind: str, item_id: str = "") -> dict[str, str]:
    markdown_path, course = _current_course()
    if kind == "course":
        target = Path(str(course.get("download_dir") or ""))
    elif kind == "records":
        target = path_context.REPORTS_DIR
    elif kind == "task" and item_id:
        item = next((entry for entry in course.get("items", []) if str(entry.get("id")) == item_id), None)
        target = Path(str((item or {}).get("task_dir") or course.get("download_dir") or ""))
    else:
        target = markdown_path.parent
    target.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        os.startfile(str(target))  # type: ignore[attr-defined]
    return {"path": str(target)}


def learning_evidence() -> dict[str, Any]:
    """Return a bounded, read-only evidence summary for the current course."""
    markdown_path, course = _current_course()
    rows: list[dict[str, Any]] = []
    raw_items = course.get("items") or {}
    entries = raw_items.values() if isinstance(raw_items, dict) else raw_items
    for raw in entries if isinstance(entries, (list, tuple, type({}.values()))) else []:
        if not isinstance(raw, dict) or raw.get("active") is False:
            continue
        summary = progress_store.watch_summary(raw)
        rows.append({
            "title": str(raw.get("title") or f"视频 {raw.get('index') or ''}").strip(),
            "day_label": str(raw.get("day_label") or "未分组"),
            "watch_seconds": int(float(summary.get("effective_watch_seconds") or 0)),
            "watch_ratio": max(0.0, min(float(summary.get("effective_watch_ratio") or 0), 1.0)),
            "completed": bool(raw.get("completed")),
            "homework_status": str(raw.get("homework_status") or "not_started"),
        })
    return {"title": Path(markdown_path).stem, "markdown_path": str(markdown_path), "items": rows[:200]}


def task_source_preview() -> dict[str, str]:
    markdown_path, course = _current_course(sync=False)
    text = student_markdown.student_markdown(markdown_path.read_text(encoding="utf-8-sig"))
    if len(text) > 200_000:
        text = text[:200_000] + "\n\n……内容较长，预览仅显示前 200000 个字符。"
    return {"title": markdown_path.name, "text": text}


def recent_runtime_logs() -> dict[str, Any]:
    """Read recent plain-text logs only; never expose config, tokens or arbitrary paths."""
    path_context.LOGS_DIR.mkdir(parents=True, exist_ok=True)
    allowed = {".log", ".txt", ".jsonl"}
    files = sorted(
        (path for path in path_context.LOGS_DIR.iterdir() if path.is_file() and path.suffix.lower() in allowed),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )[:8]
    sections: list[str] = []
    for path in files:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")[-20_000:]
        except OSError:
            continue
        # Common credentials must not be displayed in the UI log viewer.
        import re
        text = re.sub(r"(?i)(authorization|bearer|api[_-]?key|token|secret)(\s*[:=]\s*)([^\s,;]+)", r"\1\2[已隐藏]", text)
        sections.append(f"===== {path.name} =====\n{text}")
    return {"files": [path.name for path in files], "text": "\n\n".join(sections) or "当前没有可显示的运行日志。"}


def codex_status() -> dict[str, Any]:
    result = codex_setup.check_cli()
    return {
        "ok": bool(result.get("ok")),
        "message": str(result.get("user_message") or result.get("summary") or "Codex 检测完成。"),
        "status_code": str(result.get("status_code") or ""),
        "detail": result,
    }


def codex_status_badge(force: bool = False) -> dict[str, Any]:
    """顶部状态栏用的 Codex 状态：四分类 + 一句结论 + 一句影响。

    与体检面板共用 ``self_repair.codex_status()`` 同一个口径，
    避免「状态栏说可用、点进去说没装」。带 60 秒进程内缓存，
    刷新页面不会反复跑 ``codex --version``；``force=True`` 用于
    刚点过「检测 / 修复 Codex」之后强制重探。
    """
    from learning import self_repair

    try:
        status = self_repair.codex_status(force=force)
    except Exception as exc:  # noqa: BLE001 - 状态栏出错不能拖垮整个页面
        return {
            "available": False,
            "state": "probe_error",
            "label": "Codex 检测出错",
            "detail": f"{type(exc).__name__}: {exc}",
            "command": "",
            "status_code": "",
        }
    return {
        "available": bool(status.get("available")),
        "state": str(status.get("state") or ""),
        "label": str(status.get("label") or ""),
        "detail": str(status.get("detail") or ""),
        "command": str(status.get("command") or ""),
        "version": str(status.get("version") or ""),
        "status_code": str(status.get("status_code") or ""),
    }


def repair_codex(progress_callback: Any | None = None) -> dict[str, Any]:
    if progress_callback:
        progress_callback("正在检查 Codex 运行环境……")
    status = codex_setup.repair_status()
    if status.get("ok"):
        return {"ok": True, "message": str(status.get("user_message") or "Codex 已可正常使用。"), "detail": status}
    if progress_callback:
        progress_callback("正在安装或修复 Codex CLI……")
    result = codex_setup.install_cli(progress_callback=progress_callback)
    return {
        "ok": bool(result.get("ok")),
        "message": str(result.get("user_message") or result.get("summary") or "Codex 修复处理完成。"),
        "detail": result,
    }


def remote_status() -> dict[str, Any]:
    ui_state = _load_ui_state()
    student_name = str(ui_state.get("student_name") or "").strip()
    school_name = str(ui_state.get("school_name") or "").strip()
    if not student_name:
        raise ValueError("请先保存真实姓名。")
    try:
        payload = cloud_status.fetch_remote_status(student_name, school_name)
    except Exception as exc:
        # 网络失败不抛给界面，但要说清楚「是连不上」而不是「没有记录」。
        return {
            "items": [],
            "identity_warning": {
                "code": "CLOUD_UNAVAILABLE",
                "level": "warn",
                "message": f"云端暂时连不上（{exc}），本地记录不受影响。",
            },
        }
    if not isinstance(payload, dict):
        payload = {}
    # 网络失败不再抛给界面，但要说清楚「是连不上」而不是「没有记录」。
    if payload.get("ok") is False and not payload.get("items"):
        return {
            "items": [],
            "identity_warning": {
                "code": "CLOUD_UNAVAILABLE",
                "level": "warn",
                "message": str((payload.get("error") or {}).get("message") if isinstance(payload.get("error"), dict) else payload.get("error") or "云端暂时不可用，本地记录不受影响。"),
            },
        }
    # v0.9.9：把服务端的身份判定一起带回界面。
    # 「查不到记录」和「身份没绑 / 学校写法不一致」是两件事，学生必须能分清，
    # 否则只会看到一片空白，以为作业丢了。
    return {
        "items": list(payload.get("items") or []),
        "identity_warning": payload.get("identity_warning"),
        "identity": payload.get("identity"),
        "identity_normalized": bool(payload.get("identity_normalized")),
    }


def daily_reminders() -> dict[str, Any]:
    ui_state = _load_ui_state()
    student_name = str(ui_state.get("student_name") or "").strip()
    school_name = str(ui_state.get("school_name") or "").strip()
    if not student_name or not school_name:
        raise ValueError("请先填写姓名和学校。")
    return cloud_status.fetch_daily_reminders(student_name, school_name)


def sync_cloud_profile() -> dict[str, Any]:
    state = _load_ui_state()
    name = str(state.get("student_name") or "").strip()
    school = str(state.get("school_name") or "").strip()
    code = str(state.get("cloud_recovery_code") or "").strip()
    if not name or not school or not code:
        return {"ok": False, "skipped": True, "message": "云端档案尚未绑定。"}
    result = cloud_profile.bind_and_sync(name, school, code)
    state = _load_ui_state()
    state["cloud_profile_updated_at"] = result["updated_at"]
    path_context.UI_STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, **result}


def sync_teacher_assignments() -> dict[str, Any]:
    ui_state = _load_ui_state()
    student_name = str(ui_state.get("student_name") or "").strip()
    school_name = str(ui_state.get("school_name") or "").strip()
    if not student_name or not school_name:
        raise ValueError("请先填写姓名和学校。")
    from workflows import assignment_sync

    cache_path = assignment_sync.default_cache_path()
    previous: dict[tuple[str, int], dict[str, Any]] = {}
    if cache_path and cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8-sig"))
            if (str(cached.get("student_id") or "").strip() == student_name
                    and str(cached.get("school_name") or "").strip() == school_name):
                for item in cached.get("assignments") or []:
                    key = (str(item.get("assignment_id") or ""), int(item.get("task_version") or 0))
                    previous[key] = item
        except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
            previous = {}
    result = assignment_sync.refresh_assignment_rules(student_id=student_name, school_name=school_name)
    assignments = list(result.get("assignments") or [])
    documents = assignment_sync.sync_assignment_documents(assignments)
    saved_by_id = {
        str(item.get("assignment", {}).get("assignment_id") or ""): item
        for item in documents.get("saved") or []
    }
    for item in assignments:
        saved = saved_by_id.get(str(item.get("assignment_id") or ""), {})
        if saved.get("path"):
            item["local_path"] = str(saved["path"])
    if cache_path:
        try:
            cached_payload = json.loads(cache_path.read_text(encoding="utf-8-sig")) if cache_path.exists() else {}
            cached_payload["assignments"] = assignments
            temporary = cache_path.with_suffix(cache_path.suffix + ".tmp")
            temporary.write_text(json.dumps(cached_payload, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(cache_path)
        except (OSError, UnicodeError, json.JSONDecodeError):
            pass
    new_assignments = []
    for item in assignments:
        key = (str(item.get("assignment_id") or ""), int(item.get("task_version") or 0))
        if key in previous:
            continue
        saved = saved_by_id.get(key[0], {})
        new_assignments.append({
            "assignment_id": key[0],
            "task_version": key[1],
            "title": str(item.get("title") or "老师发布的新作业"),
            "priority": int(item.get("priority") or 50),
            "deadline_at": str(item.get("deadline_at") or ""),
            "path": str(saved.get("path") or ""),
        })
    return {
        "ok": bool(result.get("ok")),
        "source": result.get("source"),
        "assignments": assignments,
        "new_assignments": new_assignments,
        "saved": documents.get("saved") or [],
        "errors": documents.get("errors") or [],
        "error": result.get("error"),
    }


def activate_teacher_assignment(path_text: str) -> dict[str, Any]:
    target = Path(str(path_text or "")).resolve()
    allowed_root = (Path(path_context.IMPORTS_DIR) / "teacher_assignments").resolve()
    try:
        target.relative_to(allowed_root)
    except ValueError as exc:
        raise ValueError("作业文件不在教师下发目录中。") from exc
    if not target.is_file() or target.suffix.lower() not in {".md", ".markdown"}:
        raise ValueError("老师发布的作业文件不存在。")
    course = import_md.initialize_course(target)
    _remember_selected_task(target)
    return {"ok": True, "title": str(course.get("title") or target.stem), "path": str(target)}


def acknowledge_reminders(notification_ids: list[str]) -> dict[str, Any]:
    ui_state = _load_ui_state()
    student_name = str(ui_state.get("student_name") or "").strip()
    school_name = str(ui_state.get("school_name") or "").strip()
    if not student_name or not school_name:
        raise ValueError("请先填写姓名和学校。")
    return cloud_status.acknowledge_notifications(student_name, school_name, notification_ids)


def retry_cloud_submission(submission_id: str) -> dict[str, Any]:
    submission = submission_store.get_submission(runtime_context.DB_PATH, submission_id)
    if not submission:
        # 旧 id 被 save_submission_dedup 按 (学生,作业名,来源路径) 物理删掉了，
        # 而 self_check_state/*.json 里记的 submission_id 没人回写 → 学生点「重试
        # 云端提交」必然撞「找不到这条本地提交记录」，且答案已通过不许改，永久卡死。
        # 这里按台账方案回查复活：找同一学生名下、仍处于可重试状态的最新一条记录，
        # 用它替换失效的旧 id。找不到才如实提示重新自查，不再直接抛死路。
        state = _load_ui_state()
        student_id = str(state.get("student_name") or "").strip()
        retryable = {"self_check_passed", "cloud_submit_skipped", "cloud_submit_failed", "submitted"}
        candidates = [
            row for row in submission_store.list_submissions_by_student(runtime_context.DB_PATH, student_id)
            if str(row.get("status") or "") in retryable
        ] if student_id else []
        if candidates:
            revived = sorted(
                candidates,
                key=lambda row: str(row.get("updated_at") or row.get("created_at") or ""),
                reverse=True,
            )[0]
            revived_id = str(revived.get("id") or "").strip()
            if revived_id:
                result = dict(submission_bus.retry(revived_id))
                result["revived_from"] = submission_id
                result["revived_submission_id"] = revived_id
                return result
        raise ValueError(
            "这条本地提交记录已被去重清理，且没有找到可重试的同课程记录。"
            "请回到「作业与自查」重新自查一次（会生成新的提交记录）；"
            "若反复出现，请把这段提示发给老师（错误码 SUBMISSION_RECORD_LOST）。"
        )
    if str(submission.get("status") or "") not in {"self_check_passed", "cloud_submit_skipped", "cloud_submit_failed", "submitted"}:
        raise ValueError("这条记录当前不需要重试云端提交。")
    upload_path = Path(str(submission.get("review_upload_json_path") or ""))
    if not upload_path.is_file() and str(submission.get("status") or "") != "submitted":
        raise ValueError("原上传结果文件已不存在，请重新自查。")
    return submission_bus.retry(submission_id)


def _submission_item_ids(submission: dict[str, Any]) -> list[str]:
    """这条提交涉及哪些视频卡：优先用自查结果里的 ``submitted_video_ids``。"""
    ids: list[str] = []
    raw = str(submission.get("self_check_json") or "").strip()
    if raw:
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError):
            payload = {}
        if isinstance(payload, dict):
            for key in ("submitted_video_ids", "video_ids"):
                values = payload.get(key)
                if isinstance(values, list):
                    ids.extend(str(value).strip() for value in values if str(value).strip())
            single = str(payload.get("video_id") or "").strip()
            if single:
                ids.append(single)
    seen: set[str] = set()
    return [value for value in ids if not (value in seen or seen.add(value))]


def _clear_day_cards_for_legacy_submission(
    submission: dict[str, Any],
    items: dict[str, Any],
    task_config: dict[str, Any],
) -> list[str]:
    """旧版本提交没有卡级指纹时，按「同一天 + 时间不晚于这次提交」回退自查状态。

    时间护栏是必须的：学生撤销之后可能已经重查并通过，那些卡的时间戳比这次
    提交更新，绝不能被这次操作抹掉——否则「撤销一次旧提交」会把他最新的
    自查结果一起清掉，比不撤销还糟。
    """
    cleared: list[str] = []
    raw = str(submission.get("self_check_json") or "").strip()
    if not raw:
        return cleared
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        return cleared
    if not isinstance(payload, dict):
        return cleared
    day_key = str(payload.get("learning_day_key") or "").strip()
    submitted_at = str(submission.get("updated_at") or submission.get("created_at") or "").strip()
    if not day_key or not submitted_at:
        return cleared
    for item_id, item in items.items():
        if not isinstance(item, dict):
            continue
        if str(item.get("day_key") or "") != day_key:
            continue
        card_stamp = str(item.get("self_check_updated_at") or "").strip()
        if card_stamp and card_stamp > submitted_at:
            continue
        if day_submit_store.clear_self_check_state(item, task_config):
            cleared.append(str(item.get("id") or item_id))
    return cleared


def withdraw_submission(submission_id: str, reason: str = "") -> dict[str, Any]:
    """撤销一次误传的提交：本地标记撤销，并把关联的卡退回「未自查」。

    学生原话：「每个视频自查上传后能删除上传」。这里做的是**软撤销**：

    * 提交记录不物理删除（``status='withdrawn'``），版本号不重排，教师端仍能回查；
    * 关联卡片的自查状态清成「未自查」，下次可以直接重查重交；
    * 本地 ``self_check_state/*.json`` 一起删掉，否则下次自查会因为「指纹没变」
      而被整段跳过，学生改完答案还是提交同一份旧结论。

    云端已收件的情况无法撤回（那是教师端的事实），所以回执里明确说明。
    """
    submission = submission_store.get_submission(runtime_context.DB_PATH, submission_id)
    if not submission:
        # 容错：调用方可能传的是云端回执里的 submission_id（快照里两个字段长得像，
        # 排障脚本极易取错）。按回执反查一次，查不到才如实报错。
        submission = submission_store.find_submission_by_cloud_id(runtime_context.DB_PATH, submission_id)
        if submission:
            submission_id = str(submission.get("id") or submission_id)
    if not submission:
        raise ValueError("找不到这条提交记录，刷新后再试。如果一直这样，请重新自查一次。")
    status = str(submission.get("status") or "")
    if status == "withdrawn":
        return {
            "ok": True,
            "already": True,
            "message": "这条提交已经是撤销状态了。",
            "submission_id": submission_id,
        }
    cloud_status = str(submission.get("cloud_status") or "")
    marked = submission_store.mark_submission_withdrawn(
        runtime_context.DB_PATH,
        submission_id,
        runtime_utils.now_text,
        reason=reason,
    )

    # 把卡退回「未自查」。旧版本的 ``source_path`` 记的是 **当天目录** 而不是 md
    # 文件，直接拿它去解析课程必然失败（现场 3 条历史记录全这样），所以要按后缀
    # 判断一下，认不出就退回当前课程。
    source_text = str(submission.get("source_path") or "").strip()
    if source_text and Path(source_text).suffix.lower() not in import_md.MARKDOWN_SUFFIXES:
        source_text = ""
    markdown_text = source_text or str(_load_ui_state().get("learning_md_path") or "").strip()
    cleared_ids: list[str] = []
    authority: dict[str, Any] = {}
    if markdown_text:
        markdown_path = Path(markdown_text)
        try:
            progress = progress_io.load_progress(progress_store.LEARNING_PROGRESS_PATH)
            courses = progress.get("courses") if isinstance(progress.get("courses"), dict) else {}
            course_key = course_adoption.resolve_course_key(courses, markdown_path)
            course = courses.get(course_key) if isinstance(courses, dict) else None
            if isinstance(course, dict):
                task_config: dict[str, Any] = {}
                try:
                    task_config = runtime_context.load_task_config(markdown_path)
                except Exception:
                    task_config = {}
                wanted = set(_submission_item_ids(submission))
                items = course.get("items") if isinstance(course.get("items"), dict) else {}
                for item_id, item in list(items.items()):
                    if not isinstance(item, dict):
                        continue
                    belongs = str(item.get("self_check_submission_id") or "") == submission_id
                    if not belongs and wanted:
                        belongs = str(item.get("id") or item_id) in wanted
                    if not belongs:
                        continue
                    if day_submit_store.clear_self_check_state(item, task_config):
                        cleared_ids.append(str(item.get("id") or item_id))
                if not cleared_ids:
                    # 旧版本产生的记录没有 self_check_submission_id，也没有
                    # submitted_video_ids，只能按「同一天 + 时间不晚于这次提交」回退。
                    # 带上时间护栏：学生撤销之后又重查并通过的卡，绝不能被这次操作抹掉。
                    cleared_ids.extend(
                        _clear_day_cards_for_legacy_submission(
                            submission, items, task_config
                        )
                    )
                if cleared_ids:
                    course["updated_at"] = runtime_utils.now_text()
                    progress_io.save_progress(progress_store.LEARNING_PROGRESS_PATH, progress)
                authority = progress_authority.course_progress_authority(course)
        except Exception as exc:  # noqa: BLE001 - 撤销记录已生效，清状态失败要说明而不是回滚
            write_guard.note_warning(f"撤销提交后清理自查状态失败：{exc}")

    cloud_note = ""
    if cloud_status and cloud_status not in {"withdrawn", ""}:
        cloud_note = "云端已经收到过这份提交，撤销只影响本机记录；如需让老师忽略，请联系老师。"
    message = f"已撤销这条提交{f'，{len(cleared_ids)} 个视频回到「未自查」' if cleared_ids else ''}。"
    if not cleared_ids:
        message = f"{message}这条记录没有可回退的卡片状态（旧版本数据），直接改完答案重新自查即可覆盖。"
    if cloud_note:
        message = f"{message}{cloud_note}"
    return {
        "ok": True,
        "message": message,
        "submission_id": submission_id,
        "cleared_video_ids": cleared_ids,
        "previous_cloud_status": str(marked.get("previous_cloud_status") or cloud_status),
        "authority": authority,
    }


def submission_center(limit: int = 50) -> dict[str, Any]:
    """提交可靠性中心：队列统计 + 每条提交的服务器回执编号。"""
    return submission_bus.center(limit=limit)


def retry_pending_submissions(limit: int = 3) -> dict[str, Any]:
    """按退避计划补传发件箱里到期的任务。"""
    return submission_bus.flush(limit=max(1, min(int(limit or 3), 10)))


def prepare_first_run() -> dict[str, Any]:
    """启动阶段的一次性适配：新版本第一次跑时把老结构的学习记录对齐好。

    放在服务监听之前，但**失败不阻断启动**：迁移动不了只是这份摘要里记一条
    错误，学生照常打开软件，旧数据原样保留（迁移本身先备份、可回滚）。
    """
    from learning import first_run

    try:
        return first_run.prepare(
            config_store.APP_VERSION,
            path_context.DATA_DIR,
            progress_store.LEARNING_PROGRESS_PATH,
        )
    except Exception as exc:  # noqa: BLE001 - 任何异常都不该让软件起不来
        return {"error": f"{type(exc).__name__}: {exc}", "acknowledged": True}


def acknowledge_first_run() -> dict[str, Any]:
    """学生看过升级说明后调用一次，之后不再弹出。"""
    from learning import first_run

    return first_run.acknowledge(path_context.DATA_DIR, config_store.APP_VERSION)


def auto_update_status() -> dict[str, Any]:
    """后台自动更新的当前状态（只读，供界面提示"下次启动生效"）。

    和 :func:`check_update` 的区别：这里**不发网络请求**，只读后台线程写下的状态文件，
    所以界面可以在启动时无成本地调一次。
    """
    from services import auto_updater

    state = auto_updater.load_state()
    return {
        "stage": str(state.get("stage") or ""),
        "current_version": str(state.get("current_version") or config_store.APP_VERSION),
        "ready_version": str(state.get("ready_version") or ""),
        "failures": int(state.get("failures") or 0),
        "next_check_ts": float(state.get("next_check_ts") or 0),
        "text": auto_updater.describe(state),
    }


def check_update() -> dict[str, Any]:
    request = update_check.resolve_manifest_url()
    if not request.manifest_url:
        raise ValueError("当前没有配置更新检查地址，请联系管理员。")
    manifest = update_check.fetch_update_manifest(request.manifest_url)
    portable_url = str(getattr(manifest, "portable_url", "") or "").strip()
    portable_sha = str(getattr(manifest, "portable_sha256", "") or "").strip().lower()
    return {
        "current_version": config_store.APP_VERSION,
        "remote_version": manifest.remote_version,
        "newer": manifest.newer,
        "download_url": manifest.download_url,
        "fallback_url": manifest.fallback_url,
        "file_name": manifest.file_name,
        "sha256": manifest.sha256,
        "changelog": manifest.changelog,
        "force_update": manifest.force_update,
        # 热更新：清单带了便携包就走「下载→解压→自检→下次启动生效」，
        # 不再中断学生当前的使用（G1）。
        "portable_url": portable_url,
        "portable_fallback_url": str(getattr(manifest, "portable_fallback_url", "") or "").strip(),
        "portable_sha256": portable_sha,
        "portable_size_bytes": int(getattr(manifest, "portable_size_bytes", 0) or 0),
        "hot_update_available": bool(portable_url and len(portable_sha) == 64),
    }


# P0-1（2026-11-21）：热更新竞态修复。手动更新（界面点按钮 → web_desktop_app →
# actions.prepare_hot_update）与后台自动更新（services.auto_updater 后台线程 →
# _default_prepare → actions.prepare_hot_update）曾经各走各的路：两条路径同时往
# staging 里写同一个固定名 `0.12.0.zip.download`，下载没完成就占了固定名，失败
# 清理时还可能删掉对方正在写的文件，Windows 上就报 WinError 32。
# 修复收敛在这一处：两条路径唯一的下载入口就是 prepare_hot_update，同一把
# 进程内锁（key "hot-update"）就放在这里，auto_updater 不用再包一层——
# 同一个 key 在同一个 SingleFlight 实例上嵌套调用会自己等自己（死锁），
# 见 services/single_flight.py 的约定。
HOT_UPDATE_FLIGHT_KEY = "hot-update"
_HOT_UPDATE_FLIGHT = single_flight.SingleFlight()

# WinError 32：文件正被另一程序占用。原始报错贴给学生看不懂也做不了什么，
# 统一换成能照着做的中文提示。
FILE_LOCKED_MESSAGE = (
    "更新文件正被占用，无法写入：请先彻底关闭正在运行的 StudyCheck"
    "（含系统托盘里的图标），并暂停杀毒软件的文件扫描，然后重新点更新。"
    "如果刚关掉就重试仍失败，等几秒再试一次。"
)

# os.replace 失败时的退避间隔：重试 3 次，间隔 0.5s → 1s → 2s。
_HOT_UPDATE_REPLACE_DELAYS = (0.5, 1.0, 2.0)


def _is_file_locked_error(exc: BaseException) -> bool:
    """这个异常是不是"文件被占用"（WinError 32）？"""
    if getattr(exc, "winerror", None) == 32:
        return True
    if isinstance(exc, PermissionError):
        return True
    return "[WinError 32]" in str(exc)


def _remove_quietly(path: Path) -> None:
    """删临时文件：文件已被别人删掉、或正被占用删不掉，都不该让更新流程炸掉。"""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _replace_with_retry(source: Path, target: Path) -> None:
    """os.replace 带指数退避：目标文件刚被占用时（杀软扫描/旧进程未退出），
    等 0.5s → 1s → 2s 各重试一次；3 次重试都失败才把原始异常抛出去。"""
    last_error: OSError | None = None
    for attempt in range(len(_HOT_UPDATE_REPLACE_DELAYS) + 1):
        try:
            os.replace(source, target)
            return
        except PermissionError as exc:
            last_error = exc
            if attempt < len(_HOT_UPDATE_REPLACE_DELAYS):
                time.sleep(_HOT_UPDATE_REPLACE_DELAYS[attempt])
        except OSError:
            raise
    assert last_error is not None
    raise last_error


def _unique_download_path(final_path: Path) -> Path:
    """下载先写唯一临时名，校验通过后再 os.replace 到固定名。
    两次更新并发时，各自写各自的临时文件，互不覆盖、互不删除。"""
    return final_path.with_suffix(final_path.suffix + f".{uuid.uuid4().hex[:12]}.download")


def _update_urlopen(request: urllib.request.Request, timeout: float):
    """更新包下载显式「不走系统代理」。

    ``urllib.request.urlopen`` 会读取 Windows 系统代理设置：学生机上开着
    127.0.0.1:7897 这类本地代理、而代理没启动或不通时，更新下载会卡在 0 字节
    直到超时（e2e 已实测复现）。更新包是公网 HTTPS 直连地址，这里用空
    ProxyHandler 建一个独立的 opener，绕开系统代理；真失败时给出可操作提示。
    只用于更新下载链路，其它云端调用保持原样。
    """
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        return opener.open(request, timeout=timeout)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(
            "下载失败：网络或代理不可用（已尝试直连，请关闭系统代理或稍后重试）。"
        ) from exc


def prepare_hot_update(
    manifest: dict[str, Any],
    progress_callback: Any | None = None,
    *,
    base: str | Path | None = None,
) -> dict[str, Any]:
    """把新版本预置到本地，等下次启动生效（不打断当前使用）。

    手动更新与后台自动更新共用同一把进程内锁（``HOT_UPDATE_FLIGHT_KEY``）：
    并发调用时只有一个真正下载，其余等它的结果，不会再有两条路径同时写
    同一个 staging 文件。真正的步骤在 :func:`_prepare_hot_update_impl`。
    """
    return _HOT_UPDATE_FLIGHT.run(
        HOT_UPDATE_FLIGHT_KEY,
        lambda: _prepare_hot_update_impl(manifest, progress_callback, base=base),
    )


def _prepare_hot_update_impl(
    manifest: dict[str, Any],
    progress_callback: Any | None = None,
    *,
    base: str | Path | None = None,
) -> dict[str, Any]:
    """把新版本预置到本地，等下次启动生效（不打断当前使用）。

    ``base`` 可注入版本根目录（默认按当前 exe 推断）。生产调用不传；
    端到端测试传临时目录，避免往 `%LOCALAPPDATA%\\StudyCheck` 写 pending。

    六步：下载便携包 → 校验 SHA-256 → 解压 → 登记到 versions/<版本> →
    跑 ``--self-check`` → 写 pending.json。任何一步失败都不动 current.json，
    学生继续用旧版本，不会被卡住。

    返回 ``{"mode": "hot", ...}``；清单没有便携包时抛 ValueError，
    调用方应回落到安装包流程。
    """
    version = str(manifest.get("remote_version") or manifest.get("version") or "").strip()
    # 主通道 + 兜底通道都要试。以前只取一个 port_url，主通道（GitHub）在
    # 学生网络里 404/超时时，便携包明明有服务器兜底地址也会直接失败，
    # 整个热更新被判定为“网络不可用”。安装包链路一直按顺序重试多源，
    # 这里对齐成同样的语义。
    urls = list(
        dict.fromkeys(
            value
            for value in (
                str(manifest.get("portable_url") or "").strip(),
                str(manifest.get("portable_fallback_url") or "").strip(),
            )
            if value
        )
    )
    expected = str(manifest.get("portable_sha256") or "").strip().lower()
    if not version or not urls or len(expected) != 64:
        raise ValueError("清单缺少便携更新包地址或 SHA-256，已回落到安装包更新。")

    from update import version_manager as version_manager

    # base 可注入：E2E 用临时目录，生产按当前 exe 推断（不传即老行为）
    base = Path(base).expanduser().resolve() if base else (version_manager.resolve_base_for_exe() or version_manager.default_base_dir())
    layout = version_manager.ensure_layout(base)
    archive = layout.staging_dir / f"{version_manager.safe_version(version)}.zip"
    archive.parent.mkdir(parents=True, exist_ok=True)
    temporary = _unique_download_path(archive)

    source_errors: list[str] = []
    source_exceptions: list[Exception] = []
    for source_index, url in enumerate(urls, start=1):
        hasher = hashlib.sha256()
        downloaded = 0
        try:
            request = urllib.request.Request(url, headers={"Cache-Control": "no-cache", "Pragma": "no-cache"})
            with _update_urlopen(request, 30) as response, temporary.open("wb") as output:
                total = int(response.headers.get("Content-Length") or 0)
                while True:
                    chunk = response.read(256 * 1024)
                    if not chunk:
                        break
                    downloaded += len(chunk)
                    if downloaded > MAX_UPDATE_BYTES:
                        raise ValueError("更新包超过 512 MiB 安全上限。")
                    output.write(chunk)
                    hasher.update(chunk)
                    if progress_callback:
                        percent = int(downloaded * 100 / total) if total else 0
                        prefix = "正在下载更新" if len(urls) == 1 else f"正在下载更新（源 {source_index}/{len(urls)}）"
                        progress_callback(f"{prefix}：{percent}%" if total else f"{prefix}：已下载 {downloaded // 1024 // 1024} MB")
            if hasher.hexdigest().lower() != expected:
                raise ValueError("更新包校验失败，已拒绝安装。")
            _replace_with_retry(temporary, archive)
            break
        except Exception as exc:  # noqa: BLE001 - 换下一个源继续，最后一并报错
            source_errors.append(f"{url} -> {exc}")
            source_exceptions.append(exc)
            _remove_quietly(temporary)
            if source_index < len(urls):
                if progress_callback:
                    progress_callback(f"源 {source_index} 不可用，正在切换备用下载源……")
                continue
            if any(_is_file_locked_error(item) for item in source_exceptions):
                raise ValueError(FILE_LOCKED_MESSAGE) from exc
            raise ValueError(
                "下载失败：所有更新源都不可用（"
                + "；".join(source_errors[-2:])
                + "）。请稍后重试，或联系老师获取安装包。"
            ) from exc

    try:
        if progress_callback:
            progress_callback("正在解压新版本……")
        unpacked = layout.staging_dir / f"{version_manager.safe_version(version)}.unpack"
        if unpacked.exists():
            shutil.rmtree(unpacked, ignore_errors=True)
        unpacked.mkdir(parents=True, exist_ok=True)
        unpacked_bytes = _safe_extract_zip(archive, unpacked)
        # 便携包可能把内容包在单层目录里，剥掉这一层
        inner = _single_root_dir(unpacked)
        source = inner or unpacked

        if progress_callback:
            progress_callback("正在校验新版本……")
        # 核对必须发生在登记（rmtree + os.replace 覆盖版本目录）之前：
        # 原来的顺序是先 register_version 再读包内 version.json，一旦不一致虽会
        # 「拒绝激活」，但版本目录已经被换掉了，正是 9.21 要避免的「先替换后核对」。
        pre_marker_path = Path(source) / "system" / "version.json"
        try:
            pre_marker = json.loads(pre_marker_path.read_text(encoding="utf-8-sig"))
            pre_version = str(pre_marker.get("version") or "").strip()
        except (OSError, ValueError, TypeError):
            pre_version = ""
        pre_marker_required = version_manager.version_tuple(version) >= (0, 9, 21)
        if (pre_version and pre_version != version) or (pre_marker_required and pre_version != version):
            version_manager.write_pending(
                base, version, ok=False,
                message=f"package marker {pre_version or 'missing'} != manifest {version}",
            )
            raise ValueError("更新包内部版本号与更新清单不一致，已拒绝替换旧版本。")

        if progress_callback:
            progress_callback("正在登记新版本……")
        info = version_manager.register_version(base, version, source)
        if not info.get("ready"):
            raise ValueError("新版本里没有找到可执行的 StudyCheck.exe。")

        marker_path = Path(str(info["path"])) / "system" / "version.json"
        try:
            marker = json.loads(marker_path.read_text(encoding="utf-8-sig"))
            packaged_version = str(marker.get("version") or "").strip()
        except (OSError, ValueError, TypeError):
            packaged_version = ""
        marker_required = version_manager.version_tuple(version) >= (0, 9, 21)
        if (packaged_version and packaged_version != version) or (marker_required and packaged_version != version):
            version_manager.write_pending(
                base, version, ok=False,
                message=f"package marker {packaged_version or 'missing'} != manifest {version}",
            )
            raise ValueError("更新包内部版本号与更新清单不一致，已拒绝替换旧版本。")

        if progress_callback:
            progress_callback("正在自检新版本……")
        # 离线测试跑不了真实 exe，用环境变量跳过这一步（生产环境不会设置）。
        if os.environ.get("STUDYCHECK_SELF_CHECK_SKIP", "").strip() == "1":
            check_ok = True
            check_output = "self-check skipped by environment flag"
        else:
            check = subprocess.run(
                [info["exe"], "--self-check"],
                capture_output=True,
                text=True,
                timeout=120,
            )
            check_ok = check.returncode == 0
            check_output = (check.stdout or "") + (check.stderr or "")
        if not check_ok:
            version_manager.write_pending(base, version, ok=False, message=check_output[-500:])
            raise ValueError("新版本自检未通过，已保持当前版本不变。")
        # A package can be structurally healthy but still contain an old
        # embedded APP_VERSION (for example a stale build cache uploaded under
        # a new filename).  Activating it makes the next launch continue to
        # display the old number and repeatedly offer the same update.
        version_match = re.search(r"\bversion=([0-9A-Za-z._+-]+)", check_output)
        if version_match and version_match.group(1) != version:
            version_manager.write_pending(
                base, version, ok=False,
                message=f"package version {version_match.group(1)} != manifest {version}",
            )
            raise ValueError("更新包内部版本号与更新清单不一致，已拒绝替换旧版本。")

        pending = version_manager.write_pending(base, version, ok=True, message="self-check passed")
        shutil.rmtree(unpacked, ignore_errors=True)
        return {
            "mode": "hot",
            "version": version,
            "base": str(base),
            "path": info["path"],
            "exe": info["exe"],
            "sha256": expected,
            "unpacked_bytes": unpacked_bytes,
            "source_url": url,
            "pending": pending,
            "message": "新版本已就绪，下次启动自动生效（当前使用不受影响）。",
        }
    except Exception as exc:
        if isinstance(exc, ValueError):
            raise
        if _is_file_locked_error(exc):
            raise ValueError(FILE_LOCKED_MESSAGE) from exc
        raise ValueError(f"热更新准备失败：{exc}")
    finally:
        _remove_quietly(temporary)


def _single_root_dir(root: Path) -> Path | None:
    """便携包若把所有内容包在一层目录里，返回该目录；否则返回 None。

    注意 ``system`` 本身就是便携包的合法顶层目录（安装后就是
    ``<安装目录>/system/StudyCheck.exe``），不能当成多余的一层剥掉，
    否则版本目录里会直接躺着 exe，后面找入口、迁移数据全乱。
    """
    entries = [item for item in root.iterdir() if item.name not in {"__MACOSX"}]
    if len(entries) != 1 or not entries[0].is_dir():
        return None
    inner = entries[0]
    if inner.name.lower() == "system":
        return None
    if (inner / "system").exists():
        return inner
    return None


def download_update(manifest: dict[str, Any], progress_callback: Any | None = None) -> dict[str, str]:
    """下载更新包。

    清单里的 ``download_url`` 通常是 GitHub Release；一旦发布没跟上或 GitHub
    不可达，只认主地址会让更新直接失败，即使镜像站其实可用。这里按
    「主地址 → 备用地址」依次尝试，任一成功且 SHA-256 对得上就收下。
    """
    candidates = [
        str(url or "").strip()
        for url in (manifest.get("download_url"), manifest.get("fallback_url"))
        if str(url or "").strip()
    ]
    candidates = list(dict.fromkeys(candidates))
    expected = str(manifest.get("sha256") or "").strip().lower()
    if not candidates or len(expected) != 64:
        raise ValueError("更新清单缺少有效下载地址或 SHA-256 校验码。")
    file_name = Path(str(manifest.get("file_name") or "StudyCheckSetup-update.exe")).name
    updates_dir = path_context.USER_DATA_DIR / "updates"
    updates_dir.mkdir(parents=True, exist_ok=True)
    target = updates_dir / file_name
    temporary = _unique_download_path(target)
    last_error: Exception | None = None
    for index, url in enumerate(candidates):
        hasher = hashlib.sha256()
        downloaded = 0
        try:
            request = urllib.request.Request(url, headers={"Cache-Control": "no-cache", "Pragma": "no-cache"})
            # 主源（通常是 GitHub）在部分校园网里会被代理挡成 502 或直接超时，
            # 给它一个短超时，连不上就尽快让位给备用源，别让学生干等。
            timeout = 8 if index == 0 else 20
            with _update_urlopen(request, timeout) as response, temporary.open("wb") as output:
                total = int(response.headers.get("Content-Length") or 0)
                if total > MAX_UPDATE_BYTES:
                    raise ValueError("更新包超过 512 MiB 安全上限。")
                while True:
                    chunk = response.read(256 * 1024)
                    if not chunk:
                        break
                    downloaded += len(chunk)
                    if downloaded > MAX_UPDATE_BYTES:
                        raise ValueError("更新包超过 512 MiB 安全上限。")
                    output.write(chunk)
                    hasher.update(chunk)
                    if progress_callback:
                        percent = int(downloaded * 100 / total) if total else 0
                        progress_callback(f"正在下载更新：{percent}%" if total else f"已下载 {downloaded // 1024 // 1024} MB")
            if hasher.hexdigest().lower() != expected:
                raise ValueError("更新包校验失败，已拒绝安装。")
            _replace_with_retry(temporary, target)
            return {"installer_path": str(target), "sha256": expected, "source_url": url}
        except Exception as exc:  # 主地址失败就换备用地址
            last_error = exc
            if progress_callback and len(candidates) > 1:
                progress_callback("当前下载地址不可用，正在尝试备用地址……")
            continue
        finally:
            _remove_quietly(temporary)
    if last_error is not None and _is_file_locked_error(last_error):
        raise ValueError(FILE_LOCKED_MESSAGE) from last_error
    raise ValueError(f"更新包下载失败：{last_error}")


def answer_window_status(markdown_path: Path, day_key: str, video_id: str = "") -> dict[str, Any]:
    """读取指定视频作业的绝对作答窗口。"""
    return playback_service.answer_window_state(
        runtime_context.DATA_DIR / "playback_sessions.json",
        markdown_path,
        day_key,
        video_id=video_id,
    )


def _require_answer_window_open(markdown_path: Path, day_key: str, video_id: str = "") -> dict[str, Any]:
    """作答窗口口径：未核验允许暂存草稿，只有窗口冻结才拒绝修改。

    与播放页 ``PlaybackController._require_open_learning_window`` 保持同一口径：
    窗口还没开（视频未通过观看核验）时不再报错拒绝，答案照样落盘，只是标记
    ``pending=True``，由提交环节再校验；窗口已冻结（20 分钟用尽）才拒绝。
    """
    window = answer_window_status(markdown_path, day_key, video_id)
    if not window.get("enabled"):
        window["pending"] = True
        return window
    if window.get("frozen"):
        raise ValueError(str(window.get("frozen_text") or "作答窗口已结束，作业已冻结。"))
    window["pending"] = False
    return window


def _day_key_for_item(course: dict[str, Any], item_id: str) -> str:
    item = next((entry for entry in course.get("items", []) if str(entry.get("id")) == item_id), None)
    return str((item or {}).get("day_key") or "")


def answer_window_evidence(markdown_path: Path, day_key: str, submitted_ids: list[str]) -> list[dict[str, Any]]:
    """Record timing and changed fields for only the videos in this submission."""
    evidence = []
    md_sha = playback_service.markdown_sha256(markdown_path)
    context = resubmit_gate.current_context()
    try:
        course = course_view.get_learning_course(markdown_path, sync=False)
        video_urls = {str(item.get("id") or ""): str(item.get("url") or "").strip()
                      for item in course.get("items") or [] if isinstance(item, dict)}
    except Exception:
        video_urls = {}
    for video_id in submitted_ids:
        window = answer_window_status(markdown_path, day_key, video_id)
        record = {"markdown_path": str(markdown_path), "day_key": day_key, "video_id": video_id}
        request = resubmit_gate.latest_request(record, context)
        current_homework = progress_store.load_video_homework(markdown_path, video_id)
        current_answers = {str(key): str(value or "") for key, value in current_homework.items()
                           if key not in {"attachments", "updated_at"} and isinstance(value, str)}
        initial = (request or {}).get("answer_snapshot") or {}
        before = initial.get("answers") if isinstance(initial.get("answers"), dict) else {}
        before_attachments = initial.get("attachments") if isinstance(initial.get("attachments"), dict) else {}
        current_attachments = current_homework.get("attachments") if isinstance(current_homework.get("attachments"), dict) else {}
        def attachment_ids(values: Any) -> list[tuple[str, str, int]]:
            if not isinstance(values, list):
                return []
            return sorted((str(item.get("sha256") or ""), str(item.get("file_name") or item.get("name") or ""),
                           int(item.get("size") or 0))
                          for item in values if isinstance(item, dict))
        changed_attachments = sorted(key for key in set(before_attachments) | set(current_attachments)
                                     if attachment_ids(before_attachments.get(key)) != attachment_ids(current_attachments.get(key)))
        keys = set(before) | set(current_answers)
        evidence.append({
            "video_id": video_id,
            "video_url": video_urls.get(video_id, ""),
            "markdown_sha256": md_sha,
            "timing_status": ("teacher_approved" if window.get("granted") else
                              "expired" if window.get("frozen") else "within_window"),
            "window_expires_at": window.get("expires_at"),
            "request_id": str((request or {}).get("request_id") or ""),
            "changed_fields": sorted(key for key in keys if str(before.get(key) or "") != current_answers.get(key, "")) if request else [],
            "changed_attachments": changed_attachments if request else [],
            "before_field_count": sum(bool(str(value or "").strip()) for value in before.values()),
            "after_field_count": sum(bool(value.strip()) for value in current_answers.values()),
        })
    return evidence


def submit_readiness(day_key: str, video_id: str = "", video_ids: list[str] | None = None) -> dict[str, Any]:
    """Pre-submit checklist: what is still blocking this learning day.

    这里曾经调用 ``workflows.day_submit.course_day_readiness``，但那个模块只有
    ``regenerate_day_submission`` —— 函数不存在，导致 ``/api/submit-readiness``
    **每次都抛 AttributeError 返回 400**，前端只能显示「暂时无法读取提交条件」，
    进而让「还差什么才能提交」面板永远是空的。真正的实现在
    ``learning.day_submit_store``。

    每个视频有独立作答窗口。过期只冻结该视频编辑；已保存答案仍可
    参加按天自查与提交，因此窗口状态只作信息展示，不额外阻断清单。
    """
    markdown_path, course = _current_course(sync=False)
    if not day_key or day_key == video_items.LEARNING_ALL_DAYS_KEY:
        raise ValueError("请选择具体学习日后再检查。")
    selected_video_id = str(video_id or "").strip()
    selected_video_ids = {str(value).strip() for value in (video_ids or []) if str(value).strip()}
    if selected_video_id:
        selected_video_ids.add(selected_video_id)
    # 保留「多选」与「老的单卡/整天」的区别：只有 video_ids 为 None 才是老口径。
    # 传了空列表说明学生在多选面板里一张都没勾，交给 store 明确拒绝，
    # 不能悄悄退化成「整天自查」。
    result = day_submit_store.course_day_readiness(
        markdown_path,
        day_key,
        selected_video_id,
        None if video_ids is None else sorted(selected_video_ids),
    )
    checks = list(result.get("checks") or [])
    items = course.get("items") or {}
    day_items = items.values() if isinstance(items, dict) else items
    windows = []
    for item in day_items:
        if not isinstance(item, dict) or str(item.get("day_key") or "") != day_key:
            continue
        if item.get("active", True) is False:
            continue
        item_video_id = str(item.get("id") or "")
        if not item_video_id or (selected_video_ids and item_video_id not in selected_video_ids):
            continue
        windows.append({
            "video_id": item_video_id,
            "title": str(item.get("title") or item_video_id),
            **answer_window_status(markdown_path, day_key, item_video_id),
        })
    result["answer_windows"] = windows
    for window in windows:
        checks.append({
            "code": f"answer_window:{window['video_id']}",
            "level": "info",
            "label": f"{window['title']} · {window.get('duration_label') or '20分钟'}作答窗口",
            "passed": True,
            "detail": "已结束；不能再编辑本视频，已保存答案可参加按天自查" if window.get("frozen") else str(window.get("remaining_text") or "请先完成本视频观看核验"),
        })
    result["checks"] = checks
    result["ready"] = bool(result.get("ready")) and all(bool(item.get("passed")) for item in checks)
    # 前端(app.js:577)按 Array.isArray(data.warnings) 读取「N 项提醒」。本地 store
    # 目前没有 warn 级别的收集逻辑，补一个空列表保证字段存在、前端不崩；若以后
    # course_day_readiness 自己返回 warnings，setdefault 不会覆盖真实数据。
    result.setdefault("warnings", [])
    return result


def run_self_check(
    day_key: str,
    progress_callback: Any | None = None,
    video_id: str = "",
    video_ids: list[str] | None = None,
    self_assessment: str = "",
) -> dict[str, Any]:
    if not day_key or day_key == video_items.LEARNING_ALL_DAYS_KEY:
        raise ValueError("请选择具体学习日后再自查提交。")
    # 学生自评（2026-11-20）：提交前写的一句判断，随提交交给老师，
    # 老师看到的就不再只是模型的转述。前端限 300 字，这里保留换行、
    # 去掉只含空白的行，并再截一次，避免超长文本拖垮上传 JSON。
    student_self_assessment = "\n".join(
        line.strip() for line in str(self_assessment or "").splitlines() if line.strip()
    )[:500]
    # 多选面板一张都没勾时不要继续：否则会按整天范围自查并提交所有卡。
    # 放在读档案/课程之前，参数错误不会被「还没填姓名」之类的提示盖掉。
    if video_ids is not None and not any(str(value).strip() for value in video_ids):
        raise ValueError("请至少选择一张作业卡后再自查。")
    ui_state = _load_ui_state()
    student_name = str(ui_state.get("student_name") or "").strip()
    school_name = str(ui_state.get("school_name") or "").strip()
    if not student_name or not school_name:
        raise ValueError("请先在个人资料中填写姓名和学校。")
    markdown_path, course = _current_course()
    # 各视频只冻结答案修改；已经保存的答案仍允许按天自查和提交。
    course_dir = Path(str(course.get("download_dir") or "")).resolve()
    source_path = file_locator.day_video_dir(course, day_key, course_dir).resolve()
    if not source_path.exists():
        source_path = course_dir
    day_label = next((str(item.get("day_label") or "") for item in course.get("items", []) if str(item.get("day_key")) == day_key), video_items.day_label(day_key))
    if progress_callback:
        progress_callback("正在生成正式提交文件……")
    bundle = day_submit.regenerate_day_submission(markdown_path, day_key, video_id, video_ids)
    if bundle.get("unchanged_only"):
        # 自查已通过且内容没改时不再消耗 Codex，但必须允许学生重试上次未确认的
        # 云端提交。网络失败不能逼学生改答案，也不能要求重新做一遍自查。
        previous_ids = [
            str(value).strip()
            for value in (bundle.get("previous_submission_ids") or [])
            if str(value).strip()
        ]
        if not previous_ids:
            raise ValueError(str(bundle.get("message") or "本次没有新增或修改的内容，无需重复自查。"))
        outcomes: list[dict[str, Any]] = []
        for previous_id in previous_ids:
            try:
                outcomes.append(dict(submission_bus.retry(previous_id)))
            except (OSError, RuntimeError, ValueError) as exc:
                outcomes.append({"ok": False, "submission_id": previous_id, "error": str(exc)})
        succeeded = [item for item in outcomes if item.get("ok") is True]
        # 失败分两种，处置必须不同：
        #   ①「找不到这条本地提交记录」→ 本地记录被去重物理删了，重试永远失败，
        #      只能清标记重走一遍完整自查（否则学生永久卡死）；
        #   ② 网络/云端失败 → 本地记录还在，等网络好了再点一次就交上了。
        # 以前两种情况共用①的处理，结果是一次断网就会把「已通过」标记清掉、
        # 逼学生把答案重做一遍，清不掉时还会抛异常把 UI 打爆。
        missing_record = any(
            "找不到这条本地提交记录" in str(item.get("error") or "") for item in outcomes
        )
        if not succeeded and not missing_record:
            # 两个提交同时断网时错误文案一样，去重后再拼，避免给学生看
            # 「无法连接云端；无法连接云端」这种重复句。
            errors: list[str] = []
            for item in outcomes:
                text = str(item.get("error") or "").strip()
                if text and text not in errors:
                    errors.append(text)
            cloud = {
                "ok": False,
                "error": "；".join(errors) or "云端提交失败，请稍后重试。",
                "retryable": True,
                "retry_of_unchanged_self_check": True,
            }
            return {
                "passed": True,
                "check_status": "passed",
                "summary": "答案未改动，已保留上次自查结果；云端提交未成功，可在提交中心重试。",
                "issues": [],
                "suggestions": ["网络恢复后在提交中心点「重试」即可，不需要改动答案。"],
                "report_path": "",
                "cloud": cloud,
                "cloud_retry_results": outcomes,
                "replaced": False,
                "deadline": bundle.get("deadline") or {},
                "overdue": bool((bundle.get("deadline") or {}).get("overdue")),
            }
        if not succeeded:
            # 本地提交记录已被去重清掉：``save_submission_dedup`` 会物理删除同
            # (学生, 作业名, 来源路径) 下的其他行，而 ``self_check_state/*.json``
            # 里记的 submission_id 没有任何人回写。此时只报「找不到这条本地提交
            # 记录」会把学生**永久卡死**——答案已通过不许改，重试又必然失败。
            # 正确做法：清掉这批卡的「已通过」标记，重新走一遍完整自查，
            # 生成新的提交记录，学生才交得上去。
            cleared = day_submit_store.reset_day_self_check(
                markdown_path,
                day_key,
                [str(value) for value in (bundle.get("unchanged_video_ids") or []) if str(value)],
            )
            bundle = day_submit.regenerate_day_submission(markdown_path, day_key, video_id, video_ids)
            if bundle.get("unchanged_only"):
                # 标记清不掉（状态文件被占用/只读），如实说清楚并给出可行动出路。
                raise ValueError(
                    "上次的自查记录已丢失，且无法自动重建。"
                    "请任选一题的答案改动任意一个字后重新自查，"
                    "或把这条提示发给老师（错误码 SUBMISSION_RECORD_LOST）。"
                )
            # 落到下面的正常自查流程：这次会重新生成提交记录并上传。
        else:
            cloud = succeeded[-1]
            cloud["retry_of_unchanged_self_check"] = True
            return {
            "passed": True,
            "check_status": "passed",
            "summary": "答案未改动，已保留上次自查结果并重试云端提交。",
            "issues": [],
            "suggestions": [],
            "report_path": "",
            "cloud": cloud,
            "cloud_retry_results": outcomes,
            "replaced": False,
            "deadline": bundle.get("deadline") or {},
            "overdue": bool((bundle.get("deadline") or {}).get("overdue")),
        }
    ready, reason = _validate_submit_bundle(bundle)
    if not ready:
        raise ValueError(reason)
    fields = {
        "student_name": student_name,
        "student_id": student_name,
        "class_name": "",
        "school_name": school_name,
        "assignment_name": runtime_utils.assignment_name_from_markdown_path(markdown_path),
        "source_path": str(source_path),
        "course_source_path": str(course_dir),
        "source_kind": "learning_course",
        "learning_md_path": str(markdown_path),
        "learning_day_key": day_key,
        "learning_day_label": day_label,
    }
    # 「做了几个就交几个」：把本次实际提交的视频范围一并交给自查，
    # 让 Codex 只按这批视频评分，未做的视频不算缺交、不扣分。
    submitted_ids = [str(value) for value in (bundle.get("submitted_video_ids") or []) if str(value)]
    if submitted_ids:
        fields["learning_submitted_video_ids"] = ",".join(submitted_ids)
    # 只把本次提交的视频目录交给自查索引：同一天里以前交过、已经通过的视频
    # 不该再被拉进来重判一次（学生会遇到"翻旧账"式的误报）。
    submitted_dirs = [str(value) for value in (bundle.get("submitted_task_dirs") or []) if str(value)]
    if submitted_dirs:
        fields["learning_submitted_task_dirs"] = ";".join(submitted_dirs)
    # 正式提交材料可能位于当前视频目录的同级/上级 ``05_submit`` 中。
    # 过去只让索引器从 source_path 递归扫描；单卡自查时 source_path 往往就是
    # ``DayXX/VideoXXX``，因此明明已经生成了正式材料，Codex 看到的文件清单仍为空。
    # 显式传入本次生成文件，避免再依赖目录层级和扫描范围猜测。
    submit_markdown = str(bundle.get("submit_markdown") or "").strip()
    if submit_markdown:
        fields["learning_submit_markdown"] = submit_markdown
    requirements_path = runtime_context.ensure_review_requirements(markdown_path)
    fields["review_requirements_path"] = str(requirements_path)
    fields["review_docs"] = "\n".join([requirements_path.name, *submit_review.find_review_documents(course_dir)][:20])
    fields, _requirements_log = submit_review.attach_learning_requirements(fields)
    if progress_callback:
        progress_callback("Codex 正在检查作业，可能需要几分钟……")
    # Codex 没额度/未登录时不能把学生卡死：按配置可以「跳过 AI 自查」直接提交，
    # 交上去标成待老师人工复核；没开这个配置才明确报错并给出开启方式。
    check = codex_setup.check_cli()
    if not check.get("ok"):
        user_message = str(check.get("user_message") or "Codex CLI 当前不可用，请先完成检测。")
        if not submit_review.codex_unavailable_submit_allowed():
            raise ValueError(
                f"{user_message} 当前设置为「不自查不提交」；"
                "如需先把作业交给老师人工复核，请在设置中打开「Codex 不可用时仍可提交」。"
            )
        submission_id = uuid.uuid4().hex[:12]
        # 没有 AI 评分，但「学到第几张」「每题答了什么」仍要带给老师：
        # 这两个字段必须在上传 JSON 生成前写进结果，否则载荷里是空的。
        unavailable_result, report_path, upload_json_path = submit_review.save_unavailable_report(
            submission_id,
            fields,
            check.get("command_status") or {},
            progress_marker=bundle.get("progress_marker") if isinstance(bundle.get("progress_marker"), dict) else None,
            answers=bundle.get("submitted_answers") if isinstance(bundle.get("submitted_answers"), dict) else None,
            summary="本机 Codex 不可用，已跳过 AI 自查提交，等待老师人工复核。",
        )
        # 自评必须跟着走：跳过 AI 自查的时候，老师能看到的就只有学生自己这句话。
        if student_self_assessment:
            unavailable_result["student_self_assessment"] = student_self_assessment
        submission, replaced = submit_review.save_local_submission(
            submission_id,
            fields,
            unavailable_result,
            source_path,
            source_path,
            upload_json_path,
        )
        remote = dict(submission_bus.deliver(submission))
        return {
            "passed": False,
            "check_status": str(unavailable_result.get("status") or "self_check_error"),
            "summary": "Codex 不可用，已跳过 AI 自查并提交，等待老师人工复核。",
            "technical_error": None,
            "issues": [],
            "suggestions": [],
            "report_path": str(report_path),
            "cloud": remote,
            "replaced": replaced,
            "deadline": bundle.get("deadline") or {},
            "overdue": bool((bundle.get("deadline") or {}).get("overdue")),
            "self_check_state_error": "",
            "codex_unavailable": True,
        }
    result = submit_review.run_student_codex_check(source_path, fields)
    if student_self_assessment:
        result["student_self_assessment"] = student_self_assessment
    result["answer_window_evidence"] = answer_window_evidence(markdown_path, day_key, submitted_ids)
    # 综合进度口径：以学生这次上传的最新一张卡为准。把它一起交给自查结果，
    # 云端提交记录里就带着「我学到第几张」，教师端据此核对后台。
    progress_marker = bundle.get("progress_marker") if isinstance(bundle.get("progress_marker"), dict) else {}
    if progress_marker:
        result["progress_marker"] = progress_marker
    # 答案正文与附件清单随自查结果一起上云：教师端后台要能逐卡看到「学生答了什么」，
    # 只看到「已填写」无法判断作业质量，也没法在批改前先了解进度。
    submitted_answers = bundle.get("submitted_answers")
    if isinstance(submitted_answers, dict) and submitted_answers:
        result["answers"] = submitted_answers
    submission_id = uuid.uuid4().hex[:12]
    outputs = submit_review.save_review_outputs(submission_id, fields, result, source_path)
    submission, replaced = submit_review.save_local_submission(
        submission_id, fields, result, source_path, source_path, outputs["upload_json_path"]
    )
    # 注意：这里不能再默认 {"skipped": True}。
    # 以前只要自查没通过（含 stale/error/failed），云端根本没被调用，前端却按
    # skipped 渲染成「未提交云端（云端未配置）」——地址其实配好了，是文案骗人。
    # 现在用 attempted 区分「没尝试提交」与「配置了但跳过/失败」。
    remote: dict[str, Any] = {
        "ok": False,
        "attempted": False,
        "skipped": False,
        "reason": "本次自查未通过，未向云端提交。",
    }
    check_status = str(result.get("status") or "")
    passed = result.get("passed") is True
    self_check_state_error = ""
    # 放宽提交门槛：自查通过（passed）或基本通过（warning）都允许提交云端，
    # 不再要求 100% 满分才提交；failed/error/needs_manual_review 保留本地并提示可重试。
    if passed or check_status in ("passed", "warning"):
        # v0.9.9：记下「这批视频带着什么内容通过」。下次提交同一天时，内容没改的
        # 视频整条跳过，不再被拉进自查重判（「翻旧账」）。失败不写，改了会重查。
        try:
            day_submit.mark_day_self_check_passed(markdown_path, day_key, submitted_ids, submission_id)
        except Exception as exc:
            # 写记录失败不能挡住云端提交，但也不能像以前那样整段吞掉：
            # 一旦这条链路又断（比如工作流漏导出函数），学生会看到「自查通过」
            # 却永远显示未自查，却没有任何线索。把原因带回去给界面显示。
            self_check_state_error = str(exc)
        if progress_marker:
            # 同一份位置也记到课程进度上：云档案同步后，即使教师端暂时读不到
            # 提交记录，也能看到「学生学到第几张卡」。
            day_submit.remember_progress_marker(markdown_path, progress_marker)
        if progress_callback:
            progress_callback("自查完成，正在提交云端……")
        remote = dict(submission_bus.deliver(submission))
        remote["attempted"] = True
    _push_profile_best_effort()
    return {
        "passed": passed,
        "check_status": check_status,
        "summary": str(result.get("summary") or "自查完成"),
        "technical_error": result.get("technical_error") if isinstance(result.get("technical_error"), dict) else None,
        "issues": result.get("issues") or [],
        "suggestions": result.get("suggestions") or [],
        "report_path": str(outputs["report_path"]),
        "cloud": remote,
        "replaced": replaced,
        "deadline": bundle.get("deadline") or {},
        "overdue": bool((bundle.get("deadline") or {}).get("overdue")),
        "self_check_state_error": self_check_state_error,
    }


def _validate_submit_bundle(bundle: dict[str, Any]) -> tuple[bool, str]:
    path = Path(str(bundle.get("submit_markdown") or ""))
    if not path.is_file():
        return False, "正式提交文件还没有生成。"
    if len(path.read_text(encoding="utf-8", errors="ignore").strip()) < 80:
        return False, "正式提交文件内容还没有写完整。"
    issues = bundle.get("validation_issues") or []
    messages = [str(issue.get("message") or "") for issue in issues if isinstance(issue, dict)]
    if any(messages):
        return False, "\n".join(message for message in messages if message)[:2000]
    return True, ""
