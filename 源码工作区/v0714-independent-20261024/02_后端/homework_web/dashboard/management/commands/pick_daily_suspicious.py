"""S4/A7：每天挑可疑 10 条抽查（只打印清单，不写库、不发消息）。

跑法：python manage.py pick_daily_suspicious --day 2026-12-10 [--timer-db PATH]
读评审库当日行 + review_history（交后又改 / 分数被修改）+ 计时库当日
心跳增量（0 观看出分信号；--timer-db 不给时该信号跳过并在输出里注明）。
"""
import json
import sqlite3
from datetime import datetime

from django.conf import settings
from django.core.management.base import BaseCommand

from dashboard.suspicious_pick import pick_daily_suspicious


def _rows_for_day(database_path, day):
    conn = sqlite3.connect("file:%s?mode=ro" % database_path, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT id, school_name, assignment_key, learning_day_key,
                   student_id, student_name, checked_at, score, max_score,
                   upload_id, extra_json
            FROM review_results
            WHERE substr(checked_at, 1, 10) = ?
            ORDER BY checked_at
            """,
            (day,),
        ).fetchall()
        try:
            history = conn.execute(
                """
                SELECT review_result_id, score
                FROM review_history
                WHERE substr(archived_at, 1, 10) = ?
                ORDER BY archived_at
                """,
                (day,),
            ).fetchall()
        except sqlite3.OperationalError:
            # 老库还没有 review_history 表：无归档历史，不报错。
            history = []
    finally:
        conn.close()
    hist_by_id = {}
    for row in history:
        hist_by_id.setdefault(row["review_result_id"], []).append(row["score"])
    out = []
    for row in rows:
        data = dict(row)
        try:
            extra = json.loads(str(data.get("extra_json") or "{}"))
        except ValueError:
            extra = {}
        prev = hist_by_id.get(row["id"], [])
        out.append({
            "id": row["id"],
            "student": row["student_name"],
            "student_id": row["student_id"],
            "school": row["school_name"],
            "assignment": row["assignment_key"],
            "day": row["learning_day_key"],
            "checked_at": row["checked_at"],
            "score": row["score"],
            "max_score": row["max_score"],
            # review_results 没有 version/content_sha256 列（那是
            # review_history 的列）；版本号在 extra_json.submission_version。
            "version": extra.get("submission_version"),
            "answer_seconds": extra.get("answer_seconds"),
            "history_count": len(prev),
            "prev_score": prev[-1] if prev else None,
        })
    return out


def _hb_delta_by_student(timer_db, day):
    """当日每人 accepted 心跳增量秒数（只读）。计时库路径不给时返回 None。"""
    if not timer_db:
        return None
    conn = sqlite3.connect("file:%s?mode=ro" % timer_db, uri=True)
    try:
        rows = conn.execute(
            """
            SELECT s.student_id AS student_id, COALESCE(SUM(h.effective_delta), 0) AS total
            FROM learning_heartbeats h
            JOIN learning_sessions s ON s.session_id = h.session_id
            WHERE h.accepted = 1
              AND date(h.server_epoch, 'unixepoch', '+8 hours') = ?
            GROUP BY s.student_id
            """,
            (day,),
        ).fetchall()
    finally:
        conn.close()
    return {row[0]: float(row[1]) for row in rows}


def _attach_hb_delta(records, hb):
    """把当日心跳增量挂到评审行上。计时库按 student_id 分组，
    评审行的 student 是姓名——先按 student_id 查、姓名兜底，
    查不到才是严格 0 秒。"""
    for record in records:
        if record.get("student_id") in hb:
            record["hb_delta_sec"] = hb[record["student_id"]]
        else:
            record["hb_delta_sec"] = hb.get(record.get("student"), 0.0)
    return records


class Command(BaseCommand):
    help = "挑当日可疑评审行（S4/A7：每天系统挑可疑 10 条抽查）。"

    def add_arguments(self, parser):
        parser.add_argument("--day", required=True, help="YYYY-MM-DD（CST 日）")
        parser.add_argument("--timer-db", default="", help="计时库路径（learning_sessions.db）；不给则 0 观看信号不可用")

    def handle(self, *args, **options):
        day = options["day"]
        datetime.strptime(day, "%Y-%m-%d")
        records = _rows_for_day(settings.REVIEW_DATABASE_PATH, day)
        hb = _hb_delta_by_student(options["timer_db"], day)
        if hb is None:
            self.stdout.write("注意：未给计时库，0 观看出分信号不可用。")
        else:
            _attach_hb_delta(records, hb)
        picked = pick_daily_suspicious(records, day)
        self.stdout.write("当日评审 %d 条，挑出 %d 条：" % (len(records), len(picked)))
        for row in picked:
            self.stdout.write(
                "- %s %s %s %s/%s 分 %d（%s）" % (
                    row["checked_at"], row["student"], row["assignment"],
                    row["score"], row["max_score"], row["suspicious_points"],
                    "；".join(row["suspicious_reasons"]) or "无具体信号",
                )
            )
