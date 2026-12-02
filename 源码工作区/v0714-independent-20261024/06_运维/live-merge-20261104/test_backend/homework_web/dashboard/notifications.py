# -*- coding: utf-8 -*-
"""通知中心（v0.7.0 · P1）。

原实现只有"给未完成学生发提醒"一条路，收件人硬编码、无法按分组选人、
发出去之后也没有送达/已读的跟踪视图。

这里把"发给谁"与"怎么发"拆开：

- **收件人**由 :mod:`dashboard.audience` 统一计算，与发布作业向导、
  数据看板同一个口径，不会再出现"名单里混进别的学校"。
- **发送范围**支持单个学生 / 勾选学生 / 按分组 / 全校 / 全体 / 未完成学生。
- **去重**沿用原来的"日期 + 作业 + 学校 + 姓名 + 内容指纹"键，
  同一天同一作业同一句话不会重复刷屏。
- **送达与已读**：学生客户端拉取即标记 ``delivered_at``，点开即
  ``read_at``；教师端按 待送达 / 已送达 / 已读 三态统计。
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import timedelta

from django.db import transaction
from django.utils import timezone as django_timezone

from accounts.models import Profile
from . import audience
from .models import Assignment, StudentNotification, StudentGroup

AUDIENCE_SINGLE = "single"
AUDIENCE_SELECTED = "selected"
AUDIENCE_GROUP = "group"
AUDIENCE_SCHOOL = "school"
AUDIENCE_ALL = "all"
AUDIENCE_MISSING = "missing"

AUDIENCE_CHOICES = [
    (AUDIENCE_SINGLE, "单个学生"),
    (AUDIENCE_SELECTED, "勾选学生"),
    (AUDIENCE_GROUP, "按分组"),
    (AUDIENCE_SCHOOL, "全校"),
    (AUDIENCE_ALL, "全体在读学生"),
    (AUDIENCE_MISSING, "未完成学生"),
]
AUDIENCE_LABELS = dict(AUDIENCE_CHOICES)

MAX_MESSAGE = 500
MAX_BATCH = 2000


def _split_key(value: str) -> tuple[str, str]:
    school, _, name = str(value or "").partition("|||")
    return school.strip(), name.strip()


def _assignment_or_none(assignment_key: str) -> Assignment | None:
    key = str(assignment_key or "").strip()
    if not key:
        return None
    assignment = Assignment.objects.filter(assignment_id=key).first()
    if assignment is None and key.isdigit():
        assignment = Assignment.objects.filter(pk=int(key)).first()
    return assignment


def completed_identities(assignment_key: str) -> set:
    """该作业已有提交记录的（学校, 姓名）集合。

    未完成提醒要发的人 = 目标范围 - 已完成。已完成口径与教师提交列表一致：
    每个学生取最新一次记录，同一次作业重复提交不重复计数。
    """
    from django.conf import settings
    from .review_repository import ReviewDataError, list_latest_records

    key = str(assignment_key or "").strip()
    if not key:
        return set()
    try:
        records = list_latest_records(settings.REVIEW_DATABASE_PATH)
    except ReviewDataError:
        return set()
    return {
        (record.school_name.strip(), record.student_name.strip())
        for record in records
        if record.assignment_key == key
    }


def resolve_recipients(
    *,
    assignment_key: str,
    audience_type: str = AUDIENCE_MISSING,
    selected_keys=(),
    group_ids=(),
) -> dict:
    """算出通知收件人，并说明口径。"""
    key = str(assignment_key or "").strip()
    assignment = _assignment_or_none(key)
    if assignment is None:
        return {
            "ok": False,
            "error": "请选择有效作业后再发送通知。",
            "recipients": [],
            "count": 0,
            "audience_label": "",
            "scope_note": "作业未匹配到发布记录。",
        }

    scope = audience.resolve_for_assignment(assignment)
    selected_keys = [str(item) for item in (selected_keys or [])]
    group_ids = [str(item) for item in (group_ids or [])]

    if audience_type == AUDIENCE_SINGLE:
        if not selected_keys:
            return {"ok": False, "error": "请选择一名学生。", "recipients": [], "count": 0}
        wanted = {_split_key(item) for item in selected_keys[:1]}
        recipients = [item for item in scope["students"] if audience.identity(item) in wanted]
        label = "单个学生"
    elif audience_type == AUDIENCE_SELECTED:
        wanted = {_split_key(item) for item in selected_keys}
        recipients = [item for item in scope["students"] if audience.identity(item) in wanted]
        label = "勾选学生"
    elif audience_type == AUDIENCE_GROUP:
        wanted = {str(item) for item in group_ids}
        # A whole-school assignment has no ``scope["groups"]`` entries, but a
        # teacher must still be able to send a follow-up to one group in that
        # school.  Resolve the selected groups from the canonical group table,
        # then intersect their members with the assignment audience below.
        picked_groups = list(
            StudentGroup.objects.filter(
                pk__in=[int(item) for item in wanted if item.isdigit()],
                is_active=True,
                school_name=assignment.school_name,
            ).prefetch_related("members")
        )
        picked = [
            {
                "id": group.pk,
                "name": group.name,
                "group": group,
            }
            for group in picked_groups
        ]
        if not picked:
            return {"ok": False, "error": "请至少选择一个分组。", "recipients": [], "count": 0}
        allowed = set()
        # 记下每个分组各命中多少人：选中的分组里可能有空组，或者成员不在
        # 本作业的发布范围内。文案如果照抄"选中的分组"，会出现"按分组：A、B，
        # 共 0 人"这种自相矛盾的提示。
        detail: list[tuple[str, int]] = []
        for item in picked:
            group = item["group"]
            members = set()
            if group is not None:
                for member in group.members.filter(role=Profile.Role.STUDENT, user__is_active=True):
                    members.add(audience.identity(member))
            allowed |= members
            detail.append((str(item["name"]), len(members)))
        recipients = [item for item in scope["students"] if audience.identity(item) in allowed]
        hit = [(name, count) for name, count in detail if count]
        label = "按分组：" + "、".join(f"{name}（{count} 人）" for name, count in (hit or detail))
    elif audience_type == AUDIENCE_SCHOOL:
        school = (assignment.school_name or "").strip()
        recipients = [item for item in scope["students"] if (item.school_name or "").strip() == school]
        label = f"全校（{school or '未填学校'}）"
    elif audience_type == AUDIENCE_ALL:
        recipients = list(scope["students"])
        label = "全体目标学生"
    else:
        done = completed_identities(assignment.assignment_id)
        recipients = [item for item in scope["students"] if audience.identity(item) not in done]
        label = "未完成学生"

    if not recipients and audience_type == AUDIENCE_MISSING:
        note = "该作业的目标学生都已提交，没有需要提醒的人。"
    else:
        note = f"{label}，共 {len(recipients)} 人；口径：{scope['scope_note']}"

    return {
        "ok": bool(recipients),
        "error": "" if recipients else "当前没有符合条件的收件人。",
        "recipients": [
            {"school": (item.school_name or "").strip(), "name": (item.student_name or "").strip()}
            for item in recipients
        ],
        "count": len(recipients),
        "audience": audience_type,
        "audience_label": label,
        "scope_note": note,
    }


def send(
    *,
    assignment_key: str,
    message: str,
    audience_type: str = AUDIENCE_MISSING,
    selected_keys=(),
    group_ids=(),
    user=None,
    day=None,
) -> dict:
    """真正写入通知。返回发送结果，不抛异常。"""
    text = str(message or "").strip()
    if not text:
        return {"ok": False, "error": "通知内容不能为空。", "created": 0, "skipped": 0}
    if len(text) > MAX_MESSAGE:
        return {"ok": False, "error": f"通知内容不能超过 {MAX_MESSAGE} 字。", "created": 0, "skipped": 0}

    resolved = resolve_recipients(
        assignment_key=assignment_key,
        audience_type=audience_type,
        selected_keys=selected_keys,
        group_ids=group_ids,
    )
    if not resolved["ok"]:
        return {"ok": False, "error": resolved["error"], "created": 0, "skipped": 0}
    if len(resolved["recipients"]) > MAX_BATCH:
        return {"ok": False, "error": f"单次最多发送 {MAX_BATCH} 人，请分批或用分组。", "created": 0, "skipped": 0}

    assignment = _assignment_or_none(assignment_key)
    fingerprint = hashlib.sha256(text.encode("utf-8")).hexdigest()
    today = (day or django_timezone.localdate()).isoformat()
    picked_groups = [str(item) for item in (group_ids or [])]

    created = 0
    with transaction.atomic():
        for item in resolved["recipients"]:
            raw_key = f"{today}|{assignment.assignment_id}|{item['school']}|{item['name']}|{fingerprint}"
            dedupe_key = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
            _, was_created = StudentNotification.objects.get_or_create(
                dedupe_key=dedupe_key,
                defaults={
                    "notification_id": "N-" + uuid.uuid4().hex[:20],
                    "target_school_name": item["school"],
                    "target_student_name": item["name"],
                    "assignment_key": assignment.assignment_id,
                    "assignment_name": assignment.title,
                    "message": text,
                    "created_by": user,
                    "audience": audience_type or AUDIENCE_SINGLE,
                    "group_ids": picked_groups,
                },
            )
            created += int(was_created)

    return {
        "ok": True,
        "error": "",
        "created": created,
        "skipped": resolved["count"] - created,
        "total": resolved["count"],
        "audience_label": resolved["audience_label"],
        "scope_note": resolved["scope_note"],
    }


def center(
    *,
    assignment_key: str = "",
    audience_type: str = "",
    state: str = "",
    keyword: str = "",
    limit: int = 200,
) -> dict:
    """通知中心列表：发送记录 + 送达/已读三态统计。"""
    queryset = StudentNotification.objects.select_related("created_by")
    if assignment_key:
        queryset = queryset.filter(assignment_key=assignment_key)
    if audience_type:
        queryset = queryset.filter(audience=audience_type)
    if state == "pending":
        queryset = queryset.filter(delivered_at__isnull=True)
    elif state == "delivered":
        queryset = queryset.filter(delivered_at__isnull=False, read_at__isnull=True)
    elif state == "read":
        queryset = queryset.filter(read_at__isnull=False)
    if keyword:
        queryset = queryset.filter(target_student_name__icontains=keyword)

    items = list(queryset.order_by("-created_at", "-id")[: max(1, min(int(limit or 200), 500))])
    assignments = list(Assignment.objects.all().order_by("-updated_at")[:200])

    total = StudentNotification.objects.count()
    return {
        "items": [
            {
                "notification_id": item.notification_id,
                "assignment_key": item.assignment_key,
                "assignment_name": item.assignment_name,
                "school": item.target_school_name,
                "name": item.target_student_name,
                "message": item.message,
                "audience": item.audience,
                "audience_label": item.get_audience_display(),
                "delivered_at": item.delivered_at,
                "read_at": item.read_at,
                "state": item.delivery_state,
                "created_at": item.created_at,
                "created_by": item.created_by.get_username() if item.created_by else "",
            }
            for item in items
        ],
        "stats": {
            "total": total,
            "delivered": StudentNotification.objects.filter(delivered_at__isnull=False).count(),
            "read": StudentNotification.objects.filter(read_at__isnull=False).count(),
            "pending": StudentNotification.objects.filter(delivered_at__isnull=True).count(),
        },
        "options": {
            "assignments": [
                {"key": item.assignment_id, "title": item.title, "school": item.school_name}
                for item in assignments if item.assignment_id
            ],
            "audiences": [
                {"value": value, "label": label}
                for value, label in AUDIENCE_CHOICES
            ],
        },
        "filters": {
            "assignment_key": assignment_key,
            "audience_type": audience_type,
            "state": state,
            "keyword": keyword,
        },
    }


def assignment_summary(assignment_key: str) -> dict:
    """某个作业的通知覆盖情况，用于教师端作业列表页。"""
    key = str(assignment_key or "").strip()
    if not key:
        return {"total": 0, "delivered": 0, "read": 0, "pending": 0, "coverage": 0.0}
    queryset = StudentNotification.objects.filter(assignment_key=key)
    total = queryset.count()
    delivered = queryset.filter(delivered_at__isnull=False).count()
    read = queryset.filter(read_at__isnull=False).count()
    return {
        "total": total,
        "delivered": delivered,
        "read": read,
        "pending": total - delivered,
        "coverage": round(100.0 * delivered / total, 1) if total else 0.0,
    }


def recent_days(days: int = 7) -> dict:
    """最近 N 天每天发了多少条，用于通知中心的趋势条。

    必须用服务器本地时区分组：``created_at`` 是 UTC，直接用 ``.date()``
    会把北京时间 00:00–08:00 的记录算到前一天，趋势条整体偏移一天。
    """
    span = max(1, int(days or 7))
    today = django_timezone.localdate()
    rows = {(today - timedelta(days=offset)).isoformat(): 0 for offset in range(span - 1, -1, -1)}
    for item in StudentNotification.objects.filter(created_at__date__gte=today - timedelta(days=span - 1)).values_list("created_at", flat=True):
        key = django_timezone.localtime(item).date().isoformat()
        if key in rows:
            rows[key] += 1
    return {"days": [{"date": key, "count": value} for key, value in sorted(rows.items())]}


def notify_plan_published(*, batch: dict, recipients: list[dict], user=None) -> dict:
    """方案发布后，给每个学生记一条通知（教师端通知中心可见，便于追踪）。

    学生端的「今日计划」不依赖这张表——它直接读已发布方案。
    这里的作用是让教师知道「这次发布通知到了谁、发了几条」，
    并且用 dedupe_key 保证同一方案重复发布不会重复叠加。
    """
    batch_id = str((batch or {}).get("batch_id") or "").strip()
    if not batch_id:
        return {"ok": False, "error": "方案编号缺失。", "created": 0, "skipped": 0}
    title = str(batch.get("title") or "学习计划")[:160]
    item_count = int(batch.get("item_count") or 0)
    message = f"老师发布了「{title}」：共 {item_count} 个学习时段，打开「今日计划」查看。"
    if len(message) > MAX_MESSAGE:
        message = message[:MAX_MESSAGE]

    created = 0
    with transaction.atomic():
        for item in recipients:
            school = str(item.get("school_name") or "").strip()
            name = str(item.get("student_name") or "").strip()
            if not school or not name:
                continue
            # 同一方案 + 同一学生 = 同一条通知，重发不会刷屏。
            dedupe_key = hashlib.sha256(f"plan|{batch_id}|{school}|{name}".encode("utf-8")).hexdigest()
            _, was_created = StudentNotification.objects.get_or_create(
                dedupe_key=dedupe_key,
                defaults={
                    "notification_id": "N-" + uuid.uuid4().hex[:20],
                    "target_school_name": school,
                    "target_student_name": name,
                    "assignment_key": batch_id,
                    "assignment_name": title,
                    "message": message,
                    "created_by": user,
                    "audience": StudentNotification.Audience.SELECTED,
                    "group_ids": [],
                },
            )
            created += int(was_created)
    return {
        "ok": True, "error": "", "created": created,
        "skipped": len(recipients) - created, "total": len(recipients),
    }
