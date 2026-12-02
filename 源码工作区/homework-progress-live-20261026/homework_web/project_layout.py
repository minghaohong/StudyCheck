"""Locate sibling StudyCheck components in source and classified handoff layouts."""

from __future__ import annotations

import os
from pathlib import Path


WEB_ROOT = Path(__file__).resolve().parent


def client_source_dir(*, required: bool = True) -> Path:
    """Return the desktop client source directory without assuming one package layout."""
    configured = os.environ.get("STUDYCHECK_CLIENT_SOURCE_DIR", "").strip()
    candidates = []
    if configured:
        candidates.append(Path(configured).expanduser())
    candidates.extend(
        (
            WEB_ROOT.parents[1] / "debug",       # source/cloud_services + source/debug
            WEB_ROOT.parents[1] / "03_前端",     # 02_后端 + 03_前端 handoff package
        )
    )
    for candidate in candidates:
        resolved = candidate.resolve()
        if (resolved / "VERSION").is_file() and (resolved / "learning").is_dir():
            return resolved
    if required:
        checked = ", ".join(str(path) for path in candidates)
        raise FileNotFoundError(f"找不到 StudyCheck 学生端源码目录；已检查：{checked}")
    return candidates[0].resolve()
