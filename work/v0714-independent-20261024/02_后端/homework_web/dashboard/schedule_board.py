"""教师端课表汇总：名单覆盖率、未确认名单、空闲时间矩阵。

纯函数，不依赖 Django ORM：视图把名单和课表读出来后交给这里算，
这样规则可以脱离数据库单测，也方便以后给导出/排期复用。
"""

from __future__ import annotations

from typing import Any, Iterable

WEEKDAY_LABELS = {1: "周一", 2: "周二", 3: "周三", 4: "周四", 5: "周五", 6: "周六", 7: "周日"}
DEFAULT_DAY_START = 8
DEFAULT_DAY_END = 23
MIN_THRESHOLD = 30


def roster_key(school: str, name: str) -> tuple[str, str]:
    return (str(school or "").strip().casefold(), str(name or "").strip().casefold())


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


def week_active(weeks: dict[str, Any], week: int) -> bool:
    try:
        start = int(weeks.get("from") or 1)
        end = int(weeks.get("to") or 1)
    except (TypeError, ValueError):
        return True
    if week < start or week > end:
        return False
    parity = str(weeks.get("parity") or "all")
    if parity == "odd":
        return week % 2 == 1
    if parity == "even":
        return week % 2 == 0
    return True


def busy_blocks(payload: dict[str, Any], weekday: int, week: int = 1) -> list[tuple[int, int]]:
    """某天被课程或不可用时段占用的区间（已合并、已按周次过滤）。"""
    blocks: list[tuple[int, int]] = []
    for entry in (payload.get("entries") or []):
        if not isinstance(entry, dict):
            continue
        try:
            if int(entry.get("weekday") or 0) != weekday:
                continue
        except (TypeError, ValueError):
            continue
        weeks = entry.get("weeks") if isinstance(entry.get("weeks"), dict) else {}
        if weeks and not week_active(weeks, week):
            continue
        start, end = _clock_minutes(entry.get("start")), _clock_minutes(entry.get("end"))
        if start is None or end is None or end <= start:
            continue
        blocks.append((start, end))
    for block in (payload.get("unavailable") or []):
        if not isinstance(block, dict):
            continue
        try:
            if int(block.get("weekday") or 0) != weekday:
                continue
        except (TypeError, ValueError):
            continue
        start, end = _clock_minutes(block.get("start")), _clock_minutes(block.get("end"))
        if start is None or end is None or end <= start:
            continue
        blocks.append((start, end))
    blocks.sort()
    merged: list[tuple[int, int]] = []
    for start, end in blocks:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _entry_count(payload: dict[str, Any]) -> int:
    entries = payload.get("entries")
    return len(entries) if isinstance(entries, list) else 0


def _weekly_minutes(payload: dict[str, Any]) -> int:
    total = 0
    for entry in (payload.get("entries") or []):
        if not isinstance(entry, dict):
            continue
        start, end = _clock_minutes(entry.get("start")), _clock_minutes(entry.get("end"))
        if start is not None and end is not None and end > start:
            total += end - start
    return total


PREFERENCE_WEIGHT_LABELS = {
    "morning": "上午", "afternoon": "下午", "evening": "晚上",
    "weekend": "周末", "spread": "分散安排",
}


def preference_summary(payload: dict[str, Any] | None) -> dict[str, Any]:
    """把学生的偏好压成教师能一眼看懂的两段：一句原话 + 一句权重摘要。

    教师排期时要能回答「这个学生有什么特殊情况」，所以原话必须原样保留，
    不能被权重摘要替代——「周三下午有社团」这种信息权重里表达不出来。
    """
    source = payload if isinstance(payload, dict) else {}
    prefs = source.get("preferences") if isinstance(source.get("preferences"), dict) else {}
    raw_weights = prefs.get("weights") if isinstance(prefs.get("weights"), dict) else {}

    def clamp(value: Any) -> int:
        try:
            return max(0, min(5, int(value)))
        except (TypeError, ValueError):
            return 3

    parts: list[str] = []
    for key in ("morning", "afternoon", "evening"):
        value = clamp(raw_weights.get(key, 3))
        if value >= 4:
            parts.append(f"{PREFERENCE_WEIGHT_LABELS[key]}优先")
        elif value <= 1:
            parts.append(f"避开{PREFERENCE_WEIGHT_LABELS[key]}")
    weekend = clamp(raw_weights.get("weekend", 3))
    if weekend >= 4:
        parts.append("周末优先")
    elif weekend <= 1:
        parts.append("不占周末")
    spread = clamp(raw_weights.get("spread", 3))
    if spread >= 4:
        parts.append("每天少排")
    elif spread <= 2:
        parts.append("集中几天")
    note = str(prefs.get("notes") or "").strip()[:200]
    return {
        "note": note,
        "hint": " · ".join(parts) or "无特别偏好",
        "has_preference": bool(note or parts),
    }


def build_overview(roster: Iterable[dict[str, Any]], schedules: Iterable[dict[str, Any]], *,
                   week: int = 1, day_start: int = DEFAULT_DAY_START,
                   day_end: int = DEFAULT_DAY_END) -> dict[str, Any]:
    """roster 是「谁该有课表」，schedules 是云端已确认的课表。"""
    uploaded: dict[tuple[str, str], dict[str, Any]] = {}
    for item in schedules:
        uploaded[roster_key(item.get("school_name"), item.get("student_name"))] = item

    roster_rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for row in roster:
        key = roster_key(row.get("school_name"), row.get("student_name"))
        if key in seen:
            continue
        seen.add(key)
        record = uploaded.get(key)
        roster_rows.append({
            "student_name": str(row.get("student_name") or "").strip(),
            "school_name": str(row.get("school_name") or "").strip(),
            "board_count": int(row.get("board_count") or 1),
            "uploaded": bool(record),
            "revision": int((record or {}).get("revision") or 0),
            "confirmed_at": (record or {}).get("confirmed_at") or "",
            "entry_count": _entry_count((record or {}).get("payload") or {}) if record else 0,
            "weekly_minutes": _weekly_minutes((record or {}).get("payload") or {}) if record else 0,
            "preference": preference_summary((record or {}).get("payload") or {}) if record else None,
        })

    # 上传了但不在名单里的人也要显示，不能悄悄吞掉。
    extras = [
        {
            "student_name": str(item.get("student_name") or ""),
            "school_name": str(item.get("school_name") or ""),
            "revision": int(item.get("revision") or 0),
            "confirmed_at": item.get("confirmed_at") or "",
            "entry_count": _entry_count(item.get("payload") or {}),
            "weekly_minutes": _weekly_minutes(item.get("payload") or {}),
            "preference": preference_summary(item.get("payload") or {}),
        }
        for key, item in uploaded.items() if key not in seen
    ]
    extras.sort(key=lambda row: (row["school_name"], row["student_name"]))

    confirmed_payloads = list(uploaded.items())
    # 每个学生每天只算一次占用区间，避免 15 个时段重复算。
    busy_by_student = [
        (str(item.get("student_name") or ""), {weekday: busy_blocks(item.get("payload") or {}, weekday, week)
                                               for weekday in range(1, 8)})
        for _key, item in confirmed_payloads
    ]
    matrix: list[dict[str, Any]] = []
    for weekday in range(1, 8):
        hours: list[dict[str, Any]] = []
        for hour in range(day_start, day_end):
            slot_start, slot_end = hour * 60, (hour + 1) * 60
            busy_names = [
                name for name, per_day in busy_by_student
                if any(start < slot_end and slot_start < end for start, end in per_day[weekday])
            ]
            hours.append({
                "hour": hour,
                "label": f"{hour:02d}:00",
                "busy": len(busy_names),
                "free": max(0, len(busy_by_student) - len(busy_names)),
                "ratio": round(len(busy_names) / len(busy_by_student), 2) if busy_by_student else 0.0,
                "busy_names": busy_names[:6],
            })
        matrix.append({
            "weekday": weekday,
            "label": WEEKDAY_LABELS[weekday],
            "hours": hours,
        })

    total = len(roster_rows)
    uploaded_in_roster = sum(1 for row in roster_rows if row["uploaded"])
    return {
        "week": week,
        "total": total,
        "uploaded": uploaded_in_roster,
        "rate": round(uploaded_in_roster / total * 100, 1) if total else 0.0,
        "unconfirmed": [row for row in roster_rows if not row["uploaded"]],
        "confirmed": [row for row in roster_rows if row["uploaded"]],
        "extras": extras,
        "matrix": matrix,
        "day_start": day_start,
        "day_end": day_end,
    }


def export_rows(schedules: Iterable[dict[str, Any]]) -> list[list[str]]:
    rows = [["学校", "姓名", "修订", "确认时间", "课程数", "周课时(分钟)", "偏好摘要", "偏好描述", "来源"]]
    for item in sorted(schedules, key=lambda value: (value.get("school_name") or "", value.get("student_name") or "")):
        payload = item.get("payload") or {}
        rows.append([
            str(item.get("school_name") or ""),
            str(item.get("student_name") or ""),
            str(int(item.get("revision") or 0)),
            str(item.get("confirmed_at") or ""),
            str(_entry_count(payload)),
            str(_weekly_minutes(payload)),
            preference_summary(payload)["hint"],
            preference_summary(payload)["note"],
            str(item.get("source") or ""),
        ])
    return rows


def to_csv(rows: list[list[str]]) -> str:
    def escape(value: str) -> str:
        if any(char in value for char in (",", '"', "\n")):
            return '"' + value.replace('"', '""') + '"'
        return value
    return "\n".join(",".join(escape(cell) for cell in row) for row in rows) + "\n"
