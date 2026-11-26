# -*- coding: utf-8 -*-
"""M6(SC-05): 客户端设备激活助手（只做加法）。

- ``ensure_device_id()``：本机设备标识，一次生成、存在
  ``user_data/config/client_settings.json`` 里，换版本、重装都不变；
  丢了就等于换了一台设备，需要重新激活。
- ``request_device_token()``：凭账号密码或一次性激活码向 Django
  ``POST /api/auth/device-tokens/`` 领设备令牌；原文调用方自己存进
  client_settings.json 的 ``device_token``（本文件不写配置，只返回）。

注意：Django 的公网 origin 目前未定（客户端 backend_base_url 指向的是
接收端，不是 Django）；base_url 由调用方传入，登录界面接线是上线前的
待办，见 M6 文档。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from services.http_compat import urlopen as compat_urlopen
from storage import path_context


def ensure_device_id(client_config_path: Path | None = None) -> str:
    """取本机 device_id；没有就生成一个并写回 client_settings.json。"""
    target = Path(client_config_path or path_context.CLIENT_CONFIG_PATH)
    raw: dict[str, Any] = {}
    if target.is_file():
        try:
            raw = json.loads(target.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            raw = {}
        if not isinstance(raw, dict):
            raw = {}
    device_id = str(raw.get("device_id") or "").strip()
    if device_id:
        return device_id
    device_id = uuid.uuid4().hex
    raw["device_id"] = device_id
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    return device_id


def request_device_token(
    *,
    base_url: str,
    username: str,
    password: str = "",
    activation_code: str = "",
    device_id: str,
    device_label: str = "",
    timeout: float = 10.0,
) -> dict[str, Any]:
    """向 Django 领设备令牌；绝不抛异常，失败返回 {"ok": False, "error": ...}。"""
    url = str(base_url or "").rstrip("/") + "/api/auth/device-tokens/"
    payload: dict[str, Any] = {
        "username": str(username or "").strip(),
        "device_id": str(device_id or "").strip(),
        "device_label": str(device_label or "").strip(),
    }
    if password:
        payload["password"] = password
    elif activation_code:
        payload["activation_code"] = str(activation_code).strip()
    else:
        return {"ok": False, "error": "需要账号密码或一次性激活码"}
    if not payload["username"] or not payload["device_id"]:
        return {"ok": False, "error": "缺少账号或设备标识"}
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with compat_urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return {
            "ok": False,
            "error": f"Django 返回 HTTP {exc.code}",
            "status_code": exc.code,
        }
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        return {"ok": False, "error": f"无法连接 Django：{exc}", "retryable": True}
    try:
        data = json.loads(body) if body.strip() else {}
    except json.JSONDecodeError:
        return {"ok": False, "error": "Django 返回的不是合法 JSON"}
    if not isinstance(data, dict) or not data.get("ok") or not data.get("token"):
        return {"ok": False, "error": str(data.get("error") or "领令牌失败")}
    return {"ok": True, "token": str(data["token"]), "device_id": str(data.get("device_id") or device_id)}
