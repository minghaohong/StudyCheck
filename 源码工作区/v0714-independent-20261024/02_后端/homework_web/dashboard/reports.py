# -*- coding: utf-8 -*-
"""教师端教学报表（v0.7.1 · P2）。

一次遍历算出教师真正会拿去做决定的东西：

- **完成率 / 平均分**：目标学生数、已交人数、自查均分、教师均分、最终均分
- **常见错误**：把学生提交里的 issue 聚合成"这一类错有多少人犯"
- **自查与教师评分偏差**：自查分和教师分差距过大的学生，用于校准评分尺度
- **异常学生**：未提交、连续低分、长期不活跃、被退回、评分严重背离
- **按薄弱点补发**：某个错反复出现的那些学生，一键生成针对性补发作业

口径统一（与数据看板、提交列表一致）：

1. 只取每个（学校 + 学生 + 作业 + 学习日）的最新一条评审记录，
   同一次作业改多次不会把完成率或均分算高。
2. 目标学生以作业的发布范围为准（``audience.identities_for_assignment``），
   即"排除名单 > 指定学生 > 目标分组 > 学校全体"那条优先级链，
   而不是简单取全校学生 —— 否则非目标学生会把完成率拉低。
3. 分数一律换算成百分制后再比较和平均，不同满分的作业才可比。
4. 本模块只读：不写数据库、不改提交状态。
"""

from __future__ import annotations

import io
import re
from collections import defaultdict
from datetime import date, datetime, timezone

from django.conf import settings

from . import grading

from . import audience, selectors
from .models import Assignment, StudentGroup, TeacherFeedback
from .review_repository import ReviewDataError, list_latest_records

# 连续低分的判定：最近两次都低于这条线
LOW_SCORE_LINE = 60.0
# 多久没交算"长期不活跃"
INACTIVE_DAYS = 14
# 自查分与教师分差多少算"严重背离"
DEVIATION_LINE = 20.0
# 常见错误最多列几条
ERROR_LIMIT = 10

RISK_LEVELS = {"high": "高", "medium": "中", "low": "低"}
RISK_LABELS = {
    "not_submitted": "应提交未提交",
    "low_streak": "连续低分",
    "inactive": "长期不活跃",
    "returned": "被教师退回",
    "score_gap": "自查与教师分背离",
}

_WHITESPACE = re.compile(r"[\s\u3000]+")
_TRAILING_PUNCT = re.compile(r"[。．.，,；;：:！!？?、]+$")


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def percent_of(score, max_score) -> float:
    """把任意满分的分数换成百分制；满分缺失时按 0 处理，避免除零。

    折算公式委托 :func:`grading.percent_of` —— 全站只保留一份折算实现。
    （此前 analytics / grading / reports 各有一份，且「满分缺失」的兜底
    不一致：本模块归 0、grading 按满分 100 折算。分数口径出过一次真 bug，
    就是因为多份实现各算各的。）

    两处唯一的差异是兜底值：报表里「连满分都没有」的记录不该被当成
    有效得分，所以这里归 0；折算函数按满分 100 处理，是为了让
    「原始分即百分制」的老数据照旧能算。
    """
    try:
        denominator = float(str(max_score).strip() or 0)
    except (TypeError, ValueError):
        denominator = 0.0
    if denominator <= 0 or score is None or str(score).strip() == "":
        return 0.0
    value = grading.percent_of(score, denominator)
    return round(value, 1) if value is not None else 0.0


def _clean(value) -> str:
    return _WHITESPACE.sub(" ", str(value or "")).strip()


def _topic(text) -> str:
    """问题归类键：去空白、去句末标点、大小写归一。只用于聚合，展示仍用原文。"""
    normalized = _WHITESPACE.sub("", str(text or ""))
    return _TRAILING_PUNCT.sub("", normalized).lower()


def _display_topic(text) -> str:
    raw = _clean(text)
    return _TRAILING_PUNCT.sub("", raw) or raw


def _as_date(value) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed.date()


def _average(values) -> float | None:
    items = [float(value) for value in values if value is not None]
    if not items:
        return None
    return round(sum(items) / len(items), 1)


def _issue_texts(issue) -> tuple[str, str]:
    """从一条 issue 里取出（问题原文, 位置）。"""
    if isinstance(issue, dict):
        message = _clean(issue.get("message") or issue.get("title") or issue.get("code"))
        location = _clean(issue.get("location") or issue.get("section"))
        return message or location, location
    return _clean(issue), ""


def _group_members() -> dict[int, set[tuple[str, str]]]:
    result: dict[int, set[tuple[str, str]]] = defaultdict(set)
    for group in StudentGroup.objects.filter(is_active=True).prefetch_related("members"):
        for member in group.members.all():
            name = _clean(member.student_name)
            if name:
                result[group.pk].add((_clean(member.school_name), name))
    return result


def _latest_feedback() -> dict[tuple[str, str, str], TeacherFeedback]:
    latest: dict[tuple[str, str, str], TeacherFeedback] = {}
    for item in TeacherFeedback.objects.all().order_by("-created_at", "-id"):
        key = (_clean(item.school_name), _clean(item.assignment_key), _clean(item.student_name))
        latest.setdefault(key, item)
    return latest


def _active_profiles() -> list[dict[str, str]]:
    # SC-23：学生分母口径唯一实现见 selectors.active_students()，此处只把
    # Profile 适配成下游使用的 dict，不再自带一份私有过滤。
    return [
        {"school": _clean(item.school_name), "name": _clean(item.student_name)}
        for item in selectors.active_students()
        if _clean(item.student_name)
    ]


def build_risks(
    students,
    *,
    timelines=None,
    last_dates=None,
    decision_codes=None,
    deviations=None,
    today=None,
) -> list[dict]:
    """SC-35-4：报表侧五项风险规则的唯一实现。

    教学报表（``build_reports``）与数据看板（``analytics.build_analytics``）
    共用同一份判定、同一份 ``detail`` 文案（列入原因），避免两处各算一遍、
    文案漂移。口径见 ``02_后端/docs/metrics.md`` §6，两套标记并存不改口径。

    入参（调用方按自己的聚合结构适配后传入）：

    - ``students``：每人 ``{school, name, submitted, submit_count}``。
    - ``timelines``：``(学校, 姓名) -> [(日期, 自查百分分), ...]``，日期为
      ``date`` 或可解析的日期串；内部统一归一后取最近两次判连续低分。
    - ``last_dates``：``(学校, 姓名) -> 最后一次提交日期``（``date`` 或串，
      缺失为 ``None``），判长期不活跃。
    - ``decision_codes``：``(学校, 姓名) -> 教师结论代码``，判被退回。
    - ``deviations``：``(学校, 姓名) -> {ai_score, teacher_score, abs_delta}``，
      判自查与教师分背离。
    - ``today``：默认 ``date.today()``，测试可固定。

    返回与旧 ``build_reports`` 完全一致的 ``risk_rows``：五项按
    ``not_submitted / low_streak / returned / score_gap / inactive`` 顺序，
    每项含 ``code / label / count / level / level_label / students``，
    每人含 ``school / name / detail``（列入原因，非空字符串）。
    """
    today = today or date.today()
    timelines = timelines or {}
    last_dates = last_dates or {}
    decision_codes = decision_codes or {}
    deviations = deviations or {}

    def _timeline(key) -> list:
        normalized = []
        for moment, percent in timelines.get(key, []) or ():
            day = moment if isinstance(moment, date) else _as_date(moment)
            normalized.append((day or date.min, percent))
        # percent may be None (pending review); sort by day only so a
        # same-day None never gets compared against a float score.
        return sorted(normalized, key=lambda entry: entry[0])

    def _last_day(key):
        value = last_dates.get(key)
        if value is None:
            return None
        return value if isinstance(value, date) else _as_date(value)

    risks: dict[str, dict] = {
        code: {"code": code, "label": RISK_LABELS[code], "students": []} for code in RISK_LABELS
    }
    for item in students:
        key = (item["school"], item["name"])
        if not item.get("submitted"):
            risks["not_submitted"]["students"].append({
                "school": item["school"], "name": item["name"], "detail": "还没有任何提交记录",
            })
            continue
        if item.get("submit_count", 0) >= 2:
            # 最近两次都低于及格线才算"连续低分"，单次失手不报。
            # 待复核（score=None，percent 为 None）不是低分，不进判定：
            # 取最近两次有分的提交，否则 None < 60 直接 500。
            recent = [percent for _, percent in _timeline(key)
                      if percent is not None][-2:]
            if len(recent) >= 2 and all(value < LOW_SCORE_LINE for value in recent):
                risks["low_streak"]["students"].append({
                    "school": item["school"], "name": item["name"],
                    "detail": f"最近两次自查分 {recent[0]} / {recent[1]}，均低于 {LOW_SCORE_LINE:.0f}",
                })
        last = _last_day(key)
        if last is not None and (today - last).days > INACTIVE_DAYS:
            risks["inactive"]["students"].append({
                "school": item["school"], "name": item["name"],
                "detail": f"最后一次提交是 {last.isoformat()}，已 {(today - last).days} 天没有新提交",
            })
        if decision_codes.get(key) == TeacherFeedback.Decision.RETURNED:
            risks["returned"]["students"].append({
                "school": item["school"], "name": item["name"], "detail": "教师已标记退回，等待补交",
            })
        deviation = deviations.get(key)
        abs_delta = deviation.get("abs_delta") if deviation is not None else None
        if abs_delta is not None and abs_delta >= DEVIATION_LINE:
            risks["score_gap"]["students"].append({
                "school": item["school"], "name": item["name"],
                "detail": f"自查 {deviation['ai_score']} 分 / 教师 {deviation['teacher_score']} 分，相差 {deviation['abs_delta']} 分",
            })
    risk_rows = []
    for code in ("not_submitted", "low_streak", "returned", "score_gap", "inactive"):
        row = risks[code]
        row["count"] = len(row["students"])
        row["level"] = "high" if code in ("not_submitted", "returned") else "medium"
        row["level_label"] = RISK_LEVELS[row["level"]]
        row["students"] = row["students"][:50]
        risk_rows.append(row)
    return risk_rows


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def build_reports(
    *,
    school_name: str = "",
    assignment_key: str = "",
    group_id: str = "",
    learning_day_key: str = "",
    error_limit: int = ERROR_LIMIT,
) -> dict:
    school_name = _clean(school_name)
    assignment_key = _clean(assignment_key)
    group_id = _clean(group_id)
    learning_day_key = _clean(learning_day_key)

    try:
        records = list(list_latest_records(settings.REVIEW_DATABASE_PATH))
        data_error = ""
    except ReviewDataError as error:
        records = []
        data_error = f"评审数据暂时不可用（{error.code}），以下数字可能不完整。"

    assignments = list(Assignment.objects.all().order_by("-id")[:200])
    assignment_map = {item.assignment_id: item for item in assignments if item.assignment_id}
    groups = list(StudentGroup.objects.filter(is_active=True).order_by("school_name", "name"))
    group_members = _group_members()
    feedback = _latest_feedback()
    profiles = _active_profiles()

    selected_assignment = assignment_map.get(assignment_key)
    selected_group = next((item for item in groups if str(item.pk) == group_id), None)

    # ---- 目标学生：跟着发布范围走 ----
    if selected_assignment is not None:
        targets = audience.identities_for_assignment(selected_assignment)
    elif selected_group is not None:
        targets = set(group_members.get(selected_group.pk, set()))
    elif school_name:
        targets = {(item["school"], item["name"]) for item in profiles if item["school"] == school_name}
    else:
        targets = {(item["school"], item["name"]) for item in profiles}
    targets = {item for item in targets if item[1]}
    if not targets:
        # 没有学生档案时退化成"有提交记录的人"，至少让报表可用
        # [exclusions] 退化分支先过滤。
        from .exclusions import exclude_identities as _exclude_identities

        targets = _exclude_identities({(_clean(record.school_name), _clean(record.student_name)) for record in records})

    def in_scope(record) -> bool:
        key = (_clean(record.school_name), _clean(record.student_name))
        if school_name and key[0] != school_name:
            return False
        if assignment_key and record.assignment_key != assignment_key:
            return False
        if selected_group is not None and key not in group_members.get(selected_group.pk, set()):
            return False
        # 学习日：key 优先，老数据只有 label 时按 label 比对
        if learning_day_key:
            day = _clean(record.learning_day_key) or _clean(record.learning_day_label)
            if day != learning_day_key:
                return False
        return True

    scoped = [record for record in records if in_scope(record)]
    # 目标范围之外的人（比如同一份作业在别的班也有人交）不参与这份报表，
    # 否则"目标 2 人、已交 3 人"这种自相矛盾的数字会出现在总览里。
    if targets:
        scoped = [
            record for record in scoped
            if (_clean(record.school_name), _clean(record.student_name)) in targets
        ]

    # ---- 学生维度聚合 ----
    per_student: dict[tuple[str, str], dict] = defaultdict(
        lambda: {"percents": [], "days": set(), "dates": [], "statuses": set(), "issues": [], "timeline": []}
    )
    for record in scoped:
        key = (_clean(record.school_name), _clean(record.student_name))
        entry = per_student[key]
        percent = percent_of(record.score, record.max_score)
        if percent is not None:
            entry["percents"].append(percent)
        entry["days"].add(record.learning_day_key or record.learning_day_label)
        moment = _as_date(getattr(record, "checked_at", "")) or _as_date(getattr(record, "updated_at", ""))
        if moment is not None:
            entry["dates"].append(moment)
        # 时间线单独存一份：判断"最近两次"必须按日期排，不能按查询返回顺序
        entry["timeline"].append((moment or date.min, percent))
        entry["statuses"].add(_clean(record.status))
        for issue in record.issues or ():
            text, location = _issue_texts(issue)
            if text:
                entry["issues"].append({"text": text, "location": location, "key": _topic(text)})

    students: list[dict] = []
    row_keys = sorted(targets) if targets else sorted(per_student)
    for key in row_keys:
        entry = per_student.get(key)
        latest_feedback = feedback.get((key[0], assignment_key, key[1])) if assignment_key else None
        percents = entry["percents"] if entry else []
        students.append({
            "school": key[0],
            "name": key[1],
            "submitted": bool(entry),
            "submit_count": len(percents),
            "days_done": len(entry["days"]) if entry else 0,
            "ai_score": _average(percents),
            "teacher_score": latest_feedback.teacher_score if latest_feedback else None,
            "final_score": latest_feedback.final_score if latest_feedback else None,
            "decision": latest_feedback.get_decision_display() if latest_feedback else "",
            "decision_code": _clean(latest_feedback.decision) if latest_feedback else "",
            "status": "、".join(sorted(entry["statuses"])) if entry else "未提交",
            "last_date": max(entry["dates"]).isoformat() if entry and entry["dates"] else "",
            "issues": entry["issues"] if entry else [],
        })

    # ---- 总览 ----
    submitted = [item for item in students if item["submitted"]]
    ai_scores = [item["ai_score"] for item in submitted if item["ai_score"] is not None]
    teacher_scores = [item["teacher_score"] for item in submitted if item["teacher_score"] is not None]
    final_scores = [item["final_score"] for item in submitted if item["final_score"] is not None]

    # ---- 自查 vs 教师分偏差 ----
    deviations: list[dict] = []
    for item in submitted:
        if item["ai_score"] is None or item["teacher_score"] is None:
            continue
        delta = round(float(item["teacher_score"]) - float(item["ai_score"]), 1)
        deviations.append({
            "school": item["school"],
            "name": item["name"],
            "ai_score": item["ai_score"],
            "teacher_score": round(float(item["teacher_score"]), 1),
            "delta": delta,
            "abs_delta": round(abs(delta), 1),
            "direction": "教师更低" if delta < 0 else ("教师更高" if delta > 0 else "一致"),
            "tone": "warn" if abs(delta) >= DEVIATION_LINE else "ok",
        })
    deviations.sort(key=lambda item: -item["abs_delta"])
    deviation_index = {(item["school"], item["name"]): item for item in deviations}
    signed = [item["delta"] for item in deviations]

    summary_rate = selectors.completion_rate(len(submitted), students)
    summary = {
        "target_count": len(students),
        "submitted_count": len(submitted),
        "missing_count": len(students) - len(submitted),
        # SC-23：完成率唯一实现见 selectors.completion_rate()，分母 0 返回 None。
        "completion_rate": summary_rate,
        "completion_rate_display": selectors.completion_rate_text(summary_rate),
        # SC-35-1 / metrics.md §4：逐题对错无落库字段，正确率无数据可验；
        # 仪表盘与报表一律返回 None（不展示），绝不拿分数或及格率冒充。
        "accuracy_rate": None,
        "average_ai_score": _average(ai_scores),
        "average_teacher_score": _average(teacher_scores),
        "average_final_score": _average(final_scores),
        "highest_final": round(max(final_scores), 1) if final_scores else None,
        "lowest_final": round(min(final_scores), 1) if final_scores else None,
        "pass_rate": round(100.0 * len([value for value in ai_scores if value >= LOW_SCORE_LINE]) / len(ai_scores), 1)
        if ai_scores else 0.0,
        "record_count": len(scoped),
        # prof-batch2：批改器故障待复核的提交不进任何分数聚合，另计数展示。
        "pending_review_count": len([record for record in scoped if record.score is None]),
        "deviation": {
            "compared": len(deviations),
            "mean_abs": _average([item["abs_delta"] for item in deviations]),
            "mean_signed": _average(signed),
            "teacher_lower": len([value for value in signed if value <= -DEVIATION_LINE]),
            "teacher_higher": len([value for value in signed if value >= DEVIATION_LINE]),
            "consistent": len([value for value in signed if abs(value) < 5]),
        },
    }

    # ---- 常见错误 ----
    error_buckets: dict[str, dict] = {}
    for record in scoped:
        key = (_clean(record.school_name), _clean(record.student_name))
        seen_in_record: set[str] = set()
        for issue in record.issues or ():
            text, location = _issue_texts(issue)
            if not text:
                continue
            bucket_key = _topic(text)
            bucket = error_buckets.setdefault(bucket_key, {
                "text": _display_topic(text),
                "count": 0,
                "students": set(),
                "assignments": set(),
                "locations": set(),
                "sample": text,
                "location": location,
            })
            bucket["count"] += 1
            bucket["students"].add(key)
            bucket["assignments"].add(_clean(record.assignment_name))
            if location:
                bucket["locations"].add(location)
            seen_in_record.add(bucket_key)
    common_errors = []
    for bucket in error_buckets.values():
        student_count = len(bucket["students"])
        common_errors.append({
            "text": bucket["text"],
            "sample": bucket["sample"],
            "count": bucket["count"],
            "student_count": student_count,
            "assignment_count": len(bucket["assignments"]),
            "assignments": sorted(bucket["assignments"])[:5],
            "locations": sorted(bucket["locations"])[:5],
            "share": round(100.0 * student_count / len(submitted), 1) if submitted else 0.0,
            "students": sorted(bucket["students"]),
        })
    common_errors.sort(key=lambda item: (-item["student_count"], -item["count"], item["text"]))
    common_errors = common_errors[: max(1, int(error_limit or ERROR_LIMIT))]

    # ---- 异常学生 ----
    # SC-35-4：五项规则的唯一实现见 build_risks()，数据看板复用同一份判定。
    risk_rows = build_risks(
        students,
        timelines={key: value.get("timeline", []) for key, value in per_student.items()},
        last_dates={(item["school"], item["name"]): _as_date(item["last_date"]) for item in students},
        decision_codes={(item["school"], item["name"]): item["decision_code"] for item in students},
        deviations=deviation_index,
    )

    # ---- 按薄弱点补发候选 ----
    reassign = []
    for bucket in common_errors:
        affected = [key for key in bucket["students"] if key in targets]
        if len(affected) < 2:
            continue
        reassign.append({
            "topic": bucket["text"],
            "count": bucket["count"],
            "student_count": len(affected),
            "students": [{"school": key[0], "name": key[1]} for key in affected[:60]],
            "suggested_title": f"薄弱点专项补练 · {bucket['text']}"[:160],
            "suggested_instructions": (
                f"针对「{bucket['text']}」的专项补练。\n\n"
                f"- 上一次作业里，这个点一共出现 {bucket['count']} 次，涉及 {len(affected)} 名学生。\n"
                f"- 请按老师评语逐条对照修改，改完再自查一遍。\n"
            ),
        })
    reassign.sort(key=lambda item: (-item["student_count"], -item["count"]))

    # ---- 维度对比 ----
    group_rows = []
    for group in groups:
        members = group_members.get(group.pk, set())
        if school_name:
            members = {item for item in members if item[0] == school_name}
        if not members:
            continue
        member_records = [record for record in scoped
                          if (_clean(record.school_name), _clean(record.student_name)) in members]
        done = {(_clean(record.school_name), _clean(record.student_name)) for record in member_records}
        percents = [p for p in (percent_of(record.score, record.max_score) for record in member_records) if p is not None]
        group_rows.append({
            "id": group.pk,
            "name": group.name,
            "school": group.school_name,
            "member_count": len(members),
            "submitted_count": len(done),
            # SC-23：完成率唯一实现见 selectors.completion_rate()。此处 members
            # 已由上方的 `if not members: continue` 保证非空，分母不可能为 0。
            "completion_rate": selectors.completion_rate(len(done), members),
            "completion_rate_display": selectors.completion_rate_text(selectors.completion_rate(len(done), members)),
            "average_score": _average(percents),
            "selected": selected_group is not None and group.pk == selected_group.pk,
        })
    group_rows.sort(key=lambda item: -item["completion_rate"])

    assignment_rows = []
    for item in assignments:
        if school_name and _clean(item.school_name) != school_name:
            continue
        rows_of = [record for record in records if record.assignment_key == item.assignment_id]
        scope = audience.identities_for_assignment(item)
        done = {(_clean(record.school_name), _clean(record.student_name)) for record in rows_of}
        percents = [p for p in (percent_of(record.score, record.max_score) for record in rows_of) if p is not None]
        total = len(scope) or len(done)
        assignment_rows.append({
            "assignment_key": item.assignment_id,
            "title": item.title,
            "school": item.school_name,
            "status": item.get_status_display(),
            "deadline": item.deadline_at,
            "target_count": total,
            "submitted_count": len(done & scope) if scope else len(done),
            "completion_rate": selectors.completion_rate(len(done & scope) if scope else len(done), total),
            "completion_rate_display": selectors.completion_rate_text(selectors.completion_rate(len(done & scope) if scope else len(done), total)),
            "average_score": _average(percents),
            "selected": item.assignment_id == assignment_key,
        })

    schools = sorted({item["school"] for item in students if item["school"]})
    # 学习日选项：取自评审记录里真实出现过的学习日，key 与 label 都要留，
    # 老数据可能只有 label（没有 key），下拉要能选到它。
    day_options: list[dict[str, str]] = []
    seen_days: set[tuple[str, str]] = set()
    for record in records:
        key = _clean(record.learning_day_key)
        label = _clean(record.learning_day_label) or key
        if not (key or label):
            continue
        if (key, label) in seen_days:
            continue
        seen_days.add((key, label))
        day_options.append({"key": key or label, "label": label})
    day_options.sort(key=lambda item: item["label"])
    selected_day_label = next(
        (item["label"] for item in day_options if item["key"] == learning_day_key), ""
    )

    return {
        "data_error": data_error,
        "summary": summary,
        "students": students,
        "deviations": deviations,
        "common_errors": common_errors,
        "risks": risk_rows,
        "reassign": reassign,
        "groups": group_rows,
        "assignments": assignment_rows,
        "filters": {
            "school_name": school_name,
            "assignment_key": assignment_key,
            "group_id": group_id,
            "learning_day_key": learning_day_key,
            "assignment_title": selected_assignment.title if selected_assignment else "全部作业",
            "group_name": selected_group.name if selected_group else "全部分组",
            "day_label": selected_day_label,
            "scope_label": " · ".join(part for part in [
                school_name,
                selected_assignment.title if selected_assignment else "全部作业",
                selected_group.name if selected_group else "",
                selected_day_label,
            ] if part) or "全部数据",
        },
        "options": {
            "schools": schools,
            "assignments": [
                {"key": item.assignment_id, "title": item.title, "school": item.school_name}
                for item in assignments if item.assignment_id
            ],
            "groups": [{"id": item.pk, "name": item.name, "school": item.school_name} for item in groups],
            "days": day_options,
        },
    }


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------

EXPORT_SHEETS = ("总览", "学生明细", "常见错误", "评分偏差", "异常学生", "薄弱点补发", "分组对比", "作业对比")


def _sheet_rows(report: dict) -> list[tuple[str, list[str], list[list]]]:
    """把报表摊平成（表名, 表头, 数据行）三元组，xlsx 与 csv 共用同一份数据。"""
    summary = report["summary"]
    sheets: list[tuple[str, list[str], list[list]]] = [
        ("总览", ["指标", "数值"], [
            ["统计范围", report["filters"]["scope_label"]],
            ["目标学生数", summary["target_count"]],
            ["已提交人数", summary["submitted_count"]],
            ["未提交人数", summary["missing_count"]],
            ["完成率(%)", summary["completion_rate_display"]],
            ["自查平均分", summary["average_ai_score"]],
            ["教师平均分", summary["average_teacher_score"]],
            ["最终平均分", summary["average_final_score"]],
            ["最高最终分", summary["highest_final"]],
            ["最低最终分", summary["lowest_final"]],
            ["自查及格率(%)", summary["pass_rate"]],
            ["评审记录条数", summary["record_count"]],
            ["评分偏差-可比人数", summary["deviation"]["compared"]],
            ["评分偏差-平均绝对偏差", summary["deviation"]["mean_abs"]],
            ["评分偏差-平均带符号偏差", summary["deviation"]["mean_signed"]],
            ["评分偏差-教师更低人数", summary["deviation"]["teacher_lower"]],
            ["评分偏差-教师更高人数", summary["deviation"]["teacher_higher"]],
            ["评分偏差-基本一致人数", summary["deviation"]["consistent"]],
        ]),
        ("学生明细",
         ["学校", "姓名", "是否提交", "提交次数", "学习日数", "自查分", "教师分", "最终分", "教师结论", "最近提交", "风险"],
         [[
             item["school"], item["name"], "已提交" if item["submitted"] else "未提交",
             item["submit_count"], item["days_done"], item["ai_score"], item["teacher_score"],
             item["final_score"], item["decision"], item["last_date"],
             "、".join(_risk_labels_for(item, report)) or "",
         ] for item in report["students"]]),
        ("常见错误", ["问题", "出现次数", "涉及学生", "涉及作业", "占已交比例(%)", "常见位置"],
         [[
             item["text"], item["count"], item["student_count"], item["assignment_count"],
             item["share"], "、".join(item["locations"]),
         ] for item in report["common_errors"]]),
        ("评分偏差", ["学校", "姓名", "自查分", "教师分", "偏差(教师-自查)", "绝对偏差", "方向"],
         [[
             item["school"], item["name"], item["ai_score"], item["teacher_score"],
             item["delta"], item["abs_delta"], item["direction"],
         ] for item in report["deviations"]]),
        ("异常学生", ["类型", "级别", "学校", "姓名", "说明"],
         [[
             risk["label"], risk["level_label"], item["school"], item["name"], item["detail"],
         ] for risk in report["risks"] for item in risk["students"]]),
        ("薄弱点补发", ["薄弱点", "出现次数", "涉及学生数", "涉及学生", "建议作业名"],
         [[
             item["topic"], item["count"], item["student_count"],
             "、".join(f"{entry['school']}{entry['name']}" for entry in item["students"][:20]),
             item["suggested_title"],
         ] for item in report["reassign"]]),
        ("分组对比", ["分组", "学校", "成员数", "已提交", "完成率(%)", "平均分"],
         [[
             item["name"], item["school"], item["member_count"], item["submitted_count"],
             selectors.completion_rate_text(item["completion_rate"]), item["average_score"],
         ] for item in report["groups"]]),
        ("作业对比", ["作业", "学校", "状态", "目标人数", "已提交", "完成率(%)", "平均分"],
         [[
             item["title"], item["school"], item["status"], item["target_count"],
             item["submitted_count"], selectors.completion_rate_text(item["completion_rate"]), item["average_score"],
         ] for item in report["assignments"]]),
    ]
    return sheets


def _risk_labels_for(student: dict, report: dict) -> list[str]:
    labels = []
    for risk in report["risks"]:
        for item in risk["students"]:
            if item["school"] == student["school"] and item["name"] == student["name"]:
                labels.append(risk["label"])
                break
    return labels


def export_workbook(report: dict) -> tuple[bytes, str, str]:
    """生成导出文件，返回 ``(内容, content_type, 文件名后缀)``。

    有 openpyxl 时给真正的多 sheet xlsx；没装则降级成单个 CSV（分节拼接），
    而不是让教师点导出直接报 500 —— 数据能拿走比格式漂亮更要紧。
    """
    sheets = _sheet_rows(report)
    stamp = datetime.now().strftime("%Y%m%d")
    scope = _clean(report["filters"]["scope_label"]).replace(" ", "")[:40] or "全部数据"
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
    except Exception:
        return _export_csv(sheets), "text/csv; charset=utf-8", f"-{scope}-{stamp}.csv"

    workbook = Workbook()
    workbook.remove(workbook.active)
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="2F5597")
    for title, headers, rows in sheets:
        sheet = workbook.create_sheet(title=title[:31])
        sheet.append(headers)
        for cell in sheet[1]:
            cell.font = header_font
            cell.fill = header_fill
        for row in rows:
            sheet.append(["" if value is None else value for value in row])
        for index, header in enumerate(headers, start=1):
            width = max([len(str(header))] + [len(str(row[index - 1] or "")) for row in rows] or [8])
            sheet.column_dimensions[sheet.cell(row=1, column=index).column_letter].width = min(48, max(10, width + 2))
    buffer = io.BytesIO()
    workbook.save(buffer)
    return (
        buffer.getvalue(),
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        f"-{scope}-{stamp}.xlsx",
    )


def _export_csv(sheets: list[tuple[str, list[str], list[list]]]) -> bytes:
    """降级导出：所有表拼进一个 CSV，用空行与节标题分隔。"""
    import csv

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    for title, headers, rows in sheets:
        writer.writerow([f"=== {title} ==="])
        writer.writerow(headers)
        for row in rows:
            writer.writerow(["" if value is None else value for value in row])
        writer.writerow([])
    # 带 BOM，Excel 打开中文不乱码
    return b"\xef\xbb\xbf" + buffer.getvalue().encode("utf-8")
