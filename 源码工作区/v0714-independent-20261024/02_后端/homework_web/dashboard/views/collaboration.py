"""协作上传（课程需求与规则交付入口）。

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


COLLAB_MODULES = {
    "A": "课程需求与规则",
    "B": "学生端体验",
    "C": "提交与教师端",
    "D": "AI自查与质量规则",
    "E": "测试、集成与发布",
}


def _validate_collaboration_zip(upload) -> str | None:
    if not upload.name.lower().endswith(".zip"):
        return "只允许上传 ZIP 源码包。"
    if upload.size <= 0 or upload.size > settings.COLLAB_UPLOAD_MAX_BYTES:
        return "文件为空或超过 20MB 限制。"
    try:
        with zipfile.ZipFile(upload) as bundle:
            members = bundle.infolist()
            if not members or len(members) > 1000:
                return "压缩包为空或文件数量超过 1000。"
            if sum(item.file_size for item in members) > 100 * 1024 * 1024:
                return "解压后文件总量超过 100MB。"
            for item in members:
                path = PurePosixPath(item.filename)
                if path.is_absolute() or ".." in path.parts:
                    return "压缩包包含不安全路径。"
                mode = item.external_attr >> 16
                if stat.S_ISLNK(mode):
                    return "压缩包不能包含符号链接。"
                if path.name.lower() in {".env", "config.json", "id_rsa", "id_ed25519"}:
                    return f"压缩包包含禁止文件：{path.name}"
    except (zipfile.BadZipFile, OSError):
        return "文件不是有效的 ZIP 压缩包。"
    finally:
        upload.seek(0)
    return None


def collaboration_login(request):
    if request.user.is_authenticated:
        current_name = request.user.get_full_name().strip() or request.user.get_username().strip()
        if request.user.is_staff and current_name in settings.COLLAB_ALLOWED_UPLOADERS:
            return redirect("collaboration-upload")
    error = ""
    if request.method == "POST":
        selected_name = str(request.POST.get("name") or "").strip()
        if selected_name not in settings.COLLAB_ALLOWED_UPLOADERS:
            error = "请选择允许参与协作的姓名。"
        else:
            user = get_user_model().objects.filter(username=selected_name, is_staff=True, is_active=True).first()
            if user is None:
                error = "协作账号尚未建立，请联系管理员。"
            else:
                login(request, user, backend="django.contrib.auth.backends.ModelBackend")
                return redirect("collaboration-upload")
    return render(request, "dashboard/collaboration_login.html", {
        "allowed_names": sorted(settings.COLLAB_ALLOWED_UPLOADERS),
        "error": error,
    })


def collaboration_upload(request):
    if not request.user.is_authenticated:
        return redirect("collaboration-login")
    uploader_name = request.user.get_full_name().strip() or request.user.get_username().strip()
    if not request.user.is_staff or uploader_name not in settings.COLLAB_ALLOWED_UPLOADERS:
        raise PermissionDenied("此账号不在协作上传白名单中。")
    context = {"modules": COLLAB_MODULES, "errors": [], "uploader_name": uploader_name}
    if request.method != "POST":
        return render(request, "dashboard/collaboration_upload.html", context)

    module_id = str(request.POST.get("module_id") or "").strip().upper()
    upload = request.FILES.get("source_package")
    if module_id not in COLLAB_MODULES:
        context["errors"].append("请选择有效的负责板块。")
    if upload is None:
        context["errors"].append("请选择要上传的 ZIP 源码包。")
    elif error := _validate_collaboration_zip(upload):
        context["errors"].append(error)
    if context["errors"]:
        context.update(selected_module=module_id)
        return render(request, "dashboard/collaboration_upload.html", context, status=400)

    received_at = datetime.now(timezone.utc)
    submission_id = f"SC-{received_at:%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:8]}"
    destination = Path(settings.COLLAB_UPLOAD_DIR) / submission_id
    destination.mkdir(parents=True, mode=0o750)
    package_path = destination / "source.zip"
    digest = hashlib.sha256()
    with package_path.open("xb") as target:
        for chunk in upload.chunks():
            digest.update(chunk)
            target.write(chunk)
    metadata = {
        "submission_id": submission_id,
        "uploader_name": uploader_name,
        "account": request.user.get_username(),
        "module_id": module_id,
        "module_name": COLLAB_MODULES[module_id],
        "original_filename": Path(upload.name).name,
        "size_bytes": upload.size,
        "sha256": digest.hexdigest(),
        "received_at": received_at.isoformat(),
        "status": "RECEIVED",
    }
    temporary = destination / "metadata.json.tmp"
    temporary.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, destination / "metadata.json")
    return redirect(f"{request.path}?submitted={submission_id}")
