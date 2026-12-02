from __future__ import annotations

import json
import urllib.parse
import urllib.request
from typing import Any

from workflows import runtime_context
from services.http_compat import urlopen as compat_urlopen


def _auth_headers(token: str) -> dict[str, str]:
    token = token.strip()
    if not token:
        return {}
    return {
        "Authorization": f"Bearer {token}",
        "X-Homework-Token": token,
    }


def fetch_remote_status(student_id: str, school_name: str = "") -> dict[str, Any]:
    config = runtime_context.load_config()
    if not config.backend_base_url.strip():
        return {"ok": True, "items": [], "cloud_disabled": True}
    url = config.backend_base_url.rstrip("/") + "/api/status?" + urllib.parse.urlencode(
        {"student_id": student_id, "school_name": school_name}
    )
    request = urllib.request.Request(url, headers=_auth_headers(config.backend_api_token), method="GET")
    with compat_urlopen(request, timeout=10) as response:
        payload = json.loads(response.read().decode("utf-8", errors="replace"))
    if not isinstance(payload, dict):
        return {"ok": False, "error": "云端返回的数据不是 JSON 对象", "items": []}
    payload.setdefault("ok", payload.get("success") is True)
    payload.setdefault("items", [])
    return payload


def list_remote_status_items(student_id: str, school_name: str = "") -> list[dict[str, Any]]:
    try:
        payload = fetch_remote_status(student_id, school_name)
    except Exception:
        return []
    if payload.get("ok"):
        return list(payload.get("items") or [])
    return []


def fetch_daily_reminders(student_name: str = "", school_name: str = "") -> dict[str, Any]:
    config = runtime_context.load_config()
    if not config.backend_base_url.strip():
        return {"ok": False, "error": "未配置云端地址"}
    url = config.backend_base_url.rstrip("/") + "/api/daily-reminders?" + urllib.parse.urlencode(
        {"student_name": student_name, "school_name": school_name}
    )
    request = urllib.request.Request(url, headers=_auth_headers(config.backend_api_token), method="GET")
    with compat_urlopen(request, timeout=12) as response:
        payload = json.loads(response.read().decode("utf-8", errors="replace"))
    if isinstance(payload, dict):
        payload.setdefault("ok", payload.get("success") is True)
        return payload
    return {"ok": False, "error": "云端返回的数据不是 JSON 对象"}


def acknowledge_notifications(student_name: str, school_name: str, notification_ids: list[str]) -> dict[str, Any]:
    config = runtime_context.load_config()
    if not config.backend_base_url.strip():
        return {"ok": False, "error": "未配置云端地址"}
    payload = json.dumps(
        {
            "student_name": student_name,
            "student_id": student_name,
            "school_name": school_name,
            "notification_ids": notification_ids,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    request = urllib.request.Request(
        config.backend_base_url.rstrip("/") + "/api/notifications/ack",
        data=payload,
        headers={**_auth_headers(config.backend_api_token), "Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with compat_urlopen(request, timeout=12) as response:
        result = json.loads(response.read().decode("utf-8", errors="replace"))
    if isinstance(result, dict):
        result.setdefault("ok", result.get("success") is True)
        return result
    return {"ok": False, "error": "云端返回的数据不是 JSON 对象"}
