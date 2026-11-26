# -*- coding: utf-8 -*-
"""只读按时率洞察（M4 SC-04a）。

把按时率页面所需的字段聚成一份只读 JSON，供教师端
``GET /api/assignments/insights/`` 返回。只读：只查
``student_cloud_profiles`` 与 ``review_results``（``mode=ro`` 的只读连接），
不写任何表、不动学生 user_data、不动人工校准值。

口径来源：黄恩琪 2026-11-23 交接包《按时率统计接口口径七条》（团队知识库
收件箱，2026-11-25 逐行核过）。本模块按七条实现：

1. 函数层与 HTTP 挂载分开——本文件只给函数，挂载见
   ``dashboard/views/api.py::api_assignment_insights`` 与 ``urls.py``。
2. 作业关联按 ``student_name`` + ``assignment_name`` 精确匹配；标题改名或
   写法不一致就对不上，不做兼容逻辑、不拿 ``assignment_key`` 直连。
   唯一例外是截止时间查找：``Assignment.title``（无 ``.md`` 后缀）与
   ``review_results.assignment_name``（带 ``.md``）是同一作业在两个表里的
   两种存量写法，精确取 ``title == 参数`` 或 ``title + ".md" == 参数``；
   除此之外的写法差异一律对不上。
3. 播放位置只认已接受的心跳。主干里心跳落在接收端
   ``learning_sessions.db``（``learning_heartbeats.position_seconds``，
   ``accepted=1``），而云档案快照里的 ``watch_summary`` 是接收端按同一批
   会话重算好的逐集汇总（``receiver/student_profile_store.py``），与
   教师端逐卡接口（``progress._course_cards``）同源。本模块 v1 直接读
   ``watch_summary``——它是唯一对全部学生（含历史导入、无计时会话的
   学生）都存在的逐集口径；切到计时表只需改 ``_episode_ratios`` 一个
   函数，待心跳 ``video_key`` 与集键的对应关系在生产数据上核对后再切。
4. 有效观看秒数取会话有效秒（``watch_summary.effective_watch_seconds``），
   不用 ``learning_sessions.required_seconds``。
5. 分母只取谱系片长（本集 ``watch_summary.duration_seconds``），不用
   ``required_seconds``；分母为 0 或缺失时两个比例一律返回 ``None``，
   不返回 0。
6. 停用账号（``user.is_active=False``）排除；分母为空（总集数为 0）或
   无截止时间时按时率显示「未设置」，不返回 0%。
7. 返回字段：``episodes[].key``（``BV号:Pn``，见
   ``course_lineage.episode_key``）、``effective_watch_ratio``、
   ``max_position_ratio``、``received_at``（``checked_at`` 优先，
   再 ``updated_at``、再 ``created_at``）；同名不同校一律标
   ``needs_manual_match``，不合并。

按时判定（本模块的暂定定义——《20261123_按时率统计口径_需求定稿》五条
未在统一库找到原文，定义以此为准，待黄恩琪/洪铭浩确认后以定稿为准）：
一集算按时，当且仅当看完（``effective_watch_ratio >= 0.85`` 且
``max_position_ratio >= 0.90``，与 ``course_lineage._qualified_watch``
同一阈值）且有回执（``received_at`` 存在）且回执时间不晚于有效截止时间。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone as dt_timezone

from django.conf import settings

from accounts.models import Profile
from .course_lineage import episode_key
from .models import Assignment
from .review_repository import ReviewDataError, _readonly_connection

WATCH_EFFECTIVE_MIN = 0.85
WATCH_POSITION_MIN = 0.90
UNSET = "未设置"

DEFINITION = (
    "一集算按时，当且仅当看完（effective_watch_ratio>=0.85 且 "
    "max_position_ratio>=0.90）且有回执（received_at 存在）且回执时间不晚于"
    "有效截止时间；总集数为 0 或无截止时间时 on_time_rate 为「未设置」。"
)


def received_stamp(row) -> str:
    """回执时间：checked_at 优先，再 updated_at、再 created_at。"""
    get = row.get if isinstance(row, dict) else row.__getitem__
    for name in ("checked_at", "updated_at", "created_at"):
        try:
            value = get(name)
        except (KeyError, IndexError, TypeError):
            value = ""
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return ""


def _parse_stamp(text: str):
    """把回执/截止时间串解析成带时区的 datetime；解析失败返回 None。"""
    text = str(text or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt_timezone.utc)
    return parsed


def _ratio(numerator, duration):
    """比例 = 分子 / 谱系片长；分母为 0 或缺失时返回 None，不返回 0。"""
    try:
        total = float(duration)
    except (TypeError, ValueError):
        return None
    if total <= 0:
        return None
    try:
        value = float(numerator) / total
    except (TypeError, ValueError):
        return None
    return round(min(max(value, 0.0), 1.0), 4)


def _safe_float(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return max(0.0, number)


def _episode_ratios(item: dict):
    """一集的两个比例。只读快照里的 watch_summary；分母为 0 时返回 None。"""
    summary = item.get("watch_summary") if isinstance(item, dict) else None
    if not isinstance(summary, dict):
        return None, None, None
    duration = _safe_float(summary.get("duration_seconds"))
    if duration is None or duration <= 0:
        return None, None, None
    effective = _ratio(summary.get("effective_watch_seconds"), duration)
    position = _ratio(summary.get("max_position_seconds"), duration)
    if effective is None:
        effective = _safe_float(summary.get("effective_watch_ratio"))
        effective = round(min(effective, 1.0), 4) if effective is not None else None
    if position is None:
        position = _safe_float(summary.get("max_position_ratio"))
        position = round(min(position, 1.0), 4) if position is not None else None
    return effective, position, duration


def _video_ids_for_item(item: dict, item_id: str) -> set[str]:
    """一集在回执里可能出现的视频标识：快照 item id 与 URL 的 SHA1 前 10 位。"""
    ids = set()
    if item_id:
        ids.add(str(item_id).strip())
    url = str(item.get("url") or "").strip()
    if url:
        ids.add(hashlib.sha1(url.encode("utf-8", errors="ignore")).hexdigest()[:10])
    return {value for value in ids if value}


def _evidence_by_episode(rows, video_to_episode: dict[str, set[str]]):
    """回执行按集归集：每集取能证明它的回执里最晚的 received_at。

    证据只认两条路（与 course_lineage 同一套映射）：回执里写明的
    video_url 直接算集键；video_id 只有在唯一对应一集时才算。
    不拿 assignment_key 直连。
    """
    by_episode: dict[str, str] = {}
    for row in rows:
        stamp = received_stamp(row)
        if not stamp:
            continue
        try:
            extra = json.loads(str(row.get("extra_json") or "{}"))
        except (TypeError, ValueError):
            extra = {}
        if not isinstance(extra, dict):
            extra = {}
        video_ids: set[str] = set()
        direct_keys: set[str] = set()
        for item in extra.get("answer_window_evidence") or []:
            if not isinstance(item, dict):
                continue
            video_id = str(item.get("video_id") or "").strip()
            video_url = str(item.get("video_url") or "").strip()
            if video_id:
                video_ids.add(video_id)
            if video_id and video_url:
                expected = hashlib.sha1(video_url.encode("utf-8", errors="ignore")).hexdigest()[:10]
                if video_id == expected:
                    key = episode_key(video_url)
                    if key:
                        direct_keys.add(key)
        answers = extra.get("answers")
        if isinstance(answers, dict):
            video_ids.update(str(value).strip() for value in answers if str(value).strip())
        marker = extra.get("progress_marker")
        if not video_ids and isinstance(marker, dict) and marker.get("video_id"):
            video_ids.add(str(marker["video_id"]).strip())
        keys = set(direct_keys)
        for video_id in video_ids:
            candidates = video_to_episode.get(video_id, set())
            if len(candidates) == 1:
                keys.update(candidates)
        for key in keys:
            if not by_episode.get(key) or stamp >= by_episode[key]:
                by_episode[key] = stamp
    return by_episode


def _matching_courses(snapshot: dict, assignment_title: str) -> list[dict]:
    """快照里 markdown 文件名与作业名精确相等的课程块；不做写法兼容。"""
    courses = (snapshot.get("progress") or {}).get("courses") if isinstance(snapshot, dict) else None
    if not isinstance(courses, dict):
        return []
    matched = []
    for course in courses.values():
        if not isinstance(course, dict):
            continue
        basename = str(course.get("markdown_path") or "").replace("\\", "/").rsplit("/", 1)[-1]
        if basename and basename == assignment_title:
            matched.append(course)
    return matched


def _effective_deadline(school_name: str, assignment_title: str):
    """有效截止时间：同一学校同一标题的 Assignment。

    返回 (deadline_datetime | None, collision | None)；同一学校同一标题
    下多个不同的截止时间算撞车，不合并、不猜。
    """
    titles = {assignment_title}
    if assignment_title.endswith(".md"):
        titles.add(assignment_title[:-3])
    else:
        titles.add(assignment_title + ".md")
    rows = list(
        Assignment.objects.filter(school_name=school_name, title__in=titles).values(
            "assignment_id", "deadline_at"
        )
    )
    if not rows:
        return None, None
    deadlines = {row["deadline_at"] for row in rows if row["deadline_at"] is not None}
    if len(deadlines) > 1:
        return None, {
            "reason": "assignment_title_has_multiple_deadlines",
            "candidates": sorted({str(row["assignment_id"] or "") for row in rows if row["assignment_id"]}),
        }
    if len(deadlines) == 1:
        return next(iter(deadlines)), None
    return None, None


def _inactive_identities() -> set[tuple[str, str]]:
    """停用账号（user.is_active=False）的 (学校, 姓名)，排除用。"""
    try:
        rows = Profile.objects.filter(user__is_active=False).values_list("school_name", "student_name")
    except Exception:  # noqa: BLE001 - 账号表不可用时不拦住只读查询
        return set()
    return {(str(school or "").strip(), str(name or "").strip()) for school, name in rows}


def build_insights(school_name: str = "", assignment_title: str = "", student_name: str = "") -> dict:
    """组装一份按时率洞察。只读；撞车时返回 needs_manual_match，不合并。"""
    school_name = str(school_name or "").strip()
    assignment_title = str(assignment_title or "").strip()
    student_name = str(student_name or "").strip()
    if len(school_name) > 128 or len(assignment_title) > 256 or len(student_name) > 64:
        raise ValueError("invalid_params")
    if not assignment_title:
        raise ValueError("missing_assignment_title")

    try:
        with _readonly_connection(settings.REVIEW_DATABASE_PATH) as connection:
            tables = {
                str(row["name"])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "student_cloud_profiles" not in tables:
                return {
                    "ok": True,
                    "metric": "on_time_insights",
                    "school_name": school_name or None,
                    "assignment_title": assignment_title,
                    "student_name": student_name or None,
                    "definition": DEFINITION,
                    "students": [],
                    "summary": {"student_count": 0, "on_time_rate_unset": 0},
                    "note": "服务端还没有学生云档案",
                }
            columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(review_results)").fetchall()
            }
            stamp_columns = [name for name in ("checked_at", "updated_at", "created_at") if name in columns]
            sql = "SELECT student_name, school_name, snapshot_json, updated_at FROM student_cloud_profiles"
            params: list = []
            if school_name:
                sql += " WHERE school_name = ?"
                params.append(school_name)
            if student_name:
                sql += (" AND " if params else " WHERE ") + "student_name = ?"
                params.append(student_name)
            sql += " ORDER BY updated_at DESC LIMIT 2000"
            profiles = [dict(item) for item in connection.execute(sql, tuple(params)).fetchall()]
            review_sql = (
                "SELECT student_name, school_name, assignment_name, learning_day_key, "
                + ", ".join(stamp_columns)
                + ", extra_json FROM review_results WHERE assignment_name = ?"
            )
            review_params: list = [assignment_title]
            if school_name:
                review_sql += " AND school_name = ?"
                review_params.append(school_name)
            reviews = [dict(item) for item in connection.execute(review_sql, tuple(review_params)).fetchall()]
    except ReviewDataError as error:
        return {
            "ok": False,
            "error": "review_store_unavailable",
            "message": str(error),
            "metric": "on_time_insights",
        }

    # 同名不同校：只给姓名没给学校、且该姓名落在多所学校时撞车，不合并。
    if student_name and not school_name:
        schools = sorted({str(row["school_name"] or "").strip() for row in profiles if str(row["school_name"] or "").strip()})
        if len(schools) > 1:
            return {
                "ok": False,
                "error": "needs_manual_match",
                "reason": "student_name_in_multiple_schools",
                "candidates": schools,
                "metric": "on_time_insights",
            }

    inactive = _inactive_identities()
    reviews_by_identity: dict[tuple[str, str], list] = {}
    for row in reviews:
        identity = (str(row["school_name"] or "").strip(), str(row["student_name"] or "").strip())
        reviews_by_identity.setdefault(identity, []).append(row)

    students = []
    unset_count = 0
    for row in profiles:
        identity = (str(row["school_name"] or "").strip(), str(row["student_name"] or "").strip())
        if not identity[0] or not identity[1]:
            continue
        if identity in inactive:
            continue
        try:
            snapshot = json.loads(row["snapshot_json"] or "{}")
        except (TypeError, ValueError):
            continue
        courses = _matching_courses(snapshot, assignment_title)
        if not courses:
            continue
        student_entry: dict = {
            "student_name": identity[1],
            "school_name": identity[0],
            "assignment_title": assignment_title,
            "received_at": None,
            "effective_deadline": None,
            "episodes": [],
            "on_time_count": 0,
            "total_episodes": 0,
            "unkeyed_items": 0,
            "on_time_rate": None,
            "on_time_note": "",
            "needs_manual_match": None,
        }
        if len({str(course.get("markdown_path") or "") for course in courses}) > 1:
            student_entry["needs_manual_match"] = {
                "reason": "assignment_title_matches_multiple_courses",
                "candidates": sorted({str(course.get("markdown_path") or "") for course in courses}),
            }
            student_entry["on_time_note"] = "同名作业对应多份课程档案，需人工确认"
            unset_count += 1
            students.append(student_entry)
            continue
        course = courses[0]
        items = course.get("items") if isinstance(course.get("items"), dict) else {}
        episodes = []
        video_to_episode: dict[str, set[str]] = {}
        for item_id, item in items.items():
            if not isinstance(item, dict) or item.get("active") is False:
                continue
            url = str(item.get("url") or "").strip()
            key = episode_key(url) if url else None
            if not key:
                student_entry["unkeyed_items"] += 1
                continue
            try:
                number = int(item.get("video_number") or item.get("index") or 0)
            except (TypeError, ValueError):
                number = 0
            effective, position, _duration = _episode_ratios(item)
            episodes.append({
                "key": key,
                "title": str(item.get("title") or ""),
                "video_number": number,
                "effective_watch_ratio": effective,
                "max_position_ratio": position,
                "received_at": None,
                "on_time": None,
            })
            for video_id in _video_ids_for_item(item, str(item.get("id") or item_id or "")):
                video_to_episode.setdefault(video_id, set()).add(key)
        episodes.sort(key=lambda episode: (episode["video_number"], episode["title"]))
        student_rows = reviews_by_identity.get(identity, [])
        evidence = _evidence_by_episode(student_rows, video_to_episode)
        stamps = [received_stamp(row) for row in student_rows]
        stamps = [stamp for stamp in stamps if stamp]
        if stamps:
            student_entry["received_at"] = max(stamps)
        deadline, collision = _effective_deadline(identity[0], assignment_title)
        if collision is not None:
            student_entry["needs_manual_match"] = collision
            student_entry["on_time_note"] = "同一作业有多个不同的截止时间，需人工确认"
            unset_count += 1
            students.append(student_entry)
            continue
        if deadline is not None:
            student_entry["effective_deadline"] = deadline.astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z")
        deadline_parsed = _parse_stamp(student_entry["effective_deadline"] or "")
        on_time_count = 0
        for episode in episodes:
            episode["received_at"] = evidence.get(episode["key"])
            received = _parse_stamp(episode["received_at"] or "")
            qualified = (
                episode["effective_watch_ratio"] is not None
                and episode["max_position_ratio"] is not None
                and episode["effective_watch_ratio"] >= WATCH_EFFECTIVE_MIN
                and episode["max_position_ratio"] >= WATCH_POSITION_MIN
            )
            if deadline_parsed is None:
                episode["on_time"] = None
            else:
                episode["on_time"] = bool(qualified and received is not None and received <= deadline_parsed)
            if episode["on_time"]:
                on_time_count += 1
        total = len(episodes)
        student_entry["episodes"] = episodes
        student_entry["total_episodes"] = total
        student_entry["on_time_count"] = on_time_count
        if total == 0:
            student_entry["on_time_rate"] = UNSET
            student_entry["on_time_note"] = "该作业下没有带 BV 集键的视频，分母为空"
            unset_count += 1
        elif deadline_parsed is None:
            student_entry["on_time_rate"] = UNSET
            student_entry["on_time_note"] = "该作业没有截止时间，无法判定按时"
            unset_count += 1
        else:
            student_entry["on_time_rate"] = round(on_time_count / total, 4)
        students.append(student_entry)

    students.sort(key=lambda item: (item["received_at"] or "", item["student_name"]), reverse=True)
    return {
        "ok": True,
        "metric": "on_time_insights",
        "school_name": school_name or None,
        "assignment_title": assignment_title,
        "student_name": student_name or None,
        "definition": DEFINITION,
        "students": students,
        "summary": {"student_count": len(students), "on_time_rate_unset": unset_count},
    }
