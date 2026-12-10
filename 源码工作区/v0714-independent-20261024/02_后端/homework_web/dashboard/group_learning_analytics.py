"""Unify dispersed personal episode cards under their learning groups."""

from __future__ import annotations

from collections import defaultdict

from .models import StudentGroup
from .personal_lineage import _build as build_personal_lineage
from .selectors import completion_rate


def _identity(row):
    return (str(row.get("school") or "").strip(), str(row.get("name") or "").strip())


def build_group_learning_analytics(request, *, selected_group_id=""):
    lineage = build_personal_lineage(
        request,
        selected_group_override="",
        selected_name_override="",
    )
    if not lineage.get("ok"):
        return {"ok": False, "error": lineage.get("error", "lineage_unavailable"), "groups": [], "students": []}

    students = lineage.get("students") or []
    by_identity = {_identity(row): row for row in students}
    assigned = set()
    group_rows = []
    selected_identities = None

    groups = list(StudentGroup.objects.filter(is_active=True).prefetch_related("members").order_by("school_name", "name"))
    for group in groups:
        # [exclusions] 学习小组区块：分组成员行先过滤。
        from .exclusions import exclude_identities as _exclude_identities

        identities = _exclude_identities({
            (str(member.school_name or "").strip(), str(member.student_name or "").strip())
            for member in group.members.all()
            if str(member.student_name or "").strip()
        })
        rows = [by_identity[key] for key in identities if key in by_identity]
        assigned.update(_identity(row) for row in rows)
        if str(group.pk) == str(selected_group_id or ""):
            selected_identities = identities
        group_rows.append(_summarize_group(str(group.pk), group.name, group.school_name, rows, len(identities)))

    # Legacy manifests already carry a learning-group name. Keep those students
    # visible until roster membership has been completed, without double-counting
    # students already assigned to a real StudentGroup.
    legacy = defaultdict(list)
    for row in students:
        if _identity(row) not in assigned:
            legacy[str(row.get("group") or "未分组")].append(row)
    for name, rows in sorted(legacy.items()):
        group_rows.append(_summarize_group(f"legacy:{name}", name, "待同步成员关系", rows, len(rows)))

    # [exclusions] 谱系侧学生行同样过滤（6 人全在谱系内）。
    from .exclusions import is_excluded as _is_excluded

    visible = [row for row in students if not _is_excluded(row.get("school"), row.get("name"))]
    if selected_identities is not None:
        visible = [row for row in students if _identity(row) in selected_identities]
    for row in visible:
        target = int(row.get("target_video_count") or 0)
        # A6：个人完成率同样只认有单集证据的卡，与组汇总同一口径。
        done = _evidence_count(row)
        # SC-23：完成率唯一实现见 selectors.completion_rate()，分母 0 返回 None。
        row["learning_completion_rate"] = completion_rate(done, target)
        behind = int((row.get("pacing") or {}).get("behind_count") or 0)
        row["learning_risk"] = "高" if behind > 0 or (target and done / target < .6) else "中" if target and done / target < .8 else "稳"

    totals = _summarize_group("all", "全部学习组", "", visible, len(visible))
    return {"ok": True, "groups": group_rows, "students": visible, "summary": totals}


def _evidence_count(row):
    """有单集证据的完成卡数；老行没有该字段时退回规划进度。"""
    value = row.get("evidence_unique_count")
    if value is None:
        return int(row.get("recognized_unique_count") or 0)
    return int(value or 0)


def _summarize_group(group_id, name, school, rows, member_count):
    target = sum(int(row.get("target_video_count") or 0) for row in rows)
    # A6：「已完成」只认有单集证据的卡（自报/云端基线、观看、作答、提交）。
    # 老师表校准数（无单集证据）不进已完成，单独记 calibrated_completed。
    completed = sum(_evidence_count(row) for row in rows)
    calibrated = sum(
        max(0, int(row.get("recognized_unique_count") or 0) - _evidence_count(row))
        for row in rows)
    remaining = max(0, target - completed)
    watched = sum(int(row.get("measured_watch_count") or 0) for row in rows)
    filled = sum(int(row.get("filled_count") or 0) for row in rows)
    submitted = sum(int(row.get("submitted_video_count") or 0) for row in rows)
    at_risk = sum(
        1 for row in rows
        if int((row.get("pacing") or {}).get("behind_count") or 0) > 0
        or (int(row.get("target_video_count") or 0) and _evidence_count(row) / int(row.get("target_video_count") or 1) < .6)
    )
    return {
        "id": group_id, "name": name, "school": school, "member_count": member_count,
        "tracked_count": len(rows), "target": target, "completed": completed,
        "calibrated_completed": calibrated,
        "remaining": remaining, "watched": watched, "filled": filled,
        "submitted": submitted, "at_risk": at_risk,
        "completion_rate": completion_rate(completed, target),
    }
