# -*- coding: utf-8 -*-
"""教师端进度页“直接下发作业”区：只读聚合服务（2026-12-13 新增，081）。

背景：申领区（library_progress）只按 LibraryItem + ClaimRecord 聚合，
申领为 0 时整页全 0；但老师实际下发的作业在 Assignment 表里（直接
下发），那批作业的进度此前在进度页上看不到。本模块补这一区，
申领区口径与代码原样不动。

直接下发口径：
- 作业集合：Assignment.status ∈ {published, closed}，且没有任何
  ClaimRecord.assignment 指向它——申领建的 Assignment 只进申领区，
  不在本区重复出现（退回/放弃的申领同样如此）。草稿不展示。
- 收件人（下发人数分母）：audience.resolve_for_assignment() 现算，
  与发布向导/提醒名单同一份逻辑（含全局排除名单、排除学生、
  指定学生/分组/学校优先级）。不造申领记录、不写任何表。
- 集数分母：required_episodes(assignment.source_markdown)，与申领区
  同一实现（验证题/可选集标题标记剔除）。MD 里解析不出必做集时
  集数为 0，逐人单列“进度暂不可用”，不拿 0% 误导。
- recognized：复用 library_unlocks.recognized_evidence
  （baseline | watched | filled | submitted，看完算做完），经
  library_progress 的批量评审库读取注入，不逐人查库。
- 分桶：已完成 = recognized >= 总集；进行中 = 0 < recognized < 总集
  或有提交记录；未开始 = recognized=0 且无提交且已到开放时间；
  未到开始（opens_at > now 且 recognized=0 且无提交）单列；
  进度暂不可用（评审库读不到或集数为 0）单列，不计入未开始。
  逾期是正交标记（已过 deadline_at 且未完成），不占分桶。
- 首次提交：复用 library_progress._first_submission（提交台账
  MIN(received_at)，旧包靠 video_key/video_id 证据匹配回溯）。
- 完成率走 selectors.completion_rate（SC-23 唯一实现），
  平均进度只平均进度可读的人。

本模块只读：不写任何表、不写任何文件。
"""
from __future__ import annotations

from types import SimpleNamespace

from django.db.models import Exists, F, OuterRef
from django.utils import timezone

from . import selectors
from .audience import resolve_for_assignment
from .library_progress import (
    BUCKET_LABELS,
    EVIDENCE_LABELS,
    _bulk_review_data,
    _first_submission,
    required_episodes,
)
from .library_unlocks import _load_manifest, recognized_evidence
from .models import Assignment, ClaimRecord

DIRECT_STATUSES = (
    Assignment.Status.PUBLISHED,
    Assignment.Status.CLOSED,
)

_EMPTY_IDENTITY_DATA = {
    "profiles": [], "reviews": [], "submissions": [], "available": True,
}


def direct_assignments():
    """已发布/已关闭、且无申领记录指向的 Assignment（直接下发）。

    排序：截止时间升序（无截止排最后），同档新下发的在前，
    老师先看到快到期的。
    """
    claim_linked = ClaimRecord.objects.filter(assignment=OuterRef("pk"))
    return (
        Assignment.objects.filter(status__in=DIRECT_STATUSES)
        .exclude(Exists(claim_linked))
        .order_by(F("deadline_at").asc(nulls_last=True), "-id")
    )


def _student_row(assignment, profile, episodes, identity_data, manifest, now):
    # 身份键与 library_progress 一致：（姓名，学校）。
    identity = (
        str(profile.student_name or "").strip(),
        str(profile.school_name or "").strip(),
    )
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
    if total == 0:
        # MD 解析不出必做集：进度无从算起，单列不可用，不当未开始。
        progress_available = False
    recognized = sum(1 for marks in evidence if marks)
    evidence_counts = {
        name: sum(1 for marks in evidence if name in marks)
        for name, _label in EVIDENCE_LABELS
    }
    # _first_submission 只读 claim.assignment；直接下发没有申领记录，
    # 传一个只带 assignment 的替身，复用同一套首次提交口径。
    first_submission_at, has_submission = _first_submission(
        SimpleNamespace(assignment=assignment), identity_data, episodes,
    )
    if progress_available and total > 0 and recognized >= total:
        bucket = "completed"
    elif not progress_available:
        bucket = "unavailable"
    elif assignment.opens_at is not None and assignment.opens_at > now \
            and recognized == 0 and not has_submission:
        bucket = "not_yet_started"
    elif recognized > 0 or has_submission:
        bucket = "in_progress"
    else:
        bucket = "not_started"
    is_overdue = bucket != "completed" and (
        assignment.deadline_at is not None and assignment.deadline_at < now
    )
    percent = None
    if progress_available and total > 0:
        percent = round(100.0 * min(recognized, total) / total, 1)
    return {
        "name": identity[0],
        "school": identity[1],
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
        "first_submission_at": first_submission_at,
        "has_submission": has_submission,
        "progress_available": progress_available,
    }


def _build(assignments, *, now=None):
    now = now or timezone.now()
    assignments = list(assignments)

    # 先逐份解析收件人，定下要查评审库的身份集合，再批量查一次。
    per_assignment = []
    identities: set[tuple[str, str]] = set()
    for assignment in assignments:
        scope = resolve_for_assignment(assignment)
        profiles = scope["students"]
        per_assignment.append((assignment, scope, profiles))
        for profile in profiles:
            identities.add((
                str(profile.student_name or "").strip(),
                str(profile.school_name or "").strip(),
            ))
    review_data = _bulk_review_data(identities)

    manifest = _load_manifest()
    baseline_missing = manifest is None
    if baseline_missing:
        manifest = {}

    rows = []
    for assignment, scope, profiles in per_assignment:
        episodes, filtered_count = required_episodes(
            assignment.source_markdown or "",
        )
        students = [
            _student_row(
                assignment, profile, episodes,
                review_data.get((
                    str(profile.student_name or "").strip(),
                    str(profile.school_name or "").strip(),
                ), _EMPTY_IDENTITY_DATA),
                manifest, now,
            )
            for profile in profiles
        ]
        # 与申领区同排序：逾期在前，其次百分比低在前（不可用排最后）。
        students.sort(key=lambda row: (
            0 if row["is_overdue"] else 1,
            row["percent"] if row["percent"] is not None else 101.0,
            row["school"], row["name"],
        ))
        counts = {bucket: 0 for bucket in BUCKET_LABELS}
        for row in students:
            counts[row["bucket"]] += 1
        percents = [row["percent"] for row in students if row["percent"] is not None]
        rows.append({
            "assignment": assignment,
            "assignment_id": assignment.assignment_id,
            "title": assignment.title,
            "school_name": assignment.school_name,
            "status": assignment.status,
            "status_label": assignment.get_status_display(),
            "scope_mode_label": scope["mode_label"],
            "scope_note": scope["scope_note"],
            "opens_at": assignment.opens_at,
            "deadline_at": assignment.deadline_at,
            "total_episodes": len(episodes),
            "filtered_episodes": filtered_count,
            "recipient_count": len(students),
            "completed_count": counts["completed"],
            "in_progress_count": counts["in_progress"],
            "not_started_count": counts["not_started"],
            "not_yet_started_count": counts["not_yet_started"],
            "unavailable_count": counts["unavailable"],
            "overdue_count": sum(1 for row in students if row["is_overdue"]),
            "completion_rate": selectors.completion_rate(
                counts["completed"], len(students),
            ),
            "average_percent": (
                round(sum(percents) / len(percents), 1) if percents else None
            ),
            "students": students,
        })
    return {"rows": rows, "baseline_missing": baseline_missing}


def build_direct_progress(*, now=None):
    """列表区数据：全部已发布/已关闭直接下发作业逐份汇总。"""
    return _build(direct_assignments(), now=now)


def build_direct_assignment_progress(assignment, *, now=None):
    """详情页数据：单份直接下发作业的汇总 + 逐人行（结构与列表行一致）。"""
    result = _build([assignment], now=now)
    return {
        "row": result["rows"][0] if result["rows"] else None,
        "baseline_missing": result["baseline_missing"],
    }
