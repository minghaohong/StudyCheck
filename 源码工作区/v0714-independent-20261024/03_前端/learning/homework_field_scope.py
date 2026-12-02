from __future__ import annotations

from pathlib import Path
from typing import Any

from learning import video_items
from storage import runtime_utils

GENERIC_SCOPE = "__generic__"


def fields_for_video(fields: list[dict[str, Any]], video_url: str) -> list[dict[str, Any]]:
    """Keep legacy course-wide fields, but isolate fields owned by archive cards."""
    return [field for field in fields if not field.get("video_url") or str(field.get("video_url")) == video_url]


def _line_day_scope(markdown_text: str, default_day_key: str) -> list[tuple[str, bool]]:
    """Map every markdown line to ``(学习日, 是否已经进入学习日小节)``."""
    current = default_day_key or "day01"
    in_section = False
    mapping: list[tuple[str, bool]] = []
    for line in markdown_text.splitlines():
        detected = video_items.detect_day_from_line(line)
        if detected:
            current = detected[0]
            in_section = True
        mapping.append((current, in_section))
    return mapping


def _line_day_keys(markdown_text: str, default_day_key: str) -> list[str]:
    """Map every markdown line to the learning day it belongs to."""
    return [day_key for day_key, _ in _line_day_scope(markdown_text, default_day_key)]


def resolve_field_days(
    markdown_text: str,
    fields: list[dict[str, Any]],
    default_day_key: str = "day01",
) -> dict[str, set[str]]:
    """Infer which learning day(s) each homework field belongs to.

    The generated task config stores ``homework_fields`` as one flat, course-level
    list. Submitting a single day therefore used to require answers for every
    question of the whole course. This helper re-reads the markdown, tracks the
    "current day" line by line, and attaches each field to the day where its
    ``source_text`` appears.

    A field carrying an explicit ``day_key`` (written by the task-config
    generator) is trusted first, because that value was resolved from the exact
    line the question came from. A field whose source text cannot be located (or
    appears in several days) is reported with all matched day keys; if nothing
    matches, it is treated as a generic field and stays required for every day.
    """
    scope: dict[str, set[str]] = {}
    if not fields:
        return scope

    line_scope = _line_day_scope(markdown_text, default_day_key) if markdown_text else []
    compact_lines = [runtime_utils.compact_text_for_match(line) for line in markdown_text.splitlines()]

    for field in fields:
        key = str(field.get("key") or "").strip()
        if not key:
            continue
        declared_day = str(field.get("day_key") or "").strip()
        if declared_day and declared_day != video_items.LEARNING_ALL_DAYS_KEY:
            scope[key] = {declared_day}
            continue
        source_text = str(field.get("source_text") or field.get("label") or "").strip()
        compact_source = runtime_utils.compact_text_for_match(source_text)
        if len(compact_source) < 4:
            scope[key] = set()
            continue
        before_heading: set[str] = set()
        after_heading: set[str] = set()
        for index, compact_line in enumerate(compact_lines):
            if not compact_source or compact_source not in compact_line:
                continue
            day_key, in_section = line_scope[index]
            if in_section:
                after_heading.add(day_key)
            else:
                before_heading.add(day_key)
        # md 常在开头先列一份「题目清单」，那一段不属于任何学习日；只要题目在某个
        # 学习日小节里出现过，就以小节为准，否则才退回开头的匹配结果。
        scope[key] = after_heading or before_heading
    return scope


def fields_for_day(
    fields: list[dict[str, Any]],
    day_key: str,
    field_days: dict[str, set[str]] | None,
) -> list[dict[str, Any]]:
    """Filter the course-level field list down to the fields owned by ``day_key``."""
    if not field_days:
        return list(fields)
    selected: list[dict[str, Any]] = []
    for field in fields:
        key = str(field.get("key") or "").strip()
        if not key:
            selected.append(field)
            continue
        owners = field_days.get(key)
        if not owners or day_key in owners:
            # No owner information -> keep the field (generic / cannot prove exclusion).
            selected.append(field)
    return selected


def scope_report(
    fields: list[dict[str, Any]],
    field_days: dict[str, set[str]] | None,
) -> list[dict[str, Any]]:
    """Human-readable scope table used by the UI and the submission document."""
    report: list[dict[str, Any]] = []
    for field in fields:
        key = str(field.get("key") or "").strip()
        owners = sorted(field_days.get(key, set())) if field_days else []
        report.append(
            {
                "key": key,
                "label": str(field.get("label") or key),
                "days": owners,
                "generic": not owners,
            }
        )
    return report


def generic_fields(
    fields: list[dict[str, Any]],
    field_days: dict[str, set[str]] | None,
) -> list[dict[str, Any]]:
    """Fields that could not be tied to a learning day (required on every day).

    A large generic list usually means the day headings in the md were not
    recognised — the classic cause of "必须所有天数一起交". Exposing the count lets
    the UI warn the student instead of silently demanding every question.
    """
    if not field_days:
        return list(fields)
    result: list[dict[str, Any]] = []
    for field in fields:
        key = str(field.get("key") or "").strip()
        if key and field_days.get(key):
            continue
        result.append(field)
    return result


_SCOPE_CACHE: dict[tuple[str, float, int, str], dict[str, set[str]]] = {}


def resolve_field_days_cached(
    markdown_path: Path | str | None,
    fields: list[dict[str, Any]],
    default_day_key: str = "day01",
) -> dict[str, set[str]]:
    """Cached variant of :func:`resolve_field_days`.

    ``homework_form`` is called every time the dialog opens, and resolving the
    scope re-reads the markdown. Keying the cache on path + mtime + size keeps it
    correct after the file changes while avoiding repeated parsing. The default
    day key is part of the cache key: it decides where lines *before* the first
    day heading belong, so reusing one day's result for another day silently
    changes which questions a day requires.
    """
    path = Path(markdown_path) if markdown_path else None
    default_key = str(default_day_key or "day01")
    try:
        stat = path.stat()  # type: ignore[union-attr]
        key = (str(path), stat.st_mtime, stat.st_size, default_key)
    except Exception:
        return resolve_field_days(read_markdown_text(path), fields, default_key)
    if key not in _SCOPE_CACHE:
        _SCOPE_CACHE[key] = resolve_field_days(read_markdown_text(path), fields, default_key)
        if len(_SCOPE_CACHE) > 32:
            _SCOPE_CACHE.clear()
    return _SCOPE_CACHE[key]


def read_markdown_text(markdown_path: Path | str | None) -> str:
    if not markdown_path:
        return ""
    try:
        return runtime_utils.read_text_smart(Path(markdown_path))
    except Exception:
        return ""
