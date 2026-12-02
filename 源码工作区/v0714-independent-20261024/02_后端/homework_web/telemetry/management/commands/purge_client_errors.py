# -*- coding: utf-8 -*-
"""M5 SC-04b：清理超过保留期的客户端错误数据。

默认保留 90 天（TELEMETRY_RETENTION_DAYS）：删 ClientEvent、其指纹
聚合行（按 last_seen）、日志包（含磁盘文件）。
只做删除，不动现行数据；生产上跑之前先在备份库上试 --dry-run。
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from telemetry.models import ClientEvent, EventFingerprint, LogPackage


class Command(BaseCommand):
    help = "删除超过保留期（默认 90 天）的客户端错误事件、指纹聚合与日志包。"

    def add_arguments(self, parser):
        parser.add_argument(
            "--days",
            type=int,
            default=None,
            help="保留天数（默认 settings.TELEMETRY_RETENTION_DAYS，90）。",
        )
        parser.add_argument("--dry-run", action="store_true", help="只统计，不删除。")

    def handle(self, *args, **options):
        days = options["days"] if options["days"] is not None else int(
            getattr(settings, "TELEMETRY_RETENTION_DAYS", 90)
        )
        cutoff = timezone.now() - timedelta(days=days)
        dry_run = options["dry_run"]

        old_events = ClientEvent.objects.filter(created_at__lt=cutoff)
        old_fingerprints = EventFingerprint.objects.filter(last_seen__lt=cutoff)
        old_packages = LogPackage.objects.filter(created_at__lt=cutoff)
        counts = {
            "events": old_events.count(),
            "fingerprints": old_fingerprints.count(),
            "log_packages": old_packages.count(),
        }
        self.stdout.write(
            f"保留期 {days} 天，截止 {cutoff:%Y-%m-%d %H:%M}："
            f"事件 {counts['events']} 条、指纹 {counts['fingerprints']} 个、"
            f"日志包 {counts['log_packages']} 个"
            + ("（dry-run，未删除）" if dry_run else "")
        )
        if dry_run:
            return
        files_removed = 0
        for package in old_packages:
            path = Path(package.storage_path)
            try:
                if path.is_file():
                    path.unlink()
                    files_removed += 1
            except OSError as exc:
                self.stderr.write(f"删日志包文件失败 {package.package_id}: {exc}")
        deleted_events, _ = old_events.delete()
        deleted_fingerprints, _ = old_fingerprints.delete()
        deleted_packages, _ = old_packages.delete()
        self.stdout.write(
            f"已删：事件 {deleted_events} 条、指纹 {deleted_fingerprints} 个、"
            f"日志包 {deleted_packages} 个（文件 {files_removed} 个）。"
        )
