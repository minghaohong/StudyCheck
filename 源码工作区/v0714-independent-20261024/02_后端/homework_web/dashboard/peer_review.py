# -*- coding: utf-8 -*-
"""生生互评服务层（0.15.0 L5 新增）：分配 + 评分折算 + 放水标旗。

只新增：不改现有任何表 / 接口 / 模型；终审（``TeacherFeedback``）的
字段与流程一点不动，互评分只作教师终审的参考。

- 已提交的口径：评审库 ``review_results`` 里 ``assignment_key`` 等于
  ``Assignment.assignment_id`` 的行（与 ``claim_has_submission`` 同一
  键）；每人只取最新一条提交。未提交的学生没有互评资格：不在提交
  名单里就不会被分到份，也不会分给别人评。
- 同组循环分配：按学生所属 ``StudentGroup`` 分池（取该生第一个启用
  分组；无分组的进同校“未分组”池），池内按学生标识排序、循环取下
  ``reviews_per_student`` 个不同的人（跳过自己）。池子只有 1 人时分
  到 0 份、2 人时每人评对方 1 份——“每人评 2 份”是目标值，人不够
  时不凑数、不评自己。
- 评分：作业有带分值的量表（``dashboard.rubric`` 规范形）时，按分项
  合计折百分制；量表缺失/无分值时回退到直接交 0–100 总分（与
  ``rubric.items_for_assignment_key`` 的回退口径一致）。
- 放水标旗（staging 暂定规则，落盘/产品方可调）：互评百分制分与教师
  终审分（``TeacherFeedback.teacher_score``，取最新一条）的绝对分差
  ``>= flag_threshold``（默认 30 分）即标 flag。详见 DESIGN.md。
"""
from __future__ import annotations

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from accounts.models import Profile
from . import rubric
from .models import Assignment, PeerReviewAssignment, PeerReviewConfig, TeacherFeedback
from .review_repository import (
    ReviewDataError,
    _readonly_connection,
    submission_ids_for_records,
)

DEFAULT_FLAG_THRESHOLD = 30
DEFAULT_REVIEWS_PER_STUDENT = 2
MAX_REVIEWS_PER_STUDENT = 10


def list_submitters(assignment: Assignment) -> list[dict]:
    """这份作业的已提交学生，每人只取最新一条提交。

    返回 ``[{"review_record_id", "student_id", "school_name",
    "submission_id"}]``，按（学校，学生标识）排序。评审库不可用时
    抛 ``ReviewDataError``，调用方按 503 处理。
    """
    with _readonly_connection(settings.REVIEW_DATABASE_PATH) as connection:
        rows = connection.execute(
            "SELECT id, school_name, student_name, updated_at "
            "FROM review_results WHERE assignment_key = ? "
            "ORDER BY updated_at ASC, id ASC",
            (assignment.assignment_id,),
        ).fetchall()
    latest: dict[tuple[str, str], int] = {}
    for row in rows:
        key = (
            str(row["school_name"] or "").strip(),
            str(row["student_name"] or "").strip(),
        )
        if key[1]:
            latest[key] = int(row["id"])
    record_ids = sorted(latest.values())
    submissions = submission_ids_for_records(settings.REVIEW_DATABASE_PATH, record_ids)
    result = []
    for (school_name, student_id), record_id in sorted(latest.items()):
        version = submissions.get(record_id)
        result.append({
            "review_record_id": record_id,
            "student_id": student_id,
            "school_name": school_name,
            "submission_id": version.submission_id if version is not None else "",
        })
    return result


def _pool_key(*, student_id: str, school_name: str) -> str:
    """该生的分组池键：第一个启用分组的组名，无分组为空串。

    无 Profile 或无分组的学生进同校“未分组”池，只和同样未分组的
    同校学生互评，不跨校、不混进有分组的池子。
    """
    profile = Profile.objects.filter(
        role=Profile.Role.STUDENT,
        school_name=school_name,
        student_name=student_id,
        user__is_active=True,
    ).first()
    if profile is None:
        return ""
    group = profile.student_groups.filter(is_active=True).order_by("school_name", "name").first()
    return group.name if group is not None else ""


def allocate_reviews(*, config: PeerReviewConfig, user) -> dict:
    """同组循环分配：给已提交的学生每人分 ``reviews_per_student`` 份。

    幂等：该配置下已有分配行时直接返回已有汇总，不建第二批。
    返回 ``{"already_allocated", "submitters", "reviewers",
    "assignments_created"}``。
    """
    existing = PeerReviewAssignment.objects.filter(config=config)
    if existing.exists():
        reviewer_keys = {
            (row.reviewer_student_id, row.reviewer_school_name)
            for row in existing.only("reviewer_student_id", "reviewer_school_name")
        }
        return {
            "already_allocated": True,
            "submitters": len({(row.target_student_id, row.target_school_name) for row in existing.only("target_student_id", "target_school_name")}),
            "reviewers": len(reviewer_keys),
            "assignments_created": 0,
        }
    submitters = list_submitters(config.assignment)
    pools: dict[tuple[str, str], list[dict]] = {}
    for submitter in submitters:
        key = (submitter["school_name"], _pool_key(student_id=submitter["student_id"], school_name=submitter["school_name"]))
        pools.setdefault(key, []).append(submitter)
    per = max(1, min(MAX_REVIEWS_PER_STUDENT, int(config.reviews_per_student or DEFAULT_REVIEWS_PER_STUDENT)))
    rows = []
    for pool in pools.values():
        ordered = sorted(pool, key=lambda item: (item["student_id"], item["school_name"]))
        total = len(ordered)
        for index, reviewer in enumerate(ordered):
            for step in range(1, per + 1):
                target_index = (index + step) % total
                if target_index == index:
                    break
                target = ordered[target_index]
                rows.append(PeerReviewAssignment(
                    config=config,
                    reviewer_student_id=reviewer["student_id"],
                    reviewer_school_name=reviewer["school_name"],
                    target_review_record_id=target["review_record_id"],
                    target_student_id=target["student_id"],
                    target_school_name=target["school_name"],
                    target_submission_id=target["submission_id"],
                ))
    with transaction.atomic():
        PeerReviewAssignment.objects.bulk_create(rows)
        config.allocated_at = timezone.now()
        config.allocated_by = user
        config.save(update_fields=["allocated_at", "allocated_by", "updated_at"])
    return {
        "already_allocated": False,
        "submitters": len(submitters),
        "reviewers": len({(row.reviewer_student_id, row.reviewer_school_name) for row in rows}),
        "assignments_created": len(rows),
    }


def compute_peer_percent(*, assignment: Assignment, rubric_scores=None, score=None):
    """算互评百分制分。

    返回 ``(percent, normalized_rubric_scores, error_code)``；
    ``error_code`` 非空时调用方按 400 处理（``invalid_rubric_scores`` /
    ``missing_score`` / ``invalid_score``）。有带分值量表时必须按分项
    交：分项名与量表一一对应、每项 0 到满分之间、缺项或多项都拒掉。
    """
    items = rubric.normalize_rubric(assignment.rubric)
    if rubric.has_weights(items):
        by_name = {}
        if not isinstance(rubric_scores, list):
            return None, [], "invalid_rubric_scores"
        for row in rubric_scores:
            if not isinstance(row, dict):
                return None, [], "invalid_rubric_scores"
            name = str(row.get("name") or "").strip()
            if not name or name in by_name:
                return None, [], "invalid_rubric_scores"
            try:
                value = float(row.get("score"))
            except (TypeError, ValueError):
                return None, [], "invalid_rubric_scores"
            by_name[name] = value
        if set(by_name) != {item["name"] for item in items}:
            return None, [], "invalid_rubric_scores"
        normalized = []
        total = 0.0
        for item in items:
            value = by_name[item["name"]]
            max_score = float(item["max_score"] or 0)
            if value < 0 or value > max_score:
                return None, [], "invalid_rubric_scores"
            total += value
            normalized.append({"name": item["name"], "score": value, "max_score": max_score})
        max_total = rubric.total_max(items)
        if max_total <= 0:
            return None, [], "invalid_rubric_scores"
        return round(total / max_total * 100, 2), normalized, None
    if score is None:
        return None, [], "missing_score"
    try:
        percent = float(score)
    except (TypeError, ValueError):
        return None, [], "invalid_score"
    if not 0 <= percent <= 100:
        return None, [], "invalid_score"
    return round(percent, 2), [], None


def latest_teacher_score(*, review_record_id: int, submission_id: str = ""):
    """该份提交的最新教师终审分；还没终审返回 None。"""
    query = Q(review_record_id=review_record_id)
    if submission_id:
        query |= Q(submission_id=submission_id)
    feedback = (
        TeacherFeedback.objects.filter(query)
        .order_by("-created_at", "-id")
        .first()
    )
    return feedback.teacher_score if feedback is not None else None


def flag_for(peer_percent, teacher_score, threshold: int):
    """放水标旗判定：返回 ``(flagged, flag_reason)``。"""
    if peer_percent is None or teacher_score is None:
        return False, ""
    diff = abs(float(peer_percent) - float(teacher_score))
    if diff >= threshold:
        return True, "互评分与教师终审分差 %.2f 分（阈值 %d 分）。" % (diff, threshold)
    return False, ""
