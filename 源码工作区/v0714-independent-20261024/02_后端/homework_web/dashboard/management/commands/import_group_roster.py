"""导入群成员名单 CSV（prof-batch2 第 7 项）。

CSV 列：学校、姓名、群名（必填），来源、发言证据（可选）。
同一名字在不同学校算两个人；同群同校同名重复行只留一条。
"""

from __future__ import annotations

import csv
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from ...models import GroupRoster


class Command(BaseCommand):
    help = "导入群成员名单 CSV（列：学校、姓名、群名、来源、发言证据）。"

    def add_arguments(self, parser):
        parser.add_argument("csv_path", help="CSV 文件路径")
        parser.add_argument("--group", default="", help="缺群名列时默认填的群名")
        parser.add_argument("--dry-run", action="store_true", help="只校验不写入")

    def handle(self, *args, **options):
        path = Path(options["csv_path"])
        if not path.exists():
            raise CommandError(f"文件不存在：{path}")
        rows = []
        errors = []
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            for lineno, row in enumerate(reader, start=2):
                school = str(row.get("学校") or "").strip()
                name = str(row.get("姓名") or "").strip()
                group = str(row.get("群名") or options["group"] or "").strip()
                if not school or not name or not group:
                    errors.append(f"第 {lineno} 行：学校/姓名/群名必填（缺：{row}）")
                    continue
                rows.append({
                    "group_name": group,
                    "school_name": school,
                    "student_name": name,
                    "source": str(row.get("来源") or "").strip(),
                    "spoken_evidence": str(row.get("发言证据") or "").strip(),
                })
        if errors:
            for error in errors:
                self.stderr.write(error)
            raise CommandError(f"校验失败：{len(errors)} 行有问题，未写入。")
        if options["dry_run"]:
            self.stdout.write(f"干跑：{len(rows)} 行有效，{len(set((r['group_name'], r['school_name'], r['student_name']) for r in rows))} 条不重复。")
            return
        created = 0
        for row in rows:
            _, is_new = GroupRoster.objects.update_or_create(
                group_name=row["group_name"], school_name=row["school_name"],
                student_name=row["student_name"],
                defaults={"source": row["source"], "spoken_evidence": row["spoken_evidence"]},
            )
            created += 1 if is_new else 0
        self.stdout.write(f"已导入：{len(rows)} 行，其中新增 {created} 条。")
