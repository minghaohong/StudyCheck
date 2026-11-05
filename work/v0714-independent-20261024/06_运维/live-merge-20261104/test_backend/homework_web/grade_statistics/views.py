from urllib.parse import urlencode

from django.conf import settings
from django.http import StreamingHttpResponse
from django.shortcuts import render

from accounts.models import Profile, role_for_user
from dashboard.access import roles_required
from dashboard.review_repository import ReviewDataError

from . import services

PAGE_SIZE = 25


def _scoped_filters(request) -> dict:
    """教师被限定在本人 profile.school_name；管理员不限制。"""
    filters = services.parse_filters(request.GET)
    role = role_for_user(request.user)
    if role != Profile.Role.ADMIN:
        teacher_school = ""
        profile = getattr(request.user, "profile", None)
        if profile is not None:
            teacher_school = (profile.school_name or "").strip()
        if teacher_school:
            filters["school"] = teacher_school
    return filters


def _paginate(items: list, page: int, per_page: int) -> tuple[list, int, int]:
    total = len(items)
    total_pages = max(1, (total + per_page - 1) // per_page)
    page = max(1, min(page, total_pages))
    start = (page - 1) * per_page
    return items[start:start + per_page], page, total_pages


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def statistics_page(request):
    filters = _scoped_filters(request)
    context = {
        "filters": filters,
        "summary": None,
        "rows": [],
        "page": 1,
        "total_pages": 1,
        "total_count": 0,
        "data_error": False,
        "final_status_options": services.FINAL_BUCKETS.items(),
        "filter_query": urlencode({k: v for k, v in filters.items() if v and k != "show_history"}),
    }
    try:
        context["summary"] = services.build_summary(settings.REVIEW_DATABASE_PATH, filters)
        rows = services.iter_enriched_rows(settings.REVIEW_DATABASE_PATH, filters)
        try:
            page_number = int(request.GET.get("page", 1))
        except (TypeError, ValueError):
            page_number = 1
        page_rows, page_number, total_pages = _paginate(rows, page_number, PAGE_SIZE)
        context["rows"] = page_rows
        context["page"] = page_number
        context["total_pages"] = total_pages
        context["total_count"] = len(rows)
    except ReviewDataError:
        context["data_error"] = True
    return render(request, "statistics/statistics.html", context)


@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def export_csv(request):
    filters = _scoped_filters(request)
    try:
        rows = services.iter_enriched_rows(settings.REVIEW_DATABASE_PATH, filters)
    except ReviewDataError:
        rows = []
    stream = services.csv_row_stream(rows)
    response = StreamingHttpResponse(stream, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="grade_statistics.csv"'
    response["X-Content-Type-Options"] = "nosniff"
    return response
