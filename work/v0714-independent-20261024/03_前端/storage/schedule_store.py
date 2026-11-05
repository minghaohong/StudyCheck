"""课表的本地存储：草稿与确认版分开，原图/草稿永不上传。

文件：``user_data/data/schedule.json``
结构::

    {
      "schema_version": "1.0",
      "draft": {...} | null,          # 学生正在编辑、还没确认的版本
      "draft_updated_at": "",
      "confirmed": {...} | null,      # 学生确认过、可以上传的版本
      "confirmed_at": "",
      "local_revision": 3,            # 本机每确认一次 +1
      "cloud": {"revision": 0, "payload_sha256": "", "synced_at": ""}
    }

分两层的理由：学生改到一半关掉软件，草稿要还在；但只有「确认」过的版本才允许
上传云端，也才参与排期。云端修订号与本机修订号分开记，避免两台设备互相覆盖。
"""

from __future__ import annotations

import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from services import schedule_model
from storage import path_context


def _path() -> Path:
    return path_context.DATA_DIR / "schedule.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _empty() -> dict[str, Any]:
    return {
        "schema_version": schedule_model.SCHEMA_VERSION,
        "draft": None,
        "draft_updated_at": "",
        "confirmed": None,
        "confirmed_at": "",
        "local_revision": 0,
        "cloud": {"revision": 0, "payload_sha256": "", "synced_at": ""},
        # 课表照片凭证（0.9.14）：[{name, mime, data_url}]，随课表一起上传供教师核对。
        "evidence": [],
    }


EVIDENCE_MAX_IMAGES = 3
EVIDENCE_MAX_BYTES = 2 * 1024 * 1024  # 单张原图上限；超限先压再拒


def save_evidence(items: Any) -> dict[str, Any]:
    """保存课表凭证图片列表。只留前 EVIDENCE_MAX_IMAGES 张，逐张校验类型。"""
    cleaned = []
    for item in (items if isinstance(items, list) else []):
        if not isinstance(item, dict):
            continue
        data_url = str(item.get("data_url") or "")
        if not data_url.startswith("data:image"):
            continue
        cleaned.append({
            "name": str(item.get("name") or "")[:120],
            "mime": str(item.get("mime") or "")[:60],
            "data_url": data_url,
            # 本机从照片提取的文字，随凭证上传供教师端 AI 交叉核对。
            "extracted_text": str(item.get("extracted_text") or "")[:4000],
        })
        if len(cleaned) >= EVIDENCE_MAX_IMAGES:
            break
    state = load()
    state["evidence"] = cleaned
    _save(state)
    return state


def load() -> dict[str, Any]:
    try:
        payload = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _empty()
    if not isinstance(payload, dict):
        return _empty()
    state = _empty()
    state.update({key: payload.get(key, state[key]) for key in state})
    if not isinstance(state["cloud"], dict):
        state["cloud"] = {"revision": 0, "payload_sha256": "", "synced_at": ""}
    return state


def _save(state: dict[str, Any]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{os.getpid()}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    for attempt in range(6):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            # Windows 上另一个线程偶尔仍持有目标文件；短暂重试比直接失败更安全。
            if attempt == 5:
                raise
            time.sleep(0.02 * (attempt + 1))


def save_draft(payload: Any) -> dict[str, Any]:
    state = load()
    state["draft"] = schedule_model.normalize(payload)
    state["draft_updated_at"] = _now()
    _save(state)
    return state


def clear_draft() -> dict[str, Any]:
    state = load()
    state["draft"] = None
    state["draft_updated_at"] = ""
    _save(state)
    return state


def confirm(payload: Any) -> dict[str, Any]:
    """确认课表：有 error 级问题直接拒绝；警告（时间冲突）允许但会随状态返回。"""
    normalized = schedule_model.normalize(payload)
    errors = [item for item in schedule_model.issues_for(normalized) if item["level"] == "error"]
    if errors:
        raise ValueError(errors[0]["message"])
    state = load()
    state["confirmed"] = normalized
    state["confirmed_at"] = _now()
    state["draft"] = None
    state["draft_updated_at"] = ""
    state["local_revision"] = int(state.get("local_revision") or 0) + 1
    _save(state)
    return state


def adopt_remote(payload: Any, revision: int, payload_sha256: str) -> dict[str, Any]:
    """把云端课表落到本地（不是本机修改，所以不动 local_revision）。"""
    state = load()
    state["confirmed"] = schedule_model.normalize(payload)
    state["confirmed_at"] = _now()
    state["draft"] = None
    state["draft_updated_at"] = ""
    state["cloud"] = {"revision": int(revision), "payload_sha256": str(payload_sha256), "synced_at": _now()}
    _save(state)
    return state


def mark_synced(revision: int, payload_sha256: str) -> dict[str, Any]:
    state = load()
    state["cloud"] = {"revision": int(revision), "payload_sha256": payload_sha256, "synced_at": _now()}
    _save(state)
    return state


def discard_cloud_state() -> dict[str, Any]:
    state = load()
    state["cloud"] = {"revision": 0, "payload_sha256": "", "synced_at": ""}
    _save(state)
    return state


def status() -> dict[str, Any]:
    state = load()
    confirmed = state.get("confirmed")
    local_sha = schedule_model.fingerprint(confirmed) if confirmed else ""
    cloud = state.get("cloud") or {}
    return {
        "has_draft": bool(state.get("draft")),
        "has_confirmed": bool(confirmed),
        "draft_updated_at": state.get("draft_updated_at") or "",
        "confirmed_at": state.get("confirmed_at") or "",
        "local_revision": int(state.get("local_revision") or 0),
        "cloud_revision": int(cloud.get("revision") or 0),
        "needs_upload": bool(confirmed) and (
            local_sha != str(cloud.get("payload_sha256") or "")
            or int(cloud.get("revision") or 0) == 0
        ),
        "summary": schedule_model.summarize(confirmed) if confirmed else None,
        "issues": schedule_model.issues_for(confirmed) if confirmed else [],
        "schedule": state.get("draft") or confirmed,
    }
