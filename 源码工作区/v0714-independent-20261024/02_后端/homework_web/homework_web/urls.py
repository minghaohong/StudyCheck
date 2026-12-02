from django.contrib import admin
from django.urls import include, path

admin.site.site_header = "作业管理后台"
admin.site.site_title = "作业管理"
admin.site.index_title = "系统管理"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("accounts.urls")),
    path("", include("dashboard.urls")),
    path("", include("telemetry.urls")),  # M5 SC-04b 错误回传
    path("ops-test/", include("collab_console.urls")),
    # ==== doubao grade_statistics begin ====
    path("teacher/statistics/", include("grade_statistics.urls")),
    # ==== doubao grade_statistics end ====
]
