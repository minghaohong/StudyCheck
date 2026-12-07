"""按 video_key 反查集名（prof-batch2 附 B）。

读计时库 learning_sessions.db 的 video_key_map（只读）：video_key →
标题、URL、要求时长、assignment_key、学习日。查不到时列出未映射清单
里同 key 的心跳数，提示可能原因（老客户端未上报/URL 对不上）。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "按 video_key 反查集名（只读，读计时库 video_key_map）。"

    def add_arguments(self, parser):
        parser.add_argument("video_key", help="10 位 video_key（如 sha1(url)[:10]）")
        parser.add_argument("--list-unmapped", action="store_true", help="列出未映射 key 清单")

    def handle(self, *args, **options):
        learning_db = Path(settings.REVIEW_DATABASE_PATH).parent / "learning_sessions.db"
        if not learning_db.exists():
            raise CommandError(f"计时库不存在：{learning_db}")
        conn = sqlite3.connect(f"file:{learning_db}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            if options["list_unmapped"]:
                try:
                    rows = conn.execute(
                        "SELECT video_key, first_seen_at, last_seen_at, heartbeat_count"
                        " FROM unmapped_keys ORDER BY heartbeat_count DESC"
                    ).fetchall()
                except sqlite3.Error:
                    self.stdout.write("unmapped_keys 表还不存在。")
                    return
                if not rows:
                    self.stdout.write("未映射清单为空。")
                    return
                for row in rows:
                    self.stdout.write(
                        f"{row['video_key']} 心跳 {row['heartbeat_count']} 条 "
                        f"{row['first_seen_at']} ~ {row['last_seen_at']}")
                return
            row = conn.execute(
                "SELECT video_key, title, url, required_seconds, assignment_key,"
                " learning_day_key, first_seen_at, last_seen_at FROM video_key_map"
                " WHERE video_key = ?", (options["video_key"],)
            ).fetchone()
        except sqlite3.Error as error:
            raise CommandError(f"查询失败：{error}") from error
        finally:
            conn.close()
        if row is None:
            self.stdout.write(
                f"video_key {options['video_key']} 未在注册表里。"
                "可能原因：老客户端未上报、或 URL 拼写与 task_config 不一致。"
                "可用 --list-unmapped 看未映射清单。")
            return
        self.stdout.write(
            f"video_key={row['video_key']} 标题={row['title']} "
            f"要求时长={row['required_seconds']} 秒 作业={row['assignment_key']} "
            f"学习日={row['learning_day_key']}\nURL={row['url']}\n"
            f"首次见到 {row['first_seen_at']}，最后见到 {row['last_seen_at']}")
