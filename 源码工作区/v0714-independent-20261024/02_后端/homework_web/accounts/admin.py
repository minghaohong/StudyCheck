from django.contrib import admin

from .models import ActivationCode, DeviceToken, LoginFailure, Profile


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = ("student_name", "school_name", "role", "user")
    list_filter = ("role", "school_name")
    search_fields = ("student_name", "school_name", "user__username")
    list_select_related = ("user",)


# M6(SC-05): 设备令牌与激活码只读摘要，原文永不进后台展示。
@admin.register(DeviceToken)
class DeviceTokenAdmin(admin.ModelAdmin):
    list_display = ("user", "device_id", "auth_mode", "created_at", "last_used_at", "revoked_at")
    list_filter = ("auth_mode", "revoked_at")
    search_fields = ("user__username", "device_id")
    readonly_fields = ("token_hash", "created_at", "last_used_at")


@admin.register(ActivationCode)
class ActivationCodeAdmin(admin.ModelAdmin):
    list_display = ("user", "created_by", "created_at", "expires_at", "used_at")
    list_filter = ("used_at",)
    search_fields = ("user__username",)
    readonly_fields = ("code_hash", "created_at", "used_at")


# SC-01b：登录失败记录只读展示，禁增禁删。
@admin.register(LoginFailure)
class LoginFailureAdmin(admin.ModelAdmin):
    list_display = ("username", "ip_address", "attempted_at")
    list_filter = ("attempted_at",)
    search_fields = ("username", "ip_address")
    readonly_fields = ("username", "ip_address", "attempted_at")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
