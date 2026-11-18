"""Cloud-authorized renewal of an expired per-video answer window."""

from __future__ import annotations

import json
import os
import time
import uuid
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from services import playback_service
from services.http_compat import urlopen as compat_urlopen
from services import cloud_identity
from storage import path_context
from workflows import runtime_context


POLL_SECONDS = 15
# 与服务端 resubmit_store.CLIENT_API_PICKUP 对齐：批准后等学生领取才计时。
CLIENT_API_VERSION = 2


class ResubmitError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _path() -> Path:
    return path_context.DATA_DIR / "answer_window_grants.json"


def _identity(context: dict[str, Any]) -> str:
    return playback_service.cloud_identity_key(
        str(context.get("student_name") or context.get("student_id") or ""),
        str(context.get("school_name") or ""),
        str(context.get("recovery_code") or ""),
    )


def current_context() -> dict[str, Any]:
    try:
        state = json.loads(path_context.UI_STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    if not isinstance(state, dict):
        state = {}
    return {
        "student_name": state.get("student_name") or "",
        "school_name": state.get("school_name") or "",
        "recovery_code": state.get("cloud_recovery_code") or "",
    }


def remember_recovery_code(code: str) -> None:
    """把云端新发的恢复码落到本地状态（实现见 services.cloud_identity）。"""
    cloud_identity.remember_recovery_code(code)


def _load(context: dict[str, Any]) -> dict[str, Any]:
    key = _identity(context)
    if not key:
        return {"identity_key": "", "requests": [], "grants": []}
    try:
        payload = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        payload = {}
    if not isinstance(payload, dict) or payload.get("identity_key") != key:
        return {"identity_key": key, "requests": [], "grants": []}
    return {
        "identity_key": key,
        "requests": payload.get("requests") if isinstance(payload.get("requests"), list) else [],
        "grants": payload.get("grants") if isinstance(payload.get("grants"), list) else [],
    }


def _save(payload: dict[str, Any]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{os.getpid()}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    for attempt in range(6):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            # Windows 上另一个线程偶尔仍持有目标文件；短暂重试比直接失败更安全。
            if attempt == 5:
                raise
            time.sleep(0.02 * (attempt + 1))


def _target(record: dict[str, Any]) -> tuple[str, str, str]:
    return (
        playback_service.markdown_sha256(str(record.get("markdown_path") or "")),
        str(record.get("video_id") or ""),
        str(record.get("day_key") or ""),
    )


def _matching(entries: list[Any], record: dict[str, Any]) -> list[dict[str, Any]]:
    md_sha, video_id, day_key = _target(record)
    return [item for item in entries if isinstance(item, dict)
            and item.get("markdown_sha256") == md_sha
            and str(item.get("video_id") or "") == video_id
            and str(item.get("day_key") or "") == day_key]


def latest_request(record: dict[str, Any], context: dict[str, Any]) -> dict[str, Any] | None:
    matches = _matching(_load(context)["requests"], record)
    return max(matches, key=lambda item: str(item.get("requested_at") or "")) if matches else None


def latest_grant(record: dict[str, Any], context: dict[str, Any]) -> dict[str, Any] | None:
    matches = _matching(_load(context)["grants"], record)
    return max(matches, key=lambda item: float(item.get("started_at") or 0)) if matches else None


def active_grant(record: dict[str, Any], context: dict[str, Any], now: float | None = None) -> dict[str, Any] | None:
    grant = latest_grant(record, context)
    if not grant:
        return None
    try:
        started = float(grant["started_at"])
        expires = float(grant["expires_at"])
        duration = int(grant["duration_seconds"])
    except (KeyError, TypeError, ValueError):
        return None
    current = time.time() if now is None else float(now)
    if not 300 <= duration <= 10800 or not started <= current < expires or abs((expires - started) - duration) > 2:
        return None
    return grant


def _request_cloud(payload: dict[str, Any], *, self_heal_attempted: bool = False) -> dict[str, Any]:
    config = runtime_context.load_config()
    if not config.backend_base_url.strip():
        raise ResubmitError("CLOUD_NOT_CONFIGURED", "尚未配置学习平台云端地址。")
    token = config.backend_api_token.strip()
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers.update({"Authorization": f"Bearer {token}", "X-Homework-Token": token})
    request = urllib.request.Request(
        config.backend_base_url.rstrip("/") + "/api/resubmit-request",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers, method="POST",
    )
    try:
        with compat_urlopen(request, timeout=15) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            error = json.loads(exc.read().decode("utf-8"))
        except (ValueError, OSError):
            error = {}
        if exc.code in (404, 501):
            raise ResubmitError("CLOUD_UNSUPPORTED", "老师后台尚未开通补交审批，请联系老师。") from exc
        if exc.code in (401, 403):
            # 云端说「没有这个人的档案」→ 清掉本地恢复码按首次建档重试一次，
            # 否则学生会卡在「回首页重同步也是同一个被拒的码」的死循环里。
            if (
                not self_heal_attempted
                and cloud_identity.is_identity_not_found(cloud_identity.error_code_of(error))
            ):
                # 只自愈一次，避免云端持续回同一错误码时无限递归。
                cloud_identity.forget_recovery_code()
                return _request_cloud(
                    cloud_identity.without_recovery_code(payload), self_heal_attempted=True
                )
            raise ResubmitError(
                "CLOUD_AUTH_REQUIRED",
                cloud_identity.guidance_for(cloud_identity.error_code_of(error)),
            ) from exc
        raise ResubmitError(str(error.get("error_code") or "CLOUD_ERROR"),
                            str(error.get("message") or f"云端申请失败（HTTP {exc.code}）。")) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ResubmitError("CLOUD_OFFLINE", "暂时无法连接云端；未获得教师批准，本地不会放行。") from exc
    if not isinstance(result, dict) or not result.get("ok"):
        raise ResubmitError("CLOUD_RESPONSE_INVALID", "云端补交申请返回格式无效。")
    # 首次建档时云端会把恢复码随响应带回，立刻存好，否则下一次请求就被 403 挡住。
    if result.get("recovery_code"):
        remember_recovery_code(str(result.get("recovery_code")))
    return result


def _base_payload(record: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    md_sha, video_id, day_key = _target(record)
    name = str(context.get("student_name") or context.get("student_id") or "").strip()
    school = str(context.get("school_name") or "").strip()
    code = str(context.get("recovery_code") or "").strip()
    if not all((md_sha, video_id, name, school, code)):
        raise ResubmitError("IDENTITY_REQUIRED", "请先在首页完成学校、姓名和云端身份同步。")
    return {
        "student_name": name,
        "school_name": school,
        "recovery_code": code,
        "markdown_sha256": md_sha,
        "video_id": video_id,
        "day_key": day_key,
        # 声明 v2：服务端据此把批准改成「待领取」，等学生点「开始补时」再计时。
        "client_api_version": CLIENT_API_VERSION,
    }


def _remember(record: dict[str, Any], context: dict[str, Any], remote: dict[str, Any]) -> dict[str, Any]:
    request = remote.get("request")
    if not isinstance(request, dict):
        return {"ok": True, "request": None}
    md_sha, video_id, day_key = _target(record)
    normalized = {**request, "markdown_sha256": md_sha, "video_id": video_id, "day_key": day_key}
    state = _load(context)
    state["requests"] = [item for item in state["requests"] if not (isinstance(item, dict) and item.get("request_id") == normalized.get("request_id"))]
    state["requests"].append(normalized)
    state["requests"] = state["requests"][-100:]
    if normalized.get("needs_activation"):
        # v2「待领取」：云端已批准但计时还没开始，这里不写 grant，
        # 否则本地会凭一个 0 起点的记录误判成已放行或永久冻结。
        state["grants"] = [item for item in state["grants"]
                           if not (isinstance(item, dict) and item.get("request_id") == normalized.get("request_id"))]
        _save(state)
        return {"ok": True, "request": normalized}
    # Expired approvals are history, not an active grant.  Their zero timestamps
    # (pending pickup that was never claimed) must not be parsed as a new window.
    if normalized.get("status") == "approved" and normalized.get("grant_state") == "expired":
        _save(state)
        return {"ok": True, "request": normalized}
    if normalized.get("status") == "approved":
        try:
            started = float(normalized["grant_started_at"])
            expires = float(normalized["grant_expires_at"])
            duration = int(normalized["window_seconds"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ResubmitError("INVALID_GRANT", "云端放行时间无效，暂不解锁。") from exc
        if not 300 <= duration <= 10800 or abs((expires - started) - duration) > 2:
            raise ResubmitError("INVALID_GRANT", "云端放行时间无效，暂不解锁。")
        grant = {
            "grant_id": normalized["request_id"],
            "request_id": normalized["request_id"],
            "markdown_sha256": md_sha,
            "video_id": video_id,
            "day_key": day_key,
            "window_index": int(normalized.get("window_index") or 0),
            "started_at": started,
            "duration_seconds": duration,
            "expires_at": expires,
            "source": "teacher_approved_resubmit",
        }
        state["grants"] = [item for item in state["grants"] if not (isinstance(item, dict) and item.get("request_id") == grant["request_id"])]
        state["grants"].append(grant)
        state["grants"] = state["grants"][-100:]
    _save(state)
    return {"ok": True, "request": normalized}


def open_request(record: dict[str, Any], context: dict[str, Any], reason: str = "",
                 *, requested_minutes: Any = None) -> dict[str, Any]:
    from workflows import cloud_profile
    from learning import progress_store

    base = _base_payload(record, context)
    current = latest_request(record, context)
    if current and current.get("status") == "pending":
        # Fetch the authoritative status first; do not create duplicate requests.
        return sync_status(record, context, force=True)
    if requested_minutes in (None, ""):
        requested_seconds = None
    else:
        try:
            requested_seconds = int(requested_minutes) * 60
        except (TypeError, ValueError) as exc:
            raise ResubmitError("INVALID_WINDOW", "申请时长请输入 5 到 180 分钟的整数。") from exc
        if not 300 <= requested_seconds <= 10800:
            raise ResubmitError("INVALID_WINDOW", "申请时长须在 5 到 180 分钟之间。")
    try:
        cloud_profile.push_answer_windows(base["student_name"], base["school_name"], base["recovery_code"])
    except Exception as exc:
        raise ResubmitError("CLOUD_SYNC_FAILED", f"原作答窗口未能同步云端：{exc}") from exc
    homework = progress_store.load_video_homework(
        Path(str(record.get("markdown_path") or "")), base["video_id"]
    )
    answers = homework.get("answers") if isinstance(homework.get("answers"), dict) else {
        key: value for key, value in homework.items()
        if key not in {"attachments", "updated_at"} and isinstance(value, str)
    }
    attachments = homework.get("attachments") if isinstance(homework.get("attachments"), dict) else {}
    attachment_manifest = {
        str(key): [
            {"name": str(item.get("file_name") or item.get("original_name") or "")[:160],
             "sha256": str(item.get("sha256") or "")[:64],
             "size": int(item.get("size") or 0)}
            for item in values if isinstance(item, dict)
        ]
        for key, values in attachments.items() if isinstance(values, list)
    }
    remote = _request_cloud({
        **base, "action": "create", "assignment_key": str(record.get("assignment_key") or ""),
        "reason": str(reason or "")[:500], "client_request_id": "cr_" + uuid.uuid4().hex,
        "requested_window_seconds": requested_seconds,
        "answer_snapshot": {"answers": answers, "attachments": attachment_manifest,
                            "saved_at": str(homework.get("updated_at") or "")},
    })
    return _remember(record, context, remote)


_last_poll: dict[tuple[str, str, str], float] = {}


def sync_status(record: dict[str, Any], context: dict[str, Any], *, force: bool = False) -> dict[str, Any]:
    base = _base_payload(record, context)
    key = (_identity(context), base["markdown_sha256"], base["video_id"])
    current = time.time()
    if not force and current - _last_poll.get(key, 0) < POLL_SECONDS:
        return {"ok": True, "request": latest_request(record, context), "cached": True}
    _last_poll[key] = current
    remote = _request_cloud({**base, "action": "status"})
    return _remember(record, context, remote)


def pending_grant(record: dict[str, Any], context: dict[str, Any]) -> dict[str, Any] | None:
    """已批准但学生还没领取的补时（v2 待领取状态）。"""
    request = latest_request(record, context)
    if not request or request.get("status") != "approved":
        return None
    if request.get("grant_state") and request.get("grant_state") != "pending_pickup":
        return None
    return request if request.get("needs_activation") else None


def activate(record: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """学生点「开始补时」：让服务端此刻起算窗口，然后写本地放行记录。"""
    base = _base_payload(record, context)
    request = latest_request(record, context) or {}
    request_id = str(request.get("request_id") or "")
    if not request_id:
        # 本地没有缓存时先同步一次，避免带着空 id 打服务端。
        sync_status(record, context, force=True)
        request = latest_request(record, context) or {}
        request_id = str(request.get("request_id") or "")
    remote = _request_cloud({**base, "action": "activate", "request_id": request_id})
    return _remember(record, context, remote)
