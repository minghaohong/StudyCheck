# -*- coding: utf-8 -*-
"""导出「今日作业评审包」——一份 AI 能直接读的 Markdown。

用法::

    python manage.py export_review_pack                     # 打到屏幕
    python manage.py export_review_pack --out 今日评审.md    # 写成文件
    python manage.py export_review_pack --date 2026-10-28 --show-test

输出内容：总览数字 + 每块正式作业的名单明细（已交/迟交/请假/未交 + 评分 +
学习进度）+ 判定口径说明。老师把这份 md 直接粘给任何 AI，AI 就能回答
「今天谁没交、谁迟交、谁请假、学习进度到哪」。
"""

from __future__ import annotations

from datetime import date as date_cls
from pathlib import Path

from django.core.management.base import BaseCommand

from dashboard import today_board


class Command(BaseCommand):
    help = "导出今日作业评审包（Markdown），供 AI 或老师直接阅读。"

    def add_arguments(self, parser):
        parser.add_argument("--date", default="", help="日期 YYYY-MM-DD，默认今天")
        parser.add_argument("--out", default="", help="输出文件路径；留空打印到屏幕")
        parser.add_argument("--show-test", action="store_true", help="包含已归档的测试作业清单")

    def handle(self, *args, **options):
        reference = date_cls.fromisoformat(options["date"]) if options["date"] else None
        text = today_board.render_pack(reference, include_test=options["show_test"])
        if options["out"]:
            target = Path(options["out"])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
            self.stdout.write(self.style.SUCCESS(f"已写入 {target}（{len(text)} 字符）"))
        else:
            self.stdout.write(text)
