from django.contrib import admin

from .models import Profile


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = ("student_name", "school_name", "role", "user")
    list_filter = ("role", "school_name")
    search_fields = ("student_name", "school_name", "user__username")
    list_select_related = ("user",)
