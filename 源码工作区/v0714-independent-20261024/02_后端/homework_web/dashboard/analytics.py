# -*- coding: utf-8 -*-
"""教师端数据看板聚合（v0.6.0）。

支持三个维度分别查看数据：
- 学校：同一份作业在不同学校的完成情况
- 作业：不同作业之间的完成率、平均分对比
- 分组：同一作业下各班/各组的进度差异

统一口径：
- 只统计每个学生（学校 + 姓名）在同一作业、同一学习日的最新一次记录，
  与教师提交列表保持一致，避免同一次作业的多次修改被重复计数。
- 完成率 = 有提交记录的目标学生数 / 目标学生总数。
- 分数换算成百分制后再平均，避免不同满分作业之间不可比。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from django.conf import settings

from . import audience, logical_assignment, reports, selectors
from .models import Assignment, StudentGroup, TeacherFeedback
from .review_repository import ReviewDataError, list_latest_records


def percent_of(score: float, max_score: float) -> float | None:
    """分数折算成百分制；批改器故障待复核（score 为 None）时返回 None，
    不把待复核偷偷按 0 分算进最低分/平均分。"""
    if score is None:
        return None
    if not max_score:
        return 0.0
    return round(100.0 * float(score) / float(max_score), 1)


def _group_members() -> dict[int, set[tuple[str, str]]]:
    result: dict[int, set[tuple[str, str]]] = defaultdict(set)
    for group in StudentGroup.objects.filter(is_active=True).prefetch_related("members"):
        for member in group.members.all():
            name = (member.student_name or "").strip()
            if name:
                result[group.pk].add(((member.school_name or "").strip(), name))
    return result


def _latest_feedback() -> dict[tuple[str, str, str], TeacherFeedback]:
    latest: dict[tuple[str, str, str], TeacherFeedback] = {}
    for item in TeacherFeedback.objects.all().order_by("-created_at", "-id"):
        key = (item.school_name.strip(), item.assignment_key.strip(), item.student_name.strip())
        latest.setdefault(key, item)
    return latest


def _issue_texts(issue: dict) -> str:
    for field in ("message", "title", "code"):
        value = str(issue.get(field) or "").strip()
        if value:
            return value
    return ""


def build_analytics(*, school_name: str = "", assignment_key: str = "", group_id: str = "") -> dict:
    try:
        records = list(list_latest_records(settings.REVIEW_DATABASE_PATH))
        data_error = ""
    except ReviewDataError as error:
        records = []
        data_error = f"评审数据暂时不可用（{error.code}），以下数字可能不完整。"

    # One row per (title, school): the same homework published twice under a new
    # id must not appear twice in the board picker.  Keep the newest release.
    assignments = []
    seen_assignments = set()
    for item in Assignment.objects.all().order_by("-id")[:200]:
        identity = (str(item.title or "").strip(), str(item.school_name or "").strip())
        if identity in seen_assignments:
            continue
        seen_assignments.add(identity)
        assignments.append(item)
    assignment_map = {item.assignment_id: item for item in assignments if item.assignment_id}
    # Group by title so one homework imported under several keys appears once.
    labels = logical_assignment.group_by_title(records)
    review_assignments = {}
    for title, entry in labels.items():
        key = logical_assignment.logical_key(title, entry["keys"])
        review_assignments.setdefault(key, {
            "key": key,
            "title": title,
            "school": next(iter(entry["schools"])) if len(entry["schools"]) == 1 else "多校",
        })
    groups = list(StudentGroup.objects.filter(is_active=True).order_by("school_name", "name"))
    group_members = _group_members()
    feedback = _latest_feedback()
    # SC-23：学生分母口径唯一实现见 selectors.active_students()，此处只做
    # 返回类型适配（Profile -> 下游使用的 dict），不再自带一份私有过滤。
    students = [
        {
            "user_id": item.user_id,
            "school_name": item.school_name,
            "student_name": item.student_name,
        }
        for item in selectors.active_students()
    ]

    selected_group = None
    if group_id:
        selected_group = next((item for item in groups if str(item.pk) == str(group_id)), None)
    selected_assignment = assignment_map.get(assignment_key)

    # A legacy raw key or a title-merge logical key must both resolve to the
    # same grouped option, otherwise the board silently falls back to "all".
    resolved_key = assignment_key
    if assignment_key and assignment_key not in assignment_map:
        resolved = logical_assignment.resolve(labels, assignment_key)
        if resolved is not None:
            resolved_key = logical_assignment.logical_key(resolved[0], resolved[1]["keys"])

    def local_targets(key: str) -> set[tuple[str, str]]:
        matching = [record for record in records if logical_assignment.matches(record, key)
                    and (not school_name or record.school_name.strip() == school_name)]
        schools = {record.school_name.strip() for record in matching if record.school_name.strip()}
        result = {(item["school_name"].strip(), item["student_name"].strip())
                  for item in students if item["school_name"].strip() in schools}
        result.update((record.school_name.strip(), record.student_name.strip()) for record in matching)
        # [exclusions] local_targets 不再把提交者无条件并回（C §2 页 3）。
        from .exclusions import exclude_identities as _exclude_identities

        result = _exclude_identities(result)
        return {identity for identity in result if identity[1]}

    def in_scope(record) -> bool:
        if school_name and record.school_name.strip() != school_name:
            return False
        if assignment_key and not logical_assignment.matches(record, resolved_key):
            return False
        if selected_group is not None:
            if record.school_name.strip() != selected_group.school_name.strip():
                return False
            if (record.school_name.strip(), record.student_name.strip()) not in group_members.get(selected_group.pk, set()):
                return False
        return True

    scoped = [record for record in records if in_scope(record)]

    # 目标学生严格复用发布/提醒的统一口径。若同时选择作业和分组，
    # 取二者交集，避免数据看板把未收到该作业的组员算入分母。
    if selected_assignment is not None:
        targets = audience.identities_for_assignment(selected_assignment)
        if selected_group is not None:
            targets &= set(group_members.get(selected_group.pk, set()))
    elif resolved_key and resolved_key in review_assignments:
        targets = local_targets(resolved_key)
        if selected_group is not None:
            targets &= set(group_members.get(selected_group.pk, set()))
    elif selected_group is not None:
        targets = set(group_members.get(selected_group.pk, set()))
    elif school_name:
        targets = {(item["school_name"].strip(), item["student_name"].strip()) for item in students
                   if item["school_name"].strip() == school_name}
    else:
        targets = {(record.school_name.strip(), record.student_name.strip()) for record in records}
    # [exclusions] 默认分支与退化分支的记录身份集合先过滤。
    from .exclusions import exclude_identities as _exclude_identities

    targets = _exclude_identities(targets)
    targets = {item for item in targets if item[1]}
    if not targets:
        targets = _exclude_identities({(record.school_name.strip(), record.student_name.strip()) for record in scoped})

    # 作业或分组筛选启用时，所有统计口径都必须先限制在同一目标名单。
    # 否则历史上误收进来的提交会继续污染记录数、学习日与薄弱点统计，
    # 即使学生明细和完成率已经按 targets 过滤也会出现上下数字不一致。
    if assignment_key or selected_group is not None:
        scoped = [
            record for record in scoped
            if (record.school_name.strip(), record.student_name.strip()) in targets
        ]

    completed = {(record.school_name.strip(), record.student_name.strip()) for record in scoped}
    completed &= targets if targets else completed

    # 学生明细
    per_student: dict[tuple[str, str], dict] = defaultdict(lambda: {"days": set(), "scores": [], "status": set(), "updated": "", "timeline": [], "dates": []})
    for record in scoped:
        key = (record.school_name.strip(), record.student_name.strip())
        entry = per_student[key]
        entry["days"].add(record.learning_day_label or record.assignment_name)
        percent = percent_of(record.score, record.max_score)
        if percent is not None:
            entry["scores"].append(percent)
        entry["status"].add(record.status)
        entry["updated"] = max(entry["updated"], str(getattr(record, "updated_at", "") or ""))
        # SC-35-4：给共用 risks 判定留时间线（日期, 自查百分分）与提交日期，
        # 与 reports.build_reports 的 per_student 同形，不再另扫一遍记录。
        moment = reports._as_date(getattr(record, "checked_at", "") or "") or reports._as_date(getattr(record, "updated_at", "") or "")
        if moment is not None:
            entry["timeline"].append((moment, percent))
            entry["dates"].append(moment)
        else:
            entry["timeline"].append((date.min, percent))

    student_rows = []
    for key in sorted(targets or per_student.keys(), key=lambda item: (item[0], item[1])):
        entry = per_student.get(key)
        fb = feedback.get((key[0], assignment_key, key[1])) if assignment_key else None
        student_rows.append({
            "school": key[0],
            "name": key[1],
            "submitted": bool(entry),
            "days_done": len(entry["days"]) if entry else 0,
            "ai_score": round(sum(entry["scores"]) / len(entry["scores"]), 1) if entry and entry["scores"] else None,
            "teacher_score": fb.teacher_score if fb else None,
            "final_score": fb.final_score if fb else None,
            "decision": fb.get_decision_display() if fb else "",
            "status": "、".join(sorted(entry["status"])) if entry else "未提交",
            "updated": entry["updated"] if entry else "",
        })

    ai_scores = [row["ai_score"] for row in student_rows if row["ai_score"] is not None]
    teacher_scores = [row["teacher_score"] for row in student_rows if row["teacher_score"] is not None]
    final_scores = [row["final_score"] for row in student_rows if row["final_score"] is not None]
    submitted_count = len([row for row in student_rows if row["submitted"]])

    # SC-35-4：风险列表复用报表侧五项规则（reports.build_risks），与
    # teacher_reports 同一份判定、同一份列入原因；只用本函数已算好的
    # per_student 聚合，不再另读一遍评审库（否则一次加载变三遍全量读库，
    # 恶化 SC-35-2）。教师结论只在选了作业时才挂得到，与学生明细同口径。
    risk_decision_codes: dict[tuple[str, str], str] = {}
    risk_deviations: dict[tuple[str, str], dict] = {}
    for row in student_rows:
        risk_key = (row["school"], row["name"])
        risk_fb = feedback.get((risk_key[0], assignment_key, risk_key[1])) if assignment_key else None
        risk_decision_codes[risk_key] = risk_fb.decision if risk_fb else ""
        if row["ai_score"] is not None and row["teacher_score"] is not None:
            risk_delta = round(float(row["teacher_score"]) - float(row["ai_score"]), 1)
            risk_deviations[risk_key] = {
                "ai_score": row["ai_score"],
                "teacher_score": round(float(row["teacher_score"]), 1),
                "abs_delta": round(abs(risk_delta), 1),
            }
    risks = reports.build_risks(
        [
            {
                "school": row["school"],
                "name": row["name"],
                "submitted": row["submitted"],
                "submit_count": len(per_student.get((row["school"], row["name"]), {}).get("scores", [])),
            }
            for row in student_rows
        ],
        timelines={key: value.get("timeline", []) for key, value in per_student.items()},
        last_dates={
            key: (max(value["dates"]) if value.get("dates") else None)
            for key, value in per_student.items()
        },
        decision_codes=risk_decision_codes,
        deviations=risk_deviations,
    )

    summary_rate = selectors.completion_rate(submitted_count, student_rows)
    summary = {
        "target_count": len(student_rows),
        "submitted_count": submitted_count,
        "missing_count": len(student_rows) - submitted_count,
        # SC-23：完成率唯一实现见 selectors.completion_rate()，分母 0 返回 None。
        "completion_rate": summary_rate,
        "completion_rate_display": selectors.completion_rate_text(summary_rate),
        # SC-35-1 / metrics.md §4：逐题对错无落库字段，正确率无数据可验；
        # 仪表盘一律返回 None（不展示），绝不拿分数或及格率冒充。
        "accuracy_rate": None,
        "average_ai_score": round(sum(ai_scores) / len(ai_scores), 1) if ai_scores else None,
        "average_teacher_score": round(sum(teacher_scores) / len(teacher_scores), 1) if teacher_scores else None,
        "average_final_score": round(sum(final_scores) / len(final_scores), 1) if final_scores else None,
        "highest_final": round(max(final_scores), 1) if final_scores else None,
        "lowest_final": round(min(final_scores), 1) if final_scores else None,
        "record_count": len(scoped),
        # prof-batch2：批改器故障待复核的提交不进任何分数聚合，另计数展示。
        "pending_review_count": len([record for record in scoped if record.score is None]),
    }

    day_rows: dict[str, dict] = {}
    for record in scoped:
        label = record.learning_day_label or record.learning_day_key or "未标注学习日"
        row = day_rows.setdefault(label, {"label": label, "count": 0, "scores": []})
        row["count"] += 1
        percent = percent_of(record.score, record.max_score)
        if percent is not None:
            row["scores"].append(percent)
    days = [
        {"label": row["label"], "count": row["count"],
         "average_score": round(sum(row["scores"]) / len(row["scores"]), 1) if row["scores"] else 0}
        for row in sorted(day_rows.values(), key=lambda item: item["label"])
    ]

    # 作业维度对比
    assignment_rows = []
    for item in assignments:
        records_of = [record for record in records if record.assignment_key == item.assignment_id]
        rows_of = [record for record in records_of if (not school_name or record.school_name.strip() == school_name)]
        target_set = audience.identities_for_assignment(item)
        if selected_group is not None:
            target_set &= set(group_members.get(selected_group.pk, set()))
        rows_of = [
            record for record in rows_of
            if (record.school_name.strip(), record.student_name.strip()) in target_set
        ]
        done = {(record.school_name.strip(), record.student_name.strip()) for record in rows_of} & target_set
        total = len({row for row in target_set if row[1]}) or len(done)
        scores_of = [p for p in (percent_of(record.score, record.max_score) for record in rows_of) if p is not None]
        assignment_rows.append({
            "assignment_key": item.assignment_id,
            "title": item.title,
            "school": item.school_name,
            "status": item.get_status_display(),
            "deadline": item.deadline_at,
            "target_count": total,
            "submitted_count": len(done & target_set) if target_set else len(done),
            "completion_rate": selectors.completion_rate(len(done & target_set) if target_set else len(done), total),
            "completion_rate_display": selectors.completion_rate_text(selectors.completion_rate(len(done & target_set) if target_set else len(done), total)),
            "average_score": round(sum(scores_of) / len(scores_of), 1) if scores_of else None,
            "selected": item.assignment_id == assignment_key,
        })

    for key, option in review_assignments.items():
        if key in assignment_map:
            continue
        target_set = local_targets(key)
        if selected_group is not None:
            target_set &= set(group_members.get(selected_group.pk, set()))
        rows_of = [record for record in records if logical_assignment.matches(record, key)
                   and (record.school_name.strip(), record.student_name.strip()) in target_set]
        done = {(record.school_name.strip(), record.student_name.strip()) for record in rows_of}
        scores_of = [p for p in (percent_of(record.score, record.max_score) for record in rows_of) if p is not None]
        total = len(target_set)
        assignment_rows.append({
            "assignment_key": key, "title": option["title"], "school": option["school"],
            "status": "本地导入·估算名单", "deadline": None,
            "target_count": total, "submitted_count": len(done),
            "completion_rate": selectors.completion_rate(len(done), total),
            "completion_rate_display": selectors.completion_rate_text(selectors.completion_rate(len(done), total)),
            "average_score": round(sum(scores_of) / len(scores_of), 1) if scores_of else None,
            "selected": key == assignment_key,
        })

    # 分组维度对比
    group_rows = []
    for group in groups:
        members = group_members.get(group.pk, set())
        eligible_members = set(members)
        if selected_assignment is not None:
            eligible_members &= audience.identities_for_assignment(selected_assignment)
        member_records = [record for record in records
                          if (record.school_name.strip(), record.student_name.strip()) in eligible_members
                          and (not assignment_key or record.assignment_key == assignment_key)]
        done = {(record.school_name.strip(), record.student_name.strip()) for record in member_records}
        scores_of = [p for p in (percent_of(record.score, record.max_score) for record in member_records) if p is not None]
        group_rows.append({
            "id": group.pk,
            "name": group.name,
            "school": group.school_name,
            "member_count": len(eligible_members),
            "submitted_count": len(done),
            "completion_rate": selectors.completion_rate(len(done), eligible_members),
            "completion_rate_display": selectors.completion_rate_text(selectors.completion_rate(len(done), eligible_members)),
            "average_score": round(sum(scores_of) / len(scores_of), 1) if scores_of else None,
            "selected": selected_group is not None and selected_group.pk == group.pk,
        })

    # 薄弱点
    weak_counts: dict[str, int] = {}
    for record in scoped:
        for issue in record.issues or ():
            text = _issue_texts(issue) if isinstance(issue, dict) else str(issue)
            if text:
                weak_counts[text] = weak_counts.get(text, 0) + 1
    weak_points = [
        {"text": text, "count": count}
        for text, count in sorted(weak_counts.items(), key=lambda pair: -pair[1])[:8]
    ]

    buckets = {"0-59": 0, "60-69": 0, "70-79": 0, "80-89": 0, "90-100": 0}
    for score in ai_scores:
        if score < 60:
            buckets["0-59"] += 1
        elif score < 70:
            buckets["60-69"] += 1
        elif score < 80:
            buckets["70-79"] += 1
        elif score < 90:
            buckets["80-89"] += 1
        else:
            buckets["90-100"] += 1

    return {
        "data_error": data_error,
        "summary": summary,
        "students": student_rows,
        "risks": risks,
        "days": days,
        "assignments": assignment_rows,
        "groups": group_rows,
        "weak_points": weak_points,
        "score_buckets": buckets,
        "filters": {
            "school_name": school_name,
            "assignment_key": assignment_key,
            "group_id": str(group_id or ""),
            "assignment_title": selected_assignment.title if selected_assignment else review_assignments.get(resolved_key, {}).get("title", "全部作业"),
            "group_name": selected_group.name if selected_group else "全部分组",
            "scope_label": " · ".join(item for item in [
                school_name or "",
                selected_assignment.title if selected_assignment else review_assignments.get(resolved_key, {}).get("title", "全部作业"),
                selected_group.name if selected_group else "",
            ] if item) or "全部数据",
        },
        "options": {
            "schools": sorted({item["school_name"].strip() for item in students if item["school_name"].strip()}),
            "assignments": ([{"key": item.assignment_id, "title": item.title, "school": item.school_name}
                             for item in assignments if item.assignment_id]
                            + [option for key, option in review_assignments.items() if key not in assignment_map]),
            "groups": [{"id": item.pk, "name": item.name, "school": item.school_name} for item in groups],
        },
    }
