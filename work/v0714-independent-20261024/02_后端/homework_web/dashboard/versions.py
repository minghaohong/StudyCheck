# -*- coding: utf-8 -*-
"""作业版本历史（v0.7.0 · P1）。

``AssignmentVersion`` 早就冻结了每个 ``task_version`` 的完整规则快照，
但教师端看不到"这次改了啥、当时有多少人受影响、怎么退回去"。

本模块补上四件事：

1. **diff**   —— 两个快照之间逐字段对比，人话描述（"截止时间：10-20 → 10-25"）
2. **提交人数** —— 每个版本生效期间新产生的提交人数，判断改动影响面
3. **恢复**   —— 把旧版本重新发布为**新版本**（不改写历史，旧提交仍指向旧快照）
4. **摘要落库** —— ``change_summary`` 字段，历史页不必每次现场算

关于"提交人数"的口径必须说清楚：``review_results`` 表没有 ``task_version``
列，无法逐条精确归属。这里按**记录创建时间落在哪个版本的生效区间**来归属，
并在返回里带上 ``basis`` 说明。教师端会原样展示这句话，避免误读。
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from django.conf import settings
from django.db import transaction
from django.utils import timezone as django_timezone

from .models import Assignment, AssignmentVersion
from .review_repository import ReviewDataError, list_latest_records

# 快照字段的中文名与展示顺序。未列出的字段不进 diff，避免噪声。
SNAPSHOT_FIELDS = [
    ("title", "作业名称"),
    ("school_name", "学校"),
    ("audience", "适用对象"),
    ("instructions", "学习要求"),
    ("required_videos", "必看视频"),
    ("min_learning_seconds", "最低学习时长(秒)"),
    ("self_check_pass_score", "自查通过分数"),
    ("fields_schema", "作业字段定义"),
    ("rubric", "评分量表"),
    ("source_markdown", "Markdown 原文"),
    ("source_filename", "Markdown 文件名"),
    ("opens_at", "开放时间"),
    ("deadline_at", "截止时间"),
    ("status", "状态"),
    ("priority", "优先级"),
    ("rubric_version", "量表版本"),
]


# ==== v0.7.2 版本恢复修正 begin ====
# 与 ``Assignment.self_check_pass_score`` 的模型默认值保持一致：
# 快照里该键存在但值为空时，只能退回字段默认值（PositiveSmallIntegerField 没有 NULL）。
_DEFAULT_SELF_CHECK_PASS_SCORE = 70

# ``views._rule_snapshot()`` 产出的键集合（快照的"全套"）。
# 这里手写一份是为了让 versions 不必反向 import views（views 已经 import 了本模块），
# 一致性由 ``tests_p2_versions.SnapshotKeyGuardTests`` 的集合相等断言守住：
# views 改了快照字段集合，那条测试会立刻红。
RULE_SNAPSHOT_KEYS = (
    "assignment_id",
    "title",
    "school_name",
    "audience",
    "groups",
    "task_version",
    "rubric_version",
    "instructions",
    "required_videos",
    "min_learning_seconds",
    "self_check_pass_score",
    "fields_schema",
    "rubric",
    "source_markdown",
    "source_filename",
    "source_sha256",
    "opens_at",
    "deadline_at",
    "status",
    "priority",
    "priority_label",
)

# 恢复时**不回滚**的字段：它们描述作业本身（名称、学校、适用对象）和生命周期
# （状态、优先级），恢复规则不该顺手把作业改名或重新发布。但新快照里必须写成
# 线上真实值，否则会出现「快照写 A、作业是 B」的错位。
_LIVE_ONLY_FIELDS = ("title", "school_name", "audience", "status", "priority")

# restore() 真正会回滚的字段，顺序即回滚顺序。
# 注意：``source_markdown`` 必须排在 ``source_sha256`` 之前 —— 后者的转换函数读取
# 本次已回滚的正文，顺序颠倒会让摘要算到旧正文上，破坏"正文/文件名/摘要三件套"
# 的原子性。测试里有一条专门针对该顺序的断言（快照内正文与摘要不一致时，
# 恢复后摘要必须等于新正文的摘要），改顺序会立刻红。
RESTORABLE_RULE_FIELDS = (
    "instructions",
    "required_videos",
    "min_learning_seconds",
    "self_check_pass_score",
    "fields_schema",
    "rubric",
    "rubric_version",
    "opens_at",
    "deadline_at",
    "source_markdown",
    "source_filename",
    "source_sha256",
)


def _non_negative_int(value, default: int = 0) -> int:
    """把快照里的数值字段转成非负整数；空值/脏值退回 ``default``。"""
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def _sha256_of(text: str) -> str:
    """正文摘要的唯一实现：空正文对应空摘要（不是空字符串的 sha256）。"""
    text = str(text or "")
    return hashlib.sha256(text.encode("utf-8")).hexdigest() if text else ""


def _canonical_time(value):
    """把任意时间表示归一成 UTC ISO 串，便于跨形态比较（空值 → None）。

    历史快照里的时间有三种形态（``+08:00`` / ``Z`` / 完全无时区），裸比字符串
    会把"同一时刻"判成不同，导致归一比较永远不相等、刷新永不收敛。
    """
    moment = _parse_dt(value)
    return moment.astimezone(timezone.utc).isoformat() if moment is not None else None


# 逐字段的取值/兜底语义。做成显式映射而不是 ``setattr(assignment, key, value)``
# 循环，是因为每个字段的"空值该变成什么"都不一样，循环只会把它们抹平。
_COERCE = {
    "instructions": lambda value, assignment: str(value or ""),
    "required_videos": lambda value, assignment: list(value or []),
    "min_learning_seconds": lambda value, assignment: _non_negative_int(value, 0),
    "self_check_pass_score": lambda value, assignment: _non_negative_int(
        value, _DEFAULT_SELF_CHECK_PASS_SCORE
    ),
    "fields_schema": lambda value, assignment: dict(value or {}),
    "rubric": lambda value, assignment: dict(value or {}),
    "rubric_version": lambda value, assignment: str(value or ""),
    "opens_at": lambda value, assignment: _parse_dt(value),
    "deadline_at": lambda value, assignment: _parse_dt(value),
    "source_markdown": lambda value, assignment: str(value or ""),
    "source_filename": lambda value, assignment: str(value or ""),
    # 摘要跟随本次已回滚的正文：快照里没给摘要时按正文现算
    "source_sha256": lambda value, assignment: (
        str(value or "").strip() or _sha256_of(assignment.source_markdown)
    ),
}


def normalize_snapshot(snapshot: dict) -> dict:
    """把快照归一成"可比较"的形态，供「快照是否已过期」判断使用。

    归一规则：

    1. 键集合裁到 :data:`RULE_SNAPSHOT_KEYS`（丢弃 ``snapshot_of`` 之类历史元键），
       并丢弃 ``task_version`` —— 版本号键在恢复后的行里必然与旧快照不同，
       比进去早退就永远失效；
    2. 时间字段归一成 UTC ISO 串，避免 ``+08:00`` / ``Z`` / 无时区三种形态
       把"同一时刻"判成不同；
    3. ``source_markdown`` 在、``source_sha256`` 缺键时按同一份正文补算，
       否则「有正文、无摘要键」的老快照会被永远判成规则变更。

    **不做键补齐**：缺失的键就是"快照没记这件事"，必须判为与现值不同，
    否则残缺的历史快照永远不会被刷新。同理也不把身份字段替换成现值 ——
    那会把"状态 draft→published"这类真实差异抹平，让刷新永远不发生。
    """
    snapshot = dict(snapshot or {})
    normalized = {
        key: snapshot[key]
        for key in RULE_SNAPSHOT_KEYS
        if key != "task_version" and key in snapshot
    }

    for key in ("opens_at", "deadline_at"):
        if key in normalized:
            normalized[key] = _canonical_time(normalized[key])

    if "source_sha256" not in normalized and "source_markdown" in normalized:
        normalized["source_sha256"] = _sha256_of(normalized["source_markdown"])

    return normalized
# ==== v0.7.2 版本恢复修正 end ====


def _fmt(value) -> str:
    if value is None or value == "" or value == [] or value == {}:
        return "（空）"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (list, tuple)):
        return "、".join(str(item) for item in value) if value else "（空）"
    if isinstance(value, dict):
        return f"{len(value)} 项配置"
    return str(value)


def diff_snapshots(before: dict, after: dict) -> list[dict]:
    """逐字段对比两个快照。相同/无关字段不返回。"""
    before = before or {}
    after = after or {}
    changes: list[dict] = []
    for field, label in SNAPSHOT_FIELDS:
        old = before.get(field)
        new = after.get(field)
        if old == new:
            continue
        changes.append({
            "field": field,
            "label": label,
            "before": _fmt(old),
            "after": _fmt(new),
        })
    return changes


def _records_by_assignment(assignment_key: str):
    try:
        records = list_latest_records(settings.REVIEW_DATABASE_PATH)
    except ReviewDataError:
        return [], "评审数据暂时不可用，提交人数按 0 计。"
    key = str(assignment_key or "").strip()
    return [item for item in records if item.assignment_key == key], ""


def _parse_ts(value):
    """把任意时间表示归一成 **aware UTC**；解析不了返回 None。

    这里必须归一，不能直接返回 ``fromisoformat`` 的结果：
    ``checked_at`` 来自评审库，历史数据里有三种形态（带 ``+08:00``、带 ``Z``、
    完全没有时区），而 ``AssignmentVersion.created_at`` 在 ``USE_TZ=True`` 下是
    aware 的。只要有一条 naive 记录，``ts >= start`` 就会抛
    ``TypeError: can't compare offset-naive and offset-aware datetimes``，
    整个版本历史页直接 500。naive 时间按站点时区解释（数据是本地写入的）。
    """
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if django_timezone.is_naive(parsed):
        parsed = django_timezone.make_aware(parsed, django_timezone.get_current_timezone())
    return parsed.astimezone(timezone.utc)


def build_history(assignment) -> dict:
    """某个作业的完整版本历史（含 diff 与提交人数）。"""
    versions = list(assignment.versions.all().order_by("task_version", "id"))
    records, basis_note = _records_by_assignment(assignment.assignment_id)
    # ReviewRecord 没有 created_at，只有 checked_at（AI 评审完成时间）。
    # 用它近似"这条记录产生的时间"，并在界面上说明口径。
    timestamps = [_parse_ts(item.checked_at) for item in records]
    timestamps = [item for item in timestamps if item is not None]

    rows: list[dict] = []
    for index, version in enumerate(versions):
        start = _parse_ts(version.created_at)
        end = _parse_ts(versions[index + 1].created_at) if index + 1 < len(versions) else None
        if start is None:
            affected = 0
        elif end is None:
            affected = sum(1 for ts in timestamps if ts >= start)
        else:
            affected = sum(1 for ts in timestamps if start <= ts < end)

        previous = versions[index - 1] if index > 0 else None
        if previous is None:
            changes = [{
                "field": field,
                "label": label,
                "before": "（无）",
                "after": _fmt((version.snapshot or {}).get(field)),
            } for field, label in SNAPSHOT_FIELDS if (version.snapshot or {}).get(field) not in (None, "", [], {})]
        else:
            changes = version.change_summary or diff_snapshots(previous.snapshot, version.snapshot)

        rows.append({
            "task_version": version.task_version,
            "rubric_version": version.rubric_version,
            "created_at": version.created_at,
            "created_by": version.created_by.get_username() if version.created_by else "（已删除账号）",
            "change_reason": version.change_reason,
            "change_summary": changes,
            "change_count": len(changes),
            "submitted_in_window": affected,
            "is_current": version.task_version == assignment.task_version,
            "snapshot": version.snapshot or {},
        })

    return {
        "assignment": {
            "id": assignment.pk,
            "assignment_id": assignment.assignment_id,
            "title": assignment.title,
            "school_name": assignment.school_name,
            "status": assignment.status,
            "task_version": assignment.task_version,
        },
        "versions": rows,
        "total_versions": len(rows),
        "submitted_total": len(records),
        "submission_basis": (
            "按「评审记录的 checked_at 落在哪个版本的生效区间」归属；"
            "review_results 表未记录 task_version，也无法取到记录创建时间，只能近似归属。"
            if rows else ""
        ),
        "data_note": basis_note,
    }


def restore(assignment, task_version: int, *, user, reason: str = "") -> dict:
    """把历史版本恢复为**新版本**。

    不修改也不删除任何旧版本 —— 已经按 v3 提交的学生，评审时仍应看到 v3 的
    规则。恢复动作只是让当前作业重新指向旧规则，并把 task_version +1。

    回滚语义（v0.7.2 起）：快照里**键存在**就按快照写回（值为空也照写，即"置空"），
    键不存在才保留当前值。作业名称/学校/适用对象/状态/优先级属于身份与生命周期，
    不回滚，但新版本快照会写成它们的现值，保证快照与正文一致。
    """
    target = AssignmentVersion.objects.filter(assignment=assignment, task_version=int(task_version)).first()
    if target is None:
        return {"ok": False, "error": f"没有找到 v{task_version} 版本快照。", "version": None}
    if int(task_version) == int(assignment.task_version):
        return {"ok": False, "error": "当前作业已经指向该版本，无需恢复。", "version": None}

    snapshot = target.snapshot or {}
    new_version = int(assignment.task_version) + 1
    change_reason = reason or f"从 v{task_version} 恢复"
    current_version = assignment.versions.filter(task_version=assignment.task_version).first()

    # ==== v0.7.2 版本恢复修正 begin ====
    with transaction.atomic():
        # 本次真正被回滚的列；save(update_fields=...) 只写这些列，避免把调用方
        # 实例上其它（可能已被并发修改的）字段整行写回。
        touched: list[str] = []
        # 规则字段统一按「**键存在就回滚，值为空就置空**」处理：清单与逐字段语义
        # 分别由 RESTORABLE_RULE_FIELDS / _COERCE 提供，循环只是执行器，
        # 不承担"空值该变成什么"的判断。
        for field in RESTORABLE_RULE_FIELDS:
            # source_sha256 跟随 source_markdown：正文回滚了但快照缺摘要键时，
            # 摘要也要按新正文重算，否则留在新版本的摘要上。
            present = field in snapshot or (
                field == "source_sha256" and "source_markdown" in snapshot
            )
            if not present:
                continue
            value = snapshot.get(field)
            if field == "source_sha256" and "source_markdown" in snapshot:
                # 摘要由正文派生：快照自带的摘要若与正文对不上，以正文为准，
                # 否则会把"摘要停在别的版本上"这个 bug 原样搬回来。
                value = _sha256_of(assignment.source_markdown)
            setattr(assignment, field, _COERCE[field](value, assignment))
            touched.append(field)

        assignment.task_version = new_version
        assignment.save(update_fields=touched + ["task_version", "updated_at"])

        # 要落库的新版本快照：内容取自旧快照（这就是"恢复了哪些规则"的凭据），
        # 但身份/生命周期字段对齐现值，避免快照与作业正文互相矛盾。
        restored_snapshot = dict(snapshot)
        for field in _LIVE_ONLY_FIELDS:
            if field in restored_snapshot:
                restored_snapshot[field] = getattr(assignment, field)
        if "priority_label" in restored_snapshot:
            restored_snapshot["priority_label"] = assignment.get_priority_display()
        if "groups" in restored_snapshot:
            restored_snapshot["groups"] = [
                {"id": group.id, "name": group.name}
                for group in assignment.target_groups.filter(is_active=True)
            ]
        # 快照里的 task_version 必须指向自己这一版，否则历史页会把它算到旧版本名下
        if "task_version" in restored_snapshot:
            restored_snapshot["task_version"] = new_version

        # diff 针对"当前值 → 恢复后的实际值"，让老师看清这次恢复具体改了什么
        summary = diff_snapshots(
            current_version.snapshot if current_version else {}, restored_snapshot
        )

        # 恢复本身就是一次新修订，必须落一条自己的版本记录。
        # 这里**不能**用 get_or_create + defaults：该 task_version 的行一旦已存在
        # （并发恢复算出同一个 new_version、历史脏行、或其它调用方先落了行），
        # defaults 会被整体忽略，留下「版本号跳了、快照/原因/操作人还是旧的」脏记录。
        AssignmentVersion.objects.update_or_create(
            assignment=assignment,
            task_version=new_version,
            defaults={
                "rubric_version": assignment.rubric_version,
                "snapshot": restored_snapshot,
                "created_by": user,
                "change_reason": change_reason,
                "change_summary": summary,
            },
        )
    # ==== v0.7.2 版本恢复修正 end ====

    return {
        "ok": True,
        "error": "",
        "version": new_version,
        "restored_from": int(task_version),
        "reason": change_reason,
        "changes": summary,
    }


def _parse_dt(value):
    from django.utils.dateparse import parse_datetime
    from django.utils import timezone as django_timezone

    if not value:
        return None
    if isinstance(value, object) and hasattr(value, "year"):
        return value
    moment = parse_datetime(str(value).replace("T", " "))
    if moment is None:
        return None
    if django_timezone.is_naive(moment):
        moment = django_timezone.make_aware(moment, django_timezone.get_current_timezone())
    return moment


def recent_changes(*, limit: int = 12) -> list[dict]:
    """最近改动的作业，教师端首页用。"""
    rows = []
    for version in AssignmentVersion.objects.select_related("assignment", "created_by").order_by("-created_at", "-id")[: max(1, int(limit or 12))]:
        rows.append({
            "assignment_id": version.assignment.assignment_id,
            "assignment_title": version.assignment.title,
            "task_version": version.task_version,
            "created_at": version.created_at,
            "created_by": version.created_by.get_username() if version.created_by else "（已删除账号）",
            "change_count": len(version.change_summary or []),
            "change_reason": version.change_reason,
        })
    return rows
