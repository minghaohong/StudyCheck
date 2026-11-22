"""导出：CSV / 报表下载。

由 ``dashboard/views.py`` 按职责拆分而来（v0.12.1 重构，函数体未改动）。
"""

import logging
import csv
import hashlib
import json
import os
import re
import sqlite3
import stat
import uuid
import zipfile
from contextlib import closing
from datetime import datetime, time, timedelta, timezone
from pathlib import Path, PurePosixPath
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import FileResponse, Http404, JsonResponse, HttpResponse
from django.http.request import RawPostDataException
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone as django_timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.views.decorators.http import require_GET, require_POST

from accounts.models import Profile, role_for_user
from ..forms import AssignmentForm, TeacherFeedbackForm
from ..models import (Assignment, AssignmentVersion, BoardStudent, StudentGroup, StudentNotification,
                     TeacherFeedback)
from ..access import roles_required
from ..migration_health import dependency_status, migration_status
from .. import (audience, grading, logical_assignment, notifications as notification_center,
               plan_store, resubmit_store, schedule_ai, schedule_board, schedule_planner,
               schedule_store,
               student_view,
               versions as version_history, wizard)
from ..review_repository import (
    STATUS_LABELS,
    ReviewDataError,
    get_attachment,
    get_record,
    get_submission_record,
    list_submission_versions,
    list_latest_records,
    list_student_records,
    list_teacher_records,
    submission_ids_for_records,
)

logger = logging.getLogger(__name__)

from .common import _teacher_operations_context


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_reminder_export(request):
    assignment_key = str(request.GET.get("assignment") or "").strip()
    try:
        operations = _teacher_operations_context(
            list_latest_records(settings.REVIEW_DATABASE_PATH),
            selected_assignment=assignment_key,
        )
    except ReviewDataError:
        return HttpResponse("评审数据暂时不可用。", status=503, content_type="text/plain; charset=utf-8")
    if not operations["selected_key"]:
        return HttpResponse("暂无可导出的作业。", status=400, content_type="text/plain; charset=utf-8")
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="studycheck-reminders.csv"'
    response.write("\ufeff")
    writer = csv.writer(response)
    writer.writerow(["学校", "学生姓名", "作业", "提醒内容", "执行状态"])
    for student in operations["missing"]:
        writer.writerow([
            student["school"], student["name"], operations["selected_name"],
            f"请尽快完成《{operations['selected_name']}》并提交。", "待发送",
        ])
    return response
