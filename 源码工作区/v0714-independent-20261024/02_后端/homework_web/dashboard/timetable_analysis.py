# -*- coding: utf-8 -*-
"""学生课表分析（0.15.0 课表分析 + 智能排档）：纯函数，不碰 ORM/DB/网络。

口径与客户端 03_前端/services/schedule_model.py 同义：
- 冲突 = 同星期、周次有交集、时间重叠（conflict_pairs）；
- 空闲 = preferences earliest–latest 减去 busy_blocks（课程 + 不可用时段，
  单双周/周次过滤只在 busy_blocks 里做一次，不重复实现）；
- 周次 = semester.start_date + today（semester_week_index），无开始日按第 1 周。

服务端只做分析：导入的校验与存储在 schedule_store，排期在 schedule_planner。
分析层对坏条目只做防御性跳过，不让整个分析 500。
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .schedule_board import WEEKDAY_LABELS, busy_blocks

DEFAULT_EARLIEST = "08:00"
DEFAULT_LATEST = "22:30"
DEFAULT_SEMESTER_WEEKS = 18


def _clock_minutes(value: Any) -> int | None:
    text = str(value or "").strip()
    parts = text.split(":")
    if len(parts) != 2:
        return None
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        return None
    return hour * 60 + minute


def _hhmm(minutes: int) -> str:
    total = max(0, min(24 * 60, int(minutes)))
    return "%02d:%02d" % (total // 60, total % 60)


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _parse_date(value: Any) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _semester(payload: dict[str, Any]) -> dict[str, Any]:
    semester = payload.get("semester") if isinstance(payload, dict) else None
    return semester if isinstance(semester, dict) else {}


def _semester_weeks(payload: dict[str, Any]) -> int:
    weeks = _as_int(_semester(payload).get("weeks"), DEFAULT_SEMESTER_WEEKS)
    return max(1, min(60, weeks))


def _norm_weeks(raw: Any, semester_weeks: int) -> dict[str, Any]:
    """周次归一化：缺 weeks 视为全学期都上（与 busy_blocks 的空 dict 口径一致）。"""
    weeks = raw if isinstance(raw, dict) else {}
    start = _as_int(weeks.get("from"), 1)
    end = _as_int(weeks.get("to"), semester_weeks)
    parity = str(weeks.get("parity") or "all").strip().lower()
    if parity not in {"all", "odd", "even"}:
        parity = "all"
    return {"from": max(1, start), "to": max(1, end), "parity": parity}


def _weeks_overlap(left: dict[str, Any], right: dict[str, Any]) -> bool:
    if left["to"] < right["from"] or right["to"] < left["from"]:
        return False
    if left["parity"] == "odd" and right["parity"] == "even":
        return False
    if left["parity"] == "even" and right["parity"] == "odd":
        return False
    return True


def _week_active(weeks: dict[str, Any], week: int) -> bool:
    if week < weeks["from"] or week > weeks["to"]:
        return False
    if weeks["parity"] == "odd":
        return week % 2 == 1
    if weeks["parity"] == "even":
        return week % 2 == 0
    return True


def _week_label(weeks: dict[str, Any]) -> str:
    parity = {"all": "", "odd": " 单周", "even": " 双周"}.get(weeks.get("parity"), "")
    return "第%s–%s周%s" % (weeks.get("from"), weeks.get("to"), parity)


def _preferences(payload: dict[str, Any]) -> dict[str, Any]:
    prefs = payload.get("preferences") if isinstance(payload, dict) else None
    prefs = prefs if isinstance(prefs, dict) else {}
    earliest = _clock_minutes(prefs.get("earliest"))
    latest = _clock_minutes(prefs.get("latest"))
    if earliest is None:
        earliest = _clock_minutes(DEFAULT_EARLIEST) or 8 * 60
    if latest is None:
        latest = _clock_minutes(DEFAULT_LATEST) or 22 * 60 + 30
    if latest <= earliest:
        earliest, latest = 8 * 60, 22 * 60 + 30
    weekend_ok = prefs.get("weekend_ok")
    if not isinstance(weekend_ok, bool):
        weekend_ok = str(weekend_ok).strip().lower() not in {"0", "false", "no", "off", "否"} if weekend_ok is not None else True
    return {"earliest": earliest, "latest": latest, "weekend_ok": weekend_ok}


def _iter_entries(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """归一化后的课程条目（坏条目跳过）；unavailable 不在这里出现。"""
    if not isinstance(payload, dict):
        return []
    semester_weeks = _semester_weeks(payload)
    entries: list[dict[str, Any]] = []
    for raw in payload.get("entries") or []:
        if not isinstance(raw, dict):
            continue
        course = str(raw.get("course") or "").strip()
        if not course:
            continue
        try:
            weekday = int(raw.get("weekday"))
        except (TypeError, ValueError):
            continue
        if not 1 <= weekday <= 7:
            continue
        start = _clock_minutes(raw.get("start"))
        end = _clock_minutes(raw.get("end"))
        if start is None or end is None or end <= start:
            continue
        entries.append({
            "course": course,
            "weekday": weekday,
            "start": start,
            "end": end,
            "location": str(raw.get("location") or "").strip(),
            "weeks": _norm_weeks(raw.get("weeks"), semester_weeks),
        })
    return entries


def semester_week_index(payload: dict[str, Any], today: date | None = None) -> int:
    """今天属于第几周；没填开学日期时按第 1 周处理（与客户端同义）。"""
    data = payload if isinstance(payload, dict) else {}
    start = _parse_date(_semester(data).get("start_date"))
    if start is None:
        return 1
    current = today or date.today()
    delta = (current - start).days
    if delta < 0:
        return 1
    return min(_semester_weeks(data), delta // 7 + 1)


def free_intervals(payload: dict[str, Any], weekday: int, week: int = 1, *,
                   min_minutes: int = 1) -> list[tuple[int, int]]:
    """某天在 preferences 最早–最晚窗口内的空闲区间（分钟数二元组）。

    weekend_ok=False 时周六日返回空；min_minutes 以下的碎空隙不过滤时
    由调用方决定（缺省不过滤，分析层要如实展示全部空闲）。
    """
    prefs = _preferences(payload)
    if weekday >= 6 and not prefs["weekend_ok"]:
        return []
    busy = busy_blocks(payload, weekday, week)
    earliest, latest = prefs["earliest"], prefs["latest"]
    free: list[tuple[int, int]] = []
    cursor = earliest
    for start, end in busy:
        if end <= cursor:
            continue
        if start >= latest:
            break
        if start > cursor:
            free.append((cursor, min(start, latest)))
        cursor = max(cursor, end)
        if cursor >= latest:
            break
    if cursor < latest:
        free.append((cursor, latest))
    return [(start, end) for start, end in free if end - start >= max(1, min_minutes)]


def conflict_pairs(payload: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """同一星期、周次有交集、时间重叠的课程对（与客户端 conflict_pairs 同义）。"""
    entries = _iter_entries(payload)
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for index, left in enumerate(entries):
        for right in entries[index + 1:]:
            if right["weekday"] != left["weekday"]:
                continue
            if right["start"] >= left["end"] or left["start"] >= right["end"]:
                continue
            if not _weeks_overlap(left["weeks"], right["weeks"]):
                continue
            pairs.append((left, right))
    return pairs


def analyze_timetable(payload: dict[str, Any], *, week: int | None = None,
                      today: date | None = None) -> dict[str, Any]:
    """课表分析：空闲时段、时间冲突、每周学时分布，一次给全。

    week 未给时按 semester_week_index 算；夹到 1–semester.weeks。
    payload 不是 dict 或没有可用条目时返回空分析，不抛错（调用方按
    has_timetable=False 处理，而不是把“没课表”当成 500）。
    """
    data = payload if isinstance(payload, dict) else {}
    semester_weeks = _semester_weeks(data)
    if week is None:
        week = semester_week_index(data, today)
    week = max(1, min(semester_weeks, _as_int(week, 1)))
    prefs = _preferences(data)
    entries = _iter_entries(data)

    days: list[dict[str, Any]] = []
    for weekday in range(1, 8):
        day_entries = [entry for entry in entries
                       if entry["weekday"] == weekday and _week_active(entry["weeks"], week)]
        busy_merged = busy_blocks(data, weekday, week)
        busy_minutes = sum(end - start for start, end in busy_merged)
        free = free_intervals(data, weekday, week, min_minutes=1)
        unavailable: list[dict[str, Any]] = []
        for raw in data.get("unavailable") or []:
            if not isinstance(raw, dict):
                continue
            try:
                if int(raw.get("weekday")) != weekday:
                    continue
            except (TypeError, ValueError):
                continue
            start = _clock_minutes(raw.get("start"))
            end = _clock_minutes(raw.get("end"))
            if start is None or end is None or end <= start:
                continue
            unavailable.append({"start": _hhmm(start), "end": _hhmm(end),
                                "minutes": end - start})
        days.append({
            "weekday": weekday,
            "weekday_label": WEEKDAY_LABELS.get(weekday, ""),
            "classes": [{
                "course": entry["course"],
                "start": _hhmm(entry["start"]),
                "end": _hhmm(entry["end"]),
                "minutes": entry["end"] - entry["start"],
                "location": entry["location"],
                "weeks_label": _week_label(entry["weeks"]),
            } for entry in sorted(day_entries, key=lambda item: (item["start"], item["course"]))],
            "unavailable": unavailable,
            "free": [{
                "start": _hhmm(start), "end": _hhmm(end), "minutes": end - start,
            } for start, end in free],
            "busy_minutes": busy_minutes,
            "free_minutes": sum(end - start for start, end in free),
        })

    conflicts: list[dict[str, Any]] = []
    for left, right in conflict_pairs(data):
        start = max(left["start"], right["start"])
        end = min(left["end"], right["end"])
        conflicts.append({
            "course_a": left["course"],
            "course_b": right["course"],
            "weekday": left["weekday"],
            "weekday_label": WEEKDAY_LABELS.get(left["weekday"], ""),
            "start": _hhmm(start),
            "end": _hhmm(end),
            "weeks_a": _week_label(left["weeks"]),
            "weeks_b": _week_label(right["weeks"]),
            "message": "%s（%s %s–%s）与 %s（%s–%s）时间重叠。" % (
                left["course"], WEEKDAY_LABELS.get(left["weekday"], ""),
                _hhmm(left["start"]), _hhmm(left["end"]),
                right["course"], _hhmm(right["start"]), _hhmm(right["end"])),
        })

    courses: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if not _week_active(entry["weeks"], week):
            continue
        item = courses.setdefault(entry["course"], {
            "course": entry["course"], "weekdays": set(), "weekly_minutes": 0,
        })
        item["weekdays"].add(entry["weekday"])
        item["weekly_minutes"] += entry["end"] - entry["start"]
    course_list = [{
        "course": item["course"],
        "weekdays": sorted(item["weekdays"]),
        "weekly_minutes": item["weekly_minutes"],
    } for item in sorted(courses.values(), key=lambda value: value["course"])]

    issues: list[dict[str, Any]] = []
    for entry in entries:
        weeks = entry["weeks"]
        if weeks["to"] > semester_weeks or weeks["from"] < 1:
            issues.append({
                "level": "warning", "code": "WEEK_RANGE_OUTSIDE_SEMESTER",
                "message": "%s 的周次 %s–%s 超出学期 %s 周。" % (
                    entry["course"], weeks["from"], weeks["to"], semester_weeks),
            })
    for conflict in conflicts:
        issues.append({"level": "warning", "code": "TIME_CONFLICT",
                       "message": conflict["message"]})

    weekly_class_minutes = sum(item["weekly_minutes"] for item in course_list)
    free_minutes_total = sum(day["free_minutes"] for day in days)
    busiest = max(days, key=lambda day: (day["busy_minutes"], -day["weekday"]))
    freest = max(days, key=lambda day: (day["free_minutes"], -day["weekday"]))
    return {
        "week": week,
        "semester_weeks": semester_weeks,
        "days": days,
        "conflicts": conflicts,
        "courses": course_list,
        "weekly_class_minutes": weekly_class_minutes,
        "free_minutes_total": free_minutes_total,
        "busiest_day": {"weekday": busiest["weekday"],
                        "weekday_label": busiest["weekday_label"],
                        "busy_minutes": busiest["busy_minutes"]},
        "freest_day": {"weekday": freest["weekday"],
                       "weekday_label": freest["weekday_label"],
                       "free_minutes": freest["free_minutes"]},
        "issues": issues,
        "preferences": {
            "earliest": _hhmm(prefs["earliest"]),
            "latest": _hhmm(prefs["latest"]),
            "weekend_ok": prefs["weekend_ok"],
        },
    }
