# -*- coding: utf-8 -*-
"""Safely materialise teacher-published Markdown inside ``user_data``.

The backend payload is untrusted input.  This module deliberately performs no
network access and never overwrites an existing file with different content.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class AssignmentDocumentError(ValueError):
    """A safe, user-readable assignment document failure."""


_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_SAFE_NAME_RE = re.compile(r"^[^<>:\"/\\|?*\x00-\x1f]+$")


def _safe_filename(value: object) -> str:
    name = str(value or "").strip()
    if (
        not name
        or name in {".", ".."}
        or Path(name).name != name
        or not _SAFE_NAME_RE.fullmatch(name)
        or Path(name).suffix.lower() not in {".md", ".markdown"}
    ):
        raise AssignmentDocumentError("教师端下发的 Markdown 文件名不安全，请联系老师重新发布。")
    return name


def save_assignment_markdown(assignment: dict[str, Any], imports_dir: str | Path) -> dict[str, Any]:
    """Verify and persist one published Markdown document without overwriting."""
    source = assignment.get("source_markdown")
    if not isinstance(source, str) or not source.strip():
        raise AssignmentDocumentError("该作业没有附带 Markdown 原文，请联系老师重新发布。")
    try:
        raw = source.encode("utf-8", errors="strict")
    except UnicodeError as exc:
        raise AssignmentDocumentError("教师端下发的 Markdown 不是有效 UTF-8 文本。") from exc
    if len(raw) > 2 * 1024 * 1024:
        raise AssignmentDocumentError("教师端下发的 Markdown 超过 2 MB，无法安全导入。")

    expected = str(assignment.get("source_sha256") or "").strip().lower()
    if not _SHA256_RE.fullmatch(expected):
        raise AssignmentDocumentError("教师端没有提供有效的 Markdown SHA-256 校验值。")
    actual = hashlib.sha256(raw).hexdigest()
    if actual != expected:
        raise AssignmentDocumentError("Markdown 完整性校验失败，文件可能未同步完整，请重新刷新。")

    filename = _safe_filename(assignment.get("source_filename"))
    root = Path(imports_dir)
    root.mkdir(parents=True, exist_ok=True)
    # 每次内容更新落到独立目录：旧版 MD 与学习记录不能被覆盖，
    # 同名新版也不应因为保护旧文件而永久无法同步。
    assignment_key = hashlib.sha256(str(assignment.get("assignment_id") or filename).encode("utf-8")).hexdigest()[:16]
    target = root / assignment_key / actual[:16] / filename
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        try:
            existing = target.read_bytes()
        except OSError as exc:
            raise AssignmentDocumentError("同名作业文件无法读取，请检查 user_data 文件夹权限。") from exc
        if existing != raw:
            raise AssignmentDocumentError(
                f"本机已有不同内容的同名文件“{filename}”，为保护原文件，本次没有覆盖。"
            )
        _mark_teacher_vetted(target, assignment, actual)
        return {"path": str(target), "created": False, "sha256": actual}

    temporary = target.with_suffix(target.suffix + ".tmp")
    try:
        temporary.write_bytes(raw)
        temporary.replace(target)
    except OSError as exc:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise AssignmentDocumentError("作业 Markdown 无法保存到 user_data，请检查磁盘权限和空间。") from exc
    _mark_teacher_vetted(target, assignment, actual)
    return {"path": str(target), "created": True, "sha256": actual}


# --- 教师下发成品的来源标记 -------------------------------------------------
# 教师 MD 库里的内容已经过结构校验 + 内容复核（见后端 md_library.py），评分块
# STUDYCHECK_EVAL_V1 已内嵌。学生端导入这种"成品"只需确定性拆卡，不该再送进
# Codex 重新做语义生成（大册会两次 300s 超时卡死，见 2026-11-19 真实链路测试）。
# 用 sidecar 记录来源与摘要；它不改动 MD 本身，因此不影响 source_sha256 校验。
# 用户自己拖进来的原始 MD 没有这个标记，仍走原有 Codex 流程，行为不变。
VETTED_SIDECAR_SUFFIX = ".studycheck-source.json"


def _mark_teacher_vetted(target: Path, assignment: dict[str, Any], sha256: str) -> None:
    """Record that this MD came from the vetted teacher library (best effort).

    The sidecar stores the content digest so a stale mark can never bless a
    different file. Failure to write is non-fatal: the import simply falls back
    to the legacy Codex path, which is correct (just slower) behaviour.
    """
    sidecar = target.with_name(target.name + VETTED_SIDECAR_SUFFIX)
    payload = {
        "origin": "teacher_vetted_library",
        "source_sha256": sha256,
        "assignment_id": str(assignment.get("assignment_id") or ""),
    }
    try:
        temporary = sidecar.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        temporary.replace(sidecar)
    except OSError:
        pass


def is_teacher_vetted(markdown_path: str | Path) -> bool:
    """True when a matching sidecar proves the MD is a teacher-vetted digest."""
    target = Path(markdown_path)
    sidecar = target.with_name(target.name + VETTED_SIDECAR_SUFFIX)
    if not sidecar.is_file():
        return False
    try:
        data = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(data, dict) or data.get("origin") != "teacher_vetted_library":
        return False
    marked = str(data.get("source_sha256") or "").lower()
    if not marked:
        return False
    try:
        actual = hashlib.sha256(target.read_bytes()).hexdigest()
    except OSError:
        return False
    return marked == actual


def _parse_datetime(value: object) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def assignment_display(assignment: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """Return deterministic ordering and a human-readable availability hint."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    opens_at = _parse_datetime(assignment.get("opens_at"))
    deadline = _parse_datetime(assignment.get("deadline_at"))
    priority = int(assignment.get("priority") or 0)
    label = str(assignment.get("priority_label") or ("紧急" if priority >= 100 else "普通"))
    if opens_at and now < opens_at:
        state = "upcoming"
        availability = f"尚未开放，将于 {opens_at.astimezone():%m-%d %H:%M} 开放"
    elif deadline and now > deadline:
        state = "closed"
        availability = f"已截止（{deadline.astimezone():%m-%d %H:%M}）"
    elif deadline:
        state = "open"
        availability = f"进行中，{deadline.astimezone():%m-%d %H:%M} 截止"
    else:
        state = "open"
        availability = "进行中，未设置截止时间"
    deadline_order = deadline.timestamp() if deadline else float("inf")
    return {
        "state": state,
        "availability": availability,
        "priority": priority,
        "priority_label": label,
        "sort_key": (-priority, deadline_order, str(assignment.get("title") or "")),
    }


def sorted_assignments(assignments: list[dict[str, Any]], now: datetime | None = None) -> list[dict[str, Any]]:
    return sorted(
        [item for item in assignments if isinstance(item, dict)],
        key=lambda item: assignment_display(item, now=now)["sort_key"],
    )
