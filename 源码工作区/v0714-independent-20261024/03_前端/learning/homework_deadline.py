from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

DEFAULT_WARN_HOURS = 24

_DEADLINE_KEYS = ("截止时间", "提交截止", "截止日期", "截止", "deadline", "due date", "due")
_ISO_DATE = r"(\d{4})[-/年.](\d{1,2})[-/月.](\d{1,2})"
_TIME = r"(?:[^\d]{0,4}(\d{1,2}):(\d{2})(?::(\d{2}))?)?"
_DATE_RE = re.compile(_ISO_DATE + r"日?" + _TIME)
_LOOSE_TIME_RE = re.compile(r"(\d{1,2}):(\d{2})")


def _clean_line(line: str) -> str:
    return re.sub(r"^[#>\-\*\s\.。．、)\(]+", "", line.strip())


def extract_deadline(markdown_text: str) -> dict[str, Any]:
    """Parse the homework deadline from the task markdown.

    Returns a disabled payload when the markdown does not state one. The field is
    optional: courses without a deadline keep the previous behaviour.
    """
    result: dict[str, Any] = {
        "enabled": False,
        "source_text": "",
        "deadline_iso": "",
        "deadline_text": "",
        "warn_hours": DEFAULT_WARN_HOURS,
    }
    if not markdown_text:
        return result

    for raw_line in markdown_text.splitlines():
        line = _clean_line(raw_line)
        if not line:
            continue
        lowered = line.lower()
        if not any(key in lowered or key in line for key in _DEADLINE_KEYS):
            continue
        match = _DATE_RE.search(line)
        if not match:
            continue
        year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
        hour, minute, second = match.group(4), match.group(5), match.group(6)
        if hour is None:
            loose = _LOOSE_TIME_RE.search(line[match.end(): match.end() + 12])
            if loose:
                hour, minute = loose.group(1), loose.group(2)
        if hour is None:
            hour, minute, second = "23", "59", "00"
        try:
            moment = datetime(year, month, day, int(hour), int(minute or 0), int(second or 0))
        except ValueError:
            continue
        result.update(
            {
                "enabled": True,
                "source_text": line[:200],
                "deadline_iso": moment.isoformat(),
                "deadline_text": moment.strftime("%Y-%m-%d %H:%M"),
            }
        )
        return result
    return result


def _parse_moment(iso_text: str) -> datetime | None:
    """Parse an ISO deadline; naive text is a local wall time."""
    try:
        moment = datetime.fromisoformat(str(iso_text or "").strip())
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return moment


def _cached_rule(name: str) -> dict[str, Any]:
    """Cached teacher-published rule for this assignment ({} when absent)."""
    try:
        from workflows import assignment_sync

        rule = assignment_sync.cached_rule_for_assignment(name)
        return rule if isinstance(rule, dict) else {}
    except Exception:
        return {}


def _resolve_deadline(
    config: dict[str, Any], deadline: dict[str, Any]
) -> tuple[datetime | None, str]:
    """Return (moment, source_text) for the deadline that actually applies.

    A cached teacher rule overrides the MD deadline: ``deadline_at`` present
    means the rule speaks (None = no deadline at all); absent means fall
    back to the MD deadline. A ``personal`` rule is labelled
    “教师个人截止时间”.
    """
    name = str(
        config.get("course_title")
        or config.get("assignment_name")
        or config.get("title")
        or ""
    )
    rule = _cached_rule(name)
    if isinstance(rule, dict) and "deadline_at" in rule:
        if rule.get("deadline_at") is None:
            return None, ""
        moment = _parse_moment(rule.get("deadline_at"))
        if moment is None:
            return None, ""
        if str(rule.get("deadline_source") or "") == "personal":
            return moment, "教师个人截止时间"
        return moment, str(deadline.get("source_text") or "")
    iso_text = str(deadline.get("deadline_iso") or "").strip()
    if not iso_text:
        return None, ""
    moment = _parse_moment(iso_text)
    if moment is None:
        return None, ""
    return moment, str(deadline.get("source_text") or "")


def status_for(config: dict[str, Any] | None, now: datetime | None = None) -> dict[str, Any]:
    """Turn a stored deadline into a live status for the UI and submit checks."""
    payload = {
        "enabled": False,
        "deadline_text": "",
        "remaining_seconds": 0,
        "remaining_text": "",
        "overdue": False,
        "warning": False,
        "source_text": "",
    }
    if not isinstance(config, dict):
        return payload
    deadline = config.get("homework_deadline")
    if not isinstance(deadline, dict) or not deadline.get("enabled"):
        return payload
    moment, source_text = _resolve_deadline(config, deadline)
    if moment is None:
        return payload

    # 两边都换算成带时区的时间再相减：MD 截止是本地墙钟时间，now 可能
    # 是 UTC，naive/aware 混用会直接 TypeError。
    if now is None:
        now_aware = datetime.now().astimezone()
    elif now.tzinfo is None:
        now_aware = now.replace(tzinfo=datetime.now().astimezone().tzinfo)
    else:
        now_aware = now
    remaining = (moment - now_aware).total_seconds()
    warn_hours = float(deadline.get("warn_hours") or DEFAULT_WARN_HOURS)
    # 截止那一刻本身还不算超时，过了才算。
    overdue = remaining < 0
    payload.update(
        {
            "enabled": True,
            "deadline_text": str(deadline.get("deadline_text") or moment.strftime("%Y-%m-%d %H:%M")),
            "remaining_seconds": remaining,
            "remaining_text": _format_remaining(remaining),
            "overdue": overdue,
            "warning": (not overdue) and remaining <= warn_hours * 3600,
            "source_text": source_text,
        }
    )
    return payload


def _format_remaining(seconds: float) -> str:
    if seconds <= 0:
        return "已超时"
    delta = timedelta(seconds=int(seconds))
    days = delta.days
    hours, remainder = divmod(delta.seconds, 3600)
    minutes = remainder // 60
    if days:
        return f"剩余 {days} 天 {hours} 小时"
    if hours:
        return f"剩余 {hours} 小时 {minutes} 分钟"
    return f"剩余 {minutes} 分钟"


def is_overdue(config: dict[str, Any] | None) -> bool:
    return bool(status_for(config).get("overdue"))
