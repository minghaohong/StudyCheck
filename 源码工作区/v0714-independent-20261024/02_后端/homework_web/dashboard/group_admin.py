# -*- coding: utf-8 -*-
"""学习分组管理：建组、拉人、移人、改名、停用、删除。

为什么要有这一页
----------------
:class:`dashboard.models.StudentGroup` 早就存在，但线上只有「建组记录」，
没有任何界面：教师既看不到自己有哪些组，也改不了成员，只能由开发跑命令。
分组又是作业下发的唯一收件人单位（``Assignment.target_groups``），
改不了成员等于下发范围改不了。

这一页只动 ``accounts`` 库里的分组与成员关系，**不写任何提交或评审记录**。

两个必须遵守的口径
------------------
1. 分组按 ``(学校, 名称)`` 唯一，同名分组会跨学校存在多条；页面一律带上
   学校，否则教师分不清点的是哪一条。
2. 成员只能是 ``accounts.Profile``。名字对得上但没有账号的学生（线上真实
   存在：有提交、有学习进度、没账号）没法直接加组，所以导入时提供
   「顺手建占位账号」开关，默认关闭——宁可漏加也不要批量造垃圾账号。
"""

from __future__ import annotations

from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Count, Prefetch
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from accounts.models import Profile, role_for_user
from . import school_identity, today_board
from .access import roles_required
from .exclusions import exclude_profiles
from .models import Assignment, StudentGroup


# ---------------------------------------------------------------- 权限


def _visible_schools(user, role) -> set[str] | None:
    """沿用今日看板的口径：管理员看全部，教师只看自己带过的学校。"""
    return today_board._visible_schools(user, role)


def _group_in_scope(group: StudentGroup, visible: set[str] | None) -> bool:
    if visible is None:
        return True
    return today_board._in_scope(group.school_name, visible)


def _scoped_groups(user, role):
    queryset = (
        StudentGroup.objects.select_related("created_by")
        .annotate(member_count=Count("members", distinct=True))
        .order_by("school_name", "name")
    )
    visible = _visible_schools(user, role)
    if visible is None:
        return queryset, visible
    keep = [group.pk for group in queryset if _group_in_scope(group, visible)]
    return queryset.filter(pk__in=keep), visible


def _get_group(user, role, pk: int) -> StudentGroup:
    group = get_object_or_404(
        StudentGroup.objects.select_related("created_by").prefetch_related(
            Prefetch("members", queryset=Profile.objects.select_related("user").order_by("student_name"))
        ),
        pk=pk,
    )
    if not _group_in_scope(group, _visible_schools(user, role)):
        raise Http404("分组不存在")
    return group


def _back(request, fallback: str) -> str:
    target = (request.POST.get("next") or request.GET.get("next") or "").strip()
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        return target
    return fallback


# ---------------------------------------------------------------- 页面


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def groups_page(request):
    role = role_for_user(request.user)
    queryset, visible = _scoped_groups(request.user, role)

    schools = sorted({(group.school_name or "").strip() for group in queryset if group.school_name})
    if visible is not None:
        schools = sorted(set(schools) | {item for item in visible if item})

    rows = list(queryset)
    by_school: dict[str, list[StudentGroup]] = {}
    for group in rows:
        by_school.setdefault(group.school_name or "未填学校", []).append(group)

    # [exclusions] 在册总数与在册分母同一口径：去掉已排除的 11 人。
    student_total = exclude_profiles(
        Profile.objects.filter(role=Profile.Role.STUDENT, user__is_active=True)).count()
    return render(request, "dashboard/groups.html", {
        "role": role,
        "groups": rows,
        "by_school": by_school,
        "schools": schools,
        "student_total": student_total,
        "group_count": len(rows),
        "member_total": sum(group.member_count for group in rows),
    })


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def group_detail(request, pk: int):
    role = role_for_user(request.user)
    group = _get_group(request.user, role, pk)
    keyword = (request.GET.get("q") or "").strip()

    member_ids = {profile.pk for profile in group.members.all()}
    # [exclusions] 加组候选不再含已排除的 11 人（退出学生不该再被拉进组）。
    candidates = exclude_profiles(Profile.objects.select_related("user").filter(
        role=Profile.Role.STUDENT, user__is_active=True
    ).exclude(pk__in=member_ids))
    # 先把候选收窄到本校：跨校同名的人绝不能靠姓名混进同一个组
    same_school = [
        profile for profile in candidates
        if school_identity.match_strength(profile.school_name, group.school_name)
    ]
    if keyword:
        same_school = [
            profile for profile in same_school
            if keyword in (profile.student_name or "") or keyword in (profile.user.username or "")
        ]
    same_school.sort(key=lambda item: (item.student_name or "", item.user.username or ""))

    assignments = Assignment.objects.filter(target_groups=group).order_by("-created_at")[:8]
    other_groups = (
        StudentGroup.objects.filter(members__in=member_ids)
        .exclude(pk=group.pk)
        .values("school_name", "name")
        .annotate(people=Count("members", distinct=True))
        .order_by("school_name", "name")
    )

    return render(request, "dashboard/group_detail.html", {
        "role": role,
        "group": group,
        "members": sorted(group.members.all(), key=lambda item: (item.student_name or "", item.user.username or "")),
        "candidates": same_school[:200],
        "candidate_total": len(same_school),
        "keyword": keyword,
        "assignments": assignments,
        "other_groups": list(other_groups),
        "member_count": len(member_ids),
    })


# ---------------------------------------------------------------- 写操作


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def group_create(request):
    role = role_for_user(request.user)
    name = (request.POST.get("name") or "").strip()
    school = (request.POST.get("school_name") or "").strip()
    description = (request.POST.get("description") or "").strip()

    if not name or not school:
        messages.error(request, "分组名称和学校都要填。")
        return redirect(_back(request, "/teacher/groups/"))
    if _visible_schools(request.user, role) is not None and not today_board._in_scope(
        school, _visible_schools(request.user, role)
    ):
        messages.error(request, "没有这所学校的权限。")
        return redirect("/teacher/groups/")

    try:
        with transaction.atomic():
            group, created = StudentGroup.objects.get_or_create(
                name=name, school_name=school,
                defaults={"description": description, "created_by": request.user, "is_active": True},
            )
    except IntegrityError:
        messages.error(request, "同名分组在同一所学校下已存在。")
        return redirect("/teacher/groups/")

    if created:
        messages.success(request, f"已新建分组「{school} · {name}」，接着把人加进去。")
    else:
        messages.info(request, f"分组「{school} · {name}」已存在，已跳转到成员管理。")
    return redirect(f"/teacher/groups/{group.pk}/")


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def group_update(request, pk: int):
    role = role_for_user(request.user)
    group = _get_group(request.user, role, pk)

    name = (request.POST.get("name") or "").strip()
    description = (request.POST.get("description") or "").strip()
    active = request.POST.get("is_active") == "1"

    if not name:
        messages.error(request, "分组名称不能为空。")
        return redirect(f"/teacher/groups/{group.pk}/")

    group.name = name
    group.description = description
    group.is_active = active
    try:
        group.save(update_fields=["name", "description", "is_active"])
    except IntegrityError:
        messages.error(request, "同一所学校下已经有同名分组了。")
        return redirect(f"/teacher/groups/{group.pk}/")

    messages.success(request, f"已保存「{group.school_name} · {group.name}」" + ("" if active else "（已停用）"))
    return redirect(f"/teacher/groups/{group.pk}/")


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def group_member_add(request, pk: int):
    role = role_for_user(request.user)
    group = _get_group(request.user, role, pk)
    ids = request.POST.getlist("profile_id")
    if not ids:
        messages.error(request, "没有选中学生。")
        return redirect(f"/teacher/groups/{group.pk}/")

    added, skipped = 0, []
    for profile in Profile.objects.select_related("user").filter(pk__in=ids):
        if profile.role != Profile.Role.STUDENT:
            skipped.append(f"{profile.student_name or profile.user.username}（不是学生）")
            continue
        if not school_identity.match_strength(profile.school_name, group.school_name):
            skipped.append(f"{profile.student_name}（{profile.school_name or '未填学校'}）")
            continue
        group.members.add(profile)
        added += 1

    if added:
        messages.success(request, f"已加入 {added} 人。")
    if skipped:
        messages.warning(request, "以下没有加入（学校不符）：" + "、".join(skipped[:8]))
    return redirect(f"/teacher/groups/{group.pk}/")


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def group_member_remove(request, pk: int):
    role = role_for_user(request.user)
    group = _get_group(request.user, role, pk)
    profile_id = (request.POST.get("profile_id") or "").strip()
    profile = group.members.filter(pk=profile_id).first()
    if profile is None:
        messages.error(request, "这个人不在该分组里。")
        return redirect(f"/teacher/groups/{group.pk}/")
    group.members.remove(profile)
    messages.success(request, f"已把 {profile.student_name or profile.user.username} 移出分组（只退出分组，个人数据不动）。")
    return redirect(f"/teacher/groups/{group.pk}/")


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def group_import(request, pk: int):
    """按姓名批量导入，一行一个，支持逗号/顿号/空格分隔。"""
    role = role_for_user(request.user)
    group = _get_group(request.user, role, pk)

    raw = request.POST.get("names") or ""
    make_account = request.POST.get("create_missing") == "1"
    tokens = [
        token.strip()
        for chunk in raw.replace("，", ",").replace("、", ",").replace("\r", "\n").split("\n")
        for token in chunk.split(",")
        if token.strip()
    ]
    # 同一行里还可能用空格分隔多个人
    names = [item for token in tokens for item in token.split() if item]

    if not names:
        messages.error(request, "没有读到姓名。")
        return redirect(f"/teacher/groups/{group.pk}/")

    added, already, no_profile, created = [], [], [], []
    with transaction.atomic():
        for name in names:
            profile = Profile.objects.select_related("user").filter(
                student_name=name, role=Profile.Role.STUDENT
            ).first()
            if profile is not None and not school_identity.match_strength(profile.school_name, group.school_name):
                profile = None  # 同名但不同校，绝不合并
            if profile is None:
                if make_account:
                    from django.contrib.auth import get_user_model

                    username = _placeholder_username(group.school_name, name)
                    user = get_user_model().objects.create(username=username, is_active=True)
                    user.set_unusable_password()
                    user.save(update_fields=["password"])
                    profile, _ = Profile.objects.get_or_create(user=user)
                    profile.role = Profile.Role.STUDENT
                    profile.school_name = group.school_name
                    profile.student_name = name
                    profile.save()
                    created.append(f"{name} → {username}")
                else:
                    no_profile.append(name)
                    continue
            if group.members.filter(pk=profile.pk).exists():
                already.append(name)
                continue
            group.members.add(profile)
            added.append(name)

    if added:
        messages.success(request, f"已加入 {len(added)} 人：" + "、".join(added))
    if already:
        messages.info(request, "已在组内：" + "、".join(already))
    if created:
        messages.warning(
            request,
            "已建占位账号（未设密码，学生需自行找回）：" + "；".join(created),
        )
    if no_profile:
        messages.error(
            request,
            "以下姓名在本校没有账号，未加入：" + "、".join(no_profile)
            + "。可勾选「为没有账号的姓名建占位账号」后重试。",
        )
    return redirect(f"/teacher/groups/{group.pk}/")


def _placeholder_username(school: str, name: str) -> str:
    prefix_map = {
        "广州新华学院": "xinhua",
        "广州工商学院": "gzgs",
        "广州理工学院": "gzlg",
    }
    prefix = prefix_map.get(school, "student")
    base = f"{prefix}_{abs(hash((school, name))) % 10**8}"
    from django.contrib.auth import get_user_model

    User = get_user_model()
    candidate, index = base, 1
    while User.objects.filter(username=candidate).exists():
        index += 1
        candidate = f"{base}_{index}"
    return candidate


@require_POST
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def group_delete(request, pk: int):
    role = role_for_user(request.user)
    group = _get_group(request.user, role, pk)
    used = Assignment.objects.filter(target_groups=group).count()
    if used:
        messages.error(
            request,
            f"「{group.name}」还挂在该校 {used} 份作业上，不能删除。请改用停用，已下发的作业不受影响。",
        )
        return redirect(f"/teacher/groups/{group.pk}/")
    label = f"{group.school_name} · {group.name}"
    group.delete()
    messages.success(request, f"已删除分组「{label}」。学生的提交与评审记录没有动。")
    return redirect("/teacher/groups/")


# ---------------------------------------------------------------- JSON


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def groups_api(request):
    role = role_for_user(request.user)
    queryset, _ = _scoped_groups(request.user, role)
    payload = [
        {
            "id": group.pk,
            "name": group.name,
            "school": group.school_name,
            "members": group.member_count,
            "active": group.is_active,
            "description": group.description,
        }
        for group in queryset
    ]
    return JsonResponse({"ok": True, "count": len(payload), "groups": payload},
                        json_dumps_params={"ensure_ascii": False},
                        content_type="application/json; charset=utf-8")
