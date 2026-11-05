from __future__ import annotations

import hashlib
import json
import math
import os
import secrets
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any


MAX_SNAPSHOT_BYTES = max(
    2 * 1024 * 1024,
    int(os.environ.get("STUDYCHECK_PROFILE_MAX_SNAPSHOT_BYTES", 20 * 1024 * 1024)),
)


def _snapshot_too_large_message() -> str:
    return f"云端进度超过 {MAX_SNAPSHOT_BYTES // (1024 * 1024)} MB。"


class ProfileSyncError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _identity_key(student_name: str, school_name: str) -> str:
    normalized = f"{school_name.strip().casefold()}\n{student_name.strip().casefold()}"
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _code_hash(identity_key: str, recovery_code: str) -> str:
    return hashlib.sha256(f"{identity_key}:{recovery_code.strip().upper()}".encode("utf-8")).hexdigest()


def _new_code() -> str:
    raw = secrets.token_hex(6).upper()
    return f"SC-{raw[:4]}-{raw[4:8]}-{raw[8:12]}"


def init_profile_tables(database_path: Path) -> None:
    with sqlite3.connect(database_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS student_cloud_profiles (
                identity_key TEXT PRIMARY KEY,
                student_name TEXT NOT NULL,
                school_name TEXT NOT NULL,
                recovery_code_hash TEXT NOT NULL,
                snapshot_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )


def bind_profile(database_path: Path, student_name: str, school_name: str, recovery_code: str = "") -> dict[str, Any]:
    student_name = student_name.strip()
    school_name = school_name.strip()
    if not student_name or not school_name:
        raise ProfileSyncError("IDENTITY_REQUIRED", "姓名和学校都必须填写。")
    identity_key = _identity_key(student_name, school_name)
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    with sqlite3.connect(database_path) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM student_cloud_profiles WHERE identity_key = ?", (identity_key,)).fetchone()
        if row is None:
            # 带了恢复码却找不到档案：说明学校/姓名写法与原来不一致（或档案已被清理）。
            # 这时绝不能静默新建一份空档案——那会把一个人拆成两个云端身份，
            # 学生换机后看上去「数据全丢了」，而且旧恢复码从此再也对不上。
            if str(recovery_code or "").strip():
                raise ProfileSyncError(
                    "IDENTITY_NOT_FOUND",
                    "没有找到这个姓名和学校的云端档案。请核对学校全称是否与之前一致；"
                    "如果是第一次使用，请先在客户端完成首次身份同步。",
                )
            issued_code = _new_code()
            conn.execute(
                "INSERT INTO student_cloud_profiles (identity_key, student_name, school_name, recovery_code_hash, snapshot_json, created_at, updated_at) VALUES (?, ?, ?, ?, '{}', ?, ?)",
                (identity_key, student_name, school_name, _code_hash(identity_key, issued_code), now, now),
            )
            return {"created": True, "recovery_code": issued_code, "snapshot": {}, "updated_at": now}
        if not recovery_code:
            raise ProfileSyncError("RECOVERY_CODE_REQUIRED", "该姓名和学校已有云端档案，请输入恢复码。")
        if not secrets.compare_digest(str(row["recovery_code_hash"]), _code_hash(identity_key, recovery_code)):
            raise ProfileSyncError("RECOVERY_CODE_INVALID", "恢复码不正确。")
        try:
            snapshot = json.loads(str(row["snapshot_json"] or "{}"))
        except json.JSONDecodeError:
            snapshot = {}
        return {"created": False, "recovery_code": recovery_code.strip().upper(), "snapshot": snapshot, "updated_at": row["updated_at"]}


def save_snapshot(database_path: Path, student_name: str, school_name: str, recovery_code: str, snapshot: Any) -> dict[str, Any]:
    if not isinstance(snapshot, dict):
        raise ProfileSyncError("INVALID_SNAPSHOT", "云端进度必须是 JSON 对象。")
    encoded = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > MAX_SNAPSHOT_BYTES:
        raise ProfileSyncError("SNAPSHOT_TOO_LARGE", _snapshot_too_large_message())
    binding = bind_profile(database_path, student_name, school_name, recovery_code)
    # 作答窗口是绝对时间证据。客户端可能离线或换机；同步时只能保留同一
    # (MD 内容摘要, 视频) 最早的窗口，不能用后上传的快照覆盖并续时。
    previous = binding.get("snapshot") if isinstance(binding.get("snapshot"), dict) else {}
    merged_windows: dict[tuple[str, str], dict[str, Any]] = {}
    for source in (previous.get("answer_windows"), snapshot.get("answer_windows")):
        if not isinstance(source, list):
            continue
        for item in source:
            if not isinstance(item, dict):
                continue
            md_sha = str(item.get("markdown_sha256") or "").strip().lower()
            video_id = str(item.get("video_id") or "").strip()
            try:
                started = float(item.get("started_at") or 0)
                expires = float(item.get("expires_at") or 0)
            except (TypeError, ValueError):
                continue
            if len(md_sha) != 64 or any(char not in "0123456789abcdef" for char in md_sha) or not video_id or not math.isfinite(started) or not math.isfinite(expires) or started <= 0 or expires <= started:
                continue
            key = (md_sha, video_id)
            normalized = {"markdown_sha256": md_sha, "video_id": video_id, "started_at": started, "expires_at": expires}
            old = merged_windows.get(key)
            if old is None or started < old["started_at"]:
                merged_windows[key] = normalized
    snapshot = {**snapshot, "answer_windows": list(merged_windows.values())}
    encoded = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > MAX_SNAPSHOT_BYTES:
        raise ProfileSyncError("SNAPSHOT_TOO_LARGE", _snapshot_too_large_message())
    identity_key = _identity_key(student_name, school_name)
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    with sqlite3.connect(database_path) as conn:
        conn.execute(
            "UPDATE student_cloud_profiles SET snapshot_json = ?, updated_at = ? WHERE identity_key = ?",
            (encoded, now, identity_key),
        )
    return {**binding, "snapshot": snapshot, "updated_at": now}


def save_answer_windows(database_path: Path, student_name: str, school_name: str,
                        recovery_code: str, windows: Any) -> dict[str, Any]:
    """Sync only timer evidence while retaining the student's existing progress."""
    if not isinstance(windows, list) or len(windows) > 500:
        raise ProfileSyncError("INVALID_WINDOWS", "作答窗口格式无效。")
    binding = bind_profile(database_path, student_name, school_name, recovery_code)
    previous = binding.get("snapshot") if isinstance(binding.get("snapshot"), dict) else {}
    return save_snapshot(database_path, student_name, school_name, recovery_code,
                         {**previous, "answer_windows": windows})
