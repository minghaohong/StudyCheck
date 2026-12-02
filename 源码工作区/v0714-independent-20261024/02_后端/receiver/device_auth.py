# -*- coding: utf-8 -*-
"""M6(SC-05): 接收端设备令牌核验与归属改写（只做加法）。

旧共享令牌（api_token / api_tokens / PUBLIC_CLIENT_KEY）路径一律不动：
本模块只在共享令牌已经通过之后再看一眼 ``X-Device-Token``。

- 没有该头：走旧路，auth_method="legacy"。
- 有头且核验通过：按令牌归属改写提交里的学生身份（student_id /
  student_name / school_name），auth_method="device"。
- 有头但核验失败（未知、已撤销、核验接口未配置或暂时不通）：401，
  fail-closed，绝不退回旧路。

核验默认调 Django ``POST /api/auth/device-tokens/verify/``（内部密钥走
环境变量 DEVICE_TOKEN_VERIFY_SECRET，现读现用）；测试可注入 verifier。
核验结果短时缓存：通过缓存 60 秒（撤销最多 60 秒后生效），失败缓存
10 秒（避免 Django 短暂不可用时被反复冲）。
提交量按天、按认证方式记进 ``device_auth_daily_counts``，供 Django
过渡期统计页读；记数失败绝不影响提交主流程。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any

DEVICE_TOKEN_HEADER = "X-Device-Token"
VERIFY_SECRET_ENV = "DEVICE_TOKEN_VERIFY_SECRET"
VERIFY_TIMEOUT_SECONDS = 3.0
VERIFY_CACHE_POSITIVE_TTL_SECONDS = 60.0
VERIFY_CACHE_NEGATIVE_TTL_SECONDS = 10.0

# 测试可注入的核验函数：verifier(raw_token) -> identity dict | None。
# 生产为 None，走 HTTP 调 Django 核验接口。
DEVICE_TOKEN_VERIFIER = None

_verify_cache: dict[str, tuple[float, dict[str, Any] | None]] = {}


def hash_device_token(raw_token: str) -> str:
    return hashlib.sha256(str(raw_token or "").encode("utf-8")).hexdigest()


def clear_device_token_cache() -> None:
    _verify_cache.clear()


def _cache_lookup(token_hash: str) -> tuple[dict[str, Any] | None, bool] | None:
    entry = _verify_cache.get(token_hash)
    if entry is None:
        return None
    expires_at, identity = entry
    if time.monotonic() > expires_at:
        _verify_cache.pop(token_hash, None)
        return None
    return identity, identity is not None


def _cache_store(token_hash: str, identity: dict[str, Any] | None) -> None:
    ttl = (
        VERIFY_CACHE_POSITIVE_TTL_SECONDS
        if identity is not None
        else VERIFY_CACHE_NEGATIVE_TTL_SECONDS
    )
    _verify_cache[token_hash] = (time.monotonic() + ttl, identity)


def verify_device_token_http(
    raw_token: str,
    verify_url: str,
    verify_secret: str,
    timeout: float = VERIFY_TIMEOUT_SECONDS,
) -> dict[str, Any] | None:
    """调 Django 核验接口；任何失败返回 None，不抛异常。"""
    if not verify_url or not verify_secret:
        return None
    try:
        body = json.dumps({"token": raw_token}).encode("utf-8")
        request = urllib.request.Request(
            verify_url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "X-Internal-Secret": verify_secret,
            },
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception:
        return None
    if not isinstance(payload, dict) or not payload.get("ok"):
        return None
    username = str(payload.get("username") or "").strip()
    if not username:
        return None
    return {
        "username": username,
        "student_name": str(payload.get("student_name") or "").strip(),
        "school_name": str(payload.get("school_name") or "").strip(),
        "device_id": str(payload.get("device_id") or "").strip(),
    }


def resolve_device_identity(
    headers,
    *,
    verify_url: str = "",
    verify_secret: str = "",
    verifier=None,
) -> tuple[dict[str, Any] | None, str | None]:
    """读 X-Device-Token，返回 (identity|None, error|None)。

    - 无头：(None, None)，走旧共享令牌路；
    - 有头且核验通过：(identity, None)；
    - 有头但核验失败：(None, "invalid_device_token")。
    """
    try:
        raw = str(headers.get(DEVICE_TOKEN_HEADER) or "").strip()
    except Exception:
        raw = ""
    if not raw:
        return None, None
    token_hash = hash_device_token(raw)
    cached = _cache_lookup(token_hash)
    if cached is not None:
        identity, found = cached
        return (identity, None) if found else (None, "invalid_device_token")
    fn = verifier if verifier is not None else DEVICE_TOKEN_VERIFIER
    identity = None
    if fn is not None:
        try:
            identity = fn(raw)
        except Exception:
            identity = None
    elif verify_url and verify_secret:
        identity = verify_device_token_http(raw, verify_url, verify_secret)
    else:
        identity = None
    _cache_store(token_hash, identity)
    if identity is None:
        return None, "invalid_device_token"
    return identity, None


def apply_device_identity(payload: dict[str, Any], identity: dict[str, Any]) -> int:
    """按令牌归属改写提交 payload（原地改），返回改动的字段数。

    归属以 Django 账号为准：student_id 取账号 username，student_name /
    school_name 取 Profile。请求体里的姓名一律作废——A 的令牌写 B 的
    姓名，入库仍是 A。
    """
    if not isinstance(payload, dict):
        return 0
    changed = 0
    batch = payload.get("batch")
    if isinstance(batch, dict) and identity.get("school_name"):
        if batch.get("school_name") != identity["school_name"]:
            batch["school_name"] = identity["school_name"]
            changed += 1
    results = payload.get("results")
    if isinstance(results, list):
        for result in results:
            if not isinstance(result, dict):
                continue
            if identity.get("username") and result.get("student_id") != identity["username"]:
                result["student_id"] = identity["username"]
                changed += 1
            if identity.get("student_name") and result.get("student_name") != identity["student_name"]:
                result["student_name"] = identity["student_name"]
                changed += 1
    return changed


def init_device_auth_tables(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS device_auth_daily_counts (
            day TEXT NOT NULL,
            auth_method TEXT NOT NULL,
            submissions INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(day, auth_method)
        )
        """
    )


def record_auth_submissions(database_path: Path | str, auth_method: str, count: int) -> bool:
    """日计数 upsert；任何失败都静默返回 False，绝不影响提交主流程。"""
    if not count or int(count) <= 0:
        return False
    try:
        day = date.today().isoformat()
        with sqlite3.connect(database_path) as conn:
            init_device_auth_tables(conn)
            conn.execute(
                """
                INSERT INTO device_auth_daily_counts(day, auth_method, submissions)
                VALUES(?, ?, ?)
                ON CONFLICT(day, auth_method)
                DO UPDATE SET submissions = submissions + excluded.submissions
                """,
                (day, auth_method, int(count)),
            )
        return True
    except (sqlite3.Error, OSError, ValueError):
        return False
