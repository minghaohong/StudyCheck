"""离群比对（prof-batch2 第 7 项）。

输出三张表（只列候选、不删人，候选表上不加“一键删除”）：
(a) 在谱系不在群名单 = 离群候选；
(b) 在群名单不在谱系 = 未登记；
(c) 两边都在但 >14 天未动 = 提醒候选。
每行附证据：最后动态、剩余集数、有无群发言记录。
"""

from __future__ import annotations

import json
from datetime import date

from django.conf import settings
from django.core.management.base import BaseCommand

from ...models import GroupRoster
from ...personal_lineage import _load_manifest
from ...reminders import INACTIVITY_DAYS, last_activity_for
from ...review_repository import _readonly_connection
from ...course_lineage import summarize_student_lineage


def _review_columns(connection, wanted: list[str]) -> str:
    """老库可能缺 extra_json/created_at 等列：只选实际存在的列，缺的补空串。"""
    existing = {str(row["name"]) for row in connection.execute("PRAGMA table_info(review_results)")}
    return ", ".join(
        name if name in existing else f"'' AS {name}" for name in wanted
    )


class Command(BaseCommand):
    help = "群名单 vs 谱系离群比对，输出三张候选表（只列候选、不删人）。"

    def add_arguments(self, parser):
        parser.add_argument("--group", default="", help="只比对指定群名")
        parser.add_argument("--output", default="", help="写 JSON 文件（默认只打印摘要）")

    def handle(self, *args, **options):
        manifest = _load_manifest()
        if manifest is None:
            self.stderr.write("谱系文件不可用。")
            return
        students = manifest["students"]
        roster_qs = GroupRoster.objects.all()
        if options["group"]:
            roster_qs = roster_qs.filter(group_name=options["group"])
        # exited 的行不参与比对：退群/退课的人不进离群候选,也不占"在群不在日报"名额。
        roster = {(str(row.school_name).strip(), str(row.student_name).strip()): row
                  for row in roster_qs if str(row.status) != "exited"}
        # prof-20261208 item 27: exited 行被上面滤出 roster 映射后，谱系循环里
        # row is None 会误进 departed。单独记下 exited 键，departed/stale 分支再拦。
        exited_keys = {(str(row.school_name).strip(), str(row.student_name).strip())
                       for row in roster_qs if str(row.status) == "exited"}
        with _readonly_connection(settings.REVIEW_DATABASE_PATH) as connection:
            columns = _review_columns(connection, [
                "student_name", "school_name", "assignment_name", "learning_day_key",
                "checked_at", "updated_at", "created_at", "extra_json",
            ])
            review_rows = [dict(row) for row in connection.execute(
                f"SELECT {columns} FROM review_results"
            ).fetchall()]
        heartbeat: dict = {}
        today = date.today()
        lineage_keys = set()
        departed, unregistered, stale, inactive_30d = [], [], [], []
        for student in students:
            school = str(student.get("school") or "").strip()
            name = str(student.get("name") or "").strip()
            lineage_keys.add((school, name))
            summary = summarize_student_lineage(
                student, {"progress": {"courses": {}}}, review_rows)
            last = last_activity_for(student, review_rows, heartbeat)
            days = (today - last.date()).days if last is not None else None
            row = roster.get((school, name))
            evidence = {
                "school": school, "name": name,
                "group": str(student.get("group") or "").strip(),
                "remaining": summary["remaining_video_count"],
                "target": summary["target_video_count"],
                "last_activity": last.strftime("%Y-%m-%d %H:%M:%S") if last else None,
                "days_inactive": days,
                "spoken_evidence": row.spoken_evidence if row else "",
                "in_group": row.group_name if row else "",
            }
            # prof-20261208 item 27: 已退出成员不进离群/提醒候选，只进下面的
            # inactive_30d 移出候选（报老师逐人确认，永不自动删）。
            if (school, name) in exited_keys:
                pass
            elif row is None:
                departed.append(evidence)
            elif days is not None and days > INACTIVITY_DAYS:
                stale.append(evidence)
            if days is not None and days > 30:
                # 30 天无动态 = 移出候选:只报老师逐人确认,永不自动删。
                inactive_30d.append(evidence)
        for (school, name), row in roster.items():
            if (school, name) not in lineage_keys:
                unregistered.append({
                    "school": school, "name": name, "group": row.group_name,
                    "remaining": None, "target": None,
                    "last_activity": None, "days_inactive": None,
                    "spoken_evidence": row.spoken_evidence, "in_group": row.group_name,
                })
        result = {"departed_candidates": departed, "unregistered": unregistered,
                  "stale_candidates": stale,
                  "inactive_30d_candidates": inactive_30d}
        self.stdout.write(
            f"离群候选 {len(departed)} 人，未登记 {len(unregistered)} 人，"
            f"提醒候选 {len(stale)} 人，30 天无动态 {len(inactive_30d)} 人。")
        if options["output"]:
            from pathlib import Path
            Path(options["output"]).write_text(
                json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            self.stdout.write(f"已写 {options['output']}")
