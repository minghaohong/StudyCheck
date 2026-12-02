# -*- coding: utf-8 -*-
"""SC-44 视频可播放率：6 类失败分类统计 + 每周修复 Top3（纯函数层）。

数据源与口径来源（不另造一套分类法，全部对齐现有键名与契约）：
- 事件形态：``telemetry.ClientEvent``（``event_type`` ∈ log / crash /
  video_error；``payload`` / ``fingerprint`` / ``student_id`` /
  ``app_version`` / ``created_at``），见 ``telemetry/models.py``。
- 视频失败原因码：``docs/client_errors_api.md`` §3（L4 约定），
  契约键 ``payload["failure_reason"]``，仅三值：
  ``invalid_video_link`` / ``video_unavailable`` / ``non_video_direct_link``。
  兜底键顺序与 ``dashboard/repair_queue.py`` 一致：
  ``failure_reason`` → ``reason_code`` → ``reason``。
- 错误事件集合与 ``dashboard/error_analytics.py`` 的
  ``ERROR_EVENT_TYPES``（error / crash / video_error）一致；
  ``log`` 事件不是失败，不计入分类（单独计数备查）。

6 类分类法（闭合：每个 error/crash/video_error 事件恰落一类）：
1. ``video_unavailable`` —— 视频不可用（下架/失效）
2. ``non_video_direct_link`` —— 非视频直链
3. ``invalid_video_link`` —— 无效视频链接
4. ``video_error_unknown_reason`` —— video_error 但原因码缺失或不在三值
   枚举（含经三键兜底后仍无效；与 repair_queue 的 ``invalid_reason``
   计数同口径，见其 ``_reason_detail``）
5. ``client_crash`` —— crash 事件（客户端崩溃导致播放中断；事件层没有
   “是否发生在播放中”的字段，故本类按事件类型归类，不假装能区分）
6. ``other_error`` —— ``error`` 类型事件（error_analytics 已预留该类型，
   当前 ``ClientEvent.EventType`` 枚举里尚无此值，故今日计数恒为 0；
   口径先立住，未来新增类型直接落入，不用改分类法）

可播放率（SC-44-3/4）为什么本模块算不出真实值：
- 事件层只有失败事件（log / crash / video_error），**没有播放尝试 /
  播放成功事件**（契约 §3 与 ``telemetry_sink.py`` 均无此类上报），
  “首次可播放率 = 首次播放成功 / 首次播放尝试”缺分母与分子；
- 灰度也未跑（0.13.0 上线冻结，见 SC-34 #5 BLOCKED：缺测试服/生产灰度
  真实数据）。``first_playable_rate`` 只做缺口判定：扫不到尝试类事件
  就返回 ``rate=None`` + 缺口原因，绝不硬编统计值。
- ``week_over_week_delta`` 只比较“失败事件数”的周间变化，且两周都
  必须有真实观测才出 delta；fixture 周不能当第 2/4 周的证据。

本模块是纯函数：不查库、不依赖 Django ORM、不读 fixture；
输入为 ClientEvent 实例或同形 dict。输出全部可直接 ``json.dumps``。
命令行（样例输出用 fixture 跑，输出文件自带 fixture 标注）：
    python -m dashboard.playback_rate --sample=fixtures/h2_error_fixture.json --out=out.json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

# 契约 §3.8 / error_analytics / repair_queue 同款：时间一律固定 +08:00。
TZ_CN = timezone(timedelta(hours=8))

SCHEMA = "studycheck.playback_rate.v1"

# L4 契约三值（client_errors_api.md §3）；兜底键顺序与 repair_queue 一致。
REASON_CODES = frozenset(
    {"invalid_video_link", "video_unavailable", "non_video_direct_link"}
)
REASON_KEYS = ("failure_reason", "reason_code", "reason")

# 与 error_analytics.ERROR_EVENT_TYPES 一致的失败事件集合。
FAILURE_EVENT_TYPES = frozenset({"error", "crash", "video_error"})

FAILURE_CLASSES = (
    "video_unavailable",
    "non_video_direct_link",
    "invalid_video_link",
    "video_error_unknown_reason",
    "client_crash",
    "other_error",
)

CLASS_LABELS = {
    "video_unavailable": "视频不可用",
    "non_video_direct_link": "非视频直链",
    "invalid_video_link": "无效视频链接",
    "video_error_unknown_reason": "视频失败原因码缺失或未知",
    "client_crash": "客户端崩溃致播放中断",
    "other_error": "其他错误类型（预留）",
}

# 播放尝试类事件（首次可播放率的分母/分子来源）。当前契约与上报端均无
# 此类事件，first_playable_rate 据此判缺口；未来埋点落地后直接扩这里。
PLAYBACK_ATTEMPT_EVENT_TYPES = frozenset(
    {"video_played", "playback_start", "playback_success", "playback_attempt"}
)

DEFAULT_TOP_LIMIT = 3


# --------------------------------------------------------------------------- #
# 取值助手：同时兼容 ClientEvent 实例与 dict（同 error_analytics._get）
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


def _payload(event: Any) -> dict:
    payload = _get(event, "payload") or {}
    return payload if isinstance(payload, Mapping) else {}


def _reason_of(event: Any) -> str | None:
    """按 failure_reason → reason_code → reason 兜底取原因码。

    与 repair_queue._reason_detail 同顺序；值不在三值枚举返回 None
    （调用方归入 video_error_unknown_reason）。
    """
    payload = _payload(event)
    for key in REASON_KEYS:
        raw = _as_text(payload.get(key))
        if raw:
            return raw if raw in REASON_CODES else None
    return None


def _week_start(moment: datetime) -> str:
    """ISO 周一为周起始（+08:00 下的本地日期）。"""
    monday = moment.date() - timedelta(days=moment.weekday())
    return monday.isoformat()


# --------------------------------------------------------------------------- #
# SC-44-1：6 类失败分类
# --------------------------------------------------------------------------- #
def classify_event(event: Any) -> str | None:
    """单个事件的失败类别；非失败事件（log / 未知类型）返回 None。

    - video_error → 三值原因码本身，或 video_error_unknown_reason；
    - crash → client_crash；error → other_error。
    """
    event_type = _as_text(_get(event, "event_type"))
    if event_type == "video_error":
        reason = _reason_of(event)
        return reason if reason is not None else "video_error_unknown_reason"
    if event_type == "crash":
        return "client_crash"
    if event_type == "error":
        return "other_error"
    return None


def _share(count: int, total: int) -> float | None:
    return round(count / total * 100, 2) if total else None


def classify_counts(
    events: Iterable[Any],
    version: str | None = None,
) -> dict[str, Any]:
    """6 类失败分类统计。

    返回 ``classes``（6 类全列，计数为 0 也列出）+ 总量与排除计数：
    ``total_events``（版本过滤后事件总数）、``total_failures``（落入 6 类
    的事件数）、``excluded_log_events``（log 事件数）、
    ``excluded_unknown_type_events``（未知 event_type 数）。
    每类含 ``count`` / ``share_pct``（占 total_failures 的百分比，两位小数；
    total 为 0 时为 None）/ ``affected_students``（student_id 去重，空白不计，
    与 error_analytics.affected_students 同口径）。
    """
    counts: dict[str, int] = {cls: 0 for cls in FAILURE_CLASSES}
    students: dict[str, set] = {cls: set() for cls in FAILURE_CLASSES}
    total_events = 0
    excluded_log = 0
    excluded_unknown = 0
    for event in events:
        if version is not None and _as_text(_get(event, "app_version")) != version:
            continue
        total_events += 1
        cls = classify_event(event)
        if cls is None:
            if _as_text(_get(event, "event_type")) == "log":
                excluded_log += 1
            else:
                excluded_unknown += 1
            continue
        counts[cls] += 1
        student_id = _as_text(_get(event, "student_id"))
        if student_id:
            students[cls].add(student_id)

    total_failures = sum(counts.values())
    return {
        "schema": SCHEMA,
        "version": version,
        "total_events": total_events,
        "total_failures": total_failures,
        "excluded_log_events": excluded_log,
        "excluded_unknown_type_events": excluded_unknown,
        "classes": [
            {
                "class": cls,
                "label": CLASS_LABELS[cls],
                "count": counts[cls],
                "share_pct": _share(counts[cls], total_failures),
                "affected_students": len(students[cls]),
            }
            for cls in FAILURE_CLASSES
        ],
    }


# --------------------------------------------------------------------------- #
# SC-44-2：每周修复 Top3
# --------------------------------------------------------------------------- #
def weekly_top3(
    events: Iterable[Any],
    version: str | None = None,
    limit: int = DEFAULT_TOP_LIMIT,
) -> list[dict[str, Any]]:
    """按 ISO 周聚合失败事件，每周输出修复 Top ``limit``。

    每周含 ``week_start``（周一，YYYY-MM-DD）/ ``week_end``（周日）/
    ``total_failures`` / ``top``（按 count 降序、count 相同时按 class 键
    升序，保证并列时输出稳定）/ ``classes_observed``（当周出现过的类别数）。
    每条 top 含 ``class`` / ``label`` / ``count`` / ``share_pct``（占当周
    total_failures）/ ``affected_students``。
    无 ``created_at``（解析失败）的失败事件不进任何周，计入
    ``excluded_no_timestamp``（汇总在每条周记录之外、由调用方在
    ``build_weekly_report`` 里汇总；本函数只返回周列表）。
    ``limit <= 0`` 返回空列表。
    """
    if limit is None or limit <= 0:
        return []
    weeks: dict[str, dict[str, Any]] = {}
    for event in events:
        if version is not None and _as_text(_get(event, "app_version")) != version:
            continue
        cls = classify_event(event)
        if cls is None:
            continue
        created = _as_dt(_get(event, "created_at"))
        if created is None:
            continue
        start = _week_start(created)
        bucket = weeks.setdefault(
            start,
            {
                "counts": {c: 0 for c in FAILURE_CLASSES},
                "students": {c: set() for c in FAILURE_CLASSES},
            },
        )
        bucket["counts"][cls] += 1
        student_id = _as_text(_get(event, "student_id"))
        if student_id:
            bucket["students"][cls].add(student_id)

    out: list[dict[str, Any]] = []
    for start in sorted(weeks):
        bucket = weeks[start]
        total = sum(bucket["counts"].values())
        ranked = sorted(
            (
                {
                    "class": cls,
                    "label": CLASS_LABELS[cls],
                    "count": bucket["counts"][cls],
                    "share_pct": _share(bucket["counts"][cls], total),
                    "affected_students": len(bucket["students"][cls]),
                }
                for cls in FAILURE_CLASSES
                if bucket["counts"][cls] > 0
            ),
            key=lambda item: (-item["count"], item["class"]),
        )
        monday = datetime.fromisoformat(start).date()
        out.append(
            {
                "week_start": start,
                "week_end": (monday + timedelta(days=6)).isoformat(),
                "total_failures": total,
                "classes_observed": len(ranked),
                "top": ranked[:limit],
            }
        )
    return out


def week_over_week_delta(
    weekly: list[dict[str, Any]],
    week_a: str,
    week_b: str,
) -> dict[str, Any]:
    """两周失败总数的变化（b − a）。

    任一周缺失 → ``delta`` / ``direction`` 为 None，``reason`` 为
    ``missing_week``；两周都在 → ``reason`` 为 None。``direction``：
    ``up``（失败变多）/ ``down`` / ``flat``。只比失败事件数，不推导
    可播放率（分母不存在，见 first_playable_rate）。
    """
    by_week = {week["week_start"]: week for week in weekly}
    total_a = by_week[week_a]["total_failures"] if week_a in by_week else None
    total_b = by_week[week_b]["total_failures"] if week_b in by_week else None
    if total_a is None or total_b is None:
        return {
            "week_a": week_a,
            "week_b": week_b,
            "total_a": total_a,
            "total_b": total_b,
            "delta": None,
            "direction": None,
            "reason": "missing_week",
        }
    delta = total_b - total_a
    return {
        "week_a": week_a,
        "week_b": week_b,
        "total_a": total_a,
        "total_b": total_b,
        "delta": delta,
        "direction": "up" if delta > 0 else ("down" if delta < 0 else "flat"),
        "reason": None,
    }


# --------------------------------------------------------------------------- #
# SC-44-3/4 缺口判定：首次可播放率（不硬编统计值）
# --------------------------------------------------------------------------- #
def first_playable_rate(events: Iterable[Any]) -> dict[str, Any]:
    """灰度用户首次可播放率：当前事件形态下算不出，返回缺口说明。

    口径：首次可播放率 = 首次播放成功人次 / 首次播放尝试人次。
    当前事件空间只有 log / crash / video_error，没有任何播放尝试 /
    成功事件（契约 §3 与 telemetry_sink 均无），故分母与分子都不存在。
    本函数扫描输入：扫到尝试类事件才进入“可算”分支，否则
    ``rate=None`` + ``reason="no_playback_attempt_events"``。
    解锁条件（写在输出里，供 verify 表引用）：
    1. 灰度跑起来且两个版本同时有真实事件流入；
    2. 客户端上报首次播放尝试/成功事件（新 event_type + 灰度 cohort 标识）。
    """
    attempts = 0
    successes = 0
    for event in events:
        event_type = _as_text(_get(event, "event_type"))
        if event_type in PLAYBACK_ATTEMPT_EVENT_TYPES:
            attempts += 1
            if event_type in ("video_played", "playback_success"):
                successes += 1
    if attempts == 0:
        return {
            "rate": None,
            "reason": "no_playback_attempt_events",
            "attempts": 0,
            "successes": 0,
            "unlock": [
                "灰度跑起来：测试服/生产灰度用户真实事件流入（两个版本同时有数据）",
                "客户端上报首次播放尝试/成功事件（新 event_type，如 video_played）+ 灰度 cohort 标识",
                "连续观测：第 2 周与第 4 周两个观测点齐了才能比提升",
            ],
        }
    return {
        "rate": round(successes / attempts * 100, 2),
        "reason": None,
        "attempts": attempts,
        "successes": successes,
        "unlock": [],
    }


# --------------------------------------------------------------------------- #
# 汇总报告 + CLI（样例输出入口；默认读 fixture 并标注来源）
# --------------------------------------------------------------------------- #
def build_weekly_report(
    events: Iterable[Any],
    version: str | None = None,
    limit: int = DEFAULT_TOP_LIMIT,
) -> dict[str, Any]:
    """SC-44-1 + SC-44-2 的汇总输出：分类统计 + 每周 Top3 + 缺口判定。"""
    events = list(events)
    counts = classify_counts(events, version=version)
    weekly = weekly_top3(events, version=version, limit=limit)
    no_timestamp = sum(
        1
        for event in events
        if classify_event(event) is not None and _as_dt(_get(event, "created_at")) is None
    )
    comparison = None
    if len(weekly) >= 2:
        comparison = week_over_week_delta(weekly, weekly[0]["week_start"], weekly[-1]["week_start"])
    return {
        "schema": SCHEMA,
        "generated_at": _iso(datetime.now(TZ_CN)),
        "version": version,
        "classify_counts": counts,
        "weekly_top3": weekly,
        "excluded_no_timestamp": no_timestamp,
        "first_vs_last_week": comparison,
        "first_playable_rate": first_playable_rate(events),
    }


def _load_events(path: Path) -> list:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(data, dict):
        return data.get("events", [])
    return data


def main(argv: list[str] | None = None) -> int:
    """CLI：``python -m dashboard.playback_rate --sample=<fixture> --out=<json>``。

    输出 JSON 自带 ``source`` 标注（fixture 路径 + “全部为造数据”提醒），
    样例输出不得当作真实统计值引用。
    """
    parser = argparse.ArgumentParser(description="SC-44 视频可播放率周报（fixture 样例）")
    parser.add_argument("--sample", required=True, help="事件 JSON（fixture）路径")
    parser.add_argument("--out", required=True, help="输出 JSON 路径")
    parser.add_argument("--version", default=None, help="只统计该 app_version")
    parser.add_argument("--limit", type=int, default=DEFAULT_TOP_LIMIT)
    args = parser.parse_args(argv)

    sample_path = Path(args.sample)
    events = _load_events(sample_path)
    report = build_weekly_report(events, version=args.version, limit=args.limit)
    report["source"] = {
        "kind": "fixture",
        "path": str(sample_path),
        "note": "全部为造数据（h2_error_fixture.json 原注），不是真实灰度统计值；仅演示分类与 Top3 生成逻辑。",
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {out_path} ({len(events)} events)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
