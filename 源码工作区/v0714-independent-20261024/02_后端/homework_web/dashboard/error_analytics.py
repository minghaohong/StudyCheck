# -*- coding: utf-8 -*-
"""SC-34 错误看板聚合层（从零实现的最小可验收版本）。

数据源是 ``telemetry.ClientEvent`` 真实入库数据——**不使用任何 fixture**
（``ERROR_FIXTURE_PATH`` 在当前源码树不存在，本模块也不引入该机制）。

口径说明（事件层没有"总使用人数/总使用时长"，不许编造）：
- 错误率 = 该版本 ``error/crash/video_error`` 事件数 / 该版本全部 telemetry
  事件数 × 100；分母为 0 → ``None``。
- 受影响学生 = ``student_id`` 去重计数，空白（匿名/未填）不计入。
- 指纹样本只输出白名单键并截断，不回传完整崩溃栈，不含学生姓名。

所有函数都是**纯函数**：接受 ``ClientEvent`` 实例或同形 dict 的可迭代对象，
不查库、不依赖请求对象；与 ``dashboard/repair_queue.py`` 同一套取值兼容约定。
输出全部可直接 ``json.dumps``（时间已转 ISO 字符串，``+08:00``）。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping

# 契约 §3.8 / repair_queue 同款：时间一律固定 +08:00。
TZ_CN = timezone(timedelta(hours=8))

# 错误事件白名单：ClientEvent 现有三类（log/crash/video_error）里的非日志类；
# "error" 是为将来新增类型预留，当前枚举里不存在也不影响本口径。
ERROR_EVENT_TYPES = frozenset({"error", "crash", "video_error"})

DEFAULT_LIMIT = 10
BUCKETS = ("day", "hour")

# 样本 payload 白名单：看板定位只需错误摘要；堆栈全文/作答内容/姓名不回传
# （与 telemetry_visibility._safe_payload 同一口径，另加 message/error_type）。
PAYLOAD_ALLOWED_KEYS = (
    "course",
    "bvid",
    "p",
    "failure_reason",
    "reason_code",
    "error_type",
    "message",
    "exception",
)
MAX_SAMPLE_CHARS = 160

_STACK_MARKERS = ("Traceback (most recent call last)", 'File "')
_STACK_MARKER2 = "File '"


# --------------------------------------------------------------------------- #
# 取值助手：同时兼容 ClientEvent 实例与 dict（同 repair_queue._get）
# --------------------------------------------------------------------------- #
def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _as_text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _as_dt(value: Any) -> datetime | None:
    """统一成 +08:00 的 aware datetime；解析不了返回 None。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str) and value.strip():
        try:
            moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=TZ_CN)
    return moment.astimezone(TZ_CN)


def _iso(value: datetime | None) -> str | None:
    return value.replace(microsecond=0).isoformat() if value else None


def _sanitize_text(value: Any) -> str:
    """截断 + 堆栈脱敏：像崩溃栈的文本整段替换为占位符。"""
    if value is None:
        return ""
    text = value if isinstance(value, str) else str(value)
    if any(marker in text for marker in _STACK_MARKERS) or _STACK_MARKER2 in text:
        return "[stack elided]"
    if len(text) > MAX_SAMPLE_CHARS:
        return text[:MAX_SAMPLE_CHARS] + "…"
    return text


def sanitize_payload(payload: Any) -> dict[str, Any]:
    """白名单键 + 截断/脱敏；非 Mapping 或空输入返回空 dict。"""
    if not isinstance(payload, Mapping):
        return {}
    out: dict[str, Any] = {}
    for key in PAYLOAD_ALLOWED_KEYS:
        if key in payload and payload[key] not in (None, ""):
            out[key] = _sanitize_text(payload[key])
    return out


# --------------------------------------------------------------------------- #
# 聚合函数
# --------------------------------------------------------------------------- #
def version_rates(
    events: Iterable[Any],
    from_version: str | None = None,
    to_version: str | None = None,
) -> dict[str, float | None]:
    """按 ``app_version`` 计算错误率。

    错误率 = 该版本 error/crash/video_error 事件数 / 该版本全部 telemetry
    事件数 × 100（两位小数）；分母 0 → ``None``。``app_version`` 为空的事件
    进不了版本口径，不计入任何版本。

    ``from_version``/``to_version`` 给定时只统计这两个版本；请求的版本即使
    事件数为 0 也出现在结果里（值为 ``None``）——这是"分母 0 → None"的入口。
    """
    wanted = {v for v in (from_version, to_version) if v}
    totals: dict[str, int] = {}
    errors: dict[str, int] = {}
    for event in events:
        version = _as_text(_get(event, "app_version"))
        if not version:
            continue
        if wanted and version not in wanted:
            continue
        totals[version] = totals.get(version, 0) + 1
        if _as_text(_get(event, "event_type")) in ERROR_EVENT_TYPES:
            errors[version] = errors.get(version, 0) + 1

    rates: dict[str, float | None] = {
        version: round(errors.get(version, 0) / total * 100, 2) if total else None
        for version, total in totals.items()
    }
    for version in wanted:
        if version not in rates:
            rates[version] = None
    return rates


def top_fingerprints(
    events: Iterable[Any],
    version: str | None = None,
    limit: int = DEFAULT_LIMIT,
) -> list[dict[str, Any]]:
    """按 ``fingerprint`` 聚合，取上报次数最多的前 ``limit`` 条。

    每条含 ``count`` / ``event_type`` / ``latest_payload_sample``（白名单 +
    截断脱敏，不含学生姓名与完整崩溃栈）/ ``first_seen`` / ``last_seen``。
    ``limit <= 0`` 返回空列表。
    """
    if limit is None or limit <= 0:
        return []
    groups: dict[str, dict[str, Any]] = {}
    for event in events:
        if version is not None and _as_text(_get(event, "app_version")) != version:
            continue
        fingerprint = _as_text(_get(event, "fingerprint"))
        if not fingerprint:
            continue
        created = _as_dt(_get(event, "created_at"))
        group = groups.setdefault(
            fingerprint,
            {
                "count": 0,
                "event_type": "",
                "first_seen": None,
                "last_seen": None,
                "_latest_at": None,
                "_latest_payload": {},
            },
        )
        group["count"] += 1
        event_type = _as_text(_get(event, "event_type"))
        if event_type:
            group["event_type"] = event_type
        if created:
            if group["first_seen"] is None or created < group["first_seen"]:
                group["first_seen"] = created
            if group["last_seen"] is None or created > group["last_seen"]:
                group["last_seen"] = created
            if group["_latest_at"] is None or created >= group["_latest_at"]:
                group["_latest_at"] = created
                group["_latest_payload"] = _get(event, "payload") or {}
        elif group["_latest_at"] is None and not group["_latest_payload"]:
            group["_latest_payload"] = _get(event, "payload") or {}

    items = [
        {
            "fingerprint": fingerprint,
            "count": group["count"],
            "event_type": group["event_type"],
            "latest_payload_sample": sanitize_payload(group["_latest_payload"]),
            "first_seen": _iso(group["first_seen"]),
            "last_seen": _iso(group["last_seen"]),
        }
        for fingerprint, group in groups.items()
    ]
    items.sort(key=lambda item: (-item["count"], item["fingerprint"]))
    return items[:limit]


def trend(
    events: Iterable[Any],
    version: str | None = None,
    bucket: str = "day",
) -> list[dict[str, Any]]:
    """按服务端 ``created_at`` 日/小时聚合 error/crash/video_error 事件数。

    ``bucket`` 只接受 ``"day"`` / ``"hour"``（``BUCKETS``），其余值抛
    ``ValueError``（视图层负责把用户输入拦在 400）。返回按桶升序的
    ``{"bucket": 键, "count": 数}`` 列表，只含出现过错误事件的桶。
    """
    if bucket not in BUCKETS:
        raise ValueError(f"bucket 必须是 {'/'.join(BUCKETS)} 之一，收到 {bucket!r}")
    counts: dict[str, int] = {}
    for event in events:
        if version is not None and _as_text(_get(event, "app_version")) != version:
            continue
        if _as_text(_get(event, "event_type")) not in ERROR_EVENT_TYPES:
            continue
        created = _as_dt(_get(event, "created_at"))
        if created is None:
            continue
        key = created.strftime("%Y-%m-%d") if bucket == "day" else created.strftime("%Y-%m-%dT%H")
        counts[key] = counts.get(key, 0) + 1
    return [{"bucket": key, "count": counts[key]} for key in sorted(counts)]


def affected_students(events: Iterable[Any], version: str | None = None) -> int:
    """按 ``student_id`` 去重计数受影响学生；空白（匿名/未填）不计入。"""
    students: set[str] = set()
    for event in events:
        if version is not None and _as_text(_get(event, "app_version")) != version:
            continue
        student_id = _as_text(_get(event, "student_id"))
        if student_id:
            students.add(student_id)
    return len(students)


def compare_versions(events: Iterable[Any], a: str, b: str) -> dict[str, Any]:
    """比较两个版本的错误率：rates + delta（b − a）+ direction。

    任一版本分母为 0（无事件）→ ``delta`` / ``direction`` 为 ``None``。
    ``direction``：``up``（新版本错误率更高）/ ``down`` / ``flat``。
    """
    rates = version_rates(events, from_version=a, to_version=b)
    rate_a = rates.get(a)
    rate_b = rates.get(b)
    if rate_a is None or rate_b is None:
        delta = None
        direction = None
    else:
        delta = round(rate_b - rate_a, 2)
        direction = "up" if delta > 0 else ("down" if delta < 0 else "flat")
    return {
        "a": a,
        "b": b,
        "rate_a": rate_a,
        "rate_b": rate_b,
        "delta": delta,
        "direction": direction,
    }


def _version_key(version: str) -> tuple:
    """版本号排序键：数字段按数值比（如 0.12.10 > 0.12.9），非数字段按字符串比。"""
    key = []
    for part in version.replace("-", ".").split("."):
        if part.isdigit():
            key.append((0, int(part), ""))
        else:
            key.append((1, 0, part))
    return tuple(key)


def default_version_pair(events: Iterable[Any]) -> tuple[str, str] | None:
    """默认对比版本对：事件里 distinct 的 app_version 按版本号升序取最后两个。

    返回 (旧版本 a, 新版本 b)；不足两个版本返回 None。
    灰度场景下不用手动传 ?from_version=&to_version= 即可回溯新版错误率
    是否高于旧版（SC-34 #5）。
    """
    versions = {_as_text(_get(event, "app_version")) for event in events}
    versions.discard("")
    if len(versions) < 2:
        return None
    ordered = sorted(versions, key=_version_key)
    return (ordered[-2], ordered[-1])
