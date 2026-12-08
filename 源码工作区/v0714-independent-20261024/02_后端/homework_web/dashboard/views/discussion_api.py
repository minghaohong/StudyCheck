# -*- coding: utf-8 -*-
"""逐集问答讨论接口（0.15.0 L7 新增）：提问 / 回复 / 点赞 / 置顶 / 按集列出 / 未答列表，只新增。

- 只做“锚定到集号的问答”这个窄形态，绝不做全站通用论坛（通用交流在微
  信群里，N8 已明确不做）：问题挂在 (course_key, episode_number) 下，
  教师/同学可回，好问题可被教师置顶；讨论得分不计入成绩、不碰任何成绩口径。
- 鉴权仿照 L4 笔记接口（DeviceToken）：提问 / 点赞只对学生开放，复用
  ``library_api._token_identity``（无令牌 / 令牌无效 → 401，令牌非学生 →
  403，身份不一致 → 403）；回复对学生与教师开放；置顶与“未答问题”列表
  只对教师 / 管理员开放（``_teacher_identity``，同款 Bearer 解析 +
  角色检查）；按集列出与单条读对学生与教师都开放。
- 隔离与可见性：问答按设计就是同一集下共享的（教师答一次、后来的人都
  能看到），不像笔记那样只归本人；但写操作一律按令牌身份落作者，点赞
  一人一条只计一次（``EpisodeDiscussionLike`` 唯一约束），单条读 / 回
  复 / 点赞查不到目标时一律 404（不泄露他人内容以外的任何信息）。
- 只新增：不改现有任何表 / 接口；course_key 是字符串锚点，不设外键，
  问答不依赖认领关系存在；与进度、提交、出分零交集。
- 借鉴说明：锚定到集号的问答形态借自学习通“讨论”页与 Moodle 论坛、
  Open edX 内置讨论版的设计思路（只借思路）；本文件实现为自写，未抄代码。
"""
from __future__ import annotations

from django.db import transaction
from django.db.models import Count, F
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from accounts.models import Profile
from ..learning_dashboard_views import _authenticate_token
from ..models import EpisodeDiscussion, EpisodeDiscussionLike
from .api import _api_error, _api_json
from .common import _json_body
from .library_api import _parse_page, _token_identity

# 内容上限 2000 字；集号 1 起（与 L4 笔记同一上限口径）。
MAX_CONTENT_LENGTH = 2000
MAX_EPISODE_NUMBER = 100000


def _parse_int(raw, *, default=None):
    """解析整数：缺值给 default，解析失败给 _INVALID（调用方按 400 处理）。"""
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return _INVALID


_INVALID = object()


def _teacher_identity(request):
    """教师 / 管理员的 DeviceToken 身份。

    返回 ``(user, profile, error_response)``；``error_response`` 非空时
    调用方直接返回它。无令牌 / 令牌无效 → 401，令牌不是教师 / 管理员 → 403。
    """
    token, error = _authenticate_token(request)
    if token is None:
        message = "缺少设备令牌。" if error == "missing_token" else "设备令牌无效或已撤销。"
        return None, None, _api_error(error, message, 401)
    user = token.user
    profile = getattr(user, "profile", None)
    if profile is None or profile.role not in (Profile.Role.TEACHER, Profile.Role.ADMIN):
        return None, None, _api_error("not_a_teacher", "该令牌不是教师账号。", 403)
    return user, profile, None


def _any_identity(request):
    """学生或教师的 DeviceToken 身份。

    返回 ``(kind, user, profile, student_id, school_name, error_response)``；
    ``kind`` 为 ``"student"`` 或 ``"teacher"``。学生走 ``_token_identity``
    的完整口径（身份不一致 403、未登记身份 400）；教师走角色检查。
    """
    token, error = _authenticate_token(request)
    if token is None:
        message = "缺少设备令牌。" if error == "missing_token" else "设备令牌无效或已撤销。"
        return None, None, None, "", "", _api_error(error, message, 401)
    user = token.user
    profile = getattr(user, "profile", None)
    if profile is not None and profile.role in (Profile.Role.TEACHER, Profile.Role.ADMIN):
        return "teacher", user, profile, "", "", None
    _user, _profile, student_id, school_name, err = _token_identity(request)
    if err is not None:
        return None, None, None, "", "", err
    return "student", _user, _profile, student_id, school_name, None


def _teacher_display_name(user, profile) -> str:
    """教师在问答里的显示名：档案姓名 → 账号全名 → 用户名。"""
    if profile is not None:
        name = (getattr(profile, "student_name", "") or "").strip()
        if name:
            return name
    full_name = (user.get_full_name() or "").strip()
    return full_name or user.username


def _post_dict(post: EpisodeDiscussion, *, liked_ids=None, reply_count=None) -> dict:
    annotated = getattr(post, "reply_count", None)
    if reply_count is None:
        reply_count = annotated if annotated is not None else post.replies.count()
    return {
        "discussion_id": post.id,
        "course_key": post.course_key,
        "course_title": post.course_title or "",
        "episode_number": post.episode_number,
        "parent_id": post.parent_id,
        "author_kind": post.author_kind,
        "author_name": post.author_name,
        "school_name": post.school_name or "",
        "content": post.content,
        "like_count": post.like_count,
        "liked_by_me": bool(liked_ids and post.id in liked_ids),
        "is_pinned": post.is_pinned,
        "pinned_at": post.pinned_at.isoformat() if post.pinned_at else None,
        "reply_count": reply_count,
        "created_at": post.created_at.isoformat() if post.created_at else None,
        "updated_at": post.updated_at.isoformat() if post.updated_at else None,
    }


def _question_dict(question: EpisodeDiscussion, *, liked_ids=None) -> dict:
    """一个问题 + 其全部回复（回复按时间正序，最早的在最上面）。"""
    data = _post_dict(question, liked_ids=liked_ids)
    replies = list(question.replies.order_by("created_at", "id"))
    data["reply_count"] = len(replies)
    data["replies"] = [_post_dict(reply, liked_ids=liked_ids, reply_count=0) for reply in replies]
    return data


def _liked_ids_for(viewer_kind, student_id, school_name, posts) -> set:
    """学生视角的“哪些帖子我已点赞”；教师视角一律空集。"""
    if viewer_kind != "student":
        return set()
    visible_ids = [post.id for post in posts]
    for post in posts:
        visible_ids.extend(reply.id for reply in post.replies.all())
    return set(EpisodeDiscussionLike.objects.filter(
        discussion_id__in=visible_ids, student_id=student_id, school_name=school_name,
    ).values_list("discussion_id", flat=True))


def _validate_content(body) -> tuple[str | None, object]:
    """校验提问 / 回复正文：返回 (content, error_response)，通过时 error 为 None。"""
    content = str(body.get("content") or "").strip()
    if not content:
        return None, _api_error("empty_content", "内容不能为空。", 400)
    if len(content) > MAX_CONTENT_LENGTH:
        return None, _api_error("content_too_long", "内容最多 2000 字。", 400)
    return content, None


def _validate_episode_number(raw):
    """校验集号：返回 (episode_number, error_response)，通过时 error 为 None。"""
    episode_number = _parse_int(raw)
    if episode_number is _INVALID or episode_number is None or episode_number < 1 or episode_number > MAX_EPISODE_NUMBER:
        return None, _api_error("invalid_episode_number", "集号必须是 1 起的正整数。", 400)
    return episode_number, None


# ---------------------------------------------------------------------------
# POST /api/discussions/（提问，学生）+ GET /api/discussions/（按集列出，学生/教师）
# ---------------------------------------------------------------------------

@csrf_exempt
@require_http_methods(["GET", "POST"])
def discussions(request):
    if request.method == "POST":
        _user, _profile, student_id, school_name, error = _token_identity(request)
        if error is not None:
            return error
        return _ask_question(request, student_id, school_name)
    kind, _user, _profile, student_id, school_name, error = _any_identity(request)
    if error is not None:
        return error
    return _list_questions(request, kind, student_id, school_name)


def _ask_question(request, student_id: str, school_name: str):
    body = _json_body(request)
    course_key = str(body.get("course_key") or "").strip()[:120]
    if not course_key:
        return _api_error("missing_course_key", "缺少 course_key 参数。", 400)
    course_title = str(body.get("course_title") or "").strip()[:160]
    episode_number, error = _validate_episode_number(body.get("episode_number"))
    if error is not None:
        return error
    content, error = _validate_content(body)
    if error is not None:
        return error
    post = EpisodeDiscussion.objects.create(
        course_key=course_key,
        course_title=course_title,
        episode_number=episode_number,
        parent=None,
        author_kind=EpisodeDiscussion.AuthorKind.STUDENT,
        author_name=student_id,
        school_name=school_name,
        content=content,
    )
    return _api_json(_post_dict(post, reply_count=0), status=201)


def _list_questions(request, kind, student_id: str, school_name: str):
    course_key = str(request.GET.get("course_key") or "").strip()
    if not course_key:
        return _api_error("missing_course_key", "缺少 course_key 参数。", 400)
    episode_number, error = _validate_episode_number(request.GET.get("episode_number"))
    if error is not None:
        return error
    queryset = EpisodeDiscussion.objects.filter(
        parent__isnull=True, course_key=course_key, episode_number=episode_number,
    ).annotate(reply_count=Count("replies")).prefetch_related("replies").order_by(
        "-is_pinned", "-created_at", "-id",
    )
    total = queryset.count()
    page, page_size = _parse_page(request)
    start = (page - 1) * page_size
    page_questions = list(queryset[start:start + page_size])
    liked_ids = _liked_ids_for(kind, student_id, school_name, page_questions)
    return _api_json({
        "course_key": course_key,
        "episode_number": episode_number,
        "page": page,
        "page_size": page_size,
        "total": total,
        "unanswered_count": queryset.filter(reply_count=0).count(),
        "questions": [_question_dict(question, liked_ids=liked_ids) for question in page_questions],
    })


# ---------------------------------------------------------------------------
# GET /api/discussions/<discussion_id>/（单条，学生/教师）
# ---------------------------------------------------------------------------

@csrf_exempt
@require_http_methods(["GET"])
def discussion_detail(request, discussion_id: int):
    kind, _user, _profile, student_id, school_name, error = _any_identity(request)
    if error is not None:
        return error
    post = EpisodeDiscussion.objects.filter(id=discussion_id).prefetch_related("replies").first()
    if post is None:
        return _api_error("discussion_not_found", "该问答不存在。", 404)
    liked_ids = _liked_ids_for(kind, student_id, school_name, [post])
    if post.parent_id is None:
        return _api_json(_question_dict(post, liked_ids=liked_ids))
    return _api_json(_post_dict(post, liked_ids=liked_ids, reply_count=0))


# ---------------------------------------------------------------------------
# POST /api/discussions/<discussion_id>/replies/（回复，学生/教师）
# ---------------------------------------------------------------------------

@csrf_exempt
@require_http_methods(["POST"])
def discussion_replies(request, discussion_id: int):
    kind, user, profile, student_id, school_name, error = _any_identity(request)
    if error is not None:
        return error
    parent = EpisodeDiscussion.objects.filter(id=discussion_id).first()
    if parent is None:
        return _api_error("discussion_not_found", "该问题不存在。", 404)
    if parent.parent_id is not None:
        return _api_error("cannot_reply_to_reply", "只能回复问题，不能回复回复。", 400)
    body = _json_body(request)
    content, error = _validate_content(body)
    if error is not None:
        return error
    if kind == "teacher":
        author_kind = EpisodeDiscussion.AuthorKind.TEACHER
        author_name = _teacher_display_name(user, profile)
        author_school = (profile.school_name or "").strip() if profile else ""
    else:
        author_kind = EpisodeDiscussion.AuthorKind.STUDENT
        author_name = student_id
        author_school = school_name
    reply = EpisodeDiscussion.objects.create(
        course_key=parent.course_key,
        course_title=parent.course_title,
        episode_number=parent.episode_number,
        parent=parent,
        author_kind=author_kind,
        author_name=author_name,
        school_name=author_school,
        content=content,
    )
    return _api_json(_post_dict(reply, reply_count=0), status=201)


# ---------------------------------------------------------------------------
# POST /api/discussions/<discussion_id>/like/（点赞切换，学生）
# ---------------------------------------------------------------------------

@csrf_exempt
@require_http_methods(["POST"])
def discussion_like(request, discussion_id: int):
    _user, _profile, student_id, school_name, error = _token_identity(request)
    if error is not None:
        return error
    with transaction.atomic():
        post = EpisodeDiscussion.objects.select_for_update().filter(id=discussion_id).first()
        if post is None:
            return _api_error("discussion_not_found", "该问答不存在。", 404)
        _like, created = EpisodeDiscussionLike.objects.get_or_create(
            discussion=post, student_id=student_id, school_name=school_name,
        )
        if created:
            post.like_count = F("like_count") + 1
            liked = True
        else:
            _like.delete()
            post.like_count = F("like_count") - 1
            liked = False
        post.save(update_fields=("like_count",))
        post.refresh_from_db(fields=("like_count",))
        if post.like_count < 0:
            # 防御：计数绝不为负（正常切换流程到不了这里）。
            post.like_count = 0
            post.save(update_fields=("like_count",))
    return _api_json({
        "discussion_id": post.id,
        "liked": liked,
        "like_count": post.like_count,
    })


# ---------------------------------------------------------------------------
# POST /api/discussions/<discussion_id>/pin/（教师置顶 / 取消置顶，教师）
# ---------------------------------------------------------------------------

@csrf_exempt
@require_http_methods(["POST"])
def discussion_pin(request, discussion_id: int):
    _user, _profile, error = _teacher_identity(request)
    if error is not None:
        return error
    post = EpisodeDiscussion.objects.filter(id=discussion_id).first()
    if post is None:
        return _api_error("discussion_not_found", "该问答不存在。", 404)
    if post.parent_id is not None:
        return _api_error("cannot_pin_reply", "只能置顶问题，不能置顶回复。", 400)
    body = _json_body(request)
    pinned = body.get("pinned")
    if not isinstance(pinned, bool):
        return _api_error("invalid_pinned", "pinned 必须是 true 或 false。", 400)
    post.is_pinned = pinned
    post.pinned_at = timezone.now() if pinned else None
    post.save(update_fields=("is_pinned", "pinned_at"))
    return _api_json(_post_dict(post, reply_count=post.replies.count()))


# ---------------------------------------------------------------------------
# GET /api/teacher/discussions/unanswered/（教师端未答问题列表，教师）
# ---------------------------------------------------------------------------

@csrf_exempt
@require_http_methods(["GET"])
def unanswered_list(request):
    _user, _profile, error = _teacher_identity(request)
    if error is not None:
        return error
    queryset = EpisodeDiscussion.objects.filter(parent__isnull=True).annotate(
        reply_count=Count("replies"),
    ).filter(reply_count=0)
    course_key = str(request.GET.get("course_key") or "").strip()
    if course_key:
        queryset = queryset.filter(course_key=course_key)
    raw_episode = request.GET.get("episode_number")
    episode_number = None
    if raw_episode is not None and str(raw_episode).strip() != "":
        episode_number, error = _validate_episode_number(raw_episode)
        if error is not None:
            return error
        queryset = queryset.filter(episode_number=episode_number)
    queryset = queryset.order_by("created_at", "id")
    total = queryset.count()
    page, page_size = _parse_page(request)
    start = (page - 1) * page_size
    page_questions = list(queryset[start:start + page_size])
    return _api_json({
        "page": page,
        "page_size": page_size,
        "total": total,
        "course_key": course_key,
        "episode_number": episode_number,
        "questions": [_question_dict(question) for question in page_questions],
    })
