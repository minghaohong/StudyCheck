# -*- coding: utf-8 -*-
"""SC-35-3：学生令牌学习仪表盘端点。

``GET /api/student/learning-dashboard``（路由见 ``plans/REQ-SC35-ROUTE.md``，
红级 ``dashboard/urls.py`` 由主控落盘；本文件只实现视图与取数）。

只做加法：全新只读端点，不动既有会话端点。
认证：``Authorization: Bearer <DeviceToken 原文>``（SC-05 设备令牌底座，
库里只存 SHA-256 摘要，原文只在签发时返回一次）。令牌 → token.user →
只返回本人数据：

- 无令牌 / 令牌格式错 → 401 missing_token；
- 令牌未知 / 已撤销 / 账号停用 → 401 invalid_token；
- 令牌属于教师/管理员账号 → 403 not_a_student；
- 请求的 school_name/student_name 与令牌身份不一致 → 403 forbidden；
- 请求的作业不在本人目标范围内、且本人也没有该作业的提交 → 404。

六区块（口径见 ``02_后端/docs/metrics.md``）：
完成率按本人目标作业算（分母 0 → None）；按时率只在指定作业且能算出时
才给，否则 None；有效时长取按时率集的有效秒合计（无作业上下文时 None）；
正确率一律 None（逐题对错无落库，绝不编造）；剩余取个人谱系（无谱系时
None）；风险只含本人的条目，每条带 detail（列入原因）。
"""
from __future__ import annotations

import json

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.http import require_GET

from accounts.models import DeviceToken, Profile
from . import audience, personal_lineage, reports, selectors
from .analytics import percent_of
from .course_lineage import summarize_student_lineage
from .models import Assignment
from .on_time_readonly import UNSET, build_insights
from .review_repository import ReviewDataError, _readonly_connection, list_latest_records


def _error(code: str, status: int):
    return JsonResponse({"ok": False, "error": code}, status=status)


def _authenticate_token(request):
    """解析 Bearer 设备令牌；返回 (token, 错误码)，错误码为 None 表示通过。"""
    header = str(request.headers.get("Authorization") or "").strip()
    if not header.startswith("Bearer "):
        return None, "missing_token"
    raw = header[len("Bearer "):].strip()
    if not raw:
        return None, "missing_token"
    token = (
        DeviceToken.objects.filter(token_hash=DeviceToken.hash_token(raw))
        .select_related("user")
        .first()
    )
    if token is None or not token.is_active or not token.user.is_active:
        return None, "invalid_token"
    token.mark_used()
    return token, None


def _student_remaining(school_name: str, student_name: str):
    """本人剩余视频数：个人谱系能算才给，谱系/云档案/评审库任一缺失即 None。"""
    try:
        manifest = personal_lineage._load_manifest()
    except Exception:  # noqa: BLE001 - 谱系不可用时端点只降级，不 500
        return None
    if manifest is None:
        return None
    student = next(
        (item for item in manifest.get("students") or []
         if str(item.get("school") or "").strip() == school_name
         and str(item.get("name") or "").strip() == student_name),
        None,
    )
    if student is None:
        return None
    try:
        with _readonly_connection(settings.REVIEW_DATABASE_PATH) as connection:
            tables = {
                str(row["name"])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            snapshots = []
            if "student_cloud_profiles" in tables:
                snapshots = [
                    str(row["snapshot_json"])
                    for row in connection.execute(
                        "SELECT snapshot_json FROM student_cloud_profiles "
                        "WHERE school_name = ? AND student_name = ?",
                        (school_name, student_name),
                    ).fetchall()
                ]
            review_rows = []
            if "review_results" in tables:
                review_rows = [
                    dict(row)
                    for row in connection.execute(
                        "SELECT id, student_name, school_name, assignment_name, "
                        "learning_day_key, checked_at, created_at, extra_json "
                        "FROM review_results WHERE school_name = ? AND student_name = ?",
                        (school_name, student_name),
                    ).fetchall()
                ]
    except ReviewDataError:
        return None
    courses = {}
    for text in snapshots:
        try:
            snapshot = json.loads(text or "{}")
        except (TypeError, ValueError):
            continue
        if isinstance(snapshot, dict):
            courses.update(((snapshot.get("progress") or {}).get("courses") or {}))
    try:
        result = summarize_student_lineage(
            student, {"progress": {"courses": courses}}, review_rows
        )
    except Exception:  # noqa: BLE001 - 谱系算不出时只降级，不 500
        return None
    return result.get("remaining_video_count")


def _student_risks(school_name: str, student_name: str, assignment_keys):
    """本人风险条目（带 detail）：逐作业调报表侧共用判定，再按人过滤去重。"""
    seen = set()
    entries = []
    for key in assignment_keys:
        try:
            report = reports.build_reports(assignment_key=key)
        except Exception:  # noqa: BLE001 - 某作业报表算不出时跳过，不 500
            continue
        for row in report.get("risks", []):
            for item in row["students"]:
                if item["school"] != school_name or item["name"] != student_name:
                    continue
                dedup = (row["code"], item["detail"])
                if dedup in seen:
                    continue
                seen.add(dedup)
                entries.append({
                    "code": row["code"],
                    "label": row["label"],
                    "level": row["level"],
                    "level_label": row["level_label"],
                    "detail": item["detail"],
                })
    return entries


def _student_on_time(school_name: str, student_name: str, assignment_title: str):
    """指定作业的本人按时率；算不出（无截止/无谱系/撞车）即 None。"""
    for title in (assignment_title + ".md", assignment_title):
        try:
            payload = build_insights(school_name, title, student_name)
        except ValueError:
            continue
        if not payload.get("ok"):
            continue
        students = payload.get("students") or []
        if not students:
            continue
        rate = students[0].get("on_time_rate")
        if rate == UNSET:
            return None
        return rate
    return None


def build_student_dashboard(user, *, assignment_key: str = "") -> dict:
    """给令牌本人组装六区块仪表盘；调用方已做身份校验。"""
    profile = getattr(user, "profile", None)
    school_name = (getattr(profile, "school_name", "") or "").strip()
    student_name = (getattr(profile, "student_name", "") or "").strip()
    assignment_key = (assignment_key or "").strip()

    try:
        records = list(list_latest_records(settings.REVIEW_DATABASE_PATH))
        data_error = ""
    except ReviewDataError as error:
        records = []
        data_error = f"评审数据暂时不可用（{error.code}），以下数字可能不完整。"
    own_records = [
        record for record in records
        if record.school_name.strip() == school_name
        and record.student_name.strip() == student_name
        and (not assignment_key or record.assignment_key == assignment_key)
    ]

    # 目标作业：已发布且发给本人的作业（audience 同一口径）。
    target_keys = set()
    target_titles = {}
    for item in Assignment.objects.filter(status=Assignment.Status.PUBLISHED):
        if not item.assignment_id:
            continue
        if (school_name, student_name) in audience.identities_for_assignment(item):
            target_keys.add(item.assignment_id)
            target_titles[item.assignment_id] = item.title
    if assignment_key:
        own_keys = {record.assignment_key for record in own_records}
        if assignment_key not in target_keys and assignment_key not in own_keys:
            return {"ok": False, "error": "assignment_not_found"}
        done_keys = {assignment_key} if own_keys and assignment_key in own_keys else set()
        completion_rate = selectors.completion_rate(len(done_keys), 1)
        title = target_titles.get(assignment_key)
        if title is None:
            title = next(
                (record.assignment_name for record in own_records if record.assignment_key == assignment_key),
                assignment_key,
            )
        on_time_rate = _student_on_time(school_name, student_name, title)
        risk_keys = [assignment_key]
    else:
        done_keys = {record.assignment_key for record in own_records} & target_keys
        completion_rate = selectors.completion_rate(len(done_keys), len(target_keys))
        on_time_rate = None
        risk_keys = sorted({record.assignment_key for record in own_records if record.assignment_key})

    percents = [p for p in (percent_of(record.score, record.max_score) for record in own_records) if p is not None]
    days = {
        (record.learning_day_label or record.assignment_name or "").strip()
        for record in own_records
    }
    days.discard("")
    return {
        "ok": True,
        "data_error": data_error,
        "student": {"school": school_name, "name": student_name},
        "summary": {
            "submitted_count": len(own_records),
            "days_done": len(days),
            "target_assignment_count": len(target_keys) if not assignment_key else 1,
            "completed_assignment_count": len(done_keys),
            "completion_rate": completion_rate,
            "average_ai_score": round(sum(percents) / len(percents), 1) if percents else None,
            # prof-batch2：批改器故障待复核的提交不进平均分，另计数。
            "pending_review_count": len([record for record in own_records if record.score is None]),
            # SC-35-1 / metrics.md §4：逐题对错无落库，正确率无数据可验，返回 None。
            "accuracy_rate": None,
            "on_time_rate": on_time_rate,
            "remaining_video_count": _student_remaining(school_name, student_name),
        },
        "records": [
            {
                "assignment_name": record.assignment_name,
                "assignment_key": record.assignment_key,
                "learning_day_label": record.learning_day_label,
                "score": record.score,
                "max_score": record.max_score,
                "score_percent": percent_of(record.score, record.max_score),
                "status": record.status,
                "status_label": record.status_label,
                "checked_at": record.checked_at,
                "updated_at": record.updated_at,
            }
            for record in own_records
        ],
        "risks": _student_risks(school_name, student_name, risk_keys),
    }


@require_GET
def student_learning_dashboard(request):
    """学生令牌仪表盘：只返回令牌本人的数据，他人数据一律 403。"""
    token, error = _authenticate_token(request)
    if token is None:
        return _error(error, 401)
    profile = getattr(token.user, "profile", None)
    if profile is None or profile.role != Profile.Role.STUDENT:
        return _error("not_a_student", 403)
    school_name = (profile.school_name or "").strip()
    student_name = (profile.student_name or "").strip()
    if not school_name or not student_name:
        return _error("profile_incomplete", 403)
    wanted_school = str(request.GET.get("school_name") or "").strip()
    wanted_student = str(request.GET.get("student_name") or "").strip()
    if (wanted_school and wanted_school != school_name) or (
        wanted_student and wanted_student != student_name
    ):
        return _error("forbidden", 403)
    assignment_key = str(request.GET.get("assignment") or "").strip()
    payload = build_student_dashboard(token.user, assignment_key=assignment_key)
    if not payload.get("ok"):
        return _error(payload.get("error") or "assignment_not_found", 404)
    return JsonResponse(
        payload, json_dumps_params={"ensure_ascii": False},
        content_type="application/json; charset=utf-8",
    )
