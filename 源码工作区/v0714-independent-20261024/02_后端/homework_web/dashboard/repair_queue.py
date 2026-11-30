# -*- coding: utf-8 -*-
"""H2 待修复视频清单导出（`studycheck.video_repair_queue.v1`）。

契约：``docs/h2_repair_queue_contract.md``（2026-11-30 定稿）。

设计约束（照任务卡 T-B1）：
- ``build_repair_queue`` 是**纯函数**，不查库、不依赖 Django ORM；
  输入可以是 ``ClientEvent`` 实例，也可以是 fixture 里的 dict。
- 每条输出正好是契约 §3 的 15 个字段（必填 14 + 可选 ``other_bvids``），
  键一个不少也一个不多。``confidence`` 是可选注解，不参与 15 字段核算，故默认不输出。
- 去重键 ``(assignment_id, bvid, p)``：同一键在结果里只出现一次（契约 §3.7 / §5.1）。
- **默认不截断**（``max_groups=None``）。契约只按条数分批（``items ≤ 500``），
  没有"≤ N 组"的限制；早期任务卡里的"10 组上限"来源存疑，已废弃。
  需要截断的调用方须显式传 ``max_groups``，此时会打 WARNING（不许静默丢组）。
  契约也未定义 "other" 桶（合成桶没有合法 bvid/p，会直接触发 K3 整份拒收），
  故只截断不合并。

聚合在本模块内本地实现：仓库内不存在 ``dashboard/error_analytics.py``
（``_video_top`` / ``_software_top`` 也不存在），故**不 import 任何既有聚合函数**。
待 T-A1 把真实数据源（``ClientEvent`` 查询 + ``EventFingerprint`` 计数）接进来时，
只需在调用方把事件列表喂进 ``build_repair_queue``，本模块无需改动。

命令行：
    python -m dashboard.repair_queue --sample=fixtures/h2_error_fixture.json --out=out.json
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping
from urllib.parse import parse_qsl, urlsplit

logger = logging.getLogger(__name__)

SCHEMA = "studycheck.video_repair_queue.v1"
CONTRACT_VERSION = SCHEMA
QUEUE_KIND = "video"

# 契约 §3.8 / 裁决 4：时间一律固定 +08:00，禁止 Z 结尾。
TZ_CN = timezone(timedelta(hours=8))

# 契约 §5.2：主因优先级写死，不得调整。
REASON_PRIORITY = ("video_unavailable", "non_video_direct_link", "invalid_video_link")
REASON_CODES = frozenset(REASON_PRIORITY)

VIDEO_EVENT_TYPE = "video_error"
MAX_SAMPLE_EVENTS = 20
# 契约不限制组数（只限制 items ≤ 500 条/批），故默认不截断。
DEFAULT_MAX_GROUPS: int | None = None

# 契约 §3.1（14 个必填）+ §3.2（1 个可选）= 15。
ITEM_REQUIRED_FIELDS = (
    "assignment_id",
    "group_id",
    "course",
    "bvid",
    "p",
    "reason_code",
    "reason_codes_extra",
    "uploader",
    "affected_students",
    "first_seen",
    "last_seen",
    "sample_event_ids",
    "old_url",
    "duration_seconds",
)
ITEM_OPTIONAL_FIELDS = ("other_bvids",)
ITEM_FIELDS = ITEM_REQUIRED_FIELDS + ITEM_OPTIONAL_FIELDS

_BVID_RE = re.compile(r"^BV[0-9A-Za-z]{10}$")


# --------------------------------------------------------------------------- #
# 取值助手：同时兼容 ClientEvent 实例与 dict
# --------------------------------------------------------------------------- #
def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _payload(event: Any) -> dict:
    payload = _get(event, "payload") or {}
    return payload if isinstance(payload, Mapping) else {}


def _as_int(value: Any) -> int | None:
    """转 int；布尔值视为非法（契约 §3.1 #5，Python 里 bool 是 int 子类）。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _as_text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _as_str_list(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    out: list[str] = []
    for item in value:
        text = _as_text(item)
        if text and text not in out:
            out.append(text)
    return out


def _to_cn_iso(value: Any) -> str | None:
    """统一成 ``YYYY-MM-DDTHH:MM:SS+08:00``；解析不了返回 None。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        moment = value
        if moment.tzinfo is None:  # 无时区按契约口径视为 +08:00
            moment = moment.replace(tzinfo=TZ_CN)
        return moment.astimezone(TZ_CN).replace(microsecond=0).isoformat()
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=TZ_CN)
        return moment.astimezone(TZ_CN).replace(microsecond=0).isoformat()
    return None


def group_key_of(event: Any) -> tuple[str, str, int] | None:
    """事件归属的 ``(assignment_id, bvid, p)``；不合格返回 None。"""
    assignment_id = _as_text(_get(event, "assignment_id"))
    payload = _payload(event)
    bvid = _as_text(payload.get("bvid"))
    part = _as_int(payload.get("p"))
    if not assignment_id or not _BVID_RE.match(bvid) or part is None or part < 1:
        return None
    return assignment_id, bvid, part


def reason_of(event: Any) -> str | None:
    """主因；不在三值白名单返回 None。"""
    return _reason_detail(event)[0]


def _reason_detail(event: Any) -> tuple[str | None, str | None]:
    """返回 ``(原因码, 实际取值的键名)``。

    契约键是 ``failure_reason``。上游目前普遍写 ``reason_code``，这里按
    ``failure_reason`` → ``reason_code`` → ``reason`` 的顺序兜底——不兜底会把
    上游的格式错误变成我们的"零产出"。但兜底会留痕（``KEY_FALLBACK`` 告警），
    否则"上游 100% 不合规"这件事会被静默吸收。
    """
    payload = _payload(event)
    for key in ("failure_reason", "reason_code", "reason"):
        raw = _as_text(payload.get(key))
        if raw:
            return (raw if raw in REASON_CODES else None), key
    return None, None


def course_of(event: Any) -> str:
    """事件的课程名（``payload.course`` / ``course_name``）。"""
    payload = _payload(event)
    return _as_text(payload.get("course")) or _as_text(payload.get("course_name"))


def group_id_of(assignment_id: str, bvid: str, part: int) -> str:
    """契约 §3.1 #2：``VID-{assignment_id}-{bvid}-p{p}``，**不含 reason_code**。"""
    return f"VID-{assignment_id}-{bvid}-p{part}"


_VIDEO_PATH_RE = re.compile(r"/video/(BV[0-9A-Za-z]{10})")
_VIDEO_HOSTS = frozenset(
    {"bilibili.com", "www.bilibili.com", "m.bilibili.com", "www.m.bilibili.com"}
)


def normalize_old_url(url: str) -> str:
    """契约 §3.6.2 的八条规范化规则。

    scheme 统一 https；host 统一 ``www.bilibili.com``；路径统一 ``/{BV}/``；
    ``p`` 不补零；丢弃 ``t`` / ``vd_source`` 等非定位参数；去尾斜杠；BV 大小写保持原样。

    非视频形态（合集页、专栏页等，路径里取不到 BV）**原样返回**——规范化只抹写法差异，
    不抹 host 与路径结构，把 ``space.bilibili.com`` 改写成视频域反而是错的。
    """
    url = (url or "").strip()
    if not url:
        return ""
    parsed = urlsplit(url)
    if (parsed.hostname or "").lower() not in _VIDEO_HOSTS:
        return url
    match = _VIDEO_PATH_RE.search(parsed.path or "")
    if not match:
        return url
    bvid = match.group(1)
    part = None
    for key, value in parse_qsl(parsed.query, keep_blank_values=False):
        if key == "p":
            try:
                part = int(value)
            except ValueError:
                part = None
    if part is not None and part < 1:
        part = None
    suffix = f"?p={part}" if part is not None else ""
    return f"https://www.bilibili.com/video/{bvid}/{suffix}"


def _explicit_old_url(payload: Mapping) -> str:
    """H2 显式给出的 URL；**禁止反查工程文件**（契约 §3.6.1，反查会让断言恒真）。"""
    return normalize_old_url(_as_text(payload.get("old_url")) or _as_text(payload.get("url")))


# --------------------------------------------------------------------------- #
# 聚合
# --------------------------------------------------------------------------- #
def _collect(events: Iterable[Any]) -> tuple[dict[tuple[str, str, int], dict], dict[str, Any]]:
    """聚合成桶；同时统计被丢掉的原始事件，避免"静默少数据"。"""
    buckets: dict[tuple[str, str, int], dict] = {}
    stats: dict[str, Any] = {
        "video_events": 0,
        "non_video": 0,
        "invalid_key": 0,
        "invalid_reason": 0,
        "no_timestamp": 0,
        "fallback_keys": {},
        "invalid_key_groups": set(),
    }
    for event in events:
        if _as_text(_get(event, "event_type")) != VIDEO_EVENT_TYPE:
            stats["non_video"] += 1
            continue
        stats["video_events"] += 1
        # 契约键是 failure_reason；上游若写成 reason_code，计数留痕（自清除告警）。
        _, source_key = _reason_detail(event)
        if source_key and source_key != "failure_reason":
            fallback_keys = stats["fallback_keys"]
            fallback_keys[source_key] = fallback_keys.get(source_key, 0) + 1

        key = group_key_of(event)
        if key is None:
            # assignment_id 空、bvid 不符 BV+10、p 非正整数（含 bool）
            stats["invalid_key"] += 1
            assignment_id = _as_text(_get(event, "assignment_id"))
            bvid = _as_text(_payload(event).get("bvid"))
            part = _as_int(_payload(event).get("p"))
            if assignment_id and bvid and part is not None:
                # 与 group_id 同口径：(assignment_id, bvid, p)，含 bvid、不含 course/reason。
                stats["invalid_key_groups"].add((assignment_id, bvid, part))
            continue
        reason, _ = _reason_detail(event)
        if reason is None:
            stats["invalid_reason"] += 1
            continue
        timestamp = _to_cn_iso(_get(event, "client_event_at") or _get(event, "created_at"))
        if timestamp is None:
            # 无时间戳的条目无法给出契约必填的 first_seen/last_seen，跳过。
            stats["no_timestamp"] += 1
            continue

        payload = _payload(event)
        bucket = buckets.setdefault(
            key,
            {
                "assignment_id": key[0],
                "bvid": key[1],
                "p": key[2],
                "reasons": [],
                "student_ids": set(),
                "timestamps": [],
                "sample_event_ids": [],
                "course": "",
                "uploader": "",
                "old_url": "",
                "duration_seconds": 0,
                "other_bvids": [],
                "occurrences": 0,
            },
        )
        bucket["occurrences"] += 1
        if reason not in bucket["reasons"]:
            bucket["reasons"].append(reason)

        student_id = _as_text(_get(event, "student_id"))
        if student_id:
            bucket["student_ids"].add(student_id)

        bucket["timestamps"].append(timestamp)

        # sample_event_ids 元素按契约取 dedup_key；退化时用 fingerprint 保证非空。
        event_id = _as_text(_get(event, "dedup_key")) or _as_text(_get(event, "fingerprint"))
        if event_id and event_id not in bucket["sample_event_ids"]:
            if len(bucket["sample_event_ids"]) < MAX_SAMPLE_EVENTS:
                bucket["sample_event_ids"].append(event_id)

        if not bucket["course"]:
            bucket["course"] = _as_text(payload.get("course")) or _as_text(
                payload.get("course_name")
            )
        if not bucket["uploader"]:
            bucket["uploader"] = _as_text(payload.get("uploader"))
        if not bucket["old_url"]:
            bucket["old_url"] = _explicit_old_url(payload)
        if not bucket["duration_seconds"]:
            duration = _as_int(payload.get("duration_seconds"))
            if duration is None:
                duration = _as_int(payload.get("duration"))
            if duration is not None and duration >= 0:
                bucket["duration_seconds"] = duration
        if not bucket["other_bvids"]:
            bucket["other_bvids"] = [
                item for item in _as_str_list(payload.get("other_bvids")) if _BVID_RE.match(item)
            ]

    return buckets, stats


def _finalize(bucket: dict) -> dict:
    ordered = sorted(bucket["reasons"], key=REASON_PRIORITY.index)
    timestamps = sorted(bucket["timestamps"])
    reason = ordered[0]
    # old_url：显式原值优先（已规范化）；否则按主因决定。
    # 主因是 non_video_direct_link 时**输出空串**——该类问题的原链接压根不是视频
    # （合集页/专栏/直播回放），从 (bvid, p) 合成不出那种地址，硬合成会让这批
    # 100% 被判 url_mismatch。空串是契约 §3.1 #12 认可的豁免值（K3 跳过等值校验）。
    # 多原因时按**主因**判断：主因 video_unavailable + 附加 non_video 不豁免，仍合成。
    if bucket["old_url"]:
        old_url, synthesized = bucket["old_url"], False
    elif reason == "non_video_direct_link":
        old_url, synthesized = "", False
    else:
        old_url = f"https://www.bilibili.com/video/{bucket['bvid']}/?p={bucket['p']}"
        synthesized = True
    item = {
        "assignment_id": bucket["assignment_id"],
        "group_id": group_id_of(bucket["assignment_id"], bucket["bvid"], bucket["p"]),
        "course": bucket["course"],
        "bvid": bucket["bvid"],
        "p": bucket["p"],
        "reason_code": reason,
        "reason_codes_extra": ordered[1:],
        "uploader": bucket["uploader"],
        "affected_students": len(bucket["student_ids"]),
        "first_seen": timestamps[0],
        "last_seen": timestamps[-1],
        "sample_event_ids": bucket["sample_event_ids"][:MAX_SAMPLE_EVENTS],
        "old_url": old_url,
        "duration_seconds": 0 if reason == "non_video_direct_link" else bucket["duration_seconds"],
        "other_bvids": bucket["other_bvids"],
    }
    item["_occurrences"] = bucket["occurrences"]  # 排序用，输出前剔除
    item["_old_url_synthesized"] = synthesized
    return item


def build_repair_queue(
    events: Iterable[Any],
    max_groups: int | None = DEFAULT_MAX_GROUPS,
) -> list[dict]:
    """把事件聚合成待修复清单 ``items``。

    参数：
        events: ``ClientEvent`` 实例或 dict 的可迭代对象。
        max_groups: 组数上限；``None``（默认）表示不截断。显式截断时打 WARNING。

    返回：按 ``affected_students`` 降序排列的条目列表，每条正好 15 个契约字段。
    """
    buckets, stats = _collect(events)
    items = [_finalize(bucket) for bucket in buckets.values()]
    items.sort(
        key=lambda item: (
            -item["affected_students"],
            -item["_occurrences"],
            item["group_id"],
        )
    )

    total_groups = len(items)
    if max_groups is not None and total_groups > max_groups:
        logger.warning(
            "TRUNCATED: kept %d of %d groups, dropped %d groups "
            "(max_groups=%d；契约无组数上限，被丢的组永远不会被修复)",
            max_groups,
            total_groups,
            total_groups - max_groups,
            max_groups,
        )
        items = items[: max(0, max_groups)]

    synthesized = [item["group_id"] for item in items if item["_old_url_synthesized"]]
    if synthesized:
        logger.warning(
            "OLD_URL_SYNTHESIZED: %d of %d items 的 old_url 为合成值（契约 §3.6.1 只允许合成，"
            "禁止反查工程文件）: %s%s — 若工程侧写法非标准形态（`?p=` 前无斜杠、带 t/vd_source、"
            "http 等），K3 规范化后仍不相等会被判 url_mismatch",
            len(synthesized),
            len(items),
            ", ".join(synthesized[:5]),
            " ..." if len(synthesized) > 5 else "",
        )

    fallback_keys = stats["fallback_keys"]
    if fallback_keys:
        used = "、".join(f"payload.{key}" for key in sorted(fallback_keys))
        logger.warning(
            "KEY_FALLBACK: %d/%d 条视频事件使用 %s（契约键为 failure_reason），请上游修正",
            sum(fallback_keys.values()),
            stats["video_events"],
            used,
        )

    skipped = (
        stats["non_video"]
        + stats["invalid_key"]
        + stats["invalid_reason"]
        + stats["no_timestamp"]
    )
    if skipped:
        detail = {
            "non_video": stats["non_video"],
            "invalid_key": stats["invalid_key"],
            "invalid_reason": stats["invalid_reason"],
            "no_timestamp": stats["no_timestamp"],
        }
        # 整组消失：坏 bvid 的 (assignment_id, bvid, p) 在该组没有任何其他有效上报。
        live = {(key[0], key[1], key[2]) for key in buckets}
        lost_groups = stats["invalid_key_groups"] - live
        logger.warning(
            "SKIPPED_EVENTS: %d 条事件未进入清单 %s%s",
            skipped,
            detail,
            f"；其中 invalid_key 涉及 {len(lost_groups)} 个组整组消失（该组无其他有效上报）"
            if lost_groups
            else "",
        )

    for item in items:
        item.pop("_occurrences", None)
        item.pop("_old_url_synthesized", None)
    return items


def count_groups(events: Iterable[Any]) -> int:
    """只数分组数，不出条目、不打告警（供 CLI 报 ``groups_total``）。"""
    return len(_collect(events)[0])


def build_queue_document(
    events: Iterable[Any],
    *,
    course: str = "",
    generated_at: Any = None,
    source: Mapping | None = None,
    max_groups: int | None = DEFAULT_MAX_GROUPS,
) -> dict:
    """产出可直接交给 K3 的顶层文档（契约 §2.1 的 7 个必填键）。"""
    events = list(events)
    items = build_repair_queue(events, max_groups=max_groups)
    if not course:
        for event in events:
            candidate = _as_text(_payload(event).get("course")) or _as_text(
                _payload(event).get("course_name")
            )
            if candidate:
                course = candidate
                break
    # 契约 §3.1 #3：条目级 course 须与顶层 course 一致；不一致时台账对账会错位。
    courses = {item["course"] for item in items if item["course"]}
    if len(courses) > 1 or (course and courses - {course}):
        logger.warning(
            "COURSE_MISMATCH: items 跨 %d 个课程 %s，顶层 course=%r — "
            "契约要求条目 course 与顶层一致，按课程分文件投递",
            len(courses),
            sorted(courses),
            course,
        )
    payload = {
        "schema": SCHEMA,
        "contract_version": CONTRACT_VERSION,
        "queue_kind": QUEUE_KIND,
        "course": course,
        "generated_at": _to_cn_iso(generated_at) or datetime.now(TZ_CN).replace(microsecond=0).isoformat(),
        "source": dict(
            source
            or {
                "producer": "H2",
                "pipeline_version": "h2-agg-0.1.0",
                "h2_table": "h2_video_repair_queue",
                "batch_id": f"h2-queue-{datetime.now(TZ_CN):%Y%m%dT%H%M}",
            }
        ),
        "items": items,
    }
    return payload


def dumps_document(document: Mapping) -> str:
    """契约 §8.2：UTF-8 无 BOM、LF、``ensure_ascii=False``。"""
    return json.dumps(document, ensure_ascii=False, indent=2) + "\n"


# --------------------------------------------------------------------------- #
# 命令行入口
# --------------------------------------------------------------------------- #
def _load_sample(path: Path) -> list:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(data, dict):
        data = data.get("events", data.get("items", []))
    if not isinstance(data, list):
        raise ValueError(f"{path}: 期望事件数组或 {{'events': [...]}}")
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m dashboard.repair_queue",
        description="导出 H2 待修复视频清单（studycheck.video_repair_queue.v1）",
    )
    parser.add_argument("--sample", required=True, help="事件 fixture（JSON 数组或 {'events': [...]}）")
    parser.add_argument("--out", required=True, help="输出清单 JSON 路径")
    parser.add_argument(
        "--course",
        default="",
        help="按课程**过滤**，只导出该课程（单文件单课程）；缺省时若检出多课程则拒绝导出",
    )
    parser.add_argument(
        "--max-groups",
        type=int,
        default=None,
        help="组数上限，默认不截断（契约无组数限制，只限制 items ≤ 500 条/批）",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s", stream=sys.stderr)

    events = _load_sample(Path(args.sample))
    courses = sorted({course_of(event) for event in events if course_of(event)})
    if args.course:
        # --course 是**过滤器**，不是给顶层贴个标签。
        events = [event for event in events if course_of(event) == args.course]
        if not events:
            print(f"ERROR COURSE_EMPTY: 没有 course={args.course!r} 的事件", file=sys.stderr)
            return 2
    elif len(courses) > 1:
        # 宁可拒绝，也不产出"顶层标 A、条目含 B/C"的文档（§3.1 #3 要求两者一致）。
        print(
            f"ERROR COURSE_MIXED: items 跨 {len(courses)} 个课程 {courses}",
            file=sys.stderr,
        )
        print(
            "      契约要求单文件单课程（§3.1 #3）。请用 --course=<名称> 逐个导出，"
            "或按课程拆分 H2 输入。",
            file=sys.stderr,
        )
        return 2

    total_groups = count_groups(events)
    document = build_queue_document(events, course=args.course, max_groups=args.max_groups)
    exported = len(document["items"])
    Path(args.out).write_text(dumps_document(document), encoding="utf-8", newline="\n")

    key_counts: dict[tuple, int] = {}
    for item in document["items"]:
        key = (item["assignment_id"], item["bvid"], item["p"], item["reason_code"])
        key_counts[key] = key_counts.get(key, 0) + 1
    dedupe_max = max(key_counts.values()) if key_counts else 0

    print(f"events={len(events)}")
    print(f"mode={'truncated' if args.max_groups is not None else 'full'}")
    print(f"groups_total={total_groups}")
    print(f"groups_exported={exported}")
    if exported < total_groups:
        print(f"TRUNCATED: exported {exported} of {total_groups} groups, dropped {total_groups - exported}")
    print(f"fields_per_item={sorted(len(item) for item in document['items'])}")
    print(f"dedupe_max_per_key={dedupe_max}")
    print(f"out={args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
