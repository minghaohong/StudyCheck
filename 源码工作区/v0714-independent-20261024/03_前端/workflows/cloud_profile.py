from __future__ import annotations

import json
import math
import time
import urllib.error
import urllib.request
from typing import Any

from services.http_compat import urlopen as compat_urlopen

from learning import progress_io, progress_store
from services import cloud_identity, playback_service
from workflows import cloud_status, runtime_context


CLOUD_COURSE_FIELDS = (
    "markdown_path",
    "title",
    "updated_at",
    "content_key",
    "last_progress_marker",
    "archived_at",
    "adoption_reason", "baseline_total_count", "baseline_completed_count",
)
CLOUD_ITEM_FIELDS = (
    "id", "video_number", "index", "title", "day_key", "day_label", "url",
    "active", "no_video",
    "completed", "completed_at", "completion_state_updated_at",
    "homework_status", "homework_updated_at", "homework_state_updated_at",
    "homework_attachment_count",
    "self_check_status", "self_check_updated_at", "self_check_submission_id",
    "self_check_content_sha256",
    "watch_sessions",
)
CLOUD_WATCH_SUMMARY_FIELDS = (
    "duration_seconds",
    "effective_watch_seconds",
    "effective_watch_ratio",
    "max_position_seconds",
    "max_position_ratio",
    "last_position_seconds",
    "session_count",
    "last_event_at",
    "supervision_mode",
    "low_supervision_seconds",
    "low_supervision_required_seconds",
    "low_supervision_eligible",
)


def build_cloud_snapshot(progress: Any) -> dict[str, Any]:
    """上传云端前裁剪：云端只要「进度与状态」，不要本机路径、笔记与整份课程配置。

    真实 0.9.11.2 档案（106 门课、2200+ 卡片）是 18 MB，其中：
    - item.note 6.3 MB —— 学生笔记，云端用不到，也不该传；
    - course.task_config 2.7 MB —— 本地解析缓存，本机从文件重新读；
    - item.task_dir / item.files 1.9 + 0.8 MB —— 绝对路径，换机后无效，
      回写本地还会覆盖掉新机器上的正确路径。

    裁剪后约 1 MB。观看汇总保留关键比率（教师端要用），删掉可再算的冗余字段。
    """
    progress = progress if isinstance(progress, dict) else {}
    courses_out: dict[str, Any] = {}
    for course_key, course in (progress.get("courses") or {}).items():
        if not isinstance(course, dict):
            continue
        slim_course = {key: course[key] for key in CLOUD_COURSE_FIELDS if key in course}
        items_out: dict[str, Any] = {}
        for item_key, item in (course.get("items") or {}).items():
            if not isinstance(item, dict):
                continue
            slim_item = {key: item[key] for key in CLOUD_ITEM_FIELDS if key in item}
            summary = item.get("watch_summary")
            if isinstance(summary, dict):
                slim_item["watch_summary"] = {
                    key: summary[key] for key in CLOUD_WATCH_SUMMARY_FIELDS if key in summary
                }
            items_out[str(item_key)] = slim_item
        slim_course["items"] = items_out
        courses_out[str(course_key)] = slim_course
    snapshot: dict[str, Any] = {"courses": courses_out}
    for key, value in progress.items():
        if key == "courses":
            continue
        snapshot[key] = value
    return snapshot


def _valid_windows(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    result: dict[tuple[str, str], dict[str, Any]] = {}
    for item in value:
        if not isinstance(item, dict):
            continue
        md_sha = str(item.get("markdown_sha256") or "").strip().lower()
        video_id = str(item.get("video_id") or "").strip()
        try:
            started = float(item.get("started_at") or 0)
            expires = float(item.get("expires_at") or 0)
        except (TypeError, ValueError):
            continue
        if len(md_sha) != 64 or any(char not in "0123456789abcdef" for char in md_sha) or not video_id:
            continue
        if not math.isfinite(started) or not math.isfinite(expires) or started <= 0 or expires <= started:
            continue
        key = (md_sha, video_id)
        normalized = {"markdown_sha256": md_sha, "video_id": video_id, "started_at": started, "expires_at": expires}
        if key not in result or started < result[key]["started_at"]:
            result[key] = normalized
    return list(result.values())


def _local_answer_windows(student_name: str, school_name: str) -> list[dict[str, Any]]:
    # 旧记录只有 student_id（姓名），没有学校。仅当前 UI 身份与本次云账号
    # 完全一致时才读取；首次切换账号时宁可不上传旧窗口，也不能串到他人档案。
    try:
        ui_state = json.loads(runtime_context.UI_STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(ui_state, dict) or str(ui_state.get("student_name") or "").strip() != student_name.strip() or str(ui_state.get("school_name") or "").strip() != school_name.strip():
        return []
    sessions_path = runtime_context.DATA_DIR / "playback_sessions.json"
    try:
        payload = json.loads(sessions_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    sessions = payload.get("sessions") if isinstance(payload, dict) else None
    if not isinstance(sessions, dict):
        return []
    windows = []
    for record in sessions.values():
        if not isinstance(record, dict):
            continue
        if str(record.get("student_id") or "").strip() != student_name.strip():
            continue
        md_sha = playback_service.markdown_sha256(str(record.get("markdown_path") or ""))
        if md_sha:
            windows.append({"markdown_sha256": md_sha, "video_id": record.get("video_id"),
                            "started_at": record.get("learning_session_started_at"),
                            "expires_at": record.get("learning_session_expires_at")})
    return _valid_windows(windows)


def _cached_answer_windows(student_name: str, school_name: str, recovery_code: str) -> list[dict[str, Any]]:
    try:
        payload = json.loads(playback_service.cloud_answer_windows_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    identity = playback_service.cloud_identity_key(student_name, school_name, recovery_code)
    if not identity or not isinstance(payload, dict) or payload.get("identity_key") != identity:
        return []
    return _valid_windows(payload.get("answer_windows"))


def _cache_answer_windows(student_name: str, school_name: str, recovery_code: str, *sources: Any) -> list[dict[str, Any]]:
    identity = playback_service.cloud_identity_key(student_name, school_name, recovery_code)
    if not identity:
        return []
    windows = _valid_windows([item for source in sources for item in (source if isinstance(source, list) else [])])
    path = playback_service.cloud_answer_windows_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"identity_key": identity, "answer_windows": windows}, ensure_ascii=False), encoding="utf-8")
    return windows


class CloudProfileError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


# 云端档案可能异常大（2026-11-20 现场：某账号快照 20MB，链路 ~22KB/s）。
# 一次性 response.read() 配上 15s socket 超时，读到一半就超时、被误报成「无法连接」。
# 改为分块读：每块仍走 socket 超时（卡住能发现），但整个响应给一个总预算；
# 单块大小固定，内存中累积总量可控。
READ_CHUNK_BYTES = 64 * 1024
READ_TOTAL_TIMEOUT_SECONDS = 180.0


class CloudProfileReadTimeout(TimeoutError):
    """档案读取超过总预算：不是断网，别再说「暂时无法连接云端」。"""

    def __init__(self, bytes_read: int, elapsed: float) -> None:
        super().__init__(
            f"云端档案较大，已读取 {bytes_read // 1024} KB 仍未完成，"
            f"为避免卡住已停止（用时 {elapsed:.0f} 秒）。本地数据已保留，"
            "可稍后重试；若一直如此请联系管理员整理云端档案。"
        )
        self.bytes_read = bytes_read
        self.elapsed = elapsed


def _read_response_bounded(response: Any) -> bytes:
    """分块读取响应，单块走 socket 超时，整体受总预算约束。

    每块 ``read(READ_CHUNK_BYTES)`` 之间会检查累计耗时；这样即使服务端极慢
    （每块都在 socket 超时内返回一点点），也不会无限读下去把任务挂死。
    """
    started = time.monotonic()
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = response.read(READ_CHUNK_BYTES)
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
        elapsed = time.monotonic() - started
        if elapsed >= READ_TOTAL_TIMEOUT_SECONDS:
            raise CloudProfileReadTimeout(total, elapsed)
    return b"".join(chunks)


def _request(payload: dict[str, Any]) -> dict[str, Any]:
    config = runtime_context.load_config()
    if not config.backend_base_url.strip():
        raise ValueError("未配置云端地址。")
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    token = config.backend_api_token.strip()
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers.update({"Authorization": f"Bearer {token}", "X-Homework-Token": token})
    url = config.backend_base_url.rstrip("/") + "/api/student-profile"
    result: Any = None
    for attempt in range(2):
        request = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            with compat_urlopen(request, timeout=15) as response:
                result = json.loads(_read_response_bounded(response).decode("utf-8", errors="replace"))
            break
        except CloudProfileReadTimeout:
            # 档案太大读不完，不是断网也不是写盘失败。重试只会再等一遍，直接抛，
            # 让 _job_failure 把「已读多少、请整理档案」原样显示给学生。
            raise
        except urllib.error.HTTPError as exc:
            try:
                error = json.loads(exc.read().decode("utf-8", errors="replace"))
            except Exception:
                error = {}
            if attempt == 0 and (exc.code == 408 or exc.code == 429 or 500 <= exc.code < 600):
                time.sleep(0.25)
                continue
            raise CloudProfileError(
                str(error.get("error_code") or "PROFILE_HTTP_ERROR"),
                str(error.get("message") or f"云端档案请求失败（{exc.code}）。"),
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if attempt == 0:
                time.sleep(0.25)
                continue
            raise ConnectionError("暂时无法连接学习平台云端，本地学习仍可继续，联网后请重试同步。") from exc
        except json.JSONDecodeError as exc:
            # 响应已经到达客户端，是内容不对（代理拦截页/网关劫持），
            # 不能再报「无法连接」，否则学生会误以为断网。
            if attempt == 0:
                time.sleep(0.25)
                continue
            raise ConnectionError("云端返回了无法识别的内容（可能被网络代理拦截），本地学习仍可继续，联网后请重试同步。") from exc
    if not isinstance(result, dict):
        raise ValueError("云端档案返回格式错误。")
    if not result.get("ok"):
        # 业务错误必须保留 error_code（如 RECOVERY_CODE_REQUIRED），
        # 否则会被误报成通用失败甚至「无法连接」。
        code = str(result.get("error_code") or "").strip()
        message = str(result.get("message") or "云端档案请求被拒绝。")
        if code:
            raise CloudProfileError(code, message)
        raise ValueError(message)
    return result


def bind_and_sync(student_name: str, school_name: str, recovery_code: str = "") -> dict[str, Any]:
    student_name = student_name.strip()
    school_name = school_name.strip()
    if not student_name or not school_name:
        raise ValueError("姓名和学校都必须填写。")
    bind_payload = {
        "action": "bind",
        "student_name": student_name,
        "school_name": school_name,
        "recovery_code": recovery_code.strip(),
    }
    try:
        bound = _request(bind_payload)
    except CloudProfileError as exc:
        # 云端说「没有这个姓名+学校的档案」→ 清掉恢复码按首次建档重试一次。
        # 不自愈的话，学生带着上一版恢复码来同步会永远被拒，而界面只提示
        # 「回首页重新同步」——首页带的还是同一个被拒的码，形成死循环。
        if cloud_identity.is_identity_not_found(exc.code):
            cloud_identity.forget_recovery_code()
            bound = _request({
                "action": "bind",
                "student_name": student_name,
                "school_name": school_name,
            })
        elif (
            exc.code == cloud_identity.RECOVERY_CODE_INVALID
            and recovery_code.strip().upper() != cloud_identity.TRIAL_RECOVERY_CODE
        ):
            # 试运营后台已按教师要求把全体恢复码统一重置为 12345678。
            # 已安装客户端仍保存旧码时，不能让学生误以为云端进度被清空；
            # 首页同步在收到明确的“码错误”后仅用统一码重试一次。
            bound = _request({
                "action": "bind",
                "student_name": student_name,
                "school_name": school_name,
                "recovery_code": cloud_identity.TRIAL_RECOVERY_CODE,
            })
        else:
            raise
    code = str(bound.get("recovery_code") or recovery_code).strip().upper()
    remote_snapshot = bound.get("snapshot") if isinstance(bound.get("snapshot"), dict) else {}
    remote_avatar = str(remote_snapshot.get("avatar_data_url") or "")
    if remote_avatar.startswith("data:image/jpeg;base64,"):
        try:
            ui_state = json.loads(runtime_context.UI_STATE_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            ui_state = {}
        if isinstance(ui_state, dict):
            ui_state["avatar_data_url"] = remote_avatar
            runtime_context.UI_STATE_PATH.write_text(json.dumps(ui_state, ensure_ascii=False), encoding="utf-8")
    # 切换账号时绝不能混入上一位学生的云端缓存。
    windows = _cache_answer_windows(student_name, school_name, code,
                                    remote_snapshot.get("answer_windows"), _local_answer_windows(student_name, school_name))
    remote_progress = remote_snapshot.get("progress") if isinstance(remote_snapshot.get("progress"), dict) else {"courses": {}}
    # save_progress performs a timestamp-aware, non-destructive merge with the
    # current device before replacing the file.
    progress_io.save_progress(
        progress_store.LEARNING_PROGRESS_PATH, remote_progress,
        prefer_existing_course_on_content_conflict=True,
    )
    merged_progress = progress_io.load_progress(progress_store.LEARNING_PROGRESS_PATH)
    # 上传前裁剪：云端只需进度与状态，18 MB 的真实档案能压到约 1 MB。
    snapshot_payload: dict[str, Any] = {"progress": build_cloud_snapshot(merged_progress), "answer_windows": windows}
    if remote_avatar.startswith("data:image/jpeg;base64,"):
        # 只有真的拿到头像才回传。以前无条件带 avatar_data_url（可能是空串），
        # 新设备一同步就把云端已有的头像清掉了。
        snapshot_payload["avatar_data_url"] = remote_avatar
    synced = _request({
        "action": "sync",
        "student_name": student_name,
        "school_name": school_name,
        "recovery_code": code,
        "snapshot": snapshot_payload,
    })
    # History is supplementary. A temporary status-query failure must not
    # invalidate an otherwise successful identity bind and progress sync.
    history = cloud_status.list_remote_status_items(student_name, school_name)
    return {
        "created": bool(bound.get("created")),
        "recovery_code": code,
        "restored_course_count": len(merged_progress.get("courses") or {}),
        "history_count": len(history),
        "updated_at": str(synced.get("updated_at") or ""),
    }


def push_current(student_name: str, school_name: str, recovery_code: str) -> dict[str, Any]:
    if not recovery_code.strip():
        return {"ok": False, "skipped": True, "message": "未绑定云端恢复码。"}
    progress = progress_io.load_progress(progress_store.LEARNING_PROGRESS_PATH)
    windows = _cache_answer_windows(student_name, school_name, recovery_code,
                                    _cached_answer_windows(student_name, school_name, recovery_code),
                                    _local_answer_windows(student_name, school_name))
    return _request({
        "action": "sync",
        "student_name": student_name.strip(),
        "school_name": school_name.strip(),
        "recovery_code": recovery_code.strip(),
        "snapshot": {"progress": build_cloud_snapshot(progress), "answer_windows": windows},
    })


def upload_avatar(student_name: str, school_name: str, recovery_code: str, data_url: str) -> dict[str, Any]:
    if not recovery_code.strip():
        raise CloudProfileError("RECOVERY_CODE_REQUIRED", "请先完成云端身份同步。")
    return _request({
        "action": "avatar",
        "student_name": student_name.strip(),
        "school_name": school_name.strip(),
        "recovery_code": recovery_code.strip(),
        "avatar_data_url": data_url,
    })


def push_answer_windows(student_name: str, school_name: str, recovery_code: str) -> dict[str, Any]:
    """Send the small timer ledger before a teacher approval request."""
    if not recovery_code.strip():
        raise CloudProfileError("RECOVERY_CODE_REQUIRED", "请先完成云端身份同步。")
    windows = _cache_answer_windows(student_name, school_name, recovery_code,
                                    _cached_answer_windows(student_name, school_name, recovery_code),
                                    _local_answer_windows(student_name, school_name))
    return _request({
        "action": "sync-windows",
        "student_name": student_name.strip(),
        "school_name": school_name.strip(),
        "recovery_code": recovery_code.strip(),
        "answer_windows": windows,
    })
