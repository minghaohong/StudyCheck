"""学生课表的结构化模型：规范化、校验、冲突检测、修订指纹。

这一层是排期与智能分配的共同底座，客户端和服务端各有一份**同一套规则**的实现，
由 `04_测试与联调/tests/test_v0913_schedule_model.py` 用同一批样本同时约束两份，
避免两边对「什么算合法课表」产生分歧。

设计口径（与交接文档 §C 对齐）
------------------------------
- 结构里必须有学期、周次、时区、星期、起止时间、课程名、周范围/单双周、地点、
  不可用时段、偏好、来源版本与确认时间；原图默认留本地。
- 时间一律用本地墙上时间 ``HH:MM``（学生所在时区），**不存 UTC 时间戳**，
  否则跨时区、跨夏令时会算错到课时间。
- 第几周用 1 起的整数；单双周用 ``all/odd/even``；不写周范围时默认整学期。
- 冲突 = 同一星期、周次有交集、时间段重叠。冲突是**警告**不是错误：
  真实课表里确实存在同一时段的两门课（分单双周、临时调课），要让学生看到并确认。
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timedelta
from typing import Any, Iterable

SCHEMA_VERSION = "1.0"
DEFAULT_TIMEZONE = "Asia/Shanghai"
MAX_ENTRIES = 200
MAX_UNAVAILABLE = 50
WEEKDAYS = {1: "周一", 2: "周二", 3: "周三", 4: "周四", 5: "周五", 6: "周六", 7: "周日"}
PARITIES = ("all", "odd", "even")
TIME_RE = re.compile(r"^(\d{1,2}):([0-5]\d)$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# 偏好权重的五个维度，默认全部中立（3）。
# 名字固定：客户端界面、服务端排期引擎、AI 提示词都按这套键读，改名会让偏好静默失效。
PREFERENCE_WEIGHTS = {
    "morning": 3,     # 05:00–12:00
    "afternoon": 3,   # 12:00–18:00
    "evening": 3,     # 18:00–24:00
    "weekend": 3,     # 周六/周日整体
    "spread": 3,      # 0–2 尽量集中在少数几天，4–5 尽量每天少排一点
}
WEIGHT_MIN, WEIGHT_MAX = 0, 5


def parse_clock(value: Any) -> int | None:
    """``"08:30"`` → 510（分钟）。非法返回 None。"""
    text = str(value or "").strip()
    match = TIME_RE.match(text)
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23:
        return None
    return hour * 60 + minute


def format_clock(minutes: int) -> str:
    minutes = max(0, min(24 * 60, int(minutes)))
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _text(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _weight(value: Any, default: int) -> int:
    """偏好权重夹到 0–5；非数字或越界一律回落到默认，避免界面传错值把排期搞乱。"""
    if value is None or value == "":
        return default
    try:
        number = int(float(str(value).strip()))
    except (TypeError, ValueError):
        return default
    return max(WEIGHT_MIN, min(WEIGHT_MAX, number))


def _norm_weeks(raw: Any, semester_weeks: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raw = {}
    start = max(1, _int(raw.get("from"), 1))
    end = _int(raw.get("to"), semester_weeks or 1)
    end = max(start, end)
    parity = str(raw.get("parity") or "all").strip().lower()
    if parity not in PARITIES:
        parity = "all"
    return {"from": start, "to": end, "parity": parity}


def weeks_overlap(left: dict[str, Any], right: dict[str, Any]) -> bool:
    if left["to"] < right["from"] or right["to"] < left["from"]:
        return False
    if left["parity"] == "all" or right["parity"] == "all":
        return True
    # 单周 × 双周：任何一周都不可能同时命中，属于「看似冲突其实不冲突」。
    return left["parity"] == right["parity"]


def normalize(payload: Any) -> dict[str, Any]:
    """把任意输入收敛成唯一形态；输出直接参与指纹计算，必须确定性。"""
    source = payload if isinstance(payload, dict) else {}
    semester_raw = source.get("semester") if isinstance(source.get("semester"), dict) else {}
    semester_weeks = max(1, min(60, _int(semester_raw.get("weeks"), 20)))
    start_date = _text(semester_raw.get("start_date"), 10)
    if not DATE_RE.match(start_date):
        start_date = ""
    semester = {
        "name": _text(semester_raw.get("name"), 60),
        "start_date": start_date,
        "weeks": semester_weeks,
        "timezone": _text(semester_raw.get("timezone"), 60) or DEFAULT_TIMEZONE,
    }

    pref_raw = source.get("preferences") if isinstance(source.get("preferences"), dict) else {}
    earliest = parse_clock(pref_raw.get("earliest")) or 8 * 60
    latest = parse_clock(pref_raw.get("latest")) or 22 * 60 + 30
    if latest <= earliest:
        latest = min(24 * 60, earliest + 60)
    weights_raw = pref_raw.get("weights") if isinstance(pref_raw.get("weights"), dict) else {}
    preferences = {
        "daily_minutes": max(0, min(720, _int(pref_raw.get("daily_minutes"), 60))),
        "earliest": format_clock(earliest),
        "latest": format_clock(latest),
        "weekend_ok": bool(pref_raw.get("weekend_ok", True)),
        "notes": _text(pref_raw.get("notes"), 200),
        # 权重是软偏好不是硬约束：0 = 尽量避开，3 = 中立，5 = 优先。
        # 一旦拿掉「可违反」，学生把 evening 设成 0 又只有晚上有空时就会整天排不出来，
        # 那不是学生想要的，所以排期引擎只在有得选时才听权重。
        "weights": {name: _weight(weights_raw.get(name), default)
                    for name, default in PREFERENCE_WEIGHTS.items()},
    }

    entries: list[dict[str, Any]] = []
    for index, raw in enumerate(source.get("entries") or []):
        if not isinstance(raw, dict):
            continue
        start = parse_clock(raw.get("start"))
        end = parse_clock(raw.get("end"))
        if start is None or end is None:
            # 保留原始值以便校验器给出可读错误，但标记为待修正。
            entries.append({
                "id": _text(raw.get("id"), 40) or f"e{index + 1}",
                "course": _text(raw.get("course"), 60),
                "weekday": _int(raw.get("weekday"), 0),
                "start": _text(raw.get("start"), 5),
                "end": _text(raw.get("end"), 5),
                "weeks": _norm_weeks(raw.get("weeks"), semester_weeks),
                "location": _text(raw.get("location"), 60),
                "source": _text(raw.get("source"), 16) or "manual",
                "confidence": _confidence(raw.get("confidence")),
                "evidence": _text(raw.get("evidence"), 200),
                "invalid_time": True,
            })
            continue
        entries.append({
            "id": _text(raw.get("id"), 40) or f"e{index + 1}",
            "course": _text(raw.get("course"), 60),
            "weekday": _int(raw.get("weekday"), 0),
            "start": format_clock(start),
            "end": format_clock(end),
            "weeks": _norm_weeks(raw.get("weeks"), semester_weeks),
            "location": _text(raw.get("location"), 60),
            "source": _text(raw.get("source"), 16) or "manual",
            "confidence": _confidence(raw.get("confidence")),
            "evidence": _text(raw.get("evidence"), 200),
        })
    entries.sort(key=lambda item: (item["weekday"], parse_clock(item["start"]) or 0, item["course"], item["id"]))
    # id 去重，避免前端 key 冲突；重复的追加序号而不是丢弃课程。
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        base = entry["id"] or f"e{index + 1}"
        candidate = base
        suffix = 2
        while candidate in seen:
            candidate = f"{base}-{suffix}"
            suffix += 1
        entry["id"] = candidate
        seen.add(candidate)

    unavailable: list[dict[str, Any]] = []
    for raw in source.get("unavailable") or []:
        if not isinstance(raw, dict):
            continue
        start = parse_clock(raw.get("start"))
        end = parse_clock(raw.get("end"))
        unavailable.append({
            "weekday": _int(raw.get("weekday"), 0),
            "start": format_clock(start) if start is not None else _text(raw.get("start"), 5),
            "end": format_clock(end) if end is not None else _text(raw.get("end"), 5),
            "reason": _text(raw.get("reason"), 60),
        })
    unavailable.sort(key=lambda item: (item["weekday"], parse_clock(item["start"]) or 0))

    return {
        "schema_version": SCHEMA_VERSION,
        "semester": semester,
        "preferences": preferences,
        "entries": entries,
        "unavailable": unavailable,
    }


def _confidence(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 1.0
    return round(max(0.0, min(1.0, number)), 3)


def fingerprint(payload: Any) -> str:
    """内容指纹：同样的课表永远得到同一个值，用于幂等与修订比较。"""
    body = json.dumps(normalize(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def issues_for(payload: Any) -> list[dict[str, Any]]:
    """返回问题列表；``level=error`` 阻止确认，``level=warning`` 要求学生在预览里看到。"""
    data = normalize(payload)
    problems: list[dict[str, Any]] = []
    semester = data["semester"]
    if semester["start_date"]:
        try:
            date.fromisoformat(semester["start_date"])
        except ValueError:
            problems.append({"level": "error", "code": "BAD_START_DATE", "message": "学期开始日期格式应为 YYYY-MM-DD。"})

    if not data["entries"]:
        problems.append({"level": "error", "code": "EMPTY_SCHEDULE", "message": "课表里还没有任何课程，至少确认一门。"})
    if len(data["entries"]) > MAX_ENTRIES:
        problems.append({"level": "error", "code": "TOO_MANY_ENTRIES", "message": f"课程条目超过 {MAX_ENTRIES} 条，请拆分学期。"})
    if len(data["unavailable"]) > MAX_UNAVAILABLE:
        problems.append({"level": "error", "code": "TOO_MANY_BLOCKS", "message": f"不可用时段超过 {MAX_UNAVAILABLE} 条。"})

    for entry in data["entries"]:
        label = entry["course"] or entry["id"]
        if not entry["course"]:
            problems.append({"level": "error", "code": "COURSE_REQUIRED",
                             "message": f"{entry['id']} 缺少课程名。", "entry_id": entry["id"]})
        if entry["weekday"] not in WEEKDAYS:
            problems.append({"level": "error", "code": "BAD_WEEKDAY",
                             "message": f"{label} 的星期必须是 1–7。", "entry_id": entry["id"]})
        start, end = parse_clock(entry["start"]), parse_clock(entry["end"])
        if start is None or end is None:
            problems.append({"level": "error", "code": "BAD_TIME",
                             "message": f"{label} 的上课时间不是 HH:MM。", "entry_id": entry["id"]})
        elif end <= start:
            problems.append({"level": "error", "code": "END_BEFORE_START",
                             "message": f"{label} 的结束时间早于开始时间。", "entry_id": entry["id"]})
        weeks = entry["weeks"]
        if weeks["from"] < 1 or weeks["to"] > semester["weeks"]:
            problems.append({"level": "warning", "code": "WEEK_RANGE_OUTSIDE_SEMESTER",
                             "message": f"{label} 的周次 {weeks['from']}–{weeks['to']} 超出学期 {semester['weeks']} 周。",
                             "entry_id": entry["id"]})

    for left, right in conflict_pairs(data):
        problems.append({
            "level": "warning",
            "code": "TIME_CONFLICT",
            "message": f"{left['course']}（{WEEKDAYS.get(left['weekday'], '?')} {left['start']}–{left['end']}）"
                       f"与 {right['course']}（{right['start']}–{right['end']}）时间重叠。",
            "entry_ids": [left["id"], right["id"]],
        })
    return problems


def blocking(payload: Any) -> list[dict[str, Any]]:
    return [item for item in issues_for(payload) if item["level"] == "error"]


def conflict_pairs(payload: Any) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """同一星期、周次有交集、时间重叠的课程对。"""
    entries = normalize(payload)["entries"]
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for index, left in enumerate(entries):
        left_start, left_end = parse_clock(left["start"]), parse_clock(left["end"])
        if left_start is None or left_end is None or left_end <= left_start:
            continue
        for right in entries[index + 1:]:
            if right["weekday"] != left["weekday"]:
                continue
            right_start, right_end = parse_clock(right["start"]), parse_clock(right["end"])
            if right_start is None or right_end is None or right_end <= right_start:
                continue
            if right_start >= left_end or left_start >= right_end:
                continue
            if not weeks_overlap(left["weeks"], right["weeks"]):
                continue
            pairs.append((left, right))
    return pairs


def busy_blocks(payload: Any, weekday: int, week: int = 1) -> list[tuple[int, int]]:
    """某一天在第 N 周实际被占用的分钟区间（上课 + 不可用时段），已合并。"""
    data = normalize(payload)
    blocks: list[tuple[int, int]] = []
    for entry in data["entries"]:
        if entry["weekday"] != weekday or not week_active(entry["weeks"], week):
            continue
        start, end = parse_clock(entry["start"]), parse_clock(entry["end"])
        if start is not None and end is not None and end > start:
            blocks.append((start, end))
    for block in data["unavailable"]:
        if block["weekday"] != weekday:
            continue
        start, end = parse_clock(block["start"]), parse_clock(block["end"])
        if start is not None and end is not None and end > start:
            blocks.append((start, end))
    blocks.sort()
    merged: list[tuple[int, int]] = []
    for start, end in blocks:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def week_active(weeks: dict[str, Any], week: int) -> bool:
    if week < weeks["from"] or week > weeks["to"]:
        return False
    if weeks["parity"] == "odd":
        return week % 2 == 1
    if weeks["parity"] == "even":
        return week % 2 == 0
    return True


def free_slots(payload: Any, weekday: int, week: int = 1, *, min_minutes: int = 20) -> list[tuple[int, int]]:
    """一天里可安排学习的空闲区间，受偏好里的最早/最晚时间约束。"""
    data = normalize(payload)
    earliest = parse_clock(data["preferences"]["earliest"]) or 0
    latest = parse_clock(data["preferences"]["latest"]) or 24 * 60
    if weekday >= 6 and not data["preferences"]["weekend_ok"]:
        return []
    slots: list[tuple[int, int]] = []
    cursor = earliest
    for start, end in busy_blocks(data, weekday, week):
        if start > cursor:
            slots.append((cursor, min(start, latest)))
        cursor = max(cursor, end)
        if cursor >= latest:
            break
    if cursor < latest:
        slots.append((cursor, latest))
    return [(start, end) for start, end in slots if end - start >= min_minutes]


def study_minutes(payload: Any, weekday: int, week: int = 1) -> int:
    return sum(end - start for start, end in free_slots(payload, weekday, week, min_minutes=1))


def semester_week_index(payload: Any, today: date | None = None) -> int:
    """今天属于第几周；没填开学日期时按第 1 周处理。"""
    data = normalize(payload)
    start = data["semester"]["start_date"]
    if not start:
        return 1
    try:
        begin = date.fromisoformat(start)
    except ValueError:
        return 1
    current = today or date.today()
    delta = (current - begin).days
    if delta < 0:
        return 1
    return min(data["semester"]["weeks"], delta // 7 + 1)


def summarize(payload: Any) -> dict[str, Any]:
    data = normalize(payload)
    courses: dict[str, dict[str, Any]] = {}
    for entry in data["entries"]:
        start, end = parse_clock(entry["start"]), parse_clock(entry["end"])
        minutes = max(0, (end or 0) - (start or 0))
        item = courses.setdefault(entry["course"] or entry["id"], {
            "course": entry["course"] or entry["id"],
            "weekdays": set(),
            "weekly_minutes": 0,
            "location": entry["location"],
        })
        item["weekdays"].add(entry["weekday"])
        item["weekly_minutes"] += minutes
    return {
        "schema_version": data["schema_version"],
        "entry_count": len(data["entries"]),
        "course_count": len(courses),
        "weekly_minutes": sum(item["weekly_minutes"] for item in courses.values()),
        "courses": [
            {**item, "weekdays": sorted(item["weekdays"])}
            for item in sorted(courses.values(), key=lambda value: value["course"])
        ],
        "semester": data["semester"],
        "preferences": data["preferences"],
    }


def week_label(weeks: dict[str, Any]) -> str:
    parity = {"all": "", "odd": " 单周", "even": " 双周"}.get(weeks.get("parity"), "")
    return f"第{weeks.get('from')}–{weeks.get('to')}周{parity}"


def course_table_csv(payload: Any) -> str:
    """导出多学生课表时用；教师端与客户端共用同一列顺序。"""
    data = normalize(payload)
    rows = ["星期,开始,结束,课程,周次,地点,来源,置信度"]
    for entry in data["entries"]:
        rows.append(",".join([
            WEEKDAYS.get(entry["weekday"], ""),
            entry["start"],
            entry["end"],
            _csv(entry["course"]),
            week_label(entry["weeks"]),
            _csv(entry["location"]),
            entry["source"],
            f"{entry['confidence']:.2f}",
        ]))
    return "\n".join(rows) + "\n"


def _csv(value: Any) -> str:
    text = str(value or "")
    if any(char in text for char in (",", '"', "\n")):
        return '"' + text.replace('"', '""') + '"'
    return text


def entry_label(entry: dict[str, Any]) -> str:
    return f"{entry['course']} {WEEKDAYS.get(entry['weekday'], '')} {entry['start']}–{entry['end']}"


def parse_simple_lines(text: str) -> list[dict[str, Any]]:
    """把「周一 08:00-09:40 高等数学 A101」这类纯文本解析成条目。

    这是没有 Codex 时的兜底：宁可让学生手工改，也不要假装识别成功。
    每行解析不出来的部分保留在 evidence 里，界面必须显示。
    """
    entries: list[dict[str, Any]] = []
    for line in str(text or "").splitlines():
        raw = line.strip()
        if not raw:
            continue
        day = next((num for num, name in WEEKDAYS.items() if name in raw or name.replace("周", "星期") in raw), 0)
        match = re.search(r"(\d{1,2}[:：]\d{2})\s*[-–~至]\s*(\d{1,2}[:：]\d{2})", raw)
        if not day or not match:
            continue
        start = match.group(1).replace("：", ":")
        end = match.group(2).replace("：", ":")
        rest = (raw[: match.start()] + " " + raw[match.end():]).replace(WEEKDAYS[day], " ")
        rest = rest.replace(WEEKDAYS[day].replace("周", "星期"), " ")
        tokens = [token for token in re.split(r"[\s,，、|]+", rest) if token]
        location = ""
        if tokens and re.fullmatch(r"[A-Za-z]?\d{2,4}[A-Za-z]?|[\u4e00-\u9fa5]{1,6}(楼|馆|室|教室)", tokens[-1]):
            location = tokens[-1]
            tokens = tokens[:-1]
        course = " ".join(tokens).strip()
        if not course:
            continue
        entries.append({
            "course": course,
            "weekday": day,
            "start": start,
            "end": end,
            "location": location,
            "source": "text",
            "confidence": 0.6,
            "evidence": raw,
        })
    return entries


def entry_duration_minutes(entry: dict[str, Any]) -> int:
    start, end = parse_clock(entry.get("start")), parse_clock(entry.get("end"))
    if start is None or end is None or end <= start:
        return 0
    return end - start


def week_dates(payload: Any) -> list[date]:
    data = normalize(payload)
    start = data["semester"]["start_date"]
    if not start:
        return []
    try:
        begin = date.fromisoformat(start)
    except ValueError:
        return []
    return [begin + timedelta(days=7 * index) for index in range(data["semester"]["weeks"])]


def iter_entries(payload: Any) -> Iterable[dict[str, Any]]:
    return iter(normalize(payload)["entries"])
