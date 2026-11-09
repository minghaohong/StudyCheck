from django.urls import path

from . import progress, roster_progress, updates, views

urlpatterns = [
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
    path("teacher/assignments/<int:assignment_id>/update/", views.teacher_assignment_update, name="teacher-assignment-update"),
    # ==== doubao assignment_delivery begin ====
    path("api/assignments/", views.api_assignment_list, name="api-assignment-list"),
    path("api/assignments/<str:assignment_id>/versions/<int:task_version>/", views.api_assignment_version, name="api-assignment-version"),
    path("api/assignments/<str:assignment_id>/", views.api_assignment_detail, name="api-assignment-detail"),
    path("teacher/assignments/<int:assignment_id>/publish/", views.teacher_assignment_publish, name="teacher-assignment-publish"),
    path("teacher/assignments/<int:assignment_id>/close/", views.teacher_assignment_close, name="teacher-assignment-close"),
    # ==== doubao assignment_delivery end ====
    path("teacher/students/", views.teacher_students, name="teacher-students"),
    # ==== v0.7.0 P1 begin ====
    path("teacher/wizard/", views.teacher_wizard, name="teacher-wizard"),
    path("teacher/api/wizard/coverage", views.teacher_api_wizard_coverage, name="teacher-api-wizard-coverage"),
    path("teacher/api/wizard/preview", views.teacher_api_wizard_preview, name="teacher-api-wizard-preview"),
    path("teacher/api/wizard/submit", views.teacher_api_wizard_submit, name="teacher-api-wizard-submit"),
    path("teacher/notifications/", views.teacher_notifications, name="teacher-notifications"),
    path("teacher/api/notifications/send", views.teacher_api_notifications_send, name="teacher-api-notifications-send"),
    path("teacher/grading/", views.teacher_grading, name="teacher-grading"),
    path("teacher/resubmit-requests/", views.teacher_resubmit_requests, name="teacher-resubmit-requests"),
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
    path("teacher/api/submissions", views.teacher_api_submissions, name="teacher-api-submissions"),
    path("teacher/api/homework-progress", progress.teacher_homework_progress, name="teacher-api-homework-progress"),
    path("teacher/api/imported-homework-progress", progress.imported_homework_progress, name="teacher-api-imported-homework-progress"),
    # 按学生反查：申诉场景下教师不知道是哪份作业，只能从人找起。
    path("teacher/api/student-submissions", progress.student_submissions, name="teacher-api-student-submissions"),
    path("teacher/homework-progress/", progress.homework_progress_page, name="teacher-homework-progress"),
    path("teacher/api/v11-group-progress", roster_progress.v11_roster_progress, name="teacher-api-v11-group-progress"),
    path("teacher/v11-group-progress/", roster_progress.v11_roster_page, name="teacher-v11-group-progress"),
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
