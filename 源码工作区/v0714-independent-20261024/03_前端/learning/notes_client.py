# -*- coding: utf-8 -*-
"""Student-side client for episode notes (StudyCheck 0.15.0 L4).

Talks to ``GET/POST/DELETE /api/notes/...`` on the homework_web service.
No local cache: notes live on the server only, so the list is always fetched
live; offline reads and writes raise ``NotesClientError`` with code
``"network"`` and nothing is queued locally.

Structure mirrors ``learning/library_client.py`` on purpose: ``_get`` /
``_post`` + ``NotesClientError``. All four endpoints require a DeviceToken
(backend decision, ``dashboard/views/notes_api.py``): pass it as
``device_token`` and this client sends ``Authorization: Bearer <token>`` on
every request, including reads. The desktop proxy reads the token from the
local ``client_settings.json`` (same place the device-reactivation flow
writes it); without a token the server answers 401 and the error is passed
through unchanged.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from services.http_compat import urlopen as compat_urlopen


class NotesClientError(Exception):
    """A readable, user-facing failure (network / HTTP / bad payload)."""

    def __init__(self, code: str, message: str, status: int | None = None):
        self.code = code
        self.message = message
        self.status = status
        super().__init__(message)


def _try_json(body: str) -> Any:
    try:
        return json.loads(body)
    except (json.JSONDecodeError, TypeError):
        return None


def _friendly_http_message(status: int, service_name: str) -> str:
    """404 不贴原文：学生看到的应是“功能还没开通”，而不是
    ``HTTP 404``。其他状态码保持原样（调用方靠它排障）。"""
    if status == 404:
        return "这个功能在当前云端还没开通，请稍后再试。"
    return f"{service_name}返回 HTTP {status}"


def _error_from_body(body: str, status: int, service_name: str) -> NotesClientError:
    data = _try_json(body)
    error = data.get("error") if isinstance(data, dict) else None
    if isinstance(error, dict):
        return NotesClientError(
            str(error.get("code") or "http_error"),
            str(error.get("message") or _friendly_http_message(status, "笔记服务")),
            status,
        )
    return NotesClientError("http_error", _friendly_http_message(status, service_name), status)


class NotesClient:
    def __init__(self, base_url: str, student_id: str, timeout: float = 15.0, school_name: str = "", device_token: str = ""):
        self.base_url = str(base_url or "").strip().rstrip("/")
        self.student_id = str(student_id or "").strip()
        self.timeout = float(timeout)
        self.school_name = str(school_name or "").strip()
        self.device_token = str(device_token or "").strip()

    # ------------------------------------------------------------------ HTTP
    def _identity_query(self) -> str:
        return urllib.parse.urlencode({"student_id": self.student_id, "school_name": self.school_name})

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.device_token:
            headers["Authorization"] = "Bearer " + self.device_token
        return headers

    def _request(self, method: str, path: str, payload: dict | None = None) -> dict:
        if method == "GET":
            separator = "&" if "?" in path else "?"
            url = f"{self.base_url}{path}{separator}{self._identity_query()}"
            request = urllib.request.Request(url, headers=self._headers(), method="GET")
        else:
            body_bytes = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
            headers = dict(self._headers())
            headers["Content-Type"] = "application/json"
            request = urllib.request.Request(
                f"{self.base_url}{path}",
                data=body_bytes,
                headers=headers,
                method=method,
            )
        try:
            with compat_urlopen(request, timeout=self.timeout) as response:
                body = response.read().decode("utf-8", errors="replace")
                status = getattr(response, "status", 200)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise _error_from_body(body, exc.code, "笔记服务") from exc
        except urllib.error.URLError as exc:
            reason = str(getattr(exc, "reason", "") or exc) or type(exc).__name__
            raise NotesClientError("network", f"无法连接笔记服务：{reason}") from exc
        except (TimeoutError, OSError) as exc:
            raise NotesClientError("network", f"无法连接笔记服务：{str(exc) or type(exc).__name__}") from exc

        data = _try_json(body)
        if not isinstance(data, dict):
            raise NotesClientError("bad_json", "笔记服务返回的不是合法 JSON 对象。")
        return data

    def _get(self, path: str) -> dict:
        return self._request("GET", path)

    def _post(self, path: str, payload: dict) -> dict:
        return self._request("POST", path, payload)

    # --------------------------------------------------------------- reading
    def list_notes(self, course_key: str = "", episode_number: int | None = None, page: int = 1, page_size: int = 20) -> dict:
        params: dict[str, Any] = {"page": page, "page_size": page_size}
        if course_key:
            params["course_key"] = course_key
        if episode_number is not None:
            params["episode_number"] = episode_number
        query = urllib.parse.urlencode(params)
        data = self._get(f"/api/notes/?{query}")
        notes = data.get("notes")
        if not isinstance(notes, list):
            raise NotesClientError("bad_json", "笔记服务返回缺少笔记列表。")
        return data

    def get_note(self, note_id: int) -> dict:
        return self._get(f"/api/notes/{int(note_id)}/")

    # --------------------------------------------------------------- writing
    # Writes require network: offline raises "network" and nothing is queued.
    def create_note(self, course_key: str, course_title: str, episode_number: int, position_seconds: int, content: str) -> dict:
        payload: dict[str, Any] = {
            "student_id": self.student_id,
            "school_name": self.school_name,
            "course_key": course_key,
            "course_title": course_title,
            "episode_number": int(episode_number),
            "position_seconds": int(position_seconds),
            "content": content,
        }
        try:
            return self._post("/api/notes/", payload)
        except NotesClientError as exc:
            if exc.code == "network":
                raise NotesClientError("network", "请联网后再记笔记。", exc.status) from exc
            raise

    def delete_note(self, note_id: int) -> dict:
        payload: dict[str, Any] = {"student_id": self.student_id, "school_name": self.school_name}
        try:
            return self._request("DELETE", f"/api/notes/{int(note_id)}/", payload)
        except NotesClientError as exc:
            if exc.code == "network":
                raise NotesClientError("network", "请联网后再操作。", exc.status) from exc
            raise
