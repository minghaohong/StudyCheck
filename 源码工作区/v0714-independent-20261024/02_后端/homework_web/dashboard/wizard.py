# -*- coding: utf-8 -*-
"""发布作业向导（v0.7.0 · P1）。

原来的"教学中心"右侧栏把所有字段摊成一屏，老师容易漏填时间、忘设自查
门槛，也看不见"这份作业到底发给谁、发出去学生看到什么"。

向导把它拆成六步，每步只问一类问题：

1. 基本信息 —— 名称、学校、优先级、状态
2. 目标学生 —— 分组 / 个别学生 / 排除名单，**实时显示覆盖人数**
3. 内容     —— 学习要求 + Markdown 原文
4. 规则     —— 自查门槛、必看视频、最低学习时长、字段与量表
5. 时间     —— 开放时间、截止时间、任务版本
6. 学生视角 —— 脱敏后的实际下发内容预览 + 风险提醒

这一层是**纯数据层**，不碰 ``request``/``HttpResponse``，视图只负责搬运。
因此每一步都可以脱离 HTTP 直接单测，测试就是对着 dict 断言。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from django.db import transaction
from django.utils import timezone as django_timezone
from django.utils.dateparse import parse_datetime

from accounts.models import Profile
from . import audience, student_view
from .exclusions import excluded_q
from .models import Assignment, AssignmentVersion, StudentGroup

WIZARD_STEPS = [
    {"key": "basic", "title": "基本信息", "hint": "名称、学校与优先级"},
    {"key": "audience", "title": "目标学生", "hint": "分组 / 个别学生 / 排除名单"},
    {"key": "content", "title": "内容", "hint": "学习要求与 Markdown 原文"},
    {"key": "rules", "title": "规则", "hint": "自查门槛、必看视频、学习时长"},
    {"key": "schedule", "title": "时间", "hint": "开放与截止时间"},
    {"key": "preview", "title": "学生视角", "hint": "确认学生实际看到的内容"},
]
STEP_KEYS = [step["key"] for step in WIZARD_STEPS]

TEXT_FIELDS = ("title", "school_name", "audience", "priority", "status", "instructions",
               "source_markdown", "source_filename", "rubric_version")
INT_FIELDS = ("task_version", "self_check_pass_score", "min_learning_seconds", "answer_minutes")
# 多值字段：向导里是勾选框/多选，需要从 request.POST.getlist 或显式 lists 取。
# required_videos 不在此列——它是以 JSON 字符串（required_videos_json）提交的
# 对象数组，由下面单独解析；放进 LIST_FIELDS 只会得到一条永远被覆盖的死分支。
LIST_FIELDS = ("group_ids", "student_ids", "exclude_ids")

MAX_TITLE = 160
MAX_INSTRUCTIONS = 8000
MAX_SOURCE_MARKDOWN = 2 * 1024 * 1024


# ---------------------------------------------------------------------------
# 输入规范化：同时兼容 Django request.POST 和普通 dict
# ---------------------------------------------------------------------------

def _text(value) -> str:
    return str(value or "").strip()


def _int(value, default: int = 0) -> int:
    text = str(value or "").strip()
    if not text:
        return default
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return default


def _parse_when(value) -> datetime | None:
    """接受 `datetime-local` 的 ``YYYY-MM-DDTHH:MM`` 与 ``YYYY-MM-DD HH:MM``。

    教师端浏览器按本地时间提交，库里存 UTC（Django 默认 ``USE_TZ=True``），
    所以 naive 值必须显式按当前时区补上，否则会出现"填 18:00 存成 UTC 18:00"
    导致截止时间差 8 小时的错。
    """
    if not value:
        return None
    if isinstance(value, datetime):
        moment = value
    else:
        text = str(value).strip().replace("T", " ")
        if not text:
            return None
        moment = parse_datetime(text)
        if moment is None:
            return None
    if django_timezone.is_naive(moment):
        moment = django_timezone.make_aware(moment, django_timezone.get_current_timezone())
    return moment


def normalize(data, *, lists=None) -> dict:
    """把原始输入收敛成向导内部字段。

    ``data`` 是 ``Mapping``（``request.POST`` 也满足），``lists`` 显式给出
    多值字段，便于从 ``request.POST.getlist`` 取勾选的分组/学生。
    """
    lists = lists or {}
    payload: dict = {}
    for field in TEXT_FIELDS:
        payload[field] = _text(data.get(field))
    for field in INT_FIELDS:
        payload[field] = _int(data.get(field))
    for field in LIST_FIELDS:
        payload[field] = [str(item).strip() for item in (lists.get(field) or data.get(field) or []) if str(item).strip()]

    payload["opens_at"] = _parse_when(data.get("opens_at"))
    payload["deadline_at"] = _parse_when(data.get("deadline_at"))
    payload["required_videos"] = _parse_json_list(data.get("required_videos_json"))
    payload["fields_schema"] = _parse_json_dict(data.get("fields_schema_json"))
    payload["rubric"] = _parse_json_dict(data.get("rubric_json"))
    # 答案片段风险在入口就算一次，预览与提交共用同一个结论
    payload["markdown_has_answer_risk"] = student_view.has_private_answers(payload["source_markdown"])
    return payload


def _parse_json_list(raw) -> list:
    if raw in (None, ""):
        return []
    if isinstance(raw, (list, tuple)):
        return [str(item) for item in raw]
    try:
        parsed = json.loads(str(raw))
    except (TypeError, ValueError):
        raise ValueError("必看视频不是合法 JSON，必须是数组。")
    if not isinstance(parsed, list):
        raise ValueError("必看视频必须是 JSON 数组。")
    return [str(item) for item in parsed]


def _parse_json_dict(raw) -> dict:
    if raw in (None, ""):
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(str(raw))
    except (TypeError, ValueError):
        raise ValueError("JSON 字段不合法。")
    if not isinstance(parsed, dict):
        raise ValueError("JSON 字段必须是对象。")
    return parsed


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------

def validate(payload: dict) -> dict:
    """返回 ``{"ok": bool, "errors": [str], "scope": dict}``。

    错误按步骤分组，前端可以在对应步骤上打红点，而不是只在最后弹一句
    "保存失败"。
    """
    errors: list[dict] = []
    title = payload.get("title") or ""
    if not title:
        errors.append({"step": "basic", "field": "title", "text": "请填写作业名称。"})
    elif len(title) > MAX_TITLE:
        errors.append({"step": "basic", "field": "title", "text": f"作业名称不能超过 {MAX_TITLE} 个字符。"})

    school = payload.get("school_name") or ""
    if not school:
        errors.append({"step": "basic", "field": "school_name", "text": "请填写学校名称，用于限定可见范围。"})

    if len(payload.get("instructions") or "") > MAX_INSTRUCTIONS:
        errors.append({"step": "content", "field": "instructions", "text": "学习要求过长。"})

    score = int(payload.get("self_check_pass_score") or 0)
    if not 0 <= score <= 100:
        errors.append({"step": "rules", "field": "self_check_pass_score", "text": "自查通过分数必须在 0–100 之间。"})

    opens_at = payload.get("opens_at")
    deadline_at = payload.get("deadline_at")
    if opens_at and deadline_at and deadline_at <= opens_at:
        errors.append({"step": "schedule", "field": "deadline_at", "text": "截止时间必须晚于开放时间。"})

    status = payload.get("status") or Assignment.Status.DRAFT
    if status not in {choice for choice, _ in Assignment.Status.choices}:
        errors.append({"step": "basic", "field": "status", "text": "作业状态不合法。"})

    scope = audience.resolve(
        school_name=school,
        group_ids=payload.get("group_ids"),
        student_ids=payload.get("student_ids"),
        exclude_ids=payload.get("exclude_ids"),
    )
    if status == Assignment.Status.PUBLISHED and scope["count"] == 0:
        errors.append({"step": "audience", "field": "group_ids", "text": "当前没有任何学生会收到作业，请先设置目标学生。"})

    return {"ok": not errors, "errors": errors, "scope": scope}


# ---------------------------------------------------------------------------
# 覆盖面预览
# ---------------------------------------------------------------------------

def coverage(payload: dict) -> dict:
    """只算"发给谁"，不落库。向导第 2 步每次勾选都调一次。"""
    scope = audience.resolve(
        school_name=payload.get("school_name"),
        group_ids=payload.get("group_ids"),
        student_ids=payload.get("student_ids"),
        exclude_ids=payload.get("exclude_ids"),
    )
    return {
        "mode": scope["mode"],
        "mode_label": scope["mode_label"],
        "count": scope["count"],
        "school": scope["school"],
        "groups": scope["groups"],
        "by_group_count": scope["by_group_count"],
        "school_pool_count": scope["school_pool_count"],
        "excluded": scope["excluded"],
        "names": scope["names"],
        "names_truncated": scope["names_truncated"],
        "scope_note": scope["scope_note"],
    }


# ---------------------------------------------------------------------------
# 选项数据（向导第 2 步的候选池）
# ---------------------------------------------------------------------------

def bootstrap(*, school_name: str = "") -> dict:
    """向导初始化：步骤定义 + 学校/分组/学生候选池。"""
    school = _text(school_name)
    students = list(audience.active_students())
    if school:
        students = [item for item in students if (item.school_name or "").strip() == school]
    groups = list(
        StudentGroup.objects.filter(is_active=True)
        .select_related("created_by")
        .order_by("school_name", "name")
    )
    if school:
        groups = [item for item in groups if (item.school_name or "").strip() == school]
    schools = sorted({(item.school_name or "").strip() for item in audience.active_students() if (item.school_name or "").strip()})

    return {
        "steps": WIZARD_STEPS,
        "options": {
            "schools": schools,
            "groups": [
                {
                    "id": item.pk,
                    "name": item.name,
                    "school": item.school_name,
                    "member_count": item.members.filter(
                        role=Profile.Role.STUDENT, user__is_active=True
                    ).exclude(excluded_q()).count(),
                }
                for item in groups
            ],
            "students": [
                {
                    "id": item.pk,
                    "school": item.school_name or "",
                    "name": item.student_name or item.user.get_username(),
                    "key": audience.student_key(item),
                }
                for item in students
            ],
        },
        "defaults": {
            "school_name": school,
            "status": Assignment.Status.DRAFT,
            "priority": Assignment.Priority.NORMAL,
            "self_check_pass_score": 70,
            "rubric_version": "v1",
            "task_version": 1,
            "answer_minutes": 20,
        },
    }


# ---------------------------------------------------------------------------
# 落库
# ---------------------------------------------------------------------------

def _apply_scope(assignment: Assignment, payload: dict) -> None:
    assignment.target_groups.set(
        StudentGroup.objects.filter(pk__in=[int(v) for v in payload.get("group_ids") or [] if str(v).isdigit()])
    )
    assignment.target_students.set(
        Profile.objects.filter(pk__in=[int(v) for v in payload.get("student_ids") or [] if str(v).isdigit()])
    )
    assignment.excluded_students.set(
        Profile.objects.filter(pk__in=[int(v) for v in payload.get("exclude_ids") or [] if str(v).isdigit()])
    )


def _iso(value) -> str:
    """按同一时刻（UTC）归一化后再比较。

    直接 ``isoformat()`` 比的是"表示形式"而不是"时刻"：同一瞬间
    ``+00:00`` 与 ``+08:00`` 两种写法会被判成不同，导致已发布作业
    什么都没改却误飙升版、冻结出规则完全一样的冗余快照。
    """
    if not value:
        return ""
    moment = value
    if django_timezone.is_naive(moment):
        moment = django_timezone.make_aware(moment, django_timezone.get_current_timezone())
    return moment.astimezone(timezone.utc).isoformat()


def _frozen_mismatch(assignment: Assignment, frozen_snapshot: dict | None) -> bool:
    """已发布作业的"现状"与当前 task_version 的冻结快照是否已经不一致。

    参照系必须是**冻结快照**而不是"本次保存前"：分组改名、直接改库等
    向导之外的变化，同样要让学生端拿到新版本——否则学生端快照里会留下
    过期分组名 / 过期规则。没有快照（从未冻结过）视为一致，视图随后会
    补建当前版本的初始快照。
    """
    if not frozen_snapshot:
        return False
    checks = (
        ("title", assignment.title),
        ("school_name", assignment.school_name),
        ("audience", assignment.audience),
        ("instructions", assignment.instructions),
        ("required_videos", list(assignment.required_videos or [])),
        ("min_learning_seconds", assignment.min_learning_seconds),
        ("self_check_pass_score", assignment.self_check_pass_score),
        ("fields_schema", assignment.fields_schema or {}),
        ("rubric", assignment.rubric or {}),
        ("source_markdown", assignment.source_markdown),
        ("source_filename", assignment.source_filename),
        ("source_sha256", assignment.source_sha256),
        # 快照里未设置的时间是 None（views._iso），这里统一成 None 再比
        ("opens_at", _iso(assignment.opens_at) or None),
        ("deadline_at", _iso(assignment.deadline_at) or None),
        ("status", assignment.status),
        ("priority", assignment.priority),
        ("rubric_version", assignment.rubric_version),
    )
    for field, current in checks:
        if frozen_snapshot.get(field) != current:
            return True
    frozen_groups = sorted(
        (int(item.get("id") or 0), str(item.get("name") or ""))
        for item in (frozen_snapshot.get("groups") or []) if isinstance(item, dict)
    )
    current_groups = sorted(
        (group.id, group.name) for group in assignment.target_groups.filter(is_active=True)
    )
    return frozen_groups != current_groups


def save_assignment(payload: dict, *, user, assignment: Assignment | None = None) -> Assignment:
    """创建或更新作业。调用方需先通过 :func:`validate`。

    ``payload`` 应为 :func:`normalize` 之后的**全量**字段（向导的正常入口），
    缺失的数值类字段会落成 0/空——这是 normalize 的默认值语义，不是
    "保留原值"。

    版本策略与旧表单流 teacher_assignment_update 保持一致：
    1. payload 显式传入更高版本号 → 采用；
    2. 发布中的作业与当前版本的冻结快照不一致 → 自动 +1（否则
       _ensure_assignment_snapshot 的 get_or_create 会命中旧快照行，
       学生端永远拿不到新规则；参照系是快照而非"本次保存前"，
       分组改名等外部变化同样能触发）；
    3. 其余情况保持原版本，避免无意义升版冲断历史链条。
    """
    is_new = assignment is None
    bump: dict | None = None
    if is_new:
        assignment = Assignment()
        # 只有新建时才认创建人；编辑不应篡改原始创建者
        assignment.created_by = user
        # 新建必须落标题：validate() 已保证非空，这里再 strip 一次防首尾空格
        assignment.title = str(payload.get("title") or "").strip()
        assignment.task_version = max(1, int(payload.get("task_version") or 1))
    else:
        bump = {
            "incoming": int(payload.get("task_version") or 0),
            "current": int(assignment.task_version or 0),
        }
        # 未显式传 title 时保留原标题，避免空标题覆盖
        if payload.get("title"):
            assignment.title = payload["title"]

    assignment.school_name = payload.get("school_name") or assignment.school_name
    assignment.audience = payload.get("audience") or ""
    assignment.priority = int(payload.get("priority") or assignment.priority or Assignment.Priority.NORMAL)
    assignment.status = payload.get("status") or assignment.status
    assignment.instructions = payload.get("instructions") or ""
    assignment.rubric_version = payload.get("rubric_version") or assignment.rubric_version
    assignment.self_check_pass_score = int(payload.get("self_check_pass_score") or 0)
    assignment.min_learning_seconds = int(payload.get("min_learning_seconds") or 0)
    assignment.required_videos = payload.get("required_videos") or []
    assignment.fields_schema = payload.get("fields_schema") or {}
    assignment.rubric = payload.get("rubric") or {}
    assignment.opens_at = payload.get("opens_at")
    assignment.deadline_at = payload.get("deadline_at")
    if payload.get("source_markdown"):
        assignment.source_markdown = payload["source_markdown"]
        assignment.source_filename = payload.get("source_filename") or assignment.source_filename or "inline.md"
        # 与旧表单流 _apply_markdown_upload 一致：换原文必须重算摘要，
        # 否则冻结快照里的 source_sha256 是旧值，学生端校验会失败
        assignment.source_sha256 = hashlib.sha256(assignment.source_markdown.encode("utf-8")).hexdigest()

    scope = audience.resolve(
        school_name=assignment.school_name,
        group_ids=payload.get("group_ids"),
        student_ids=payload.get("student_ids"),
        exclude_ids=payload.get("exclude_ids"),
    )
    assignment.publish_scope = audience.scope_snapshot(scope)
    # 字段保存 / M2M 落库 / 可能的二次升版必须在同一事务里，
    # 否则中途失败会留下"改了内容但版本没升"的半成品
    with transaction.atomic():
        assignment.save()
        _apply_scope(assignment, payload)

        if bump is not None:
            if bump["incoming"] > bump["current"]:
                new_version = bump["incoming"]
            elif assignment.status == Assignment.Status.PUBLISHED:
                frozen = (
                    AssignmentVersion.objects
                    .filter(assignment=assignment, task_version=bump["current"])
                    .order_by("-id")
                    .first()
                )
                mismatch = _frozen_mismatch(assignment, frozen.snapshot if frozen else None)
                new_version = bump["current"] + 1 if mismatch else bump["current"]
            else:
                new_version = bump["current"]
            if new_version != int(assignment.task_version or 0):
                assignment.task_version = new_version
                assignment.save(update_fields=["task_version", "updated_at"])
    return assignment
