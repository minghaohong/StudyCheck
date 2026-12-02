# -*- coding: utf-8 -*-
"""Refresh entry point for teacher-delivered assignment rules.

Tries the live service first; on any failure it degrades gracefully to the last
cached rule set (so the desktop keeps working offline). Never raises — returns a
structured result dict the UI can render.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any


def default_base_url() -> str:
    try:
        from workflows import runtime_context

        url = str(runtime_context.load_config().backend_base_url or "").strip().rstrip("/")
        # Caddy exposes teacher-published assignments below
        # /studycheck-api/api/assignments while other /studycheck-api traffic
        # continues to the receiver. Keep the configured public prefix so the
        # same client URL works outside the server as well as in tests.
        return url
    except Exception:
        return ""


def default_cache_path() -> Path | None:
    try:
        from workflows import runtime_context

        return Path(runtime_context.DATA_DIR) / "assignment_rules_cache.json"
    except Exception:
        return None


def refresh_assignment_rules(
    base_url: str | None = None,
    student_id: str | None = None,
    cache_path: str | Path | None = None,
    school_name: str | None = None,
) -> dict[str, Any]:
    from learning.assignment_client import (
        AssignmentCacheMissing,
        AssignmentClient,
        AssignmentClientError,
    )

    base_url = str(base_url or default_base_url() or "").strip()
    student_id = str(student_id or "").strip()
    school_name = str(school_name or "").strip()
    resolved_cache = Path(cache_path) if cache_path else default_cache_path()

    result: dict[str, Any] = {
        "ok": False,
        "source": "none",          # live | cache | none
        "assignments": [],
        "task_version": None,
        "rubric_version": None,
        "fetched_at": None,
        "error": None,
    }

    if not base_url or not student_id:
        result["error"] = "未配置作业服务地址或学生编号。"
    else:
        client = AssignmentClient(base_url, student_id, cache_path=resolved_cache, school_name=school_name)
        try:
            payload = client.refresh_cache()
            result.update(
                ok=True,
                source="live",
                assignments=payload.get("assignments") or [],
                task_version=payload.get("task_version"),
                rubric_version=payload.get("rubric_version"),
                fetched_at=payload.get("fetched_at"),
            )
            return result
        except AssignmentClientError as exc:
            result["error"] = exc.message or exc.code or "作业同步失败。"
        except Exception as exc:  # never let the UI crash on a sync failure
            # 空 message 的异常（如裸 TimeoutError）也要给出可读文案，
            # 否则界面上只剩兜底的「同步失败」。
            result["error"] = str(exc) or type(exc).__name__ or "作业同步失败。"

    # Live failed (or not configured): fall back to the last good cache.
    try:
        client = AssignmentClient(base_url, student_id, cache_path=resolved_cache, school_name=school_name)
        payload = client.read_cache()
        result.update(
            source="cache",
            assignments=payload.get("assignments") or [],
            task_version=payload.get("task_version"),
            rubric_version=payload.get("rubric_version"),
            fetched_at=payload.get("fetched_at"),
        )
    except AssignmentCacheMissing:
        pass
    except Exception:
        pass

    return result


def cached_rule_for_assignment(assignment_name: str) -> dict[str, Any]:
    """Return the cached published rule matching the current local task name."""
    name = str(assignment_name or "").strip().casefold()
    cache_path = default_cache_path()
    if not name or cache_path is None:
        return {}
    try:
        from learning.assignment_client import AssignmentClient

        payload = AssignmentClient("", "", cache_path=cache_path).read_cache()
    except Exception:
        return {}
    assignments = payload.get("assignments") if isinstance(payload, dict) else []
    for rule in assignments if isinstance(assignments, list) else []:
        if not isinstance(rule, dict):
            continue
        title = str(rule.get("title") or "").strip().casefold()
        if title == name:
            return rule
    return {}


def sync_assignment_documents(
    assignments: list[dict[str, Any]],
    imports_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Persist verified teacher Markdown and return per-assignment outcomes."""
    from learning.assignment_delivery import (
        AssignmentDocumentError,
        save_assignment_markdown,
        sorted_assignments,
    )
    if imports_dir is None:
        from storage import path_context

        imports_dir = Path(path_context.IMPORTS_DIR) / "teacher_assignments"
    saved: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for assignment in sorted_assignments(assignments):
        title = str(assignment.get("title") or assignment.get("assignment_id") or "未命名作业")
        if not assignment.get("source_markdown"):
            errors.append({"title": title, "error": "老师尚未上传 Markdown 原文。"})
            continue
        try:
            outcome = save_assignment_markdown(assignment, imports_dir)
            saved.append({"title": title, "assignment": assignment, **outcome})
        except AssignmentDocumentError as exc:
            errors.append({"title": title, "error": str(exc)})
    return {"ok": bool(saved) and not errors, "saved": saved, "errors": errors}
