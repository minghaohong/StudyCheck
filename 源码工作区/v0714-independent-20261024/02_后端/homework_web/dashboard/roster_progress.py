"""Teacher view of the confirmed cross-school V11 free-arrangement roster."""

from collections import defaultdict
import json

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import render
from django.test import RequestFactory
from django.views.decorators.http import require_GET

from accounts.models import Profile, role_for_user
from .access import roles_required
from .models import Assignment, StudentGroup
from .progress import (
    V11_FREE_FIRST_WEEK_MARKDOWN,
    V11_FREE_FIRST_WEEK_TITLE,
    V11_FREE_FIRST_WEEK_VIDEO_COUNT,
    _profile_school_pool,
    _synced_v11_video_progress,
)
from .review_repository import ReviewDataError, _readonly_connection
from .v11_roster import ROSTER


def _managed_identities(user):
    """A teacher sees only students explicitly in their groups or assignments."""
    school = str(user.profile.school_name or "").strip()
    groups = StudentGroup.objects.filter(created_by=user, school_name=school, is_active=True)
    assignments = Assignment.objects.filter(created_by=user, school_name=school)
    pairs = set(groups.values_list("members__school_name", "members__student_name"))
    pairs.update(assignments.values_list("target_students__school_name", "target_students__student_name"))
    return {(str(s or "").strip(), str(n or "").strip()) for s, n in pairs if s and n}


def _identity_school(name, cloud, submissions, profiles):
    """Prefer the matching course profile; never merge ambiguous same-name identities."""
    sources = (
        {school for school, has_course in cloud.get(name, []) if has_course},
        {school for (person, school), count in submissions.items() if person == name and count[0]},
        profiles.get(name, set()),
        {school for school, _has_course in cloud.get(name, [])},
    )
    for schools in sources:
        if len(schools) == 1:
            return next(iter(schools))
        if len(schools) > 1:
            return ""
    return ""


def _summary(items):
    synced = [item for item in items if item["video"]["status"] == "synced"]
    watched = sum(item["video"]["completed"] for item in synced)
    return {
        "student_count": len(items),
        "synced_students": len(synced),
        "unknown_students": len(items) - len(synced),
        "submitted_students": sum(item["submission_attempts"] > 0 for item in items),
        "submission_attempts": sum(item["submission_attempts"] for item in items),
        "required_videos_per_student": V11_FREE_FIRST_WEEK_VIDEO_COUNT,
        "target_video_count": len(items) * V11_FREE_FIRST_WEEK_VIDEO_COUNT,
        "known_watched_count": watched,
        "known_target_video_count": len(synced) * V11_FREE_FIRST_WEEK_VIDEO_COUNT,
        "progress_percent": (
            round(100 * watched / (len(items) * V11_FREE_FIRST_WEEK_VIDEO_COUNT), 1)
            if items and len(synced) == len(items) else None
        ),
        "synced_only_progress_percent": (
            round(100 * watched / (len(synced) * V11_FREE_FIRST_WEEK_VIDEO_COUNT), 1)
            if synced else None
        ),
    }


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def v11_roster_progress(request):
    try:
        page = int(request.GET.get("page", 1))
        page_size = int(request.GET.get("page_size", 25))
        if page < 1 or not 1 <= page_size <= 100:
            raise ValueError
    except ValueError:
        return JsonResponse({"ok": False, "error": "invalid_pagination"}, status=400)
    cohorts = sorted({cohort for _number, cohort, _name in ROSTER})
    selected_cohort = str(request.GET.get("cohort") or "").strip()
    if selected_cohort and selected_cohort not in cohorts:
        return JsonResponse({"ok": False, "error": "invalid_cohort"}, status=400)
    role = role_for_user(request.user)
    managed = _managed_identities(request.user) if role != Profile.Role.ADMIN else None
    # [exclusions] V11 名单只有（编号，班级，姓名），没有学校：用姓名匹配
    # （只适用于这份 14 人已确认名单；龙静怡、萧诗琪、梁文铨 3 人被去掉）。
    # ROSTER 常量本身不动（它是已确认名单的历史快照），过滤放读取侧。
    from .exclusions import EXCLUDED_NAMES as _EXCLUDED_NAMES

    names = {name for _number, _cohort, name in ROSTER} - _EXCLUDED_NAMES
    try:
        with _readonly_connection(settings.REVIEW_DATABASE_PATH) as connection:
            placeholders = ",".join("?" for _ in names)
            cloud_rows = []
            if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='student_cloud_profiles'").fetchone():
                cloud_rows = connection.execute(
                    f"SELECT student_name, school_name, snapshot_json FROM student_cloud_profiles "
                    f"WHERE student_name IN ({placeholders})", tuple(sorted(names))
                ).fetchall()
            submission_rows = []
            if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='submissions'").fetchone():
                submission_rows = connection.execute(
                    "SELECT student_name, school_name, COUNT(*) AS attempts, MAX(received_at) AS last_at "
                    "FROM submissions WHERE assignment_key IN "
                    "(SELECT DISTINCT assignment_key FROM review_results WHERE assignment_name = ?) "
                    f"AND student_name IN ({placeholders}) GROUP BY student_name, school_name",
                    (V11_FREE_FIRST_WEEK_TITLE, *sorted(names)),
                ).fetchall()
            review_rows = connection.execute(
                "SELECT student_name, school_name, MAX(checked_at) AS last_at "
                "FROM review_results WHERE assignment_name = ? "
                f"AND student_name IN ({placeholders}) GROUP BY student_name, school_name",
                (V11_FREE_FIRST_WEEK_TITLE, *sorted(names)),
            ).fetchall()
    except ReviewDataError as error:
        return JsonResponse({"ok": False, "error": error.code}, status=503)

    cloud = defaultdict(list)
    for row in cloud_rows:
        try:
            snapshot = json.loads(row["snapshot_json"] or "{}")
        except (TypeError, ValueError):
            snapshot = {}
        progress = snapshot.get("progress") if isinstance(snapshot, dict) else None
        courses = progress.get("courses") if isinstance(progress, dict) else None
        has_course = isinstance(courses, dict) and any(
            isinstance(course, dict)
            and str(course.get("markdown_path") or "").replace("\\", "/").rsplit("/", 1)[-1] == V11_FREE_FIRST_WEEK_MARKDOWN
            for course in courses.values()
        )
        cloud[str(row["student_name"] or "").strip()].append((str(row["school_name"] or "").strip(), has_course))
    submissions = {
        (str(row["student_name"] or "").strip(), str(row["school_name"] or "").strip()):
        (int(row["attempts"]), str(row["last_at"] or "")) for row in submission_rows
    }
    for row in review_rows:
        key = (str(row["student_name"] or "").strip(), str(row["school_name"] or "").strip())
        submissions.setdefault(key, (1, str(row["last_at"] or "")))
    profiles = defaultdict(set)
    for school, name in Profile.objects.filter(role=Profile.Role.STUDENT, student_name__in=names).values_list("school_name", "student_name"):
        if school:
            profiles[str(name).strip()].add(str(school).strip())

    identities = []
    for number, cohort, name in ROSTER:
        school = _identity_school(name, cloud, submissions, profiles)
        if managed is not None and (school, name) not in managed:
            continue
        identities.append((number, cohort, name, school))
    schools = defaultdict(set)
    for _number, _cohort, name, school in identities:
        if school:
            schools[school].add(name)
    synced_video = {}
    try:
        for school, school_names in schools.items():
            # 档案可能登记在同校另一种写法下（如「XX学院三水校区」），按同一所学校
            # 的写法组一起读，否则这份名单页也会显示「未知」。
            synced = _synced_v11_video_progress(
                settings.REVIEW_DATABASE_PATH,
                _profile_school_pool(settings.REVIEW_DATABASE_PATH, {school}),
                set(school_names),
            )
            synced_video.update({(school, name): value for (_profile_school, name), value in synced.items()})
    except ReviewDataError:
        synced_video = {}

    all_items = []
    for number, cohort, name, school in identities:
        attempts, last_at = submissions.get((name, school), (0, ""))
        all_items.append({
            "roster_number": number, "cohort": cohort, "student_name": name,
            "school_name": school or None,
            "identity_status": "matched" if school else "school_unconfirmed",
            "submission_attempts": attempts,
            "submission_status": "submitted" if attempts else "not_submitted",
            "last_submitted_at": last_at or None,
            "video": synced_video.get((school, name)) or {
                "status": "unknown", "total": V11_FREE_FIRST_WEEK_VIDEO_COUNT,
                "completed": None, "progress_percent": None,
                "homework_filled_count": None, "last_learning_at": None, "synced_at": None,
            },
        })
    group_rows = []
    for cohort in cohorts:
        members = [item for item in all_items if item["cohort"] == cohort]
        if members:
            group_rows.append({"cohort": cohort, **_summary(members)})
    visible_items = [item for item in all_items if not selected_cohort or item["cohort"] == selected_cohort]
    total = len(visible_items)
    return JsonResponse({
        "ok": True, "assignment_name": V11_FREE_FIRST_WEEK_TITLE,
        "scope": "all_roster" if managed is None else "managed_students_only",
        "cohorts": cohorts, "selected_cohort": selected_cohort or None,
        "summary": _summary(visible_items), "groups": group_rows,
        "page": page, "page_size": page_size, "total": total,
        "total_pages": max(1, (total + page_size - 1) // page_size),
        "items": visible_items[(page - 1) * page_size:page * page_size],
    })


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def v11_roster_page(request):
    internal = RequestFactory().get("/teacher/api/v11-group-progress", data=request.GET)
    internal.user = request.user
    response = v11_roster_progress(internal)
    payload = json.loads(response.content)
    return render(request, "dashboard/v11_group_progress.html", {
        "payload": payload if response.status_code == 200 else None,
        "error": payload.get("error") if response.status_code != 200 else None,
        "cohort_options": sorted({cohort for _number, cohort, _name in ROSTER}),
        "selected_cohort": str(request.GET.get("cohort") or ""),
    })
