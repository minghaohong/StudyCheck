"""平台内自动提醒接口（prof-batch2 第 6 项）。

GET ``/api/student/reminders``：只读，DeviceToken 鉴权，只返回令牌本人
的提醒（剩余集数、最后动态、组别，不带他人名字/分数）。
POST ``/api/student/reminders/dismiss``：关闭一条提醒，记
ReminderDismissal，同一提醒 24 小时内不重复弹。

提醒名单每次现算（见 dashboard/reminders.py），不走微信。
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

from django.conf import settings
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from accounts.models import Profile
from .. import notifications as notification_center
from ..learning_dashboard_views import _authenticate_token
from ..models import ReminderDismissal, ReminderSendLog
from ..personal_lineage import _load_manifest
from ..reminders import DISMISS_SUPPRESS_HOURS, compute_reminders, last_activity_for
from ..review_repository import ReviewDataError, _readonly_connection
from .api import _api_error, _api_json
from .common import _json_body


def _heartbeat_last_by_student_id(learning_db: Path) -> dict[str, datetime]:
    result: dict[str, datetime] = {}
    if not learning_db.exists():
        return result
    import sqlite3

    try:
        conn = sqlite3.connect(f"file:{learning_db}?mode=ro", uri=True)
    except sqlite3.Error:
        return result
    try:
        rows = conn.execute(
            "SELECT student_id, MAX(last_heartbeat_at) AS last_hb"
            " FROM learning_sessions GROUP BY student_id"
        ).fetchall()
    except sqlite3.Error:
        return result
    finally:
        conn.close()
    for student_id, last_hb in rows:
        if not student_id or not last_hb:
            continue
        try:
            result[str(student_id)] = datetime.strptime(str(last_hb)[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    return result


def _own_reminder(request):
    """鉴权 + 现算，返回 (school, name, reminder|None, error_response)。"""
    token, error = _authenticate_token(request)
    if token is None:
        return "", "", None, _api_error(
            error, "缺少设备令牌。" if error == "missing_token" else "设备令牌无效或已撤销。", 401)
    profile = getattr(token.user, "profile", None)
    if profile is None or profile.role != Profile.Role.STUDENT:
        return "", "", None, _api_error("not_a_student", "该令牌不是学生账号。", 403)
    school_name = (profile.school_name or "").strip()
    student_name = (profile.student_name or "").strip()
    if not school_name or not student_name:
        return "", "", None, _api_error("profile_incomplete", "学生档案不完整。", 403)
    manifest = _load_manifest()
    if manifest is None:
        return school_name, student_name, None, _api_error(
            "lineage_manifest_unavailable", "谱系文件不可用。", 503)
    try:
        with _readonly_connection(settings.REVIEW_DATABASE_PATH) as connection:
            existing = {str(row["name"]) for row in connection.execute("PRAGMA table_info(review_results)")}
            wanted = ["student_name", "school_name", "assignment_name", "learning_day_key",
                      "checked_at", "updated_at", "created_at", "extra_json"]
            columns = ", ".join(
                name if name in existing else f"'' AS {name}" for name in wanted)
            review_rows = [dict(row) for row in connection.execute(
                f"SELECT {columns} FROM review_results"
            ).fetchall()]
    except ReviewDataError:
        return school_name, student_name, None, _api_error(
            "review_database_unavailable", "评审库不可用。", 503)
    learning_db = Path(settings.REVIEW_DATABASE_PATH).parent / "learning_sessions.db"
    heartbeat = _heartbeat_last_by_student_id(learning_db)
    today = timezone.localdate()
    reminders = compute_reminders(manifest["students"], review_rows, heartbeat, today)
    own = next(
        (item for item in reminders
         if item["school"] == school_name and item["name"] == student_name),
        None,
    )
    return school_name, student_name, own, None


@require_GET
def student_reminders(request):
    school_name, student_name, own, error = _own_reminder(request)
    if error is not None:
        return error
    # 客户端拉取即送达：把该学生待送达的通知中心消息标为已送达
    #（只写 delivered_at 为空的行，已送达的不重写；见 notifications.mark_delivered）。
    notification_center.mark_delivered(school_name, student_name)
    if own is None:
        return _api_json({"ok": True, "reminder": None, "data_date": timezone.localdate().isoformat()})
    dismissed = ReminderDismissal.objects.filter(
        school_name=school_name, student_name=student_name,
        reminder_kind=own["kind"],
        dismissed_at__gte=timezone.now() - timedelta(hours=DISMISS_SUPPRESS_HOURS),
    ).exists()
    if dismissed:
        ReminderSendLog.objects.get_or_create(
            school_name=school_name, student_name=student_name,
            reminder_kind=own["kind"], data_date=timezone.localdate(),
            status=ReminderSendLog.Status.SUPPRESSED,
            defaults={"message": own["message"]})
        return _api_json({"ok": True, "reminder": None, "suppressed": True,
                          "data_date": timezone.localdate().isoformat()})
    ReminderSendLog.objects.get_or_create(
        school_name=school_name, student_name=student_name,
        reminder_kind=own["kind"], data_date=timezone.localdate(),
        status=ReminderSendLog.Status.SHOWN,
        defaults={"message": own["message"]})
    return _api_json({"ok": True, "reminder": own, "data_date": timezone.localdate().isoformat()})


@csrf_exempt
@require_POST
def student_notifications_read(request):
    """学生点开一条通知中心消息时标为已读（DeviceToken 鉴权，只认本人）。

    客户端在展示通知详情时调一次；编号 + 本人对不上返回 404，不泄露
    他人通知是否存在。已读过的不重写时间。
    """
    school_name, student_name, _own, error = _own_reminder(request)
    if error is not None:
        return error
    body = _json_body(request)
    notification_id = str(body.get("notification_id") or "").strip()
    if not notification_id:
        return _api_error("no_notification", "缺少通知编号。", 400)
    ok = notification_center.mark_read(notification_id, school_name, student_name)
    if not ok:
        return _api_error("not_found", "找不到这条通知，或不属于你。", 404)
    return _api_json({"ok": True, "notification_id": notification_id, "read": True})


@csrf_exempt
@require_POST
def dismiss_reminder(request):
    school_name, student_name, own, error = _own_reminder(request)
    if error is not None:
        return error
    body = _json_body(request)
    kind = str(body.get("kind") or (own["kind"] if own else "")).strip()
    if not kind:
        return _api_error("no_reminder", "当前没有可关闭的提醒。", 404)
    ReminderDismissal.objects.create(
        school_name=school_name, student_name=student_name, reminder_kind=kind)
    return _api_json({"ok": True, "dismissed_kind": kind,
                      "suppress_hours": DISMISS_SUPPRESS_HOURS})
