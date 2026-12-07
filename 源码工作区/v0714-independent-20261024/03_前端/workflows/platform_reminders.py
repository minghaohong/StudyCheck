"""平台内自动提醒客户端（prof-batch2 第 6 项）。

GET /api/student/reminders：只读，DeviceToken 鉴权，只返回本人提醒。
POST /api/student/reminders/dismiss：关闭一条提醒，服务端记 24 小时抑制。
网络失败一律静默返回空，不拦界面。
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from typing import Any

from services.http_compat import urlopen as compat_urlopen
from workflows import runtime_context


def _auth_headers(token: str) -> dict[str, str]:
    if not token:
        return {}
    return {
        "Authorization": f"Bearer {token}",
        "X-Homework-Token": token,
    }


def fetch_platform_reminder() -> dict[str, Any] | None:
    """拉本人提醒；没有提醒/未配置/出错都返回 None。"""
    try:
        config = runtime_context.load_config()
        if not config.backend_base_url.strip():
            return None
        url = config.backend_base_url.rstrip("/") + "/api/student/reminders"
        request = urllib.request.Request(url, headers=_auth_headers(config.backend_api_token), method="GET")
        with compat_urlopen(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8", errors="replace"))
        if not isinstance(payload, dict) or not payload.get("ok"):
            return None
        reminder = payload.get("reminder")
        return reminder if isinstance(reminder, dict) else None
    except Exception:
        return None


def dismiss_platform_reminder(kind: str) -> bool:
    """关闭一条提醒；成功返回 True，失败返回 False（不抛到 UI 层）。"""
    try:
        config = runtime_context.load_config()
        if not config.backend_base_url.strip():
            return False
        url = config.backend_base_url.rstrip("/") + "/api/student/reminders/dismiss"
        body = json.dumps({"kind": kind}, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            url, data=body, headers={**_auth_headers(config.backend_api_token), "Content-Type": "application/json"},
            method="POST",
        )
        with compat_urlopen(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8", errors="replace"))
        return bool(isinstance(payload, dict) and payload.get("ok"))
    except Exception:
        return False
