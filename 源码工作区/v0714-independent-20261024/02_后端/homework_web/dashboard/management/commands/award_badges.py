# -*- coding: utf-8 -*-
"""徽章颁发：给学生颁发课程完成徽章与满分里程碑徽章（0.15.0 第一批 O2 新增）。

只调 ``dashboard.badges``，不进任何学生接口。判定是幂等的，重复跑不
重复发奖；历史补发与日常颁发走同一函数，补发只是 ``--source backfill``，
只插获奖记录，不改任何旧数据。

用法（在 ``02_后端/homework_web`` 下跑）：

    python manage.py award_badges --student 测试学生甲 --school 测试学校
    python manage.py award_badges --all            # 全部学生
    python manage.py award_badges --all --source backfill   # 历史已完成一次性补发
    python manage.py award_badges --all --dry-run  # 只打印，不写库

调度：与 ``library_overdue_sweep`` 同一条 cron 链路、紧随其后跑（ops 加
一行 cron 即可，本补丁不改服务器 cron）；逾期扫描先把到期的认领翻为
已完成，本命令随后把已完成翻成徽章。
"""
from __future__ import annotations

from django.core.management.base import BaseCommand

from dashboard.badges import award_badges_for_all, award_badges_for_student


class Command(BaseCommand):
    help = "颁发课程完成徽章与满分里程碑徽章（幂等；--all 扫全部学生）。"

    def add_arguments(self, parser):
        parser.add_argument("--student", dest="student_id", default="", help="只给这一个学生颁发（须配 --school）。")
        parser.add_argument("--school", dest="school_name", default="", help="学生学校。")
        parser.add_argument("--all", action="store_true", help="给全部学生颁发。")
        parser.add_argument(
            "--source",
            default="sweep",
            choices=("sweep", "backfill"),
            help="获奖记录来源标记：sweep（日常颁发）或 backfill（历史补发）。",
        )
        parser.add_argument("--dry-run", action="store_true", help="只打印将要颁发的数量，不写库。")

    def handle(self, *args, **options):
        source = options["source"]
        dry_run = bool(options["dry_run"])
        if options["all"]:
            result = award_badges_for_all(source=source, dry_run=dry_run)
            self.stdout.write(
                "students=%(students)d course_awarded=%(course_awarded)d "
                "milestone_awarded=%(milestone_awarded)d" % result
            )
            if dry_run:
                self.stdout.write("dry-run: 不写库，以上为将会颁发的数量。")
            return
        student_id = (options["student_id"] or "").strip()
        school_name = (options["school_name"] or "").strip()
        if not student_id or not school_name:
            self.stderr.write("须指定 --all，或同时指定 --student 与 --school。")
            raise SystemExit(2)
        result = award_badges_for_student(
            student_id=student_id, school_name=school_name, source=source,
            dry_run=dry_run,
        )
        self.stdout.write(
            "student=%(student_id)s course_awarded=%(course_awarded)d "
            "milestone_awarded=%(milestone_awarded)d" % result
        )
        if dry_run:
            self.stdout.write("dry-run: 不写库，以上为将会颁发的数量。")
