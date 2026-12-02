# -*- coding: utf-8 -*-
"""教师端统计口径的唯一出处（v0.12.1 重构）。

以前这些计算散在 ``dashboard/views.py`` 的上下文拼装函数里：报表、进度、
今日看板各算一遍「完成率」，同一个学生可能在三个页面显示三个数。这里把它们
收成一组纯函数——输入是已经取好的记录，输出是数字与表格结构，不碰 request、
不写数据库，因此可以直接被单测调用。

**拆分不改变任何口径**：每一段都是从原 ``views.py`` 原样搬过来的，只是把
178 行的编排拆成几个能被单独验证的小函数。历史注释（v0.7.3 归一、D-02 发布
对象、local_md 口径）随代码一起搬过来，不要删。
"""
from __future__ import annotations

from accounts.models import Profile
from . import logical_assignment
from .models import Assignment, StudentNotification


def identity_key(school, name):
    """学生身份键：学校 + 姓名，统一 strip 后比对。

    v0.7.3：旧逻辑直接用原始字段配对，档案里带尾随空格的学生会被误判成
    「未完成」，进而收到不该发的提醒。这里统一归一。
    """
    return (str(school or "").strip(), str(name or "").strip())


def day_sort_key(day_key, day_label=""):
    """学习日排序键：day01 < day02 < … < undated/未标注。

    v0.7.3：矩阵列顺序必须稳定，否则第 10 天会排到第 2 天前面，
    老师看表时会误读进度。
    """
    text = str(day_key or "").strip().lower()
    digits = "".join(ch for ch in text if ch.isdigit())
    if text.startswith("day") and digits:
        return (0, int(digits), "")
    if text in {"", "undated", "__all__"}:
        return (2, 0, str(day_label or text))
    return (1, 0, text or str(day_label))


def active_students():
    """在册学生名单（含学校/姓名排序）。

    全平台只有这一处定义「什么算在册学生」：教师端名单、欠交名单、
    排名都从这里取，避免某个页面多算一个已停用账号。
    """
    return list(
        Profile.objects.filter(role=Profile.Role.STUDENT, user__is_active=True)
        .select_related("user")
        .order_by("school_name", "student_name", "user__username")
    )


def _count(value):
    """把「完成集合 / 应完成集合 / 总数」统一成整数。

    集合、列表、元组按长度计；数字直接取整。调用点按自己手头的东西传，
    不必先 len() 一遍。
    """
    if isinstance(value, (set, frozenset, list, tuple, dict)):
        return len(value)
    return int(value)


def completion_rate(done, total):
    """SC-23 完成率唯一实现：完成数 / 应完成数，保留 1 位小数。

    看板、报表、学习组、日矩阵里的完成率全部走这里，不再各自内联
    ``round(100.0 * ... / ..., 1)``。分母为 0 时返回 ``None``（不是 0.0）：
    名单为空时「0%」会误导老师以为没人交，实际上是没有分母。
    分数百分制换算（``analytics.percent_of`` / ``grading._score_of``）、
    学生端课程进度（``progress.progress_percent``）、通知送达率等不是
    SC-23 完成率口径，不走这里。
    """
    denominator = _count(total)
    if not denominator:
        return None
    return round(100 * _count(done) / denominator, 1)


def scope_students_for_assignment(students, assignment_key):
    """按作业发布对象裁剪学生名单（D-02）。

    返回 (学生列表, 范围说明)。范围说明会展示在教师端，避免老师误以为
    名单里的人是全系统学生。
    """
    key = str(assignment_key or "").strip()
    if not key:
        return students, {"mode": "none", "label": "未选择作业", "school": "", "groups": []}
    assignment = Assignment.objects.filter(assignment_id=key).prefetch_related("target_groups").first()
    if assignment is None and key.isdigit():
        assignment = Assignment.objects.filter(pk=int(key)).prefetch_related("target_groups").first()
    if assignment is None:
        return students, {"mode": "unscoped", "label": "作业未匹配到发布记录", "school": "", "groups": []}
    school = str(assignment.school_name or "").strip()
    groups = [group for group in assignment.target_groups.all() if group.is_active]
    if groups:
        allowed_ids = set()
        for group in groups:
            allowed_ids.update(
                group.members.filter(role=Profile.Role.STUDENT, user__is_active=True)
                .values_list("user_id", flat=True)
            )
        scoped = [item for item in students if item.user_id in allowed_ids]
        # 分组里有但学校字段不一致的，仍以作业学校为准，避免跨校串数据。
        if school:
            scoped = [item for item in scoped if not item.school_name.strip() or item.school_name.strip() == school]
        return scoped, {
            "mode": "groups",
            "label": "按 %d 个分组成员" % len(groups),
            "school": school,
            "groups": [group.name for group in groups],
        }
    if school:
        scoped = [item for item in students if item.school_name.strip() == school]
        return scoped, {"mode": "school", "label": "按学校「%s」" % school, "school": school, "groups": []}
    return students, {"mode": "all", "label": "作业未设置学校，使用全部学生", "school": "", "groups": []}


def assignment_options(records):
    """按作业标题归并成一行一个作业，返回 (分组结果, 选项列表)。

    One visible row per homework title: the same work can arrive under several
    assignment_key values (locally imported MD, retries, renamed files).
    """
    labels = logical_assignment.group_by_title(records)
    options = sorted(
        ({"key": logical_assignment.logical_key(title, entry["keys"]),
          "name": title,
          "records": entry["records"]}
         for title, entry in labels.items()),
        key=lambda item: item["name"],
    )
    return labels, options


def resolve_selection(labels, options, selected_key):
    """把「前端传来的选中值」解析成具体作业，返回 (可用 key, resolved, selected)。"""
    resolved = logical_assignment.resolve(labels, selected_key)
    if resolved is None:
        selected_key = options[0]["key"] if options else ""
        resolved = logical_assignment.resolve(labels, selected_key)
    selected = None
    if resolved is not None:
        selected = {"key": selected_key, "name": resolved[0], "records": resolved[1]["records"]}
    return selected_key, resolved, selected


def apply_scope(students, selected, resolved, selected_key):
    """把学生名单裁到这份作业的发布对象上，返回 (学生, 范围说明, 用于查发布记录的 key)。

    D-02：提醒名单必须与作业的发布对象一致，禁止跨学校群发。
    规则：有目标分组时按分组成员；无分组时按作业所属学校。
    逻辑键先还原成一个真实发布编号，否则会退化成「未匹配到发布记录」。
    """
    scope_key = selected_key
    if resolved is not None and scope_key.startswith(logical_assignment.LOGICAL_PREFIX):
        published = sorted(
            key for key in resolved[1]["keys"]
            if Assignment.objects.filter(assignment_id=key).exists()
        )
        if published:
            scope_key = published[0]
    scoped_students, scope = scope_students_for_assignment(students, scope_key)
    students = scoped_students
    if selected and scope["mode"] == "unscoped":
        # A student-imported MD has no cloud Assignment/audience.  Restrict
        # the comparison to schools that actually submitted this work instead
        # of marking every student in the platform as missing.
        submitted_schools = {record.school_name.strip() for record in selected["records"] if record.school_name.strip()}
        students = [item for item in students if item.school_name.strip() in submitted_schools]
        scope = {
            "mode": "local_md",
            "label": "本地导入作业：按已提交学校的学生名单统计；未发布目标名单，欠交人数仅供参考",
            "school": "、".join(sorted(submitted_schools)),
            "groups": [],
        }
    return students, scope, scope_key


def day_aggregates(selected):
    """按学习日与按学生两个维度聚合提交记录。

    返回 (已完成身份集合, 日列, 日行, 排名, 学生→已交学习日集合)。
    没有选中作业时返回空结构，与旧行为一致。
    """
    completed_names = set()
    day_rows = []
    rankings = []
    day_columns = []
    submitted_by_student = {}
    if not selected:
        return completed_names, day_columns, day_rows, rankings, submitted_by_student

    by_day = {}
    by_student = {}
    day_labels = {}
    for record in selected["records"]:
        # ==== v0.7.3 学习日归属归一 begin ====
        # 记录侧与档案侧都先 strip 再比对：老师档案里「张三 」带尾随空格时，
        # 旧逻辑会把他判成「未完成」并给他发提醒。这里统一用 identity_key。
        identity = identity_key(record.school_name, record.student_name)
        completed_names.add(identity)
        day_key = str(record.learning_day_key or "").strip()
        day_label = str(record.learning_day_label or "").strip() or day_key or "未标注学习日"
        day_labels.setdefault(day_key, day_label)
        submitted_by_student.setdefault(identity, set()).add(day_key)
        # ==== v0.7.3 学习日归属归一 end ====
        by_day.setdefault(day_label, set()).add(identity)
        earned = 100 * record.score / record.max_score if record.max_score else 0
        by_student.setdefault(identity, []).append(earned)
    day_columns = [
        {"key": key, "label": label}
        for key, label in sorted(day_labels.items(), key=lambda kv: day_sort_key(kv[0], kv[1]))
    ]
    day_rows = [
        {"label": label, "count": len(names), "names": "、".join(name for _, name in sorted(names))}
        for label, names in sorted(by_day.items())
    ]
    ranking_source = sorted(
        ((sum(scores) / len(scores), school, name) for (school, name), scores in by_student.items()),
        key=lambda row: (-row[0], row[1], row[2]),
    )
    school_positions = {}
    for index, (score, school, name) in enumerate(ranking_source, start=1):
        school_positions[school] = school_positions.get(school, 0) + 1
        rankings.append({
            "overall_rank": index, "school_rank": school_positions[school],
            "school": school, "name": name, "score": score,
        })
    return completed_names, day_columns, day_rows, rankings, submitted_by_student


def build_roster(students, completed_names, scope, selected):
    """学生花名册：谁在名单里、交没交。

    Legacy/local-MD submissions may predate account creation.  They are
    real submitted work and must appear in completion counts and day matrix.
    """
    roster = []
    roster_identities = set()
    for profile in students:
        school = profile.school_name.strip()
        name = profile.student_name.strip() or profile.user.get_full_name().strip() or profile.user.username
        roster.append({
            "school": school or "未填写学校",
            "school_key": school,
            "name": name,
            "completed": identity_key(school, name) in completed_names,
        })
        roster_identities.add(identity_key(school, name))

    if selected and scope["mode"] == "local_md":
        for school, name in sorted(completed_names - roster_identities):
            roster.append({"school": school or "未填写学校", "school_key": school,
                           "name": name, "completed": True})
    return roster


def build_day_matrix(roster, day_columns, submitted_by_student):
    """学生 × 学习日 完成矩阵，返回 (矩阵, 按天欠交名单)。

    v0.7.3：多天作业下老师真正要看的不是「谁交过」，而是「谁第几天还没交」。
    """
    day_matrix_rows = []
    missing_by_day = [{"key": col["key"], "label": col["label"], "names": [], "count": 0} for col in day_columns]
    missing_index = {item["key"]: item for item in missing_by_day}
    matrix_cells_total = 0
    matrix_cells_done = 0
    for item in roster:
        done_days = submitted_by_student.get(identity_key(item["school_key"], item["name"]), set())
        cells = []
        for col in day_columns:
            done = col["key"] in done_days
            cells.append({"key": col["key"], "label": col["label"], "done": done})
            if done:
                matrix_cells_done += 1
            else:
                missing_index[col["key"]]["names"].append(item["name"])
        matrix_cells_total += len(day_columns)
        day_matrix_rows.append({
            "school": item["school"],
            "name": item["name"],
            "cells": cells,
            "done_count": sum(1 for cell in cells if cell["done"]),
            "total_days": len(day_columns),
            "missing_labels": [cell["label"] for cell in cells if not cell["done"]],
        })
    for item in missing_by_day:
        item["count"] = len(item["names"])
        item["names_text"] = "、".join(item["names"])
    day_matrix = {
        "columns": day_columns,
        "rows": day_matrix_rows,
        "multi_day": len(day_columns) > 1,
        "cells_total": matrix_cells_total,
        "cells_done": matrix_cells_done,
        # SC-23：完成率唯一实现见 selectors.completion_rate()，此处只传
        # 已算好的格子数，不再内联 100.0 * cells / total。
        "completion_rate": completion_rate(matrix_cells_done, matrix_cells_total),
        # 只看「有欠交」的学生，避免几十人全列一遍。
        "incomplete_rows": [row for row in day_matrix_rows if row["done_count"] < row["total_days"]],
        "incomplete_count": sum(1 for row in day_matrix_rows if row["done_count"] < row["total_days"]),
    }
    return day_matrix, missing_by_day


def notice_stats(selected_key):
    """这份作业的通知送达/已读统计。"""
    if not selected_key:
        return {"total": 0, "delivered": 0, "read": 0}
    notices = StudentNotification.objects.filter(assignment_key=selected_key)
    return {
        "total": notices.count(),
        "delivered": notices.filter(delivered_at__isnull=False).count(),
        "read": notices.filter(read_at__isnull=False).count(),
    }


def teacher_operations_context(records, *, selected_assignment=""):
    """教师概览页需要的全部数据：作业选项、范围、花名册、日矩阵、排名、通知。

    这里只做编排，口径都在上面几个函数里；换页面复用同一份口径，
    不必再各自算一遍。
    """
    students = active_students()
    labels, options = assignment_options(records)
    selected_assignment, resolved, selected = resolve_selection(labels, options, selected_assignment)
    students, scope, _ = apply_scope(students, selected, resolved, selected_assignment)
    completed_names, day_columns, day_rows, rankings, submitted_by_student = day_aggregates(selected)
    roster = build_roster(students, completed_names, scope, selected)
    day_matrix, missing_by_day = build_day_matrix(roster, day_columns, submitted_by_student)
    return {
        "assignment_options": options,
        "selected_key": selected_assignment,
        "selected_name": selected["name"] if selected else "",
        "roster_scope": scope,
        "roster_total": len(roster),
        "completed": [item for item in roster if item["completed"]],
        "missing": [item for item in roster if not item["completed"]],
        "days": day_rows,
        "day_matrix": day_matrix,
        "missing_by_day": missing_by_day,
        "rankings": rankings,
        "notice_stats": notice_stats(selected_assignment),
    }
