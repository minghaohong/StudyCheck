# -*- coding: utf-8 -*-
"""Student-side client for teacher-delivered, versioned assignment rules.

Fetches ``GET /api/assignments...`` from the homework_web service and caches the
rule set together with its ``task_version`` / ``rubric_version`` / ``fetched_at``
so the desktop can keep working offline and tell the user which cached version it
is running. The client never mutates anything server-side; it is read-only GET.

base_url / student_id are always injected (constructor parameters) so tests can
point the client at a loopback LiveServer instead of the real deployment.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from services.http_compat import urlopen as compat_urlopen


class AssignmentClientError(Exception):
    """A readable, user-facing failure (network / HTTP / bad payload)."""

    def __init__(self, code: str, message: str, status: int | None = None):
        self.code = code
        self.message = message
        self.status = status
        super().__init__(message)


class AssignmentCacheMissing(Exception):
    """No usable local rule cache exists."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _try_json(body: str) -> Any:
    try:
        return json.loads(body)
    except (json.JSONDecodeError, TypeError):
        return None


def _friendly_http_message(status: int) -> str:
    """404 不贴原文：学生看到的应是“功能还没开通”，而不是
    ``HTTP 404``。其他状态码保持原样（调用方靠它排障）。"""
    if status == 404:
        return "这个功能在当前云端还没开通，请稍后再试。"
    return f"作业服务返回 HTTP {status}"


class AssignmentClient:
    def __init__(self, base_url: str, student_id: str, cache_path: str | Path | None = None, timeout: float = 15.0, school_name: str = ""):
        self.base_url = str(base_url or "").strip().rstrip("/")
        self.student_id = str(student_id or "").strip()
        self.cache_path = Path(cache_path) if cache_path else None
        self.timeout = float(timeout)
        self.school_name = str(school_name or "").strip()

    # ------------------------------------------------------------------ HTTP
    def _get(self, path: str) -> dict:
        separator = "&" if "?" in path else "?"
        query = urllib.parse.urlencode({"student_id": self.student_id, "school_name": self.school_name})
        url = f"{self.base_url}{path}{separator}{query}"
        request = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
        try:
            with compat_urlopen(request, timeout=self.timeout) as response:
                body = response.read().decode("utf-8", errors="replace")
                status = getattr(response, "status", 200)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            data = _try_json(body)
            error = data.get("error") if isinstance(data, dict) else None
            if isinstance(error, dict):
                raise AssignmentClientError(
                    str(error.get("code") or "http_error"),
                    str(error.get("message") or _friendly_http_message(exc.code)),
                    exc.code,
                )
            raise AssignmentClientError("http_error", _friendly_http_message(exc.code), exc.code)
        except urllib.error.URLError as exc:
            reason = str(getattr(exc, "reason", "") or exc) or type(exc).__name__
            raise AssignmentClientError("network", f"无法连接作业服务：{reason}") from exc
        except (TimeoutError, OSError) as exc:
            # 读响应体阶段的超时/断连不包在 URLError 里，也要归为网络错误；
            # 空 message 的异常必须补一个名字，否则界面只剩「同步失败」。
            raise AssignmentClientError("network", f"无法连接作业服务：{str(exc) or type(exc).__name__}") from exc

        data = _try_json(body)
        if not isinstance(data, dict):
            raise AssignmentClientError("bad_json", "作业服务返回的不是合法 JSON 对象。")
        return data

    # --------------------------------------------------------------- reading
    def fetch_assignments(self) -> list[dict]:
        data = self._get("/api/assignments/")
        items = data.get("assignments")
        if not isinstance(items, list):
            raise AssignmentClientError("bad_json", "作业服务返回缺少 assignments 列表。")
        # Unknown extra keys are preserved untouched (forward compatible).
        return [item for item in items if isinstance(item, dict)]

    def fetch_assignment(self, assignment_id: str) -> dict:
        return self._get(f"/api/assignments/{urllib.parse.quote(str(assignment_id))}/")

    def fetch_version(self, assignment_id: str, task_version: int) -> dict:
        return self._get(
            f"/api/assignments/{urllib.parse.quote(str(assignment_id))}/versions/{int(task_version)}/"
        )

    # ---------------------------------------------------------------- caching
    def refresh_cache(self) -> dict:
        """Fetch live rules, persist them with version metadata, return the payload."""
        items = self.fetch_assignments()
        primary = items[0] if items else {}
        payload = {
            "fetched_at": _now_iso(),
            "base_url": self.base_url,
            "student_id": self.student_id,
            "school_name": self.school_name,
            "assignments": items,
            "task_version": primary.get("task_version"),
            "rubric_version": primary.get("rubric_version"),
        }
        self._write_cache(payload)
        return payload

    def read_cache(self) -> dict:
        """Return the last cached rule set; raise AssignmentCacheMissing if none."""
        if not self.cache_path or not self.cache_path.exists():
            raise AssignmentCacheMissing("没有本地作业规则缓存。")
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise AssignmentCacheMissing("作业规则缓存读取失败或已损坏。") from exc
        if not isinstance(data, dict):
            raise AssignmentCacheMissing("作业规则缓存格式不正确。")
        if self.student_id and str(data.get("student_id") or "").strip() != self.student_id:
            raise AssignmentCacheMissing("本地作业缓存属于其他学生，请重新同步。")
        if self.school_name and str(data.get("school_name") or "").strip() != self.school_name:
            raise AssignmentCacheMissing("本地作业缓存属于其他学校，请重新同步。")
        return data

    def _write_cache(self, payload: dict) -> None:
        if not self.cache_path:
            return
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.cache_path.with_suffix(self.cache_path.suffix + ".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(self.cache_path)
