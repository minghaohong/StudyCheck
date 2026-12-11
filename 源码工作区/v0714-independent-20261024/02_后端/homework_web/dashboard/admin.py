from django.contrib import admin

from .models import AdminActionLog, WatchEvidenceAuditLog, WatchExemption


@admin.register(WatchEvidenceAuditLog)
class WatchEvidenceAuditLogAdmin(admin.ModelAdmin):
    list_display = ("action", "actor", "student_id", "session_id", "evidence_id", "created_at")
    list_filter = ("action",)
    search_fields = ("student_id", "session_id")
    readonly_fields = ("action", "actor", "student_id", "session_id", "evidence_id", "detail", "created_at")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(WatchExemption)
class WatchExemptionAdmin(admin.ModelAdmin):
    list_display = ("student_id", "school_name", "reason", "active", "created_by", "updated_at")
    list_filter = ("active",)
    search_fields = ("student_id", "school_name")


@admin.register(AdminActionLog)
class AdminActionLogAdmin(admin.ModelAdmin):
    list_display = ("action", "operator", "target_label", "created_at")
    list_filter = ("action", "created_at")
    search_fields = ("target_label", "operator__username", "reason")
    readonly_fields = ("action", "operator", "target_label", "reason", "detail", "ip_address", "created_at")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
