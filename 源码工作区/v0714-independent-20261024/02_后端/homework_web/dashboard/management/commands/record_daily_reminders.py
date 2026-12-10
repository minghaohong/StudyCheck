"""每日提醒发送记录（prof-20261208 I09）。

每天 21:30 日报生成前跑一次：现算提醒名单，为每人写一条 due 行
（应发，get_or_create 按 学校/姓名/类型/数据日期 去重）。
学生打开横幅时 student_reminders 再写 shown 行，被 24h 抑制时写
suppressed 行。日报 reminders_today 从 ReminderSendLog 按日统计。
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from ...models import ReminderSendLog
from ...personal_lineage import _load_manifest
from ...reminders import compute_reminders
from ...review_repository import _readonly_connection
from ...views.reminder_views import _heartbeat_last_by_student_id


class Command(BaseCommand):
    help = "现算提醒名单，写当日 due 行到 ReminderSendLog（供日报统计）。"

    def add_arguments(self, parser):
        parser.add_argument("--date", default="", help="数据日期 YYYY-MM-DD，默认今天")

    def handle(self, *args, **options):
        data_date = date.fromisoformat(options["date"]) if options["date"] else timezone.localdate()
        manifest = _load_manifest()
        if manifest is None:
            self.stderr.write("谱系文件不可用。")
            return
        with _readonly_connection(settings.REVIEW_DATABASE_PATH) as connection:
            existing = {str(row["name"]) for row in connection.execute("PRAGMA table_info(review_results)")}
            wanted = ["student_name", "school_name", "assignment_name", "learning_day_key",
                      "checked_at", "updated_at", "created_at", "extra_json"]
            columns = ", ".join(
                name if name in existing else f"'' AS {name}" for name in wanted)
            review_rows = [dict(row) for row in connection.execute(
                f"SELECT {columns} FROM review_results"
            ).fetchall()]
        learning_db = Path(settings.REVIEW_DATABASE_PATH).parent / "learning_sessions.db"
        heartbeat = _heartbeat_last_by_student_id(learning_db)
        reminders = compute_reminders(manifest["students"], review_rows, heartbeat, data_date)
        created = 0
        for item in reminders:
            _, is_new = ReminderSendLog.objects.get_or_create(
                school_name=item["school"], student_name=item["name"],
                reminder_kind=item["kind"], data_date=data_date,
                status=ReminderSendLog.Status.DUE,
                defaults={"message": item["message"]},
            )
            created += int(is_new)
        self.stdout.write(f"{data_date.isoformat()} 提醒 due {len(reminders)} 条，新增 {created} 条。")
