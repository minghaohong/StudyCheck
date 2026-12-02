# -*- coding: utf-8 -*-
"""v0.7.2 补做次数消费链路真实 HTTP 联调。

历史问题：老师设了「允许补做 N 次」，但学生端只有「待补做 / 已重交」两态，
次数既没落库也没消费 —— 清缓存、换机、重复上传都能把次数刷回来。

本脚本起真实 receiver 进程内服务，走真实 `/api/review-results` 提交，
然后再查 `/api/v1/redo-tasks`，验证：

1. 退回后第一次提交 → 占用第 1 次，台账落库；
2. 退回前的老提交不算补做；
3. 同一份内容重复上传只占一次（幂等）；
4. 次数用尽后再提交 → 不再占用，且 `can_redo=false`；
5. 老师重新评分（approved）后 → 待补做列表清空，不会再被占用；
6. 换机/清缓存模拟：同一学生用不同 upload_id 反复请求，次数不会回滚。

用法：
    python run_tests/v072_redo_it.py
"""

from __future__ import annotations

import json
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
from project_layout import BACKEND_ROOT
sys.path.insert(0, str(BACKEND_ROOT / "receiver"))
sys.path.insert(0, str(ROOT / "tests"))

TOKEN = "v072-it-token"
SCHOOL = "示例学校"
STUDENT = "张三"
STUDENT_ID = "张三@示例学校"
ASSIGNMENT = "A-1"
ASSIGNMENT_ID = "A-1"
DAY = "day-1"

from receiver_server import (  # noqa: E402
    ReceiverConfig,
    ReceiverHTTPServer,
    ReceiverHandler,
    init_db,
)


class Checker:
    def __init__(self) -> None:
        self.passed = 0
        self.failed: list[str] = []

    def check(self, name: str, condition: bool, detail: str = "") -> None:
        if condition:
            self.passed += 1
            print(f"  [PASS] {name}")
        else:
            self.failed.append(name)
            print(f"  [FAIL] {name}  {detail}")

    def group(self, title: str) -> None:
        print(f"\n{title}")


def call(base: str, path: str, *, method: str = "GET", body: dict | None = None,
         token: str = "") -> tuple[int, dict]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    request = urllib.request.Request(base + path, data=data, method=method)
    request.add_header("Content-Type", "application/json; charset=utf-8")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read().decode("utf-8", errors="replace")
            return response.status, json.loads(raw or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw or "{}")
        except json.JSONDecodeError:
            return exc.code, {"raw": raw}


# ---------------------------------------------------------------------------
# 造库
# ---------------------------------------------------------------------------


def make_django_db(path: Path) -> None:
    """只建本用例需要的两张表（表结构与真实 migration 保持一致）。"""
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE dashboard_teacherfeedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            review_record_id INTEGER NOT NULL DEFAULT 0,
            submission_id TEXT NOT NULL DEFAULT '',
            student_id TEXT NOT NULL DEFAULT '',
            assignment_key TEXT NOT NULL DEFAULT '',
            school_name TEXT NOT NULL DEFAULT '',
            student_name TEXT NOT NULL DEFAULT '',
            assignment_name TEXT NOT NULL DEFAULT '',
            decision TEXT NOT NULL DEFAULT '',
            override_status TEXT NOT NULL DEFAULT '',
            override_reason TEXT NOT NULL DEFAULT '',
            comment TEXT NOT NULL DEFAULT '',
            teacher_score REAL,
            ai_weight_percent INTEGER NOT NULL DEFAULT 40,
            final_score REAL,
            redo_allowed INTEGER NOT NULL DEFAULT 0,
            redo_deadline_at TEXT,
            redo_max_attempts INTEGER NOT NULL DEFAULT 1,
            redo_note TEXT NOT NULL DEFAULT '',
            answer_window_extra_minutes INTEGER NOT NULL DEFAULT 0,
            reviewer_id INTEGER,
            created_at TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE dashboard_redoattempt (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            feedback_id INTEGER NOT NULL,
            student_id INTEGER,
            student_ref TEXT NOT NULL DEFAULT '',
            school_name TEXT NOT NULL DEFAULT '',
            student_name TEXT NOT NULL DEFAULT '',
            assignment_key TEXT NOT NULL DEFAULT '',
            learning_day_key TEXT NOT NULL DEFAULT '',
            attempt_no INTEGER NOT NULL,
            submission_id TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT ''
        );
        CREATE UNIQUE INDEX unique_redo_attempt_no ON dashboard_redoattempt (feedback_id, attempt_no);
        """
    )
    conn.commit()
    conn.close()


def add_feedback(
    path: Path,
    *,
    decision: str = "returned",
    max_attempts: int = 2,
    created_at: str | None = None,
    deadline: str | None = None,
) -> int:
    if created_at is None:
        created_at = datetime.now(timezone.utc).isoformat()
    conn = sqlite3.connect(path)
    cursor = conn.execute(
        """
        INSERT INTO dashboard_teacherfeedback (
            assignment_key, school_name, student_name, student_id, assignment_name,
            decision, comment, final_score, redo_allowed, redo_deadline_at,
            redo_max_attempts, redo_note, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            ASSIGNMENT, SCHOOL, STUDENT, STUDENT_ID, "作业一",
            decision, "步骤不完整", 55.0, 1, deadline,
            max_attempts, "请补完整步骤" if decision == "returned" else "",
            created_at,
        ),
    )
    conn.commit()
    feedback_id = int(cursor.lastrowid)
    conn.close()
    return feedback_id


def redo_rows(path: Path) -> list[dict]:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT * FROM dashboard_redoattempt ORDER BY attempt_no").fetchall()
    conn.close()
    return [dict(row) for row in rows]


def review_payload(*, upload_id: str, score: float = 80.0) -> dict:
    return {
        "upload_id": upload_id,
        "source": "studycheck-desktop",
        "schema_version": "1.0",
        "batch": {
            "batch_id": upload_id,
            "class_name": "一班",
            "school_name": SCHOOL,
            "assignment_name": "作业一",
            "assignment_id": ASSIGNMENT_ID,
            "learning_day_key": DAY,
            "learning_day_label": "第 1 天",
            "checked_at": "2026-10-22T01:00:00+08:00",
        },
        "results": [
            {
                "student_id": STUDENT_ID,
                "student_name": STUDENT,
                "score": score,
                "max_score": 100,
                "status": "passed",
                "summary": "结构完整。",
                "issues": [],
                "suggestions": [],
                "content_sha256": f"sha-{upload_id}",
            }
        ],
    }


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def main() -> int:
    import tempfile

    workdir = Path(tempfile.mkdtemp(prefix="sc-v072-it-"))
    review_db = workdir / "review_results.db"
    django_db = workdir / "accounts.sqlite3"
    learning_db = workdir / "learning_sessions.db"

    init_db(review_db)
    make_django_db(django_db)
    sqlite3.connect(learning_db).close()

    config = ReceiverConfig(
        host="127.0.0.1",
        port=0,
        database_path=review_db,
        api_token=TOKEN,
        admin_token=TOKEN,
        auto_close_after_final=False,
        auto_close_time="10:00",
        auto_close_check_interval_seconds=300,
        teacher_feedback_db_path=django_db,
    )
    cloud = ReceiverHTTPServer(("127.0.0.1", 0), ReceiverHandler)
    cloud.config = config  # type: ignore[attr-defined]
    base = f"http://127.0.0.1:{int(cloud.server_address[1])}"
    threading.Thread(target=cloud.serve_forever, daemon=True).start()

    identity = (
        "?student_id=" + urllib.parse.quote(STUDENT_ID)
        + "&school_name=" + urllib.parse.quote(SCHOOL)
        + "&student_name=" + urllib.parse.quote(STUDENT)
    )

    checker = Checker()
    try:
        checker.group("A. 退回前提交不占次数")
        status, _ = call(base, "/api/review-results", method="POST",
                         body=review_payload(upload_id="before-return"), token=TOKEN)
        checker.check("退回前提交 200", status == 200, str(status))
        checker.check("退回前提交不写台账", redo_rows(django_db) == [], str(redo_rows(django_db)))

        status, payload = call(base, "/api/v1/redo-tasks" + identity, token=TOKEN)
        checker.check("无退回记录时列表为空", (payload.get("data") or {}).get("count") == 0,
                      str(payload)[:200])

        # 台账里的 received_at 只到秒且是本地时间，这里等一下再写反馈，
        # 保证「退回时刻」严格晚于「退回前那一次提交」。
        time.sleep(1.3)
        feedback_id = add_feedback(django_db, max_attempts=2)
        time.sleep(1.3)

        checker.group("B. 退回后第一次补做占用 1 次")
        status, payload = call(base, "/api/v1/redo-tasks" + identity, token=TOKEN)
        item = ((payload.get("data") or {}).get("items") or [{}])[0]
        checker.check("待补做 1 项", (payload.get("data") or {}).get("count") == 1, str(payload)[:200])
        checker.check("初始已用 0 次", item.get("attempts_used") == 0, str(item)[:200])
        # 退回前那条提交发生在 created_at 之后？—— 它早于反馈，不能算
        checker.check("退回前提交不计入补做", item.get("resubmitted") is False, str(item)[:200])
        checker.check("状态为 todo", item.get("status") == "todo", str(item)[:200])

        status, accepted = call(base, "/api/review-results", method="POST",
                                body=review_payload(upload_id="redo-1"), token=TOKEN)
        checker.check("补做提交 200", status == 200, str(status)[:300])
        rows = redo_rows(django_db)
        checker.check("台账落库 1 条", len(rows) == 1, str(rows))
        checker.check("attempt_no = 1", rows and rows[0]["attempt_no"] == 1, str(rows))
        checker.check("feedback_id 正确", rows and rows[0]["feedback_id"] == feedback_id, str(rows))
        checker.check("学生标识落库", rows and rows[0]["student_ref"] == STUDENT_ID, str(rows))

        status, payload = call(base, "/api/v1/redo-tasks" + identity, token=TOKEN)
        item = ((payload.get("data") or {}).get("items") or [{}])[0]
        checker.check("已用 1 次", item.get("attempts_used") == 1, str(item)[:200])
        checker.check("剩余 1 次", item.get("attempts_left") == 1, str(item)[:200])
        checker.check("仍可补做", item.get("can_redo") is True, str(item)[:200])
        checker.check("状态为 resubmitted", item.get("status") == "resubmitted", str(item)[:200])

        checker.group("C. 重复上传幂等")
        status, _ = call(base, "/api/review-results", method="POST",
                         body=review_payload(upload_id="redo-1"), token=TOKEN)
        checker.check("重复同一 upload 200", status == 200, str(status))
        checker.check("台账仍 1 条", len(redo_rows(django_db)) == 1, str(redo_rows(django_db)))

        checker.group("D. 第二次补做与次数用尽")
        status, _ = call(base, "/api/review-results", method="POST",
                         body=review_payload(upload_id="redo-2"), token=TOKEN)
        checker.check("第二次补做 200", status == 200, str(status))
        rows = redo_rows(django_db)
        checker.check("台账 2 条", len(rows) == 2, str(rows))
        checker.check("attempt_no = 2", len(rows) == 2 and rows[1]["attempt_no"] == 2, str(rows))

        status, payload = call(base, "/api/v1/redo-tasks" + identity, token=TOKEN)
        item = ((payload.get("data") or {}).get("items") or [{}])[0]
        checker.check("已用 2 次", item.get("attempts_used") == 2, str(item)[:200])
        checker.check("剩余 0 次", item.get("attempts_left") == 0, str(item)[:200])
        checker.check("exhausted = True", item.get("exhausted") is True, str(item)[:200])
        checker.check("can_redo = False", item.get("can_redo") is False, str(item)[:200])

        status, _ = call(base, "/api/review-results", method="POST",
                         body=review_payload(upload_id="redo-3"), token=TOKEN)
        checker.check("超次提交仍 200（不丢作业）", status == 200, str(status))
        checker.check("超次不写台账", len(redo_rows(django_db)) == 2, str(redo_rows(django_db)))

        checker.group("E. 换机/清缓存不能把次数刷回来")
        for index in range(3):
            call(base, "/api/v1/redo-tasks" + identity, token=TOKEN)
        checker.check("反复查询不改台账", len(redo_rows(django_db)) == 2, str(redo_rows(django_db)))
        status, _ = call(base, "/api/review-results", method="POST",
                         body=review_payload(upload_id="redo-4", score=88.0), token=TOKEN)
        checker.check("换机重交仍 200", status == 200, str(status))
        checker.check("换机重交不增加次数", len(redo_rows(django_db)) == 2, str(redo_rows(django_db)))

        checker.group("F. 老师重新评分后关闭补做")
        add_feedback(django_db, decision="approved", max_attempts=2,
                     created_at="2099-01-01T00:00:00+00:00")
        status, payload = call(base, "/api/v1/redo-tasks" + identity, token=TOKEN)
        checker.check("待补做列表清空", (payload.get("data") or {}).get("count") == 0,
                      str(payload)[:200])
        before = len(redo_rows(django_db))
        call(base, "/api/review-results", method="POST",
             body=review_payload(upload_id="after-approve"), token=TOKEN)
        checker.check("通过后不再占用次数", len(redo_rows(django_db)) == before,
                      str(redo_rows(django_db)))

        checker.group("G. 鉴权")
        status, _ = call(base, "/api/v1/redo-tasks" + identity)
        checker.check("无令牌 401", status == 401, str(status))
        status, _ = call(base, "/api/v1/redo-tasks" + identity, token="wrong")
        checker.check("错令牌 401", status == 401, str(status))
    finally:
        cloud.shutdown()

    print(f"\n结果：{checker.passed} passed, {len(checker.failed)} failed")
    if checker.failed:
        for name in checker.failed:
            print(f"  - {name}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
