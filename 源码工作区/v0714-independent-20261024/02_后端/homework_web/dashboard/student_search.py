# -*- coding: utf-8 -*-
"""教师后台学生搜索 + 详情（学生管理页同一入口，2026-12-14）。

为什么需要这一层
----------------
旧学生管理页只列账号库（Profile）里登记的学生，且先套全局排除名单：
真实在学但没建账号、只在云档案/谱系/评审里有记录的学生（如广州航海
学院吴彤彤，只有云档案）教师根本搜不到；被排除的 32 人也整个人消失，
教师想核对都找不到。

本模块把四个来源并成一个可搜名单：
  ① 账号（Profile，含停用账号，沿用旧页行为）；
  ② 谱系（personal_episode_lineage.json 清单，带谱系编号/分组）；
  ③ 云档案（review 库 student_cloud_profiles）；
  ④ 评审（review_results 的学校/姓名身份）。
同一（学校归一，姓名）合并为一条，来源逐项打标。排除名单 32 人与
测试身份**显示但打标**，不进任何统计分母——分母口径仍由
selectors.active_students / exclusions 唯一决定，本模块只读展示，
不改分母、不写任何记录。

搜索范围：普通教师本轮沿用旧页不限校（2026-12-14 铭浩拍板），
不按 _visible_schools 收窄；角色门禁仍由视图的 roles_required 把关。

详情（同一路由 ?school=&name=）展示：身份与来源、服务端心跳计时
（learning_sessions.db：总时长 + 按作业 + 近 14 天已接受心跳增量）、
进度（谱系校准/实测分开标；云档案课程完成数）、提交成绩汇总
（评审记录 + 教师结论）。全部真实数据只读，查不到就明说查不到，
不编数字。
"""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from django.conf import settings

from accounts.models import Profile
from .exclusions import SCHOOL_ALIASES, is_excluded
from .models import StudentGroup, TeacherFeedback
from .review_repository import ReviewDataError, _readonly_connection
from .school_identity import match_strength, normalize_school

DAY_TZ = ZoneInfo("Asia/Shanghai")

SOURCE_LABELS = {
    "account": "账号",
    "lineage": "谱系",
    "cloud": "云档案",
    "review": "评审",
}

# 测试身份标记：只打标不隐藏。命中学校/姓名/账号/分组任一即标。
_TEST_MARKERS = (
    "测试", "联测", "深测", "修复验证", "并发学校", "test", "headless",
)


def _clean(value) -> str:
    return str(value or "").strip()


def _school_key(school) -> str:
    raw = _clean(school).strip("、，。；：；,.;: ")
    alias = SCHOOL_ALIASES.get(raw)
    return normalize_school(alias if alias is not None else raw)


def _identity_key(school, name):
    return (_school_key(school), _clean(name))


def _is_test_identity(*texts) -> bool:
    joined = " ".join(_clean(t) for t in texts).casefold()
    return any(marker in joined for marker in _TEST_MARKERS)


def _new_entry(school, name):
    return {
        "school": _clean(school),
        "name": _clean(name),
        "sources": [],
        "username": "",
        "account_active": None,
        "lineage_id": "",
        "lineage_student_id": "",
        "group": "",
        "groups": [],
        "cloud_updated_at": "",
        "review_count": 0,
        "excluded": False,
        "is_test": False,
        "tags": [],
    }


def _add_source(entry, source):
    if source not in entry["sources"]:
        entry["sources"].append(source)


def _load_lineage_students():
    path = Path(settings.PERSONAL_LINEAGE_MANIFEST_PATH)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict) or not isinstance(data.get("students"), list):
        return []
    return [s for s in data["students"] if isinstance(s, dict)]


def collect_identities():
    """四源并集 -> (entries, errors)。entries 已打标、排序。"""
    entries = {}
    errors = []

    def entry_for(school, name):
        key = _identity_key(school, name)
        if key not in entries:
            entries[key] = _new_entry(school, name)
        entry = entries[key]
        # 显示学校优先用更完整的写法（带“学院/大学”的长写法）。
        if len(_clean(school)) > len(entry["school"]):
            entry["school"] = _clean(school)
        return entry

    # ① 账号（含停用；排除名单不在此过滤，改为打标）
    profiles = (
        Profile.objects.filter(role=Profile.Role.STUDENT)
        .select_related("user")
        .prefetch_related("student_groups")
    )
    for profile in profiles:
        name = _clean(profile.student_name)
        if not name:
            continue
        entry = entry_for(profile.school_name, name)
        _add_source(entry, "account")
        entry["username"] = profile.user.username
        entry["account_active"] = bool(profile.user.is_active)
        for group in profile.student_groups.all():
            if group.name not in entry["groups"]:
                entry["groups"].append(group.name)

    # 分组名也可搜：分组本身（学校+组名）挂到成员身份上已在上面完成；
    # 无账号成员的分组不单独成条（不是学生身份）。

    # ② 谱系
    for student in _load_lineage_students():
        name = _clean(student.get("name"))
        if not name:
            continue
        entry = entry_for(student.get("school"), name)
        _add_source(entry, "lineage")
        entry["lineage_id"] = _clean(student.get("lineage_id"))
        entry["lineage_student_id"] = _clean(student.get("student_id"))
        entry["group"] = _clean(student.get("group"))
        if entry["group"] and entry["group"] not in entry["groups"]:
            entry["groups"].append(entry["group"])

    # ③ 云档案 + ④ 评审（同一只读连接；库不可用时降级并明说）
    try:
        with _readonly_connection(settings.REVIEW_DATABASE_PATH) as connection:
            tables = {
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "student_cloud_profiles" in tables:
                for row in connection.execute(
                    "SELECT school_name, student_name, updated_at "
                    "FROM student_cloud_profiles"
                ).fetchall():
                    name = _clean(row["student_name"])
                    if not name:
                        continue
                    entry = entry_for(row["school_name"], name)
                    _add_source(entry, "cloud")
                    updated = _clean(row["updated_at"])
                    if updated > entry["cloud_updated_at"]:
                        entry["cloud_updated_at"] = updated
            for row in connection.execute(
                "SELECT school_name, student_name, COUNT(*) AS n "
                "FROM review_results GROUP BY school_name, student_name"
            ).fetchall():
                name = _clean(row["student_name"])
                if not name:
                    continue
                entry = entry_for(row["school_name"], name)
                _add_source(entry, "review")
                entry["review_count"] += int(row["n"] or 0)
    except ReviewDataError as error:
        errors.append(error.code)

    result = []
    for entry in entries.values():
        entry["excluded"] = is_excluded(entry["school"], entry["name"])
        entry["is_test"] = _is_test_identity(
            entry["school"], entry["name"], entry["username"],
            entry["group"], " ".join(entry["groups"]),
        )
        tags = []
        if entry["excluded"]:
            tags.append("排除名单·不计入统计")
        if entry["is_test"]:
            tags.append("测试身份")
        if entry["account_active"] is False:
            tags.append("账号停用")
        if "account" not in entry["sources"]:
            tags.append("无平台账号")
        entry["tags"] = tags
        entry["source_labels"] = [SOURCE_LABELS[s] for s in entry["sources"]]
        result.append(entry)
    result.sort(key=lambda e: (e["school"], e["name"], e["username"]))
    return result, errors


def _school_alias_texts(school):
    """学校别名文本：原写法 + 别名表里指向它的短写法 + 归一键。"""
    texts = {_clean(school), _school_key(school)}
    canonical = SCHOOL_ALIASES.get(_clean(school), _clean(school))
    texts.add(canonical)
    for alias, target in SCHOOL_ALIASES.items():
        if target == canonical:
            texts.add(alias)
    return {t for t in texts if t}


def search_entries(entries, query):
    """按姓名/账号/谱系编号/学校别名/分组名子串搜索（大小写不敏感）。"""
    q = _clean(query).casefold()
    if not q:
        return list(entries)
    hits = []
    for entry in entries:
        haystacks = [
            entry["name"], entry["username"], entry["lineage_id"],
            entry["lineage_student_id"], entry["group"],
            " ".join(entry["groups"]),
        ]
        haystacks.extend(_school_alias_texts(entry["school"]))
        if any(q in _clean(h).casefold() for h in haystacks if h):
            hits.append(entry)
    return hits


def _sessions_db_path():
    configured = getattr(settings, "LEARNING_SESSIONS_DATABASE_PATH", None)
    if configured:
        return Path(configured)
    return Path(settings.REVIEW_DATABASE_PATH).parent / "learning_sessions.db"


def _fmt_seconds(seconds):
    try:
        total = float(seconds or 0)
    except (TypeError, ValueError):
        total = 0.0
    if total < 60:
        return f"{total:.0f} 秒"
    if total < 3600:
        return f"{total / 60:.1f} 分钟"
    return f"{total / 3600:.2f} 小时"


def heartbeat_timing(candidate_ids, *, days=14, today=None):
    """服务端心跳计时：总时长 + 按作业 + 近 N 天。

    总时长/按作业取 learning_sessions.effective_seconds（服务端累计）；
    近 N 天取 learning_heartbeats 已接受增量 effective_delta 按上海
    日期汇总。库/表不存在返回 available=False，不编 0。
    """
    ids = sorted({_clean(i) for i in candidate_ids if _clean(i)})
    result = {
        "available": False, "total_seconds": 0.0, "total_label": "",
        "session_count": 0, "last_heartbeat_at": "",
        "by_assignment": [], "recent_days": [], "recent_total_seconds": 0.0,
        "recent_total_label": "", "days": days,
    }
    if not ids:
        return result
    path = _sessions_db_path()
    if not path.is_file():
        return result
    placeholders = ",".join("?" for _ in ids)
    try:
        uri = f"{path.resolve().as_uri()}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=1.0)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only = ON")
            tables = {
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "learning_sessions" not in tables:
                return result
            rows = connection.execute(
                f"SELECT assignment_key, COUNT(*) AS n, "
                f"COALESCE(SUM(effective_seconds), 0) AS secs, "
                f"MAX(last_heartbeat_at) AS last_at "
                f"FROM learning_sessions WHERE student_id IN ({placeholders}) "
                f"GROUP BY assignment_key ORDER BY secs DESC",
                ids,
            ).fetchall()
            result["available"] = True
            for row in rows:
                secs = float(row["secs"] or 0)
                result["total_seconds"] += secs
                result["session_count"] += int(row["n"] or 0)
                last_at = _clean(row["last_at"])
                if last_at > result["last_heartbeat_at"]:
                    result["last_heartbeat_at"] = last_at
                result["by_assignment"].append({
                    "assignment_key": _clean(row["assignment_key"]) or "（未标注作业）",
                    "sessions": int(row["n"] or 0),
                    "seconds": round(secs, 1),
                    "label": _fmt_seconds(secs),
                    "last_heartbeat_at": last_at,
                })
            if "learning_heartbeats" in tables:
                now = today or datetime.now(DAY_TZ).date()
                start_day = now - timedelta(days=days - 1)
                cutoff = datetime(
                    start_day.year, start_day.month, start_day.day,
                    tzinfo=DAY_TZ,
                ).astimezone(timezone.utc).isoformat()
                hb_rows = connection.execute(
                    f"SELECT h.received_at AS received_at, "
                    f"h.effective_delta AS delta "
                    f"FROM learning_heartbeats h "
                    f"JOIN learning_sessions s ON s.session_id = h.session_id "
                    f"WHERE s.student_id IN ({placeholders}) "
                    f"AND h.accepted = 1 AND h.received_at >= ?",
                    [*ids, cutoff],
                ).fetchall()
                per_day = defaultdict(float)
                for row in hb_rows:
                    try:
                        at = datetime.fromisoformat(
                            _clean(row["received_at"]).replace("Z", "+00:00")
                        )
                    except ValueError:
                        continue
                    if at.tzinfo is None:
                        at = at.replace(tzinfo=timezone.utc)
                    per_day[at.astimezone(DAY_TZ).date()] += float(row["delta"] or 0)
                for offset in range(days):
                    day = start_day + timedelta(days=offset)
                    secs = round(per_day.get(day, 0.0), 1)
                    result["recent_days"].append({
                        "date": day.isoformat(),
                        "seconds": secs,
                        "label": _fmt_seconds(secs),
                    })
                    result["recent_total_seconds"] += secs
    except sqlite3.Error:
        return result
    result["total_seconds"] = round(result["total_seconds"], 1)
    result["total_label"] = _fmt_seconds(result["total_seconds"])
    result["recent_total_seconds"] = round(result["recent_total_seconds"], 1)
    result["recent_total_label"] = _fmt_seconds(result["recent_total_seconds"])
    return result


def _cloud_courses(school, name):
    """云档案课程完成情况（实测观看口径与 course_lineage 同阈值）。"""
    courses = []
    try:
        with _readonly_connection(settings.REVIEW_DATABASE_PATH) as connection:
            tables = {
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "student_cloud_profiles" not in tables:
                return courses
            rows = connection.execute(
                "SELECT school_name, snapshot_json, updated_at "
                "FROM student_cloud_profiles WHERE student_name = ?",
                (name,),
            ).fetchall()
    except ReviewDataError:
        return courses
    merged = {}
    for row in rows:
        if match_strength(row["school_name"], school) is None and _clean(row["school_name"]) != _clean(school):
            continue
        try:
            snapshot = json.loads(row["snapshot_json"] or "{}")
        except (TypeError, ValueError):
            continue
        progress = snapshot.get("progress") if isinstance(snapshot, dict) else None
        raw_courses = progress.get("courses") if isinstance(progress, dict) else None
        if isinstance(raw_courses, dict):
            merged.update(raw_courses)
    for course in merged.values():
        if not isinstance(course, dict):
            continue
        items = [i for i in (course.get("items") or {}).values() if isinstance(i, dict)]
        completed = sum(1 for i in items if i.get("completed") is True)
        qualified = 0
        for item in items:
            summary = item.get("watch_summary")
            if item.get("completed") is not True or not isinstance(summary, dict):
                continue
            try:
                if (float(summary.get("effective_watch_ratio") or 0) >= 0.85
                        and float(summary.get("max_position_ratio") or 0) >= 0.90):
                    qualified += 1
            except (TypeError, ValueError):
                continue
        courses.append({
            "title": _clean(course.get("title")) or "（未命名课程）",
            "total": len(items),
            "completed": completed,
            "qualified_watch": qualified,
            "updated_at": _clean(course.get("updated_at")),
        })
    courses.sort(key=lambda c: c["title"])
    return courses


def _lineage_progress(school, name):
    """谱系进度：校准与实测分开（复用 course_lineage 汇总，不重算口径）。"""
    student = None
    for candidate in _load_lineage_students():
        if _clean(candidate.get("name")) == name and (
            _school_key(candidate.get("school")) == _school_key(school)
            or match_strength(candidate.get("school"), school)
        ):
            student = candidate
            break
    if student is None:
        return None
    # 云档案快照（同校写法合并）+ 评审行，喂给既有汇总函数。
    profile = {"progress": {"courses": {}}}
    reviews = []
    try:
        with _readonly_connection(settings.REVIEW_DATABASE_PATH) as connection:
            tables = {
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "student_cloud_profiles" in tables:
                for row in connection.execute(
                    "SELECT school_name, snapshot_json FROM student_cloud_profiles "
                    "WHERE student_name = ?",
                    (name,),
                ).fetchall():
                    if _school_key(row["school_name"]) != _school_key(school):
                        continue
                    try:
                        snapshot = json.loads(row["snapshot_json"] or "{}")
                    except (TypeError, ValueError):
                        continue
                    courses = ((snapshot.get("progress") or {}).get("courses") or {})
                    if isinstance(courses, dict):
                        profile["progress"]["courses"].update(courses)
            for row in connection.execute(
                "SELECT * FROM review_results WHERE student_name = ?",
                (name,),
            ).fetchall():
                if _school_key(row["school_name"]) == _school_key(school):
                    reviews.append(dict(row))
    except ReviewDataError:
        pass
    from .course_lineage import summarize_student_lineage

    summary = summarize_student_lineage(student, profile, reviews)
    summary.pop("unmatched_video_keys", None)
    summary["group"] = _clean(student.get("group"))
    summary["candidate_status"] = _clean(student.get("candidate_status"))
    return summary


def _submission_summary(school, name):
    """提交成绩汇总：评审记录（按作业最新口径从简：全部记录聚合）+ 教师结论。"""
    summary = {
        "available": False, "record_count": 0, "assignment_count": 0,
        "scored_count": 0, "avg_score": None, "last_checked_at": "",
        "by_assignment": [], "feedback_count": 0, "final_scores": [],
    }
    try:
        with _readonly_connection(settings.REVIEW_DATABASE_PATH) as connection:
            rows = connection.execute(
                "SELECT school_name, assignment_name, score, max_score, status, "
                "checked_at FROM review_results WHERE student_name = ? "
                "ORDER BY checked_at DESC",
                (name,),
            ).fetchall()
    except ReviewDataError:
        rows = []
    matched = [r for r in rows if _school_key(r["school_name"]) == _school_key(school)]
    if matched:
        summary["available"] = True
        summary["record_count"] = len(matched)
        summary["last_checked_at"] = _clean(matched[0]["checked_at"])
        per_assignment = {}
        scores = []
        for row in matched:
            title = _clean(row["assignment_name"]) or "（未命名作业）"
            bucket = per_assignment.setdefault(title, {
                "assignment_name": title, "records": 0,
                "latest_score": None, "max_score": None,
                "latest_checked_at": "",
            })
            bucket["records"] += 1
            if not bucket["latest_checked_at"]:
                bucket["latest_checked_at"] = _clean(row["checked_at"])
                bucket["latest_score"] = row["score"]
                bucket["max_score"] = row["max_score"]
            if row["score"] is not None:
                scores.append(float(row["score"]))
        summary["assignment_count"] = len(per_assignment)
        summary["scored_count"] = len(scores)
        if scores:
            summary["avg_score"] = round(sum(scores) / len(scores), 1)
        summary["by_assignment"] = sorted(
            per_assignment.values(),
            key=lambda b: b["latest_checked_at"], reverse=True,
        )[:50]
    feedback = TeacherFeedback.objects.filter(student_name=name)
    feedback = [f for f in feedback if _school_key(f.school_name) == _school_key(school)]
    summary["feedback_count"] = len(feedback)
    summary["final_scores"] = [
        {
            "assignment_name": f.assignment_name,
            "teacher_score": f.teacher_score,
            "ai_weight_percent": f.ai_weight_percent,
            "final_score": f.final_score,
            "decision": f.get_decision_display(),
            "created_at": f.created_at.isoformat(timespec="seconds") if f.created_at else "",
        }
        for f in feedback[:20]
    ]
    return summary


def student_detail(entry):
    """组装详情：身份 + 心跳计时 + 进度（校准/实测分开）+ 提交成绩。"""
    school, name = entry["school"], entry["name"]
    candidate_ids = [name, entry.get("lineage_student_id"), entry.get("username")]
    return {
        "entry": entry,
        "timing": heartbeat_timing(candidate_ids),
        "lineage": _lineage_progress(school, name),
        "cloud_courses": _cloud_courses(school, name),
        "submissions": _submission_summary(school, name),
    }


def find_entry(entries, school, name):
    key = _identity_key(school, name)
    for entry in entries:
        if _identity_key(entry["school"], entry["name"]) == key:
            return entry
    return None
