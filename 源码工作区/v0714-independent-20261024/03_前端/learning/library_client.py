# -*- coding: utf-8 -*-
"""Student-side client for the learning library (StudyCheck 0.14.0 Phase 1).

Talks to ``GET/POST /api/library/...`` on the homework_web service and caches
the library list separately from the ``/api/state`` assignment cache, so the
library never changes the ``/api/state`` output shape.

Structure mirrors ``learning/assignment_client.py`` on purpose: ``_get`` /
``_post`` + ``LibraryClientError`` + cache read/write with the same identity
checks (``student_id`` / ``school_name`` must match the cache owner).

Write operations (claim / withdraw / extend) require network. Offline they
raise ``LibraryClientError`` with code ``"network"`` and a "please go online"
message; nothing is queued locally and no local state is written.

Write operations also require a DeviceToken (backend decision (b),
``dashboard/views/library_api.py``): pass it as ``device_token`` and this
client sends ``Authorization: Bearer <token>`` on POSTs. The desktop proxy
reads the token from the local ``client_settings.json`` (same place the
device-reactivation flow writes it); without a token the server answers 401
and the error is passed through unchanged.

Request-body field names (``days`` / ``start_at``) match the landed server
API. ``start_at`` must be a full ISO datetime (the server's ``parse_datetime``
rejects a bare ``YYYY-MM-DD`` date); a date-only value is normalized to
``YYYY-MM-DDT00:00:00+08:00`` here.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from services.http_compat import urlopen as compat_urlopen


# D4：学习库缓存的进程内读写锁。单 exe 内多线程并发读写同一份
# library_cache.json（30 秒自动同步 + 手动刷新 + 日历快照）：Windows 下
# 读句柄未关时 tmp->json 的 replace 会报 WinError 32。读与写都走同一把
# 锁；replace 再加退避重试，挡住锁外的其他进程/读者的瞬时占用。
_CACHE_LOCK = threading.RLock()
_CACHE_REPLACE_ATTEMPTS = 5
_CACHE_REPLACE_BASE_DELAY = 0.05


def _replace_with_retry(temporary: Path, target: Path) -> None:
    """tmp->目标原子替换：WinError 32（文件正被占用）时退避重试。"""
    delay = _CACHE_REPLACE_BASE_DELAY
    for attempt in range(_CACHE_REPLACE_ATTEMPTS):
        try:
            temporary.replace(target)
            return
        except PermissionError:
            if attempt == _CACHE_REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(delay)
            delay *= 2
        except OSError:
            # 非权限类 OSError（如目标盘瞬断）同样值得重试一次口径；
            # 最后一次原样抛出，调用方按原有错误文案上报。
            if attempt == _CACHE_REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(delay)
            delay *= 2


def _read_cache_file(path: Path) -> dict:
    """进程内加锁读一份缓存 JSON；读不到/损坏/非对象时返回 {}。"""
    if not path or not path.exists():
        return {}
    with _CACHE_LOCK:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
    return data if isinstance(data, dict) else {}


class LibraryClientError(Exception):
    """A readable, user-facing failure (network / HTTP / bad payload)."""

    def __init__(self, code: str, message: str, status: int | None = None):
        self.code = code
        self.message = message
        self.status = status
        super().__init__(message)


class LibraryCacheMissing(Exception):
    """No usable local library cache exists."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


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


def _error_from_body(body: str, status: int, service_name: str) -> LibraryClientError:
    data = _try_json(body)
    error = data.get("error") if isinstance(data, dict) else None
    if isinstance(error, dict):
        return LibraryClientError(
            str(error.get("code") or "http_error"),
            str(error.get("message") or _friendly_http_message(status, "学习库服务")),
            status,
        )
    return LibraryClientError("http_error", _friendly_http_message(status, service_name), status)


class LibraryClient:
    def __init__(self, base_url: str, student_id: str, cache_path: str | Path | None = None, timeout: float = 15.0, school_name: str = "", device_token: str = ""):
        self.base_url = str(base_url or "").strip().rstrip("/")
        self.student_id = str(student_id or "").strip()
        self.cache_path = Path(cache_path) if cache_path else None
        self.timeout = float(timeout)
        self.school_name = str(school_name or "").strip()
        self.device_token = str(device_token or "").strip()

    # ------------------------------------------------------------------ HTTP
    def _identity_query(self) -> str:
        return urllib.parse.urlencode({"student_id": self.student_id, "school_name": self.school_name})

    def _get(self, path: str) -> dict:
        separator = "&" if "?" in path else "?"
        url = f"{self.base_url}{path}{separator}{self._identity_query()}"
        request = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
        try:
            with compat_urlopen(request, timeout=self.timeout) as response:
                body = response.read().decode("utf-8", errors="replace")
                status = getattr(response, "status", 200)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise _error_from_body(body, exc.code, "学习库服务") from exc
        except urllib.error.URLError as exc:
            reason = str(getattr(exc, "reason", "") or exc) or type(exc).__name__
            raise LibraryClientError("network", f"无法连接学习库服务：{reason}") from exc
        except (TimeoutError, OSError) as exc:
            raise LibraryClientError("network", f"无法连接学习库服务：{str(exc) or type(exc).__name__}") from exc

        data = _try_json(body)
        if not isinstance(data, dict):
            raise LibraryClientError("bad_json", "学习库服务返回的不是合法 JSON 对象。")
        return data

    def _post(self, path: str, payload: dict) -> dict:
        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if self.device_token:
            headers["Authorization"] = "Bearer " + self.device_token
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=body_bytes,
            headers=headers,
            method="POST",
        )
        try:
            with compat_urlopen(request, timeout=self.timeout) as response:
                body = response.read().decode("utf-8", errors="replace")
                status = getattr(response, "status", 200)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise _error_from_body(body, exc.code, "学习库服务") from exc
        except urllib.error.URLError as exc:
            reason = str(getattr(exc, "reason", "") or exc) or type(exc).__name__
            raise LibraryClientError("network", f"无法连接学习库服务：{reason}") from exc
        except (TimeoutError, OSError) as exc:
            raise LibraryClientError("network", f"无法连接学习库服务：{str(exc) or type(exc).__name__}") from exc

        data = _try_json(body)
        if not isinstance(data, dict):
            raise LibraryClientError("bad_json", "学习库服务返回的不是合法 JSON 对象。")
        return data

    # --------------------------------------------------------------- reading
    def fetch_library(self) -> list[dict]:
        data = self._get("/api/library/")
        items = data.get("items")
        if items is None:
            items = data.get("library_items")
        if not isinstance(items, list):
            raise LibraryClientError("bad_json", "学习库服务返回缺少条目列表。")
        return [item for item in items if isinstance(item, dict)]

    def fetch_item(self, library_item_id: str) -> dict:
        data = self._get(f"/api/library/{urllib.parse.quote(str(library_item_id))}/")
        item = data.get("item")
        if isinstance(item, dict):
            return item
        return data

    def fetch_unlocks(self, library_item_id: str) -> dict:
        """GET /api/library/<id>/unlocks/：每集锁定/解锁态（只读，不写缓存）。"""
        data = self._get(f"/api/library/{urllib.parse.quote(str(library_item_id))}/unlocks/")
        if not isinstance(data, dict):
            raise LibraryClientError("bad_json", "学习库服务返回的不是合法 JSON 对象。")
        return data

    def fetch_my_claims(self) -> list[dict]:
        data = self._get("/api/library/my-claims/")
        claims = data.get("claims")
        if claims is None:
            claims = data.get("my_claims")
        if not isinstance(claims, list):
            raise LibraryClientError("bad_json", "学习库服务返回缺少认领列表。")
        return [claim for claim in claims if isinstance(claim, dict)]

    def fetch_badges(self) -> list[dict]:
        data = self._get("/api/student/badges/")
        badges = data.get("badges")
        if not isinstance(badges, list):
            raise LibraryClientError("bad_json", "学习库服务返回缺少徽章列表。")
        return [badge for badge in badges if isinstance(badge, dict)]
    def fetch_calendar(self) -> dict:
        """GET /api/student/calendar/：只读聚合，只返回该学生自己的截止。"""
        data = self._get("/api/student/calendar/")
        if not isinstance(data.get("days"), list):
            raise LibraryClientError("bad_json", "学习库服务返回缺少日历数据。")
        return data

    def fetch_timetable(self) -> dict:
        """GET /api/student/timetable/：已确认课表 + 空闲分析（只读）。"""
        data = self._get("/api/student/timetable/")
        if not isinstance(data, dict) or "has_timetable" not in data:
            raise LibraryClientError("bad_json", "学习库服务返回缺少课表数据。")
        return data

    def fetch_smart_plan(self) -> dict:
        """GET /api/student/smart-plan/：按课表排好的学习任务与排档（只读）。"""
        data = self._get("/api/student/smart-plan/")
        if not isinstance(data, dict) or "tasks" not in data:
            raise LibraryClientError("bad_json", "学习库服务返回缺少智能排档数据。")
        return data


    # --------------------------------------------------------------- writing
    # Writes require network: offline raises "network" and nothing is queued.
    def claim(self, library_item_id: str, days: int = 14, start_at: str | None = None) -> dict:
        payload: dict[str, Any] = {
            "student_id": self.student_id,
            "school_name": self.school_name,
            "days": int(days),
        }
        if start_at:
            # Server parse_datetime rejects a bare YYYY-MM-DD date; normalize
            # date-only values to a full ISO datetime (local midnight +08:00).
            value = str(start_at).strip()
            if len(value) == 10 and value[4] == "-" and value[7] == "-":
                value = value + "T00:00:00+08:00"
            payload["start_at"] = value
        try:
            return self._post(f"/api/library/{urllib.parse.quote(str(library_item_id))}/claim", payload)
        except LibraryClientError as exc:
            if exc.code == "network":
                raise LibraryClientError("network", "请联网后再领。", exc.status) from exc
            raise

    def withdraw(self, claim_id: str) -> dict:
        payload: dict[str, Any] = {"student_id": self.student_id, "school_name": self.school_name}
        try:
            return self._post(f"/api/library/claims/{urllib.parse.quote(str(claim_id))}/withdraw", payload)
        except LibraryClientError as exc:
            if exc.code == "network":
                raise LibraryClientError("network", "请联网后再操作。", exc.status) from exc
            raise

    def extend(self, claim_id: str) -> dict:
        payload: dict[str, Any] = {"student_id": self.student_id, "school_name": self.school_name}
        try:
            return self._post(f"/api/library/claims/{urllib.parse.quote(str(claim_id))}/extend", payload)
        except LibraryClientError as exc:
            if exc.code == "network":
                raise LibraryClientError("network", "请联网后再操作。", exc.status) from exc
            raise

    # ---------------------------------------------------------------- caching
    def refresh_library_cache(self, items: list[dict] | None = None, my_claims: list[dict] | None = None) -> dict:
        """Fetch live library + claims (unless passed in), persist them, return payload."""
        if items is None:
            items = self.fetch_library()
        if my_claims is None:
            my_claims = self.fetch_my_claims()
        payload = {
            "fetched_at": _now_iso(),
            "base_url": self.base_url,
            "student_id": self.student_id,
            "school_name": self.school_name,
            "items": items,
            "my_claims": my_claims,
        }
        self._write_cache(payload)
        return payload

    def read_library_cache(self) -> dict:
        """Return the last cached library; raise LibraryCacheMissing if none."""
        if not self.cache_path or not self.cache_path.exists():
            raise LibraryCacheMissing("没有本地学习库缓存。")
        with _CACHE_LOCK:
            try:
                data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise LibraryCacheMissing("学习库缓存读取失败或已损坏。") from exc
        if not isinstance(data, dict):
            raise LibraryCacheMissing("学习库缓存格式不正确。")
        if self.student_id and str(data.get("student_id") or "").strip() != self.student_id:
            raise LibraryCacheMissing("本地学习库缓存属于其他学生，请重新同步。")
        if self.school_name and str(data.get("school_name") or "").strip() != self.school_name:
            raise LibraryCacheMissing("本地学习库缓存属于其他学校，请重新同步。")
        return data

    def cache_calendar(self, payload: dict) -> dict:
        """把日历快照并进学习库缓存（新增 "calendar" 一个键，旧键不动）。"""
        try:
            cached = self.read_library_cache()
        except LibraryCacheMissing:
            cached = {
                "fetched_at": _now_iso(),
                "base_url": self.base_url,
                "student_id": self.student_id,
                "school_name": self.school_name,
                "items": [],
                "my_claims": [],
            }
        cached["calendar"] = payload
        cached["calendar_fetched_at"] = _now_iso()
        self._write_cache(cached)
        return cached

    def read_calendar_cache(self) -> dict | None:
        """读缓存里的日历快照；没有、损坏或属于别人时返回 None（不抛错）。"""
        if not self.cache_path or not self.cache_path.exists():
            return None
        data = _read_cache_file(self.cache_path)
        if not data:
            return None
        if not isinstance(data, dict):
            return None
        if self.student_id and str(data.get("student_id") or "").strip() != self.student_id:
            return None
        if self.school_name and str(data.get("school_name") or "").strip() != self.school_name:
            return None
        calendar = data.get("calendar")
        return calendar if isinstance(calendar, dict) else None

    def _write_cache(self, payload: dict) -> None:
        if not self.cache_path:
            return
        # D4：写侧与读侧同一把锁；tmp 文件名带 pid + 线程 id，两个写线程
        # 不再共用同一个 .tmp；replace 遇 WinError 32 时退避重试。
        with _CACHE_LOCK:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.cache_path.with_name(
                "%s.%s.%s.tmp" % (self.cache_path.name, os.getpid(), threading.get_ident())
            )
            try:
                temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
                _replace_with_retry(temporary, self.cache_path)
            except OSError:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
