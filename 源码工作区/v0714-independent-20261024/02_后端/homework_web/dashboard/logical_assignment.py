"""One logical assignment per normalized title.

The same homework can arrive under several ``assignment_key`` values: students
who import their own course MD, retries, and renamed files all produce distinct
keys for one visible title.  Selecting by raw key then makes the same homework
appear many times in the teacher drop-downs.

This module centralizes the rule already used by the grading queue so every
teacher surface groups the same work once:

* a title backed by exactly one key keeps that raw key (backwards compatible);
* a title backed by several keys gets a stable ``name:<sha256(title)>`` key.

Only grouping is affected.  Raw review rows are never rewritten.
"""

from __future__ import annotations

import hashlib
from typing import Any, Iterable

LOGICAL_PREFIX = "name:"


def title_of(record: Any) -> str:
    return str(
        getattr(record, "assignment_name", "")
        or getattr(record, "assignment_key", "")
        or ""
    ).strip()


def title_digest(title: str) -> str:
    return hashlib.sha256(str(title or "").strip().encode("utf-8")).hexdigest()


def logical_key(title: str, keys: Iterable[str]) -> str:
    real = {str(key).strip() for key in keys if str(key or "").strip()}
    if len(real) == 1:
        return next(iter(real))
    return LOGICAL_PREFIX + title_digest(title)


def group_by_title(records: Iterable[Any]) -> dict[str, dict]:
    """Group review records by normalized title.

    Returns ``{title: {"keys": set, "records": [...], "schools": set}}``.
    """
    labels: dict[str, dict] = {}
    for record in records:
        title = title_of(record)
        if not title:
            continue
        entry = labels.setdefault(title, {"keys": set(), "records": [], "schools": set()})
        key = str(getattr(record, "assignment_key", "") or "").strip()
        if key:
            entry["keys"].add(key)
        school = str(getattr(record, "school_name", "") or "").strip()
        if school:
            entry["schools"].add(school)
        entry["records"].append(record)
    return labels


def matches(record: Any, selected: str) -> bool:
    """True when a record belongs to the selected logical assignment."""
    value = str(selected or "").strip()
    if not value:
        return True
    if value.startswith(LOGICAL_PREFIX):
        return title_digest(title_of(record)) == value[len(LOGICAL_PREFIX):]
    return str(getattr(record, "assignment_key", "") or "").strip() == value


def resolve(labels: dict[str, dict], selected: str):
    """Map a selection (logical key or raw key) back to ``(title, entry)``."""
    value = str(selected or "").strip()
    if not value:
        return None
    if value.startswith(LOGICAL_PREFIX):
        digest = value[len(LOGICAL_PREFIX):]
        for title, entry in labels.items():
            if title_digest(title) == digest:
                return title, entry
        return None
    for title, entry in labels.items():
        if value in entry["keys"]:
            return title, entry
    return None
