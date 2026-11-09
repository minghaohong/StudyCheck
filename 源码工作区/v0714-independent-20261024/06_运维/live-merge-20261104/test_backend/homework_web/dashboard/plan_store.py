"""排期方案的云端存储：把「哪天几点做什么」变成可发布、可追溯的方案。

为什么不用 Django 模型
----------------------
学生端只连接收器（读 `review_results.sqlite3`），不连 Django 的 db.sqlite3。
教师端生成的方案必须能被接收器读到，所以放在同一个评审库里，和
`schedule_store` / `resubmit_store` 保持同一套做法。

约定
----
- 一个方案 = 一个批次（batch），包含若干学生的若干时段项（item）。
- 批次 `draft` 时学生看不到；`published` 才对接收器可见；`closed` 表示已结束。
- `item_id` 沿用排期引擎的内容寻址 id（同一任务/日期/开始时间 → 同一 id），
  重复保存同一份方案不会产生第二份一模一样的数据。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

VALID_STATUS = {"draft", "published", "closed"}
VALID_ITEM_STATUS = {"planned", "done", "missed", "skipped"}


class PlanError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def identity_key(student_name: str, school_name: str) -> str:
    normalized = f"{school_name.strip().casefold()}\n{student_name.strip().casefold()}"
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


@contextmanager
def _connect(database_path: Path | str):
    conn = sqlite3.connect(str(database_path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=10000")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_tables(database_path: Path | str) -> None:
    with _connect(database_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS study_plan_batches (
                batch_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                week INTEGER NOT NULL DEFAULT 1,
                start_date TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'draft',
                options_json TEXT NOT NULL DEFAULT '{}',
                student_count INTEGER NOT NULL DEFAULT 0,
                item_count INTEGER NOT NULL DEFAULT 0,
                unscheduled_count INTEGER NOT NULL DEFAULT 0,
                created_by TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                published_at TEXT NOT NULL DEFAULT ''
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS study_plan_items (
                item_id TEXT PRIMARY KEY,
                batch_id TEXT NOT NULL,
                student_key TEXT NOT NULL,
                student_name TEXT NOT NULL,
                school_name TEXT NOT NULL,
                task_id TEXT NOT NULL,
                title TEXT NOT NULL,
                plan_date TEXT NOT NULL,
                start TEXT NOT NULL,
                end TEXT NOT NULL,
                minutes INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'planned',
                updated_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_plan_items_student
            ON study_plan_items(student_key, plan_date)
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_plan_items_batch
            ON study_plan_items(batch_id)
        """)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _public_batch(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "batch_id": row["batch_id"],
        "title": row["title"],
        "week": int(row["week"]),
        "start_date": row["start_date"],
        "status": row["status"],
        "options": json.loads(row["options_json"] or "{}"),
        "student_count": int(row["student_count"]),
        "item_count": int(row["item_count"]),
        "unscheduled_count": int(row["unscheduled_count"]),
        "created_by": row["created_by"],
        "created_at": row["created_at"],
        "published_at": row["published_at"],
    }


def create_batch(database_path: Path | str, *, title: str, week: int, start_date: str,
                 options: dict[str, Any] | None, created_by: str,
                 plans: list[dict[str, Any]]) -> dict[str, Any]:
    """plans 是教师端预览出来的结果列表：每人一条 `{student_name, school_name, plan}`。

    内容相同（同一批学生、同一批时段项）重复保存会复用同一个 batch_id，
    避免老师连点两次生成两套方案。
    """
    if not plans:
        raise PlanError("EMPTY_PLAN", "还没有可保存的排期结果。")
    raw_items: list[dict[str, Any]] = []
    unscheduled = 0
    for entry in plans:
        name = str(entry.get("student_name") or "").strip()
        school = str(entry.get("school_name") or "").strip()
        student_key = identity_key(name, school)
        plan = entry.get("plan") or {}
        unscheduled += len(plan.get("unscheduled") or [])
        for item in plan.get("items") or []:
            raw_items.append({
                # content_id 是排期引擎给的内容寻址 id；真正落库的 item_id 还要加批次前缀，
                # 否则同一学生同样任务在新方案里会顶掉旧方案的那一条（批次之间会互相覆盖）。
                "content_id": str(item.get("item_id") or ""),
                "student_key": student_key,
                "student_name": name,
                "school_name": school,
                "task_id": str(item.get("task_id") or ""),
                "title": str(item.get("title") or "")[:80],
                "plan_date": str(item.get("date") or ""),
                "start": str(item.get("start") or ""),
                "end": str(item.get("end") or ""),
                # 负数或缺失时长一律按 0 存，避免汇总出现「-30 分钟」这种脏数据。
                "minutes": max(0, int(item.get("minutes") or 0)),
                # 允许调用方带回已有状态（例如导出一份已经做了一部分的计划），
                # 非法状态一律按 planned 处理，不能让脏数据进库。
                "status": (str(item.get("status") or "planned")
                           if str(item.get("status") or "planned") in VALID_ITEM_STATUS else "planned"),
            })
    if not raw_items:
        raise PlanError("EMPTY_PLAN", "所有任务都没排进去，先放宽约束或减少任务量。")
    for item in raw_items:
        if not item["content_id"] or not item["plan_date"] or not item["start"] or not item["end"]:
            raise PlanError("INVALID_ITEM", "排期项缺少编号或时间，无法保存。")

    digest = hashlib.sha1(
        json.dumps({
            "title": title, "week": int(week), "start_date": start_date,
            "items": [[item["content_id"], item["student_key"], item["plan_date"],
                       item["start"], item["end"]]
                      for item in sorted(raw_items, key=lambda value: (value["student_key"], value["content_id"]))],
        }, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:12]
    batch_id = f"pb_{digest}"
    # 批次前缀避免新方案顶掉旧方案；学生前缀避免同班两人同样任务同时段互相覆盖。
    items = [
        {**item, "item_id": f"{digest}:{item['student_key'][:8]}:{item['content_id']}"}
        for item in raw_items
    ]
    now = _now()
    with _connect(database_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute("SELECT * FROM study_plan_batches WHERE batch_id=?", (batch_id,)).fetchone()
        if existing:
            result = _public_batch(existing) or {}
            result["reused"] = True
            return result
        conn.execute("""
            INSERT INTO study_plan_batches
            (batch_id, title, week, start_date, status, options_json, student_count,
             item_count, unscheduled_count, created_by, created_at)
            VALUES (?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?, ?)
        """, (batch_id, title[:120], int(week), start_date,
              json.dumps(options or {}, ensure_ascii=False), len(plans), len(items),
              unscheduled, str(created_by)[:100], now))
        conn.executemany("""
            INSERT OR REPLACE INTO study_plan_items
            (item_id, batch_id, student_key, student_name, school_name, task_id, title,
             plan_date, start, end, minutes, status, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, [(item["item_id"], batch_id, item["student_key"], item["student_name"],
               item["school_name"], item["task_id"], item["title"], item["plan_date"],
               item["start"], item["end"], item["minutes"], item["status"], now) for item in items])
        return _public_batch(conn.execute(
            "SELECT * FROM study_plan_batches WHERE batch_id=?", (batch_id,)
        ).fetchone()) or {}


def set_status(database_path: Path | str, *, batch_id: str, status: str) -> dict[str, Any]:
    if status not in {"published", "closed", "draft"}:
        raise PlanError("INVALID_STATUS", "方案状态无效。")
    with _connect(database_path) as conn:
        row = conn.execute("SELECT * FROM study_plan_batches WHERE batch_id=?", (batch_id,)).fetchone()
        if not row:
            raise PlanError("NOT_FOUND", "方案不存在。")
        published_at = row["published_at"]
        if status == "published" and not published_at:
            published_at = _now()
        conn.execute(
            "UPDATE study_plan_batches SET status=?, published_at=? WHERE batch_id=?",
            (status, published_at, batch_id),
        )
        if status == "published":
            # 新方案一旦发布，就把「覆盖到同一批学生」的旧方案自动结束。
            # 否则学生会同时看到两份计划：同一任务被排两次，做完一份另一份还挂着。
            conn.execute("""
                UPDATE study_plan_batches SET status='closed'
                WHERE status='published' AND batch_id <> ?
                  AND batch_id IN (
                      SELECT DISTINCT i.batch_id FROM study_plan_items i
                      WHERE i.student_key IN (
                          SELECT student_key FROM study_plan_items WHERE batch_id=?
                      )
                  )
            """, (batch_id, batch_id))
        return _public_batch(conn.execute(
            "SELECT * FROM study_plan_batches WHERE batch_id=?", (batch_id,)
        ).fetchone()) or {}


def list_batches(database_path: Path | str, limit: int = 30) -> list[dict[str, Any]]:
    with _connect(database_path) as conn:
        rows = conn.execute(
            "SELECT * FROM study_plan_batches ORDER BY created_at DESC LIMIT ?",
            (max(1, min(100, int(limit))),),
        ).fetchall()
    return [item for item in (_public_batch(row) for row in rows) if item]


def get_batch(database_path: Path | str, batch_id: str) -> dict[str, Any] | None:
    with _connect(database_path) as conn:
        row = conn.execute("SELECT * FROM study_plan_batches WHERE batch_id=?", (batch_id,)).fetchone()
        if not row:
            return None
        batch = _public_batch(row) or {}
        students = conn.execute("""
            SELECT student_name, school_name, count(*) AS items, min(plan_date) AS first_date,
                   max(plan_date) AS last_date, sum(minutes) AS minutes
            FROM study_plan_items WHERE batch_id=?
            GROUP BY student_key ORDER BY school_name, student_name
        """, (batch_id,)).fetchall()
        batch["students"] = [dict(item) for item in students]
        return batch


def items_for_student(database_path: Path | str, *, student_name: str, school_name: str,
                      published_only: bool = True, batch_id: str = "") -> list[dict[str, Any]]:
    """学生能看到的计划项；默认只返回已发布方案。"""
    key = identity_key(student_name, school_name)
    sql = """
        SELECT i.* FROM study_plan_items i
        JOIN study_plan_batches b ON b.batch_id = i.batch_id
        WHERE i.student_key = ?
    """
    params: list[Any] = [key]
    if published_only:
        sql += " AND b.status = 'published'"
    if batch_id:
        sql += " AND i.batch_id = ?"
        params.append(batch_id)
    sql += " ORDER BY i.plan_date, i.start"
    with _connect(database_path) as conn:
        rows = conn.execute(sql, params).fetchall()
    return [{
        "item_id": row["item_id"],
        "batch_id": row["batch_id"],
        "task_id": row["task_id"],
        "title": row["title"],
        "date": row["plan_date"],
        "start": row["start"],
        "end": row["end"],
        "minutes": int(row["minutes"]),
        "status": row["status"],
    } for row in rows]


def student_days(database_path: Path | str, *, student_name: str, school_name: str) -> list[dict[str, Any]]:
    """按天汇总，学生端「今日/本周计划」直接用这个。"""
    items = items_for_student(database_path, student_name=student_name, school_name=school_name)
    days: dict[str, dict[str, Any]] = {}
    for item in items:
        day = days.setdefault(item["date"], {"date": item["date"], "minutes": 0, "items": []})
        day["minutes"] += item["minutes"]
        day["items"].append(item)
    return [days[key] for key in sorted(days)]


def set_item_status(database_path: Path | str, *, item_id: str, status: str) -> dict[str, Any]:
    if status not in VALID_ITEM_STATUS:
        raise PlanError("INVALID_STATUS", "计划项状态无效。")
    with _connect(database_path) as conn:
        row = conn.execute("SELECT * FROM study_plan_items WHERE item_id=?", (item_id,)).fetchone()
        if not row:
            raise PlanError("NOT_FOUND", "计划项不存在。")
        conn.execute("UPDATE study_plan_items SET status=?, updated_at=? WHERE item_id=?",
                     (status, _now(), item_id))
        return dict(row) | {"status": status}


def sweep_overdue(database_path: Path | str, *, now: datetime | None = None) -> int:
    """把「已经过了结束时间还没做」的计划项标成 missed。

    什么时候跑：教师打开方案页、学生拉取计划时各跑一次（都是幂等的）。
    为什么不建定时任务：这个库是双进程共用（web + receiver），
    多一个常驻定时器就多一处状态漂移；放在读路径上既够用又不会漏。
    """
    current = now or datetime.now()
    today = current.date().isoformat()
    clock = current.strftime("%H:%M")
    with _connect(database_path) as conn:
        cursor = conn.execute("""
            UPDATE study_plan_items SET status='missed', updated_at=?
            WHERE status='planned'
              AND batch_id IN (SELECT batch_id FROM study_plan_batches WHERE status='published')
              AND (plan_date < ? OR (plan_date = ? AND end < ?))
        """, (_now(), today, today, clock))
        return int(cursor.rowcount or 0)


def items_for_batch(database_path: Path | str, batch_id: str) -> list[dict[str, Any]]:
    """教师端逐条查看/微调用：带学生姓名，按学生、日期、开始时间排序。"""
    with _connect(database_path) as conn:
        rows = conn.execute("""
            SELECT * FROM study_plan_items WHERE batch_id=?
            ORDER BY school_name, student_name, plan_date, start
        """, (batch_id,)).fetchall()
    return [_item_row(row) for row in rows]


def _item_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "item_id": row["item_id"],
        "batch_id": row["batch_id"],
        "student_name": row["student_name"],
        "school_name": row["school_name"],
        "task_id": row["task_id"],
        "title": row["title"],
        "date": row["plan_date"],
        "start": row["start"],
        "end": row["end"],
        "minutes": int(row["minutes"]),
        "status": row["status"],
    }


def update_item(database_path: Path | str, *, item_id: str, plan_date: str,
                start: str, end: str) -> dict[str, Any]:
    """教师微调某一条计划项的时间。

    只允许改时间：任务、学生、批次都不动。同一天同一学生不能改出重叠，
    这是教师手改最容易犯的错，必须在写入前拦住。
    """
    day = str(plan_date or "").strip()
    try:
        datetime.strptime(day, "%Y-%m-%d")
    except ValueError as exc:
        raise PlanError("BAD_DATE", "日期格式应为 YYYY-MM-DD。") from exc
    begin, finish = _clock(start), _clock(end)
    if begin is None or finish is None or finish <= begin:
        raise PlanError("BAD_TIME", "时间要写成 HH:MM，且结束晚于开始。")
    # start/end 列是 TEXT，必须用同样格式的字符串比较；
    # 传整数会被 TEXT 亲和性转成 '870'，'870' < '14:00' 恒为假，冲突就漏了。
    begin_text = f"{begin // 60:02d}:{begin % 60:02d}"
    finish_text = f"{finish // 60:02d}:{finish % 60:02d}"
    with _connect(database_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM study_plan_items WHERE item_id=?", (item_id,)).fetchone()
        if not row:
            raise PlanError("NOT_FOUND", "计划项不存在。")
        overlap = conn.execute("""
            SELECT title, start, end FROM study_plan_items
            WHERE batch_id=? AND student_key=? AND plan_date=? AND item_id<>?
              AND status<>'skipped' AND start < ? AND ? < end
            LIMIT 1
        """, (row["batch_id"], row["student_key"], day, item_id, finish_text, begin_text)).fetchone()
        if overlap:
            raise PlanError(
                "OVERLAP",
                f"和「{overlap['title']}」冲突：{overlap['start']}–{overlap['end']}。",
            )
        conn.execute("""
            UPDATE study_plan_items
            SET plan_date=?, start=?, end=?, minutes=?, updated_at=?
            WHERE item_id=?
        """, (day, begin_text, finish_text, finish - begin, _now(), item_id))
        conn.execute("""
            UPDATE study_plan_batches SET item_count=(
                SELECT count(*) FROM study_plan_items WHERE batch_id=?
            ) WHERE batch_id=?
        """, (row["batch_id"], row["batch_id"]))
        return _item_row(conn.execute("SELECT * FROM study_plan_items WHERE item_id=?", (item_id,)).fetchone())


def clock_minutes(value: Any) -> int | None:
    """HH:MM → 分钟；视图做冲突检查时要和这里口径一致。"""
    return _clock(value)


def _clock(value: Any) -> int | None:
    text = str(value or "").strip()
    parts = text.split(":")
    if len(parts) != 2:
        return None
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        return None
    return hour * 60 + minute


def batches_for_student(database_path: Path | str, *, student_name: str, school_name: str) -> list[dict[str, Any]]:
    """学生能看到的已发布方案清单（标题/发布时间/条数），用于「老师发了新计划」提示。"""
    key = identity_key(student_name, school_name)
    with _connect(database_path) as conn:
        rows = conn.execute("""
            SELECT b.batch_id, b.title, b.week, b.published_at,
                   count(i.item_id) AS item_count,
                   sum(i.minutes) AS minutes
            FROM study_plan_batches b
            JOIN study_plan_items i ON i.batch_id = b.batch_id
            WHERE b.status='published' AND i.student_key=?
            GROUP BY b.batch_id
            ORDER BY b.published_at DESC, b.created_at DESC
        """, (key,)).fetchall()
    return [{
        "batch_id": row["batch_id"],
        "title": row["title"],
        "week": int(row["week"]),
        "published_at": row["published_at"],
        "item_count": int(row["item_count"]),
        "minutes": int(row["minutes"] or 0),
    } for row in rows]


def reschedule_leave(database_path: Path | str, *, student_name: str, school_name: str,
                     leave_date: str, schedule: dict[str, Any] | None = None,
                     days: int = 7) -> dict[str, Any]:
    """学生请假：把当天「还没开始」的计划项挪到后面有空的日子。

    只动 `planned`：已完成的保留，跳过的也不再翻出来。
    挪不动的任务不假装成功——原样留在待重排清单里，由老师决定。
    """
    from datetime import date as _date, timedelta as _timedelta

    from . import schedule_planner

    day = str(leave_date or "").strip()
    try:
        begin_date = _date.fromisoformat(day)
    except ValueError as exc:
        raise PlanError("BAD_DATE", "请假日期格式应为 YYYY-MM-DD。") from exc
    key = identity_key(student_name, school_name)
    with _connect(database_path) as conn:
        rows = conn.execute("""
            SELECT i.*, b.week, b.options_json FROM study_plan_items i
            JOIN study_plan_batches b ON b.batch_id = i.batch_id
            WHERE i.student_key=? AND i.plan_date=? AND i.status='planned'
              AND b.status='published'
        """, (key, day)).fetchall()
    if not rows:
        return {"ok": True, "moved": 0, "unscheduled": [], "batch_id": "", "reason": "这一天没有待做计划项"}
    if schedule is None:
        from . import schedule_store as _schedule_store

        stored = _schedule_store.get_schedule(database_path, student_name=student_name,
                                              school_name=school_name)
        schedule = (stored or {}).get("payload") or {}

    batch_id = rows[0]["batch_id"]
    if len({row["batch_id"] for row in rows}) > 1:
        # 同一天挂在多个方案上属于异常状态，先交给老师处理，避免挪错。
        raise PlanError("MULTIPLE_BATCHES", "这一天同时属于多个方案，请先收敛方案再重排。")

    tasks = [
        {"task_id": row["task_id"], "title": row["title"], "minutes": int(row["minutes"]),
         "deadline": "", "priority": 50}
        for row in rows
    ]
    options = json.loads(rows[0]["options_json"] or "{}") or {}
    plan = schedule_planner.build_plan(
        schedule=schedule, tasks=tasks, week=int(rows[0]["week"]),
        options={
            "start_date": (begin_date + _timedelta(days=1)).isoformat(),
            "days": max(1, min(14, int(days))),
            "daily_max_minutes": int(options.get("daily_max_minutes") or 90),
            "max_chunk": int(options.get("max_chunk") or 60),
            "split": bool(options.get("split", True)),
        },
    )
    planned_task_ids = sorted({item["task_id"] for item in plan["items"]})
    if not planned_task_ids:
        # 后面几天一点空都没有：保留原计划，别把任务删掉变成「凭空消失」。
        return {
            "ok": True, "moved": 0, "unscheduled": plan["unscheduled"],
            "batch_id": batch_id, "reason": "后面几天排不下，已保留原计划，请老师手工调整",
        }
    digest = batch_id[3:] if batch_id.startswith("pb_") else batch_id
    now = _now()
    with _connect(database_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        # 只删「确实挪成功了」的那些任务；排不下的原样留着，由老师处理。
        placeholders = ",".join("?" for _ in planned_task_ids)
        conn.execute(f"""
            DELETE FROM study_plan_items
            WHERE batch_id=? AND student_key=? AND plan_date=? AND status='planned'
              AND task_id IN ({placeholders})
        """, (batch_id, key, day, *planned_task_ids))
        for item in plan["items"]:
            conn.execute("""
                INSERT OR REPLACE INTO study_plan_items
                (item_id, batch_id, student_key, student_name, school_name, task_id, title,
                 plan_date, start, end, minutes, status, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'planned', ?)
            """, (f"{digest}:{key[:8]}:{item['item_id']}", batch_id, key,
                  student_name.strip(), school_name.strip(), item["task_id"], item["title"],
                  item["date"], item["start"], item["end"], int(item["minutes"]), now))
        conn.execute("""
            UPDATE study_plan_batches SET item_count=(
                SELECT count(*) FROM study_plan_items WHERE batch_id=?
            ) WHERE batch_id=?
        """, (batch_id, batch_id))
    return {
        "ok": True,
        "moved": len(plan["items"]),
        "unscheduled": plan["unscheduled"],
        "batch_id": batch_id,
        "reason": "",
    }


# --------------------------------------------------------------------------- #
# 学生自助报备（请假/不在校）
#
# 为什么不需要审批：报备描述的是**已经发生的事实**（明天要回家、今天发烧），
# 审批只是把「学生说了」变成「老师确认了」，而排期需要的是事实本身。
# 等审批会让任务一直占着那天，学生回来发现欠了一堆——这才是真正的损失。
# 所以：报备即生效 → 立刻重排 → 结果如实回给学生，老师端只做知情与兜底。
# --------------------------------------------------------------------------- #

ABSENCE_SOURCE = {"student", "teacher"}
MAX_ABSENCE_DAYS = 30


def init_absence_tables(database_path: Path | str) -> None:
    with _connect(database_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS student_absences (
                absence_id TEXT PRIMARY KEY,
                student_key TEXT NOT NULL,
                student_name TEXT NOT NULL,
                school_name TEXT NOT NULL,
                absence_date TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT 'student',
                reschedule_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                UNIQUE(student_key, absence_date)
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_absences_student
            ON student_absences(student_key, absence_date)
        """)


def report_absence(database_path: Path | str, *, student_name: str, school_name: str,
                   dates: list[str], reason: str = "", source: str = "student",
                   schedule: dict[str, Any] | None = None, days: int = 7) -> dict[str, Any]:
    """报备若干天不在校，并立即把这些天没开始的计划项挪走。

    返回里 `moved / unscheduled / notes` 都是给学生看的实话：
    挪了几个、哪些挪不动、为什么。挪不动的项**原样留在原日期**，
    绝不能让「报备成功」看起来像「任务已经安排好了」。
    """
    from datetime import date as _date

    name = str(student_name or "").strip()
    school = str(school_name or "").strip()
    if not name or not school:
        raise PlanError("INVALID_IDENTITY", "缺少姓名或学校，无法报备。")
    if source not in ABSENCE_SOURCE:
        source = "student"

    cleaned: list[str] = []
    for raw in dates or []:
        text = str(raw or "").strip()
        try:
            day = _date.fromisoformat(text)
        except ValueError as exc:
            raise PlanError("BAD_DATE", f"日期「{text}」格式应为 YYYY-MM-DD。") from exc
        if day.isoformat() not in cleaned:
            cleaned.append(day.isoformat())
    if not cleaned:
        raise PlanError("EMPTY_DATES", "请至少选择一天。")
    if len(cleaned) > MAX_ABSENCE_DAYS:
        raise PlanError("TOO_MANY_DAYS", f"一次最多报备 {MAX_ABSENCE_DAYS} 天。")

    key = identity_key(name, school)
    note = str(reason or "").strip()[:200]
    init_absence_tables(database_path)
    now = _now()
    with _connect(database_path) as conn:
        for day in cleaned:
            existing = conn.execute(
                "SELECT absence_id FROM student_absences WHERE student_key=? AND absence_date=?",
                (key, day),
            ).fetchone()
            if existing:
                # 同一天重复报备：更新理由，不新增记录，避免学生点两次出现两条。
                conn.execute(
                    "UPDATE student_absences SET reason=?, source=?, created_at=? WHERE absence_id=?",
                    (note, source, now, existing["absence_id"]),
                )
            else:
                conn.execute("""
                    INSERT INTO student_absences
                    (absence_id, student_key, student_name, school_name, absence_date,
                     reason, source, reschedule_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, '{}', ?)
                """, (f"ab_{uuid.uuid4().hex[:16]}", key, name, school, day, note, source, now))

    moved = 0
    unscheduled: list[dict[str, Any]] = []
    notes: list[str] = []
    for day in cleaned:
        try:
            result = reschedule_leave(
                database_path, student_name=name, school_name=school,
                leave_date=day, schedule=schedule, days=days,
            )
        except PlanError as exc:
            # 报备本身已经写进去了；重排失败只是「这天没挪成」，必须说清楚原因。
            notes.append(f"{day}：{exc}")
            continue
        moved += int(result.get("moved") or 0)
        unscheduled.extend(result.get("unscheduled") or [])
        if result.get("reason"):
            notes.append(f"{day}：{result['reason']}")

    with _connect(database_path) as conn:
        summary = json.dumps(
            {"moved": moved, "unscheduled": len(unscheduled)},
            ensure_ascii=False, sort_keys=True,
        )
        for day in cleaned:
            conn.execute(
                "UPDATE student_absences SET reschedule_json=? WHERE student_key=? AND absence_date=?",
                (summary, key, day),
            )

    return {
        "ok": True,
        "dates": cleaned,
        "moved": moved,
        "unscheduled": unscheduled,
        "notes": notes,
        "days": days,
    }


def list_absences(database_path: Path | str, *, student_name: str, school_name: str,
                  limit: int = 40) -> list[dict[str, Any]]:
    """该学生的报备记录，新的在前。教师端和学生端共用同一份。"""
    key = identity_key(student_name, school_name)
    init_absence_tables(database_path)
    with _connect(database_path) as conn:
        rows = conn.execute("""
            SELECT * FROM student_absences WHERE student_key=?
            ORDER BY absence_date DESC LIMIT ?
        """, (key, max(1, min(200, int(limit))))).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        try:
            summary = json.loads(row["reschedule_json"] or "{}")
        except ValueError:
            summary = {}
        result.append({
            "absence_id": row["absence_id"],
            "date": row["absence_date"],
            "reason": row["reason"],
            "source": row["source"],
            "created_at": row["created_at"],
            "moved": int(summary.get("moved") or 0),
            "unscheduled": int(summary.get("unscheduled") or 0),
        })
    return result


def fill_sunday(database_path: Path | str, *, student_name: str, school_name: str,
                sunday_date: str, item_ids: list[str] | None = None,
                schedule: dict[str, Any] | None = None) -> dict[str, Any]:
    """用周日补欠下的内容。

    周日默认不排（排期引擎的 skip_weekdays 含 7），所以这里是**显式例外**：
    只有学生主动挑某一天补，才会把项挪到周日。
    只挪「还没做」的项；已完成的不动，避免把成绩改回未完成。
    """
    from datetime import date as _date

    from . import schedule_planner

    day = str(sunday_date or "").strip()
    try:
        target = _date.fromisoformat(day)
    except ValueError as exc:
        raise PlanError("BAD_DATE", "补课日期格式应为 YYYY-MM-DD。") from exc
    if target.isoweekday() != 7:
        raise PlanError("NOT_SUNDAY", "只有周日可以用来补课。")

    key = identity_key(student_name, school_name)
    wanted = [str(item).strip() for item in (item_ids or []) if str(item).strip()]
    with _connect(database_path) as conn:
        params: list[Any] = [key, day]
        clause = ""
        if wanted:
            clause = f" AND item_id IN ({','.join('?' for _ in wanted)})"
            params.extend(wanted)
        rows = conn.execute(f"""
            SELECT i.*, b.week, b.options_json FROM study_plan_items i
            JOIN study_plan_batches b ON b.batch_id = i.batch_id
            WHERE i.student_key=? AND i.plan_date < ? AND i.status IN ('planned','missed')
              AND b.status='published'{clause}
            ORDER BY i.plan_date, i.start
        """, params).fetchall()
    if not rows:
        return {"ok": True, "moved": 0, "unscheduled": [], "reason": "没有需要补的内容"}

    if schedule is None:
        from . import schedule_store as _schedule_store

        stored = _schedule_store.get_schedule(database_path, student_name=student_name,
                                              school_name=school_name)
        schedule = (stored or {}).get("payload") or {}

    options = json.loads(rows[0]["options_json"] or "{}") or {}
    tasks = [
        {"task_id": row["item_id"], "title": row["title"],
         "minutes": max(1, int(row["minutes"])), "deadline": "", "priority": 50}
        for row in rows
    ]
    # 周日补课是学生主动要的显式例外，必须同时覆盖两道「别占周末」的闸门：
    # skip_weekdays（默认周日不排）和 weekend_ok（学生课表里的周末开关）。
    # 少了任何一道，学生填了「周末不排」就永远补不了课——这条是实测出来的。
    plan = schedule_planner.build_plan(
        schedule=schedule, tasks=tasks, week=int(rows[0]["week"]),
        options={
            "start_date": day, "days": 1,
            "daily_max_minutes": int(options.get("daily_max_minutes") or 180),
            "max_chunk": int(options.get("max_chunk") or 60),
            "split": False,
            "skip_weekdays": [],
            "weekend_ok": True,
        },
    )
    if not plan["items"]:
        reason = (plan["unscheduled"][0]["reason"] if plan["unscheduled"]
                  else "周日当天没有可用空闲")
        return {"ok": True, "moved": 0, "unscheduled": plan["unscheduled"], "reason": reason}

    by_id = {row["item_id"]: row for row in rows}
    now = _now()
    with _connect(database_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        for item in plan["items"]:
            source = by_id.get(str(item["task_id"]))
            if source is None:
                continue
            conn.execute("""
                UPDATE study_plan_items
                SET plan_date=?, start=?, end=?, minutes=?, status='planned', updated_at=?
                WHERE item_id=?
            """, (day, item["start"], item["end"], int(item["minutes"]), now, source["item_id"]))
        batch_ids = {row["batch_id"] for row in rows}
        for batch_id in batch_ids:
            conn.execute("""
                UPDATE study_plan_batches SET item_count=(
                    SELECT count(*) FROM study_plan_items WHERE batch_id=?
                ) WHERE batch_id=?
            """, (batch_id, batch_id))

    return {
        "ok": True,
        "moved": len(plan["items"]),
        "unscheduled": plan["unscheduled"],
        "reason": "",
        "date": day,
    }


def recent_absences(database_path: Path | str, *, limit: int = 200,
                    days_ahead: int = 0) -> list[dict[str, Any]]:
    """全班的报备记录，教师端用来知道「谁这几天不在」。

    一次查全量而不是按学生循环：一个班几十人，逐个查会把课表页拖慢十倍。
    """
    from datetime import date as _date

    init_absence_tables(database_path)
    cutoff = _date.today().isoformat()
    with _connect(database_path) as conn:
        rows = conn.execute("""
            SELECT * FROM student_absences
            WHERE absence_date >= ?
            ORDER BY absence_date, school_name, student_name LIMIT ?
        """, (cutoff, max(1, min(1000, int(limit))))).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        try:
            summary = json.loads(row["reschedule_json"] or "{}")
        except ValueError:
            summary = {}
        result.append({
            "student_name": row["student_name"],
            "school_name": row["school_name"],
            "date": row["absence_date"],
            "reason": row["reason"],
            "source": row["source"],
            "moved": int(summary.get("moved") or 0),
        })
    return result
