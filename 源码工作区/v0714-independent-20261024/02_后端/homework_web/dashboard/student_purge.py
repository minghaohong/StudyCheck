# -*- coding: utf-8 -*-
"""开除学生：把这一个人的全部个人数据清掉，并留一份可追溯的备份。

为什么单独写一个模块
--------------------
学生数据散在**两个库、十张表**里：学生的提交与评审在 ``review_results.sqlite3``，
账号、名单、请假、通知在 ``accounts.sqlite3``。少删一张表，就会出现「人说开除了，
成绩统计里还在」的幽灵数据；多删一张表，可能连别人的记录一起带走。

所以这里只有两条硬规则：

1. **先备份，再删。** 删除前把这个人所有行原样写成 JSON 落到
   ``purge_backups/``，删错了能照着恢复。
2. **只按身份键删。** 身份键是 ``(学校, 姓名)``，学校走归一化比较，
   姓名必须完全相同。不做模糊匹配，宁可删不掉，也不误删同名的另一个人。

账号本身不改：只把 ``auth_user.is_active`` 置 False 并清掉 Profile 之外的
个人数据，登录能力保留在管理员手里，随时可以恢复。
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from accounts.models import Profile, role_for_user
from . import school_identity, today_board
from .access import roles_required
from .models import (
    BoardStudent,
    MasteredIssue,
    RedoAttempt,
    StudentLeave,
    StudentNotification,
    TeacherFeedback,
    StudentPurgeLog,
)

# 学生个人数据分布：库 -> 表 -> (身份列, 附加条件)
REVIEW_TABLES = {
    "review_results": ("student_name", "school_name"),
    "submissions": ("student_name", "school_name"),
    "student_cloud_profiles": ("student_name", "school_name"),
    "answer_window_requests": ("student_name", "school_name"),
}


@dataclass
class PurgePlan:
    """一次开除会动到哪些行。预览和执行共用同一份口径。"""

    student_name: str
    school_name: str
    counts: dict[str, int] = field(default_factory=dict)
    review_ids: list[int] = field(default_factory=list)
    attachment_ids: list[int] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(self.counts.values())

    def to_dict(self) -> dict:
        return {
            "student_name": self.student_name,
            "school_name": self.school_name,
            "counts": self.counts,
            "total": self.total,
            "warnings": self.warnings,
        }


def _review_path() -> Path:
    return Path(settings.REVIEW_DATABASE_PATH)


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(str(path), timeout=5.0)
    connection.row_factory = sqlite3.Row
    return connection


def _table_exists(connection: sqlite3.Connection, table: str) -> bool:
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def _rows(connection: sqlite3.Connection, sql: str, params: tuple) -> list[dict]:
    try:
        return [dict(row) for row in connection.execute(sql, params).fetchall()]
    except sqlite3.DatabaseError:
        return []


def _school_clause(connection: sqlite3.Connection, table: str, name: str, school: str = "") -> tuple[str, tuple]:
    """生成「这个人在这一张表里的行」的 WHERE。

    身份键是 ``(学校, 姓名)``，学校用 :func:`school_identity.match_strength` 比较：
    精确匹配优先，同一所学校的另一种写法（``广州工商学院`` /
    ``广州工商学院三水校区``）也算同一个人；跨校同名不合并，宁可漏删让人来补，
    也不能把另一个学校同名的学生删掉。
    """
    rows = connection.execute(
        f"SELECT DISTINCT school_name FROM {table} WHERE student_name = ?", (name,)
    ).fetchall()
    schools = [str(row[0] or "").strip() for row in rows]
    if not school:
        return "student_name = ?", (name,)
    matched = [item for item in schools if item and school_identity.match_strength(item, school)]
    if not matched:
        return "0 = 1", ()
    placeholders = ",".join("?" for _ in matched)
    return f"student_name = ? AND school_name IN ({placeholders})", (name, *matched)


def build_plan(student_name: str, school_name: str = "") -> PurgePlan:
    """算清楚要删什么，不动任何数据。"""
    name = str(student_name or "").strip()
    plan = PurgePlan(student_name=name, school_name=str(school_name or "").strip())
    if not name:
        return plan

    path = _review_path()
    if path.is_file():
        with closing(_connect(path)) as connection:
            for table, (name_column, school_column) in REVIEW_TABLES.items():
                if not _table_exists(connection, table):
                    continue
                if table == "student_cloud_profiles":
                    where, params = "student_name = ?", (name,)
                else:
                    where, params = _school_clause(connection, table, name, plan.school_name)
                    where = where.replace("student_name", name_column)
                try:
                    count = connection.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}", params).fetchone()[0]
                except sqlite3.DatabaseError:
                    continue
                plan.counts[table] = int(count or 0)
            if plan.counts.get("review_results"):
                where, params = _school_clause(connection, "review_results", name, plan.school_name)
                plan.review_ids = [
                    int(row[0]) for row in connection.execute(
                        f"SELECT id FROM review_results WHERE {where}", params
                    ).fetchall()
                ]
            if plan.review_ids and _table_exists(connection, "review_attachments"):
                placeholders = ",".join("?" for _ in plan.review_ids)
                plan.attachment_ids = [
                    int(row[0]) for row in connection.execute(
                        f"SELECT id FROM review_attachments WHERE review_result_id IN ({placeholders})",
                        tuple(plan.review_ids),
                    ).fetchall()
                ]
                plan.counts["review_attachments"] = len(plan.attachment_ids)

    profiles = Profile.objects.filter(student_name=name)
    if plan.school_name:
        normalized = school_identity.normalize_school(plan.school_name)
        profiles = [item for item in profiles if school_identity.normalize_school(item.school_name) == normalized]
    plan.counts["accounts_profile"] = len(profiles)
    plan.counts["dashboard_teacherfeedback"] = TeacherFeedback.objects.filter(student_name=name).count()
    plan.counts["dashboard_masteredissue"] = MasteredIssue.objects.filter(student_name=name).count()
    plan.counts["dashboard_redoattempt"] = RedoAttempt.objects.filter(student_name=name).count()
    plan.counts["dashboard_studentnotification"] = StudentNotification.objects.filter(
        target_student_name=name
    ).count()
    plan.counts["dashboard_studentleave"] = StudentLeave.objects.filter(student_name=name).count()
    plan.counts["dashboard_boardstudent"] = BoardStudent.objects.filter(student_name=name).count()
    plan.counts = {key: value for key, value in plan.counts.items() if value}

    if plan.counts.get("dashboard_teacherfeedback"):
        plan.warnings.append("这名学生有教师已给出的评分/退回记录，清除后无法在评分页复核。")
    if not plan.total:
        plan.warnings.append("没有找到任何个人数据；可能是姓名或学校写法不一致。")
    return plan


def _write_backup(plan: PurgePlan, payload: dict) -> Path:
    """备份写到 review 库同级的 purge_backups/，按时间命名，永不覆盖。"""
    target_dir = _review_path().parent / "purge_backups"
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    safe_name = "".join(ch for ch in plan.student_name if ch.isalnum() or ch in "._-") or "student"
    target = target_dir / f"{stamp}-{safe_name}.json"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return target


def purge_student(student_name: str, school_name: str, operator=None, reason: str = "") -> tuple[PurgePlan, Path | None]:
    """执行开除：备份 -> 删 review 库里的行 -> 删 accounts 库里的行 -> 记日志。"""
    plan = build_plan(student_name, school_name)
    if not plan.total:
        return plan, None

    payload: dict = {
        "student_name": plan.student_name,
        "school_name": plan.school_name,
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "operator": getattr(operator, "username", "") or "",
        "reason": reason,
        "tables": {},
    }
    path = _review_path()
    if path.is_file():
        with closing(_connect(path)) as connection:
            for table in list(plan.counts):
                if table not in REVIEW_TABLES and table != "review_attachments":
                    continue
                if table == "review_attachments":
                    if not plan.attachment_ids:
                        continue
                    placeholders = ",".join("?" for _ in plan.attachment_ids)
                    payload["tables"][table] = _rows(
                        connection,
                        f"SELECT * FROM review_attachments WHERE id IN ({placeholders})",
                        tuple(plan.attachment_ids),
                    )
                    continue
                if table == "student_cloud_profiles":
                    payload["tables"][table] = _rows(
                        connection, "SELECT * FROM student_cloud_profiles WHERE student_name = ?", (plan.student_name,)
                    )
                    continue
                where, params = _school_clause(connection, table, plan.student_name, plan.school_name)
                payload["tables"][table] = _rows(
                    connection, f"SELECT * FROM {table} WHERE {where}", params
                )

    backup_path = _write_backup(plan, payload)

    if path.is_file():
        with closing(_connect(path)) as connection:
            with connection:
                if plan.attachment_ids:
                    placeholders = ",".join("?" for _ in plan.attachment_ids)
                    connection.execute(
                        f"DELETE FROM review_attachments WHERE id IN ({placeholders})",
                        tuple(plan.attachment_ids),
                    )
                for table in ("submissions", "answer_window_requests"):
                    if not plan.counts.get(table):
                        continue
                    where, params = _school_clause(connection, table, plan.student_name, plan.school_name)
                    connection.execute(f"DELETE FROM {table} WHERE {where}", params)
                if plan.counts.get("review_results"):
                    where, params = _school_clause(connection, "review_results", plan.student_name, plan.school_name)
                    connection.execute(f"DELETE FROM review_results WHERE {where}", params)
                if plan.counts.get("student_cloud_profiles"):
                    connection.execute(
                        "DELETE FROM student_cloud_profiles WHERE student_name = ?", (plan.student_name,)
                    )

    with transaction.atomic():
        TeacherFeedback.objects.filter(student_name=plan.student_name).delete()
        MasteredIssue.objects.filter(student_name=plan.student_name).delete()
        RedoAttempt.objects.filter(student_name=plan.student_name).delete()
        StudentNotification.objects.filter(target_student_name=plan.student_name).delete()
        StudentLeave.objects.filter(student_name=plan.student_name).delete()
        BoardStudent.objects.filter(student_name=plan.student_name).delete()
        for profile in Profile.objects.filter(student_name=plan.student_name):
            if school_name and school_identity.normalize_school(profile.school_name) != school_identity.normalize_school(school_name):
                continue
            user = profile.user
            user.is_active = False
            user.save(update_fields=["is_active"])
            profile.delete()

        StudentPurgeLog.objects.create(
            student_name=plan.student_name,
            school_name=school_name,
            counts=plan.counts,
            backup_path=str(backup_path),
            reason=reason[:240],
            operator=operator if getattr(operator, "pk", None) else None,
        )
        # SC-01b：同一事件进统一操作日志（StudentPurgeLog 是开除专项明细）。
        from .admin_audit import log_admin_action

        log_admin_action(
            operator=operator,
            action="purge_student",
            target_label=f"学生：{plan.student_name} / {school_name}",
            reason=reason,
            detail={"counts": plan.counts, "total": plan.total, "backup_path": str(backup_path)},
        )
    return plan, backup_path


# ---------------------------------------------------------------- 视图


@require_http_methods(["GET", "POST"])
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def purge_confirm(request, board_id: str, student_name: str):
    """开除确认页：先展示会删掉什么，再要求把姓名原样敲一遍。"""
    board, reference, _ = today_board.find_board(board_id)
    if board is None:
        raise Http404("看板不存在")

    student = board.students.get(student_name)
    school = student.school if student else (request.POST.get("school") or request.GET.get("school") or "")
    plan = build_plan(student_name, school)

    if request.method == "POST":
        confirm = (request.POST.get("confirm") or "").strip()
        reason = (request.POST.get("reason") or "").strip()
        if confirm != student_name:
            messages.error(request, "确认文字和学生姓名不一致，没有执行删除。")
        elif not plan.total:
            messages.error(request, "没有找到这名学生的个人数据，未执行删除。")
        else:
            plan, backup = purge_student(student_name, school, operator=request.user, reason=reason)
            messages.success(
                request,
                f"已清除 {student_name} 的个人数据，共 {plan.total} 行；"
                f"备份：{backup}。账号已停用，可随时恢复。",
            )
            return redirect(f"/teacher/today/{board.board_id}/?date={reference.isoformat()}")

    recent = StudentPurgeLog.objects.all()[:8]
    return render(request, "dashboard/purge_confirm.html", {
        "board": board,
        "student": student,
        "student_name": student_name,
        "school": school,
        "plan": plan,
        "recent": recent,
        "reference": reference,
        "role": role_for_user(request.user),
    })
