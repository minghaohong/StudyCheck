"""One logical assignment per normalized title.

The same homework can arrive under several ``assignment_key`` values: students
who import their own course MD, retries, and renamed files all produce distinct
keys for one visible title.  Selecting by raw key then makes the same homework
appear many times in the teacher drop-downs.

This module centralizes the rule already used by the grading queue so every
teacher surface groups the same work once:

* grouping is by ``assignment_names.normalize_assignment_name``: names that
  share a content hash (``...-298ab982db`` vs ``..._3_-298ab982db``) or differ
  only by a copy marker are one assignment, even when the raw titles differ
  (``Codex第4周_学生版-32b7642a29`` vs
  ``第4周_Codex产品经理逐视频作业_学生版-32b7642a29``);
* the display title is the most frequent raw title in the group (the one
  students actually use; ties fall back to the shortest spelling);
* a title backed by exactly one key keeps that raw key (backwards compatible);
* a title backed by several keys gets a stable ``name:<sha256(norm)>`` key.

Only grouping is affected.  Raw review rows are never rewritten.
"""

from __future__ import annotations

import hashlib
from typing import Any, Iterable

from . import assignment_names

LOGICAL_PREFIX = "name:"


def title_of(record: Any) -> str:
    return str(
        getattr(record, "assignment_name", "")
        or getattr(record, "assignment_key", "")
        or ""
    ).strip()


def _norm(title: str) -> str:
    return assignment_names.normalize_assignment_name(title)


def title_digest(title: str) -> str:
    """Digest of a title's normalized key (not the raw string).

    Two raw spellings of the same work share one digest; old
    ``name:<sha256(raw title)>`` keys are still accepted by :func:`resolve`
    and :func:`matches` as a fallback.
    """
    return hashlib.sha256(_norm(title).encode("utf-8")).hexdigest()


def _display_title(titles: Iterable[str], counts=None) -> str:
    if counts is None:
        counts = {}
    return assignment_names.pick_display_title(
        {title: counts.get(title, 0) for title in titles})


def logical_key(title: str, keys: Iterable[str]) -> str:
    real = {str(key).strip() for key in keys if str(key or "").strip()}
    if len(real) == 1:
        return next(iter(real))
    return LOGICAL_PREFIX + title_digest(title)


def group_by_title(records: Iterable[Any]) -> dict[str, dict]:
    """Group review records by normalized title.

    Returns ``{display_title: {"keys": set, "records": [...], "schools": set}}``.
    """
    grouped: dict[str, dict] = {}
    for record in records:
        title = title_of(record)
        if not title:
            continue
        entry = grouped.setdefault(_norm(title), {
            "titles": set(), "counts": {}, "keys": set(), "records": [], "schools": set()})
        entry["titles"].add(title)
        entry["counts"][title] = entry["counts"].get(title, 0) + 1
        key = str(getattr(record, "assignment_key", "") or "").strip()
        if key:
            entry["keys"].add(key)
        school = str(getattr(record, "school_name", "") or "").strip()
        if school:
            entry["schools"].add(school)
        entry["records"].append(record)
    labels: dict[str, dict] = {}
    for norm_key, entry in grouped.items():
        display = _display_title(entry["titles"], entry["counts"])
        labels[display] = {"keys": entry["keys"], "records": entry["records"],
                           "schools": entry["schools"],
                           "titles": sorted(entry["titles"])}
    return labels


def matches(record: Any, selected: str) -> bool:
    """True when a record belongs to the selected logical assignment.

    Per-record predicate: an old raw-title key (sha256 of a raw variant
    title) is accepted only when it was minted from this record's own
    title. Cross-variant old keys resolve at group level via resolve()
    (grading.py resolves first, then filters by entry membership).
    """
    value = str(selected or "").strip()
    if not value:
        return True
    if value.startswith(LOGICAL_PREFIX):
        digest = value[len(LOGICAL_PREFIX):]
        title = title_of(record)
        if title_digest(title) == digest:
            return True
        # Old keys were sha256 of the raw title; accept them too.
        return hashlib.sha256(title.encode("utf-8")).hexdigest() == digest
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
        # Old keys were sha256 of a raw variant title; labels keep all variants.
        for title, entry in labels.items():
            for variant in entry.get("titles", [title]):
                if hashlib.sha256(str(variant).encode("utf-8")).hexdigest() == digest:
                    return title, entry
        return None
    for title, entry in labels.items():
        if value in entry["keys"]:
            return title, entry
    return None
