import json
import importlib.util
import sqlite3
from pathlib import Path


def _clean(value):
    return " ".join(str(value or "").strip().split())


def _connect(path: Path):
    return sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True)


def _tables(conn):
    return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _columns(conn, table):
    return {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}


def identity_exists(db_path, lineage_path, school, student):
    school, student = _clean(school), _clean(student)
    if not school or not student:
        return False
    try:
        with _connect(Path(db_path)) as conn:
            for table in ("student_cloud_profiles", "review_results"):
                if table in _tables(conn) and {"school_name", "student_name"} <= _columns(conn, table):
                    row = conn.execute(
                        f'SELECT 1 FROM "{table}" WHERE trim(school_name)=? AND trim(student_name)=? LIMIT 1',
                        (school, student),
                    ).fetchone()
                    if row:
                        return True
    except (OSError, sqlite3.Error):
        pass
    try:
        raw = json.loads(Path(lineage_path).read_text(encoding="utf-8"))
        people = raw.get("students", raw) if isinstance(raw, dict) else raw
        return any(_clean(x.get("school_name")) == school and _clean(x.get("student_name")) == student for x in people if isinstance(x, dict))
    except (OSError, ValueError, TypeError):
        return False


def _teacher_aligned_summary(db_path, lineage_path, module_path, school, student):
    if not module_path or not Path(module_path).is_file():
        return None
    raw = json.loads(Path(lineage_path).read_text(encoding="utf-8"))
    candidates = raw.get("students", []) if isinstance(raw, dict) else []
    person = next((item for item in candidates if isinstance(item, dict)
                   and _clean(item.get("school")) == school and _clean(item.get("name")) == student), None)
    if person is None:
        return None
    spec = importlib.util.spec_from_file_location("studycheck_teacher_course_lineage", str(module_path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with _connect(Path(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        profiles = conn.execute("SELECT snapshot_json FROM student_cloud_profiles WHERE trim(school_name)=? AND trim(student_name)=?", (school, student)).fetchall()
        reviews = conn.execute("SELECT * FROM review_results WHERE trim(school_name)=? AND trim(student_name)=?", (school, student)).fetchall()
    courses = {}
    for row in profiles:
        try:
            snapshot = json.loads(row["snapshot_json"] or "{}")
            courses.update(((snapshot.get("progress") or {}).get("courses") or {}))
        except (TypeError, ValueError):
            continue
    return module.summarize_student_lineage(person, {"progress": {"courses": courses}}, [dict(row) for row in reviews])


def load_progress(db_path, lineage_path, school, student, teacher_module_path=None):
    result = {"school": school, "student": student, "submissions": [], "courses": [], "review_count": 0,
              "submitted": 0, "watched": 0, "pending": 0, "last_sync": "暂无云端同步记录"}
    try:
        with _connect(Path(db_path)) as conn:
            conn.row_factory = sqlite3.Row
            tables = _tables(conn)
            if "review_results" in tables:
                cols = _columns(conn, "review_results")
                wanted = [x for x in ("assignment_name", "learning_day_key", "checked_at", "updated_at", "score", "status") if x in cols]
                select = ", ".join(wanted) if wanted else "rowid"
                rows = conn.execute(
                    f'SELECT {select} FROM review_results WHERE trim(school_name)=? AND trim(student_name)=? ORDER BY rowid DESC',
                    (school, student),
                ).fetchall()
                result["review_count"] = len(rows)
                result["submitted"] = len(rows)
                for row in rows[:100]:
                    item = dict(row)
                    item["title"] = item.get("assignment_name") or "已提交作业"
                    item["time"] = item.get("checked_at") or item.get("updated_at") or ""
                    result["submissions"].append(item)
                times = [x["time"] for x in result["submissions"] if x["time"]]
                if times:
                    result["last_sync"] = max(times)
            if "student_cloud_profiles" in tables:
                cols = _columns(conn, "student_cloud_profiles")
                json_col = next((x for x in ("snapshot_json", "profile_json", "data_json", "payload_json") if x in cols), None)
                if json_col:
                    row = conn.execute(
                        f'SELECT "{json_col}" FROM student_cloud_profiles WHERE trim(school_name)=? AND trim(student_name)=? ORDER BY rowid DESC LIMIT 1',
                        (school, student),
                    ).fetchone()
                    if row and row[0]:
                        snap = json.loads(row[0])
                        courses = snap.get("progress", {}).get("courses", snap.get("courses", {}))
                        iterable = courses.values() if isinstance(courses, dict) else courses
                        for course in iterable or []:
                            if not isinstance(course, dict):
                                continue
                            items = course.get("items") or course.get("episodes") or []
                            items = items.values() if isinstance(items, dict) else items
                            item_list = [x for x in items if isinstance(x, dict)]
                            watched = sum(bool(x.get("completed") or x.get("watched") or x.get("watch_completed")) for x in item_list)
                            result["watched"] += watched
                            result["courses"].append({"title": course.get("title") or course.get("name") or "学习任务", "total": len(item_list), "watched": watched})
    except (OSError, sqlite3.Error, ValueError):
        result["warning"] = "云端进度数据暂时不可用，请稍后刷新。"
    result["pending"] = max(result["watched"] - result["submitted"], 0)
    try:
        aligned = _teacher_aligned_summary(db_path, lineage_path, teacher_module_path, school, student)
    except (OSError, sqlite3.Error, ValueError, ImportError, AttributeError, KeyError):
        aligned = None
    if aligned:
        target = int(aligned.get("target_video_count") or 0)
        recognized = int(aligned.get("recognized_unique_count") or 0)
        result.update({"teacher_aligned": True, "target": target, "recognized": recognized,
                       "remaining": int(aligned.get("remaining_video_count") or 0),
                       "percent": round(recognized * 100 / target, 1) if target else 0,
                       "calibrated_baseline": int(aligned.get("student_report_or_cloud_baseline_count") or 0),
                       "watched": int(aligned.get("measured_watch_count") or 0),
                       "filled": int(aligned.get("filled_count") or 0),
                       "submitted": int(aligned.get("submitted_video_count") or 0),
                       "pending": int(aligned.get("unmatched_submission_count") or 0)})
    else:
        result.update({"teacher_aligned": False, "target": 0, "recognized": 0, "remaining": 0,
                       "percent": 0, "calibrated_baseline": 0, "filled": 0})
    return result
