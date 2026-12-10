# -*- coding: utf-8 -*-
"""教师批量评分（v0.7.0 · P1）。

原来一次只能评一份提交，一个班 40 份要点 40 次，退回还要逐份写原因。
这里提供批量队列 + 批量结论：

- **队列**：按"待评分"筛选，老师一次看完一批
- **批量结论**：一次对 N 份提交给同一个结论（通过 / 退回 / 备注）
- **逐份校验**：每份仍按原单份规则校验分数、权重、版本冲突，
  任何一份不合规都单独记账，不影响其他份生效
- **结果明确**：返回 成功 N 份 / 失败 N 份，并逐份列出失败原因

退回时可以附带统一的补做设置（截止时间、次数、答题时长），
避免 40 份退回要填 40 遍同样的参数。
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone

from django.conf import settings
from django.db import transaction
from django.utils import timezone as django_timezone
from django.utils.dateparse import parse_date, parse_datetime

from .models import TeacherFeedback
from .review_repository import (
    ReviewDataError,
    get_submission_record,
    list_latest_records,
    submission_ids_for_records,
)

MAX_BATCH = 200
DEFAULT_REDO_DAYS = 3


def _clamp_score(value):
    """把单个分数规整到 0-100；None / 空串 / 非法值都返回 None。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return max(0.0, min(100.0, float(text)))
    except ValueError:
        return None


# ==== v0.7.2 分数口径归一 begin ====
def percent_of(score, max_score):
    """把原始分折算成百分制。max_score 缺失或非法时按 100 处理。

    ``review_results.score`` 是原始得分，满分是 ``review_results.max_score``
    （可能是 50 分卷、10 分卷），而教师分固定是 0-100 的百分制。
    两者加权前必须同一量纲，否则 50 分卷的 40 分（=80%）会和 80 分的
    教师分直接相加，最终分被系统性压低。

    本函数只做折算与"缺失兜底"，不做上下限裁剪（裁剪在 _clamp_score 里），
    这样 120/100 这类超满分数据仍会被后续步骤夹到 100，行为与改造前一致。

    - score 为空 / 非数字 → None（表示"这一侧没有分"，交给调用方取另一边）
    - max_score 为 None / 空串 / 0 / 负数 / 非数字 → 视为满分 100
    """
    if score is None:
        return None
    score_text = str(score).strip()
    if not score_text:
        return None
    try:
        value = float(score_text)
    except (TypeError, ValueError):
        return None

    denominator = 100.0
    if max_score is not None:
        max_text = str(max_score).strip()
        if max_text:
            try:
                parsed_max = float(max_text)
            except (TypeError, ValueError):
                parsed_max = 0.0
            if parsed_max > 0:
                denominator = parsed_max
    return value * 100.0 / denominator


# ==== v0.7.2 分数口径归一 end ====


def _composite(ai_score, teacher_score, ai_weight_percent, *, max_score=None):
    """AI 分 + 教师分按权重合成最终分，views._composite_score 委托本函数。

    两边必须同一套算法，否则教师端列表页和批量评分页会对同一份提交
    显示不同的最终分。单边缺失时取另一边（此时权重失去意义），
    两边都缺失才返回 None（未评分）——不把缺失偷偷按 0 分算。

    ``max_score`` 是 AI 原始分的满分（默认 None，即按百分制处理）。
    传入后 AI 分先折算成百分制再加权，保证与教师分同一量纲；
    不传时行为与 v0.7.2 之前完全一致（向后兼容）。
    """
    # ==== v0.7.2 分数口径归一 begin ====
    ai = _clamp_score(percent_of(ai_score, max_score))
    # ==== v0.7.2 分数口径归一 end ====
    teacher = _clamp_score(teacher_score)
    if ai is None and teacher is None:
        return None
    try:
        weight = max(0, min(100, int(ai_weight_percent if ai_weight_percent is not None else 40)))
    except (TypeError, ValueError):
        weight = 40
    if ai is None:
        return round(teacher, 2)
    if teacher is None:
        return round(ai, 2)
    return round(ai * weight / 100 + teacher * (100 - weight) / 100, 2)


def _latest_feedback_for(record, submission):
    """与 views._latest_feedback 同一口径：评审记录 ID 或提交号命中即算。

    早期版本只用姓名匹配，会把同一学生早期作业的旧结论带过来，
    导致"明明没评过却显示已通过"。
    """
    from django.db.models import Q

    query = Q(review_record_id=record.id)
    submission_id = submission.submission_id if submission else ""
    if submission_id:
        query |= Q(submission_id=submission_id)
    return (
        TeacherFeedback.objects.filter(query)
        .select_related("reviewer")
        .order_by("-created_at", "-id")
        .first()
    )


def _score_of(record):
    if record.score is None:
        return None
    if not record.max_score:
        return None
    return round(100.0 * float(record.score) / float(record.max_score), 1)


def build_queue(
    *,
    assignment_key: str = "",
    school_name: str = "",
    student: str = "",
    state: str = "pending",
    group_id: str = "",
    page: int = 1,
    page_size: int = 50,
) -> dict:
    """批量评分队列。

    ``state``：

    - ``pending``   未评分（默认）
    - ``approved``  已通过
    - ``returned``  已退回
    - ``note``      仅备注
    - ``all``       全部
    """
    try:
        page_size = max(1, min(100, int(page_size)))
    except (TypeError, ValueError):
        page_size = 50
    try:
        page = max(1, int(page))
    except (TypeError, ValueError):
        page = 1

    filters = {
        "school": str(school_name or "")[:120],
        "assignment": str(assignment_key or "")[:160],
        "student": str(student or "")[:80],
        "status": "",
    }
    try:
        records = list(list_latest_records(settings.REVIEW_DATABASE_PATH))
    except ReviewDataError as error:
        return {
            "ok": False,
            "error": error.code,
            "items": [],
            "total": 0,
            "page": page,
            "page_size": page_size,
            "total_pages": 0,
            "stats": {"pending": 0, "approved": 0, "returned": 0, "note": 0, "all": 0},
        }

    # Options must come from the unfiltered review ledger: locally imported MD
    # assignments have no Django Assignment row. Grouping reuses
    # logical_assignment (same rule as analytics/selectors): one row per
    # normalized title, so hash variants of one work do not list twice.
    from . import logical_assignment

    labels = logical_assignment.group_by_title(records)
    assignment_options = sorted(
        (logical_assignment.logical_key(title, entry["keys"]),
         title, next(iter(entry["schools"])) if len(entry["schools"]) == 1 else "多校")
        for title, entry in labels.items()
    )
    school_options = sorted({item.school_name for item in records if item.school_name})

    if filters["school"]:
        records = [item for item in records if item.school_name.strip() == filters["school"]]
    if filters["assignment"]:
        # Group-aware resolution first: an old raw-title key minted from one
        # variant title still selects the whole merged group (see resolve()).
        # matches() alone is per-record and cannot see the other variants.
        resolved = logical_assignment.resolve(labels, filters["assignment"])
        if resolved is None:
            records = [item for item in records
                       if logical_assignment.matches(item, filters["assignment"])]
        else:
            _selected_title, entry = resolved
            _wanted = {id(item) for item in entry["records"]}
            records = [item for item in records if id(item) in _wanted]
    if filters["student"]:
        records = [item for item in records if filters["student"] in item.student_name]

    # 分组过滤：同校 + 组内成员
    group_text = str(group_id or "").strip()
    if group_text:
        from accounts.models import Profile
        from .models import StudentGroup

        group = None
        if group_text.isdigit():
            group = StudentGroup.objects.filter(pk=int(group_text)).first()
        if group is None:
            return {
                "ok": False,
                "error": "group_not_found",
                "items": [],
                "total": 0,
                "page": page,
                "page_size": page_size,
                "total_pages": 0,
                "stats": {"pending": 0, "approved": 0, "returned": 0, "note": 0, "all": 0},
            }
        members = {
            ((member.school_name or "").strip(), (member.student_name or "").strip())
            for member in group.members.filter(role=Profile.Role.STUDENT)
        }
        records = [
            item for item in records
            if (item.school_name.strip(), item.student_name.strip()) in members
        ]

    ledger_by_record = submission_ids_for_records(
        settings.REVIEW_DATABASE_PATH, [record.id for record in records]
    )
    rows = []
    for record in records:
        current_submission = ledger_by_record.get(record.id)
        feedback = _latest_feedback_for(record, current_submission)
        # ==== v0.7.2 分数口径归一 begin ====
        # ai_score 一直是百分制折算值；这里显式再给一个同义字段，
        # 方便前端不改动既有 ai_score 取值就能拿到"A 分占多少百分比"。
        ai_percent = _score_of(record)
        # ==== v0.7.2 分数口径归一 end ====
        rows.append({
            "record_id": record.id,
            "submission_id": current_submission.submission_id if current_submission else "",
            "submission_version": current_submission.version if current_submission else 1,
            "school": record.school_name,
            "name": record.student_name,
            "assignment_key": record.assignment_key,
            "assignment_name": record.assignment_name,
            "learning_day": record.learning_day_label or record.learning_day_key,
            "ai_score": ai_percent,
            "raw_score": record.score,
            "max_score": record.max_score,
            # ==== v0.7.2 分数口径归一 begin ====
            "score_percent": ai_percent,
            # ==== v0.7.2 分数口径归一 end ====
            "status": record.status,
            "summary": record.summary,
            "updated_at": record.updated_at,
            "decision": feedback.decision if feedback else "none",
            "decision_label": feedback.get_decision_display() if feedback else "未评分",
            "teacher_score": feedback.teacher_score if feedback else None,
            "final_score": feedback.final_score if feedback else None,
            "teacher_name": feedback.reviewer.get_username() if feedback and feedback.reviewer else "",
            "comment": feedback.comment if feedback else "",
            "updated_by_teacher": feedback.created_at if feedback else None,
        })

    stats = {
        "pending": len([r for r in rows if r["decision"] in ("none", "")]),
        "approved": len([r for r in rows if r["decision"] == TeacherFeedback.Decision.APPROVED]),
        "returned": len([r for r in rows if r["decision"] == TeacherFeedback.Decision.RETURNED]),
        "note": len([r for r in rows if r["decision"] == TeacherFeedback.Decision.NOTE]),
        "all": len(rows),
    }

    if state == "pending":
        rows = [r for r in rows if r["decision"] in ("none", "")]
    elif state == "approved":
        rows = [r for r in rows if r["decision"] == TeacherFeedback.Decision.APPROVED]
    elif state == "returned":
        rows = [r for r in rows if r["decision"] == TeacherFeedback.Decision.RETURNED]
    elif state == "note":
        rows = [r for r in rows if r["decision"] == TeacherFeedback.Decision.NOTE]

    total = len(rows)
    total_pages = max(1, (total + page_size - 1) // page_size)
    start = (page - 1) * page_size
    items = rows[start:start + page_size]

    return {
        "ok": True,
        "error": "",
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "stats": stats,
        "assignment_options": assignment_options,
        "school_options": school_options,
        "filters": {
            "assignment_key": assignment_key,
            "school_name": school_name,
            "student": student,
            "state": state,
            "group_id": str(group_id or ""),
        },
    }


def parse_redo(payload: dict) -> dict:
    """解析统一的补做设置。"""
    redo_deadline_at = None
    try:
        max_attempts = max(1, min(5, int(payload.get("redo_max_attempts") or 1)))
        extra_minutes = max(0, min(180, int(payload.get("answer_window_extra_minutes") or 0)))
    except (TypeError, ValueError):
        return {"ok": False, "error": "invalid_redo_settings"}
    raw = str(payload.get("redo_deadline_at") or "").strip()
    if raw:
        redo_deadline_at = parse_datetime(raw)
        if redo_deadline_at is None:
            parsed = parse_date(raw)
            if parsed is not None:
                redo_deadline_at = datetime.combine(parsed, time(23, 59), tzinfo=timezone.utc)
        if redo_deadline_at is None:
            return {"ok": False, "error": "invalid_redo_deadline"}
        if django_timezone.is_naive(redo_deadline_at):
            redo_deadline_at = django_timezone.make_aware(redo_deadline_at, timezone.utc)
    return {
        "ok": True,
        "error": "",
        "redo_max_attempts": max_attempts,
        "answer_window_extra_minutes": extra_minutes,
        "redo_deadline_at": redo_deadline_at,
        "redo_note": str(payload.get("redo_note") or "").strip(),
    }


def batch_decide(*, submission_ids, payload: dict, user) -> dict:
    """对一批提交给同一个结论。

    逐份独立校验，一份失败不影响其他份。返回明细供前端逐条展示。
    """
    ids = [str(item).strip() for item in (submission_ids or []) if str(item).strip()]
    if not ids:
        return {"ok": False, "error": "submission_ids_required", "succeeded": 0, "failed": 0, "items": []}
    if len(ids) > MAX_BATCH:
        return {"ok": False, "error": f"单次最多 {MAX_BATCH} 份", "succeeded": 0, "failed": 0, "items": []}

    decision = str(payload.get("decision") or "").strip()
    comment = str(payload.get("comment") or "").strip()
    if decision not in {choice for choice, _ in TeacherFeedback.Decision.choices}:
        return {"ok": False, "error": "invalid_decision", "succeeded": 0, "failed": 0, "items": []}
    if decision == TeacherFeedback.Decision.RETURNED and not comment:
        return {
            "ok": False, "error": "returned_comment_required",
            "succeeded": 0, "failed": 0, "items": [],
        }

    try:
        teacher_score = float(payload["teacher_score"]) if payload.get("teacher_score") not in (None, "") else None
    except (TypeError, ValueError):
        return {"ok": False, "error": "invalid_score", "succeeded": 0, "failed": 0, "items": []}
    if teacher_score is not None and not 0 <= teacher_score <= 100:
        return {"ok": False, "error": "invalid_score", "succeeded": 0, "failed": 0, "items": []}
    try:
        ai_weight_percent = int(payload.get("ai_weight_percent", 40))
    except (TypeError, ValueError):
        return {"ok": False, "error": "invalid_ai_weight", "succeeded": 0, "failed": 0, "items": []}
    if not 0 <= ai_weight_percent <= 100:
        return {"ok": False, "error": "invalid_ai_weight", "succeeded": 0, "failed": 0, "items": []}

    redo = parse_redo(payload)
    if not redo["ok"]:
        return {"ok": False, "error": redo["error"], "succeeded": 0, "failed": 0, "items": []}

    succeeded, failed, items = 0, 0, []
    for submission_id in ids:
        try:
            resolved = get_submission_record(settings.REVIEW_DATABASE_PATH, submission_id)
        except ReviewDataError as exc:
            failed += 1
            items.append({"submission_id": submission_id, "ok": False, "error": exc.code})
            continue
        if not resolved:
            failed += 1
            items.append({"submission_id": submission_id, "ok": False, "error": "submission_not_found"})
            continue
        # get_submission_record 返回 (record, submission) 二元组，没有第三个返回值
        record, submission = resolved[0], resolved[1]

        current = submission_ids_for_records(settings.REVIEW_DATABASE_PATH, [record.id]).get(record.id) or submission
        current_version = current.version if current else 1

        expected_versions = payload.get("expected_versions")
        raw_expected_version = (
            expected_versions.get(submission_id)
            if isinstance(expected_versions, dict) and submission_id in expected_versions
            else payload.get("expected_version")
        )
        try:
            expected_version = int(raw_expected_version)
        except (TypeError, ValueError):
            failed += 1
            items.append({"submission_id": submission_id, "ok": False, "error": "expected_version_required"})
            continue
        if expected_version != current_version:
            failed += 1
            items.append({
                "submission_id": submission_id, "ok": False,
                "error": "version_conflict", "current_version": current_version,
            })
            continue

        redo_deadline_at = redo["redo_deadline_at"]
        if decision == TeacherFeedback.Decision.RETURNED and redo_deadline_at is None:
            redo_deadline_at = django_timezone.now() + timedelta(days=DEFAULT_REDO_DAYS)

        with transaction.atomic():
            feedback = TeacherFeedback.objects.create(
                review_record_id=record.id,
                submission_id=current.submission_id if current else "",
                student_id=record.student_id,
                assignment_key=record.assignment_key,
                school_name=record.school_name,
                student_name=record.student_name,
                assignment_name=record.assignment_name,
                decision=decision,
                override_status=(
                    "teacher_approved" if decision == TeacherFeedback.Decision.APPROVED
                    else "returned_for_revision" if decision == TeacherFeedback.Decision.RETURNED
                    else ""
                ),
                override_reason=comment,
                comment=comment,
                teacher_score=teacher_score,
                ai_weight_percent=ai_weight_percent,
                # ==== v0.7.2 分数口径归一 begin ====
                # 传 max_score 让 AI 原始分先折算成百分制，再与教师分加权。
                final_score=(
                    None if decision == TeacherFeedback.Decision.NOTE and teacher_score is None
                    else _composite(record.score, teacher_score, ai_weight_percent, max_score=record.max_score)
                ),
                # ==== v0.7.2 分数口径归一 end ====
                redo_allowed=decision == TeacherFeedback.Decision.RETURNED,
                redo_deadline_at=redo_deadline_at if decision == TeacherFeedback.Decision.RETURNED else None,
                redo_max_attempts=redo["redo_max_attempts"],
                redo_note=redo["redo_note"],
                answer_window_extra_minutes=redo["answer_window_extra_minutes"],
                reviewer=user,
            )
        succeeded += 1
        items.append({
            "submission_id": submission_id,
            "ok": True,
            "error": "",
            "submission_version": current_version,
            "teacher_status": feedback.decision,
            "teacher_score": feedback.teacher_score,
            "ai_weight_percent": feedback.ai_weight_percent,
            "final_score": feedback.final_score,
            "redo_allowed": feedback.redo_allowed,
            "redo_deadline_at": feedback.redo_deadline_at.isoformat() if feedback.redo_deadline_at else "",
            "redo_max_attempts": feedback.redo_max_attempts,
            "student_name": record.student_name,
            "school_name": record.school_name,
        })

    return {
        "ok": succeeded > 0,
        "error": "" if succeeded else (items[0]["error"] if items else "nothing_done"),
        "succeeded": succeeded,
        "failed": failed,
        "items": items,
    }


def bulk_reminder(*, submission_ids, message: str, user) -> dict:
    """对一批提交未通过的学生批量发通知。"""
    from . import notifications

    ids = [str(item).strip() for item in (submission_ids or []) if str(item).strip()]
    if not ids:
        return {"ok": False, "error": "submission_ids_required", "sent": 0}
    text = str(message or "").strip()
    if not text:
        return {"ok": False, "error": "message_required", "sent": 0}
    if len(text) > notifications.MAX_MESSAGE:
        return {"ok": False, "error": "message_too_long", "sent": 0}

    pairs: dict[str, list[str]] = {}
    for submission_id in ids[: notifications.MAX_BATCH]:
        try:
            resolved = get_submission_record(settings.REVIEW_DATABASE_PATH, submission_id)
        except ReviewDataError:
            continue
        if not resolved:
            continue
        record = resolved[0]
        if record is None:
            continue
        pairs.setdefault(record.assignment_key, []).append(
            f"{record.school_name.strip()}|||{record.student_name.strip()}"
        )

    sent = 0
    for assignment_key, recipients in pairs.items():
        # recipients 里已经是 "学校|||姓名" 字符串，直接当 selected_keys 用
        result = notifications.send(
            assignment_key=assignment_key,
            message=text,
            audience_type=notifications.AUDIENCE_SELECTED,
            selected_keys=list(recipients),
            user=user,
        )
        if result.get("ok"):
            sent += int(result.get("created") or 0)
    return {"ok": sent > 0, "error": "" if sent else "no_notification_sent", "sent": sent}
