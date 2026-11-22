"""dashboard.views 包：对外保持原 `views.<name>` 全部可用（v0.12.1 拆分）。"""

from .health import health

from .collaboration import (
    COLLAB_MODULES,
    _validate_collaboration_zip,
    collaboration_login,
    collaboration_upload,
)

from .pages import (
    _assignment_reminders,
    _parse_task_lines,
    _schedule_roster,
    _teacher_overview_metrics,
    student_dashboard,
    submission_detail,
    teacher_analytics,
    teacher_assignments,
    teacher_dashboard,
    teacher_grading,
    teacher_notifications,
    teacher_plan_preview,
    teacher_plans,
    teacher_reminders,
    teacher_reports,
    teacher_resubmit_requests,
    teacher_schedules,
    teacher_settings,
    teacher_students,
    teacher_versions,
    teacher_wizard,
)

from .actions import (
    submission_feedback,
    teacher_assignment_close,
    teacher_assignment_publish,
    teacher_assignment_update,
    teacher_plan_item_update,
    teacher_plan_set_status,
    teacher_reminder_send,
    teacher_reports_export,
    teacher_resubmit_decide,
)

from .api import (
    _api_error,
    _api_json,
    _api_submission_or_404,
    _assignment_is_open,
    _assignment_public_dict,
    _assignment_visible_to_student,
    _audience_tokens,
    _feedback_status,
    _latest_feedback,
    _record_json,
    _resolve_student_scope,
    _reviewer_display,
    _student_rule_snapshot,
    api_assignment_detail,
    api_assignment_list,
    api_assignment_version,
    teacher_api_analytics,
    teacher_api_grading_batch,
    teacher_api_grading_queue,
    teacher_api_grading_remind,
    teacher_api_notifications_send,
    teacher_api_reports,
    teacher_api_reports_reassign,
    teacher_api_submission_detail,
    teacher_api_submission_feedback,
    teacher_api_submission_versions,
    teacher_api_submissions,
    teacher_api_version_restore,
    teacher_api_versions,
    teacher_api_wizard_coverage,
    teacher_api_wizard_preview,
    teacher_api_wizard_submit,
)

from .exports import teacher_reminder_export

from .files import SAFE_IMAGE_CONTENT_TYPES, submission_attachment

from .common import (
    MAX_ASSIGNMENT_MARKDOWN_BYTES,
    _INLINE_ANSWER,
    _PRIVATE_ANSWER_HEADING,
    _apply_markdown_upload,
    _apply_post_rule_fields,
    _composite_score,
    _day_sort_key,
    _ensure_assignment_snapshot,
    _identity_key,
    _iso,
    _json_body,
    _report_scope,
    _require_record_access,
    _rule_snapshot,
    _scope_students_for_assignment,
    _student_markdown,
    _teacher_operations_context,
    _wizard_payload,
    timezone_now,
)
