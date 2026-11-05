# -*- coding: utf-8 -*-
"""阶段② 统一定量排期引擎：把「一组任务」落到「学生课表之外的空闲时间」上。

为什么单独成模块：
- 排期是纯计算，输入是阶段①已经确认的课表 payload（见 00_课表接口契约_20261029.md），
  输出是「哪天几点做哪个任务」。不碰 ORM、不碰数据库、不联网，才能对规则做穷举单测，
  也方便以后被本地服务端 / 教师端 / 移动端共用同一套口径。
- 所有不确定性都必须在输出里显式暴露：排不上的任务进 `unscheduled` 并写中文原因，
  绝不把它塞进一个看似合理的时段假装已安排（这是学生最容易被误导的地方）。

确定性约定（同一个入参 → 逐字节相同的输出，包括 item_id）：
- 任务排序：deadline 早的优先 → priority 大的优先 → task_id 字典序（兜底稳定）。
- 日期、时段一律扫描「日历顺序 + 时间升序」的第一个可行位置，不做随机、不看当前时间。
- item_id 由 sha1(task_id|date|start|段序号) 前 12 位生成，不含随机数与时间戳。
"""

from __future__ import annotations

import hashlib
from datetime import date, timedelta
from typing import Any, Iterable

from .schedule_board import WEEKDAY_LABELS, busy_blocks

# 缺省值：与契约里的 preferences 同名同义，options 未给时再退到这里。
DEFAULT_OPTIONS: dict[str, Any] = {
    "start_date": "",
    "days": 7,
    "daily_max_minutes": 90,
    "min_chunk": 15,
    "max_chunk": 60,
    "split": True,
    "earliest": "08:00",
    "latest": "22:30",
    "weekend_ok": True,
    # 周日默认不排（7 = 周日）。周日是学生唯一的整块休息日，
    # 排上学习任务等于把「一周的缓冲」也占掉；需要补进度时由学生主动申请
    # 用周日补（见 plan_store.fill_sunday），而不是默认往周日塞。
    "skip_weekdays": [7],
}

MINUTES_PER_DAY = 24 * 60

# 偏好权重维度（与 03_前端/services/schedule_model.py 的 PREFERENCE_WEIGHTS 同名同义）。
# 服务端保留自己的一份常量，而不是 import 客户端模块：两条部署链路彼此独立，
# 少一次跨目录依赖就少一处「客户端没同步就静默失效」。
PREFERENCE_WEIGHTS: dict[str, int] = {
    "morning": 3,     # 05:00–12:00
    "afternoon": 3,   # 12:00–18:00
    "evening": 3,     # 18:00–24:00
    "weekend": 3,
    "spread": 3,      # 0–2 集中几天做完，4–5 每天少排一点
}

# 时段带边界；早于 05:00 的时段归到 morning，避免出现「没有归属」的权重 0 区。
BAND_BOUNDS: tuple[tuple[str, int, int], ...] = (
    ("morning", 0, 12 * 60),
    ("afternoon", 12 * 60, 18 * 60),
    ("evening", 18 * 60, MINUTES_PER_DAY),
)
BAND_LABELS = {"morning": "上午", "afternoon": "下午", "evening": "晚上"}

# 打分尺度：一个时段权重级差 = 100 分，明显压过周末（35）与分散（每 10 分钟 1–2 分），
# 这样学生明确说「晚上效率高」时不会被「周六空着」这种弱信号带偏。
WEIGHT_STEP = 100


# --------------------------------------------------------------------------- #
# 基础解析
# --------------------------------------------------------------------------- #

def _clock_minutes(value: Any) -> int | None:
    """把 'HH:MM' 解析成当天分钟数；非法值返回 None（宁可跳过也不能算错时间）。"""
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
    """分钟数回写成 'HH:MM'；允许 24:00 之外的越界值按 24 小时截断，避免输出脏时间。"""
    total = max(0, min(MINUTES_PER_DAY, int(minutes)))
    return f"{total // 60:02d}:{total % 60:02d}"


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on", "是"}:
        return True
    if text in {"0", "false", "no", "off", "否"}:
        return False
    return default


def _parse_date(value: Any) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _resolve_options(schedule: dict[str, Any], options: dict[str, Any] | None) -> dict[str, Any]:
    """options > schedule.preferences > DEFAULT_OPTIONS。

    为什么按这个优先级：学生画像（preferences）是他自己确认过的长期偏好，
    而 options 是本次排期的一次性覆盖（比如老师要求「这周每天只排 60 分钟」）。
    """
    prefs = schedule.get("preferences") if isinstance(schedule.get("preferences"), dict) else {}
    semantic = schedule.get("semester") if isinstance(schedule.get("semester"), dict) else {}
    given = options if isinstance(options, dict) else {}

    merged = dict(DEFAULT_OPTIONS)
    # preferences 里只有少数字段与排期同名，daily_minutes 是学生在课表里填的每日可投入时长。
    if prefs.get("daily_minutes") is not None:
        merged["daily_max_minutes"] = _as_int(prefs.get("daily_minutes"), merged["daily_max_minutes"])
    for key in ("earliest", "latest", "weekend_ok"):
        if prefs.get(key) is not None:
            merged[key] = prefs.get(key)
    for key in DEFAULT_OPTIONS:
        if key in given and given[key] is not None:
            merged[key] = given[key]

    start = _parse_date(merged.get("start_date")) or _parse_date(semantic.get("start_date"))
    if start is None:
        # 没有学期开始日也没有显式 start_date 时退到「今天」，此时仍保持同一进程内确定性。
        start = date.today()
    merged["start_date"] = start.isoformat()

    merged["days"] = max(1, min(60, _as_int(merged.get("days"), 7)))
    merged["daily_max_minutes"] = max(6, _as_int(merged.get("daily_max_minutes"), 90))
    merged["min_chunk"] = max(1, _as_int(merged.get("min_chunk"), 15))
    merged["max_chunk"] = max(1, _as_int(merged.get("max_chunk"), 60))
    if merged["min_chunk"] > merged["max_chunk"]:
        # 配置自相矛盾时以 max_chunk 为准：单段不得超过上限是硬约束，最短段只是偏好。
        merged["min_chunk"] = merged["max_chunk"]
    merged["split"] = _as_bool(merged.get("split"), True)
    merged["weekend_ok"] = _as_bool(merged.get("weekend_ok"), True)

    # 不可排的星期几：允许 options / preferences 覆盖，但要能同时吃 "7"、[7]、"6,7" 三种写法，
    # 否则界面上勾一个周日就在服务端静默失效。
    skip_raw = merged.get("skip_weekdays", DEFAULT_OPTIONS["skip_weekdays"])
    if isinstance(skip_raw, str):
        skip_raw = [part for part in skip_raw.replace("，", ",").split(",") if part.strip()]
    skip_days: set[int] = set()
    if isinstance(skip_raw, (list, tuple, set)):
        for value in skip_raw:
            day = _as_int(value, 0)
            if 1 <= day <= 7:
                skip_days.add(day)
    merged["skip_weekdays"] = sorted(skip_days)

    earliest = _clock_minutes(merged.get("earliest"))
    latest = _clock_minutes(merged.get("latest"))
    if earliest is None:
        earliest = _clock_minutes(DEFAULT_OPTIONS["earliest"]) or 8 * 60
    if latest is None:
        latest = _clock_minutes(DEFAULT_OPTIONS["latest"]) or 22 * 60 + 30
    if latest <= earliest:
        # 反向区间会让「空闲」变成负数，直接退回缺省窗口而不是产出空计划。
        earliest, latest = 8 * 60, 22 * 60 + 30
    merged["earliest_min"] = earliest
    merged["latest_min"] = latest

    # 学生偏好权重：只影响「有得选时选哪个」，不参与可行性判断。
    # 所以这里宽容地补默认值——传错一个键不该让整个排期失败，最多是偏好不生效。
    weights_raw = prefs.get("weights") if isinstance(prefs.get("weights"), dict) else {}
    given_weights = given.get("weights") if isinstance(given.get("weights"), dict) else {}
    weights: dict[str, int] = {}
    for name, default in PREFERENCE_WEIGHTS.items():
        value = given_weights.get(name, weights_raw.get(name, default))
        weights[name] = max(0, min(5, _as_int(value, default)))
    merged["weights"] = weights
    return merged


# --------------------------------------------------------------------------- #
# 空闲区间
# --------------------------------------------------------------------------- #

def _free_intervals(schedule: dict[str, Any], weekday: int, week: int,
                    earliest: int, latest: int) -> list[tuple[int, int]]:
    """当天 [earliest, latest] 去掉课程与不可用时段后的连续空闲区间。

    busy_blocks 已经把「同一天多门课 + unavailable」合并并做过周次/单双周过滤，
    所以这里只需要做一次减集，单双周逻辑不重复实现（重复实现必然走偏）。
    """
    busy = busy_blocks(schedule, weekday, week)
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
    return [(start, end) for start, end in free if end > start]


def _build_days(schedule: dict[str, Any], week: int, opts: dict[str, Any]) -> list[dict[str, Any]]:
    start = _parse_date(opts["start_date"]) or date.today()
    days: list[dict[str, Any]] = []
    for offset in range(opts["days"]):
        current = start + timedelta(days=offset)
        weekday = current.isoweekday()  # 1=周一 … 7=周日，与契约一致
        if weekday >= 6 and not opts["weekend_ok"]:
            continue
        if weekday in opts["skip_weekdays"]:
            continue
        days.append({
            "date": current.isoformat(),
            "weekday": weekday,
            "intervals": _free_intervals(schedule, weekday, week, opts["earliest_min"], opts["latest_min"]),
            "used": 0,
        })
    return days


# --------------------------------------------------------------------------- #
# 拆分
# --------------------------------------------------------------------------- #

def _chunk_sizes(minutes: int, opts: dict[str, Any]) -> tuple[list[int] | None, str]:
    """把任务时长切成若干段，返回 (段长列表, 失败原因)。

    规则来源：single 段必须 ≤ max_chunk；split=True 时段数取最小可行值并平均分配，
    保证每段都落在 [min_chunk, max_chunk] 内——学生不会被要求「先做 5 分钟再休息」。
    比 min_chunk 还短的任务仍然整段安排：那是任务本身短，不是切碎了。
    """
    min_chunk, max_chunk, split = opts["min_chunk"], opts["max_chunk"], opts["split"]
    if minutes <= max_chunk:
        return [minutes], ""
    if not split:
        return None, (f"split=False 且任务时长 {minutes} 分钟超过单段上限 {max_chunk} 分钟，"
                      f"找不到能整段放下的连续空闲")

    n = -(-minutes // max_chunk)  # 向上取整，段数从「刚好不超上限」开始试
    limit = n + 64
    while n <= limit and n * min_chunk <= minutes:
        if n * max_chunk >= minutes:
            base, rem = divmod(minutes, n)
            sizes = [base + 1] * rem + [base] * (n - rem)
            return sizes, ""
        n += 1
    return None, (f"任务时长 {minutes} 分钟无法拆成每段 {min_chunk}–{max_chunk} 分钟的合规分段"
                  f"（min_chunk/max_chunk 约束冲突）")


# --------------------------------------------------------------------------- #
# 落位
# --------------------------------------------------------------------------- #

def _band_of(minute: int) -> str:
    """分钟数 → 时段带（上午/下午/晚上）。"""
    for name, low, high in BAND_BOUNDS:
        if low <= minute < high:
            return name
    return "evening"


def _band_starts(start: int, end: int, size: int) -> list[int]:
    """空闲区间内「值得一试」的开始时刻。

    只在区间起点和各时段带边界上取候选，不穷举每一分钟：
    既不会把任务排到 15:07 这种怪时间，也不会漏掉
    「下午整段空着、但学生想留到晚上做」的情况。
    """
    latest_start = end - size
    candidates = {start}
    for _name, low, _high in BAND_BOUNDS:
        if start < low <= latest_start:
            candidates.add(low)
    return sorted(candidates)


def _best_slot(intervals: list[tuple[int, int]], size: int,
               weights: dict[str, int]) -> tuple[int, int, int] | None:
    """挑一个最符合偏好的位置，返回 (区间下标, 开始分钟, 该时段权重)。

    偏好是软约束：权重 0 的时段只要别处放不下，仍然会被用上——
    否则学生把「晚上」设成 0 又只有晚上有空时，整周都会排不出来。
    同分时取更早的时刻，保证结果确定性。
    """
    best: tuple[tuple[int, int, int], int, int] | None = None
    for index, (start, end) in enumerate(intervals):
        if end - start < size:
            continue
        for begin in _band_starts(start, end, size):
            weight = weights.get(_band_of(begin), 3)
            key = (-weight, begin, index)
            if best is None or key < best[0]:
                best = (key, index, begin)
    if best is None:
        return None
    _, index, begin = best
    return index, begin, weights.get(_band_of(begin), 3)


def _day_score(day: dict[str, Any], slot_weight: int, used: int,
               weights: dict[str, int]) -> int:
    """某天某时段的综合偏好分：时段权重为主，周末与「要不要铺开」为次。"""
    score = slot_weight * WEIGHT_STEP
    if day["weekday"] >= 6:
        score += (weights["weekend"] - 3) * 35
    spread = weights["spread"]
    if spread >= 4:
        # 想铺开：当天已经排得越多，继续加码越不划算。
        score -= (used // 10) * (spread - 3) * 2
    elif spread <= 2:
        # 想集中：已经开过工的那天优先继续，减少「每天都得切换」的成本。
        score += (used // 10) * (3 - spread) * 2
    return score


def _allocate(days: list[dict[str, Any]], cursor: int, chunks: list[int],
              opts: dict[str, Any]) -> tuple[list[tuple[int, int, int, int]], int] | None:
    """为一组段找位置；返回 ([(day_idx, start, end, size)], 新的 cursor)。

    这里在副本上试算，只有全部段都放得下才提交——半截排期比没排更糟糕，
    学生会以为「剩下的无所谓」。cursor 只在「整天用尽」时前进，
    这样某个大任务放不下的当天零碎空隙仍能留给后面的小任务。

    选位策略：在 cursor 之后的每一天里逐天打分，取最高分；同分取更早的日期。
    打分为负不是问题，分数只用于比较——保证「有位置就一定能排上」这条不变量不被偏好破坏。
    """
    daily_max = opts["daily_max_minutes"]
    weights = opts["weights"]
    intervals = [list(day["intervals"]) for day in days]
    used = [day["used"] for day in days]
    day_floor = cursor
    placed: list[tuple[int, int, int, int]] = []

    for size in chunks:
        best: tuple[tuple[int, int], int, int, int] | None = None
        for index in range(day_floor, len(days)):
            if used[index] + size > daily_max:
                continue
            slot = _best_slot(intervals[index], size, weights)
            if slot is None:
                continue
            slot_index, start, weight = slot
            score = _day_score(days[index], weight, used[index], weights)
            key = (-score, index, start)
            if best is None or key < best[0]:
                best = (key, index, slot_index, start)
        if best is None:
            return None
        _, found_day, slot_index, start = best
        end = start + size
        old_start, old_end = intervals[found_day][slot_index]
        if end >= old_end:
            intervals[found_day].pop(slot_index)
        else:
            intervals[found_day][slot_index] = (end, old_end)
        used[found_day] += size
        placed.append((found_day, start, end, size))
        day_floor = found_day

    for index, day in enumerate(days):
        day["intervals"] = [tuple(pair) for pair in intervals[index]]
        day["used"] = used[index]
    # 整天用尽的天可以永久跳过，减少后续无效扫描。
    while cursor < len(days) and (days[cursor]["used"] >= daily_max or not days[cursor]["intervals"]):
        cursor += 1
    return placed, cursor


def _deadline_key(deadline: str) -> tuple[int, str]:
    """空 deadline 视为「最晚」——没有截止时间的任务不该挤掉有截止时间的任务。"""
    text = str(deadline or "").strip()
    return (0, text) if text else (1, "")


def _sorted_tasks(tasks: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    normalised: list[dict[str, Any]] = []
    for raw in tasks:
        if not isinstance(raw, dict):
            continue
        task_id = str(raw.get("task_id") or "").strip()
        minutes = _as_int(raw.get("minutes"), 0)
        normalised.append({
            "task_id": task_id,
            "title": str(raw.get("title") or "").strip() or task_id or "未命名任务",
            "minutes": minutes,
            "deadline": str(raw.get("deadline") or "").strip(),
            "priority": _as_int(raw.get("priority"), 0),
        })
    normalised.sort(key=lambda task: (
        _deadline_key(task["deadline"]),
        -task["priority"],
        task["task_id"],
    ))
    return normalised


def _item_id(task_id: str, day_date: str, start: int, seq: int) -> str:
    raw = f"{task_id}|{day_date}|{_hhmm(start)}|{seq}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def _reason(day: dict[str, Any], start: int, end: int, seq: int, count: int,
            task: dict[str, Any], opts: dict[str, Any]) -> str:
    label = WEEKDAY_LABELS.get(day["weekday"], "")
    weights = opts.get("weights") or {}
    band = _band_of(start)
    band_label = BAND_LABELS.get(band, "")
    weight = weights.get(band, 3)
    if weight >= 4:
        head = f"{label} {_hhmm(start)}–{_hhmm(end)} 按你的偏好优先排在{band_label}"
    elif weight <= 2:
        # 偏好时段放不下时如实说明，别让学生以为「系统没看我的偏好」。
        head = f"{label} {_hhmm(start)}–{_hhmm(end)} 为当日可用时段（{band_label}不是首选，但其他时段排不下）"
    else:
        head = f"{label} {_hhmm(start)}–{_hhmm(end)} 为当日最早可用空闲"
    parts = [head]
    if count > 1:
        parts.append(f"拆为 {count} 段中的第 {seq} 段（单段上限 {opts['max_chunk']} 分钟）")
    deadline = task["deadline"] or "未设截止"
    parts.append(f"截止 {deadline}，优先级 {task['priority']}")
    if task["minutes"] > opts["daily_max_minutes"]:
        parts.append(f"任务总时长超过每日上限 {opts['daily_max_minutes']} 分钟，按天分段")
    return "；".join(parts)


def build_plan(*, schedule: dict, tasks: list[dict], week: int = 1,
               options: dict | None = None) -> dict:
    """给定课表 + 任务，算出确定性的逐时段计划。"""
    payload = schedule if isinstance(schedule, dict) else {}
    opts = _resolve_options(payload, options)
    day_list = _build_days(payload, max(1, _as_int(week, 1)), opts)

    items: list[dict[str, Any]] = []
    unscheduled: list[dict[str, Any]] = []

    # 提前算好「整个窗口是否有任何空闲」，用于给出比「放不下」更准确的原因。
    total_free = sum(end - start for day in day_list for start, end in day["intervals"])
    cursor = 0

    for task in _sorted_tasks(tasks):
        base = {
            "task_id": task["task_id"],
            "title": task["title"],
            "minutes": task["minutes"],
        }
        if task["minutes"] <= 0:
            unscheduled.append({**base, "reason": "任务时长为 0 或缺失，无法排期"})
            continue
        if not day_list:
            unscheduled.append({**base, "reason": "排期窗口内没有可排日期（全部被 weekend_ok=False 排除）"})
            continue

        chunks, failed = _chunk_sizes(task["minutes"], opts)
        if chunks is None:
            unscheduled.append({**base, "reason": failed})
            continue

        allocated = _allocate(day_list, cursor, chunks, opts)
        if allocated is None:
            span = f"{opts['start_date']} 起 {len(day_list)} 天"
            if total_free <= 0:
                reason = (f"{span} 内没有任何空闲时段（课程与不可用时段已占满 "
                          f"{_hhmm(opts['earliest_min'])}–{_hhmm(opts['latest_min'])}）")
            else:
                reason = (f"{span} 内剩余空闲不足以容纳 {task['minutes']} 分钟"
                          f"（每日上限 {opts['daily_max_minutes']} 分钟，"
                          f"共需 {len(chunks)} 段，单段上限 {opts['max_chunk']} 分钟）")
            unscheduled.append({**base, "reason": reason})
            continue

        placed, cursor = allocated
        for seq, (day_index, start, end, size) in enumerate(placed, start=1):
            day = day_list[day_index]
            items.append({
                "item_id": _item_id(task["task_id"], day["date"], start, seq),
                "task_id": task["task_id"],
                "title": task["title"],
                "date": day["date"],
                "start": _hhmm(start),
                "end": _hhmm(end),
                "minutes": size,
                "reason": _reason(day, start, end, seq, len(placed), task, opts),
            })

    # 输出顺序与「人怎么看」一致：先按日期，再按开始时间；同一时刻用 task_id 兜底稳定。
    items.sort(key=lambda item: (item["date"], item["start"], item["task_id"], item["item_id"]))

    return {
        "items": items,
        "unscheduled": unscheduled,
        "totals": {
            "planned_minutes": sum(item["minutes"] for item in items),
            "planned_items": len(items),
            "unscheduled_minutes": sum(entry["minutes"] for entry in unscheduled),
        },
        "week": max(1, _as_int(week, 1)),
    }
