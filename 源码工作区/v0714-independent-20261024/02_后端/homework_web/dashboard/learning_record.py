# -*- coding: utf-8 -*-
"""SC-14 学习记录 MD 生成器：事件 → 日统计 →《学习过程记录{日期}.md》。

统计口径全部取自 ``02_后端/docs/metrics.md`` 六项指标（SC-31 唯一真相），
窗口按日；正确率记"未设置"（metrics.md §4：逐题判分未落库，本期不展示）。
有效时长口径与 SC-33 一致：心跳空档阈值 30.0 秒、时间基准服务端
``server_epoch``（这里用 ``client_event_at`` 有则取之、无则取 ``created_at``，
只作审计与分日，不参与累计以外的判定）。

本模块是纯函数：输入已取好的事件（ClientEvent 行、``values()`` 字典或
测试用的普通字典），输出统计值与 MD 文本，不碰 request、不写数据库，
可被固定事件序列单测直接调用。

事件去重：同一 ``dedup_key`` 只计一次；无 dedup_key 时按
（事件类型，视频标识，事件时间秒，payload 规范 JSON）去重。
"""
from __future__ import annotations

import io
import json
import zipfile
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from telemetry.models import LEARNING_EVENT_TYPES

DAY_TZ = ZoneInfo("Asia/Shanghai")
HEARTBEAT_GAP_MAX_SECONDS = 30.0

LEARNING_RISK_HIGH = "高"
LEARNING_RISK_MID = "中"
LEARNING_RISK_STABLE = "稳"
LEARNING_RISK_UNSET = "未设置"


def _event_at(event: Any) -> datetime | None:
    """事件时间：client_event_at 优先，created_at 兜底；字符串解析为 aware 时间。"""
    if isinstance(event, dict):
        raw = event.get("client_event_at") or event.get("created_at")
    else:
        raw = getattr(event, "client_event_at", None) or getattr(event, "created_at", None)
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=timezone.utc)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
    return None


def _event_field(event: Any, name: str, default: Any = "") -> Any:
    if isinstance(event, dict):
        return event.get(name, default)
    return getattr(event, name, default)


def _payload(event: Any) -> dict[str, Any]:
    raw = _event_field(event, "payload", {})
    return raw if isinstance(raw, dict) else {}


def video_key_of(payload: dict[str, Any]) -> str:
    """视频标识：payload video_key 优先，否则 bvid:p，否则空。"""
    if payload.get("video_key"):
        return str(payload["video_key"])
    bvid = str(payload.get("bvid") or "")
    if bvid:
        return f"{bvid}:{payload.get('p', '')}"
    return ""


def normalize_event(event: Any) -> dict[str, Any] | None:
    """把一条事件归一成字典；非学习事件返回 None。"""
    event_type = str(_event_field(event, "event_type", ""))
    if event_type not in LEARNING_EVENT_TYPES:
        return None
    at = _event_at(event)
    return {
        "event_type": event_type,
        "student_id": str(_event_field(event, "student_id", "")),
        "video_key": video_key_of(_payload(event)),
        "at": at,
        "day": at.astimezone(DAY_TZ).date() if at is not None else None,
        "payload": _payload(event),
        "dedup_key": _event_field(event, "dedup_key", None),
    }


def _dedup_key(normalized: dict[str, Any]) -> str:
    if normalized.get("dedup_key"):
        return f"dk:{normalized['dedup_key']}"
    at = normalized["at"].isoformat() if normalized["at"] is not None else ""
    return "ev:" + json.dumps(
        [normalized["event_type"], normalized["video_key"], at, normalized["payload"]],
        ensure_ascii=False,
        sort_keys=True,
    )


def compute_daily_stats(
    events: Iterable[Any],
    *,
    day: date,
    target_video_count: int | None = None,
    target_duration_seconds: float | None = None,
) -> dict[str, Any]:
    """算某日的六指标统计值（metrics.md §1–§6，窗口按日）。

    - 完成率：分子 = 当日有 video_end 的去重视频数，分母 = target_video_count；
      未给目标数时返回 None（"未设置"，不编 0.0）。
    - 按时率：学习事件里无截止时间，返回 None（"未设置"）。
    - 有效时长：心跳 interval_seconds 之和，单条心跳贡献封顶
      30.0 × merged_count 秒（SC-33 空档阈值）；有效观看比需目标总时长才出。
    - 正确率：None（"未设置"，metrics.md §4：逐题判分未落库）。
    - 剩余视频数：target_video_count − 已完成视频数（下限 0）；无目标数时 None。
    - 风险：当日无 submit 事件 → ["not_submitted"]（metrics.md §6）；
      学习风险按完成率分档（<60 高、<80 中、否则稳），无完成率时"未设置"。
    """
    from dashboard.selectors import completion_rate

    seen: set[str] = set()
    rows: list[dict[str, Any]] = []
    for event in events:
        normalized = normalize_event(event)
        if normalized is None or normalized["day"] != day:
            continue
        key = _dedup_key(normalized)
        if key in seen:
            continue
        seen.add(key)
        rows.append(normalized)

    by_type = Counter(row["event_type"] for row in rows)
    started_videos = {row["video_key"] for row in rows if row["event_type"] == "video_start" and row["video_key"]}
    completed_videos = {row["video_key"] for row in rows if row["event_type"] == "video_end" and row["video_key"]}
    distinct_videos = {
        row["video_key"]
        for row in rows
        if row["event_type"] in {"learning_heartbeat", "video_start", "video_end"} and row["video_key"]
    }
    effective_seconds = 0.0
    for row in rows:
        if row["event_type"] != "learning_heartbeat":
            continue
        interval = float(row["payload"].get("interval_seconds", 0) or 0)
        merged = int(row["payload"].get("merged_count", 1) or 1)
        effective_seconds += min(max(interval, 0.0), HEARTBEAT_GAP_MAX_SECONDS * max(merged, 1))
    effective_seconds = round(effective_seconds, 1)

    rate = None
    if target_video_count is not None:
        rate = completion_rate(len(completed_videos), target_video_count)
    watch_ratio = None
    if target_duration_seconds:
        watch_ratio = round(100 * effective_seconds / float(target_duration_seconds), 1)
    remaining = None
    if target_video_count is not None:
        remaining = max(0, int(target_video_count) - len(completed_videos))
    submits = by_type.get("submit", 0)
    risk_flags: list[str] = []
    if submits == 0:
        risk_flags.append("not_submitted")
    if rate is None:
        learning_risk = LEARNING_RISK_UNSET
    elif rate < 60.0:
        learning_risk = LEARNING_RISK_HIGH
    elif rate < 80.0:
        learning_risk = LEARNING_RISK_MID
    else:
        learning_risk = LEARNING_RISK_STABLE

    return {
        "date": day.isoformat(),
        "event_count": len(rows),
        "by_type": {name: by_type.get(name, 0) for name in sorted(LEARNING_EVENT_TYPES)},
        "distinct_videos": len(distinct_videos),
        "started_videos": len(started_videos),
        "completed_videos": len(completed_videos),
        "video_starts": by_type.get("video_start", 0),
        "video_ends": by_type.get("video_end", 0),
        "heartbeats": by_type.get("learning_heartbeat", 0),
        "submits": submits,
        "pastes": by_type.get("paste", 0),
        "page_stays": by_type.get("page_stay", 0),
        "effective_seconds": effective_seconds,
        "completion_rate": rate,
        "on_time_rate": None,
        "effective_watch_ratio": watch_ratio,
        "accuracy_rate": None,
        "remaining_video_count": remaining,
        "risk_flags": risk_flags,
        "learning_risk": learning_risk,
    }


def _pct(value: float | None) -> str:
    return "未设置" if value is None else f"{value}%"


def render_daily_md(student_id: str, day: date, stats: dict[str, Any]) -> str:
    """渲染《学习过程记录{日期}.md》。统计值全部来自 compute_daily_stats。"""
    lines = [
        f"# 学习过程记录{day.isoformat()}",
        "",
        f"- 学生：{student_id}",
        f"- 日期：{day.isoformat()}",
        f"- 事件总数：{stats['event_count']}",
        "",
        "## 指标（口径见 metrics.md §1–§6，窗口按日）",
        "",
        "| 指标 | 值 |",
        "| --- | --- |",
        f"| 完成率 | {_pct(stats['completion_rate'])} |",
        f"| 按时率 | {_pct(stats['on_time_rate'])} |",
        f"| 有效时长（秒） | {stats['effective_seconds']} |",
        f"| 有效观看比 | {_pct(stats['effective_watch_ratio'])} |",
        f"| 正确率 | {_pct(stats['accuracy_rate'])} |",
        f"| 剩余视频数 | {'未设置' if stats['remaining_video_count'] is None else stats['remaining_video_count']} |",
        f"| 学习风险 | {stats['learning_risk']} |",
        "",
        "## 事件明细",
        "",
        f"- 视频开始：{stats['video_starts']} 次；视频结束：{stats['video_ends']} 次",
        f"- 学习心跳：{stats['heartbeats']} 次；页面停留：{stats['page_stays']} 次",
        f"- 提交：{stats['submits']} 次；粘贴（只计次数）：{stats['pastes']} 次",
        f"- 涉及视频：{stats['distinct_videos']} 个；已完成视频：{stats['completed_videos']} 个",
        "",
    ]
    if stats["risk_flags"]:
        lines.append(f"风险标记：{ '、'.join(stats['risk_flags'])}")
        lines.append("")
    if stats["event_count"] == 0:
        lines.append("当日无学习事件。")
        lines.append("")
    lines.append("说明：正确率未设置——逐题判分尚未落库，本期不展示正确率；")
    lines.append("粘贴事件只记发生次数，不记粘贴内容；不记录作答正文、不截屏、不记录按键内容。")
    lines.append("")
    return "\n".join(lines)


def build_daily_md(
    events: Iterable[Any],
    student_id: str,
    day: date,
    *,
    target_video_count: int | None = None,
    target_duration_seconds: float | None = None,
) -> tuple[dict[str, Any], str]:
    """算统计值并渲染当日 MD，返回 (stats, markdown)。"""
    stats = compute_daily_stats(
        events,
        day=day,
        target_video_count=target_video_count,
        target_duration_seconds=target_duration_seconds,
    )
    return stats, render_daily_md(student_id, day, stats)


def build_week_pack(
    events: Iterable[Any],
    student_id: str,
    week_start: date,
    *,
    target_video_count: int | None = None,
    target_duration_seconds: float | None = None,
) -> tuple[bytes, list[str]]:
    """按学生按周取 7 天 MD 打 zip。缺失日照常出一份"当日无学习事件"MD，
    保证包内恒为 7 个文件。返回 (zip_bytes, [文件名])。"""
    events = list(events)
    buffer = io.BytesIO()
    filenames: list[str] = []
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for offset in range(7):
            day = week_start + timedelta(days=offset)
            _, text = build_daily_md(
                events,
                student_id,
                day,
                target_video_count=target_video_count,
                target_duration_seconds=target_duration_seconds,
            )
            name = f"学习过程记录{day.isoformat()}.md"
            zf.writestr(name, text)
            filenames.append(name)
    return buffer.getvalue(), filenames


__all__ = [
    "DAY_TZ",
    "HEARTBEAT_GAP_MAX_SECONDS",
    "LEARNING_EVENT_TYPES",
    "build_daily_md",
    "build_week_pack",
    "compute_daily_stats",
    "normalize_event",
    "render_daily_md",
    "video_key_of",
]
