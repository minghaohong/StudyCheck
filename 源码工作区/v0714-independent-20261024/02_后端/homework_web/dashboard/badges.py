# -*- coding: utf-8 -*-
"""课程完成徽章颁发服务（0.15.0 第一批 O2 新增）。

只做加法：新文件，不碰现有表、现有接口、现有判定。

判定复用，不另写一套完成规则
----------------------------
- 课程完成：复用 ``dashboard.library_claims._sc31_completed``（SC-31 口径：
  ``on_time_readonly.build_insights`` 的 ``on_time_rate == 1.0``，即该认领
  的全部视频集都按时）。已翻为 ``ClaimRecord.Status.COMPLETED`` 的认领
  （逾期扫描已按同一口径判过）直接颁发，不再重复调判定。
- 里程碑（满分通过某集测验）：评审库 ``review_results`` 里有一行
  ``score >= max_score``（且 ``max_score > 0``）即达标；只读查询，走与
  ``claim_has_submission`` 同一个 ``_readonly_connection``。评审库不可用
  时判未达标（fail closed，不颁发、不报错中断整批）。

为什么里程碑选“满分通过”而不是“连续 7 天学习”
--------------------------------------------
连续 7 天要读 ``learning_sessions.db``——Django 侧没有现成的只读接线
（``REVIEW_DATABASE_PATH`` 只覆盖 ``review_results``），还要新接一个库
加 7 天日期逻辑；满分只需在已接线的评审库上多一条只读查询，且测试可
直接用既有 ``add_review`` 造数。成本与风险都更小。

幂等
----
``StudentBadge`` 在（学生、学校、徽章、scope_key）上有唯一约束；
颁发用 ``get_or_create``，重复跑、补发与日常颁发走同一函数，只会返回
已有的那一行，不插第二条。补发（``--source backfill``）与日常颁发
（``--source sweep``）唯一的区别是记录上的 ``source`` 标记；补发只插
获奖记录，不改任何旧数据（认领记录、作业、评审记录一行不动）。
"""
from __future__ import annotations

from django.conf import settings
from django.db import IntegrityError

from .library_claims import _sc31_completed
from .models import BadgeDefinition, ClaimRecord, StudentBadge
from .review_repository import _readonly_connection

# 徽章定义（首次颁发时自动建，见 ensure_default_definitions）。
COURSE_BADGE_CODE = "course-complete"
MILESTONE_BADGE_CODE = "perfect-score"
# 里程碑徽章的 scope_key：每人只有一枚满分徽章，键取固定值。
MILESTONE_SCOPE_KEY = "perfect-score"

DEFAULT_DEFINITIONS = (
    {
        "code": COURSE_BADGE_CODE,
        "name": "课程完成",
        "description": "完成一门课程的全部视频集（SC-31 完成口径）。",
        "icon": "🎓",
        "kind": BadgeDefinition.Kind.COURSE,
    },
    {
        "code": MILESTONE_BADGE_CODE,
        "name": "满分通过",
        "description": "某集测验满分通过。",
        "icon": "💯",
        "kind": BadgeDefinition.Kind.MILESTONE,
    },
)


def ensure_default_definitions() -> dict[str, BadgeDefinition]:
    """建好两枚默认徽章定义（不存在才建，已有的不动）。"""
    definitions = {}
    for spec in DEFAULT_DEFINITIONS:
        definition, _created = BadgeDefinition.objects.get_or_create(
            code=spec["code"],
            defaults={
                "name": spec["name"],
                "description": spec["description"],
                "icon": spec["icon"],
                "kind": spec["kind"],
            },
        )
        definitions[spec["code"]] = definition
    return definitions


def _award(*, definition, student_id, school_name, library_item, scope_key, detail, source):
    """插一条获奖记录；已存在时返回 ``(已有行, False)``（不重复发奖）。"""
    try:
        record, created = StudentBadge.objects.get_or_create(
            student_id=student_id,
            school_name=school_name,
            badge=definition,
            scope_key=scope_key,
            defaults={
                "library_item": library_item,
                "detail": detail,
                "source": source,
            },
        )
    except IntegrityError:
        # 并发同时颁发撞上唯一约束：读回已有行，按幂等返回。
        record = StudentBadge.objects.get(
            student_id=student_id,
            school_name=school_name,
            badge=definition,
            scope_key=scope_key,
        )
        created = False
    return record, created


def _earliest_perfect_row(student_id: str, school_name: str):
    """该生最早的一行满分评审记录（只读）；没有或库不可用时返回 None。"""
    try:
        with _readonly_connection(settings.REVIEW_DATABASE_PATH) as connection:
            row = connection.execute(
                "SELECT assignment_key, assignment_name, checked_at FROM review_results "
                "WHERE school_name = ? AND student_name = ? "
                "AND score IS NOT NULL AND max_score IS NOT NULL "
                "AND max_score > 0 AND score >= max_score "
                "ORDER BY checked_at ASC LIMIT 1",
                (school_name, student_id),
            ).fetchone()
    except Exception:
        return None
    if row is None:
        return None
    return {
        "assignment_key": row[0],
        "assignment_name": row[1],
        "checked_at": row[2],
    }


def _completed_claims(*, student_id: str, school_name: str, completion_check=None):
    """该生已完成的认领（课程徽章的颁发候选）。

    状态已是 COMPLETED 的认领不再调判定（逾期扫描已按同一 SC-31 口径
    判过），也不要求 assignment 在场（作业行被删或历史数据无作业行
    时，状态本身即结论）；进行中（ACTIVE/EXTENDED）的认领调判定，提
    前完成的也算，无作业的进行中认领跳过（自认领无作业，不算完成课
    程）。
    ``completion_check`` 供测试注入，默认走 ``_sc31_completed``。
    """
    check = completion_check or _sc31_completed
    claims = (
        ClaimRecord.objects.filter(
            student_id=student_id,
            school_name=school_name,
            status__in=(
                ClaimRecord.Status.ACTIVE,
                ClaimRecord.Status.EXTENDED,
                ClaimRecord.Status.COMPLETED,
            ),
        )
        .select_related("library_item", "assignment")
        .order_by("claimed_at")
    )
    completed = []
    for claim in claims:
        if claim.status == ClaimRecord.Status.COMPLETED:
            # 已完成即结论本身：逾期扫描已按 SC-31 口径判过；作业行被删
            # （SET_NULL）或历史数据无作业行时，状态仍作数，直接颁发，
            # 不再调判定、也不要求 assignment 在场。
            done = True
        else:
            if claim.assignment is None:
                # 自认领无作业：没完成作业就不算完成课程，继续跳过。
                continue
            try:
                done = bool(check(claim))
            except Exception:
                done = False
        if done:
            completed.append(claim)
    return completed


def award_course_badges(*, student_id: str, school_name: str, completion_check=None, source: str = "sweep") -> list[StudentBadge]:
    """给该生已完成的认领颁发课程完成徽章（返回本次新颁发的记录）。

    干跑计数走 ``count_would_award_course``（与颁发共用
    ``_completed_claims`` 判定）；本函数只负责写库路径。
    """
    student_id = (student_id or "").strip()
    school_name = (school_name or "").strip()
    if not student_id or not school_name:
        return []
    definitions = ensure_default_definitions()
    definition = definitions[COURSE_BADGE_CODE]
    awarded = []
    for claim in _completed_claims(
        student_id=student_id, school_name=school_name, completion_check=completion_check,
    ):
        item = claim.library_item
        record, created = _award(
            definition=definition,
            student_id=student_id,
            school_name=school_name,
            library_item=item,
            scope_key=item.course_key,
            detail={"claim_id": claim.claim_id, "course_key": item.course_key},
            source=source,
        )
        if created:
            awarded.append(record)
    return awarded


def count_would_award_course(*, student_id: str, school_name: str, completion_check=None) -> int:
    """干跑计数：该生有多少枚课程徽章将会颁发（已有的不重复算）。

    纯只读：定义不存在时按“未颁发过”计，不建定义行。
    """
    student_id = (student_id or "").strip()
    school_name = (school_name or "").strip()
    if not student_id or not school_name:
        return 0
    definition = BadgeDefinition.objects.filter(code=COURSE_BADGE_CODE).first()
    count = 0
    for claim in _completed_claims(
        student_id=student_id, school_name=school_name, completion_check=completion_check,
    ):
        exists = (
            definition is not None
            and StudentBadge.objects.filter(
                student_id=student_id,
                school_name=school_name,
                badge=definition,
                scope_key=claim.library_item.course_key,
            ).exists()
        )
        if not exists:
            count += 1
    return count


def award_milestone_badges(*, student_id: str, school_name: str, source: str = "sweep") -> list[StudentBadge]:
    """给该生颁发满分里程碑徽章（每人最多一枚，取最早的满分记录）。

    干跑计数走 ``count_would_award_milestone``；本函数只负责写库路径。
    """
    student_id = (student_id or "").strip()
    school_name = (school_name or "").strip()
    if not student_id or not school_name:
        return []
    definitions = ensure_default_definitions()
    definition = definitions[MILESTONE_BADGE_CODE]
    existing = StudentBadge.objects.filter(
        student_id=student_id,
        school_name=school_name,
        badge=definition,
        scope_key=MILESTONE_SCOPE_KEY,
    ).first()
    if existing is not None:
        return []
    detail = _earliest_perfect_row(student_id, school_name)
    if detail is None:
        return []
    _record, created = _award(
        definition=definition,
        student_id=student_id,
        school_name=school_name,
        library_item=None,
        scope_key=MILESTONE_SCOPE_KEY,
        detail=detail,
        source=source,
    )
    return [_record] if created else []


def count_would_award_milestone(*, student_id: str, school_name: str) -> int:
    """干跑计数：该生是否将会得一枚满分徽章（已有或无满分记录时为 0）。

    纯只读：定义不存在时按“未颁发过”计，不建定义行。
    """
    student_id = (student_id or "").strip()
    school_name = (school_name or "").strip()
    if not student_id or not school_name:
        return 0
    definition = BadgeDefinition.objects.filter(code=MILESTONE_BADGE_CODE).first()
    exists = (
        definition is not None
        and StudentBadge.objects.filter(
            student_id=student_id,
            school_name=school_name,
            badge=definition,
            scope_key=MILESTONE_SCOPE_KEY,
        ).exists()
    )
    if exists:
        return 0
    return 1 if _earliest_perfect_row(student_id, school_name) is not None else 0


def award_badges_for_student(*, student_id: str, school_name: str, completion_check=None, source: str = "sweep", dry_run: bool = False) -> dict:
    """给一个学生颁发全部徽章（课程完成 + 满分里程碑）。

    日常颁发与历史补发共用同一函数：补发只是 ``source="backfill"``，
    只插获奖记录，不改任何旧数据。``dry_run=True`` 时不写库，计数为
    “将会颁发”的数量。
    """
    if dry_run:
        return {
            "student_id": student_id,
            "school_name": school_name,
            "course_awarded": count_would_award_course(
                student_id=student_id, school_name=school_name,
                completion_check=completion_check,
            ),
            "milestone_awarded": count_would_award_milestone(
                student_id=student_id, school_name=school_name,
            ),
            "awarded": [],
        }
    course = award_course_badges(
        student_id=student_id, school_name=school_name,
        completion_check=completion_check, source=source,
    )
    milestone = award_milestone_badges(
        student_id=student_id, school_name=school_name, source=source,
    )
    return {
        "student_id": student_id,
        "school_name": school_name,
        "course_awarded": len(course),
        "milestone_awarded": len(milestone),
        "awarded": course + milestone,
    }


def _perfect_score_students() -> list[tuple[str, str]]:
    """评审库里有满分记录的全部学生（只读）；库不可用时返回空列表。"""
    try:
        with _readonly_connection(settings.REVIEW_DATABASE_PATH) as connection:
            rows = connection.execute(
                "SELECT DISTINCT school_name, student_name FROM review_results "
                "WHERE score IS NOT NULL AND max_score IS NOT NULL "
                "AND max_score > 0 AND score >= max_score"
            ).fetchall()
    except Exception:
        return []
    return [(str(row[1] or "").strip(), str(row[0] or "").strip()) for row in rows if row[1] and row[0]]


def award_badges_for_all(*, completion_check=None, source: str = "sweep", dry_run: bool = False) -> dict:
    """给全部学生颁发徽章：认领过的学生 + 评审库里有满分记录的学生。"""
    students = set(
        ClaimRecord.objects.values_list("student_id", "school_name").distinct()
    )
    students |= set(_perfect_score_students())
    result = {"students": 0, "course_awarded": 0, "milestone_awarded": 0}
    for student_id, school_name in sorted(students):
        outcome = award_badges_for_student(
            student_id=student_id, school_name=school_name,
            completion_check=completion_check, source=source, dry_run=dry_run,
        )
        result["students"] += 1
        result["course_awarded"] += outcome["course_awarded"]
        result["milestone_awarded"] += outcome["milestone_awarded"]
    return result
