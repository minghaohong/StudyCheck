# -*- coding: utf-8 -*-
"""逐集课堂笔记接口（0.15.0 L4 新增）：写 / 读 / 单条读 / 删，只新增。

- 全部四个端点都用 DeviceToken 鉴权（复用 ``library_api._token_identity``，
  与认领 / 退回 / 延期三个写接口同一套）：无令牌 / 令牌无效 → 401，
  令牌非学生 → 403，身份不一致 → 403。读接口不用 ``student_id`` 参数
  口径——笔记是纯个人内容，令牌身份即过滤条件；不带有效令牌什么都看不到。
- 隔离：所有查询先按令牌身份 (student_id, school_name) 过滤；单条读 / 删
  查不到自己的行时一律 404（不泄露他人笔记的存在性）。
- 只新增：不改现有任何表 / 接口；course_key 是字符串锚点，不设外键，
  笔记不依赖认领关系存在。
- 借鉴说明：锚定（课程包 + 集号 + 时间点）与个人汇总页形态借自 Open edX
  内置笔记的设计思路（AGPL-3.0，只借思路）；本文件实现为自写，未抄代码。
  详见 staging 的 BORROW.md。
"""
from __future__ import annotations

from django.db.models import Count
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from ..models import EpisodeNote
from .api import _api_error, _api_json
from .common import _json_body
from .library_api import _parse_page, _token_identity

# 笔记内容上限 2000 字；集号 1 起；集内时间点 0 秒到 24 小时。
MAX_CONTENT_LENGTH = 2000
MAX_EPISODE_NUMBER = 100000
MAX_POSITION_SECONDS = 86400


def _position_label(seconds: int) -> str:
    """秒数展示为 MM:SS（分钟为总分钟数，如 75:00 即第 75 分钟）。"""
    total = max(0, int(seconds or 0))
    return f"{total // 60:02d}:{total % 60:02d}"


def _note_dict(note: EpisodeNote) -> dict:
    return {
        "note_id": note.id,
        "student_id": note.student_id,
        "school_name": note.school_name,
        "course_key": note.course_key,
        "course_title": note.course_title or "",
        "episode_number": note.episode_number,
        "position_seconds": note.position_seconds,
        "position_label": _position_label(note.position_seconds),
        "content": note.content,
        "created_at": note.created_at.isoformat() if note.created_at else None,
        "updated_at": note.updated_at.isoformat() if note.updated_at else None,
    }


_INVALID = object()


def _parse_int(raw, *, default=None):
    """解析整数：缺值给 default，解析失败给 _INVALID（调用方按 400 处理）。"""
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return _INVALID


def _own_note(student_id: str, school_name: str, note_id: int):
    """只查自己的笔记：查不到（不存在或是别人的）调用方一律报 404。"""
    return EpisodeNote.objects.filter(
        id=note_id, student_id=student_id, school_name=school_name,
    ).first()


# ---------------------------------------------------------------------------
# GET /api/notes/（列表）+ POST /api/notes/（新建）
# ---------------------------------------------------------------------------

@csrf_exempt
@require_http_methods(["GET", "POST"])
def notes(request):
    _user, _profile, student_id, school_name, error = _token_identity(request)
    if error is not None:
        return error
    if request.method == "POST":
        return _create_note(request, student_id, school_name)
    return _list_notes(request, student_id, school_name)


def _create_note(request, student_id: str, school_name: str):
    body = _json_body(request)
    course_key = str(body.get("course_key") or "").strip()[:120]
    if not course_key:
        return _api_error("missing_course_key", "缺少 course_key 参数。", 400)
    course_title = str(body.get("course_title") or "").strip()[:160]
    episode_number = _parse_int(body.get("episode_number"))
    if episode_number is _INVALID or episode_number is None or episode_number < 1 or episode_number > MAX_EPISODE_NUMBER:
        return _api_error("invalid_episode_number", "集号必须是 1 起的正整数。", 400)
    position_seconds = _parse_int(body.get("position_seconds"), default=0)
    if position_seconds is _INVALID or position_seconds is None or position_seconds < 0 or position_seconds > MAX_POSITION_SECONDS:
        return _api_error("invalid_position", "时间点（秒）必须在 0 到 86400 之间。", 400)
    content = str(body.get("content") or "").strip()
    if not content:
        return _api_error("empty_content", "笔记内容不能为空。", 400)
    if len(content) > MAX_CONTENT_LENGTH:
        return _api_error("content_too_long", "笔记内容最多 2000 字。", 400)
    note = EpisodeNote.objects.create(
        student_id=student_id,
        school_name=school_name,
        course_key=course_key,
        course_title=course_title,
        episode_number=episode_number,
        position_seconds=position_seconds,
        content=content,
    )
    return _api_json(_note_dict(note), status=201)


def _list_notes(request, student_id: str, school_name: str):
    queryset = EpisodeNote.objects.filter(
        student_id=student_id, school_name=school_name,
    )
    course_key = str(request.GET.get("course_key") or "").strip()
    if course_key:
        queryset = queryset.filter(course_key=course_key)
    episode_number = _parse_int(request.GET.get("episode_number"))
    if episode_number is not None and episode_number is not _INVALID:
        queryset = queryset.filter(episode_number=episode_number)
    total = queryset.count()
    page, page_size = _parse_page(request)
    start = (page - 1) * page_size
    # 汇总页的课程筛选下拉：只含自己的课程（课程包 + 标题 + 条数）。
    courses = [
        {
            "course_key": row["course_key"],
            "course_title": row["course_title"] or "",
            "count": row["count"],
        }
        for row in EpisodeNote.objects.filter(
            student_id=student_id, school_name=school_name,
        ).values("course_key", "course_title").annotate(count=Count("id")).order_by("-count", "course_key")
    ]
    return _api_json({
        "student_id": student_id,
        "school_name": school_name,
        "page": page,
        "page_size": page_size,
        "total": total,
        "courses": courses,
        "notes": [_note_dict(note) for note in queryset.order_by("-created_at", "-id")[start:start + page_size]],
    })


# ---------------------------------------------------------------------------
# GET /api/notes/<note_id>/（单条）+ DELETE /api/notes/<note_id>/（删自己的）
# ---------------------------------------------------------------------------

@csrf_exempt
@require_http_methods(["GET", "DELETE"])
def note_detail(request, note_id: int):
    _user, _profile, student_id, school_name, error = _token_identity(request)
    if error is not None:
        return error
    note = _own_note(student_id, school_name, note_id)
    if note is None:
        return _api_error("note_not_found", "该笔记不存在。", 404)
    if request.method == "DELETE":
        note.delete()
        return _api_json({"deleted": True, "note_id": note_id})
    return _api_json(_note_dict(note))
