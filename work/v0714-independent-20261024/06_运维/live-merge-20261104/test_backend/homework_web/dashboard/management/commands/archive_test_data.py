# -*- coding: utf-8 -*-
"""把后台的测试作业归档，并留一份清单。

判定只看作业名（``测试``/``自检``/``联测``/``E2E``/``v0.5`` 之类），
确认的作业名直接归为正式作业。默认 **只打印清单不写库**，加 ``--apply`` 才生效：

    python manage.py archive_test_data                 # 看清单
    python manage.py archive_test_data --apply         # 写入归档
    python manage.py archive_test_data --apply --out 归档清单.md

``--apply`` 只写 ``dashboard_boardsetting`` 一张表，**不删任何提交或评审记录**。
学生端的记录、教师端的评分都能照常查，只是这些作业不再进今日看板的统计。
"""

from __future__ import annotations

from pathlib import Path

from django.core.management.base import BaseCommand

from dashboard import today_board
from dashboard.models import BoardSetting


class Command(BaseCommand):
    help = "扫描并归档测试作业（只写 BoardSetting，不动提交与评审数据）。"

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="真的写库；不加只打印")
        parser.add_argument("--out", default="", help="同时把清单写成 Markdown 文件")

    def handle(self, *args, **options):
        boards, dates, _ = today_board.collect_boards()
        if not boards:
            self.stderr.write("没有扫描到看板数据。")
            return

        lines = ["# 测试作业归档清单", "", "| 作业 | 学习日 | 性质 | 记录提交人数 | 涉及学校 | 处理 |", "| --- | --- | --- | --- | --- | --- |"]
        stats = {"formal": 0, "test": 0, "archived": 0, "kept": 0}

        for board in boards:
            kind = board.kind
            existing = board.setting
            formal = kind == BoardSetting.Kind.FORMAL
            action = "保持不变"
            if not formal and existing is not None and existing.archived:
                action = "已归档"
            elif not formal and options["apply"]:
                BoardSetting.objects.update_or_create(
                    board_key=board.key,
                    defaults={
                        "board_label": board.title,
                        "kind": BoardSetting.Kind.TEST,
                        "archived": True,
                        "note": "批量归档：作业名命中测试特征",
                    },
                )
                action = "已归档"
                stats["archived"] += 1
            elif not formal:
                action = "将归档"
            else:
                stats["kept"] += 1
            stats["formal" if formal else "test"] += 1
            lines.append("| " + " | ".join(str(cell).replace("|", "\\|") for cell in (
                board.title, board.day_label or board.day_key or "—",
                "正式作业" if formal else "测试作业",
                board.submitted, "、".join(board.schools) or "—", action,
            )) + " |")

        self.stdout.write(f"看板共 {len(boards)} 块：正式 {stats['formal']} 块，测试 {stats['test']} 块。")
        if options["apply"]:
            self.stdout.write(self.style.SUCCESS(f"已归档 {stats['archived']} 块测试作业；正式作业保持 {stats['kept']} 块。"))
        else:
            self.stdout.write(self.style.WARNING("未写库。加 --apply 生效。"))

        text = "\n".join(lines) + "\n"
        if options["out"]:
            target = Path(options["out"])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
            self.stdout.write(self.style.SUCCESS(f"清单已写入 {target}"))
        else:
            self.stdout.write("")
            self.stdout.write(text)
