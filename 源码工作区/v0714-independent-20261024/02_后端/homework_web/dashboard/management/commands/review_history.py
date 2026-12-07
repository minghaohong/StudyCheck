"""按（作业、天、版本）查评审历史（prof-batch2 附 A）。

历史存在接收端 review_results.db 的 review_history 表里（重提交时旧版
评审行先归档再更新当前行）。本命令只读，不写库。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "按作业/天/版本查评审历史（只读，读接收端 review_history 表）。"

    def add_arguments(self, parser):
        parser.add_argument("--assignment", required=True, help="作业名或 assignment_key")
        parser.add_argument("--day", default="", help="学习日 key（如 day01）")
        parser.add_argument("--student", default="", help="学生姓名")
        parser.add_argument("--version", type=int, default=0, help="只看某一版（0=全部）")

    def handle(self, *args, **options):
        review_db = Path(settings.REVIEW_DATABASE_PATH)
        if not review_db.exists():
            raise CommandError(f"评审库不存在：{review_db}")
        conn = sqlite3.connect(f"file:{review_db}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            has_history = conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='review_history'"
            ).fetchone()[0] > 0
            if not has_history:
                self.stdout.write("review_history 表还不存在（老库未跑过新版接收端 init_db）。")
                return
            sql = ("SELECT review_result_id, school_name, assignment_name, learning_day_key,"
                   " student_name, checked_at, score, max_score, content_sha256, version,"
                   " upload_id, archived_at FROM review_history"
                   " WHERE (assignment_name = ? OR assignment_key = ?)")
            params: list = [options["assignment"], options["assignment"]]
            if options["day"]:
                sql += " AND learning_day_key = ?"
                params.append(options["day"])
            if options["student"]:
                sql += " AND student_name = ?"
                params.append(options["student"])
            if options["version"]:
                sql += " AND version = ?"
                params.append(options["version"])
            sql += " ORDER BY version DESC, archived_at DESC"
            rows = conn.execute(sql, params).fetchall()
        except sqlite3.Error as error:
            raise CommandError(f"查询失败：{error}") from error
        finally:
            conn.close()
        if not rows:
            self.stdout.write("没有匹配的历史记录。")
            return
        for row in rows:
            self.stdout.write(
                f"v{row['version']} {row['school_name']} {row['student_name']} "
                f"{row['assignment_name']} {row['learning_day_key']} "
                f"score={row['score']}/{row['max_score']} "
                f"checked_at={row['checked_at']} archived_at={row['archived_at']} "
                f"sha={str(row['content_sha256'] or '')[:12]}")
        self.stdout.write(f"共 {len(rows)} 条历史记录。")
