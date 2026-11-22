"""健康检查与部署预检。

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


def health(request):
    # ==== v0.7.2 部署预检 begin ====
    # 本项目没有在启动或部署脚本里自动迁移，而新表缺失时相关功能是
    # 「静默降级」的（补做次数记不进去、已掌握标记只存本机）。
    # 这里把迁移状态暴露出来，让监控能发现「服务活着但功能已退化」。
    #
    # ok 仍然表示「HTTP 服务正常」，结构性问题的信号交给 degraded：
    # 若把 ok 也改成 False，现有监控会把「漏跑迁移」误判成「服务挂了」。
    status = migration_status()
    deps = dependency_status()
    return JsonResponse({
        "ok": True,
        "service": "homework_web",
        "migrations": status,
        "dependencies": deps,
        "degraded": status["state"] != "ok" or deps["state"] != "ok",
    })
