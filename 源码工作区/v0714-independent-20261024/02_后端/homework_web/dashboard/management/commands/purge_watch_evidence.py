# -*- coding: utf-8 -*-
"""摄像头监测留存清理（0.15.0 C 轨）：删过期照片（文件 + 索引行）。

每天跑一次（部署清单里写死检查项；清理漏跑会涨盘）：
    python manage.py purge_watch_evidence
    python manage.py purge_watch_evidence --dry-run
    python manage.py purge_watch_evidence --retention-days 30

只做入口：清理逻辑复用 receiver/watch_evidence.py 的 purge_expired，
有争议被老师标记“保留”（retained=1）的照片跳过，不删。
"""
from __future__ import annotations

from django.core.management.base import BaseCommand

from dashboard import watch_review


class Command(BaseCommand):
    help = "删除超过留存期的监测照片（文件 + 索引行）；retained=1 的争议照片跳过。"

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="只统计，不删除")
        parser.add_argument("--retention-days", type=int, default=None,
                            help="留存天数（默认读监测配置）")

    def handle(self, *args, **options):
        we = watch_review._watch_module()
        data_dir = watch_review.data_dir()
        if options["dry_run"]:
            # 干跑：用 retention_days=0 之外的办法——先数过期行，不调 purge。
            import time
            from datetime import datetime, timezone
            config = we.load_config(data_dir)
            days = options["retention_days"] or int(config.get("retention_days") or 90)
            cutoff = datetime.fromtimestamp(time.time() - days * 86400, tz=timezone.utc)
            rows = we.list_evidence(watch_review.evidence_db_path(), limit=1000)
            expired = [r for r in rows if not r["retained"] and r["captured_at"] < cutoff.isoformat()]
            self.stdout.write(f"过期照片 {len(expired)} 张（留存 {days} 天），未删除。")
            return
        result = we.purge_expired(data_dir=data_dir, retention_days=options["retention_days"])
        self.stdout.write(
            f"已删照片文件 {result['deleted_files']} 个、索引行 {result['deleted_rows']} 行，"
            f"争议保留跳过 {result['kept_retained']} 张。")
