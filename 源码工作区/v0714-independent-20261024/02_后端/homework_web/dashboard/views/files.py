"""文件：提交附件读取。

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

from .common import _require_record_access


SAFE_IMAGE_CONTENT_TYPES = {"image/jpeg", "image/png", "image/webp"}


@login_required
def submission_attachment(request, submission_id, attachment_id):
    try:
        record = get_record(settings.REVIEW_DATABASE_PATH, submission_id)
    except ReviewDataError as error:
        logger.warning("Review data query failed while reading attachment: %s", error.code)
        raise Http404 from error
    if record is None:
        raise Http404

    _require_record_access(request.user, record)
    try:
        attachment = get_attachment(settings.REVIEW_DATABASE_PATH, attachment_id)
    except ReviewDataError as error:
        logger.warning("Attachment data query failed: %s", error.code)
        raise Http404 from error
    if attachment is None or attachment.review_result_id != record.id:
        raise Http404
    if attachment.content_type not in SAFE_IMAGE_CONTENT_TYPES:
        raise Http404

    storage_root = settings.SUBMISSION_FILES_DIR.resolve()
    file_path = (storage_root / attachment.stored_name).resolve()
    try:
        file_path.relative_to(storage_root)
    except ValueError as error:
        raise Http404 from error
    if not file_path.is_file():
        raise Http404

    response = FileResponse(
        file_path.open("rb"),
        as_attachment=False,
        filename=attachment.original_name,
        content_type=attachment.content_type,
    )
    response["X-Content-Type-Options"] = "nosniff"
    return response
