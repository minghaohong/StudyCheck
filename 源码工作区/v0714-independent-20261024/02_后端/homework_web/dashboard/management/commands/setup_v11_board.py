# -*- coding: utf-8 -*-
"""建今日看板的正式作业：V11 第 1 周（自由安排）+ 13 人真实名单。

一条命令把三件事做完，可重复执行（幂等）：

1. 把 V11 自由安排这块看板标成「正式作业」；
2. 用老师手上那份真实名单（13 人）当应交分母，其余全部标成测试作业并归档；
3. 把吕雨书 10-28 的国护登记成请假，避免她被算成未交。

用法::

    python manage.py setup_v11_board
    python manage.py setup_v11_board --date 2026-10-28
    python manage.py setup_v11_board --roster "张三,李四" --dry-run
"""

from __future__ import annotations

from datetime import date as date_cls

from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import Profile
from dashboard import school_identity, today_board
from dashboard.models import BoardSetting, BoardStudent, StudentLeave

# 老师 2026-10-28 21:45 在群里点的名单（含请假与异常备注）。
DEFAULT_ROSTER = [
    ("梁培杰", ""),
    ("龙静怡", ""),
    ("许炜昊", ""),
    ("李洁梅", ""),
    ("张智文", ""),
    ("郭良玺", ""),
    ("吕雨书", "请假/国护"),
    ("樊浩轩", ""),
    ("吴奕枫", ""),
    ("廖晓熙", ""),
    ("李宇航", ""),
    ("萧诗琪", "中转站问题，需要中转站负责人处理"),
    ("梁文铨", ""),
]

# 已知的请假登记：姓名、类型、说明。国护 = 国旗护卫队值勤。
DEFAULT_LEAVES = [
    ("吕雨书", StudentLeave.Kind.GUARD, "国护"),
]


class Command(BaseCommand):
    help = "建立 V11 第 1 周正式作业看板与 13 人真实名单，并把其余测试作业归档。"

    def add_arguments(self, parser):
        parser.add_argument("--date", default="", help="看板日期（YYYY-MM-DD），默认今天")
        parser.add_argument("--roster", default="", help="自定义名单，逗号分隔；留空用内置 13 人名单")
        parser.add_argument("--dry-run", action="store_true", help="只打印将要做的改动，不写库")

    def handle(self, *args, **options):
        target = date_cls.fromisoformat(options["date"]) if options["date"] else timezone.localdate()
        dry = options["dry_run"]

        boards, dates, fallback = today_board.collect_boards(target)
        if not boards:
            self.stderr.write("没有找到任何看板数据（review_results 里没有记录）。")
            return

        formal = None
        for board in boards:
            lowered = board.title.casefold()
            if "v11" in lowered and "自由安排" in board.title:
                formal = board
                break
        if formal is None:
            self.stderr.write("没找到 V11 自由安排这块看板，请先在学生端产生一次提交。")
            self.stdout.write("现有看板：")
            for board in boards[:20]:
                self.stdout.write(f"  - {board.title} / {board.day_key} / 提交 {board.submitted} 人")
            return

        roster = [(name, "") for name in options["roster"].replace("，", ",").split(",") if name.strip()] \
            if options["roster"] else DEFAULT_ROSTER

        resolved: list[tuple[str, str, str]] = []
        for name, note in roster:
            student = formal.students.get(name)
            school = student.school if student and student.school else ""
            if not school:
                profile = Profile.objects.filter(role=Profile.Role.STUDENT, student_name=name).first()
                school = profile.school_name if profile else ""
            resolved.append((name, school, note))

        submitted_in_roster = sum(
            1 for name, _, _ in resolved
            if name in formal.students and formal.students[name].submitted_at
        )
        self.stdout.write(f"看板：{formal.title} / {formal.day_key or '未标学习日'}")
        self.stdout.write(f"名单：{len(resolved)} 人，其中名单内已提交 {submitted_in_roster} 人")
        self.stdout.write("")

        if not dry:
            setting, _ = BoardSetting.objects.update_or_create(
                board_key=formal.key,
                defaults={
                    "board_label": formal.title,
                    "kind": BoardSetting.Kind.FORMAL,
                    "archived": False,
                    "note": "第 1 周自由安排，正式作业；名单见 BoardStudent",
                },
            )
            for name, school, note in resolved:
                BoardStudent.objects.update_or_create(
                    board_key=formal.key,
                    student_name=name,
                    defaults={"school_name": school, "is_active": True, "note": note[:240]},
                )
            for name, kind, reason in DEFAULT_LEAVES:
                school = next((item[1] for item in resolved if item[0] == name), "")
                StudentLeave.objects.update_or_create(
                    school_name=school,
                    student_name=name,
                    leave_date=target,
                    defaults={"kind": kind, "reason": reason},
                )

        for name, school, note in resolved:
            mark = "已提交" if name in formal.students and formal.students[name].submitted_at else "未提交"
            extra = f" · {note}" if note else ""
            self.stdout.write(f"  {'✓' if mark == '已提交' else '×'} {name:<6} {school or '学校未知':<12} {mark}{extra}")

        others = [board for board in boards if board.key != formal.key]
        self.stdout.write("")
        self.stdout.write(f"其余 {len(others)} 块看板归档为测试作业：")
        for board in others[:40]:
            self.stdout.write(f"  - {board.title[:46]:<48} {board.day_key or '-':<8} 提交 {board.submitted} 人")
            if not dry:
                BoardSetting.objects.update_or_create(
                    board_key=board.key,
                    defaults={
                        "board_label": board.title,
                        "kind": BoardSetting.Kind.TEST,
                        "archived": True,
                        "note": "自动归档：非 V11 正式作业",
                    },
                )

        if dry:
            self.stdout.write(self.style.WARNING("\n--dry-run：没有写入任何数据。"))
        else:
            self.stdout.write(self.style.SUCCESS(
                f"\n完成。正式作业 1 块（应交 {len(resolved)} 人），测试作业归档 {len(others)} 块。"
            ))
