# -*- coding: utf-8 -*-
"""M5 SC-04b：telemetry 后台注册（只读查看，供研发查指纹与日志包）。"""

from django.contrib import admin

from .models import ClientEvent, EventFingerprint, LogPackage


@admin.register(ClientEvent)
class ClientEventAdmin(admin.ModelAdmin):
    list_display = ("event_type", "fingerprint", "machine_id", "student_id", "app_version", "created_at")
    list_filter = ("event_type", "app_version")
    search_fields = ("fingerprint", "machine_id", "student_id", "dedup_key")
    readonly_fields = ("created_at",)


@admin.register(EventFingerprint)
class EventFingerprintAdmin(admin.ModelAdmin):
    list_display = ("fingerprint", "event_type", "count", "first_seen", "last_seen")
    list_filter = ("event_type",)
    search_fields = ("fingerprint",)


@admin.register(LogPackage)
class LogPackageAdmin(admin.ModelAdmin):
    list_display = ("package_id", "filename", "size_bytes", "machine_id", "created_at")
    search_fields = ("package_id", "machine_id", "student_id")
    readonly_fields = ("created_at",)
