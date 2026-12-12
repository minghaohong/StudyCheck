from django.urls import path, re_path

from . import admin_audit, analytics_bridge, analytics_source, deadlines, error_dashboard, group_admin, learning_dashboard_views, learning_record_views, md_library, on_time_dashboard, personal_lineage, progress, roster_progress, sc33_config, student_purge, telemetry_visibility, today_board, updates, views, watch_review, wechat_delivery
from . import difficulty_views
from .views import reminder_views

urlpatterns = [
    # Loopback-only source contract consumed by analytics v2.4.1.  Caddy does
    # not publish /internal/*; every request additionally requires a bearer token.
    path("internal/analytics-source/health", analytics_source.health),
    path("internal/analytics-source/v1/teacher/homework-analytics/options", analytics_source.options),
    path("internal/analytics-source/v1/courses/<path:course_id>/assignments/<str:assignment_id>", analytics_source.assignment_context),
    path("internal/analytics-source/v1/courses/<path:course_id>/students", analytics_source.students),
    path("internal/analytics-source/v1/assignments/<str:assignment_id>/submissions", analytics_source.submissions),
    path("internal/analytics-source/v1/leave-periods", analytics_source.leave_periods),
    path("teacher/advanced-analytics/", analytics_bridge.proxy, name="teacher-advanced-analytics"),
    re_path(r"^teacher/advanced-analytics/(?P<path>.*)$", analytics_bridge.proxy),
    path("api/wechat-executor/claim", wechat_delivery.claim, name="wechat-executor-claim"),
    path("api/wechat-executor/tasks/<int:task_id>/complete", wechat_delivery.complete, name="wechat-executor-complete"),
    path("teacher/wechat-delivery/", wechat_delivery.status_page, name="teacher-wechat-delivery"),
    path("health/", views.health, name="health"),
    path("updates/", updates.updates, name="updates"),
    path("collaboration/login/", views.collaboration_login, name="collaboration-login"),
    path("collaboration/upload/", views.collaboration_upload, name="collaboration-upload"),
    path("student/", views.student_dashboard, name="student-dashboard"),
    path("teacher/", views.teacher_dashboard, name="teacher-dashboard"),
    # ==== v0.6.0 数据看板 ====
    path("teacher/analytics/", views.teacher_analytics, name="teacher-analytics"),
    path("teacher/api/analytics", views.teacher_api_analytics, name="teacher-api-analytics"),
    path("teacher/assignments/", views.teacher_assignments, name="teacher-assignments"),
    path("teacher/md-library/", md_library.library, name="teacher-md-library"),
    path("teacher/md-library/<int:item_id>/approve/", md_library.approve, name="teacher-md-library-approve"),
    path("teacher/md-library/<int:item_id>/publish/", md_library.publish, name="teacher-md-library-publish"),
    path("teacher/md-library/difficulty/", difficulty_views.difficulty_board, name="teacher-md-difficulty"),
    path("teacher/assignments/<int:assignment_id>/update/", views.teacher_assignment_update, name="teacher-assignment-update"),
    # ==== doubao assignment_delivery begin ====
    # M4 SC-04a 只读按时率洞察（新增只读端点）：必须排在
    # ``api/assignments/<str:assignment_id>/`` 之前，否则 "insights" 会被
    # 当成 assignment_id 吃掉，落到作业详情接口。
    path("api/assignments/insights/", views.api_assignment_insights, name="api-assignments-insights"),
    # ==== X12 个人截止时间 begin ====
    # 冯思语交接包 04_新增文件里的教师个人截止时间页与学生按时洞察接口。
    # 视图在 dashboard/deadlines.py 与 dashboard/on_time_dashboard.py。
    # 路由是红线文件改动，随落盘脚本走（见 X12-DEV-20261204）。
    path("teacher/assignments/<int:assignment_id>/deadlines/", deadlines.assignment_deadlines, name="teacher-assignment-deadlines"),
    path("api/student/insights/", on_time_dashboard.student_insights, name="api-student-insights"),
    # ==== X12 个人截止时间 end ====
    # ==== SC-35 begin ====
    # 学生令牌学习仪表盘（只读）：DeviceToken 鉴权，只返回令牌本人数据。
    # 视图与测试已先行通过（见 plans/SC-35-verify.md），主控只落路由。
    path("api/student/learning-dashboard", learning_dashboard_views.student_learning_dashboard, name="student-learning-dashboard"),
    # ==== SC-35 end ====
    # ==== prof-batch2 第 6 项：平台内自动提醒（只读 + 关闭），DeviceToken 鉴权，只返回本人。
    path("api/student/reminders", reminder_views.student_reminders, name="student-reminders"),
    path("api/student/reminders/dismiss", reminder_views.dismiss_reminder, name="student-reminders-dismiss"),
    # ==== I07/I09 通知中心送达/已读链路：点开通知中心消息时标已读（只认本人）。
    path("api/student/notifications/read", reminder_views.student_notifications_read, name="student-notifications-read"),
    # ==== Gate 5 / SC-34 begin ====
    # 教师/管理员只读事件可见性：不公开；登录 + 角色，不回传崩溃栈全文。
    path("teacher/api/telemetry-visibility", telemetry_visibility.telemetry_visibility, name="teacher-api-telemetry-visibility"),
    # ==== SC-33 #2 begin ====
    # GET 读当前参数/配置路径/最后审计；POST 改参数并写审计（校验在 receiver）。
    # ==== SC-33 #2 begin ====
    # GET 读当前参数/配置路径/最后审计；POST 改参数并写审计（校验在 receiver）。
    path("teacher/api/sc33-params", sc33_config.sc33_params, name="teacher-api-sc33-params"),
    # ==== SC-33 #2 end ====
    # ==== SC-34 begin ====
    # 教师/管理员只读错误看板：基于 ClientEvent 聚合，默认最近 30 天。
    path("teacher/api/error-dashboard", error_dashboard.error_dashboard, name="teacher-api-error-dashboard"),
    # ==== SC-34 end ====
    # ==== Gate 5 / SC-34 end ====
    # ==== SC-14 begin ====
    # 教师/管理员下载某学生一周的过程 MD 压缩包（基于 ClientEvent 学习事件）。
    path(
        "teacher/api/learning-records/<str:student_id>/week-pack",
        learning_record_views.week_pack,
        name="teacher-api-learning-records-week-pack",
    ),
    # ==== SC-14 end ====
    path("api/assignments/", views.api_assignment_list, name="api-assignment-list"),
    path("api/assignments/<str:assignment_id>/versions/<int:task_version>/", views.api_assignment_version, name="api-assignment-version"),
    path("api/assignments/<str:assignment_id>/", views.api_assignment_detail, name="api-assignment-detail"),
    path("teacher/assignments/<int:assignment_id>/publish/", views.teacher_assignment_publish, name="teacher-assignment-publish"),
    path("teacher/assignments/<int:assignment_id>/close/", views.teacher_assignment_close, name="teacher-assignment-close"),
    # ==== doubao assignment_delivery end ====
    path("teacher/students/", views.teacher_students, name="teacher-students"),
    # ==== 0.15.0 摄像头监测（C 轨） begin ====
    # 复核页 + 照片流出（仅教师/管理员，查看记审计）+ 开关 + 豁免通道。
    path("teacher/watch-evidence/", watch_review.watch_evidence_review, name="teacher-watch-evidence"),
    path("teacher/watch-evidence/photo/<int:evidence_id>/", watch_review.watch_evidence_photo, name="teacher-watch-evidence-photo"),
    path("teacher/api/watch-monitor-settings", watch_review.watch_monitor_settings, name="teacher-api-watch-monitor-settings"),
    path("teacher/api/watch-exemptions", watch_review.watch_exemption_create, name="teacher-api-watch-exemptions"),
    path("teacher/api/watch-exemptions/revoke", watch_review.watch_exemption_revoke, name="teacher-api-watch-exemptions-revoke"),
    # ==== 0.15.0 摄像头监测（C 轨） end ====
    # ==== v0.7.0 P1 begin ====
    path("teacher/wizard/", views.teacher_wizard, name="teacher-wizard"),
    path("teacher/api/wizard/coverage", views.teacher_api_wizard_coverage, name="teacher-api-wizard-coverage"),
    path("teacher/api/wizard/preview", views.teacher_api_wizard_preview, name="teacher-api-wizard-preview"),
    path("teacher/api/wizard/submit", views.teacher_api_wizard_submit, name="teacher-api-wizard-submit"),
    path("teacher/notifications/", views.teacher_notifications, name="teacher-notifications"),
    path("teacher/api/notifications/send", views.teacher_api_notifications_send, name="teacher-api-notifications-send"),
    path("teacher/grading/", views.teacher_grading, name="teacher-grading"),
    path("teacher/resubmit-requests/", views.teacher_resubmit_requests, name="teacher-resubmit-requests"),
    path("teacher/schedules/", views.teacher_schedules, name="teacher-schedules"),
    path("teacher/plan/", views.teacher_plan_preview, name="teacher-plan-preview"),
    path("teacher/plans/", views.teacher_plans, name="teacher-plans"),
    path("teacher/plans/<str:batch_id>/status/", views.teacher_plan_set_status, name="teacher-plan-status"),
    path("teacher/plans/<str:batch_id>/items/<str:item_id>/", views.teacher_plan_item_update, name="teacher-plan-item-update"),
    path("teacher/resubmit-requests/<str:request_id>/decide/", views.teacher_resubmit_decide, name="teacher-resubmit-decide"),
    path("teacher/api/grading/queue", views.teacher_api_grading_queue, name="teacher-api-grading-queue"),
    path("teacher/api/grading/batch", views.teacher_api_grading_batch, name="teacher-api-grading-batch"),
    path("teacher/api/grading/remind", views.teacher_api_grading_remind, name="teacher-api-grading-remind"),
    path(
        "teacher/assignments/<int:assignment_id>/versions/",
        views.teacher_versions,
        name="teacher-versions",
    ),
    path(
        "teacher/api/assignments/<int:assignment_id>/versions",
        views.teacher_api_versions,
        name="teacher-api-versions",
    ),
    path(
        "teacher/api/assignments/<int:assignment_id>/versions/<int:task_version>/restore",
        views.teacher_api_version_restore,
        name="teacher-api-version-restore",
    ),
    # ==== v0.7.0 P1 end ====
    # ==== v0.7.1 教学报表 begin ====
    path("teacher/reports/", views.teacher_reports, name="teacher-reports"),
    path("teacher/api/reports", views.teacher_api_reports, name="teacher-api-reports"),
    path("teacher/reports/export", views.teacher_reports_export, name="teacher-reports-export"),
    path("teacher/api/reports/reassign", views.teacher_api_reports_reassign, name="teacher-api-reports-reassign"),
    # ==== v0.7.1 教学报表 end ====
    path("teacher/reminders/export.csv", views.teacher_reminder_export, name="teacher-reminder-export"),
    path("teacher/reminders/", views.teacher_reminders, name="teacher-reminders"),
    path("teacher/reminders/send/", views.teacher_reminder_send, name="teacher-reminder-send"),
    path("teacher/settings/", views.teacher_settings, name="teacher-settings"),
    path("teacher/admin-action-log/", admin_audit.admin_action_log, name="teacher-admin-action-log"),
    # ==== v0.7.4 分组管理 begin ====
    path("teacher/groups/", group_admin.groups_page, name="teacher-groups"),
    path("teacher/groups/new/", group_admin.group_create, name="teacher-groups-create"),
    path("teacher/groups/<int:pk>/", group_admin.group_detail, name="teacher-groups-detail"),
    path("teacher/groups/<int:pk>/update/", group_admin.group_update, name="teacher-groups-update"),
    path("teacher/groups/<int:pk>/members/add/", group_admin.group_member_add, name="teacher-groups-member-add"),
    path("teacher/groups/<int:pk>/members/remove/", group_admin.group_member_remove, name="teacher-groups-member-remove"),
    path("teacher/groups/<int:pk>/import/", group_admin.group_import, name="teacher-groups-import"),
    path("teacher/groups/<int:pk>/delete/", group_admin.group_delete, name="teacher-groups-delete"),
    path("teacher/api/groups", group_admin.groups_api, name="teacher-api-groups"),
    # ==== v0.7.4 分组管理 end ====
    # ==== v0.7.3 今日作业看板 begin ====
    path("teacher/today/", today_board.today_board_page, name="teacher-today"),
    path("teacher/today/pack.md", today_board.today_pack, name="teacher-today-pack"),
    path("teacher/today/leave/", today_board.today_leave_add, name="teacher-today-leave-add"),
    path("teacher/today/leave/remove/", today_board.today_leave_remove, name="teacher-today-leave-remove"),
    path("teacher/today/deadline/", today_board.today_deadline_set, name="teacher-today-deadline"),
    path("teacher/today/kind/", today_board.today_board_kind, name="teacher-today-kind"),
    path("teacher/today/roster/add/", today_board.today_roster_add, name="teacher-today-roster-add"),
    path("teacher/today/roster/remove/", today_board.today_roster_remove, name="teacher-today-roster-remove"),
    path("teacher/today/<str:board_id>/", today_board.today_board_detail, name="teacher-today-detail"),
    path("teacher/today/<str:board_id>/pack.md", today_board.today_board_pack, name="teacher-today-board-pack"),
    path("teacher/today/<str:board_id>/purge/<str:student_name>/", student_purge.purge_confirm, name="teacher-today-purge"),
    path("teacher/api/today-board", today_board.today_board_api, name="teacher-api-today-board"),
    # ==== v0.7.3 今日作业看板 end ====
    path("teacher/api/submissions", views.teacher_api_submissions, name="teacher-api-submissions"),
    path("teacher/api/homework-progress", progress.teacher_homework_progress, name="teacher-api-homework-progress"),
    path("teacher/api/imported-homework-progress", progress.imported_homework_progress, name="teacher-api-imported-homework-progress"),
    # 按学生 / 任务 / 卡名看完成、作业、自查、提交；综合进度以最新上传卡位置为准。
    path("teacher/api/card-progress", progress.teacher_card_progress, name="teacher-api-card-progress"),
    path("teacher/card-progress/", progress.card_progress_page, name="teacher-card-progress"),
    path("teacher/card-progress.csv", progress.card_progress_csv, name="teacher-card-progress-csv"),
    # 按学生反查：申诉场景下教师不知道是哪份作业，只能从人找起。
    path("teacher/api/student-submissions", progress.student_submissions, name="teacher-api-student-submissions"),
    path("teacher/homework-progress/", progress.homework_progress_page, name="teacher-homework-progress"),
    path("teacher/api/v11-group-progress", roster_progress.v11_roster_progress, name="teacher-api-v11-group-progress"),
    path("teacher/v11-group-progress/", roster_progress.v11_roster_page, name="teacher-v11-group-progress"),
    path("teacher/personal-lineage/", personal_lineage.page, name="teacher-personal-lineage"),
    path("teacher/api/personal-lineage", personal_lineage.api, name="teacher-api-personal-lineage"),
    path("teacher/personal-lineage/schedule/", personal_lineage.set_schedule, name="teacher-personal-lineage-schedule"),
    path("teacher/api/submissions/<str:submission_id>", views.teacher_api_submission_detail, name="teacher-api-submission-detail"),
    path("teacher/api/submissions/<str:submission_id>/feedback", views.teacher_api_submission_feedback, name="teacher-api-submission-feedback"),
    path("teacher/api/submissions/<str:submission_id>/versions", views.teacher_api_submission_versions, name="teacher-api-submission-versions"),
    path("submissions/<int:submission_id>/", views.submission_detail, name="submission-detail"),
    path("submissions/<int:submission_id>/feedback/", views.submission_feedback, name="submission-feedback"),
    path(
        "submissions/<int:submission_id>/attachments/<int:attachment_id>/",
        views.submission_attachment,
        name="submission-attachment",
    ),
]

# ==== 0.14.0 学习库 begin ====
# 学习库 7 个学生接口 + 教师端 3 个页面：只在文件末尾追加，不动现有任何一行。
# 顺序坑：api/library/my-claims/ 与 api/library/claims/... 必须排在
# api/library/<library_item_id>/ 之前，否则 my-claims 会被当成条目 id 吃掉
# （与 api/assignments/insights/ 必须排在详情路由之前的教训完全相同）。
from .views import library_api as _library_api
from . import library_admin as _library_admin

urlpatterns += [
    path("api/library/my-claims/", _library_api.my_claims, name="api-library-my-claims"),
    path("api/library/claims/<str:claim_id>/", _library_api.claim_detail, name="api-library-claim-detail"),
    path("api/library/claims/<str:claim_id>/withdraw", _library_api.claim_withdraw, name="api-library-claim-withdraw"),
    path("api/library/claims/<str:claim_id>/extend", _library_api.claim_extend, name="api-library-claim-extend"),
    path("api/library/<str:library_item_id>/unlocks/", _library_api.library_unlocks, name="api-library-unlocks"),
    path("api/library/", _library_api.library_list, name="api-library-list"),
    path("api/library/<str:library_item_id>/", _library_api.library_detail, name="api-library-detail"),
    path("api/library/<str:library_item_id>/claim", _library_api.library_claim, name="api-library-claim"),
    path("teacher/library/", _library_admin.library_manage, name="teacher-library"),
    path("teacher/library/claims/", _library_admin.library_claims, name="teacher-library-claims"),
    path("teacher/library/extend-requests/", _library_admin.extend_requests, name="teacher-library-extend-requests"),
    path("teacher/library/extend-requests/<str:claim_id>/decide/", _library_admin.extend_decide, name="teacher-library-extend-decide"),
]
# ==== 0.14.0 学习库 end ====
# ==== 0.15.0 O2 徽章 begin ====
# 学生徽章只读接口：只在文件末尾追加，不动现有任何一行。
from .views import badges_api as _badges_api

urlpatterns += [
    path("api/student/badges/", _badges_api.student_badges, name="api-student-badges"),
]
# ==== 0.15.0 O2 徽章 end ====

# ==== 0.15.0 学习日历 begin ====
# 学习日历 2 个只读聚合接口：只在文件末尾追加，不动现有任何一行。
from .views import calendar_api as _calendar_api

urlpatterns += [
    path("api/student/calendar/", _calendar_api.student_calendar, name="api-student-calendar"),
    path("api/teacher/calendar/", _calendar_api.teacher_calendar, name="api-teacher-calendar"),
]
# ==== 0.15.0 学习日历 end ====
# ==== 0.15.0 L4 逐集笔记 begin ====
# 笔记 4 个端点（写 / 读 / 单条读 / 删）：只在文件末尾追加，不动现有任何一行。
# 路由无顺序坑："api/notes/" 与 "api/notes/<int:note_id>/" 是两条互不重叠的精确模式。
from .views import notes_api as _notes_api

urlpatterns += [
    path("api/notes/", _notes_api.notes, name="api-notes"),
    path("api/notes/<int:note_id>/", _notes_api.note_detail, name="api-note-detail"),
]
# ==== 0.15.0 L4 逐集笔记 end ====

# ==== 0.15.0 L7 逐集问答 begin ====
# 问答 7 个端点（6 条路由：提问+按集列出 / 单条 / 回复 / 点赞 / 教师置顶 / 教师未答列表）：
# 只在文件末尾追加，不动现有任何一行。
from .views import discussion_api as _discussion_api

urlpatterns += [
    path("api/discussions/", _discussion_api.discussions, name="api-discussions"),
    path("api/discussions/<int:discussion_id>/", _discussion_api.discussion_detail, name="api-discussion-detail"),
    path("api/discussions/<int:discussion_id>/replies/", _discussion_api.discussion_replies, name="api-discussion-replies"),
    path("api/discussions/<int:discussion_id>/like/", _discussion_api.discussion_like, name="api-discussion-like"),
    path("api/discussions/<int:discussion_id>/pin/", _discussion_api.discussion_pin, name="api-discussion-pin"),
    path("api/teacher/discussions/unanswered/", _discussion_api.unanswered_list, name="api-teacher-discussions-unanswered"),
]
# ==== 0.15.0 L7 逐集问答 end ====
# ==== 0.15.0 教师端页面 begin ====
# 徽章管理与学习日历教师页：只在文件末尾追加，不动现有任何一行。
urlpatterns += [
    path("teacher/library/badges/", _library_admin.library_badges, name="teacher-library-badges"),
    path("teacher/library/calendar/", _library_admin.library_calendar, name="teacher-library-calendar"),
]
# ==== 0.15.0 教师端页面 end ====
# ==== 0.15.0 finished library begin ====
# Teacher finished library (read-only browse of approved task-book MDs):
# appended at file end only, no existing line touched.
from . import finished_library as _finished_library

urlpatterns += [
    path("teacher/library/finished/", _finished_library.finished_library, name="teacher-finished-library"),
    path("teacher/library/finished/<int:item_id>/", _finished_library.finished_library_detail, name="teacher-finished-library-detail"),
]
# ==== 0.15.0 finished library end ====

# ==== 课表分析 + 智能排档 begin ====
# 学生课表分析 2 个接口 + 智能排档 1 个接口：只在文件末尾追加，不动现有任何一行。
from .views import timetable_api as _timetable_api

urlpatterns += [
    path("api/student/timetable/", _timetable_api.student_timetable, name="api-student-timetable"),
    path("api/student/timetable/import/", _timetable_api.student_timetable_import, name="api-student-timetable-import"),
    path("api/student/smart-plan/", _timetable_api.student_smart_plan, name="api-student-smart-plan"),
]
# ==== 课表分析 + 智能排档 end ====

# ==== 0.15.0 L5 生生互评 begin ====
# 互评 5 个端点：只在文件末尾追加，不动现有任何一行。
# 顺序坑："api/teacher/peer-review/config" 与 "api/teacher/peer-review/allocate"
# 必须排在 "api/teacher/peer-review/<str:assignment_id>/" 之前，否则会被当成
# 作业编号吃掉（与 api/library/my-claims/ 必须排在条目详情路由之前的教训相同）。
from .views import peer_review_api as _peer_review_api

urlpatterns += [
    path("api/teacher/peer-review/config", _peer_review_api.set_config, name="api-teacher-peer-review-config"),
    path("api/teacher/peer-review/allocate", _peer_review_api.allocate, name="api-teacher-peer-review-allocate"),
    path("api/teacher/peer-review/<str:assignment_id>/", _peer_review_api.teacher_reference, name="api-teacher-peer-review-reference"),
    path("api/peer-review/my-reviews/", _peer_review_api.my_reviews, name="api-peer-review-my-reviews"),
    path("api/peer-review/<int:review_id>/submit", _peer_review_api.submit_review, name="api-peer-review-submit"),
]
# ==== 0.15.0 L5 生生互评 end ====

# ==== 0.15.0 L6 成绩构成公示 begin ====
# 权重写 / 权重读 / 学生端成绩构成读：只在文件末尾追加，不动现有任何一行。
from .views import grade_composition_api as _grade_composition_api

urlpatterns += [
    path("api/grade-weights/", _grade_composition_api.grade_weights, name="api-grade-weights"),
    path("api/student/grade-composition/", _grade_composition_api.student_grade_composition, name="api-student-grade-composition"),
]
# ==== 0.15.0 L6 成绩构成公示 end ====

# ==== 教师端按作业分模块进度（申领进度，2026-12-13）begin ====
# 两条新只读教师页：只在文件末尾追加，不动现有任何一行、任何老路由。
# 参数是条目编码 LIB-…（纯数字退回主键，见 library_admin 详情视图）。
urlpatterns += [
    path("teacher/library/progress/", _library_admin.library_progress, name="teacher-library-progress"),
    path("teacher/library/progress/<str:library_item_id>/", _library_admin.library_progress_detail, name="teacher-library-progress-detail"),
]
# ==== 教师端按作业分模块进度（申领进度，2026-12-13）end ====

# ==== 教师端进度页直接下发作业区（2026-12-13，081）begin ====
# 一条新只读教师页（逐人详情）：只在文件末尾追加，不动现有任何一行、
# 任何老路由。参数是作业公开编号 assignment_id（纯数字退回主键，
# 见 library_admin 直接下发详情视图）。
urlpatterns += [
    path("teacher/library/progress/direct/<str:assignment_id>/", _library_admin.library_progress_direct_detail, name="teacher-library-progress-direct-detail"),
]
# ==== 教师端进度页直接下发作业区（2026-12-13，081）end ===
