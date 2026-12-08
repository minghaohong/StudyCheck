from __future__ import annotations

"""v0.6.0 学生流程云端调用（诊断 / 追踪 / 补做）。

统一走 /api/v1/* 契约：返回 {ok, data, error, request_id, server_time, api_version}。
所有失败都收敛成 {ok: False, error: {code, message}}，前端只处理一种结构。
"""

import json
import urllib.parse
import urllib.request
from typing import Any

from workflows import runtime_context
from workflows.cloud_status import _auth_headers
from services.http_compat import urlopen as compat_urlopen


def _friendly_http_error(exc: Exception) -> dict[str, Any]:
    """把 urllib 异常翻译成给学生看的中文，不把原文（如
    ``HTTP Error 404: Not Found``）直接贴到界面上。

    状态码留在 code 里供诊断（NOT_FOUND / UNAUTHORIZED / SERVER_ERROR），
    界面只显示 message。
    """
    import urllib.error

    if isinstance(exc, urllib.error.HTTPError):
        status = int(exc.code or 0)
        if status == 404:
            return {"code": "NOT_FOUND", "message": "这个功能在当前云端还没开通，本地功能不受影响，稍后再试。"}
        if status in (401, 403):
            return {"code": "UNAUTHORIZED", "message": "云端身份验证失败，请重新确认身份或联系老师。"}
        if status >= 500:
            return {"code": "SERVER_ERROR", "message": "云端服务暂时出了点问题，请稍后再试。"}
        return {"code": "HTTP_ERROR", "message": "云端返回了一个错误，请稍后再试。"}
    return {"code": "SERVER_TEMPORARILY_UNAVAILABLE", "message": "连不上云端，请检查网络后重试。"}


def _get_json(path: str, params: dict[str, str]) -> dict[str, Any]:
    config = runtime_context.load_config()
    if not config.backend_base_url.strip():
        return {"ok": False, "error": {"code": "CLOUD_DISABLED", "message": "还没有配置云端地址，暂时只能查看本地数据。"}}
    url = config.backend_base_url.rstrip("/") + path
    query = {key: value for key, value in params.items() if str(value or "").strip()}
    if query:
        url += "?" + urllib.parse.urlencode(query)
    request = urllib.request.Request(url, headers=_auth_headers(config.backend_api_token), method="GET")
    try:
        with compat_urlopen(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8", errors="replace"))
    except Exception as exc:  # 网络不可达 / 超时 / 非 JSON
        return {"ok": False, "error": _friendly_http_error(exc)}
    if not isinstance(payload, dict):
        return {"ok": False, "error": {"code": "INVALID_RESPONSE", "message": "云端返回的内容格式不正确。"}}
    return payload


def _student_params(student_id: str, school_name: str, student_name: str, assignment_key: str, day_key: str) -> dict[str, str]:
    return {
        "student_id": student_id,
        "school_name": school_name,
        "student_name": student_name,
        "assignment_key": assignment_key,
        "learning_day": day_key,
    }


def fetch_diagnosis(*, student_id: str, school_name: str, student_name: str, assignment_key: str, day_key: str = "") -> dict[str, Any]:
    if not assignment_key:
        return {"ok": False, "error": {"code": "ASSIGNMENT_NOT_SELECTED", "message": "请先选择一个任务，再查看能否提交。"}}
    return _get_json("/api/v1/diagnosis", _student_params(student_id, school_name, student_name, assignment_key, day_key))


def fetch_tracking(*, student_id: str, school_name: str, student_name: str, assignment_key: str, day_key: str = "") -> dict[str, Any]:
    if not assignment_key:
        return {"ok": False, "error": {"code": "ASSIGNMENT_NOT_SELECTED", "message": "请先选择一个任务，再查看提交追踪。"}}
    return _get_json("/api/v1/tracking", _student_params(student_id, school_name, student_name, assignment_key, day_key))


def fetch_redo_tasks(*, student_id: str, school_name: str, student_name: str) -> dict[str, Any]:
    return _get_json("/api/v1/redo-tasks", {
        "student_id": student_id, "school_name": school_name, "student_name": student_name,
    })


def fetch_grade(*, student_id: str, school_name: str, student_name: str, assignment_key: str, day_key: str = "") -> dict[str, Any]:
    """评分完整回流：AI 分、教师分、权重、最终分、教师姓名、评语、更新时间。"""
    if not assignment_key:
        return {"ok": False, "error": {"code": "ASSIGNMENT_NOT_SELECTED", "message": "请先选择一个任务，再查看成绩。"}}
    return _get_json("/api/v1/grade", _student_params(student_id, school_name, student_name, assignment_key, day_key))


# ==== v0.7.0 换机恢复 begin ====
def _post_json(path: str, body: dict[str, Any]) -> dict[str, Any]:
    """统一的 POST 调用；失败同样收敛成 {ok: False, error: {code, message}}。"""
    from workflows import runtime_context
    from workflows.cloud_status import _auth_headers

    config = runtime_context.load_config()
    if not config.backend_base_url.strip():
        return {"ok": False, "error": {"code": "CLOUD_DISABLED", "message": "还没有配置云端地址，暂时无法恢复档案。"}}
    url = config.backend_base_url.rstrip("/") + path
    request = urllib.request.Request(
        url,
        data=json.dumps(body or {}).encode("utf-8"),
        headers={**_auth_headers(config.backend_api_token), "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with compat_urlopen(request, timeout=15) as response:
            payload = json.loads(response.read().decode("utf-8", errors="replace"))
    except Exception as exc:  # 网络不可达 / 超时 / 非 JSON
        return {"ok": False, "error": _friendly_http_error(exc)}
    if not isinstance(payload, dict):
        return {"ok": False, "error": {"code": "INVALID_RESPONSE", "message": "云端返回的内容格式不正确。"}}
    return payload


def fetch_profile_export(*, student_id: str, school_name: str, student_name: str) -> dict[str, Any]:
    """把服务端存档的学习档案拉下来，供换机或备份使用。"""
    if not (student_id or (school_name and student_name)):
        return {"ok": False, "error": {"code": "IDENTITY_NOT_FOUND", "message": "还没有建立学习身份，请先填写学校与姓名。"}}
    payload = _get_json(
        "/api/v1/profile/export",
        {"student_id": student_id, "school_name": school_name, "student_name": student_name},
    )
    if payload.get("ok") and isinstance(payload.get("data"), dict):
        return {"ok": True, "data": payload["data"].get("profile") or {}}
    return payload


def post_profile_restore(*, bundle: dict[str, Any], device_state: dict[str, Any]) -> dict[str, Any]:
    """把旧机器的档案 + 新机器当前状态交给服务端，算一份恢复清单。"""
    if not isinstance(bundle, dict) or not bundle:
        return {"ok": False, "error": {"code": "INVALID_PAYLOAD", "message": "档案文件内容不对，请重新选择。"}}
    payload = _post_json("/api/v1/profile/restore", {"bundle": bundle, "device_state": device_state or {}})
    if payload.get("ok") and isinstance(payload.get("data"), dict):
        return {"ok": True, "data": payload["data"].get("restore") or {}}
    return payload
# ==== v0.7.0 换机恢复 end ====


# ==== v0.7.1 学生端复盘中心 begin ====
def _review_params(student_id: str, school_name: str, student_name: str) -> dict[str, str]:
    """四张复盘表共用的身份参数。

    服务端接受 student_id 或「学校 + 姓名」两种身份，这里两个都给，
    让服务端自己选能命中索引的那个；本地没有 student_id 时也能靠姓名查到。
    """
    return {
        "student_id": str(student_id or "").strip(),
        "school_name": str(school_name or "").strip(),
        "student_name": str(student_name or "").strip(),
    }


def _review_path(kind: str, *, student_id: str, school_name: str, student_name: str, extra: dict[str, str] | None = None) -> dict[str, Any]:
    params = _review_params(student_id, school_name, student_name)
    params.update(extra or {})
    return _get_json(f"/api/v1/{kind}", params)


def fetch_wrong_book(*, student_id: str, school_name: str, student_name: str, limit: str = "") -> dict[str, Any]:
    """错题本：学生在历次提交里被指出的每一个问题。"""
    return _review_path("wrong-book", student_id=student_id, school_name=school_name,
                        student_name=student_name, extra={"limit": str(limit or "")})


def fetch_weak_points(*, student_id: str, school_name: str, student_name: str) -> dict[str, Any]:
    """薄弱点回顾：同类问题反复出现的情况与近期趋势。"""
    return _review_path("weak-points", student_id=student_id, school_name=school_name, student_name=student_name)


def fetch_learning_calendar(*, student_id: str, school_name: str, student_name: str, month: str = "") -> dict[str, Any]:
    """学习日历：按月看每天学了多久、交了几次。"""
    return _review_path("calendar", student_id=student_id, school_name=school_name,
                        student_name=student_name, extra={"month": str(month or "")})


def fetch_score_trend(*, student_id: str, school_name: str, student_name: str) -> dict[str, Any]:
    """成绩趋势：自查/AI 分的时间曲线，含教师分对照。"""
    return _review_path("score-trend", student_id=student_id, school_name=school_name, student_name=student_name)


# ==== v0.7.2 错题已掌握 begin ====
def post_mastered(
    *,
    student_id: str,
    school_name: str,
    student_name: str,
    assignment_key: str,
    issue_key: str = "",
    issue_message: str = "",
    mastered: bool = True,
) -> dict[str, Any]:
    """把错题本的「已掌握」标记写到服务端。

    这是学生端唯一一处会写服务端状态的调用（只写 dashboard_masteredissue
    一张表），身份口径与四个复盘 GET 完全一致，失败同样收敛成
    ``{ok: False, error: {code, message}}``，不向上抛。
    """
    identity = _review_params(student_id, school_name, student_name)
    if not (identity["student_id"] or (identity["school_name"] and identity["student_name"])):
        return {"ok": False, "error": {"code": "IDENTITY_NOT_FOUND", "message": "还没有建立学习身份，请先填写学校与姓名。"}}
    assignment_key = str(assignment_key or "").strip()
    if not assignment_key:
        return {"ok": False, "error": {"code": "INVALID_PAYLOAD", "message": "缺少作业编号，这条标记只能先存在本机。"}}
    return _post_json("/api/v1/wrong-book/mastered", {
        **identity,
        "assignment_key": assignment_key,
        "issue_key": str(issue_key or "").strip(),
        "issue_message": str(issue_message or ""),
        "mastered": bool(mastered),
    })
# ==== v0.7.2 错题已掌握 end ====
# ==== v0.7.1 学生端复盘中心 end ====
