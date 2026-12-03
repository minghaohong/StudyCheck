# -*- coding: utf-8 -*-
"""逾期扫描：把到期的进行中认领按 SC-31 口径翻为已完成（逾期完成）/已逾期。

只调 ``dashboard.library_claims.overdue_sweep``，不进认领接口。
用法（在 ``02_后端/homework_web`` 下跑）：

    python manage.py library_overdue_sweep
    python manage.py library_overdue_sweep --dry-run   # 只打印，不写库
"""
from __future__ import annotations

from django.core.management.base import BaseCommand
from django.utils import timezone

from dashboard.library_claims import overdue_sweep


class Command(BaseCommand):
    help = "扫描到期的进行中认领，按 SC-31 口径翻为已完成（逾期完成）/已逾期。"

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="只打印将要翻转的数量，不写库。",
        )

    def handle(self, *args, **options):
        result = overdue_sweep(now=timezone.now(), dry_run=options["dry_run"])
        self.stdout.write(
            "checked=%(checked)d completed=%(completed)d overdue=%(overdue)d errors=%(errors)d"
            % {
                "checked": result["checked"],
                "completed": result["completed"],
                "overdue": result["overdue"],
                "errors": len(result["errors"]),
            }
        )
        for error in result["errors"]:
            self.stderr.write("sweep error %(claim_id)s: %(error)s" % error)
