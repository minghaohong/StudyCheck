# -*- coding: utf-8 -*-
"""发布范围解析（v0.7.0 · P1）。

"这份作业发给谁"全平台只在这里算一次。向导、通知中心、数据看板、
教师提醒都调用同一份逻辑，避免出现"向导显示 32 人、提醒名单 400 人"
这类互相矛盾的数字。

范围优先级（从强到弱）：

1. ``excluded``      排除名单 —— 永远减掉，哪怕在指定学生或分组里
2. ``students``      个别指定学生 —— 有指定时不再自动扩散到分组
3. ``groups``        目标分组 —— 多个分组取并集
4. ``school``        作业所属学校 —— 未选分组且未指定学生时的兜底
5. 全量              以上都没有时退回全部在读学生

同一份逻辑同时返回"为什么是这个人数"的口径说明，教师端会原样显示，
避免老师看到人数却不知道为什么。
"""

from __future__ import annotations

from accounts.models import Profile
from .models import StudentGroup

MODE_STUDENTS = "students"
MODE_GROUPS = "groups"
MODE_SCHOOL = "school"
MODE_ALL = "all"
MODE_NONE = "none"

MODE_LABELS = {
    MODE_STUDENTS: "按指定学生",
    MODE_GROUPS: "按目标分组",
    MODE_SCHOOL: "按学校全体",
    MODE_ALL: "全体在读学生",
    MODE_NONE: "没有符合条件的学生",
}

# 名单预览最多展开这么多条，超出只显示人数，避免页面被上千个名字拖垮。
MAX_PREVIEW_NAMES = 24


def active_students():
    """在读学生基础查询集。所有范围解析都从这里出发。"""
    # [exclusions] 第二份 active_students 拷贝，同样排除（C §1 根因 2）。
    from .exclusions import excluded_q

    return (
        Profile.objects.filter(role=Profile.Role.STUDENT, user__is_active=True)
        .exclude(excluded_q())
        .exclude(student_name="")
        .select_related("user")
        .order_by("school_name", "student_name", "user__username")
    )


def identity(profile) -> tuple[str, str]:
    """学生去重身份：学校 + 姓名。

    评审库与提交记录都按这两个字段落库，所以范围匹配也必须用同一口径，
    不能用 user_id —— 学生换账号后 user_id 会变，历史记录却还在。
    """
    return (profile.school_name or "").strip(), (profile.student_name or "").strip()


def student_key(profile) -> str:
    """前端勾选框用的稳定键。"""
    return f"{profile.school_name or ''}|||{profile.student_name or ''}"


def _to_int_list(values) -> list[int]:
    result = []
    for value in values or ():
        text = str(value).strip()
        if not text:
            continue
        try:
            result.append(int(text))
        except (TypeError, ValueError):
            continue
    # 保序去重
    seen, unique = set(), []
    for item in result:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return unique


def _by_identity(profiles) -> dict[tuple[str, str], Profile]:
    return {identity(profile): profile for profile in profiles}


def resolve(
    *,
    school_name: str = "",
    group_ids=(),
    student_ids=(),
    exclude_ids=(),
) -> dict:
    """算出"发给谁"，并解释清楚口径。

    返回 ``dict``，字段：

    - ``mode`` / ``mode_label``  当前生效的口径
    - ``students``               最终名单（Profile 实例列表）
    - ``count``                  最终人数
    - ``school``                 参与判定的学校
    - ``groups``                 [{"id","name","count"}] 各分组贡献了多少人
    - ``by_group_count``         分组口径的原始并集人数（扣除排除前）
    - ``school_pool_count``      学校口径在读人数（未选分组时才有意义）
    - ``excluded``               [{"id","school","name"}] 被排除掉的学生
    - ``names``                  名单预览（前 MAX_PREVIEW_NAMES 条）
    - ``scope_note``             给教师看的一句话说明
    """

    school = str(school_name or "").strip()
    group_ids = _to_int_list(group_ids)
    student_ids = _to_int_list(student_ids)
    exclude_ids = _to_int_list(exclude_ids)

    students = list(active_students())
    school_pool = [item for item in students if (item.school_name or "").strip() == school] if school else []

    groups = []
    group_union: dict[tuple[str, str], Profile] = {}
    if group_ids:
        queryset = StudentGroup.objects.filter(pk__in=group_ids, is_active=True).prefetch_related("members")
        for group in queryset:
            from .exclusions import is_excluded as _is_excluded

            members = [
                member
                for member in group.members.all()
                if member.role == Profile.Role.STUDENT
                and member.user_id
                and member.user.is_active
                and (not school or (member.school_name or "").strip() == school)
                and not _is_excluded(member.school_name, member.student_name)
            ]
            identity_map = _by_identity(members)
            group_union.update(identity_map)
            groups.append({"id": group.pk, "name": group.name, "count": len(identity_map)})

    picked = _by_identity([item for item in students if item.pk in set(student_ids)])
    if school:
        # 指定学生也必须属于这所学校，防止误把 A 校学生加进 B 校作业
        picked = {key: item for key, item in picked.items() if key[0] == school}

    excluded = [item for item in students if item.pk in set(exclude_ids)]
    excluded_keys = {identity(item) for item in excluded}

    # 从最强口径往下套：先定"谁进来"，再统一减排除名单
    if picked:
        mode = MODE_STUDENTS
        selected = dict(picked)
    elif group_union:
        mode = MODE_GROUPS
        selected = dict(group_union)
    elif school:
        mode = MODE_SCHOOL
        selected = _by_identity(school_pool)
    else:
        mode = MODE_ALL
        selected = _by_identity(students)

    dropped = {key: selected.pop(key) for key in list(selected) if key in excluded_keys}
    # [exclusions] 全局排除名单：发布/提醒目标人群不再含他们（身份级过滤）。
    from .exclusions import is_excluded as _is_excluded

    selected = {key: item for key, item in selected.items()
                if not _is_excluded(key[0], key[1])}

    final = sorted(selected.values(), key=lambda item: (item.school_name or "", item.student_name or ""))
    if not final:
        mode = MODE_NONE

    group_label = "、".join(item["name"] for item in groups) if groups else ""
    if mode == MODE_STUDENTS:
        scope_note = f"已指定 {len(final)} 名学生，不向分组其他成员扩散。"
    elif mode == MODE_GROUPS:
        scope_note = f"按 {len(groups)} 个分组（{group_label}）覆盖 {len(final)} 人。"
    elif mode == MODE_SCHOOL:
        scope_note = f"按学校「{school}」发给在读 {len(final)} 人。"
    elif mode == MODE_ALL:
        scope_note = f"未设置学校与分组，当前发给全部 {len(final)} 名在读学生。"
    else:
        scope_note = "当前没有任何学生符合条件，发布后学生端看不到这份作业。"
    if dropped:
        scope_note += f" 已排除 {len(dropped)} 人。"

    return {
        "mode": mode,
        "mode_label": MODE_LABELS.get(mode, mode),
        "students": final,
        "count": len(final),
        "school": school,
        "groups": groups,
        "by_group_count": len(group_union),
        "school_pool_count": len(school_pool),
        "excluded": [
            {"id": item.pk, "school": item.school_name or "", "name": item.student_name or ""}
            for item in excluded
        ],
        "names": [f"{item.school_name or ''}{item.student_name or ''}" for item in final[:MAX_PREVIEW_NAMES]],
        "names_truncated": len(final) > MAX_PREVIEW_NAMES,
        "scope_note": scope_note,
    }


def resolve_for_assignment(assignment, *, extra_exclude=()) -> dict:
    """按 Assignment 模型上保存的范围重新解析。

    用于教师端列表页、提醒名单、数据看板，保证与发布向导同一个结果。
    """
    exclude_ids = list(assignment.excluded_students.values_list("pk", flat=True))
    for item in extra_exclude:
        if str(item).strip():
            try:
                exclude_ids.append(int(item))
            except (TypeError, ValueError):
                continue
    return resolve(
        school_name=assignment.school_name,
        group_ids=list(assignment.target_groups.values_list("pk", flat=True)),
        student_ids=list(assignment.target_students.values_list("pk", flat=True)),
        exclude_ids=exclude_ids,
    )


def scope_snapshot(scope: dict) -> dict:
    """把解析结果压成可落库的小快照，只留结论不存名单。"""
    return {
        "mode": scope["mode"],
        "mode_label": scope["mode_label"],
        "school": scope["school"],
        "group_ids": [item["id"] for item in scope["groups"]],
        "group_names": [item["name"] for item in scope["groups"]],
        "count": scope["count"],
        "by_group_count": scope["by_group_count"],
        "school_pool_count": scope["school_pool_count"],
        "excluded_count": len(scope["excluded"]),
        "scope_note": scope["scope_note"],
        "sample": scope["names"][:6],
        "names_truncated": scope["names_truncated"],
    }


def students_for_assignment(assignment, *, extra_exclude=()) -> list:
    """返回作业目标学生（Profile 列表）。"""
    return resolve_for_assignment(assignment, extra_exclude=extra_exclude)["students"]


def identities_for_assignment(assignment, *, extra_exclude=()) -> set:
    """返回作业目标学生的（学校, 姓名）集合。"""
    return {identity(item) for item in students_for_assignment(assignment, extra_exclude=extra_exclude)}
