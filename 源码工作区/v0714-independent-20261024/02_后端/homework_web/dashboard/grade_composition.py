# -*- coding: utf-8 -*-
"""成绩构成公示（0.15.0 L6）：权重配置 + 单项分聚合 + 加权总分，只做展示。

只加新表 ``GradeWeight`` 与本模块的新函数，不改任何已有表 / 接口 /
分数计算与存储。权重数字是教师 / 管理员填的数据，本模块绝不硬编码
任何一门课的权重；权重未配置的课不显示总分、只显示单项分。

三项单项分全部取自已有数据（只读复用，不另写一套判定）：
- 视频完成分：谱系 ``course_lineage.summarize_student_lineage`` 的
  ``recognized_unique_count / target_video_count``（看完算做完口径：
  recognized = baseline | watched | filled | submitted），输入与
  ``learning_dashboard_views._student_remaining`` 完全相同（谱系 manifest
  + 云档案快照 + 评审库回执）。谱系 / 云档案 / 评审库任一不可用时该项
  为 None（降级，不 500）。
- 作业提交分：评审库 ``review_results`` 自查分；按
  ``review_repository.LATEST_RECORD_CONDITION`` 取每个学习日的最新行，
  逐行算 ``score / max_score * 100`` 再平均——与学生仪表盘
  ``average_ai_score`` 同口径。
- 教师终审分：``TeacherFeedback.teacher_score``（教师自己的评分；
  不用 ``final_score``，那是 AI 分按 ``ai_weight_percent`` 复合后的
  数）。按认领建的 ``Assignment.assignment_id`` 匹配，取非空均值。

总分：权重已配置且三项单项分齐全时才算
``video*w_video + submission*w_submission + teacher*w_teacher``（/100，
保留 1 位小数）；缺任一项时总分为 None 并给出
``total_unavailable_reason``，不做缺失归一化（缺失项按 0 算会悄悄改
权重含义）。

课程 key：``LibraryItem``（见 DESIGN.md §2）。对外传参仍用
``course_key``（与认领 / 笔记 / 徽章同一外部标识），服务端解析为
``LibraryItem`` 行；权重行以 ``library_item`` 一对一关联（OneToOneField）。

借鉴（只借思路，不抄代码）：学习通“成绩页看考核办法与本人得分”、
Canvas Gradebook 加权分类计分。实现全部自写。
"""
from __future__ import annotations

import json

from django.conf import settings
from django.db.models import Avg, Count
from django.utils import timezone

from .course_lineage import summarize_student_lineage
from .models import ClaimRecord, GradeWeight, TeacherFeedback
from .personal_lineage import _load_manifest
from .review_repository import LATEST_RECORD_CONDITION, ReviewDataError, _readonly_connection

# 三项权重字段名（顺序即展示顺序：视频完成 / 作业提交 / 教师终审）。
WEIGHT_FIELDS = ("video_weight", "submission_weight", "teacher_weight")

# 认领状态里哪些算“这门课的成绩单上有这一行”：进行中 / 已延期 / 已逾期 /
# 已完成都要；已退回 / 已放弃的不算（课已经不在手里）。
GRADE_CLAIM_STATUSES = (
    ClaimRecord.Status.ACTIVE,
    ClaimRecord.Status.EXTENDED,
    ClaimRecord.Status.OVERDUE,
    ClaimRecord.Status.COMPLETED,
)


class WeightValidationError(ValueError):
    """权重校验失败：调用方按 400 处理，message 直接给前端看。"""


def validate_weights(video_weight, submission_weight, teacher_weight) -> tuple[int, int, int]:
    """校验三项权重：每项是 0~100 的整数，且三项和为 100。

    校验规则（与 ``GradeWeight.clean`` / ``save`` 共用同一函数，口径唯一）：
    - 缺值 / 非整数 / 布尔值 → 400；
    - 任一项 < 0 或 > 100 → 400；
    - 三项和 != 100 → 400（权重是占比，必须凑满 100%，不接受 99 或 101）。
    """
    values = []
    for name, raw in (
        ("video_weight", video_weight),
        ("submission_weight", submission_weight),
        ("teacher_weight", teacher_weight),
    ):
        if isinstance(raw, bool) or raw is None:
            raise WeightValidationError(f"{name} 必须是 0~100 的整数。")
        try:
            value = int(raw) if not isinstance(raw, float) else raw
        except (TypeError, ValueError):
            raise WeightValidationError(f"{name} 必须是 0~100 的整数。") from None
        if isinstance(value, float):
            if not value.is_integer():
                raise WeightValidationError(f"{name} 必须是 0~100 的整数。")
            value = int(value)
        if isinstance(raw, str):
            text = raw.strip()
            if not text or (not text.lstrip("+-").isdigit()):
                raise WeightValidationError(f"{name} 必须是 0~100 的整数。")
            value = int(text)
        if value < 0 or value > 100:
            raise WeightValidationError(f"{name} 必须在 0~100 之间。")
        values.append(value)
    if sum(values) != 100:
        raise WeightValidationError(
            f"三项权重之和必须为 100，当前为 {sum(values)}。"
        )
    return values[0], values[1], values[2]


def upsert_grade_weight(*, library_item, video_weight, submission_weight,
                        teacher_weight, updated_by=None) -> tuple[GradeWeight, bool]:
    """新建或更新一门课的权重（教师 / 管理员写接口的唯一入口）。

    更新时把旧权重追加进 ``change_history``（留痕：时间 / 操作人 / 三项
    权重 / create 或 update）；新建时 history 记一条 create。返回
    ``(权重行, 是否新建)``。
    """
    video, submission, teacher = validate_weights(
        video_weight, submission_weight, teacher_weight,
    )
    row = GradeWeight.objects.filter(library_item=library_item).first()
    now = timezone.now()
    entry = {
        "at": now.isoformat(),
        "by": getattr(updated_by, "username", "") or "",
        "video_weight": video,
        "submission_weight": submission,
        "teacher_weight": teacher,
    }
    if row is None:
        entry["action"] = "create"
        row = GradeWeight.objects.create(
            library_item=library_item,
            video_weight=video,
            submission_weight=submission,
            teacher_weight=teacher,
            updated_by=updated_by,
            change_history=[entry],
        )
        return row, True
    entry["action"] = "update"
    history = list(row.change_history or [])
    history.append(entry)
    row.video_weight = video
    row.submission_weight = submission
    row.teacher_weight = teacher
    row.updated_by = updated_by
    row.change_history = history
    row.save(update_fields=(
        "video_weight", "submission_weight", "teacher_weight",
        "updated_by", "change_history", "updated_at",
    ))
    return row, False


def grade_weight_dict(row: GradeWeight) -> dict:
    """权重行序列化（教师读接口与学生读接口共用同一形态）。"""
    return {
        "course_key": row.library_item.course_key,
        "library_item_id": row.library_item.library_item_id,
        "title": row.library_item.title,
        "video_weight": row.video_weight,
        "submission_weight": row.submission_weight,
        "teacher_weight": row.teacher_weight,
        "updated_by": getattr(row.updated_by, "username", "") or "",
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "history_count": len(row.change_history or []),
    }


def _review_rows_for_lineage(school_name: str, student_name: str) -> tuple[list[dict], dict]:
    """谱系输入：该生的云档案快照课程 + 评审库回执行。

    与 ``learning_dashboard_views._student_remaining`` 同一套 SELECT；
    唯一差别：``extra_json`` 列缺失的老库按空串处理（``review_repository``
    同款防御），而不是整条降级为 None。
    """
    with _readonly_connection(settings.REVIEW_DATABASE_PATH) as connection:
        tables = {
            str(row["name"])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        snapshots = []
        if "student_cloud_profiles" in tables:
            snapshots = [
                str(row["snapshot_json"])
                for row in connection.execute(
                    "SELECT snapshot_json FROM student_cloud_profiles "
                    "WHERE school_name = ? AND student_name = ?",
                    (school_name, student_name),
                ).fetchall()
            ]
        review_rows = []
        if "review_results" in tables:
            columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(review_results)").fetchall()
            }
            extra_select = "extra_json" if "extra_json" in columns else "'' AS extra_json"
            review_rows = [
                dict(row)
                for row in connection.execute(
                    "SELECT id, student_name, school_name, assignment_name, "
                    "learning_day_key, checked_at, created_at, "
                    f"{extra_select} FROM review_results "
                    "WHERE school_name = ? AND student_name = ?",
                    (school_name, student_name),
                ).fetchall()
            ]
    courses: dict = {}
    for text in snapshots:
        try:
            snapshot = json.loads(text or "{}")
        except (TypeError, ValueError):
            continue
        if isinstance(snapshot, dict):
            courses.update(((snapshot.get("progress") or {}).get("courses") or {}))
    return review_rows, courses


def video_completion_for_student(school_name: str, student_name: str) -> dict | None:
    """该生的视频完成分（谱系口径），算不出时返回 None。

    分数 = ``recognized_unique_count / target_video_count * 100``（1 位小数）。
    manifest 按学生取（与 ``_student_remaining`` 同口径：同名同校多条时取
    第一条）；响应里回 ``lineage_id`` 以便核对是哪条谱系算出来的。
    """
    school_name = (school_name or "").strip()
    student_name = (student_name or "").strip()
    if not school_name or not student_name:
        return None
    try:
        manifest = _load_manifest()
    except Exception:  # noqa: BLE001 - 谱系不可用时只降级，不 500
        return None
    if manifest is None:
        return None
    student = next(
        (item for item in manifest.get("students") or []
         if str(item.get("school") or "").strip() == school_name
         and str(item.get("name") or "").strip() == student_name),
        None,
    )
    if student is None:
        return None
    try:
        review_rows, courses = _review_rows_for_lineage(school_name, student_name)
        result = summarize_student_lineage(
            student, {"progress": {"courses": courses}}, review_rows,
        )
    except (ReviewDataError, Exception):  # noqa: BLE001 - 算不出只降级，不 500
        return None
    try:
        target = int(result.get("target_video_count") or 0)
        recognized = int(result.get("recognized_unique_count") or 0)
    except (TypeError, ValueError):
        return None
    if target <= 0:
        return None
    return {
        "score": round(recognized / target * 100, 1),
        "recognized_count": recognized,
        "target_count": target,
        "lineage_id": str(student.get("lineage_id") or ""),
    }


def submission_score_for_claim(claim: ClaimRecord) -> dict | None:
    """该认领的作业提交分（评审库自查分），无提交或库不可用时返回 None。

    只认认领建的作业（``claim.assignment``）：``assignment_key`` 取
    ``Assignment.assignment_id``，与 ``library_claims.claim_has_submission``
    同一键。按最新记录口径取每个学习日的最新行，逐行
    ``score / max_score * 100`` 再平均；``max_score <= 0`` 或 ``score``
    为空的行跳过。
    """
    assignment = claim.assignment
    if assignment is None or not assignment.assignment_id:
        return None
    try:
        with _readonly_connection(settings.REVIEW_DATABASE_PATH) as connection:
            rows = connection.execute(
                "SELECT score, max_score FROM review_results AS current "
                f"WHERE {LATEST_RECORD_CONDITION} "
                "AND current.school_name = ? AND current.student_name = ? "
                "AND current.assignment_key = ?",
                (claim.school_name, claim.student_id, assignment.assignment_id),
            ).fetchall()
    except ReviewDataError:
        return None
    except Exception:  # noqa: BLE001 - 评审库异常只降级，不 500
        return None
    percents = []
    for row in rows:
        try:
            score = float(row["score"])
            max_score = float(row["max_score"])
        except (TypeError, ValueError):
            continue
        if max_score <= 0:
            continue
        percents.append(score / max_score * 100)
    if not percents:
        return None
    return {
        "score": round(sum(percents) / len(percents), 1),
        "record_count": len(percents),
        "assignment_key": assignment.assignment_id,
    }


def teacher_score_for_claim(claim: ClaimRecord) -> dict | None:
    """该认领的教师终审分（``TeacherFeedback.teacher_score`` 均值）。

    按 ``assignment_key``（认领建的作业）+ 学校 + 学生匹配；只平均
    ``teacher_score`` 非空的反馈。无反馈或反馈都没打分时返回 None。
    """
    assignment = claim.assignment
    if assignment is None or not assignment.assignment_id:
        return None
    aggregate = TeacherFeedback.objects.filter(
        school_name=claim.school_name,
        student_name=claim.student_id,
        assignment_key=assignment.assignment_id,
        teacher_score__isnull=False,
    ).aggregate(average=Avg("teacher_score"), count=Count("id"))
    if not aggregate["count"]:
        return None
    return {
        "score": round(float(aggregate["average"]), 1),
        "feedback_count": int(aggregate["count"]),
        "assignment_key": assignment.assignment_id,
    }


def _total_or_reason(video, submission, teacher, weights) -> tuple[float | None, str | None]:
    """加权总分：三项齐全且权重已配置才算，否则给原因。"""
    if weights is None:
        return None, "weights_not_configured"
    missing = [
        name for name, value in (
            ("video", video), ("submission", submission), ("teacher", teacher),
        ) if value is None
    ]
    if missing:
        return None, "component_missing:" + ",".join(missing)
    total = (
        video["score"] * weights.video_weight
        + submission["score"] * weights.submission_weight
        + teacher["score"] * weights.teacher_weight
    ) / 100
    return round(total, 1), None


def build_grade_composition(claim: ClaimRecord) -> dict:
    """一门认领课的成绩构成（学生读接口的单条形态）。"""
    item = claim.library_item
    weights = GradeWeight.objects.filter(library_item=item).first()
    video = video_completion_for_student(claim.school_name, claim.student_id)
    submission = submission_score_for_claim(claim)
    teacher = teacher_score_for_claim(claim)
    total, reason = _total_or_reason(video, submission, teacher, weights)
    return {
        "claim_id": claim.claim_id,
        "course_key": item.course_key,
        "library_item_id": item.library_item_id,
        "title": item.title,
        "episode_count": item.episode_count,
        "claim_status": claim.status,
        "weights_configured": weights is not None,
        "weights": grade_weight_dict(weights) if weights is not None else None,
        "components": {
            "video": video,
            "submission": submission,
            "teacher": teacher,
        },
        "total_score": total,
        "total_unavailable_reason": reason,
    }


def list_grade_compositions(student_id: str, school_name: str, *, course_key: str = "") -> list[dict]:
    """该生全部认领课的成绩构成；``course_key`` 给了只返回那一门（无认领时空列表）。"""
    claims = (
        ClaimRecord.objects.filter(
            student_id=student_id,
            school_name=school_name,
            status__in=GRADE_CLAIM_STATUSES,
        )
        .select_related("library_item", "assignment")
        .order_by("claimed_at", "id")
    )
    if course_key:
        claims = claims.filter(library_item__course_key=course_key)
    return [build_grade_composition(claim) for claim in claims]
