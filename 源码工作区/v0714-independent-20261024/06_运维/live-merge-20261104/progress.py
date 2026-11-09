"""Read-only, opt-in homework submission progress for teacher API."""

from collections import defaultdict
import json
import re
import statistics
from datetime import datetime, timedelta, timezone

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import render
from django.test import RequestFactory
from django.views.decorators.http import require_GET

from accounts.models import Profile, role_for_user
from . import assignment_names, audience, school_identity
from .access import roles_required
from .models import Assignment, StudentGroup, TeacherFeedback
from .review_repository import ReviewDataError, _readonly_connection, list_latest_records


V11_FREE_FIRST_WEEK_TITLE = "Codex课程完整实施手册_V11_第1周_自由安排_20261025-b0fb59c373"
V11_FREE_FIRST_WEEK_VIDEO_COUNT = 121
V11_FREE_FIRST_WEEK_MARKDOWN = V11_FREE_FIRST_WEEK_TITLE + ".md"


def _visible_schools(user, role):
    if role == Profile.Role.ADMIN:
        return None
    schools = set(Assignment.objects.filter(created_by=user).exclude(school_name="")
                  .values_list("school_name", flat=True))
    own_school = (user.profile.school_name or "").strip()
    if own_school:
        schools.add(own_school)
    return schools


def _school_in_scope(school, visible_schools):
    """学校写法是否落在教师可见范围内。

    同一所学校的另一种写法（「广州工商学院」与「广州工商学院三水校区」）算同一
    范围，否则教师在 A 写法下永远看不到 B 写法落库的记录。跨校不放宽：
    只有归一层认定为同一所学校时才通过。
    """
    text = str(school or "").strip()
    if visible_schools is None:
        return True
    if not text:
        return False
    if text in visible_schools:
        return True
    return bool(school_identity.schools_for(text, visible_schools))


def _school_matches(candidate, requested):
    """指定的学校筛选是否应包含 candidate 这个写法。空筛选表示不限。"""
    target = str(requested or "").strip()
    text = str(candidate or "").strip()
    if not target:
        return True
    return bool(school_identity.match_strength(text, target))


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def homework_progress_page(request):
    """Teacher-facing view over the two read-only progress APIs."""
    role = role_for_user(request.user)
    mode = request.GET.get("mode", "imported")
    if mode not in ("imported", "assigned"):
        mode = "imported"
    school = (request.GET.get("school_name") or "").strip()
    visible_schools = _visible_schools(request.user, role)
    if school and not _school_in_scope(school, visible_schools):
        return JsonResponse({"ok": False, "error": "forbidden_scope"}, status=403)
    imported_options = []
    school_options = []
    source_error = ""
    try:
        with _readonly_connection(settings.REVIEW_DATABASE_PATH) as connection:
            school_options = [str(row[0]) for row in connection.execute(
                "SELECT DISTINCT school_name FROM review_results WHERE school_name <> '' ORDER BY school_name"
            ) if _school_in_scope(str(row[0]), visible_schools)]
            options = connection.execute(
                "SELECT school_name, assignment_name, MAX(checked_at) AS latest FROM review_results "
                "WHERE assignment_name <> '' GROUP BY school_name, assignment_name ORDER BY latest DESC"
            )
            imported_options = list(dict.fromkeys(str(row[1]) for row in options
                if _school_matches(row[0], school)
                and _school_in_scope(str(row[0]), visible_schools)))[:200]
    except ReviewDataError as error:
        source_error = error.code
    selected_name = (request.GET.get("assignment_name") or "").strip()
    if not selected_name and V11_FREE_FIRST_WEEK_TITLE in imported_options:
        selected_name = V11_FREE_FIRST_WEEK_TITLE
    elif not selected_name and imported_options:
        selected_name = imported_options[0]

    assignment_options = Assignment.objects.all()
    if role != Profile.Role.ADMIN:
        # 同一教师可以在不同学校分别发布同一课程，进度查询要能一起选中。
        assignment_options = assignment_options.filter(created_by=request.user)
    assignment_options = assignment_options.order_by("-id")[:200]
    student_options = Profile.objects.filter(role=Profile.Role.STUDENT, user__is_active=True)
    group_options = StudentGroup.objects.filter(is_active=True)
    if role != Profile.Role.ADMIN:
        group_options = group_options.filter(created_by=request.user)
        student_options = student_options.filter(school_name__in=visible_schools)
    student_options = student_options.order_by("school_name", "student_name")
    group_options = group_options.order_by("school_name", "name")

    payload = None
    error = source_error
    if not error and (selected_name if mode == "imported" else request.GET.getlist("assignment_ids")):
        params = request.GET.copy()
        params["school_name"] = school
        if mode == "imported":
            params["assignment_name"] = selected_name
            path = "/teacher/api/imported-homework-progress"
            endpoint = imported_homework_progress
        else:
            path = "/teacher/api/homework-progress"
            endpoint = teacher_homework_progress
        internal_request = RequestFactory().get(path, data=params)
        internal_request.user = request.user
        response = endpoint(internal_request)
        payload = json.loads(response.content)
        if response.status_code != 200:
            error = payload.get("error", "query_failed")
            payload = None
    # 个人逐集作业成绩跟踪：独立于上方查询表单，始终计算；算不出来只记错，
    # 不影响本页原有查询结果的渲染。
    grade_tracking = None
    grade_error = ""
    try:
        grade_tracking = _grade_tracking_data(
            settings.REVIEW_DATABASE_PATH, visible_schools,
            None if role == Profile.Role.ADMIN else request.user,
        )
    except ReviewDataError as error:
        grade_error = error.code
    except Exception:
        grade_error = "grade_tracking_failed"
    return render(request, "dashboard/homework_progress.html", {
        "mode": mode, "school": school, "selected_name": selected_name,
        "selected_assignment_ids": request.GET.getlist("assignment_ids"),
        "selected_student_ids": request.GET.getlist("student_ids"),
        "selected_group_ids": request.GET.getlist("group_ids"),
        "selected_student_names": request.GET.get("student_names", ""),
        "imported_options": imported_options, "school_options": school_options,
        "assignment_options": assignment_options,
        "student_options": student_options, "group_options": group_options,
        "payload": payload, "error": error, "is_admin": role == Profile.Role.ADMIN,
        "grade_tracking": grade_tracking, "grade_error": grade_error,
    })


def _ids(params, name):
    raw = params.getlist(name) + params.getlist(name + "[]")
    if len(raw) == 1:
        raw = raw[0].split(",")
    if not raw or len(raw) > 200:
        raise ValueError(name)
    try:
        values = {int(value) for value in raw}
    except (TypeError, ValueError):
        raise ValueError(name) from None
    if not values or any(value <= 0 for value in values):
        raise ValueError(name)
    return values


def _optional_ids(params, name):
    if name not in params and name + "[]" not in params:
        return None
    return _ids(params, name)


def _latest_submissions(path, assignment_keys=None):
    """Latest accepted ledger row per identity/task; legacy review rows remain fallback.

    ``assignment_keys`` 传 None 表示不限作业，用于按学生反查。
    """
    with _readonly_connection(path) as connection:
        exists = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='submissions'").fetchone()
        if not exists:
            return {}
        if assignment_keys is None:
            rows = connection.execute(
                "SELECT id, school_name, student_name, assignment_key, received_at, review_result_id "
                "FROM submissions ORDER BY received_at DESC, id DESC"
            ).fetchall()
        else:
            placeholders = ",".join("?" for _ in assignment_keys)
            rows = connection.execute(
                f"SELECT id, school_name, student_name, assignment_key, received_at, review_result_id "
                f"FROM submissions WHERE assignment_key IN ({placeholders}) "
                "ORDER BY received_at DESC, id DESC", tuple(assignment_keys)
            ).fetchall()
    latest = {}
    for row in rows:
        key = (str(row["school_name"] or "").strip(), str(row["student_name"] or "").strip(),
               str(row["assignment_key"] or "").strip())
        latest.setdefault(key, (str(row["received_at"] or "").strip(), row["review_result_id"]))
    return latest


def _known_submission_keys(path, candidates):
    """这些候选作业标识里，哪些真的在提交台账出现过。"""
    keys = {str(item).strip() for item in candidates if str(item).strip()}
    if not keys:
        return set()
    with _readonly_connection(path) as connection:
        if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='submissions'").fetchone():
            return set()
        placeholders = ",".join("?" for _ in keys)
        return {str(row[0]).strip() for row in connection.execute(
            f"SELECT DISTINCT assignment_key FROM submissions WHERE assignment_key IN ({placeholders})",
            tuple(sorted(keys)),
        )}


def _submission_attempt_counts(path, assignment_keys=None):
    with _readonly_connection(path) as connection:
        if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='submissions'").fetchone():
            return {}
        if assignment_keys is None:
            rows = connection.execute(
                "SELECT school_name, student_name, assignment_key, COUNT(*) AS attempts "
                "FROM submissions GROUP BY school_name, student_name, assignment_key"
            ).fetchall()
        else:
            placeholders = ",".join("?" for _ in assignment_keys)
            rows = connection.execute(
                f"SELECT school_name, student_name, assignment_key, COUNT(*) AS attempts "
                f"FROM submissions WHERE assignment_key IN ({placeholders}) "
                "GROUP BY school_name, student_name, assignment_key", tuple(assignment_keys)
            ).fetchall()
    return {(str(row["school_name"] or "").strip(), str(row["student_name"] or "").strip(),
             str(row["assignment_key"] or "").strip()): int(row["attempts"]) for row in rows}


def _review_extras(path, school, assignment_keys):
    """Optional review evidence; older receiver schemas do not have extra_json.

    学校筛选按归一化比较，避免「广州工商学院」查不到「广州工商学院三水校区」落库的
    同一份证据；学校为空时不限。
    """
    with _readonly_connection(path) as connection:
        columns = {str(row["name"]) for row in connection.execute("PRAGMA table_info(review_results)")}
        if "extra_json" not in columns:
            return {}
        placeholders = ",".join("?" for _ in assignment_keys)
        rows = connection.execute(
            f"SELECT id, school_name, extra_json FROM review_results "
            f"WHERE assignment_key IN ({placeholders})", tuple(assignment_keys)
        ).fetchall()
    return {int(row["id"]): row["extra_json"] for row in rows
            if _school_matches(row["school_name"], school)}


def _card_evidence(extra_json):
    """Extract only card IDs explicitly mentioned by review text, never completion."""
    empty = {"mentioned_card_ids": [], "declared_video_count": None}
    try:
        extra = json.loads(extra_json or "{}")
    except (TypeError, ValueError):
        return empty
    evidence = extra.get("evidence") if isinstance(extra, dict) else None
    lines = evidence.get("review_evidence") if isinstance(evidence, dict) else None
    if not isinstance(lines, list):
        return empty
    card_ids = set()
    declared = None
    for line in lines:
        if not isinstance(line, str):
            continue
        if declared is None:
            match = re.search(r"本次提交视频数量为\s*(\d+)", line)
            if match:
                declared = int(match.group(1))
        for match in re.finditer(r"(?<![A-Za-z0-9])L(\d{3})(?!\d)", line):
            number = int(match.group(1))
            if 1 <= number <= 999:
                card_ids.add(f"L{number:03d}")
    return {"mentioned_card_ids": sorted(card_ids), "declared_video_count": declared}


def _v11_snapshot_progress(row):
    """把一份学生云档案解析成 V11 第一周进度；结构不完整时返回 None。"""
    try:
        snapshot = json.loads(row["snapshot_json"] or "{}")
    except (TypeError, ValueError):
        return None
    courses = (snapshot.get("progress") or {}).get("courses") if isinstance(snapshot, dict) else None
    if not isinstance(courses, dict):
        return None
    for course in courses.values():
        if not isinstance(course, dict):
            continue
        basename = str(course.get("markdown_path") or "").replace("\\", "/").rsplit("/", 1)[-1]
        if basename != V11_FREE_FIRST_WEEK_MARKDOWN:
            continue
        raw_items = course.get("items")
        items = raw_items.values() if isinstance(raw_items, dict) else raw_items if isinstance(raw_items, list) else []
        numbered = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            try:
                number = int(item.get("video_number") or item.get("index") or 0)
            except (TypeError, ValueError):
                continue
            if 1 <= number <= V11_FREE_FIRST_WEEK_VIDEO_COUNT and number not in numbered:
                numbered[number] = item
        # 档案卡片不全时不能按 121 条算分母，但也不能整份丢掉：学生刚开始做时
        # 只会有少量卡片，丢掉他就等于「做了却完全看不见」。
        if not numbered:
            continue
        complete = len(numbered) == V11_FREE_FIRST_WEEK_VIDEO_COUNT
        total = V11_FREE_FIRST_WEEK_VIDEO_COUNT if complete else len(numbered)
        completed = []
        homework_filled = []
        last_events = []
        for number, item in numbered.items():
            summary = item.get("watch_summary") if isinstance(item.get("watch_summary"), dict) else {}
            try:
                effective = float(summary.get("effective_watch_ratio") or 0)
                position = float(summary.get("max_position_ratio") or 0)
            except (TypeError, ValueError):
                effective = position = 0
            if item.get("completed") is True and effective >= 0.85 and position >= 0.90:
                completed.append(f"L{number:03d}")
            if item.get("homework_status") == "completed":
                homework_filled.append(f"L{number:03d}")
            event = str(summary.get("last_event_at") or item.get("completed_at") or "").strip()
            if event:
                last_events.append(event)
        return {
            "status": "synced" if complete else "partial",
            "reason": None, "source": "student_cloud_profile",
            "total": total, "completed": len(completed),
            "progress_percent": round(100 * len(completed) / total, 1) if total else 0.0,
            "completed_card_ids": sorted(completed),
            "homework_filled_count": len(homework_filled),
            "homework_filled_card_ids": sorted(homework_filled),
            "last_learning_at": max(last_events) if last_events else None,
            "synced_at": str(row["updated_at"] or ""),
            "profile_school_name": str(row["school_name"] or "").strip(),
        }
    return None


def _synced_v11_video_progress(path, schools, student_names=None, limit=2000):
    """Read the opt-in cloud profile snapshot without treating saved work as submitted.

    学生账号与学习档案可能各用一套学校写法：同一个人的两份档案分属「广州工商学院」
    和「广州工商学院三水校区」。只按一个写法取，就会漏掉更新更全的那份，教师端
    一直显示「未知」。这里按学校写法组一次取回，同一个人取「进度更完整、更新更晚」
    的那份，并把档案实际登记的写法透出，方便人工核对。

    ``student_names`` 传空表示不限姓名，用于发现「本地有档案但服务端没有提交」的学生。
    """
    school_list = sorted({str(item).strip() for item in schools if str(item).strip()})
    if not school_list:
        return {}
    with _readonly_connection(path) as connection:
        if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='student_cloud_profiles'").fetchone():
            return {}
        school_placeholders = ",".join("?" for _ in school_list)
        clauses = [f"school_name IN ({school_placeholders})"]
        params: list[object] = list(school_list)
        if student_names:
            placeholders = ",".join("?" for _ in student_names)
            clauses.append(f"student_name IN ({placeholders})")
            params.extend(sorted(student_names))
        rows = connection.execute(
            f"SELECT student_name, school_name, snapshot_json, updated_at FROM student_cloud_profiles "
            f"WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC LIMIT ?",
            (*params, int(limit)),
        ).fetchall()
    result = {}
    for row in rows:
        parsed = _v11_snapshot_progress(row)
        if parsed is None:
            continue
        identity = (str(row["school_name"] or "").strip(), str(row["student_name"]).strip())
        previous = result.get(identity)
        if previous is None or (parsed["completed"], parsed["synced_at"]) > (previous["completed"], previous["synced_at"]):
            result[identity] = parsed
    return result


def _profile_school_pool(path, schools):
    """把学校写法扩展到学习档案库里实际出现过的同校写法。

    账号库写「广州工商学院」，档案却存在「广州工商学院三水校区」时，只按账号
    写法去查档案永远查不到。这里只在同一所学校的写法之间扩展，不跨校。
    """
    base = {str(item).strip() for item in schools if str(item).strip()}
    if not base:
        return set()
    with _readonly_connection(path) as connection:
        if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='student_cloud_profiles'").fetchone():
            return base
        stored = {str(row[0]).strip() for row in connection.execute(
            "SELECT DISTINCT school_name FROM student_cloud_profiles WHERE school_name <> ''")}
    pool = set(base)
    for school in base:
        pool.update(other for other, _ in school_identity.schools_for(school, stored))
    return pool


def _seen_progress(video):
    """进度条①：学生端看到的完成度（来自个人云档案）。

    「学生看到 40/121」和「服务端收到提交」是两件不同的事，必须分开显示。
    没有档案时返回 percent=None，前端画空条而不是画 0%，避免误读成「一点没做」。
    """
    video = video or {}
    status = str(video.get("status") or "unknown")
    total = video.get("total")
    if status in ("synced", "partial") and total:
        return {
            "percent": video.get("progress_percent"),
            "done": video.get("completed"),
            "total": total,
            "status": status,
            "source": "student_cloud_profile",
            "label": "学生端学习进度",
        }
    return {
        "percent": None, "done": None, "total": total,
        "status": status, "source": "student_cloud_profile",
        "label": "学生端学习进度",
    }


def _submitted_progress(done, total, note=""):
    """进度条②：服务端实收的正式提交。

    ``total`` 为空（导入任务没有名单分母）时退化成 0 / 100，
    只表达「交没交」，不假装知道交了几分之几。
    """
    done = int(done or 0)
    if total:
        percent = round(100 * done / total, 1)
        label = f"{done} / {total}"
    else:
        percent = 100.0 if done else 0.0
        label = "已提交" if done else "未提交"
    return {
        "percent": percent, "done": done, "total": total,
        "status": "submitted" if done else "not_submitted",
        "source": "server_submission_ledger",
        "label": "服务端正式提交",
        "note": note or "以服务端收到的正式提交为准",
    }


def _profiles_by_name(profiles):
    grouped = defaultdict(list)
    for (school, name), value in profiles.items():
        grouped[name].append((school, value))
    return grouped


def _best_profile(identity, grouped):
    """按身份取最合适的档案。

    候选只包含同校或同校其它写法（不同校已在过滤时排除），因此优先取「进度更
    完整、更新更晚」的那份；两者相同才偏好学校写法与账号一致的那份。反过来先
    比学校写法，会让旧档案压住新的，正是学生看到「我的进度没同步」的成因。
    """
    school, name = identity
    best = None
    for other_school, value in grouped.get(name, ()):
        if other_school != school and not school_identity.match_strength(other_school, school):
            continue
        rank = (value["completed"], value["synced_at"], other_school == school)
        if best is None or rank > best[0]:
            best = (rank, value)
    return best[1] if best else None



def _assignment_scope_names(assignments):
    """每份作业可能对应到学生端的哪些作业名。

    学生端的 ``assignment_key`` 是 ``stable_assignment_id()`` 按本机配置或 md 内容算出的
    10 位 hash，每个学生都不一样，和教师端的公开编号完全不在一个体系。唯一能跨过去的
    只有「下发给客户端的作业名」，也就是 ``source_filename``；没有源文件时客户端拿到的是
    ``{assignment_id}.md``。
    """
    result = {}
    for assignment in assignments:
        names = set()
        for value in (getattr(assignment, "source_filename", ""), getattr(assignment, "title", "")):
            text = str(value or "").strip()
            if not text or not assignment_names.looks_safe(text):
                continue
            basename = text.replace("\\", "/").rsplit("/", 1)[-1].strip()
            names.add(basename)
            if basename.lower().endswith((".md", ".markdown")):
                names.add(basename.rsplit(".", 1)[0])
        public_id = str(getattr(assignment, "assignment_id", "") or "").strip()
        if public_id:
            names.add(public_id)
        result[int(assignment.pk)] = sorted(names)
    return result


def _keys(params):
    raw = params.getlist("assignment_keys") + params.getlist("assignment_keys[]")
    if len(raw) == 1:
        raw = raw[0].split(",")
    values = {str(item).strip() for item in raw}
    if not values or "" in values or len(values) > 200 or any(len(item) > 256 for item in values):
        raise ValueError
    return values


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def imported_homework_progress(request):
    """Submitted-only view for locally imported tasks lacking a distribution roster."""
    try:
        assignment_name = str(request.GET.get("assignment_name") or "").strip()
        if assignment_name and len(assignment_name) > 256:
            raise ValueError
        keys = _keys(request.GET) if not assignment_name else None
        page = int(request.GET.get("page", 1))
        page_size = int(request.GET.get("page_size", 25))
        if page < 1 or not 1 <= page_size <= 100:
            raise ValueError
    except ValueError:
        return JsonResponse({"ok": False, "error": "invalid_query"}, status=400)
    role = role_for_user(request.user)
    school = str(request.GET.get("school_name") or "").strip()
    visible_schools = _visible_schools(request.user, role)
    if school and not _school_in_scope(school, visible_schools):
        return JsonResponse({"ok": False, "error": "forbidden_scope"}, status=403)
    if visible_schools == set():
        return JsonResponse({"ok": False, "error": "forbidden_scope"}, status=403)
    allowed_pairs = None
    name_variants = []
    if assignment_name:
        try:
            with _readonly_connection(settings.REVIEW_DATABASE_PATH) as connection:
                # 学生在 Windows 上另存副本会把同一个 md 变成 X_1_ / X (1) / X - 副本，
                # 同步上来就是另一个作业名。按内容 hash 归并后，选一个名就能带出全部副本，
                # 否则同一份作业会被拆成两组、教师只看到一半人。
                stored_names = [str(row[0]) for row in connection.execute(
                    "SELECT DISTINCT assignment_name FROM review_results WHERE assignment_name <> ''")]
                name_variants = assignment_names.variants_for(assignment_name, stored_names)
                placeholders = ",".join("?" for _ in name_variants)
                allowed_pairs = {(str(row[0]), str(row[1])) for row in connection.execute(
                    f"SELECT DISTINCT school_name, assignment_key FROM review_results "
                    f"WHERE assignment_name IN ({placeholders})", tuple(name_variants)
                ) if row[1] and _school_matches(row[0], school)
                    and _school_in_scope(row[0], visible_schools)}
                keys = {key for _, key in allowed_pairs}
        except ReviewDataError as error:
            return JsonResponse({"ok": False, "error": error.code}, status=503)
        if not keys:
            return JsonResponse({"ok": False, "error": "assignment_not_found"}, status=404)
    names = request.GET.getlist("student_names") + request.GET.getlist("student_names[]")
    if len(names) == 1:
        names = names[0].split(",")
    names = {name.strip() for name in names if name.strip()}
    if len(names) > 200:
        return JsonResponse({"ok": False, "error": "invalid_student_names"}, status=400)
    try:
        ledger = _latest_submissions(settings.REVIEW_DATABASE_PATH, keys)
        attempt_counts = _submission_attempt_counts(settings.REVIEW_DATABASE_PATH, keys)
        review_extras = _review_extras(settings.REVIEW_DATABASE_PATH, school, keys)
        records = list_latest_records(settings.REVIEW_DATABASE_PATH)
    except ReviewDataError as error:
        return JsonResponse({"ok": False, "error": error.code}, status=503)
    latest = {}
    for record in records:
        key = (record.school_name, record.student_name, record.assignment_key)
        if record.assignment_key in keys and (allowed_pairs is None or (record.school_name, record.assignment_key) in allowed_pairs) and (key not in latest or
            (record.updated_at, record.id) > (latest[key].updated_at, latest[key].id)):
            latest[key] = record
    submission_keys = {key for key in ledger | latest
                       if (allowed_pairs is None or (key[0], key[2]) in allowed_pairs)
                       and _school_matches(key[0], school)
                       and _school_in_scope(key[0], visible_schools)
                       and (not names or key[1] in names)}
    synced_video = {}
    profile_only = []
    # 副本写法（X_1_ / X (1)）也属于同一份 V11 课程，归并键相同即视为同一课程。
    is_v11_course = bool(assignment_name) and (
        assignment_names.normalize_assignment_name(assignment_name)
        == assignment_names.normalize_assignment_name(V11_FREE_FIRST_WEEK_TITLE))
    if is_v11_course:
        profile_schools = {key[0] for key in submission_keys}
        if allowed_pairs:
            profile_schools |= {pair_school for pair_school, _ in allowed_pairs}
        account_schools = set(Profile.objects.filter(role=Profile.Role.STUDENT)
                              .exclude(school_name="")
                              .values_list("school_name", flat=True).distinct())
        profile_schools |= {item for item in account_schools if _school_in_scope(item, visible_schools)}
        try:
            all_profiles = _synced_v11_video_progress(
                settings.REVIEW_DATABASE_PATH,
                _profile_school_pool(settings.REVIEW_DATABASE_PATH, profile_schools),
            )
        except ReviewDataError:
            # 档案库可缺失；此时只是没有观看进度，不影响提交记录本身。
            all_profiles = {}
        grouped = _profiles_by_name(all_profiles)
        submitted_identities = {key[:2] for key in submission_keys}
        for identity in submitted_identities:
            best = _best_profile(identity, grouped)
            if best is not None:
                synced_video[identity] = best
        # 「本地有进度、服务端没有正式提交」是学生最常申诉的一种状态：他确实看过、
        # 填过，但提交没到服务器。以前这类人完全不出现在教师页面，只能靠逐个问。
        for (profile_school, profile_name) in sorted(all_profiles):
            if not _school_in_scope(profile_school, visible_schools):
                continue
            if names and profile_name not in names:
                continue
            if any(other_name == profile_name
                   and school_identity.match_strength(profile_school, other_school)
                   for other_school, other_name in submitted_identities):
                continue
            value = all_profiles[(profile_school, profile_name)]
            # 连同 video 的全部字段一起保留，后续要并入主表直接展示。
            profile_only.append({**value, "school_name": profile_school, "student_name": profile_name})
        # 同一个人的档案可能分属同校两种写法（「广州工商学院」与「广州工商学院三水校区」）。
        # 不归并就会出现两行同名不同校，教师会以为有两个学生。只在校名互为同一所学校时归并，
        # 同名不同校的真实两个人仍然分开。
        merged_entries = []
        for entry in profile_only:
            target = None
            for existing in merged_entries:
                if (existing["student_name"] == entry["student_name"]
                        and school_identity.match_strength(existing["school_name"], entry["school_name"])):
                    target = existing
                    break
            if target is None:
                record_entry = dict(entry)
                record_entry["school_aliases"] = [entry["school_name"]]
                merged_entries.append(record_entry)
                continue
            target["school_aliases"].append(entry["school_name"])
            if (entry["completed"], entry["synced_at"]) > (target["completed"], target["synced_at"]):
                aliases = target["school_aliases"]
                target.update(entry)
                target["school_aliases"] = aliases
        profile_only = merged_entries
        profile_only.sort(key=lambda item: (item["last_learning_at"] or "", item["completed"]), reverse=True)
        profile_only = profile_only[:50]
    # 有本地进度但服务端没有提交的学生也要能进这张表：教师需要在同一页同时看到
    # 「实时完成」和「正式提交」两个维度，否则「做了没交」的人等于隐形。
    profile_names = {key[1] for key in submission_keys} | {entry["student_name"] for entry in profile_only}
    profiles = {(item.school_name, item.student_name): item for item in Profile.objects.filter(
        role=Profile.Role.STUDENT, student_name__in=profile_names
    )}
    feedback = {}
    for item in TeacherFeedback.objects.filter(assignment_key__in=keys).order_by("-created_at", "-id"):
        feedback.setdefault((item.school_name, item.student_name, item.assignment_key), item)
    by_student = defaultdict(list)
    attempts_by_student = defaultdict(int)
    for key in sorted(submission_keys):
        identity = key[:2]
        attempts_by_student[identity] += attempt_counts.get(key, 1)
        row = ledger.get(key)
        record = latest.get(key)
        current_review_id = row[1] if row is not None else (record.id if record else None)
        decision = feedback.get(key)
        if not decision or decision.review_record_id != current_review_id:
            status = "pending_review"
        elif decision.decision == TeacherFeedback.Decision.APPROVED:
            status = "approved"
        elif decision.decision == TeacherFeedback.Decision.RETURNED:
            status = "needs_revision"
        else:
            status = "pending_review"
        by_student[identity].append({"assignment_key": key[2], "status": status,
                                   "submitted_at": row[0] if row is not None else (record.checked_at if record else None),
                                   "card_evidence": _card_evidence(review_extras.get(current_review_id))})
    items = []
    expected_videos = V11_FREE_FIRST_WEEK_VIDEO_COUNT if is_v11_course else None
    for (student_school, name), details in sorted(by_student.items()):
        if assignment_name and details:
            current = max(details, key=lambda item: item["submitted_at"] or "")
            mentioned = sorted({card for detail in details for card in detail["card_evidence"]["mentioned_card_ids"]})
            details = [{"assignment_name": assignment_name, "assignment_keys": sorted(item["assignment_key"] for item in details),
                        "status": current["status"], "submitted_at": current["submitted_at"],
                        "card_evidence": {"mentioned_card_ids": mentioned,
                                          "declared_video_count": current["card_evidence"]["declared_video_count"]}}]
        profile = profiles.get((student_school, name))
        video = synced_video.get((student_school, name)) or {
            "status": "unsupported", "reason": "No matching synchronized per-video profile for this task",
            "total": expected_videos, "completed": None,
            "progress_percent": None, "last_learning_at": None,
        }
        items.append({"student_id": profile.pk if profile else None, "student_name": name,
                      "school_name": student_school, "submitted": len(details),
                      "submission_attempts": attempts_by_student[(student_school, name)],
                      "required": None, "missing": None,
                      "submission_progress_percent": None, "distribution_status": "unknown",
                      "assignments": details,
                      "video": video,
                      # 两个进度必须分开看：学生端看到的（本地档案）与服务端实收的（台账）。
                      "progress_seen": _seen_progress(video),
                      "progress_submitted": _submitted_progress(
                          len(details), None,
                          "导入任务按整包提交，服务端没有视频卡号明细，只能判断是否已交"),
                      })
    # 把「有实时进度、还没正式提交」的学生并进同一张表：这张表本来就是作业跟踪页，
    # 教师要在同一行看到「已看完 40/121、已填写 7、正式提交 0」。
    if is_v11_course:
        reported = {(item["school_name"], item["student_name"]) for item in items}
        for entry in profile_only:
            identity = (entry["school_name"], entry["student_name"])
            if identity in reported:
                continue
            profile = profiles.get(identity)
            video = {key: entry[key] for key in (
                "status", "total", "completed", "progress_percent",
                "completed_card_ids", "homework_filled_count", "homework_filled_card_ids",
                "last_learning_at", "synced_at", "profile_school_name") if key in entry}
            items.append({
                "student_id": profile.pk if profile else None,
                "student_name": entry["student_name"], "school_name": entry["school_name"],
                "submitted": 0, "submission_attempts": 0,
                "required": None, "missing": None,
                "submission_progress_percent": None, "distribution_status": "unknown",
                "assignments": [],
                "school_aliases": entry.get("school_aliases") or [entry["school_name"]],
                "video": video,
                "progress_seen": _seen_progress(video),
                "progress_submitted": _submitted_progress(
                    0, None, "服务端没有任何正式提交记录，只有本地学习进度"),
            })
            reported.add(identity)
    total = len(items)
    synced_items = [item for item in items if item["video"]["status"] == "synced"]
    partial_items = [item for item in items if item["video"]["status"] == "partial"]
    school_summaries = defaultdict(lambda: {"student_count": 0, "submitted": 0,
                                          "submission_attempts": 0, "video_synced_students": 0})
    for item in items:
        row = school_summaries[item["school_name"]]
        row["student_count"] += 1
        row["submitted"] += item["submitted"]
        row["submission_attempts"] += item["submission_attempts"]
        row["video_synced_students"] += item["video"]["status"] == "synced"
    return JsonResponse({"ok": True, "metric": "submitted_only", "school_name": school,
                         "assignment_name": assignment_name or None,
                         # 这次实际合并进来的作业名写法（副本、时间戳变体），供教师核对。
                         "name_variants": name_variants,
                         "scope_note": "Imported tasks have no server-side distribution roster; only existing submissions are listed.",
                         "summary": {"student_count": total, "submitted": sum(item["submitted"] for item in items),
                                     "submission_attempts": sum(item["submission_attempts"] for item in items),
                                     "school_count": len(school_summaries),
                                     "merged_name_count": len(name_variants),
                                     # 同一张表里两个维度：正式提交 vs 只有实时进度。
                                     "submitted_students": len(by_student),
                                     "progress_only_students": max(0, total - len(by_student)),
                                     "video_synced_students": len(synced_items),
                                     "video_partial_students": len(partial_items),
                                     "video_unknown_students": total - len(synced_items) - len(partial_items),
                                     "video_completed": sum(item["video"]["completed"] for item in synced_items),
                                     "profile_without_submission": len(profile_only),
                                     "required": None, "missing": None, "submission_progress_percent": None},
                         "course_reference": {"required_videos_per_student": expected_videos,
                                              "source": "V11 first-week free-arrangement manual" if expected_videos else None},
                         # 有云档案但没有正式提交的学生：学生说「我交了」时先查这里。
                         "profile_only": profile_only,
                         "school_summaries": [{"school_name": item_school, **counts}
                                              for item_school, counts in sorted(school_summaries.items())],
                         "page": page, "page_size": page_size, "total": total,
                         "total_pages": max(1, (total + page_size - 1) // page_size),
                         "items": items[(page - 1) * page_size:page * page_size]})


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def teacher_homework_progress(request):
    try:
        assignment_ids = _ids(request.GET, "assignment_ids")
        student_ids = _optional_ids(request.GET, "student_ids")
        group_ids = _optional_ids(request.GET, "group_ids")
        page = int(request.GET.get("page", 1))
        page_size = int(request.GET.get("page_size", 25))
        if page < 1 or not 1 <= page_size <= 100:
            raise ValueError("pagination")
    except ValueError as error:
        return JsonResponse({"ok": False, "error": "invalid_" + str(error)}, status=400)

    assignments = list(Assignment.objects.filter(pk__in=assignment_ids).prefetch_related(
        "target_groups", "target_students", "excluded_students"
    ).order_by("pk"))
    if len(assignments) != len(assignment_ids):
        return JsonResponse({"ok": False, "error": "assignment_not_found"}, status=404)
    role = role_for_user(request.user)
    if role != Profile.Role.ADMIN and any(item.created_by_id != request.user.pk for item in assignments):
        return JsonResponse({"ok": False, "error": "forbidden_scope"}, status=403)

    students = Profile.objects.filter(role=Profile.Role.STUDENT, user__is_active=True).select_related("user")
    if student_ids is not None:
        if students.filter(pk__in=student_ids).count() != len(student_ids):
            return JsonResponse({"ok": False, "error": "student_not_found"}, status=404)
        students = students.filter(pk__in=student_ids)
    groups = StudentGroup.objects.filter(is_active=True).prefetch_related("members")
    if group_ids is not None:
        if groups.filter(pk__in=group_ids).count() != len(group_ids):
            return JsonResponse({"ok": False, "error": "group_not_found"}, status=404)
        groups = groups.filter(pk__in=group_ids)
        if role != Profile.Role.ADMIN and groups.exclude(created_by=request.user).exists():
            return JsonResponse({"ok": False, "error": "forbidden_scope"}, status=403)
        member_ids = {member.pk for group in groups for member in group.members.all()}
        students = students.filter(pk__in=member_ids)
    selected_schools = {item.school_name for item in assignments if item.school_name}
    if selected_schools and all(item.school_name for item in assignments):
        if student_ids is not None and students.exclude(school_name__in=selected_schools).exists():
            return JsonResponse({"ok": False, "error": "forbidden_scope"}, status=403)
        students = students.filter(school_name__in=selected_schools)
    students = list(students.order_by("school_name", "student_name", "pk"))

    try:
        records = list_latest_records(settings.REVIEW_DATABASE_PATH)
        # 学生端提交时 assignment_key = assignment_id or assignment_name。只要有一端没带
        # 公开编号，同一份作业就会分裂成两个 key，教师按其中任意一个查都只能看到一半。
        candidate_keys = {key for keys in school_identity.assignment_key_aliases(assignments).values()
                          for key in keys}
        known_keys = ({record.assignment_key for record in records}
                      | _known_submission_keys(settings.REVIEW_DATABASE_PATH, candidate_keys))
        key_aliases = school_identity.assignment_key_aliases(assignments, known_keys)
        # 公开编号在学生端并不通用：学生上报的 key 是按本机配置算的 hash，每人不同。
        # 用「下发给客户端的作业名」把提交接上，否则已发布作业永远显示 0 人提交。
        scope_names = _assignment_scope_names(assignments)
        name_owners = defaultdict(set)
        for assignment_pk, names in scope_names.items():
            for name in names:
                name_owners[assignment_names.normalize_assignment_name(name)].add(assignment_pk)
        merged = {}
        for assignment_pk, keys in key_aliases.items():
            wanted = {assignment_names.normalize_assignment_name(name)
                      for name in scope_names.get(assignment_pk, ())
                      if len(name_owners.get(assignment_names.normalize_assignment_name(name), ())) == 1}
            extra = {record.assignment_key for record in records
                     if wanted and assignment_names.normalize_assignment_name(record.assignment_name) in wanted}
            merged[assignment_pk] = tuple(dict.fromkeys([*keys, *sorted(extra)]))
        key_aliases = merged
        selected_keys = {key for keys in key_aliases.values() for key in keys}
        ledger = _latest_submissions(settings.REVIEW_DATABASE_PATH, selected_keys)
    except ReviewDataError as error:
        return JsonResponse({"ok": False, "error": error.code}, status=503)
    # The review store keeps one row per learning day. Choose the newest effective
    # row across days for each student/assignment, without inflating the count.
    latest = {}
    for record in records:
        if record.assignment_key not in selected_keys:
            continue
        key = (record.school_name, record.student_name, record.assignment_key)
        old = latest.get(key)
        if old is None or (record.updated_at, record.id) > (old.updated_at, old.id):
            latest[key] = record
    feedback = {}
    for item in TeacherFeedback.objects.filter(assignment_key__in=selected_keys).order_by("-created_at", "-id"):
        key = (item.school_name, item.student_name, item.assignment_key)
        feedback.setdefault(key, item)
    targets = {item.pk: audience.identities_for_assignment(item) for item in assignments}
    # 学校写法变体池：只包含提交/评审库里真实出现过的写法，不凭空猜学校。
    school_pool = {record.school_name for record in records if record.school_name}
    school_pool |= {key[0] for key in set(latest) | set(ledger) if key[0]}
    variant_cache = {}

    def identity_chain(identity):
        """精确身份优先，同校其它写法依次兜底；姓名不参与模糊匹配。"""
        school, name = identity
        if school not in variant_cache:
            variant_cache[school] = school_identity.schools_for(school, school_pool)
        chain = [((school, name), "exact")]
        chain.extend(((other, name), strength) for other, strength in variant_cache[school])
        return chain
    group_map = defaultdict(list)
    for group in StudentGroup.objects.filter(members__in=students).distinct().order_by("pk"):
        for member_id in group.members.values_list("pk", flat=True):
            group_map[member_id].append({"id": group.pk, "name": group.name})

    rows = []
    summary = {"student_count": len(students), "required": 0, "submitted": 0, "missing": 0,
               "pending_review": 0, "needs_revision": 0, "approved": 0}
    by_school = defaultdict(lambda: {key: 0 for key in summary})
    for student in students:
        identity = audience.identity(student)
        counts = {key: 0 for key in ("required", "submitted", "missing", "pending_review", "needs_revision", "approved")}
        details = []
        for assignment in assignments:
            applicable = identity in targets[assignment.pk] and assignment.status != Assignment.Status.DRAFT
            chosen = None
            if applicable:
                # 精确身份 + 精确 key 优先；任一维度写法不同才降级兜底，且必须留痕。
                for candidate_identity, strength in identity_chain(identity):
                    for key_value in key_aliases[assignment.pk]:
                        candidate_key = (*candidate_identity, key_value)
                        row = ledger.get(candidate_key)
                        record = latest.get(candidate_key)
                        if row is not None or record is not None:
                            chosen = (candidate_key, candidate_identity, strength, row, record)
                            break
                    if chosen:
                        break
            if chosen is None:
                key = (*identity, assignment.assignment_id)
                ledger_row = record = matched_school = matched_by = None
            else:
                key, matched_identity, matched_by, ledger_row, record = chosen
                matched_school = matched_identity[0] if matched_by != "exact" else None
            submitted = ledger_row is not None or record is not None
            # An unreviewed newer ledger row supersedes any older review and feedback.
            current_review_id = ledger_row[1] if ledger_row is not None else (record.id if record else None)
            candidate = feedback.get(key) if submitted else None
            decision = candidate if candidate and candidate.review_record_id == current_review_id else None
            if not applicable:
                status = "not_applicable"
            elif not submitted:
                status = "not_submitted"
                counts["required"] += 1
                counts["missing"] += 1
            else:
                counts["required"] += 1
                counts["submitted"] += 1
                if decision and decision.decision == TeacherFeedback.Decision.APPROVED:
                    status = "approved"
                    counts["approved"] += 1
                elif decision and decision.decision == TeacherFeedback.Decision.RETURNED:
                    status = "needs_revision"
                    counts["needs_revision"] += 1
                else:
                    status = "pending_review"
                    counts["pending_review"] += 1
            details.append({"assignment_id": assignment.pk, "assignment_key": key[2],
                            "title": assignment.title, "status": status,
                            "submitted_at": ledger_row[0] if ledger_row is not None else (record.checked_at if record else None),
                            # 非精确匹配时透出记录实际登记在哪个学校写法下，便于人工核对。
                            "matched_by": matched_by, "matched_school_name": matched_school})
        for key, value in counts.items():
            summary[key] += value
            by_school[student.school_name][key] += value
        by_school[student.school_name]["student_count"] += 1
        rows.append({"student_id": student.pk, "student_name": student.student_name or student.user.get_username(),
                     "school_name": student.school_name, "groups": group_map[student.pk], **counts,
                     "submission_progress_percent": round(100 * counts["submitted"] / counts["required"], 1) if counts["required"] else None,
                     "progress_state": "has_tasks" if counts["required"] else "no_tasks",
                     "assignments": details,
                     # 已发布作业视图没有逐视频档案，学习进度如实返回「无数据」，
                     # 不拿提交进度冒充观看进度。
                     "progress_seen": _seen_progress(None),
                     "progress_submitted": _submitted_progress(
                         counts["submitted"], counts["required"],
                         "按这份作业实际下发的任务数计算"),
                     "video": {"status": "unsupported", "reason": "No reliable server-side watch completion or playback position records",
                               "total": None, "completed": None, "progress_percent": None, "last_learning_at": None}})
    # 「有提交记录、但不在名单里」是「学生说交了、教师看不到」最典型的形态：
    # 学生账号与作业用了不同的学校写法，或提交挂在作业名称而非公开编号下。
    # 以前这类记录直接消失；现在单独列出来，但不并入完成率，避免统计口径被改写。
    roster_by_name = defaultdict(list)
    for assignment in assignments:
        for roster_school, roster_name in targets[assignment.pk]:
            roster_by_name[(assignment.pk, roster_name)].append(roster_school)
    scope_name_keys = {pk: {assignment_names.normalize_assignment_name(name) for name in names}
                       for pk, names in scope_names.items()}
    # 按作业名建索引，避免 records 全量 × 作业数 的笛卡尔遍历。
    records_by_name = defaultdict(list)
    for record in records:
        records_by_name[assignment_names.normalize_assignment_name(record.assignment_name)].append(record)
    out_of_roster = []
    collected = {}

    def report_out(school_name, student_name, record_key_value, assignment, strength, roster_school, via_name):
        # 一条记录只报一次：它可能同时匹配多份同名作业，逐作业重复列出来只会让人更糊。
        signature = (school_name, student_name, record_key_value)
        entry = collected.get(signature)
        if entry is None:
            row = ledger.get(signature)
            review = latest.get(signature)
            entry = {
                "school_name": school_name, "student_name": student_name,
                "assignment_key": record_key_value,
                "assignment_ids": [], "titles": [],
                "roster_school_name": roster_school,
                "match_strength": strength or "none",
                # 这条记录是靠作业名才对上的（key 没被采纳），需要人工确认归属。
                "matched_by_name_only": bool(via_name),
                "submitted_at": row[0] if row is not None else (review.checked_at if review else None),
            }
            collected[signature] = entry
        if assignment.pk not in entry["assignment_ids"]:
            entry["assignment_ids"].append(assignment.pk)
            entry["titles"].append(assignment.title)
        if roster_school and not entry["roster_school_name"]:
            entry["roster_school_name"] = roster_school

    def roster_match(assignment, school_name, student_name):
        if (school_name, student_name) in targets[assignment.pk]:
            return "exact", school_name
        for candidate_school in roster_by_name.get((assignment.pk, student_name), ()):
            ranked = school_identity.match_strength(school_name, candidate_school)
            if ranked:
                return ranked, candidate_school
        return None, None

    for assignment in assignments:
        accepted_keys = set(key_aliases[assignment.pk])
        # 记录能进来，要么 key 命中，要么作业名命中（同名作业被唯一性保护剔除时只有后者成立）。
        for wanted_name in scope_name_keys.get(assignment.pk, ()):
            for record in records_by_name.get(wanted_name, ()):
                # 已在名单里且 key 已被采纳，就是正常提交，不必再报。
                if ((record.school_name, record.student_name) in targets[assignment.pk]
                        and record.assignment_key in accepted_keys):
                    continue
                strength, roster_school = roster_match(assignment, record.school_name, record.student_name)
                report_out(record.school_name, record.student_name, record.assignment_key,
                           assignment, strength, roster_school, record.assignment_key not in accepted_keys)
    # 只有提交台账、没有评审记录的，也要能被看见。
    for record_key in sorted(set(ledger) - set(latest)):
        school_name, student_name, record_key_value = record_key
        for assignment in assignments:
            if record_key_value not in key_aliases[assignment.pk]:
                continue
            if (school_name, student_name) in targets[assignment.pk]:
                continue
            strength, roster_school = roster_match(assignment, school_name, student_name)
            report_out(school_name, student_name, record_key_value, assignment, strength, roster_school, False)
    out_of_roster = list(collected.values())
    out_of_roster.sort(key=lambda item: item["submitted_at"] or "", reverse=True)
    total = len(rows)
    return JsonResponse({"ok": True, "metric": "submission_progress", "summary": summary,
                         # 名单外但确有记录的提交：先查这里，再判断是漏发还是学校写法不一致。
                         "out_of_roster": out_of_roster[:50],
                         "school_summaries": [{"school_name": school, **counts} for school, counts in sorted(by_school.items())],
                         "page": page, "page_size": page_size, "total": total,
                         "total_pages": max(1, (total + page_size - 1) // page_size),
                         "items": rows[(page - 1) * page_size:page * page_size]})


def _requested_student_names(params):
    raw = params.getlist("student_names") + params.getlist("student_names[]")
    if len(raw) == 1:
        raw = raw[0].split(",")
    return {str(name).strip() for name in raw if str(name).strip()}


@require_GET
@roles_required(Profile.Role.TEACHER, Profile.Role.ADMIN)
def student_submissions(request):
    """按学生反查：这个人到底交了哪些作业。

    按作业筛选的页面要求教师先说得出是哪份作业，而「某某说他交了」这类申诉恰恰
    不知道是哪份。这里以学生为主键，跨作业、跨学校列出全部提交，并附上他本地学习
    档案的进度——有进度却没有提交记录时，一眼就能看出来，不用再问学生。
    """
    try:
        page = int(request.GET.get("page", 1))
        page_size = int(request.GET.get("page_size", 25))
        if page < 1 or not 1 <= page_size <= 100:
            raise ValueError
    except ValueError:
        return JsonResponse({"ok": False, "error": "invalid_query"}, status=400)
    role = role_for_user(request.user)
    visible_schools = _visible_schools(request.user, role)
    if visible_schools == set():
        return JsonResponse({"ok": False, "error": "forbidden_scope"}, status=403)
    school = str(request.GET.get("school_name") or "").strip()
    if school and not _school_in_scope(school, visible_schools):
        return JsonResponse({"ok": False, "error": "forbidden_scope"}, status=403)
    names = _requested_student_names(request.GET)
    if len(names) > 200:
        return JsonResponse({"ok": False, "error": "invalid_student_names"}, status=400)

    path = settings.REVIEW_DATABASE_PATH
    try:
        records = list_latest_records(path)
        ledger = _latest_submissions(path, None)
        attempts = _submission_attempt_counts(path, None)
    except ReviewDataError as error:
        return JsonResponse({"ok": False, "error": error.code}, status=503)

    def in_query(school_name, student_name):
        if names and student_name not in names:
            return False
        if school and not _school_matches(school_name, school):
            return False
        return _school_in_scope(school_name, visible_schools)

    grouped = defaultdict(dict)
    for record in records:
        if not in_query(record.school_name, record.student_name):
            continue
        bucket = grouped[(record.school_name, record.student_name)]
        norm = assignment_names.normalize_assignment_name(record.assignment_name)
        entry = bucket.get(norm)
        if entry is None:
            entry = {"assignment_name": record.assignment_name, "name_variants": set(),
                     "assignment_keys": set(), "latest_status": "", "submitted_at": ""}
            bucket[norm] = entry
        entry["name_variants"].add(record.assignment_name)
        entry["assignment_keys"].add(record.assignment_key)
        if record.checked_at > entry["submitted_at"]:
            entry["submitted_at"] = record.checked_at
            entry["latest_status"] = record.status
        if len(record.assignment_name) < len(entry["assignment_name"]):
            entry["assignment_name"] = record.assignment_name

    # 只有提交台账、没有评审记录的行，同样要能按学生查到。
    known = {(record.school_name, record.student_name, record.assignment_key) for record in records}
    for (school_name, student_name, key_value), (received_at, _review_id) in ledger.items():
        if not in_query(school_name, student_name):
            continue
        if (school_name, student_name, key_value) in known:
            continue
        bucket = grouped[(school_name, student_name)]
        norm = "h:" + str(key_value or "")
        entry = bucket.setdefault(norm, {
            "assignment_name": f"（未标注作业名 {key_value}）", "name_variants": set(),
            "assignment_keys": set(), "latest_status": "received", "submitted_at": "",
        })
        entry["assignment_keys"].add(key_value)
        if received_at > entry["submitted_at"]:
            entry["submitted_at"] = received_at

    profile_index = {(item.school_name, item.student_name): item for item in Profile.objects.filter(
        role=Profile.Role.STUDENT)}
    v11_by_identity = {}
    if grouped:
        try:
            profiles = _synced_v11_video_progress(
                path, _profile_school_pool(path, {item_school for item_school, _ in grouped}),
                {item_name for _, item_name in grouped})
            by_name = _profiles_by_name(profiles)
            for identity in grouped:
                best = _best_profile(identity, by_name)
                if best is not None:
                    v11_by_identity[identity] = best
        except ReviewDataError:
            # 档案库不可用只是少了观看进度，不影响提交记录的查询结果。
            v11_by_identity = {}

    items = []
    for (school_name, student_name), bucket in grouped.items():
        details = []
        total_attempts = 0
        for entry in bucket.values():
            counted = sum(attempts.get((school_name, student_name, key_value), 0)
                          for key_value in entry["assignment_keys"])
            counted = counted or 1
            total_attempts += counted
            details.append({
                "assignment_name": entry["assignment_name"],
                "name_variants": sorted(entry["name_variants"]),
                "assignment_keys": sorted(entry["assignment_keys"]),
                "attempts": counted,
                "latest_status": entry["latest_status"] or "received",
                "submitted_at": entry["submitted_at"] or None,
            })
        details.sort(key=lambda detail: detail["submitted_at"] or "", reverse=True)
        profile = profile_index.get((school_name, student_name))
        video = v11_by_identity.get((school_name, student_name))
        items.append({
            "student_id": profile.pk if profile else None,
            "student_name": student_name, "school_name": school_name,
            "submission_count": len(details),
            "submission_attempts": total_attempts,
            "last_submitted_at": details[0]["submitted_at"] if details else None,
            "assignments": details,
            "video": video or {"status": "none", "completed": None, "total": None,
                               "homework_filled_count": None, "last_learning_at": None},
        })
    items.sort(key=lambda item: (item["last_submitted_at"] or "", item["student_name"]), reverse=True)

    all_assignments = {assignment_names.normalize_assignment_name(detail["assignment_name"])
                       for item in items for detail in item["assignments"]}
    total = len(items)
    return JsonResponse({
        "ok": True, "metric": "student_centric",
        "summary": {
            "student_count": total,
            "submission_count": sum(item["submission_count"] for item in items),
            "submission_attempts": sum(item["submission_attempts"] for item in items),
            "school_count": len({item["school_name"] for item in items}),
            "assignment_count": len(all_assignments),
            "profile_without_submission": sum(
                1 for item in items
                if item["video"]["status"] in ("synced", "partial") and item["submission_count"] == 0),
        },
        "scope_note": "按学生列出全部提交；video 来自本地学习档案，有进度不等于已提交。",
        "page": page, "page_size": page_size, "total": total,
        "total_pages": max(1, (total + page_size - 1) // page_size),
        "items": items[(page - 1) * page_size:page * page_size],
    })


# ---------------------------------------------------------------------------
# 个人逐集个人作业成绩跟踪（2026-11-02 铭浩亲定，lineage 口径）
#
# 口径：需完成总数取 lineage 映射清单的 target，映射已完成取清单的 baseline
# （清单 13:34 定格，基线以清单为准）；14:30 之后上报的逐集提交每份计 1 个
# 视频（现有提交证据均为一份作业对应一个视频），往基线上叠加；真实进度＝
# （基线＋新增）÷总数，上限 100%。同一视频重复提交会多算一格，明细里列出
# 每份提交的时间和学习日，教师一眼能看到。
# 只读聚合，不改动任何已有接口、路由与已有函数的输出：数据挂在作业进度页
# 的模板上下文里单独一个板块。
# ---------------------------------------------------------------------------

GRADE_STACK_SINCE = "2026-11-02 14:30:00"
GRADE_GROUP_NAMES = ("电子学习小组", "计算机学习小组")
GRADE_LAG_RATIO = 0.5


def _grade_load_manifest():
    try:
        data = json.loads(settings.PERSONAL_LINEAGE_MANIFEST_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("schema") != 1 or not isinstance(data.get("students"), list):
        return None
    return data["students"]


def _grade_day_label(label, key):
    text = str(label or "").strip()
    if text:
        return text
    return str(key or "").strip()


def _grade_group_block(group_name, members):
    for person in members:
        person["old_count"] = len(person["old_submissions"])
        person["new_count"] = len(person["new_submissions"])
        if person["target"]:
            person["done"] = min(person["baseline"] + person["old_count"] + person["new_count"], person["target"])
            person["percent"] = round(100 * person["done"] / person["target"], 1)
        else:
            person["done"] = person["old_count"] + person["new_count"]
            person["percent"] = None
        if person["target"] and person["done"] >= person["target"]:
            person["status"] = "已完成"
        elif person["done"] == 0:
            person["status"] = "未开始"
        else:
            person["status"] = "进行中"
    ratios = [person["percent"] for person in members if person["percent"] is not None]
    median_ratio = statistics.median(ratios) if ratios else None
    for person in members:
        person["flags"] = []
        if (person["percent"] is not None and median_ratio and len(ratios) >= 3
                and person["percent"] < GRADE_LAG_RATIO * median_ratio):
            person["flags"] = ["落后"]
    target_sum = sum(person["target"] for person in members)
    done_sum = sum(person["done"] for person in members)
    return {
        "name": group_name,
        "members": members,
        "member_count": len(members),
        "target_sum": target_sum,
        "baseline_sum": sum(person["baseline"] for person in members),
        "old_sum": sum(person["old_count"] for person in members),
        "new_sum": sum(person["new_count"] for person in members),
        "done_sum": done_sum,
        "completed_member_count": sum(1 for person in members if person["status"] == "已完成"),
        "not_started_member_count": sum(1 for person in members if person["status"] == "未开始"),
        "average_percent": round(100 * done_sum / target_sum, 1) if target_sum else None,
    }


def _grade_tracking_data(review_path, visible_schools, owner=None):
    students = _grade_load_manifest()
    if students is None:
        raise ReviewDataError("grade_manifest_unavailable")
    allowed_names = None
    if owner is not None:
        allowed_names = set()
        for row in StudentGroup.objects.filter(is_active=True).filter(created_by=owner).prefetch_related("members"):
            for profile in row.members.all():
                name = str(profile.student_name or "").strip()
                if name:
                    allowed_names.add(name)
    persons = {}
    for student in students:
        name = str(student.get("name") or "").strip()
        school = str(student.get("school") or "").strip()
        group = str(student.get("group") or "").strip()
        if not name or not _school_in_scope(school, visible_schools):
            continue
        if allowed_names is not None and name not in allowed_names:
            continue
        try:
            target = int(student.get("target_count") or 0)
            baseline = int(student.get("baseline_count") or 0)
        except (TypeError, ValueError):
            continue
        persons[name] = {
            "student_name": name, "school_name": school, "group": group,
            "target": target, "baseline": baseline, "old_submissions": [], "new_submissions": [],
        }
    with _readonly_connection(review_path) as connection:
        rows = connection.execute(
            "SELECT student_name, school_name, learning_day_key, learning_day_label, created_at "
            "FROM review_results WHERE assignment_name LIKE '%逐集个人作业%' "
            "ORDER BY created_at").fetchall()
        for row in rows:
            school = str(row["school_name"] or "").strip()
            name = str(row["student_name"] or "").strip()
            if not name or not _school_in_scope(school, visible_schools):
                continue
            if allowed_names is not None and name not in allowed_names:
                continue
            person = persons.get(name)
            if person is None:
                person = {"student_name": name, "school_name": school, "group": "",
                          "target": 0, "baseline": 0, "old_submissions": [], "new_submissions": []}
                persons[name] = person
            entry = {
                "time": str(row["created_at"] or "")[:16],
                "day_label": _grade_day_label(row["learning_day_label"], row["learning_day_key"]),
            }
            if str(row["created_at"] or "") >= GRADE_STACK_SINCE:
                person["new_submissions"].append(entry)
            else:
                person["old_submissions"].append(entry)
    buckets = {group_name: [] for group_name in GRADE_GROUP_NAMES}
    ungrouped = []
    for person in persons.values():
        if person["group"] in buckets:
            buckets[person["group"]].append(person)
        else:
            ungrouped.append(person)
    groups = []
    for group_name in GRADE_GROUP_NAMES:
        members = sorted(buckets[group_name], key=lambda item: item["student_name"])
        groups.append(_grade_group_block(group_name, members))
    if ungrouped:
        groups.append(_grade_group_block("未分组", sorted(ungrouped, key=lambda item: item["student_name"])))
    return {"groups": groups}
