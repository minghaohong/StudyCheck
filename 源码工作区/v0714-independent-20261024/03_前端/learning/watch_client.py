# -*- coding: utf-8 -*-
"""摄像头监测客户端 HTTP（0.15.0 C 轨）：状态拉取 / 同意 / 状态上报 / 照片上传。

只依赖标准库 urllib，与 learning/timer_client.py 同一套请求头
（Bearer + X-Homework-Token）。照片走 JSON + base64（单张约 50–100KB，
base64 后仍在 receiver 1MB 请求体上限内）。
"""
from __future__ import annotations

import base64
import json
import logging
import time
import urllib.error
import urllib.request
from typing import Any

from services.http_compat import urlopen as compat_urlopen

_log = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 10.0


class WatchClientError(Exception):
    """监测接口基础错误。"""


class WatchNetworkError(WatchClientError):
    """网络错误（离线）：客户端不得据此伪造监测状态或有效时长。"""


class WatchClient:
    def __init__(self, base_url: str, token: str, student_id: str, *,
                 timeout: float = DEFAULT_TIMEOUT) -> None:
        self.base_url = (base_url or "").rstrip("/")
        self.token = (token or "").strip()
        self.student_id = (student_id or "").strip()
        self.timeout = float(timeout)

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json; charset=utf-8"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
            headers["X-Homework-Token"] = self.token
        return headers

    def _request(self, method: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.base_url:
            raise WatchNetworkError("未配置云端地址")
        request = urllib.request.Request(
            self.base_url + path,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            method=method, headers=self._headers())
        try:
            with compat_urlopen(request, timeout=self.timeout) as response:
                body = response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise WatchClientError("这个功能在当前云端还没开通，请稍后再试。") from exc
            try:
                detail = json.loads(exc.read().decode("utf-8", errors="replace"))
            except (ValueError, OSError):
                detail = {}
            message = str((detail.get("message") or detail.get("error") or exc))
            raise WatchClientError(f"服务端拒绝（HTTP {exc.code}）：{message}") from exc
        except urllib.error.URLError as exc:
            raise WatchNetworkError(str(exc)) from exc
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError as exc:
            raise WatchClientError(f"服务端返回不是 JSON：{exc}") from exc
        if not isinstance(parsed, dict):
            raise WatchClientError("服务端返回不是 JSON 对象")
        return parsed

    def fetch_status(self, course_key: str = "") -> dict[str, Any]:
        """启动时拉开关状态：关了就不初始化摄像头（连权限都不申请）。"""
        result = self._request("POST", "/api/v1/watch-evidence/status", {
            "student_id": self.student_id, "course_key": course_key})
        data = result.get("data") or {}
        return data.get("watch_monitor") or {}

    def send_consent(self, granted: bool, *, text_version: str = "") -> dict[str, Any]:
        payload: dict[str, Any] = {"student_id": self.student_id, "granted": bool(granted)}
        if text_version:
            payload["text_version"] = text_version
        result = self._request("POST", "/api/v1/watch-evidence/consent", payload)
        return (result.get("data") or {}).get("consent") or {}

    def report_state(self, session_id: str, monitoring_state: str, detail: str = "") -> dict[str, Any]:
        result = self._request("POST", "/api/v1/watch-evidence/state", {
            "student_id": self.student_id, "session_id": session_id,
            "monitoring_state": monitoring_state, "detail": detail})
        return result.get("data") or {}

    def upload_evidence(self, *, session_id: str, video_key: str = "",
                        captured_at: str = "", position_seconds: float = 0.0,
                        face_present: bool = False, jpeg_bytes: bytes = b"",
                        course_key: str = "") -> dict[str, Any]:
        """上传一张照片。失败只记日志、不阻断播放（调用方负责吞掉异常）。"""
        if not captured_at:
            captured_at = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())
        result = self._request("POST", "/api/v1/watch-evidence", {
            "student_id": self.student_id, "session_id": session_id,
            "video_key": video_key, "captured_at": captured_at,
            "position_seconds": float(position_seconds or 0),
            "face_present": bool(face_present),
            "jpeg_base64": base64.b64encode(jpeg_bytes).decode("ascii"),
            "course_key": course_key})
        return (result.get("data") or {}).get("evidence") or {}
