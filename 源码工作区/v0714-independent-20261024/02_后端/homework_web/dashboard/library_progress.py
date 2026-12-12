# -*- coding: utf-8 -*-
"""教师端按作业（学习库条目）分模块进度：只读聚合服务（2026-12-13 新增）。

分组口径：按 ``LibraryItem`` 分组，不按 ``Assignment`` 分组——申领是
一人建一份 Assignment，按 Assignment 分组会把同一门课拆成一人一组。

统一口径（本页即统一口径，2026-12-13 定）：
- 分母：``ClaimRecord.status`` ∈ {active, extended, completed, overdue}
  的申领，按（姓名，学校）去重取最新一条（claimed_at 最新、同刻 id 大者）；
  withdrawn / abandoned 单列展示、不进分母（同一人已有分母内申领时，
  旧的退回/放弃记录是历史，不再重复单列）。
- 全局排除：过 ``exclusions.is_excluded``（与日报 EX 同构的 32 人），
  被排除者不进分母、不进名单（只在服务结果里记 excluded_count 供核对，
  页面不列姓名）。
- 集数分母：``len(list_episodes(source_md))`` 再剔除标题带验证/可选
  标记的集，不用 ``LibraryItem.episode_count``（人工填写、会过期）。
  无视频 URL 的验证卡本来就进不了 list_episodes；带 URL 的验证题靠
  标题标记过滤（见 VERIFICATION_MARKERS / OPTIONAL_MARKERS）。
  可选集不算未完成：与验证题同一路剔除，不进集数分母。
- recognized：复用 ``library_unlocks.recognized_evidence``
  （baseline | watched | filled | submitted，看完算做完）。
  谱系清单（manifest）缺失时传 ``{}`` 继续算 watched/filled/submitted，
  并在结果里标 ``baseline_missing=True``（页面标注“基线暂缺”）；
  ``progress_available=False``（评审库读不到或集数为 0）单列
  “进度暂不可用”，不计入未开始，也不拿 0% 误导。
- 分桶：已完成 = recognized >= 总集 或 status=completed；
  进行中 = 0 < recognized < 总集 或有提交记录；
  未开始 = recognized=0 且无提交且 start_at <= now；
  未到开始（start_at > now 且 recognized=0 且无提交）单列；
  逾期是正交标记（status=overdue，或已过截止且未完成），不占分桶。
- 首次提交：``submissions`` 台账 MIN(received_at)。直查认领建的
  Assignment 的 assignment_key；旧包（换包前提交、assignment_key 对不上）
  靠 review_results.extra_json 里的 video_key / video_id 证据匹配到本包
  集数，再经 submissions.review_result_id 回溯 received_at。
  台账里没有回执时首次提交为空（不拿 review 的 checked_at 冒充回执）。

与 caliber / 看板分母的对齐情况（2026-12-13 核查）：
- 能对齐的已对齐：全局排除走 exclusions（与日报/caliber 同一份名单）；
  完成率走 ``selectors.completion_rate``（SC-23 唯一实现）；recognized
  与闯关解锁、逐卡进度同一套证据口径。
- 不能硬对齐的注明：caliber.py 的分母是日报谱系在册人数
  （lineage_rows_kept，由 digest 外部传入、程序算出；12-12 退出名单
  落地后日报分母 88），selectors.active_students() 是 Profile 在册
  人数（107 口径）——两者都是“人”的分母；本页分母是“申领了这门课的
  人”，维度不同，硬凑 88 会把没申领的人算进某门课的完成率。
  caliber.py 是日报生成前自检的纯函数、active_students 被看板/报表
  多处共用，本轮都不动；本页只保证排除名单、完成率公式、recognized
  证据三处与它们同源。

性能：列表页批量加载——条目 1 查、申领 1 查、评审库（review_results /
student_cloud_profiles / submissions）按姓名集合批量查、manifest 只读
一次；逐人只做内存计算，不逐人查库。recognized_evidence 的评审证据
经新增可选参数 review_evidence 注入（默认行为不变，见 library_unlocks）。

本模块只读：不写任何表、不写任何文件。
"""
from __future__ import annotations

import json
from datetime import datetime

from django.conf import settings
from django.utils import timezone

from . import selectors
from .course_lineage import episode_key
from .exclusions import is_excluded
from .library_unlocks import _load_manifest, _video_id, list_episodes, recognized_evidence
from .models import ClaimRecord, LibraryItem
from .review_repository import ReviewDataError, _readonly_connection

# 进分母的申领状态；withdrawn / abandoned 单列。
DENOMINATOR_STATUSES = (
    ClaimRecord.Status.ACTIVE,
    ClaimRecord.Status.EXTENDED,
    ClaimRecord.Status.COMPLETED,
    ClaimRecord.Status.OVERDUE,
)
SEPARATE_STATUSES = (
    ClaimRecord.Status.WITHDRAWN,
    ClaimRecord.Status.ABANDONED,
)

# 标题标记：带这些标记的集是验证题/可选集，不进集数分母。
# 只认明确标记，不认裸“验证”二字——“实验验证方法”这类正常课名不能误伤；
# 也不认课名后缀的验证括注：电子 143 集里有 9 集正常课名带该后缀
# （如“电源纹波的测量方法”一集），2026-12-13 课程册标题带回后
# 若按后缀剔除会把分母误报成 134。
VERIFICATION_MARKERS = (
    "验证题", "验证卡", "验证集", "链路验证", "同步验证",
    "【验证】", "[验证]",
)
OPTIONAL_MARKERS = (
    "可选集", "选做集", "【可选】", "[可选]", "（可选）", "(可选)",
    "【选做】", "[选做]", "（选做）", "(选做)",
)

BUCKET_LABELS = {
    "completed": "已完成",
    "in_progress": "进行中",
    "not_started": "未开始",
    "not_yet_started": "未到开始",
    "unavailable": "进度暂不可用",
}

# 证据构成展示顺序与中文名（与 library_unlocks 的四路证据一一对应）。
EVIDENCE_LABELS = (
    ("baseline", "基线"),
    ("watched", "看完"),
    ("filled", "填完"),
    ("submitted", "提交"),
)

# review_results 批量查的列集：与 library_unlocks._load_review_evidence
# 同一份 wanted，老评审库缺列时只查有的列。改一处须同步另一处。
_REVIEW_WANTED_COLUMNS = (
    "id", "student_name", "school_name", "assignment_name",
    "learning_day_key", "upload_id", "checked_at", "created_at",
    "extra_json", "submission_id", "receipt_no",
)


def required_episodes(source_markdown: str) -> tuple[list[dict], int]:
    """必做集列表 + 被验证/可选标记剔除的集数。

    集数分母 = len(返回列表)。无视频 URL 的卡进不了 list_episodes，
    天然不在分母里；这里只再剔标题带明确标记的。
    """
    episodes = list_episodes(source_markdown or "")
    kept = []
    filtered = 0
    for episode in episodes:
        title = str(episode.get("title") or "")
        if any(marker in title for marker in VERIFICATION_MARKERS + OPTIONAL_MARKERS):
            filtered += 1
            continue
        kept.append(episode)
    return kept, filtered


def _identity(student_id, school_name) -> tuple[str, str]:
    """身份键（姓名，学校）：strip 后比对（selectors.identity_key 同口径，
    只是顺序按申领记录的字段顺序）。"""
    return (str(student_id or "").strip(), str(school_name or "").strip())


def _chunks(values, size=400):
    values = list(values)
    for start in range(0, len(values), size):
        yield values[start:start + size]


def _bulk_review_data(identities: set[tuple[str, str]]) -> dict:
    """批量读评审库：一次连接、三张表按姓名集合查，内存里按身份分组。

    返回 {identity: {"profiles": [...], "reviews": [...],
    "submissions": [...], "available": bool}}。
    评审库文件读不到（ReviewDataError）时全部 available=False，
    调用方据此把人单列“进度暂不可用”，不把空证据当未开始。
    表不存在（老库）按无此证据处理、available 仍为 True，
    与 _load_review_evidence 的降级口径一致。
    """
    result = {
        identity: {"profiles": [], "reviews": [], "submissions": [], "available": True}
        for identity in identities
    }
    if not identities:
        return result
    names = sorted({name for name, _school in identities if name})
    if not names:
        return result
    try:
        with _readonly_connection(settings.REVIEW_DATABASE_PATH) as connection:
            tables = {
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "review_results" in tables:
                columns = {
                    str(row["name"])
                    for row in connection.execute(
                        "PRAGMA table_info(review_results)"
                    ).fetchall()
                }
                selected = [name for name in _REVIEW_WANTED_COLUMNS if name in columns]
                if selected and "student_name" in columns:
                    for chunk in _chunks(names):
                        placeholders = ",".join("?" for _ in chunk)
                        rows = connection.execute(
                            "SELECT " + ", ".join(selected) + " FROM review_results "
                            "WHERE student_name IN (%s)" % placeholders,
                            tuple(chunk),
                        ).fetchall()
                        for row in rows:
                            identity = _identity(row["student_name"], row["school_name"])
                            if identity in result:
                                result[identity]["reviews"].append(dict(row))
            if "student_cloud_profiles" in tables:
                for chunk in _chunks(names):
                    placeholders = ",".join("?" for _ in chunk)
                    rows = connection.execute(
                        "SELECT student_name, school_name, snapshot_json "
                        "FROM student_cloud_profiles "
                        "WHERE student_name IN (%s)" % placeholders,
                        tuple(chunk),
                    ).fetchall()
                    for row in rows:
                        identity = _identity(row["student_name"], row["school_name"])
                        if identity in result:
                            result[identity]["profiles"].append(dict(row))
            if "submissions" in tables:
                columns = {
                    str(row["name"])
                    for row in connection.execute(
                        "PRAGMA table_info(submissions)"
                    ).fetchall()
                }
                wanted = ("school_name", "student_name", "assignment_key",
                          "received_at", "review_result_id")
                selected = [name for name in wanted if name in columns]
                if "student_name" in columns and "received_at" in columns:
                    for chunk in _chunks(names):
                        placeholders = ",".join("?" for _ in chunk)
                        rows = connection.execute(
                            "SELECT " + ", ".join(selected) + " FROM submissions "
                            "WHERE student_name IN (%s)" % placeholders,
                            tuple(chunk),
                        ).fetchall()
                        for row in rows:
                            identity = _identity(row["student_name"], row["school_name"])
                            if identity in result:
                                result[identity]["submissions"].append(dict(row))
    except ReviewDataError:
        for entry in result.values():
            entry["available"] = False
    return result


def _review_episode_keys(row) -> tuple[set[str], set[str]]:
    """从一条 review 的 extra_json 提取 (video_key 集, video_id 集)。

    提取口径与 recognized_evidence 的 submitted 路完全一致
    （answer_window_evidence 的 video_url/video_id、answers 的值、
    progress_marker.video_id），保证“旧包匹配”与 recognized 认的是
    同一批提交，不会出现进度认了、首次提交却对不上的情况。
    """
    try:
        extra = json.loads(str(row.get("extra_json") or "{}"))
    except (TypeError, ValueError):
        extra = {}
    if not isinstance(extra, dict):
        extra = {}
    video_ids: set[str] = set()
    direct_keys: set[str] = set()
    for item in (extra.get("answer_window_evidence") or []):
        if not isinstance(item, dict):
            continue
        video_url = str(item.get("video_url") or "").strip()
        item_video_id = str(item.get("video_id") or "").strip()
        if item_video_id:
            video_ids.add(item_video_id)
        if video_url and item_video_id == _video_id(video_url):
            key = episode_key(video_url)
            if key:
                direct_keys.add(str(key))
    answers = extra.get("answers")
    if isinstance(answers, dict):
        video_ids.update(
            str(value).strip() for value in answers.values() if str(value).strip()
        )
    marker = extra.get("progress_marker")
    if not video_ids and isinstance(marker, dict) and marker.get("video_id"):
        video_ids.add(str(marker["video_id"]).strip())
    return direct_keys, video_ids


def _parse_received_at(raw):
    """received_at 解析：台账里有 '2026-10-28 21:51:23' 与 ISO 两种写法。
    解析不了返回 None（调用方退回字符串比较，不丢这条回执）。"""
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = timezone.localtime(parsed).replace(tzinfo=None)
    return parsed


def _first_submission(claim, identity_data, episodes) -> tuple[str | None, bool]:
    """(首次提交显示串或 None, 是否有提交记录)。

    直查：submissions.assignment_key == 认领建的 Assignment.assignment_id。
    旧包：review 的 video_key/video_id 证据匹配到本包集数，再经
    submissions.review_result_id 回溯 received_at（MIN）。
    有 review 记录但台账无回执：has_submission=True、首次提交为空。
    """
    assignment = claim.assignment
    assignment_key = str(assignment.assignment_id or "").strip() if assignment else ""
    episode_keys = {
        str(episode.get("video_key")) for episode in episodes if episode.get("video_key")
    }
    vid_counts: dict[str, int] = {}
    for episode in episodes:
        vid = str(episode.get("video_id") or "")
        if vid:
            vid_counts[vid] = vid_counts.get(vid, 0) + 1
    unique_vids = {vid for vid, count in vid_counts.items() if count == 1}

    matched_review_ids = set()
    has_submission = False
    for row in identity_data["reviews"]:
        if assignment_key and str(row.get("assignment_key") or "").strip() == assignment_key:
            has_submission = True
            if row.get("id") is not None:
                matched_review_ids.add(row["id"])
            continue
        direct_keys, video_ids = _review_episode_keys(row)
        if direct_keys & episode_keys or video_ids & unique_vids:
            has_submission = True
            if row.get("id") is not None:
                matched_review_ids.add(row["id"])

    received = []
    for row in identity_data["submissions"]:
        if assignment_key and str(row.get("assignment_key") or "").strip() == assignment_key:
            has_submission = True
            received.append(str(row.get("received_at") or "").strip())
        elif row.get("review_result_id") in matched_review_ids:
            received.append(str(row.get("received_at") or "").strip())
    received = [value for value in received if value]
    if not received:
        return None, has_submission

    def _sort_key(value):
        parsed = _parse_received_at(value)
        return (0, parsed) if parsed is not None else (1, value)

    earliest = min(received, key=_sort_key)
    parsed = _parse_received_at(earliest)
    display = parsed.strftime("%Y-%m-%d %H:%M") if parsed else earliest
    return display, True


def _dedupe_claims(claims):
    """按（姓名，学校）去重：分母内取最新；无分母内申领的人，
    withdrawn/abandoned 最新一条进单列。返回 (分母 dict, 单列 dict)。"""
    denominator: dict[tuple[str, str], ClaimRecord] = {}
    separate: dict[tuple[str, str], ClaimRecord] = {}
    # claimed_at 最新优先、同刻 id 大者优先：排序后先到者胜。
    ordered = sorted(
        claims,
        key=lambda claim: (claim.claimed_at or claim.start_at, claim.id),
        reverse=True,
    )
    for claim in ordered:
        identity = _identity(claim.student_id, claim.school_name)
        if claim.status in DENOMINATOR_STATUSES:
            denominator.setdefault(identity, claim)
        elif claim.status in SEPARATE_STATUSES:
            separate.setdefault(identity, claim)
    for identity in list(separate):
        if identity in denominator:
            del separate[identity]
    return denominator, separate


def _student_row(claim, episodes, identity_data, manifest, now):
    identity = _identity(claim.student_id, claim.school_name)
    total = len(episodes)
    evidence, progress_available = recognized_evidence(
        student_id=identity[0],
        school_name=identity[1],
        episodes=episodes,
        manifest=manifest,
        review_evidence=(
            identity_data["profiles"],
            identity_data["reviews"],
            identity_data["available"],
        ),
    )
    recognized = sum(1 for marks in evidence if marks)
    evidence_counts = {
        name: sum(1 for marks in evidence if name in marks)
        for name, _label in EVIDENCE_LABELS
    }
    first_submission_at, has_submission = _first_submission(
        claim, identity_data, episodes,
    )
    if claim.status == ClaimRecord.Status.COMPLETED or (
        progress_available and total > 0 and recognized >= total
    ):
        bucket = "completed"
    elif not progress_available:
        bucket = "unavailable"
    elif claim.start_at is not None and claim.start_at > now \
            and recognized == 0 and not has_submission:
        bucket = "not_yet_started"
    elif recognized > 0 or has_submission:
        bucket = "in_progress"
    else:
        bucket = "not_started"
    is_overdue = bucket != "completed" and (
        claim.status == ClaimRecord.Status.OVERDUE
        or (claim.deadline_at is not None and claim.deadline_at < now)
    )
    percent = None
    if progress_available and total > 0:
        percent = round(100.0 * min(recognized, total) / total, 1)
    return {
        "name": identity[0],
        "school": identity[1],
        "claim_id": claim.claim_id,
        "status": claim.status,
        "status_label": claim.get_status_display(),
        "pending_confirm": claim.assignment is None,
        "assignment_id": claim.assignment.assignment_id if claim.assignment else "",
        "recognized": recognized,
        "total": total,
        "percent": percent,
        "evidence_counts": evidence_counts,
        "evidence_text": " · ".join(
            "%s %s" % (label, evidence_counts[name]) for name, label in EVIDENCE_LABELS
        ),
        "bucket": bucket,
        "bucket_label": BUCKET_LABELS[bucket],
        "is_overdue": is_overdue,
        "start_at": claim.start_at,
        "deadline_at": claim.deadline_at,
        "first_submission_at": first_submission_at,
        "has_submission": has_submission,
        "progress_available": progress_available,
    }


def _build(items, *, now=None):
    now = now or timezone.now()
    items = list(items)
    claims_by_item: dict[int, list[ClaimRecord]] = {item.pk: [] for item in items}
    if items:
        for claim in ClaimRecord.objects.filter(
            library_item__in=items,
        ).select_related("assignment", "library_item"):
            claims_by_item.setdefault(claim.library_item_id, []).append(claim)

    # 先去重 + 排除，定下要查评审库的身份集合，再批量查一次。
    per_item = {}
    identities: set[tuple[str, str]] = set()
    for item in items:
        denominator, separate = _dedupe_claims(claims_by_item.get(item.pk, []))
        excluded_count = 0
        for group in (denominator, separate):
            for identity in list(group):
                if is_excluded(identity[1], identity[0]):
                    del group[identity]
                    excluded_count += 1
        per_item[item.pk] = (denominator, separate, excluded_count)
        identities.update(denominator)
    review_data = _bulk_review_data(identities)

    manifest = _load_manifest()
    baseline_missing = manifest is None
    if baseline_missing:
        # 清单缺失传 {}：基线证据暂缺，watched/filled/submitted 照算，
        # 页面标注“基线暂缺”，不把整页打成进度不可用。
        manifest = {}

    rows = []
    for item in items:
        denominator, separate, excluded_count = per_item[item.pk]
        episodes, filtered_count = required_episodes(
            item.source_md.source_markdown if item.source_md_id else "",
        )
        students = [
            _student_row(
                claim, episodes,
                review_data.get(identity, {
                    "profiles": [], "reviews": [], "submissions": [],
                    "available": True,
                }),
                manifest, now,
            )
            for identity, claim in denominator.items()
        ]
        # 教师先处理要紧的：逾期在前，其次百分比低在前（不可用排最后），
        # 同档按姓名稳定排序。
        students.sort(key=lambda row: (
            0 if row["is_overdue"] else 1,
            row["percent"] if row["percent"] is not None else 101.0,
            row["school"], row["name"],
        ))
        withdrawn_students = [
            {
                "name": identity[0],
                "school": identity[1],
                "claim_id": claim.claim_id,
                "status": claim.status,
                "status_label": claim.get_status_display(),
                "pending_confirm": claim.assignment is None,
                "start_at": claim.start_at,
                "deadline_at": claim.deadline_at,
            }
            for identity, claim in sorted(separate.items())
        ]
        counts = {bucket: 0 for bucket in BUCKET_LABELS}
        for row in students:
            counts[row["bucket"]] += 1
        percents = [row["percent"] for row in students if row["percent"] is not None]
        rows.append({
            "item": item,
            "library_item_id": item.library_item_id,
            "title": item.title,
            "course_key": item.course_key,
            "item_status_label": item.get_status_display(),
            "total_episodes": len(episodes),
            "filtered_episodes": filtered_count,
            "claimed_count": len(students),
            "completed_count": counts["completed"],
            "in_progress_count": counts["in_progress"],
            "not_started_count": counts["not_started"],
            "not_yet_started_count": counts["not_yet_started"],
            "unavailable_count": counts["unavailable"],
            "withdrawn_count": len(withdrawn_students),
            "overdue_count": sum(1 for row in students if row["is_overdue"]),
            "completion_rate": selectors.completion_rate(
                counts["completed"], len(students),
            ),
            "average_percent": (
                round(sum(percents) / len(percents), 1) if percents else None
            ),
            "excluded_count": excluded_count,
            "students": students,
            "withdrawn_students": withdrawn_students,
        })
    return {"rows": rows, "baseline_missing": baseline_missing}


def build_library_progress(*, now=None):
    """列表页数据：全部学习库条目（含下架、含零申领）逐条汇总。"""
    items = LibraryItem.objects.select_related("source_md").order_by(
        "course_key", "id",
    )
    return _build(items, now=now)


def build_library_item_progress(item, *, now=None):
    """详情页数据：单个条目的汇总 + 逐人行（结构与列表行一致）。"""
    result = _build([item], now=now)
    return {
        "row": result["rows"][0] if result["rows"] else None,
        "baseline_missing": result["baseline_missing"],
    }
