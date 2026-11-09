"""云端身份自愈：云端说「没有这个人的档案」时自动重建，不要让学生卡在 403。

云端 ``bind_profile`` 有三种拒绝：

* ``RECOVERY_CODE_REQUIRED``——云端已有这个人的档案，但这次没带恢复码。
  需要学生输入码，**不能**自愈。
* ``RECOVERY_CODE_INVALID``——恢复码不对。需要老师发的码，**不能**自愈。
* ``IDENTITY_NOT_FOUND``——带了恢复码，但云端**没有**这个姓名+学校的档案
  （换机器、老师后端重建、学校写法不一致、留着上一版的旧恢复码）。

第三种是可以自愈的：清掉本地恢复码，按「首次建档」重发一次，云端会新建档并把
新的恢复码随响应带回来。

没有这条自愈时，学生的处境是：点任何云端功能都收到 403，界面提示「回到首页重新
同步身份」，而首页重同步带的还是同一个被拒的恢复码 → 课表、计划、补交、进度同步
全线不可用。这是典型的**逻辑对冲阻断**（一条路堵住，另一条路也堵住）。
"""
from __future__ import annotations

import json
from typing import Any

from storage import path_context

IDENTITY_NOT_FOUND = "IDENTITY_NOT_FOUND"
RECOVERY_CODE_REQUIRED = "RECOVERY_CODE_REQUIRED"
RECOVERY_CODE_INVALID = "RECOVERY_CODE_INVALID"
# 试运营阶段后台统一恢复码。后台批量重置后，旧客户端仍会携带原码；
# 新版在首页同步时可用该码自愈一次，避免云端进度看起来“全部消失”。
TRIAL_RECOVERY_CODE = "12345678"


def error_code_of(payload: Any) -> str:
    """从云端错误体里取出 error_code（没有就空串）。"""
    if not isinstance(payload, dict):
        return ""
    return str(payload.get("error_code") or "").strip().upper()


def is_identity_not_found(error_code: Any) -> bool:
    return str(error_code or "").strip().upper() == IDENTITY_NOT_FOUND


def _read_state() -> dict[str, Any]:
    try:
        state = json.loads(path_context.UI_STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    return state if isinstance(state, dict) else {}


def _write_state(state: dict[str, Any]) -> None:
    try:
        path_context.UI_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        path_context.UI_STATE_PATH.write_text(
            json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError:
        pass


def remember_recovery_code(code: str) -> None:
    """把云端新发的恢复码落到本地状态。

    首次建档的入口不止「个人资料」一个：推课表、拉计划、补时都可能先建档。
    只要响应里带回了恢复码就存下来，否则下一次请求会被
    RECOVERY_CODE_REQUIRED 挡住，学生会以为「云端连不上」。
    """
    code = str(code or "").strip().upper()
    if not code:
        return
    state = _read_state()
    if str(state.get("cloud_recovery_code") or "").strip().upper() == code:
        return
    state["cloud_recovery_code"] = code
    _write_state(state)


def forget_recovery_code() -> None:
    """清掉本地恢复码：下一次请求按「首次建档」走（云端会发新码回来）。"""
    state = _read_state()
    if not str(state.get("cloud_recovery_code") or "").strip():
        return
    state.pop("cloud_recovery_code", None)
    _write_state(state)


def guidance_for(error_code: Any, fallback: str = "") -> str:
    """按云端错误码给出**可执行**的下一步指引。

    以前一律提示「回首页重新同步身份」，但首页带的还是同一个被拒的恢复码——
    学生反复点也不会好。这条指引必须指向真正能解开事情的动作。
    """
    code = str(error_code or "").strip().upper()
    if code == RECOVERY_CODE_INVALID:
        return "恢复码不对。请向老师确认你的恢复码，在首页重新填写后再同步。"
    if code == RECOVERY_CODE_REQUIRED:
        return "云端已有你的学习档案。请在首页填写老师给的恢复码后重试。"
    if code == IDENTITY_NOT_FOUND:
        return "云端还没有你的学习档案，正在按首次使用重新建立档案。"
    return fallback or "云端身份已失效，请回到首页重新同步身份。"


def without_recovery_code(payload: dict[str, Any]) -> dict[str, Any]:
    """去掉身份三件套里的恢复码，用于「清码重建」重试。"""
    result = dict(payload)
    result.pop("recovery_code", None)
    return result
