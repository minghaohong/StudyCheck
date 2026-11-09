from django.contrib import admin

from .models import (
    AuditEvent,
    CodexRunnerToken,
    MemberProfile,
    ModuleVersionSummary,
    OneTimePassword,
    RollbackRequest,
    SubmissionRecord,
    TestReportLink,
    TestTask,
)


@admin.register(MemberProfile)
class MemberProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "display_name", "roles", "status", "must_change_password")
    list_filter = ("status",)
    search_fields = ("user__username", "display_name")


@admin.register(SubmissionRecord)
class SubmissionRecordAdmin(admin.ModelAdmin):
    list_display = ("submission_id", "module_id", "author", "status", "received_at")
    list_filter = ("module_id", "status")
    search_fields = ("submission_id", "author")


@admin.register(TestReportLink)
class TestReportLinkAdmin(admin.ModelAdmin):
    list_display = ("report_id", "submission", "gate_result", "created_at")


@admin.register(ModuleVersionSummary)
class ModuleVersionSummaryAdmin(admin.ModelAdmin):
    list_display = ("module_id", "version", "status", "published_at")


@admin.register(TestTask)
class TestTaskAdmin(admin.ModelAdmin):
    list_display = ("task_id", "action", "event_id", "status", "requested_by", "created_at")
    list_filter = ("action", "status")


@admin.register(RollbackRequest)
class RollbackRequestAdmin(admin.ModelAdmin):
    list_display = ("module_id", "target_version", "requester", "status", "created_at")


@admin.register(AuditEvent)
class AuditEventAdmin(admin.ModelAdmin):
    list_display = ("actor", "action", "target", "result", "request_time")
    list_filter = ("action",)
    readonly_fields = [field.name for field in AuditEvent._meta.fields]


@admin.register(OneTimePassword)
class OneTimePasswordAdmin(admin.ModelAdmin):
    list_display = ("user", "expires_at", "used_at", "created_at")


@admin.register(CodexRunnerToken)
class CodexRunnerTokenAdmin(admin.ModelAdmin):
    list_display = ("name", "active", "last_used_at", "created_at")
    readonly_fields = ("token_hash", "created_at", "last_used_at")
