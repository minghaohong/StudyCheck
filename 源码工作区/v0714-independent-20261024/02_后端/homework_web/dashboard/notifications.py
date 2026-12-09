# -*- coding: utf-8 -*-
"""通知中心（v0.7.0 · P1）。

原实现只有"给未完成学生发提醒"一条路，收件人硬编码、无法按分组选人、
发出去之后也没有送达/已读的跟踪视图。

这里把"发给谁"与"怎么发"拆开：

- **收件人**由 :mod:`dashboard.audience` 统一计算，与发布作业向导、
  数据看板同一个口径，不会再出现"名单里混进别的学校"。
- **关联作业**除教师向导创建的 ``Assignment`` 行外，还支持今日看板的
  正式课程（键形如 ``board:<看板键>``）：正式课程从不进
  ``dashboard_assignment`` 表（生产 15 行里 14 行是测试标题），只走
  看板才能选到。测试标题的 ``Assignment`` 行与测试看板不进下拉。
- **送达与已读**：学生客户端拉取即标记 ``delivered_at``，点开即
  ``read_at``；教师端按 待送达 / 已送达 / 已读 三态统计。标记函数见
  :func:`mark_delivered` / :func:`mark_read`（学生拉取入口与已读端点调用）。
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import timedelta
from types import SimpleNamespace

from django.db import transaction
from django.utils import timezone as django_timezone

from accounts.models import Profile
from . import audience
from .models import Assignment, StudentNotification, StudentGroup

# 今日看板正式课程的关联键前缀（与 Assignment.assignment_id 区分）。
BOARD_KEY_PREFIX = "board:"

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


def _board_or_none(board_key: str):
    """按 ``board:<看板键>`` 取今日看板对象；不是看板键或找不着返回 None。

    看板来自 :func:`dashboard.today_board.collect_boards`（与今日看板页
    同一份计算），只认正式、未归档的板。collect_boards 读评审库 + 名单表，
    失败时返回空列表，这里同样返回 None、不抛异常。
    """
    from . import today_board

    key = str(board_key or "").strip()
    if not key.startswith(BOARD_KEY_PREFIX):
        return None
    want = key[len(BOARD_KEY_PREFIX):]
    if not want:
        return None
    try:
        boards, _, _ = today_board.collect_boards()
    except Exception:
        return None
    for board in boards:
        if board.key == want and board.is_formal and not board.archived:
            return board
    return None


def _board_scope_students(board):
    """看板的目标学生（与 today_board 的应交口径一致）。

    有名单时取名单（roster）；没名单时取看板全部学生（cohort：已提交者 +
    云端档案里领了这份作业的人）。返回 Profile 形态的 SimpleNamespace，
    供 audience.identity / student_key 直接用。
    """
    roster = list(board.roster)
    pool = roster if roster else list(board.students.values())
    return [
        SimpleNamespace(school_name=(item.school or "").strip(),
                        student_name=(item.name or "").strip())
        for item in pool
        if (item.name or "").strip()
    ]


def _board_completed_identities(board) -> set:
    """看板上已提交的（学校, 姓名）集合：state 为已交/迟交即算已交。"""
    return {
        ((item.school or "").strip(), (item.name or "").strip())
        for item in board.students.values()
        if item.submitted_at
    }


def _resolve_target(assignment_key: str):
    """关联目标解析：返回 (assignment, board)，两者至多其一非 None。

    - ``Assignment`` 行：assignment 非 None；
    - ``board:<看板键>``：board 非 None；
    - 其他：两者皆 None。
    """
    key = str(assignment_key or "").strip()
    if not key:
        return None, None
    if key.startswith(BOARD_KEY_PREFIX):
        return None, _board_or_none(key)
    return _assignment_or_none(key), None


def formal_board_options() -> list:
    """下拉框里的正式课程（今日看板来源）。

    只列正式、未归档的板；测试板不进。每一项带 kind_label 供模板展示。
    看板计算失败时返回 []（下拉退回只有 Assignment 行，不炸页面）。
    """
    from . import today_board

    try:
        boards, _, _ = today_board.collect_boards()
    except Exception:
        return []
    options = []
    for board in boards:
        if not board.is_formal or board.archived:
            continue
        schools = "、".join(board.schools())
        options.append({
            "key": BOARD_KEY_PREFIX + board.key,
            "title": board.title + (f"（{board.day_label}）" if board.day_label else ""),
            "school": schools,
            "kind": "formal",
            "kind_label": "正式作业",
            "due_total": board.total,
            "due_missing": board.missing,
        })
    return options


def _is_formal_assignment_title(title: str) -> bool:
    """Assignment 行标题是否正式课程：复用今日看板的分类规则。"""
    from .today_board import _default_kind
    from .models import BoardSetting

    return _default_kind(title) == BoardSetting.Kind.FORMAL


def formal_assignment_options() -> list:
    """下拉框里的正式课程（Assignment 行来源）。

    只列标题按看板规则判为正式的行；“111”“测试b”这类测试行不进下拉。
    """
    options = []
    for item in Assignment.objects.all().order_by("-updated_at")[:200]:
        if not item.assignment_id:
            continue
        if not _is_formal_assignment_title(item.title or ""):
            continue
        options.append({
            "key": item.assignment_id,
            "title": item.title,
            "school": item.school_name,
            "kind": "formal",
            "kind_label": "正式作业",
        })
    return options


def completed_identities(assignment_key: str) -> set:
    """该作业已有提交记录的（学校, 姓名）集合。

    未完成提醒要发的人 = 目标范围 - 已完成。已完成口径与教师提交列表一致：
    每个学生取最新一次记录，同一次作业重复提交不重复计数。
    看板键（``board:`` 开头）：直接读看板上已交状态，不按评审库的
    assignment_key 匹配（看板键与评审库的指纹键不是同一个键）。
    """
    from django.conf import settings
    from .review_repository import ReviewDataError, list_latest_records

    key = str(assignment_key or "").strip()
    if not key:
        return set()
    if key.startswith(BOARD_KEY_PREFIX):
        board = _board_or_none(key)
        if board is None:
            return set()
        return _board_completed_identities(board)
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
    assignment, board = _resolve_target(key)
    if assignment is None and board is None:
        return {
            "ok": False,
            "error": "请选择有效作业后再发送通知。",
            "recipients": [],
            "count": 0,
            "audience_label": "",
            "scope_note": "作业未匹配到发布记录。",
        }

    if board is not None:
        scope = {
            "students": _board_scope_students(board),
            "scope_note": (
                f"今日看板「{board.title}」"
                f"（{board.day_label or board.day_key}），应交 {board.total} 人"
            ),
        }
    else:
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
        # 看板目标没有单一 school_name，不按学校过滤分组，只按成员取交集。
        group_qs = StudentGroup.objects.filter(
            pk__in=[int(item) for item in wanted if item.isdigit()],
            is_active=True,
        )
        if assignment is not None:
            group_qs = group_qs.filter(school_name=assignment.school_name)
        picked_groups = list(group_qs.prefetch_related("members"))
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
        if board is not None:
            # 看板本身就是一门课的 cohort，全校即看板全部学校。
            recipients = list(scope["students"])
            label = "全校（看板全部学校）"
        else:
            school = (assignment.school_name or "").strip()
            recipients = [item for item in scope["students"] if (item.school_name or "").strip() == school]
            label = f"全校（{school or '未填学校'}）"
    elif audience_type == AUDIENCE_ALL:
        recipients = list(scope["students"])
        label = "全体目标学生"
    else:
        if board is not None:
            done = _board_completed_identities(board)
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

    assignment, board = _resolve_target(assignment_key)
    if assignment is None and board is None:
        return {"ok": False, "error": "请选择有效作业后再发送通知。",
                "created": 0, "skipped": 0}
    stored_key = (BOARD_KEY_PREFIX + board.key) if board is not None else assignment.assignment_id
    stored_name = board.title if board is not None else assignment.title
    fingerprint = hashlib.sha256(text.encode("utf-8")).hexdigest()
    today = (day or django_timezone.localdate()).isoformat()
    picked_groups = [str(item) for item in (group_ids or [])]

    created = 0
    with transaction.atomic():
        for item in resolved["recipients"]:
            raw_key = f"{today}|{stored_key}|{item['school']}|{item['name']}|{fingerprint}"
            dedupe_key = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
            _, was_created = StudentNotification.objects.get_or_create(
                dedupe_key=dedupe_key,
                defaults={
                    "notification_id": "N-" + uuid.uuid4().hex[:20],
                    "target_school_name": item["school"],
                    "target_student_name": item["name"],
                    "assignment_key": stored_key,
                    "assignment_name": stored_name,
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
    # 下拉只列正式课程：今日看板的正式板在前，Assignment 行只留标题判正式的。
    # 测试标题（"111"/"测试b"等）与测试板不进下拉；已发给测试作业的旧记录
    # 仍在列表里（"全部作业"可见），只是不能再选测试作业新发。
    options = formal_board_options() + formal_assignment_options()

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
            "assignments": options,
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


def mark_delivered(school: str, name: str) -> int:
    """学生端拉取时，把该学生待送达的通知标为已送达。

    只写该学生自己的行、只写 ``delivered_at`` 为空的行（已送达的不重写，
    不改 ``read_at``）。返回本次标为已送达的条数。
    调用方：学生拉取提醒入口（``reminder_views.student_reminders``）。
    """
    school = (school or "").strip()
    name = (name or "").strip()
    if not school or not name:
        return 0
    now = django_timezone.now()
    return StudentNotification.objects.filter(
        target_school_name=school,
        target_student_name=name,
        delivered_at__isnull=True,
    ).update(delivered_at=now)


def mark_read(notification_id: str, school: str, name: str) -> bool:
    """学生点开一条通知时标为已读。

    只认编号 + 本人（学校 + 姓名）都对得上的行；已读过的不重写时间。
    找不到或不属于该学生返回 False，不抛异常。
    """
    notification_id = str(notification_id or "").strip()
    school = (school or "").strip()
    name = (name or "").strip()
    if not notification_id or not school or not name:
        return False
    item = StudentNotification.objects.filter(
        notification_id=notification_id,
        target_school_name=school,
        target_student_name=name,
    ).first()
    if item is None:
        return False
    if item.read_at is None:
        item.read_at = django_timezone.now()
        if item.delivered_at is None:
            item.delivered_at = item.read_at
        item.save(update_fields=("read_at", "delivered_at"))
    return True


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
