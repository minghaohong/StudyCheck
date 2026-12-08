from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import uuid
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

import app_logging
from storage import path_context, single_instance, startup_storage_check, submission_store, write_guard
from workflows import runtime_context
from workflows import cloud_flow
from workflows import submission_bus
from web_desktop import actions, state
from desktop.playback_controller import PlaybackController


ASSET_DIR = Path(__file__).resolve().parent / "web_ui_probe"
JOBS: dict[str, dict[str, object]] = {}
JOBS_LOCK = threading.Lock()
ACTIVE_DOWNLOAD_JOB_ID = ""


def _job_failure(exc: BaseException) -> dict[str, object]:
    """把任务异常整形成前端能用的失败信息。

    2026-11-09 现场：学生只看到 ``[Errno 13] Permission denied``，
    既不知道是哪个文件，也不知道下一步做什么。这里的 message 会被前端原样弹出来
    （``web_ui_probe/app.js`` 的 ``throw new Error(payload.job.message)``），
    因此必须**自带绝对路径与中文动作**；``error`` 字段留给以后做结构化展示。

    2026-11-20 现场：网络/档案过大类异常被无条件套进上面的「写入失败+修复权限」
    模板，学生看到「写入失败（暂时无法连接云端）。请关闭 Word/WPS/修复权限」——
    驴唇不对马嘴。这类异常自带对症中文消息，直接透传，不进写盘模板。
    注意 ``ConnectionError``/``TimeoutError`` 是 ``OSError`` 子类、
    ``CloudProfileError`` 是 ``ValueError`` 子类，必须按类型精确列出，
    不能用 ``isinstance(exc, OSError)`` 判断（会把写盘失败也吞进来）。
    """
    import urllib.error

    from workflows.cloud_profile import CloudProfileError, CloudProfileReadTimeout

    cloud_errors = (
        ConnectionError,
        TimeoutError,
        urllib.error.URLError,
        CloudProfileReadTimeout,
        CloudProfileError,
    )
    if isinstance(exc, cloud_errors):
        return {
            "status": "failed",
            "message": str(exc) or type(exc).__name__,
            "error": {
                "code": "CLOUD_UNAVAILABLE",
                "path": "",
                "hint": "本地数据已保留，联网后可点「同步云端」重试。",
                "detail": f"{type(exc).__name__}: {exc}",
            },
        }
    try:
        code, path, message = write_guard.explain(exc)
    except Exception:  # 整形失败也不能把任务卡在 running
        code, path, message = "JOB_FAILED", "", str(exc) or type(exc).__name__
    return {
        "status": "failed",
        "message": message,
        "error": {
            "code": code,
            "path": path,
            "hint": "关闭占用该文件的程序后重试；仍然失败请把目录设为可写，或用启动器的「修复权限」重试。",
            "detail": f"{type(exc).__name__}: {exc}",
        },
    }


# ==== v0.6.0 学生流程总览 begin ====
_LOCAL_FIX_ACTIONS = {
    "answers": "revise_answer",
    "watch": "open_video",
    "attachments": "revise_answer",
    "deadline": "contact_teacher",
}


def _deep_find(source: object, keys: tuple[str, ...], depth: int = 0) -> str:
    """在状态快照里找第一个命中的字符串字段，避免硬编码内部结构。"""
    if depth > 6 or not isinstance(source, (dict, list, tuple)):
        return ""
    if isinstance(source, dict):
        for key in keys:
            value = source.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        for value in source.values():
            found = _deep_find(value, keys, depth + 1)
            if found:
                return found
    else:
        for value in source:
            found = _deep_find(value, keys, depth + 1)
            if found:
                return found
    return ""


def build_v06_overview(params: dict[str, str]) -> dict[str, object]:
    """把“本机还没做什么”和“云端记录了什么”合成一份总览。"""
    try:
        snapshot = state.snapshot()
    except Exception:
        snapshot = {}
    student_name = str(params.get("student_name") or "").strip() or _deep_find(snapshot, ("student_name",))
    school_name = str(params.get("school_name") or "").strip() or _deep_find(snapshot, ("school_name",))
    student_id = str(params.get("student_id") or "").strip() or _deep_find(snapshot, ("student_id", "",))
    if not student_id and student_name and school_name:
        # v0.9.9：服务端身份键是「姓名」，不是「姓名@学校」。旧写法会让同一个学生
        # 在云端变成两个互不可见的身份（提交用姓名、查询用 @ 写法，永远查不到）。
        student_id = str(student_name or "").strip()
    assignment_key = str(params.get("assignment_key") or "").strip() or _deep_find(
        snapshot, ("assignment_id", "assignment_key", "active_assignment_id")
    )
    day_key = str(params.get("day_key") or "").strip() or _deep_find(
        snapshot, ("day_key", "learning_day_key")
    )

    local: dict[str, object] = {"blockers": [], "warnings": [], "checked": False, "error": ""}
    if day_key:
        try:
            readiness = actions.submit_readiness(day_key)
            local["checked"] = True
            for check in readiness.get("checks") or []:
                if check.get("passed"):
                    continue
                code = str(check.get("code") or "check")
                local["blockers"].append({
                    "code": "LOCAL_" + code.upper(),
                    "level": "block",
                    "title": str(check.get("label") or ""),
                    "detail": str(check.get("detail") or ""),
                    "fix": {"action": _LOCAL_FIX_ACTIONS.get(code, "revise_answer")},
                })
            # v0.7.11：作答窗口只让答案变只读，不阻塞自查/提交 —— 降级为 warn。
            for warning in readiness.get("warnings") or []:
                if warning.get("passed"):
                    continue
                local["warnings"].append({
                    "code": "LOCAL_" + str(warning.get("code") or "warn").upper(),
                    "level": "warn",
                    "title": str(warning.get("label") or ""),
                    "detail": str(warning.get("detail") or ""),
                    "fix": {"action": "contact_teacher"},
                })
        except Exception as exc:
            local["error"] = str(exc)

    diagnosis = cloud_flow.fetch_diagnosis(
        student_id=student_id, school_name=school_name, student_name=student_name,
        assignment_key=assignment_key, day_key=day_key,
    )
    if isinstance(diagnosis, dict) and diagnosis.get("ok") and isinstance(diagnosis.get("data"), dict):
        diagnosis["data"]["local_blockers"] = local["blockers"]
    tracking = cloud_flow.fetch_tracking(
        student_id=student_id, school_name=school_name, student_name=student_name,
        assignment_key=assignment_key, day_key=day_key,
    )
    redo = cloud_flow.fetch_redo_tasks(
        student_id=student_id, school_name=school_name, student_name=student_name,
    )
    grade = cloud_flow.fetch_grade(
        student_id=student_id, school_name=school_name, student_name=student_name,
        assignment_key=assignment_key, day_key=day_key,
    )
    return {
        "ok": True,
        "identity": {"student_id": student_id, "student_name": student_name, "school_name": school_name},
        "assignment_key": assignment_key,
        "day_key": day_key,
        "local": local,
        "diagnosis": diagnosis,
        "tracking": tracking,
        "redo": redo,
        "grade": grade,
    }


# ==== M4 SC-04a 本地按时率洞察 begin ====
# 客户端本地 GET /api/learning/insights 的纯函数：只读本机快照，不写任何
# 本地状态、不联网。口径与服务端 dashboard/on_time_readonly.py 对齐（七条，
# 见该文件头注释），差别只在数据来源：本机快照里的 watch_summary（与服务端
# 同源：接收端按同一批会话重算）、回执时间只取本机最近一次上报标记
# （last_progress_marker.marked_at）、截止时间从本机任务 MD 里解析。
# 服务端端点才是联调的权威来源；本地端点供学生本机分析页离线查看。


def _local_episode_key(url: str) -> str | None:
    """本机版集键，与服务端 dashboard/course_lineage.episode_key 同一算法。

    ``https://www.bilibili.com/video/BVxxxx/?p=3`` -> ``BVXXXX:P3``；
    非 B 站链接或取不到 p 号时返回 None。
    """
    import re
    from urllib.parse import parse_qs, urlparse

    parsed = urlparse(str(url or "").strip())
    if parsed.hostname not in {"bilibili.com", "www.bilibili.com", "m.bilibili.com"}:
        return None
    match = re.search(r"/video/(BV[A-Za-z0-9]+)", parsed.path, re.I)
    page = parse_qs(parsed.query).get("p", ["1"])[0]
    if not match or not page.isdigit():
        return None
    return f"{match.group(1).upper()}:P{int(page)}"


def build_learning_insights(params: dict[str, str] | None = None, snapshot: dict | None = None) -> dict:
    """组装本机单学生的按时率洞察（local /api/learning/insights）。

    ``params`` 可带 ``assignment_title``（精确匹配课程 MD 文件名，不过滤时
    若本机有多门课程则返回 needs_manual_match）。``snapshot`` 仅供测试注入；
    正常调用读 ``state.snapshot()``。
    """
    from datetime import datetime, timezone as dt_timezone

    from learning import homework_deadline, progress_store

    params = params or {}
    if snapshot is None:
        try:
            snapshot = state.snapshot()
        except Exception:
            snapshot = {}
    if not isinstance(snapshot, dict):
        snapshot = {}
    identity = _identity_from_snapshot(snapshot)
    student_name = identity["student_name"]
    school_name = identity["school_name"]
    assignment_title = str(params.get("assignment_title") or "").strip()

    courses = (snapshot.get("progress") or {}).get("courses") if isinstance(snapshot, dict) else None
    if not isinstance(courses, dict):
        courses = {}
    matched: list[tuple[str, dict]] = []
    for course in courses.values():
        if not isinstance(course, dict):
            continue
        basename = str(course.get("markdown_path") or "").replace("\\", "/").rsplit("/", 1)[-1]
        if assignment_title:
            if basename and basename == assignment_title:
                matched.append((basename, course))
        else:
            matched.append((basename, course))
    if not matched:
        return {
            "ok": True,
            "metric": "on_time_insights",
            "source": "local",
            "school_name": school_name or None,
            "assignment_title": assignment_title or None,
            "student_name": student_name or None,
            "definition": (
                "一集算按时，当且仅当看完（effective_watch_ratio>=0.85 且 "
                "max_position_ratio>=0.90）且有回执（received_at 存在）且回执时间"
                "不晚于有效截止时间；总集数为 0 或无截止时间时 on_time_rate 为「未设置」。"
            ),
            "students": [],
            "summary": {"student_count": 0, "on_time_rate_unset": 0},
            "note": "本机没有该作业的课程档案",
        }
    if len({basename for basename, _ in matched}) > 1:
        return {
            "ok": False,
            "error": "needs_manual_match",
            "reason": "assignment_title_matches_multiple_courses",
            "candidates": sorted({basename for basename, _ in matched if basename}),
            "metric": "on_time_insights",
            "source": "local",
        }
    title, course = matched[0]
    items = course.get("items") if isinstance(course.get("items"), dict) else {}

    marker = course.get("last_progress_marker") if isinstance(course.get("last_progress_marker"), dict) else {}
    marker_video_id = str(marker.get("video_id") or "")
    marker_at = str(marker.get("marked_at") or "")

    deadline_iso = ""
    markdown_path = str(course.get("markdown_path") or "")
    if markdown_path:
        try:
            text = Path(markdown_path).read_text(encoding="utf-8", errors="ignore")
            parsed_deadline = homework_deadline.extract_deadline(text)
            if parsed_deadline.get("enabled"):
                deadline_iso = str(parsed_deadline.get("deadline_iso") or "")
        except OSError:
            deadline_iso = ""
    deadline_parsed = None
    if deadline_iso:
        try:
            deadline_parsed = datetime.fromisoformat(deadline_iso.replace("Z", "+00:00"))
            if deadline_parsed.tzinfo is None:
                deadline_parsed = deadline_parsed.replace(tzinfo=dt_timezone.utc)
        except ValueError:
            deadline_parsed = None

    episodes: list[dict] = []
    unkeyed = 0
    for item_id, item in items.items():
        if not isinstance(item, dict) or item.get("active") is False:
            continue
        url = str(item.get("url") or "").strip()
        key = _local_episode_key(url) if url else None
        if not key:
            unkeyed += 1
            continue
        try:
            number = int(item.get("video_number") or item.get("index") or 0)
        except (TypeError, ValueError):
            number = 0
        try:
            summary = progress_store.watch_summary(item)
        except Exception:
            summary = {}
        if not isinstance(summary, dict):
            summary = {}
        duration = summary.get("duration_seconds")
        try:
            duration_value = float(duration) if duration is not None else None
        except (TypeError, ValueError):
            duration_value = None
        if duration_value is not None and duration_value <= 0:
            effective = None
            position = None
        else:
            effective = summary.get("effective_watch_ratio")
            position = summary.get("max_position_ratio")
            try:
                effective = round(min(max(float(effective), 0.0), 1.0), 4) if effective is not None else None
            except (TypeError, ValueError):
                effective = None
            try:
                position = round(min(max(float(position), 0.0), 1.0), 4) if position is not None else None
            except (TypeError, ValueError):
                position = None
        item_id_text = str(item.get("id") or item_id or "").strip()
        received_at = marker_at if marker_video_id and marker_video_id == item_id_text else None
        received_parsed = None
        if received_at:
            try:
                received_parsed = datetime.fromisoformat(received_at.replace("Z", "+00:00"))
                if received_parsed.tzinfo is None:
                    received_parsed = received_parsed.replace(tzinfo=dt_timezone.utc)
            except ValueError:
                received_parsed = None
        qualified = (
            effective is not None
            and position is not None
            and effective >= 0.85
            and position >= 0.90
        )
        if deadline_parsed is None:
            on_time = None
        else:
            on_time = bool(qualified and received_parsed is not None and received_parsed <= deadline_parsed)
        episodes.append({
            "key": key,
            "title": str(item.get("title") or ""),
            "video_number": number,
            "effective_watch_ratio": effective,
            "max_position_ratio": position,
            "received_at": received_at,
            "on_time": on_time,
        })
    episodes.sort(key=lambda episode: (episode["video_number"], episode["title"]))
    total = len(episodes)
    on_time_count = sum(1 for episode in episodes if episode["on_time"])
    if total == 0:
        rate: object = "未设置"
        note = "该作业下没有带 BV 集键的视频，分母为空"
    elif deadline_parsed is None:
        rate = "未设置"
        note = "该作业没有截止时间，无法判定按时"
    else:
        rate = round(on_time_count / total, 4)
        note = ""
    student_entry = {
        "student_name": student_name,
        "school_name": school_name,
        "assignment_title": title,
        "received_at": marker_at or None,
        "effective_deadline": deadline_parsed.astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z") if deadline_parsed else None,
        "episodes": episodes,
        "on_time_count": on_time_count,
        "total_episodes": total,
        "unkeyed_items": unkeyed,
        "on_time_rate": rate,
        "on_time_note": note,
        "needs_manual_match": None,
    }
    return {
        "ok": True,
        "metric": "on_time_insights",
        "source": "local",
        "school_name": school_name or None,
        "assignment_title": title or None,
        "student_name": student_name or None,
        "definition": (
            "一集算按时，当且仅当看完（effective_watch_ratio>=0.85 且 "
            "max_position_ratio>=0.90）且有回执（received_at 存在）且回执时间"
            "不晚于有效截止时间；总集数为 0 或无截止时间时 on_time_rate 为「未设置」。"
        ),
        "students": [student_entry],
        "summary": {"student_count": 1, "on_time_rate_unset": 1 if rate == "未设置" else 0},
    }


# ==== M4 SC-04a 本地按时率洞察 end ====


# ==== v0.6.0 提交可靠性中心 begin ====
OUTBOX_AUTO_FLUSH_SECONDS = 30
_outbox_worker_started = False
_outbox_worker_lock = threading.Lock()


def build_submission_center(query: dict[str, list[str]] | None = None) -> dict[str, object]:
    """提交可靠性中心：队列统计、每条提交的服务器回执编号与下一次重试时间。"""
    limit_text = str(((query or {}).get("limit") or ["50"])[0])
    try:
        limit = max(1, min(int(limit_text or 50), 200))
    except ValueError:
        limit = 50
    payload = submission_bus.center(limit=limit)
    payload["auto_flush_seconds"] = OUTBOX_AUTO_FLUSH_SECONDS
    # SC-05 REQ-1：有条目因设备令牌失效（DEVICE_TOKEN_INVALID）死掉时，
    # 可靠性中心挂“重新激活设备”入口，前端据此显示激活按钮。
    invalid_items = [
        item for item in (payload.get("items") or [])
        if isinstance(item, dict) and str(item.get("last_error_code") or "") == "DEVICE_TOKEN_INVALID"
    ]
    payload["needs_reactivation"] = bool(invalid_items)
    if invalid_items:
        payload["reactivation"] = {
            "count": len(invalid_items),
            "message": "设备令牌已失效，请重新激活设备。本地作业数据不会删除，也不会自动登录。",
            "submission_ids": [
                str(item.get("submission_id") or "")
                for item in invalid_items
                if str(item.get("submission_id") or "")
            ],
        }
    return payload


# ==== v0.7.0 换机恢复 begin ====
def _identity_from_snapshot(snapshot: dict[str, object]) -> dict[str, str]:
    """从状态快照里取学生身份。

    ``web_desktop.state.snapshot()`` 把姓名/学校放在 **``profile`` 子字典**里
    （``profile.student_name`` / ``profile.school_name``），早期这里却直接读
    ``snapshot["student_name"]``，于是永远取到空值 —— 结果是界面左栏明明显示着
    「姓名 + 学校」，换机恢复/导出学习档案却提示「还没有建立学习身份，请先填写
    学校与姓名」。现在两个位置都读，``profile`` 优先，顶层保留兼容。
    """
    profile = snapshot.get("profile")
    profile = profile if isinstance(profile, dict) else {}

    def pick(key: str) -> str:
        return str(profile.get(key) or snapshot.get(key) or "").strip()

    return {
        "student_name": pick("student_name"),
        "school_name": pick("school_name"),
        "student_id": pick("student_id"),
    }


def build_profile_export(params: dict[str, str]) -> dict[str, object]:
    """拉取服务端学习档案，供学生自行保存或换机后恢复。"""
    try:
        snapshot = state.snapshot()
    except Exception:
        snapshot = {}
    identity = _identity_from_snapshot(snapshot if isinstance(snapshot, dict) else {})
    student_id = str(params.get("student_id") or "").strip() or identity["student_id"]
    school_name = str(params.get("school_name") or "").strip() or identity["school_name"]
    student_name = str(params.get("student_name") or "").strip() or identity["student_name"]
    if not student_id and student_name and school_name:
        # v0.9.9：服务端身份键是「姓名」，不是「姓名@学校」。旧写法会让同一个学生
        # 在云端变成两个互不可见的身份（提交用姓名、查询用 @ 写法，永远查不到）。
        student_id = str(student_name or "").strip()
    result = cloud_flow.fetch_profile_export(
        student_id=student_id, school_name=school_name, student_name=student_name,
    )
    result["identity"] = {"student_id": student_id, "student_name": student_name, "school_name": school_name}
    return result


def build_device_state() -> dict[str, object]:
    """把本机提交库压成服务端可对比的精简结构（不含附件，只含范围与指纹）。"""
    from storage import submission_outbox, submission_store
    from workflows import runtime_context

    try:
        snapshot = state.snapshot()
    except Exception:
        snapshot = {}
    identity = _identity_from_snapshot(snapshot if isinstance(snapshot, dict) else {})
    items: list[dict[str, str]] = []
    try:
        rows = submission_store.list_submissions(runtime_context.DB_PATH)
    except Exception:
        rows = []
    # submissions 表没有作业公开编号/学习日（只有 assignment_name），
    # 范围键要从 outbox 取——它记录的就是上传时的 assignment_key/learning_day_key
    try:
        outbox = {
            str(item.get("submission_id") or ""): item
            for item in submission_outbox.list_items(runtime_context.DB_PATH, limit=500)
        }
    except Exception:
        outbox = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        scope = outbox.get(str(row.get("id") or "")) or {}
        items.append({
            "assignment_key": str(scope.get("assignment_key") or row.get("assignment_name") or ""),
            "learning_day_key": str(scope.get("learning_day_key") or ""),
            "submission_id": str(row.get("id") or ""),
            "content_sha256": str(row.get("content_sha256") or scope.get("content_sha256") or ""),
        })
    windows: list[dict[str, str]] = []
    return {
        "submissions": items[:500],
        "answer_windows": windows,
        "identity": identity,
        # 本机勾过的「已掌握」错题，换机恢复时用来判断「这台机器已经有了」
        "mastered_issues": _read_local_mastered(),
    }



# ==== SC-05 REQ-1 设备重新激活 begin ====
def build_device_reactivation(payload: dict[str, object]) -> dict[str, object]:
    """设备令牌失效后重新激活（SC-05 #2 的红级 UI 入口）。

    前端在可靠性中心读到 needs_reactivation 后弹激活框，收账号密码/激活码
    与 Django 地址调本接口；成功后把新令牌写回 client_settings.json 的
    device_token。只提示、不删本地数据、不自动登录。
    """
    from services import device_activation

    base_url = str(payload.get("base_url") or "").strip()
    username = str(payload.get("username") or "").strip()
    password = str(payload.get("password") or "")
    activation_code = str(payload.get("activation_code") or "").strip()
    device_label = str(payload.get("device_label") or "").strip()
    if not base_url:
        return {"ok": False, "error": "未配置 Django 地址（base_url），请先在设置里填写后再激活。"}
    if not username:
        return {"ok": False, "error": "请填写账号。"}
    if not password and not activation_code:
        return {"ok": False, "error": "请填写账号密码或一次性激活码。"}
    device_id = device_activation.ensure_device_id()
    result = device_activation.request_device_token(
        base_url=base_url, username=username, password=password,
        activation_code=activation_code, device_id=device_id, device_label=device_label,
    )
    if not result.get("ok") or not result.get("token"):
        return {"ok": False, "error": str(result.get("error") or "领令牌失败")}
    # 调用方存令牌：写回 client_settings.json 的 device_token。
    try:
        config_path = Path(path_context.CLIENT_CONFIG_PATH)
        raw: dict[str, object] = {}
        if config_path.is_file():
            raw = json.loads(config_path.read_text(encoding="utf-8-sig"))
            if not isinstance(raw, dict):
                raw = {}
        raw["device_token"] = str(result["token"])
        raw["device_id"] = device_id
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": f"令牌已领到，但写回本地配置失败：{exc}"}
    return {"ok": True, "device_id": device_id}


# ==== 0.14.0 Phase 1 学习库本地代理 begin ====
# 只新增：LibraryClient 的本地构造、库快照聚合、认领/退回/延期代理。
# 不改 /api/state 输出，不写本地任务缓存，认领成功后由调用方走现有 sync。
def _library_cache_path() -> Path | None:
    try:
        from workflows import runtime_context

        return Path(runtime_context.DATA_DIR) / "library_cache.json"
    except Exception:
        return None


def _count_active_claims(claims: object) -> int:
    # 服务端认领状态是英文码（active/extended/completed/overdue/withdrawn/
    # abandoned），进行中 = active + extended；中文是 status_label，只做展示。
    if not isinstance(claims, list):
        return 0
    return sum(1 for claim in claims if isinstance(claim, dict) and str(claim.get("status") or "") in ("active", "extended"))


def _read_device_token() -> str:
    """读本地 client_settings.json 里的 device_token（设备重新激活流程写回
    的同一位置）。没有令牌返回空串，写接口由服务端报 401，不在这里编造。"""
    try:
        config_path = Path(path_context.CLIENT_CONFIG_PATH)
        if not config_path.is_file():
            return ""
        raw = json.loads(config_path.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            return ""
        return str(raw.get("device_token") or "").strip()
    except (OSError, ValueError, json.JSONDecodeError):
        return ""


def _read_library_cache_raw() -> dict:
    # D4：与 learning.library_client 共用同一把缓存锁读文件，避免写线程
    # replace 时读到半截文件或撞上 WinError 32。
    from learning.library_client import _read_cache_file

    path = _library_cache_path()
    if path is None:
        return {}
    return _read_cache_file(path)


def _library_client() -> tuple[object | None, dict[str, str], str]:
    """按现有口径构造 LibraryClient。

    base_url 取 workflows.assignment_sync.default_base_url()（与作业同步同一
    个后端地址）；身份取 _identity_from_snapshot(state.snapshot())，student_id
    为空时回落到 student_name（与 build_profile_export 同一回落口径）。
    构造失败时返回 (None, identity, 中文原因)，调用方按离线/未配置处理。
    """
    from workflows import assignment_sync

    try:
        snapshot = state.snapshot()
    except Exception:
        snapshot = {}
    identity = _identity_from_snapshot(snapshot if isinstance(snapshot, dict) else {})
    student_id = str(identity.get("student_id") or "").strip() or str(identity.get("student_name") or "").strip()
    school_name = str(identity.get("school_name") or "").strip()
    flat = {"student_id": student_id, "school_name": school_name, "student_name": str(identity.get("student_name") or "")}
    base_url = str(assignment_sync.default_base_url() or "").strip()
    if not base_url or not student_id:
        return None, flat, "未配置作业服务地址或学生身份，请先确认身份并同步一次老师任务。"
    from learning.library_client import LibraryClient

    return LibraryClient(base_url, student_id, cache_path=_library_cache_path(), school_name=school_name, device_token=_read_device_token()), flat, ""


def _library_state_payload() -> dict[str, object]:
    """GET /api/library/state 的聚合快照：在线拉取，失败读本地缓存。"""
    from learning.library_client import LibraryClientError

    client, _identity, error = _library_client()
    if client is None:
        cached = _read_library_cache_raw()
        claims = cached.get("my_claims") or []
        return {
            "items": cached.get("items") or [],
            "my_claims": claims,
            "active_count": _count_active_claims(claims),
            "online": False,
            "fetched_at": cached.get("fetched_at"),
            "error": error,
        }
    try:
        items = client.fetch_library()
        claims = client.fetch_my_claims()
        payload = client.refresh_library_cache(items, claims)
        return {
            "items": items,
            "my_claims": claims,
            "active_count": _count_active_claims(claims),
            "online": True,
            "fetched_at": payload.get("fetched_at"),
        }
    except LibraryClientError as exc:
        cached = _read_library_cache_raw()
        claims = cached.get("my_claims") or []
        return {
            "items": cached.get("items") or [],
            "my_claims": claims,
            "active_count": _count_active_claims(claims),
            "online": False,
            "fetched_at": cached.get("fetched_at"),
            "error": exc.message or "学习库暂时不可用。",
        }


def _library_item_payload(library_item_id: str) -> dict:
    """GET /api/library/<id>/ 的只读详情代理，不写缓存。"""
    from learning.library_client import LibraryClientError

    client, _identity, error = _library_client()
    if client is None:
        raise ValueError(error or "请联网后再试。")
    try:
        return client.fetch_item(library_item_id)
    except LibraryClientError as exc:
        raise ValueError(exc.message or "读取课程详情失败。") from exc


def _library_unlocks_payload(library_item_id: str) -> dict:
    """GET /api/library/<id>/unlocks/ 的只读代理，不写缓存。"""
    from learning.library_client import LibraryClientError

    client, _identity, error = _library_client()
    if client is None:
        raise ValueError(error or "请联网后再试。")
    try:
        return client.fetch_unlocks(library_item_id)
    except LibraryClientError as exc:
        raise ValueError(exc.message or "读取闯关进度失败。") from exc




def _badges_payload() -> dict[str, object]:
    """GET /api/student/badges 的只读代理：在线拉取，离线返回空列表。"""
    from learning.library_client import LibraryClientError

    client, _identity, error = _library_client()
    if client is None:
        return {"badges": [], "online": False, "error": error or "请联网后再试。"}
    try:
        return {"badges": client.fetch_badges(), "online": True}
    except LibraryClientError as exc:
        return {"badges": [], "online": False, "error": exc.message or "读取徽章失败。"}


def _timetable_payload() -> dict[str, object]:
    """GET /api/student/timetable 的只读代理：已确认课表 + 空闲分析。

    无课表时后端返回 has_timetable=False，前端只显示“未导入课表”，
    不编任何空闲时段。离线返回 online=False 由前端显示提示。
    """
    from learning.library_client import LibraryClientError

    client, _identity, error = _library_client()
    if client is None:
        return {"has_timetable": False, "online": False, "error": error or "请联网后再试。"}
    try:
        result = client.fetch_timetable()
        result["online"] = True
        return result
    except LibraryClientError as exc:
        return {"has_timetable": False, "online": False, "error": exc.message or "读取课表失败。"}


def _smart_plan_payload() -> dict[str, object]:
    """GET /api/student/smart-plan 的只读代理：按课表排好的学习任务与排档。

    时长一律是后端给的估算（estimate_basis），前端渲染时标“估算”，
    不把它写成承诺。离线返回 online=False 由前端显示提示。
    """
    from learning.library_client import LibraryClientError

    client, _identity, error = _library_client()
    if client is None:
        return {"tasks": [], "plan": [], "online": False, "error": error or "请联网后再试。"}
    try:
        result = client.fetch_smart_plan()
        result["online"] = True
        return result
    except LibraryClientError as exc:
        return {"tasks": [], "plan": [], "online": False, "error": exc.message or "读取智能排档失败。"}

def _calendar_payload() -> dict[str, object]:
    """GET /api/student/calendar 的只读代理：在线拉取并缓存，失败读缓存。"""
    from learning.library_client import LibraryClientError

    client, _identity, error = _library_client()
    if client is None:
        cached = _read_library_cache_raw().get("calendar")
        if isinstance(cached, dict):
            result = dict(cached)
            result["online"] = False
            result["error"] = error
            return result
        raise ValueError(error or "请联网后查看截止日历。")
    try:
        data = client.fetch_calendar()
        client.cache_calendar(data)
        result = dict(data)
        result["online"] = True
        return result
    except LibraryClientError as exc:
        cached = client.read_calendar_cache()
        if isinstance(cached, dict):
            result = dict(cached)
            result["online"] = False
            result["error"] = exc.message or "截止日历暂时不可用。"
            return result
        raise ValueError(exc.message or "读取截止日历失败。") from exc




def _run_library_claim_sync() -> None:
    """认领成功后的现有 sync：复用 actions.sync_teacher_assignments，不新写同步逻辑。"""
    try:
        actions.sync_teacher_assignments()
    except Exception:
        pass


def _library_error_response(exc_message: str, code: str, status: int) -> tuple[dict[str, object], int]:
    return {"ok": False, "error": {"code": code, "message": exc_message}}, status


def _library_claim_proxy(payload: dict[str, object]) -> tuple[dict[str, object], int]:
    """POST /api/library/claim 本地代理：校验在线 -> 调服务端认领 -> 成功后调现有 sync。

    服务端错误码与中文提示原样透传；离线/未配置时报 503「请联网后再领」，不进队列。
    """
    from learning.library_client import LibraryClientError

    library_item_id = str(payload.get("library_item_id") or "").strip()
    if not library_item_id:
        return _library_error_response("请选择要认领的课程包。", "MISSING_ITEM", 400)
    try:
        days = int(payload.get("days") or 14)
    except (TypeError, ValueError):
        days = 14
    if days not in (7, 14, 21, 28):
        return _library_error_response("期限只能选 7、14、21 或 28 天。", "INVALID_DAYS", 400)
    start_at = str(payload.get("start_at") or "").strip()
    client, _identity, error = _library_client()
    if client is None:
        return _library_error_response("请联网后再领。", "OFFLINE", 503)
    try:
        result = client.claim(library_item_id, days=days, start_at=start_at or None)
    except LibraryClientError as exc:
        status = int(exc.status or (503 if exc.code == "network" else 400))
        message = "请联网后再领。" if exc.code == "network" else (exc.message or "认领失败。")
        return _library_error_response(message, exc.code or "CLAIM_FAILED", status)
    threading.Thread(target=_run_library_claim_sync, daemon=True).start()
    return {"ok": True, "result": result, "sync_started": True}, 200


def _library_claim_action_proxy(route: str, payload: dict[str, object]) -> tuple[dict[str, object], int]:
    """POST /api/library/claims/<claim_id>/withdraw|extend 本地代理。"""
    from learning.library_client import LibraryClientError

    parts = [part for part in str(route or "").split("/") if part]
    # parts: ["api", "library", "claims", "<claim_id>", "withdraw"|"extend"]
    if len(parts) != 5 or parts[3] == "":
        return _library_error_response("认领记录地址不正确。", "BAD_ROUTE", 404)
    claim_id = parts[3]
    action = parts[4]
    if action not in ("withdraw", "extend"):
        return _library_error_response("不支持的操作。", "BAD_ROUTE", 404)
    client, _identity, error = _library_client()
    if client is None:
        return _library_error_response("请联网后再操作。", "OFFLINE", 503)
    try:
        result = client.withdraw(claim_id) if action == "withdraw" else client.extend(claim_id)
    except LibraryClientError as exc:
        status = int(exc.status or (503 if exc.code == "network" else 400))
        message = "请联网后再操作。" if exc.code == "network" else (exc.message or "操作失败。")
        return _library_error_response(message, exc.code or "ACTION_FAILED", status)
    return {"ok": True, "result": result}, 200
# ==== 0.14.0 Phase 1 学习库本地代理 end ====

# ==== 课程册一期 begin ====
# 只新增：课程册列表 / 详情 / 存储总览的本地聚合代理 + 删除代理。
# 不新增服务端接口；删除是纯本地操作（services.course_catalog）。
def _catalog_downloading() -> bool:
    """当前有没有下载任务在跑（ACTIVE_DOWNLOAD_JOB_ID + JOBS，与下载入口同口径）。"""
    with JOBS_LOCK:
        active = JOBS.get(ACTIVE_DOWNLOAD_JOB_ID) if ACTIVE_DOWNLOAD_JOB_ID else None
        return bool(active and active.get("status") in {"queued", "running"})


def _catalog_library_inputs() -> tuple[list, list, dict, dict]:
    """课程册聚合的输入：学习库快照（在线拉取、离线读缓存）+ 本地进度（只读）。"""
    from learning import progress_store

    state_payload = _library_state_payload()
    items = state_payload.get("items") if isinstance(state_payload.get("items"), list) else []
    claims = state_payload.get("my_claims") if isinstance(state_payload.get("my_claims"), list) else []
    try:
        progress = progress_store.load_progress()
    except Exception:
        progress = {}
    return items, claims, progress if isinstance(progress, dict) else {}, state_payload


def _catalog_list_payload(params: dict[str, str]) -> dict[str, object]:
    """GET /api/catalog/：课程册列表（服务端侧筛选 + 排序）。"""
    from services import course_catalog

    items, claims, progress, state_payload = _catalog_library_inputs()
    catalog = course_catalog.build_catalog(
        items, claims, progress, downloading=_catalog_downloading()
    )
    entries = course_catalog.filter_catalog(
        catalog["entries"],
        status=params.get("status", ""),
        favorite_only=params.get("favorite") == "1",
        keyword=params.get("q", ""),
        sort=params.get("sort", "last_accessed"),
    )
    return {
        "entries": entries,
        "total_courses": catalog["total_courses"],
        "total_downloaded_bytes": catalog["total_downloaded_bytes"],
        "total_downloaded_text": catalog["total_downloaded_text"],
        "total_residue_bytes": catalog["total_residue_bytes"],
        "total_residue_text": catalog["total_residue_text"],
        "selected_count": catalog["selected_count"],
        "select_limit": catalog["select_limit"],
        "online": state_payload.get("online"),
        "fetched_at": state_payload.get("fetched_at"),
        "error": state_payload.get("error") or "",
        "downloading": _catalog_downloading(),
    }


def _catalog_detail_payload(course_key: str) -> dict[str, object]:
    """GET /api/catalog/<course_key>/：单门课详情（分集清单）。"""
    from services import course_catalog

    items, claims, progress, _state_payload = _catalog_library_inputs()
    detail = course_catalog.course_detail(
        course_key, items, claims, progress, downloading=_catalog_downloading()
    )
    try:
        course_catalog.record_access(course_key)
    except Exception:
        pass
    return detail


def _catalog_start_library_payload(course_key: str) -> dict[str, object]:
    """POST /api/catalog/<course_key>/start-library：认领课的书页“开始作业”（D2）。

    根因：书库认领不物化成本地 MD/课程记录，``entry.markdown_path`` 恒为空，
    书页按钮因此恒为 disabled——点 disabled 按钮本来就不发任何事件，看起来
    就是“死按钮”。这里用学习库详情的学生版 MD 原文在本地物化一份，再走
    现有 ``initialize_course`` 建本地课程记录，之后书页/任务页都按正常本
    地课走。只做加法：不改认领、不改同步、不动已有本地课。

    物化复用 ``save_assignment_markdown`` 的同一套保护：内容摘要校验、
    同名不同内容不覆盖、成品来源 sidecar（跳 Codex、走本地确定性拆卡，
    与教师下发成品同一口径——学习库 MD 同样经过教师复核才上架）。
    建课后在进度记录上打 ``library_course_key``，让课程册配对不依赖标题
    猜测（``_match_local_course`` 优先读这个字段）。
    """
    import hashlib

    from learning import assignment_delivery, progress_io
    from services import course_catalog
    from workflows import import_md

    items, claims, _progress, _state_payload = _catalog_library_inputs()
    item = None
    for candidate in items:
        if not isinstance(candidate, dict):
            continue
        if str(candidate.get("course_key") or "") == course_key or str(candidate.get("library_item_id") or "") == course_key:
            item = candidate
            break
    if item is None:
        raise ValueError("这门课不在学习库里，请先在学习库认领。")
    library_item_id = str(item.get("library_item_id") or "").strip()
    library_course_key = str(item.get("course_key") or library_item_id).strip()
    claim = course_catalog._active_claim_for_item(claims, library_item_id)
    if claim is None:
        raise ValueError("请先在学习库认领这门课，认领后才能开始作业。")
    detail = _library_item_payload(library_item_id)
    source_markdown = str(detail.get("source_markdown") or "").strip()
    if not source_markdown:
        raise ValueError("这门课的学习库详情里没有课程原文，请联系老师。")
    filename = str(detail.get("source_filename") or "").strip() or (library_course_key + ".md")
    sha256 = hashlib.sha256(source_markdown.encode("utf-8")).hexdigest()
    saved = assignment_delivery.save_assignment_markdown(
        {
            "source_markdown": source_markdown,
            "source_sha256": sha256,
            "source_filename": filename,
            "assignment_id": library_item_id,
        },
        Path(path_context.IMPORTS_DIR) / "library",
    )
    target = Path(str(saved["path"])).resolve()
    course = import_md.initialize_course(target)
    try:
        progress = progress_io.load_progress(import_md.LEARNING_PROGRESS_PATH)
        courses = progress.get("courses") if isinstance(progress.get("courses"), dict) else {}
        stamped = False
        for record in courses.values():
            if isinstance(record, dict) and str(record.get("markdown_path") or "") == str(target):
                record["library_course_key"] = library_course_key
                record["library_item_id"] = library_item_id
                stamped = True
        if stamped:
            progress_io.save_progress(import_md.LEARNING_PROGRESS_PATH, progress)
    except Exception:
        # 打标失败不影响开始作业：配对会退回标题匹配，书页仍能进。
        pass
    return {
        "title": str(course.get("title") or detail.get("title") or library_course_key),
        "path": str(target),
        "course_key": library_course_key,
        "library_item_id": library_item_id,
    }


def _catalog_storage_payload() -> dict[str, object]:
    """GET /api/catalog/storage/：存储总览（总占用 + 可用空间 + 排行 + 回收站）。"""
    from services import course_catalog

    items, claims, progress, _state_payload = _catalog_library_inputs()
    return course_catalog.storage_overview(
        items, claims, progress, downloading=_catalog_downloading()
    )


def _catalog_course_key_from_route(route: str) -> str:
    parts = [part for part in str(route or "").split("/") if part]
    if len(parts) < 3 or parts[0] != "api" or parts[1] != "catalog":
        raise ValueError("课程册地址不正确。")
    course_key = unquote(parts[2])
    if not course_key or "/" in course_key:
        raise ValueError("课程册地址不正确。")
    return course_key


def _catalog_delete_payload(route: str, payload: dict[str, object], *, dry_run: bool) -> dict[str, object]:
    """POST .../delete-videos[/dry-run]：整课删或选中集删（dry-run 只算不删）。"""
    from services import course_catalog

    course_key = _catalog_course_key_from_route(route)
    raw_ids = payload.get("episode_ids")
    episode_ids = [str(value) for value in raw_ids] if isinstance(raw_ids, list) else None
    items, claims, progress, _state_payload = _catalog_library_inputs()
    return course_catalog.delete_course_videos(
        course_key, episode_ids,
        library_items=items, claims=claims, progress=progress,
        downloading=_catalog_downloading(), dry_run=dry_run,
    )


def _catalog_batch_payload(payload: dict[str, object]) -> dict[str, object]:
    """POST /api/catalog/delete-batch：批量删（任一门失败不中断其余门）。"""
    from services import course_catalog

    raw_keys = payload.get("course_keys")
    if not isinstance(raw_keys, list) or not raw_keys:
        raise ValueError("请先选择要删除的课程。")
    items, claims, progress, _state_payload = _catalog_library_inputs()
    return course_catalog.delete_batch(
        [str(key) for key in raw_keys],
        library_items=items, claims=claims, progress=progress,
        downloading=_catalog_downloading(),
    )


def _catalog_cleanup_residue_payload(payload: dict[str, object]) -> dict[str, object]:
    """POST /api/catalog/cleanup-residue：一键清理残留（dry_run 只算不删）。"""
    from services import course_catalog

    return course_catalog.cleanup_residue(
        dry_run=bool(payload.get("dry_run")),
        downloading=_catalog_downloading(),
    )


def _catalog_trash_empty_payload(payload: dict[str, object]) -> dict[str, object]:
    """POST /api/catalog/trash/empty：清空回收站（dry_run 只算不删）。"""
    from services import course_catalog

    return course_catalog.empty_trash(dry_run=bool(payload.get("dry_run")))


def _catalog_trash_restore_payload(payload: dict[str, object]) -> dict[str, object]:
    """POST /api/catalog/trash/restore：从回收站恢复一组。"""
    from services import course_catalog

    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("请选择要恢复的回收站分组。")
    return course_catalog.restore_trash(name)


def _catalog_favorite_payload(route: str, payload: dict[str, object]) -> dict[str, object]:
    """POST /api/catalog/<course_key>/favorite：收藏开关（只存本地偏好）。"""
    from services import course_catalog

    course_key = _catalog_course_key_from_route(route)
    favorite = bool(payload.get("favorite"))
    course_catalog.set_favorite(course_key, favorite)
    return {"course_key": course_key, "favorite": favorite}


# ==== 课程册一期 end ====
# ==== 0.15.0 L4 逐集笔记本地代理 begin ====
# 只新增：NotesClient 的本地构造、笔记列表 / 单条 / 新建 / 删除代理。
# 不写本地缓存、不改 /api/state 输出；写操作要求在线 + DeviceToken，离线直接报。
def _notes_client() -> tuple[object | None, dict[str, str], str]:
    """按现有口径构造 NotesClient（与 _library_client 同一身份与地址来源）。"""
    from workflows import assignment_sync

    try:
        snapshot = state.snapshot()
    except Exception:
        snapshot = {}
    identity = _identity_from_snapshot(snapshot if isinstance(snapshot, dict) else {})
    student_id = str(identity.get("student_id") or "").strip() or str(identity.get("student_name") or "").strip()
    school_name = str(identity.get("school_name") or "").strip()
    flat = {"student_id": student_id, "school_name": school_name, "student_name": str(identity.get("student_name") or "")}
    base_url = str(assignment_sync.default_base_url() or "").strip()
    if not base_url or not student_id:
        return None, flat, "未配置作业服务地址或学生身份，请先确认身份并同步一次老师任务。"
    from learning.notes_client import NotesClient

    return NotesClient(base_url, student_id, school_name=school_name, device_token=_read_device_token()), flat, ""


def _notes_error_response(exc_message: str, code: str, status: int) -> tuple[dict[str, object], int]:
    return {"ok": False, "error": {"code": code, "message": exc_message}}, status


def _notes_list_payload(query: dict[str, str]) -> dict:
    """GET /api/notes 的代理：在线拉取，失败原样透传服务端错误。"""
    from learning.notes_client import NotesClientError

    client, _identity, error = _notes_client()
    if client is None:
        raise NotesClientError("network", "请联网后再查看笔记。")
    course_key = str(query.get("course_key") or "").strip()
    episode_raw = str(query.get("episode_number") or "").strip()
    episode_number = int(episode_raw) if episode_raw.isdigit() else None
    page_raw = str(query.get("page") or "1").strip()
    page_size_raw = str(query.get("page_size") or "20").strip()
    return client.list_notes(
        course_key=course_key,
        episode_number=episode_number,
        page=int(page_raw) if page_raw.isdigit() else 1,
        page_size=int(page_size_raw) if page_size_raw.isdigit() else 20,
    )


def _notes_item_payload(note_id: int) -> dict:
    """GET /api/notes/<id>/ 的只读单条代理。"""
    from learning.notes_client import NotesClientError

    client, _identity, error = _notes_client()
    if client is None:
        raise NotesClientError("network", "请联网后再查看笔记。")
    return client.get_note(note_id)


def _notes_create_proxy(payload: dict[str, object]) -> tuple[dict[str, object], int]:
    """POST /api/notes 本地代理：校验在线 -> 调服务端新建 -> 原样透传结果。"""
    from learning.notes_client import NotesClientError

    course_key = str(payload.get("course_key") or "").strip()
    course_title = str(payload.get("course_title") or "").strip()
    try:
        episode_number = int(payload.get("episode_number") or 0)
        position_seconds = int(payload.get("position_seconds") or 0)
    except (TypeError, ValueError):
        return _notes_error_response("集号与时间点必须是数字。", "INVALID_NOTE", 400)
    content = str(payload.get("content") or "").strip()
    if not course_key:
        return _notes_error_response("请选择要记笔记的课程。", "MISSING_COURSE", 400)
    if not content:
        return _notes_error_response("笔记内容不能为空。", "EMPTY_CONTENT", 400)
    client, _identity, error = _notes_client()
    if client is None:
        return _notes_error_response("请联网后再记笔记。", "OFFLINE", 503)
    try:
        result = client.create_note(course_key, course_title, episode_number, position_seconds, content)
    except NotesClientError as exc:
        status = int(exc.status or (503 if exc.code == "network" else 400))
        message = "请联网后再记笔记。" if exc.code == "network" else (exc.message or "笔记保存失败。")
        return _notes_error_response(message, exc.code or "CREATE_FAILED", status)
    return {"ok": True, "result": result}, 201


def _notes_delete_proxy(note_id: int) -> tuple[dict[str, object], int]:
    """POST /api/notes/<id>/delete 本地代理：只删自己的笔记（服务端按令牌过滤）。"""
    from learning.notes_client import NotesClientError

    client, _identity, error = _notes_client()
    if client is None:
        return _notes_error_response("请联网后再操作。", "OFFLINE", 503)
    try:
        result = client.delete_note(note_id)
    except NotesClientError as exc:
        status = int(exc.status or (503 if exc.code == "network" else 400))
        message = "请联网后再操作。" if exc.code == "network" else (exc.message or "笔记删除失败。")
        return _notes_error_response(message, exc.code or "DELETE_FAILED", status)
    return {"ok": True, "result": result}, 200
# ==== 0.15.0 L4 逐集笔记本地代理 end ====

def build_snapshot_list() -> dict[str, object]:
    """列出可恢复的 user_data 快照（SC-08 设置页“从快照恢复”入口用）。"""
    from services import user_data_snapshot

    backups_dir = user_data_snapshot.backups_dir_for(path_context.USER_DATA_DIR)
    items = []
    for path in user_data_snapshot.list_snapshots(backups_dir):
        manifest: dict[str, object] = {}
        try:
            manifest = json.loads((path / user_data_snapshot.MANIFEST_NAME).read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            manifest = {}
        files = manifest.get("files")
        items.append({
            "name": path.name,
            "created_at": str(manifest.get("created_at") or ""),
            "file_count": len(files) if isinstance(files, list) else 0,
        })
    return {"ok": True, "backups_dir": str(backups_dir), "items": items}


def build_snapshot_restore(payload: dict[str, object]) -> dict[str, object]:
    """从指定快照恢复 user_data（SC-08 设置页“从快照恢复”入口用）。

    只接受 backups 目录下名字严格匹配快照命名规则的目录，拒绝路径穿越；
    恢复本身只写 manifest 登记的文件，不删未跟踪文件；返回恢复前后哈希
    对比供前端展示。调用前请前端先请用户确认（恢复会覆盖同名本地文件）。
    """
    from services import user_data_snapshot

    name = str(payload.get("name") or "").strip()
    if not name:
        return {"ok": False, "error": "请指定要恢复的快照。"}
    backups_dir = user_data_snapshot.backups_dir_for(path_context.USER_DATA_DIR).resolve()
    target = (backups_dir / name).resolve()
    # 名字必须严格匹配快照命名，且解析后必须仍在 backups 目录内（防穿越）。
    if not user_data_snapshot._SNAPSHOT_NAME_RE.match(name) or target.parent != backups_dir:
        return {"ok": False, "error": "快照名不合法。"}
    if not target.is_dir():
        return {"ok": False, "error": "快照不存在。"}
    result = user_data_snapshot.restore_snapshot(target, path_context.USER_DATA_DIR)
    return {"ok": bool(result.get("matched_snapshot")), "result": result}


# ==== SC-05 REQ-1 设备重新激活 end ====
# ==== v0.7.2 错题已掌握 begin ====
def _local_mastered_path() -> Path:
    return Path(path_context.USER_DATA_DIR) / "mastered_issues.json"


def _read_local_mastered() -> list[dict[str, str]]:
    """本机台账：在这台机器上勾过的错题（只存 assignment_key + issue_key）。

    这份台账不是权威数据 —— 真源在服务端 dashboard_masteredissue；
    它只用来回答「换机恢复时这台机器是不是已经有这条标记」。
    """
    try:
        raw = json.loads(_local_mastered_path().read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return []
    if not isinstance(raw, list):
        return []
    result: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        assignment_key = str(item.get("assignment_key") or "").strip()
        issue_key = str(item.get("issue_key") or "").strip()
        if assignment_key and issue_key:
            result.append({"assignment_key": assignment_key, "issue_key": issue_key})
    return result


def _remember_local_mastered(assignment_key: str, issue_key: str, mastered: bool) -> None:
    """把这次勾选记到本机台账（取消勾选就删掉）。写不进去也不影响主流程。"""
    assignment_key = str(assignment_key or "").strip()
    issue_key = str(issue_key or "").strip()
    if not assignment_key or not issue_key:
        return
    existing = _read_local_mastered()
    kept = [
        item for item in existing
        if not (item["assignment_key"] == assignment_key and item["issue_key"] == issue_key)
    ]
    if mastered:
        kept.append({"assignment_key": assignment_key, "issue_key": issue_key})
    if kept == existing:
        return
    try:
        path = _local_mastered_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(kept, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
# ==== v0.7.2 错题已掌握 end ====


def build_profile_restore(bundle: dict[str, object]) -> dict[str, object]:
    """把档案 + 本机当前状态交给服务端，算出恢复清单。"""
    return cloud_flow.post_profile_restore(bundle=bundle, device_state=build_device_state())
# ==== v0.7.0 换机恢复 end ====


# ==== v0.7.1 学生端复盘中心 begin ====
REVIEW_KINDS = {"wrong-book", "weak-points", "calendar", "score-trend"}


def _review_identity(params: dict[str, str]) -> dict[str, str]:
    """复盘接口的身份：优先用调用方给的，其次用本机已保存的学习身份。"""
    try:
        snapshot = state.snapshot()
    except Exception:
        snapshot = {}
    identity = _identity_from_snapshot(snapshot if isinstance(snapshot, dict) else {})
    student_id = str(params.get("student_id") or "").strip() or identity["student_id"]
    school_name = str(params.get("school_name") or "").strip() or identity["school_name"]
    student_name = str(params.get("student_name") or "").strip() or identity["student_name"]
    if not student_id and student_name and school_name:
        # v0.9.9：服务端身份键是「姓名」，不是「姓名@学校」。旧写法会让同一个学生
        # 在云端变成两个互不可见的身份（提交用姓名、查询用 @ 写法，永远查不到）。
        student_id = str(student_name or "").strip()
    return {"student_id": student_id, "school_name": school_name, "student_name": student_name}


def build_review_payload(kind: str, params: dict[str, str]) -> dict[str, object]:
    """把四张复盘表统一成一种返回结构，前端只处理 {ok, data|error}。

    服务端算不出来时也会带回 ``data_error`` 与空集合，这里原样透传，
    不在本地编造数据 —— 复盘结论必须来自真实评审记录。
    """
    if kind not in REVIEW_KINDS:
        return {"ok": False, "error": {"code": "NOT_FOUND", "message": "未知的复盘类型。"}}
    identity = _review_identity(params)
    if not (identity["student_id"] or (identity["school_name"] and identity["student_name"])):
        return {
            "ok": False,
            "error": {"code": "IDENTITY_NOT_FOUND", "message": "还没有建立学习身份，请先填写学校与姓名。"},
        }
    if kind == "wrong-book":
        payload = cloud_flow.fetch_wrong_book(**identity, limit=str(params.get("limit") or ""))
    elif kind == "weak-points":
        payload = cloud_flow.fetch_weak_points(**identity)
    elif kind == "calendar":
        payload = cloud_flow.fetch_learning_calendar(**identity, month=str(params.get("month") or ""))
    else:
        payload = cloud_flow.fetch_score_trend(**identity)
    if payload.get("ok") and isinstance(payload.get("data"), dict):
        payload["data"].setdefault("identity", identity)
    payload.setdefault("kind", kind)
    return payload
# ==== v0.7.1 学生端复盘中心 end ====


def flush_outbox_best_effort(limit: int = 5) -> dict[str, object]:
    """后台补传一次；任何异常都不能冒泡打断桌面主流程。"""
    try:
        return submission_bus.flush(limit=limit)
    except Exception as exc:
        return {"ok": False, "processed": 0, "sent": 0, "results": [], "error": str(exc)}


def start_outbox_worker() -> None:
    """断网时排队、恢复后自动补传的后台线程（进程内只启动一次）。"""
    global _outbox_worker_started
    with _outbox_worker_lock:
        if _outbox_worker_started:
            return
        _outbox_worker_started = True

    def _loop() -> None:
        while True:
            try:
                flush_outbox_best_effort(limit=5)
            except Exception:
                pass
            threading.Event().wait(OUTBOX_AUTO_FLUSH_SECONDS)

    threading.Thread(target=_loop, name="studycheck-outbox", daemon=True).start()
# ==== v0.6.0 提交可靠性中心 end ====
# ==== v0.6.0 学生流程总览 end ====


class StudyCheckHandler(SimpleHTTPRequestHandler):
    server_version = "StudyCheckLocal/0.1"

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, directory=str(ASSET_DIR), **kwargs)

    def log_message(self, _format: str, *_args: object) -> None:
        return

    def _json(self, payload: object, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        expected = str(getattr(self.server, "session_token", ""))
        supplied = str(self.headers.get("X-StudyCheck-Session") or "")
        return bool(expected) and secrets.compare_digest(expected, supplied)

    def _payload(self, maximum: int = 2 * 1024 * 1024) -> dict[str, object]:
        length = int(self.headers.get("Content-Length") or 0)
        if length < 0 or length > maximum:
            raise ValueError("请求内容大小无效。")
        if not length:
            return {}
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("请求内容必须是 JSON 对象。")
        return payload

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        route = parsed.path
        if route == "/api/health":
            self._json({"ok": True, "service": "studycheck-local"})
            return
        if route == "/api/learning/insights":
            # M4 SC-04a 本地按时率洞察（新增只读端点）：只读本机快照。
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                params = {key: str((values or [""])[0]) for key, values in parse_qs(parsed.query).items()}
                self._json(build_learning_insights(params))
            except Exception as exc:
                self._json({"ok": False, "error": f"读取本地洞察失败：{exc}"}, 500)
            return
        if route == "/api/state":
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                self._json({"ok": True, "data": state.snapshot()})
            except Exception as exc:
                self._json({"ok": False, "error": f"读取本地状态失败：{exc}"}, 500)
            return
        if route == "/api/ui/preferences":
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                self._json({"ok": True, "result": actions.load_ui_preferences()})
            except Exception as exc:
                self._json({"ok": False, "error": f"读取主题偏好失败：{exc}"}, 500)
            return
        if route == "/api/update/status":
            # 后台自动更新的只读状态（2026-11-19）：界面用它显示
            # "vX 已下载好，下次启动自动生效"，不做任何下载动作。
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                self._json({"ok": True, "result": actions.auto_update_status()})
            except Exception as exc:
                self._json({"ok": False, "error": f"读取更新状态失败：{exc}"}, 500)
            return
        if route == "/api/codex/status":
            # 顶部状态栏的 Codex 状态（2026-11-20）：只读、带 60 秒缓存。
            # 学生要看清「是本机没装、还是装了起不来」，不能只给一句「检测到」。
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                force = str((parse_qs(parsed.query).get("refresh") or [""])[0]) == "1"
                self._json({"ok": True, "result": actions.codex_status_badge(force=force)})
            except Exception as exc:
                self._json({"ok": False, "error": f"读取 Codex 状态失败：{exc}"}, 500)
            return
        if route == "/api/task/requirements":
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                self._json({"ok": True, "result": actions.task_requirements()})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route in {"/api/evidence", "/api/task/source", "/api/logs/recent"}:
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                if route == "/api/evidence":
                    result = actions.learning_evidence()
                elif route == "/api/task/source":
                    result = actions.task_source_preview()
                else:
                    result = actions.recent_runtime_logs()
                self._json({"ok": True, "result": result})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route == "/api/homework":
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                item_id = str((parse_qs(parsed.query).get("item_id") or [""])[0])
                self._json({"ok": True, "result": actions.homework_form(item_id)})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route == "/api/v06/overview":
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                query = parse_qs(parsed.query)
                params = {key: str((values or [""])[0]) for key, values in query.items()}
                self._json(build_v06_overview(params))
            except Exception as exc:
                self._json({
                    "ok": False,
                    "error": {"code": "LOCAL_ERROR", "message": f"读取状态失败：{exc}"},
                    "diagnosis": {"ok": False, "error": {"code": "LOCAL_ERROR", "message": str(exc)}},
                    "tracking": {"ok": False, "error": {"code": "LOCAL_ERROR", "message": str(exc)}},
                    "redo": {"ok": True, "data": {"items": [], "todo_count": 0}},
                })
            return
        if route == "/api/v06/submission-center":
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                self._json(build_submission_center(parse_qs(parsed.query)))
            except Exception as exc:
                self._json({"ok": False, "error": {"code": "LOCAL_ERROR", "message": str(exc)},
                            "stats": {}, "items": []})
            return
        # ==== SC-08 快照恢复入口 begin ====
        if route == "/api/v06/snapshots":
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                self._json(build_snapshot_list())
            except Exception as exc:
                self._json({"ok": False, "error": {"code": "LOCAL_ERROR", "message": str(exc)}})
            return
        # ==== SC-08 快照恢复入口 end ====
        # ==== v0.7.0 换机恢复 begin ====
        if route == "/api/v06/profile/export":
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                query = parse_qs(parsed.query)
                params = {key: str((values or [""])[0]) for key, values in query.items()}
                self._json(build_profile_export(params))
            except Exception as exc:
                self._json({"ok": False, "error": {"code": "LOCAL_ERROR", "message": str(exc)}})
            return
        if route == "/api/v06/profile/device-state":
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                self._json({"ok": True, "device_state": build_device_state()})
            except Exception as exc:
                self._json({"ok": False, "error": {"code": "LOCAL_ERROR", "message": str(exc)}})
            return
        # ==== v0.7.0 换机恢复 end ====
        # ==== v0.7.1 学生端复盘中心 begin ====
        if route.startswith("/api/v06/review/"):
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                query = parse_qs(parsed.query)
                params = {key: str((values or [""])[0]) for key, values in query.items()}
                self._json(build_review_payload(route.rsplit("/", 1)[-1], params))
            except Exception as exc:
                self._json({"ok": False, "error": {"code": "LOCAL_ERROR", "message": str(exc)}})
            return
        # ==== v0.7.1 学生端复盘中心 end ====
        if route == "/api/submit-readiness":
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                query = parse_qs(parsed.query)
                day_key = str((query.get("day_key") or [""])[0])
                video_id = str((query.get("video_id") or [""])[0])
                # 没带 video_ids = 老界面（整天范围）；带了才是多选。
                # 两者不能都当成空列表，否则老调用会被「一张卡都没选」拦成 400。
                raw_video_ids = query.get("video_ids")
                video_ids = (
                    [str(value) for value in raw_video_ids if str(value).strip()]
                    if raw_video_ids is not None
                    else None
                )
                self._json({"ok": True, "result": actions.submit_readiness(day_key, video_id, video_ids)})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route == "/api/playback/diagnostics":
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                query = parse_qs(parsed.query)
                self._json({"ok": True, "result": actions.playback_diagnostics(
                    str((query.get("item_id") or [""])[0])
                )})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route == "/api/homework/attachment/preview":
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                query = parse_qs(parsed.query)
                result = actions.preview_homework_file(
                    str((query.get("item_id") or [""])[0]),
                    str((query.get("field_key") or [""])[0]),
                    str((query.get("saved_path") or [""])[0]),
                )
                self._json({"ok": True, "result": result})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route == "/api/homework/attachment":
            try:
                payload = self._payload(30 * 1024 * 1024)
                result = actions.upload_homework_file(
                    str(payload.get("item_id") or ""), str(payload.get("field_key") or ""),
                    str(payload.get("file_name") or ""), str(payload.get("content") or ""),
                    str(payload.get("content_type") or ""),
                )
                self._json({"ok": True, "result": result})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route == "/api/homework/attachment/delete":
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                payload = self._payload(64 * 1024)
                result = actions.remove_homework_file(
                    str(payload.get("item_id") or ""),
                    str(payload.get("field_key") or ""),
                    str(payload.get("saved_path") or ""),
                )
                self._json({"ok": True, "result": result})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route.startswith("/api/jobs/"):
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            job_id = route.rsplit("/", 1)[-1]
            with JOBS_LOCK:
                job = dict(JOBS.get(job_id) or {})
            if not job:
                self._json({"ok": False, "error": "任务不存在或已失效。"}, 404)
            else:
                self._json({"ok": True, "job": job})
            return
        # ==== 0.14.0 Phase 1 学习库 begin ====
        if route == "/api/library/state":
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                self._json({"ok": True, "result": _library_state_payload()})
            except Exception as exc:
                self._json({"ok": False, "error": f"读取学习库失败：{exc}"}, 500)
            return
        if route.startswith("/api/library/") and route.endswith("/unlocks/"):
            # GET /api/library/<library_item_id>/unlocks/ 只读代理（L2 新分支；通用详情分支不动）。
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            library_item_id = route[len("/api/library/"):-len("/unlocks/")].strip("/")
            if not library_item_id or "/" in library_item_id:
                self._json({"ok": False, "error": "学习库条目地址不正确。"}, 404)
                return
            try:
                self._json({"ok": True, "result": _library_unlocks_payload(library_item_id)})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc) or "读取闯关进度失败。"}, 400)
            return
        if route == "/api/student/calendar":
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                self._json({"ok": True, "result": _calendar_payload()})
            except Exception as exc:
                self._json({"ok": False, "error": f"读取截止日历失败：{exc}"}, 500)
            return
        if route.startswith("/api/library/"):
            # GET /api/library/<library_item_id>/ 详情代理（只读，不写缓存）。
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            library_item_id = route[len("/api/library/"):].strip("/")
            if not library_item_id or "/" in library_item_id:
                self._json({"ok": False, "error": "学习库条目地址不正确。"}, 404)
                return
            try:
                self._json({"ok": True, "result": _library_item_payload(library_item_id)})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc) or "读取课程详情失败。"}, 400)
            return
        # ==== 0.15.0 O2 徽章 begin ====
        if route == "/api/student/badges":
            # GET /api/student/badges 只读徽章代理：在线拉取，离线返回空列表。
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                self._json({"ok": True, "result": _badges_payload()})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc) or "读取徽章失败。"}, 400)
            return
        # ==== 0.15.0 O2 徽章 end ====
        # ==== 课表真机 UI（D 路）begin ====
        if route == "/api/student/timetable":
            # GET /api/student/timetable 只读代理：已确认课表 + 空闲分析。
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                self._json({"ok": True, "result": _timetable_payload()})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc) or "读取课表失败。"}, 400)
            return
        if route == "/api/student/smart-plan":
            # GET /api/student/smart-plan 只读代理：按课表排好的学习任务与排档。
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                self._json({"ok": True, "result": _smart_plan_payload()})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc) or "读取智能排档失败。"}, 400)
            return
        # ==== 课表真机 UI（D 路）end ====
        # ==== 0.14.0 Phase 1 学习库 end ====
        # ==== 0.15.0 L4 逐集笔记 begin ====
        if route == "/api/notes" or route.startswith("/api/notes/"):
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                if route == "/api/notes":
                    params = {key: str((values or [""])[0]) for key, values in parse_qs(parsed.query).items()}
                    self._json({"ok": True, "result": _notes_list_payload(params)})
                else:
                    note_id = route[len("/api/notes/"):].strip("/")
                    if not note_id or "/" in note_id or not note_id.isdigit():
                        self._json({"ok": False, "error": "笔记地址不正确。"}, 404)
                        return
                    self._json({"ok": True, "result": _notes_item_payload(int(note_id))})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc) or "读取笔记失败。"}, 400)
            return
        # ==== 课程册一期 begin ====
        if route == "/api/catalog/":
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                params = {key: str((values or [""])[0]) for key, values in parse_qs(parsed.query).items()}
                self._json({"ok": True, "result": _catalog_list_payload(params)})
            except Exception as exc:
                self._json({"ok": False, "error": f"读取课程册失败：{exc}"}, 500)
            return
        if route == "/api/catalog/storage/":
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                self._json({"ok": True, "result": _catalog_storage_payload()})
            except Exception as exc:
                self._json({"ok": False, "error": f"读取存储总览失败：{exc}"}, 500)
            return
        if route.startswith("/api/catalog/"):
            # GET /api/catalog/<course_key>/ 详情代理（只读；打开即记一次最后学习时间）。
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            course_key = unquote(route[len("/api/catalog/"):].strip("/"))
            if not course_key or "/" in course_key:
                self._json({"ok": False, "error": "课程册地址不正确。"}, 404)
                return
            try:
                self._json({"ok": True, "result": _catalog_detail_payload(course_key)})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc) or "读取课程详情失败。"}, 400)
            return
        # ==== 课程册一期 end ====
        super().do_GET()

    def do_POST(self) -> None:
        route = urlparse(self.path).path
        # R3 / T-C1C2C3：本地遥测桥接端点。单个学生的浏览器只连 127.0.0.1，
        # 这两个端点只入本地 pending 队列、不回传业务数据，因此与需要会话令牌的
        # 业务 POST 分开：任何异常都静默成功，绝不打扰学生。
        if route in {"/api/telemetry/report", "/api/feedback/submit"}:
            try:
                payload = self._payload(2 * 1024 * 1024)
                from services import telemetry_sink

                if route == "/api/telemetry/report":
                    event = telemetry_sink.report_event(
                        str(payload.get("event_type") or "log"),
                        payload.get("payload") if isinstance(payload.get("payload"), dict) else {},
                        student_id=str(payload.get("student_id") or ""),
                        assignment_id=str(payload.get("assignment_id") or ""),
                        correlation_id=payload.get("correlation_id"),
                    )
                    self._json({"ok": True, "event": event})
                else:
                    feedback = telemetry_sink.report_feedback(
                        category=str(payload.get("category") or ""),
                        content=str(payload.get("content") or ""),
                        context=payload.get("context") if isinstance(payload.get("context"), dict) else {},
                        student_id=str(payload.get("student_id") or ""),
                    )
                    self._json({"ok": True, "ticket": feedback, "skipped": feedback is None})
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            except Exception:
                # 上报绝不影响学生界面；失败也回 ok，队列本身已由 sink 保守处理。
                self._json({"ok": True, "skipped": True})
            return
        if not self._authorized():
            self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
            return
        if route == "/api/open/contact-form":
            # 问题备注表（2026-11-20）：pywebview/WebView2 里 target="_blank" 不一定
            # 能开新窗口，统一交给系统默认浏览器打开，两条启动路径行为一致。
            try:
                self._json({"ok": True, "result": actions.open_contact_form()})
            except Exception as exc:
                self._json({"ok": False, "error": f"打开备注表失败：{exc}"}, 500)
            return
        if route.startswith("/api/thesis/"):
            # ==== 论文板块：独立业务层，数据落 user_data/data，不碰现有板块 ====
            try:
                payload = self._payload(20 * 1024 * 1024)  # 论文正文/导入文件可能较长
            except (ValueError, UnicodeError, json.JSONDecodeError) as exc:
                self._json({"ok": False, "error": {"code": "INVALID_PAYLOAD", "message": str(exc)}}, 400)
                return
            from services import thesis_service

            action = route.rsplit("/", 1)[-1]
            try:
                if action == "list":
                    self._json({"ok": True, "result": {
                        "papers": thesis_service.list_papers(),
                        "config": thesis_service.get_config(),
                        "stats": thesis_service.paper_stats(),
                    }})
                elif action == "config-get":
                    self._json({"ok": True, "result": thesis_service.get_config()})
                elif action == "config-save":
                    self._json({"ok": True, "result": thesis_service.save_config(payload.get("config"))})
                elif action == "config-reset":
                    self._json({"ok": True, "result": thesis_service.reset_config()})
                elif action == "add":
                    paper = thesis_service.add_paper(
                        str(payload.get("title") or ""),
                        str(payload.get("course") or ""),
                        str(payload.get("deadline") or ""),
                    )
                    self._json({"ok": True, "result": {"paper": paper, "papers": thesis_service.list_papers()}})
                elif action == "import-file":
                    parsed = thesis_service.import_from_file(
                        str(payload.get("filename") or ""),
                        str(payload.get("data") or ""),
                    )
                    self._json({"ok": True, "result": parsed})
                elif action == "update":
                    paper = thesis_service.update_paper(str(payload.get("id") or ""), payload.get("changes") or {})
                    self._json({"ok": True, "result": {"paper": paper, "papers": thesis_service.list_papers()}})
                elif action == "delete":
                    result = thesis_service.delete_paper(str(payload.get("id") or ""))
                    result["papers"] = thesis_service.list_papers()
                    self._json({"ok": True, "result": result})
                elif action == "analyze-status":
                    self._json({"ok": True, "result": thesis_service.analyze_status(str(payload.get("id") or ""))})
                elif action == "analyses":
                    self._json({"ok": True, "result": {"items": thesis_service.list_analyses(str(payload.get("id") or ""))}})
                elif action == "analysis-delete":
                    self._json({"ok": True, "result": thesis_service.delete_analysis(str(payload.get("id") or ""))})
                elif action == "export":
                    self._json({"ok": True, "result": thesis_service.export_report(str(payload.get("id") or ""))})
                elif action == "submit":
                    self._json({"ok": True, "result": thesis_service.submit_progress(str(payload.get("id") or ""))})
                elif action == "receipt":
                    self._json({"ok": True, "result": thesis_service.get_receipt(str(payload.get("submission_id") or ""))})
                elif action == "receipts":
                    self._json({"ok": True, "result": {"items": thesis_service.list_receipts(str(payload.get("id") or ""))}})
                elif action == "explain-status":
                    self._json({"ok": True, "result": thesis_service.explain_status()})
                elif action == "explain":
                    # AI 解释选中内容（耗时），异步 job
                    explain_text = str(payload.get("text") or "")
                    explain_mode = str(payload.get("mode") or "explain")
                    job_id = uuid.uuid4().hex
                    with JOBS_LOCK:
                        JOBS[job_id] = {"status": "queued", "message": "正在准备讲解……"}
                    threading.Thread(
                        target=_run_thesis_explain_job,
                        args=(job_id, explain_text, explain_mode),
                        daemon=True,
                    ).start()
                    self._json({"ok": True, "job_id": job_id, "result": {"job_id": job_id}}, 202)
                elif action == "analyze":
                    # AI 分析耗时，走异步 job（与 /api/self-check 一致）
                    paper_id = str(payload.get("id") or "")
                    job_id = uuid.uuid4().hex
                    with JOBS_LOCK:
                        JOBS[job_id] = {"status": "queued", "message": "正在准备 AI 分析……"}
                    threading.Thread(
                        target=_run_thesis_analyze_job, args=(job_id, paper_id), daemon=True
                    ).start()
                    self._json({"ok": True, "job_id": job_id, "result": {"job_id": job_id}}, 202)
                elif action == "guide-status":
                    from services import guide_service
                    self._json({"ok": True, "result": guide_service.guide_status(str(payload.get("id") or ""))})
                elif action == "guide-get":
                    from services import guide_service
                    self._json({"ok": True, "result": {"guide": guide_service.get_guide(str(payload.get("id") or ""))}})
                elif action == "guide":
                    # AI 导读耗时，走异步 job
                    from services import guide_service
                    paper_id = str(payload.get("id") or "")
                    job_id = uuid.uuid4().hex
                    with JOBS_LOCK:
                        JOBS[job_id] = {"status": "queued", "message": "正在准备 AI 导读……"}
                    threading.Thread(
                        target=_run_thesis_guide_job, args=(job_id, paper_id), daemon=True
                    ).start()
                    self._json({"ok": True, "job_id": job_id, "result": {"job_id": job_id}}, 202)
                else:
                    self._json({"ok": False, "error": {"code": "UNKNOWN_ACTION", "message": "未知的论文操作。"}}, 404)
            except ValueError as exc:
                self._json({"ok": False, "error": {"code": "THESIS_INPUT", "message": str(exc)}}, 400)
            except Exception as exc:
                self._json({"ok": False, "error": {
                    "code": str(getattr(exc, "code", "THESIS_ERROR")),
                    "message": str(exc) or type(exc).__name__,
                }}, 400)
            return

        if route.startswith("/api/schedule/"):
            # ==== 阶段① 我的课表：预览/确认只写本地；push/pull 才联网 ====
            try:
                payload = self._payload()
            except (ValueError, UnicodeError, json.JSONDecodeError) as exc:
                self._json({"ok": False, "error": {"code": "INVALID_PAYLOAD", "message": str(exc)}}, 400)
                return
            from services import schedule_service

            action = route.rsplit("/", 1)[-1]
            try:
                if action == "status":
                    self._json({"ok": True, "result": schedule_service.status()})
                elif action == "preview":
                    parsed = schedule_service.parse_text(
                        str(payload.get("text") or ""),
                        image=str(payload.get("image") or ""),
                    )
                    base = payload.get("schedule")
                    if not isinstance(base, dict):
                        base = {}
                    base = {**base, "entries": parsed["entries"]} if parsed["entries"] else base
                    preview = schedule_service.preview(base)
                    preview["unparsed"] = parsed["unparsed"]
                    preview["extracted_text"] = parsed.get("extracted_text") or ""
                    self._json({"ok": True, "result": preview})
                elif action == "evidence":
                    # 课表照片凭证：本地保存，push 时随课表一起上传。
                    from storage import schedule_store as _sched_store
                    state = _sched_store.save_evidence(payload.get("evidence") or [])
                    self._json({"ok": True, "result": {"evidence": state.get("evidence") or []}})
                elif action == "draft":
                    schedule_service.save_draft(payload.get("schedule") or {})
                    self._json({"ok": True, "result": schedule_service.status()})
                elif action == "confirm":
                    schedule_service.confirm(payload.get("schedule") or {})
                    self._json({"ok": True, "result": schedule_service.status()})
                elif action == "push":
                    self._json({"ok": True, "result": schedule_service.push()})
                elif action == "pull":
                    self._json({"ok": True, "result": schedule_service.pull(adopt=bool(payload.get("adopt")))})
                else:
                    self._json({"ok": False, "error": {"code": "UNKNOWN_ACTION", "message": "未知的课表操作。"}}, 404)
            except Exception as exc:
                code = str(getattr(exc, "code", "SCHEDULE_ERROR"))
                detail = getattr(exc, "detail", None) or {}
                self._json({"ok": False, "error": {"code": code, "message": str(exc) or type(exc).__name__, **detail}}, 400)
            return
        if route.startswith("/api/plan/"):
            # ==== 阶段② 今日计划：默认读本地缓存，只有 sync/回写才联网 ====
            try:
                payload = self._payload()
            except (ValueError, UnicodeError, json.JSONDecodeError) as exc:
                self._json({"ok": False, "error": {"code": "INVALID_PAYLOAD", "message": str(exc)}}, 400)
                return
            from services import study_plan_service

            action = route.rsplit("/", 1)[-1]
            try:
                if action == "today":
                    self._json({"ok": True, "result": study_plan_service.today(str(payload.get("date") or ""))})
                elif action == "upcoming":
                    self._json({"ok": True, "result": {
                        "days": study_plan_service.upcoming(
                            int(payload.get("days") or 7), str(payload.get("start") or ""),
                        ),
                        "summary": study_plan_service.summary(),
                    }})
                elif action == "sync":
                    self._json({"ok": True, "result": study_plan_service.sync()})
                elif action == "item-status":
                    self._json({"ok": True, "result": study_plan_service.mark_item(
                        str(payload.get("item_id") or ""), str(payload.get("status") or ""),
                    )})
                elif action == "absence":
                    raw_dates = payload.get("dates")
                    dates = raw_dates if isinstance(raw_dates, list) else [payload.get("date")]
                    self._json({"ok": True, "result": study_plan_service.report_absence(
                        [str(item) for item in dates if str(item or "").strip()],
                        str(payload.get("reason") or ""),
                    )})
                elif action == "absences":
                    self._json({"ok": True, "result": study_plan_service.absences()})
                elif action == "fill-sunday":
                    raw_ids = payload.get("item_ids")
                    self._json({"ok": True, "result": study_plan_service.fill_sunday(
                        str(payload.get("date") or ""),
                        [str(item) for item in raw_ids] if isinstance(raw_ids, list) else None,
                    )})
                else:
                    self._json({"ok": False, "error": {"code": "UNKNOWN_ACTION", "message": "未知的计划操作。"}}, 404)
            except Exception as exc:
                self._json({"ok": False, "error": {
                    "code": str(getattr(exc, "code", "PLAN_ERROR")), "message": str(exc) or type(exc).__name__,
                }}, 400)
            return
        if route == "/api/playback/external":
            try:
                payload = self._payload()
                result = actions.open_video_external(str(payload.get("item_id") or ""))
                self._json({"ok": True, "result": result})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route == "/api/ui/preferences":
            try:
                payload = self._payload()
                self._json({"ok": True, "result": actions.save_ui_preferences(payload)})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route == "/api/profile":
            try:
                payload = self._payload()
                result = actions.save_profile(
                    str(payload.get("student_name") or ""),
                    str(payload.get("school_name") or ""),
                    str(payload.get("recovery_code") or ""),
                )
                self._json({"ok": True, "result": result})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route == "/api/first-run/ack":
            try:
                self._json({"ok": True, "result": actions.acknowledge_first_run()})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route == "/api/profile/avatar":
            try:
                payload = self._payload()
                result = actions.upload_avatar(str(payload.get("avatar_data_url") or ""))
                self._json({"ok": True, "result": result})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route == "/api/reminders/ack":
            try:
                payload = self._payload()
                raw_ids = payload.get("notification_ids")
                notification_ids = raw_ids if isinstance(raw_ids, list) else []
                result = actions.acknowledge_reminders(notification_ids)
                self._json({"ok": True, "result": result})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route == "/api/assignments/activate":
            try:
                payload = self._payload()
                result = actions.activate_teacher_assignment(str(payload.get("path") or ""))
                self._json({"ok": True, "result": result})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route == "/api/homework":
            try:
                payload = self._payload()
                raw_answers = payload.get("answers")
                answers = raw_answers if isinstance(raw_answers, dict) else {}
                result = actions.save_homework(str(payload.get("item_id") or ""), answers)
                self._json({"ok": True, "result": result})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route == "/api/open-location":
            try:
                payload = self._payload()
                result = actions.open_runtime_location(str(payload.get("kind") or ""), str(payload.get("item_id") or ""))
                self._json({"ok": True, "result": result})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        # ==== SC-05 REQ-1 设备重新激活 begin ====
        if route == "/api/v06/device/reactivate":
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                self._json(build_device_reactivation(self._payload()))
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        # ==== SC-05 REQ-1 设备重新激活 end ====
        # ==== SC-08 快照恢复入口 begin ====
        if route == "/api/v06/snapshots/restore":
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                self._json(build_snapshot_restore(self._payload()))
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        # ==== SC-08 快照恢复入口 end ====
        # ==== v0.7.0 换机恢复 begin ====
        if route == "/api/v06/profile/restore":
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                payload = self._payload(16 * 1024 * 1024)
                bundle = payload.get("bundle")
                if not isinstance(bundle, dict):
                    self._json({"ok": False, "error": "档案文件内容不对，请重新选择。"}, 400)
                    return
                self._json(build_profile_restore(bundle))
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        # ==== v0.7.0 换机恢复 end ====
        # ==== v0.7.2 错题已掌握 begin ====
        if route == "/api/v06/review/mastered":
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                payload = self._payload()
            except (ValueError, UnicodeError, json.JSONDecodeError) as exc:
                self._json({"ok": False, "error": {"code": "INVALID_PAYLOAD",
                                                   "message": str(exc) or "请求内容不是合法 JSON 对象。"}}, 400)
                return
            raw_mastered = payload.get("mastered", True)
            if isinstance(raw_mastered, str):
                mastered = raw_mastered.strip().lower() not in {"false", "0", "no", ""}
            else:
                mastered = bool(raw_mastered)
            identity = _review_identity({
                "student_id": str(payload.get("student_id") or ""),
                "school_name": str(payload.get("school_name") or ""),
                "student_name": str(payload.get("student_name") or ""),
            })
            if not (identity["student_id"] or (identity["school_name"] and identity["student_name"])):
                self._json({"ok": False, "error": {"code": "IDENTITY_NOT_FOUND",
                                                   "message": "还没有建立学习身份，请先填写学校与姓名。"}})
                return
            try:
                result = cloud_flow.post_mastered(
                    **identity,
                    assignment_key=str(payload.get("assignment_key") or ""),
                    issue_key=str(payload.get("issue_key") or ""),
                    issue_message=str(payload.get("issue_message") or ""),
                    mastered=mastered,
                )
            except Exception as exc:
                self._json({"ok": False, "error": {"code": "LOCAL_ERROR", "message": str(exc)}})
                return
            if isinstance(result, dict) and result.get("ok"):
                data = result.get("data") if isinstance(result.get("data"), dict) else {}
                _remember_local_mastered(
                    str(payload.get("assignment_key") or ""),
                    str(data.get("issue_key") or payload.get("issue_key") or ""),
                    mastered,
                )
            self._json(result)
            return
        # ==== v0.7.2 错题已掌握 end ====
        if route in {"/api/codex/check", "/api/codex/repair", "/api/course/reparse", "/api/self-check", "/api/update/check", "/api/update/download", "/api/cloud/status", "/api/profile/sync", "/api/reminders", "/api/assignments/sync", "/api/cloud/retry", "/api/cloud/retry-pending", "/api/submission/withdraw", "/api/v06/outbox/flush", "/api/v06/outbox/retry", "/api/repair/scan", "/api/repair/run"}:
            try:
                payload = self._payload()
                day_key = str(payload.get("day_key") or "")
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
                return
            job_id = uuid.uuid4().hex
            with JOBS_LOCK:
                if route == "/api/self-check":
                    active = next(
                        (
                            (existing_id, job)
                            for existing_id, job in JOBS.items()
                            if job.get("kind") == "self_check"
                            and job.get("status") in {"queued", "running"}
                        ),
                        None,
                    )
                    if active is not None:
                        self._json({"ok": True, "job_id": active[0], "reused": True}, 202)
                        return
                JOBS[job_id] = {"status": "queued", "message": "正在准备……"}
                if route == "/api/self-check":
                    JOBS[job_id]["kind"] = "self_check"
            if route == "/api/codex/check":
                target_args = (_run_codex_check_job, (job_id, day_key))
            elif route == "/api/v06/outbox/flush":
                target_args = (_run_simple_job, (job_id, "正在补传排队的提交……", actions.retry_pending_submissions, 10))
            elif route == "/api/v06/outbox/retry":
                target_args = (_run_simple_job, (job_id, "正在重新提交……", actions.retry_cloud_submission, str(payload.get("submission_id") or "")))
            elif route == "/api/codex/repair":
                target_args = (_run_codex_repair_job, (job_id,))
            elif route == "/api/course/reparse":
                target_args = (_run_course_reparse_job, (job_id,))
            elif route == "/api/repair/scan":
                target_args = (_run_self_repair_scan_job, (job_id,))
            elif route == "/api/repair/run":
                only = payload.get("only") if isinstance(payload.get("only"), list) else None
                only = [str(value) for value in only if str(value).strip()] if only else None
                target_args = (
                    _run_self_repair_job,
                    (job_id, only, bool(payload.get("use_codex", True))),
                )
            elif route == "/api/self-check":
                video_ids = payload.get("video_ids") if isinstance(payload.get("video_ids"), list) else None
                target_args = (
                    _run_self_check_job,
                    (job_id, day_key, str(payload.get("video_id") or ""), video_ids, str(payload.get("self_assessment") or "")),
                )
            elif route == "/api/update/check":
                target_args = (_run_update_check_job, (job_id,))
            elif route == "/api/update/download":
                target_args = (_run_update_download_job, (job_id, payload))
            elif route == "/api/cloud/status":
                target_args = (_run_simple_job, (job_id, "正在查询云端状态……", actions.remote_status))
            elif route == "/api/profile/sync":
                target_args = (_run_simple_job, (job_id, "正在合并云端学习档案……", actions.sync_cloud_profile))
            elif route == "/api/reminders":
                target_args = (_run_simple_job, (job_id, "正在刷新今日提醒……", actions.daily_reminders))
            elif route == "/api/assignments/sync":
                target_args = (_run_simple_job, (job_id, "正在同步老师发布的作业……", actions.sync_teacher_assignments))
            elif route == "/api/cloud/retry-pending":
                target_args = (_run_simple_job, (job_id, "正在补交离线队列……", actions.retry_pending_submissions, 3))
            elif route == "/api/submission/withdraw":
                target_args = (
                    _run_simple_job,
                    (
                        job_id,
                        "正在撤销这条提交……",
                        actions.withdraw_submission,
                        str(payload.get("submission_id") or ""),
                        str(payload.get("reason") or ""),
                    ),
                )
            else:
                target_args = (_run_simple_job, (job_id, "正在重试云端提交……", actions.retry_cloud_submission, str(payload.get("submission_id") or "")))
            threading.Thread(target=target_args[0], args=target_args[1], daemon=True).start()
            self._json({"ok": True, "job_id": job_id}, 202)
            return
        if route == "/api/update/install":
            try:
                payload = self._payload()
                installer = Path(str(payload.get("installer_path") or "")).resolve()
                updates_root = (path_context.USER_DATA_DIR / "updates").resolve()
                if installer.parent != updates_root or not installer.is_file() or installer.suffix.lower() != ".exe":
                    raise ValueError("更新安装包路径无效。")
                # v0.7.8：安装器必须以“脱离本进程 Job”的方式启动。
                _launch_installer_detached(installer)
                self._json({"ok": True, "result": {"message": "更新安装程序已启动，StudyCheck 即将关闭。"}})
                threading.Thread(target=_shutdown_for_update, args=(self.server,), daemon=True).start()
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route == "/api/course/play":
            try:
                payload = self._payload()
                item_id = str(payload.get("item_id") or "")
                result = actions.open_course_item(item_id, self.server.playback)  # type: ignore[attr-defined]
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
                return
            self._json({"ok": True, "result": result})
            return
        if route == "/api/course/download":
            global ACTIVE_DOWNLOAD_JOB_ID
            with JOBS_LOCK:
                active = JOBS.get(ACTIVE_DOWNLOAD_JOB_ID) if ACTIVE_DOWNLOAD_JOB_ID else None
                if active and active.get("status") in {"queued", "running"}:
                    self._json({"ok": True, "job_id": ACTIVE_DOWNLOAD_JOB_ID, "reused": True}, 202)
                    return
                job_id = uuid.uuid4().hex
                ACTIVE_DOWNLOAD_JOB_ID = job_id
                JOBS[job_id] = {"status": "queued", "message": "正在准备下载课程……"}
            threading.Thread(target=_run_download_job, args=(job_id,), daemon=True).start()
            self._json({"ok": True, "job_id": job_id}, 202)
            return
        if route == "/api/course/download-item":
            # 单卡下载：未下载的卡点下去就地拉取；带 force 时覆盖重下（修静音/坏文件）。
            try:
                payload = self._payload()
                item_id = str(payload.get("item_id") or "").strip()
                if not item_id:
                    raise ValueError("缺少视频卡片编号。")
                force = bool(payload.get("force"))
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
                return
            job_id = uuid.uuid4().hex
            with JOBS_LOCK:
                JOBS[job_id] = {"status": "queued", "message": "正在准备下载这条视频……"}
            threading.Thread(
                target=_run_download_item_job, args=(job_id, item_id, force), daemon=True
            ).start()
            self._json({"ok": True, "job_id": job_id}, 202)
            return
        if route == "/api/v06/profile/export":
            try:
                payload = self._payload()
                result = build_profile_export({
                    "student_name": str(payload.get("student_name") or ""),
                    "school_name": str(payload.get("school_name") or ""),
                    "recovery_code": str(payload.get("recovery_code") or ""),
                })
                self._json(result)
            except Exception as exc:
                self._json({"ok": False, "error": {"code": "LOCAL_ERROR", "message": str(exc)}})
            return
        if route == "/api/homework/attachment":
            try:
                payload = self._payload(30 * 1024 * 1024)
                result = actions.upload_homework_file(
                    str(payload.get("item_id") or ""), str(payload.get("field_key") or ""),
                    str(payload.get("file_name") or ""), str(payload.get("content") or ""),
                    str(payload.get("content_type") or ""),
                )
                self._json({"ok": True, "result": result})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route == "/api/homework/attachment/delete":
            try:
                payload = self._payload(64 * 1024)
                result = actions.remove_homework_file(
                    str(payload.get("item_id") or ""),
                    str(payload.get("field_key") or ""),
                    str(payload.get("saved_path") or ""),
                )
                self._json({"ok": True, "result": result})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        # ==== 0.14.0 Phase 1 学习库 begin ====
        if route == "/api/library/claim" or route.startswith("/api/library/claims/"):
            try:
                payload = self._payload()
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
                return
            if route == "/api/library/claim":
                body, status = _library_claim_proxy(payload)
            else:
                body, status = _library_claim_action_proxy(route, payload)
            self._json(body, status)
            return
        # ==== 0.14.0 Phase 1 学习库 end ====
        # ==== 0.15.0 L4 逐集笔记 begin ====
        if route == "/api/notes" or (route.startswith("/api/notes/") and route.endswith("/delete")):
            try:
                payload = self._payload()
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
                return
            if route == "/api/notes":
                body, status = _notes_create_proxy(payload)
            else:
                parts = [part for part in route.split("/") if part]
                if len(parts) == 4 and parts[2].isdigit():
                    body, status = _notes_delete_proxy(int(parts[2]))
                else:
                    body, status = {"ok": False, "error": "笔记地址不正确。"}, 404
            self._json(body, status)
            return
        # ==== 课程册一期 begin ====
        if route == "/api/catalog/delete-batch":
            try:
                payload = self._payload()
                self._json({"ok": True, "result": _catalog_batch_payload(payload)})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route == "/api/catalog/cleanup-residue":
            try:
                payload = self._payload()
                self._json({"ok": True, "result": _catalog_cleanup_residue_payload(payload)})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route == "/api/catalog/trash/empty":
            try:
                payload = self._payload()
                self._json({"ok": True, "result": _catalog_trash_empty_payload(payload)})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route == "/api/catalog/trash/restore":
            try:
                payload = self._payload()
                self._json({"ok": True, "result": _catalog_trash_restore_payload(payload)})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route.startswith("/api/catalog/") and route.endswith("/delete-videos/dry-run"):
            try:
                payload = self._payload()
                self._json({"ok": True, "result": _catalog_delete_payload(route, payload, dry_run=True)})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route.startswith("/api/catalog/") and route.endswith("/delete-videos"):
            try:
                payload = self._payload()
                self._json({"ok": True, "result": _catalog_delete_payload(route, payload, dry_run=False)})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route.startswith("/api/catalog/") and route.endswith("/favorite"):
            try:
                payload = self._payload()
                self._json({"ok": True, "result": _catalog_favorite_payload(route, payload)})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
            return
        if route.startswith("/api/catalog/") and route.endswith("/start-library"):
            # POST /api/catalog/<course_key>/start-library：认领课书页“开始作业”（D2）。
            if not self._authorized():
                self._json({"ok": False, "error": "本地会话无效，请重新打开 StudyCheck。"}, 401)
                return
            try:
                course_key = _catalog_course_key_from_route(route)
                self._json({"ok": True, "result": _catalog_start_library_payload(course_key)})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc) or "作业载入失败。"}, 400)
            return
        # ==== 课程册一期 end ====
        if route != "/api/task/import":
            self._json({"ok": False, "error": "不支持的操作。"}, 404)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > actions.MAX_MARKDOWN_BYTES * 2:
                raise ValueError("学习任务请求大小无效。")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            filename = str(payload.get("filename") or "")
            content = str(payload.get("content") or "")
        except (ValueError, UnicodeError, json.JSONDecodeError) as exc:
            self._json({"ok": False, "error": str(exc) or "无法读取学习任务。"}, 400)
            return
        job_id = uuid.uuid4().hex
        with JOBS_LOCK:
            JOBS[job_id] = {"status": "queued", "message": "正在准备解析学习任务……"}
        threading.Thread(target=_run_import_job, args=(job_id, filename, content), daemon=True).start()
        self._json({"ok": True, "job_id": job_id}, 202)


def _run_thesis_explain_job(job_id: str, text: str, mode: str) -> None:
    """AI 解释选中内容的后台任务：把进度与结果写回 JOBS。"""
    from services import thesis_service

    def progress(message: str) -> None:
        with JOBS_LOCK:
            JOBS[job_id] = {"status": "running", "message": str(message)}

    progress("正在准备讲解……")
    try:
        result = thesis_service.explain_text(text, mode, progress)
    except Exception as exc:  # noqa: BLE001
        with JOBS_LOCK:
            JOBS[job_id] = _job_failure(exc)
        return
    summary = str(result.get("summary") or result.get("summary_text") or "讲解完成。")
    with JOBS_LOCK:
        JOBS[job_id] = {"status": "completed", "message": summary, "result": result}


def _run_thesis_analyze_job(job_id: str, paper_id: str) -> None:
    """论文 AI 分析后台任务：把 Codex 的进度与最终结果写回 JOBS。"""
    from services import thesis_service

    def progress(message: str) -> None:
        with JOBS_LOCK:
            JOBS[job_id] = {"status": "running", "message": str(message)}

    progress("正在准备论文分析……")
    try:
        result = thesis_service.analyze_paper(paper_id, progress)
    except Exception as exc:  # noqa: BLE001
        with JOBS_LOCK:
            JOBS[job_id] = _job_failure(exc)
        return
    # 业务层返回 ok=False 也是“正常完成”，把提示带到前端展示。
    summary = str(result.get("summary") or "分析完成。")
    with JOBS_LOCK:
        JOBS[job_id] = {
            "status": "completed",
            "message": summary,
            "result": result,
        }


def _run_thesis_guide_job(job_id: str, paper_id: str) -> None:
    """论文 AI 导读后台任务：把 Codex 的进度与最终导读写回 JOBS。"""
    from services import guide_service

    def progress(message: str) -> None:
        with JOBS_LOCK:
            JOBS[job_id] = {"status": "running", "message": str(message)}

    progress("正在准备论文导读……")
    try:
        result = guide_service.guide_paper(paper_id, progress)
    except Exception as exc:  # noqa: BLE001
        with JOBS_LOCK:
            JOBS[job_id] = _job_failure(exc)
        return
    summary = str(result.get("summary") or result.get("summary_text") or "导读完成。")
    with JOBS_LOCK:
        JOBS[job_id] = {"status": "completed", "message": summary, "result": result}

def _run_import_job(job_id: str, filename: str, content: str) -> None:
    with JOBS_LOCK:
        JOBS[job_id] = {"status": "running", "message": "正在解析学习任务，首次导入可能需要几分钟……"}
    try:
        result = actions.import_markdown(filename, content)
    except Exception as exc:
        with JOBS_LOCK:
            JOBS[job_id] = {"status": "failed", "message": str(exc)}
        return
    with JOBS_LOCK:
        JOBS[job_id] = {"status": "completed", "message": "学习任务解析完成。", "result": result}


def _run_download_job(job_id: str) -> None:
    def progress(message: str) -> None:
        with JOBS_LOCK:
            JOBS[job_id] = {"status": "running", "message": str(message or "正在下载课程……")}

    progress("正在检查课程和本地文件……")
    try:
        result = actions.download_current_course(progress)
    except Exception as exc:
        with JOBS_LOCK:
            JOBS[job_id] = {"status": "failed", "message": str(exc)}
        return
    failures = [item for item in result.get("results", []) if item.get("error")]
    successes = [item for item in result.get("results", []) if not item.get("error") and (item.get("files") or item.get("ok"))]
    failed_count = int(result.get("failed_count") or len(failures))
    skipped = bool(result.get("skipped"))
    if skipped:
        message = str(result.get("summary") or "当前任务无需下载。")
    elif failed_count and successes:
        message = f"已下载 {len(successes)} 项，{failed_count} 项失败，可重试失败项。"
    elif failed_count:
        message = f"下载失败，共 {failed_count} 项需要重试。"
    else:
        message = str(result.get("summary") or "课程下载完成。")
    with JOBS_LOCK:
        JOBS[job_id] = {
            "status": "completed",
            "message": message,
            "result": {
                "ok": not failed_count,
                "failed_count": failed_count,
                "success_count": len(successes),
                "partial": bool(failed_count and successes),
                "skipped": skipped,
                "online": bool(result.get("online") or result.get("online_count")),
                "retryable": bool(result.get("retryable", failed_count > 0)),
                "suggestion": str(result.get("suggestion") or ("请检查网络后点击下载按钮重试。" if failed_count else "")),
                "summary": message,
            },
        }


def _run_codex_check_job(job_id: str, _unused: str = "") -> None:
    with JOBS_LOCK:
        JOBS[job_id] = {"status": "running", "message": "正在检测 Codex CLI……"}
    try:
        result = actions.codex_status()
    except Exception as exc:
        with JOBS_LOCK:
            JOBS[job_id] = _job_failure(exc)
        return
    with JOBS_LOCK:
        JOBS[job_id] = {"status": "completed", "message": result["message"], "result": result}


def _run_codex_repair_job(job_id: str) -> None:
    def progress(message: str) -> None:
        with JOBS_LOCK:
            JOBS[job_id] = {"status": "running", "message": str(message)}
    try:
        result = actions.repair_codex(progress)
    except Exception as exc:
        with JOBS_LOCK:
            JOBS[job_id] = _job_failure(exc)
        return
    with JOBS_LOCK:
        JOBS[job_id] = {"status": "completed", "message": result["message"], "result": result}


def _run_download_item_job(job_id: str, item_id: str, force: bool = False) -> None:
    """单卡下载（含强制重下）的后台任务。"""

    def progress(message: str) -> None:
        with JOBS_LOCK:
            JOBS[job_id] = {"status": "running", "message": str(message or "正在下载这条视频……")}

    progress("正在准备下载这条视频……")
    try:
        result = actions.download_course_item(item_id, progress, force=force)
    except Exception as exc:
        with JOBS_LOCK:
            JOBS[job_id] = _job_failure(exc)
        return
    with JOBS_LOCK:
        JOBS[job_id] = {
            "status": "completed",
            "message": str(result.get("message") or "下载完成。"),
            "result": result,
        }


def _run_self_repair_scan_job(job_id: str) -> None:
    """升级后全量体检（只读）：逐项检查并回报，不改任何数据。"""

    def progress(message: str) -> None:
        with JOBS_LOCK:
            JOBS[job_id] = {"status": "running", "message": str(message or "正在体检……")}

    progress("正在准备体检……")
    try:
        result = actions.self_repair_scan(progress)
    except Exception as exc:
        with JOBS_LOCK:
            JOBS[job_id] = _job_failure(exc)
        return
    with JOBS_LOCK:
        JOBS[job_id] = {
            "status": "completed",
            "message": str(result.get("message") or "体检完成。"),
            "result": result,
        }


def _run_self_repair_job(job_id: str, only: list[str] | None, use_codex: bool) -> None:
    """按体检结论逐项修复。需要重新解析的课程会调本地 Codex CLI。"""

    def progress(message: str) -> None:
        with JOBS_LOCK:
            JOBS[job_id] = {"status": "running", "message": str(message or "正在修复……")}

    progress("正在准备修复……")
    try:
        result = actions.self_repair_run(progress, only=only, use_codex=use_codex)
    except Exception as exc:
        with JOBS_LOCK:
            JOBS[job_id] = _job_failure(exc)
        return
    with JOBS_LOCK:
        JOBS[job_id] = {
            "status": "completed",
            "message": str(result.get("message") or "修复完成。"),
            "result": result,
        }


def _run_course_reparse_job(job_id: str) -> None:
    """重新解析当前课程：补片长 + 重建 task_config。整个过程只碰结构，不碰作业。"""

    def progress(message: str) -> None:
        with JOBS_LOCK:
            JOBS[job_id] = {"status": "running", "message": str(message or "正在重新解析课程……")}

    progress("正在准备重新解析……")
    try:
        result = actions.reparse_current_course(progress)
    except Exception as exc:
        with JOBS_LOCK:
            JOBS[job_id] = _job_failure(exc)
        return
    with JOBS_LOCK:
        JOBS[job_id] = {
            "status": "completed",
            "message": str(result.get("message") or "重新解析完成。"),
            "result": result,
        }


def _run_simple_job(job_id: str, message: str, callback: object, *args: object) -> None:
    with JOBS_LOCK:
        JOBS[job_id] = {"status": "running", "message": message}
    try:
        result = callback(*args)  # type: ignore[operator]
    except Exception as exc:
        with JOBS_LOCK:
            JOBS[job_id] = _job_failure(exc)
        return
    with JOBS_LOCK:
        JOBS[job_id] = {"status": "completed", "message": "处理完成。", "result": result}


def _run_self_check_job(job_id: str, day_key: str, video_id: str = "", video_ids: list[str] | None = None, self_assessment: str = "") -> None:
    def progress(message: str) -> None:
        with JOBS_LOCK:
            JOBS[job_id] = {"status": "running", "message": str(message)}

    progress("正在检查提交条件……")
    try:
        # 全部用关键字传参：actions.run_self_check 的参数在增长中，
        # 位置传参一改就会连带炸掉外部的 monkeypatch 替身。
        result = actions.run_self_check(
            day_key,
            progress_callback=progress,
            video_id=video_id,
            video_ids=video_ids,
            self_assessment=self_assessment,
        )
    except Exception as exc:
        # 自查是学生唯一出路：失败信息必须说清「哪个文件、下一步做什么」。
        with JOBS_LOCK:
            JOBS[job_id] = _job_failure(exc)
        return
    with JOBS_LOCK:
        JOBS[job_id] = {"status": "completed", "message": "自查与提交处理完成。", "result": result}


def _run_update_check_job(job_id: str) -> None:
    with JOBS_LOCK:
        JOBS[job_id] = {"status": "running", "message": "正在连接更新服务器……"}
    try:
        result = actions.check_update()
    except Exception as exc:
        with JOBS_LOCK:
            JOBS[job_id] = {"status": "failed", "message": str(exc)}
        return
    message = f"发现新版本 v{result['remote_version']}。" if result["newer"] else "当前已经是最新版本。"
    with JOBS_LOCK:
        JOBS[job_id] = {"status": "completed", "message": message, "result": result}


def _run_update_download_job(job_id: str, manifest: dict[str, object]) -> None:
    def progress(message: str) -> None:
        with JOBS_LOCK:
            JOBS[job_id] = {"status": "running", "message": message}
    try:
        # 清单带了便携包就走热更新：后台预置好，下次启动生效，不打断当前使用；
        # 便携包不可用（或准备失败）时回落到原来的安装包流程。
        if manifest.get("portable_url") and manifest.get("portable_sha256"):
            try:
                result = actions.prepare_hot_update(manifest, progress)
            except ValueError as exc:
                progress(f"热更新准备失败，改用安装包：{exc}")
                result = actions.download_update(manifest, progress)
        else:
            result = actions.download_update(manifest, progress)
    except Exception as exc:
        with JOBS_LOCK:
            JOBS[job_id] = {"status": "failed", "message": str(exc)}
        return
    message = (
        "新版本已就绪，下次启动自动生效（当前使用不受影响）。"
        if result.get("mode") == "hot"
        else "更新包已下载并通过校验。"
    )
    with JOBS_LOCK:
        JOBS[job_id] = {"status": "completed", "message": message, "result": result}


def _launch_installer_detached(installer: Path) -> None:
    """启动安装器，并让它脱离当前进程的 PyInstaller Job。

    PyInstaller onefile 的父进程带一个 kill-on-close 的 Job 对象：直接
    ``subprocess.Popen`` 出来的安装器是 Job 内的子进程，父进程一退出（或安装器
    自己 taskkill 掉父进程）它就会被连坐杀掉，学生看到的就是“更新时秒闪退”。
    WMI 的 ``Win32_Process.Create`` 由 WmiPrvSE 创建进程，不在本 Job 内，
    父进程退出/被杀都不会影响安装继续。
    """
    args = ["/AUTOUPDATE", "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]
    command_line = ('"{}" {}'.format(str(installer), " ".join(args))).replace("'", "''")
    script = (
        "$ErrorActionPreference='Stop';"
        "Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
        "-Arguments @{CommandLine='" + command_line + "'} | Out-Null"
    )
    try:
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True, text=True, timeout=60, check=False,
        )
    except Exception as exc:
        raise ValueError(
            f"无法启动更新安装程序：{exc}。请关闭 StudyCheck 后手动运行安装包：{installer}"
        ) from exc
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip().splitlines()
        raise ValueError(
            "无法启动更新安装程序（WMI 被系统策略拦截）。请关闭 StudyCheck 后手动双击安装包："
            + str(installer)
            + (f"（{detail[-1][:160]}）" if detail else "")
        )


def _shutdown_for_update(server: ThreadingHTTPServer) -> None:
    import time
    time.sleep(1)
    process = getattr(server, "browser_process", None)
    if process is not None:
        try:
            process.terminate()
        except Exception:
            pass
    server.shutdown()


def _edge_path() -> Path | None:
    candidates = (
        Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("PROGRAMFILES", "")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Edge/Application/msedge.exe",
    )
    return next((path for path in candidates if path.is_file()), None)


# 固定端口：localStorage 按 origin 隔离，随机端口会让壁纸/主题等偏好每次启动丢失。
# 选一个少见端口，避免与常见开发端口撞车；被占用时退回随机端口（能启动优先于保偏好）。
_DESKTOP_UI_PORT = 8765


def _bind_server_with_fixed_port(handler: type[ThreadingHTTPServer]) -> ThreadingHTTPServer:
    try:
        return ThreadingHTTPServer(("127.0.0.1", _DESKTOP_UI_PORT), handler)
    except OSError:
        return ThreadingHTTPServer(("127.0.0.1", 0), handler)



def _already_running() -> bool:
    """启动前探活：8765 上是否已经有一个本程序实例在跑。

    Windows 的 ``HTTPServer.allow_reuse_address=True`` 让两个进程都能绑上 8765，
    原来的「绑不上就退回随机端口」根本不会触发。两个实例 session_token 各自随机、
    WebView2 的 user-data-dir 又共用，请求可能被分到另一实例，导致反复弹
    「本地会话无效」。所以改为在绑端口之前主动探活。

    只有 ``/api/health`` 明确返回本程序标识（``studycheck-local``）才认定已有实例；
    端口没人、超时、被别的服务占用等任何探测失败一律返回 False，继续正常启动，
    绝不能因为误判把学生卡在门外。
    """
    import urllib.request

    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{_DESKTOP_UI_PORT}/api/health", timeout=0.5
        ) as resp:
            body = resp.read(4096).decode("utf-8", "ignore")
            return resp.status == 200 and "studycheck-local" in body.lower()
    except Exception:
        return False


def _notify_already_running() -> None:
    """已有实例时给一句**学生看得见**的提示。

    注意：PyInstaller ``--windowed`` 打包后没有控制台，``print(stderr)`` 和写日志
    学生都看不到，只会表现为「双击图标没任何反应」，反而像程序坏了。这里额外用
    Windows 原生 MessageBox 弹一个可见提示（ctypes 调 user32，不引入新依赖）。
    """
    message = (
        "检测到 StudyCheck 已经在运行（端口 8765 已有本地实例）。\n"
        "本次启动已取消，请直接使用已经打开的 StudyCheck 窗口。\n"
        "如果确实没有看到窗口，请先在任务管理器里结束所有 StudyCheck 进程后重试。"
    )
    print(message, file=sys.stderr)
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, message, "StudyCheck 已在运行", 0x40)  # MB_ICONINFORMATION
        except Exception:  # noqa: BLE001 - 弹窗失败不能变成启动崩溃
            pass
    try:
        log_dir = Path(path_context.USER_DATA_DIR) / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        with (log_dir / "startup.log").open("a", encoding="utf-8") as handle:
            handle.write(message.replace("\n", " ") + "\n")
    except Exception:
        pass


def _mark_hot_update_ready() -> None:
    """通知热更新模块「本版本已成功启动」。非热更新布局下是空操作。"""
    try:
        from update.version_manager import report_ready_for_exe

        report_ready_for_exe(sys.executable)
    except Exception:
        pass


def _run_self_check() -> None:
    """更新包自检：只验证「这一版能不能起来」，不碰学生数据。

    热更新把新版本登记后会用 ``StudyCheck.exe --self-check`` 判断能不能激活。
    以前这个参数没人处理，exe 会照常打开界面，自检要么超时要么永远「通过」，
    等于没有把关。这里做三件只读的事：

    1. 导入学生端的关键模块（能抓出 ImportError、语法错、循环依赖）；
    2. 编译含大量 f-string 模板的模块（渲染期的语法错在这里暴露，而不是
       等学生点开播放页才炸）；
    3. 确认数据目录可写（换机器、权限异常时能提前失败）。

    **不迁移数据、不写 current.json、不创建窗口。**
    """
    import py_compile

    root = Path(__file__).resolve().parent
    try:
        from learning import day_submit_store, legacy_migration, progress_io, progress_store  # noqa: F401
        from services import playback_page_service  # noqa: F401
        from web_desktop import actions, state  # noqa: F401

        for relative in (
            "services/playback_page_service.py",
            "services/douyin_browser_download.py",
            "web_ui_probe/app.js",
        ):
            target = root / relative
            if not target.is_file():
                continue
            if target.suffix == ".py":
                py_compile.compile(str(target), doraise=True)
            elif target.suffix == ".js":
                # 前端主脚本曾因「从旧补丁恢复」丢过一大段渲染逻辑，语法错在
                # --windowed 下不会报控制台，只会表现为整页按钮全失效。用随包
                # 携带的便携 node 跑一次 `node --check` 把它挡在激活之前。
                # node 缺失时跳过（不因为缺少可选运行时就把新版本判成坏包）。
                node = root / "system" / "runtime" / "node" / "node.exe"
                if node.is_file():
                    import subprocess

                    checked = subprocess.run(
                        [str(node), "--check", str(target)],
                        capture_output=True, text=True, timeout=30,
                    )
                    if checked.returncode != 0:
                        raise RuntimeError(
                            f"{relative} 语法检查失败：{(checked.stderr or '').strip()[:300]}"
                        )

        path_context.DATA_DIR.mkdir(parents=True, exist_ok=True)
        probe = path_context.DATA_DIR / ".selfcheck.tmp"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001 - 自检失败要用非零退出码告诉更新器
        print(f"SELF-CHECK FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    print("SELF-CHECK OK")


def main() -> None:
    if "--self-check" in sys.argv:
        _run_self_check()
        return
    if "--legacy-ui" in sys.argv:
        from desktop_app import main as legacy_main

        legacy_main()
        return
    # 单实例保护：先拿内核命名互斥体，再探活端口。
    # 2026-11-20 现场：学生双击两次，两个进程都在对方监听前完成端口探活，
    # 于是都绑上 8765（Windows allow_reuse_address 允许）、共用 WebView2 数据目录，
    # 请求串台 → 「127.0.0.1 未发送任何数据」。端口探活拦不住「同时启动」这种竞态，
    # 必须用进程级互斥体。锁要持有到 main 结束（存局部变量即可），进程退出自动释放。
    instance_guard = single_instance.acquire_instance_lock()
    if instance_guard is None:
        _notify_already_running()
        return
    if _already_running():
        instance_guard.release()
        _notify_already_running()
        return
    # R3 / T-C1C2C3：进程级日志与全局异常钩子必须在任何可能失败的业务初始化前挂上。
    app_logging.setup_logging()
    app_logging.install_all_hooks()
    startup_storage_check.ensure_startup_storage_ready()
    # 课程册：启动时顺带清掉超过 7 天保留期的回收站分组，不弹窗；失败不阻断启动。
    try:
        from services import course_catalog

        course_catalog.prune_expired_trash()
    except Exception:
        pass
    # 新版本第一次启动：把老结构的学习记录对齐好（幂等、先备份、默认不合并
    # 同名课程），并把摘要留给页面解释一次。失败不阻断启动。
    actions.prepare_first_run()
    # Upgrade retained databases before any self-check job is accepted.  This
    # keeps existing homework and submissions while adding newly required
    # tables/columns (for example review_attempts).
    submission_store.init_db(runtime_context.DB_PATH, runtime_context.ensure_dirs)
    # 端口必须固定：页面把主题 / 强调色 / 自定义壁纸等偏好存在 localStorage 里，
    # 而 localStorage 按 origin（协议 + 域名 + 端口）隔离。之前用端口 0（随机端口）
    # 导致每次启动都是全新 origin，学生换过的壁纸、主题下次打开全部丢失。
    # 这里固定一个端口，被占用则退回随机（退回时偏好仍会丢，但至少能启动）。
    server = _bind_server_with_fixed_port(StudyCheckHandler)
    port = int(server.server_address[1])
    token = secrets.token_urlsafe(18)
    server.session_token = token  # type: ignore[attr-defined]
    dev_view = "homework"
    if "--dev-view" in sys.argv:
        index = sys.argv.index("--dev-view")
        if index + 1 < len(sys.argv) and sys.argv[index + 1] in {"home", "tasks", "homework", "results"}:
            dev_view = sys.argv[index + 1]
    url = f"http://127.0.0.1:{port}/index.html?session={token}&dev_view={dev_view}"
    edge = _edge_path()
    if edge is None:
        from desktop_app import main as legacy_main

        legacy_main()
        return
    threading.Thread(target=server.serve_forever, daemon=True).start()
    # 断网时提交会留在本地队列，网络恢复后由这个线程自动补传。
    start_outbox_worker()
    # SC-13-1 / B1：遥测启动接线（2026-12-02）：启动时补传一次 + 5 分钟定时补报 +
    # 联网恢复即补报。任一步失败都不阻断启动（sink 内部已吞异常，这里再兜底，
    # 与下方 auto_updater 的 try/except pass 同款写法）。
    try:
        from services import telemetry_sink

        telemetry_sink.startup_attach()
        telemetry_sink.start_periodic_flush()
        telemetry_sink.start_connectivity_watch()
    except Exception:
        pass
    # 后台自动更新（2026-11-19）：静默查清单 + 后台下载预热，写好 pending 后**下次启动生效**；
    # 失败只写状态文件不弹窗。STUDYCHECK_AUTO_UPDATE=0 可整体关掉（测试/排障用）。
    try:
        from services import auto_updater

        auto_updater.start_background_worker()
    except Exception:
        pass
    browser_profile = path_context.USER_RUNTIME_DIR / "web_client_profile"
    browser_profile.mkdir(parents=True, exist_ok=True)
    playback = PlaybackController(
        sessions_path=path_context.DATA_DIR / "playback_sessions.json",
        log_callback=lambda _message: None,
        run_on_ui=lambda callback, *args: callback(*args),
        refresh_learning_list=lambda: None,
        student_context_provider=actions.current_student_context,
    )
    server.playback = playback  # type: ignore[attr-defined]
    # 服务已监听、窗口即将创建 —— 到这里才算「这一版能起来」，
    # 清掉热更新的启动标记，否则下次启动会被当成失败并回滚。
    _mark_hot_update_ready()
    try:
        import webview

        webview.create_window(
            "StudyCheck 学习实验平台",
            url,
            width=1440,
            height=900,
            min_size=(980, 680),
            maximized=True,
            background_color="#fff7fa",
        )
        try:
            # 壁纸/主题/强调色都存在 localStorage 里。pywebview 的 private_mode 默认是
            # True —— 隐私模式下 WebView2 不保留 cookie 和 localStorage，学生换了壁纸
            # 下次打开就没了。这里显式关掉隐私模式，并用固定的 storage_path（user-data
            # 目录）承载 localStorage，让偏好真正持久化。
            webview.start(private_mode=False, storage_path=str(browser_profile))
        finally:
            playback.shutdown_server()
            server.shutdown()
            server.server_close()
        return
    except ImportError:
        pass
    process = subprocess.Popen(
        [
            str(edge),
            f"--app={url}",
            "--start-maximized",
            "--no-first-run",
            f"--user-data-dir={browser_profile}",
        ]
    )
    server.browser_process = process  # type: ignore[attr-defined]
    try:
        process.wait()
    finally:
        playback.shutdown_server()
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
