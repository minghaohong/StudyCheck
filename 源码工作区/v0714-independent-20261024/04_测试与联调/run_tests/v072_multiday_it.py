# -*- coding: utf-8 -*-
"""v0.7.2 多天作业「按天提交」真实 HTTP 联调。

历史问题：多天任务（md 里写了「第一天 / 第二天」）在客户端被整体当成 day01，
学生必须把全部天数做完才能提交。服务端本身是按「作业 + 学习日」存结果的，
本脚本用真实 HTTP 证明：

1. 只交第 1 天就能成功，不需要第 2 天的内容；
2. 第 2 天单独提交同样成功，两天各存一条结果，互不覆盖；
3. 两天的 content_sha256 不同，服务端不会当成「同一份重复提交」；
4. 同一天重复上传（同 submission_id + 同 content_sha256）是幂等的，返回 200；
5. 同一天用同一 submission_id 但内容不同 → 409；
6. 第 1 天补交新版本时，父提交指向「同一天的上一次提交」，不会串到第 2 天。

用法：
    python run_tests/v072_multiday_it.py
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
from project_layout import BACKEND_ROOT
sys.path.insert(0, str(BACKEND_ROOT / "receiver"))
sys.path.insert(0, str(ROOT / "tests"))

TOKEN = "v072-multiday-it-token"
SCHOOL = "示例学校"
STUDENT = "张三"
STUDENT_ID = "张三@示例学校"
ASSIGNMENT = "多天作业-1"

from receiver_server import (  # noqa: E402
    ReceiverConfig,
    ReceiverHandler,
    ReceiverHTTPServer,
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


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def day_payload(*, day_key: str, day_label: str, day_index: int, total_days: int,
                submission_id: str, content_sha256: str, upload_suffix: str = "") -> dict:
    upload_id = f"upload-{day_key}-{submission_id}{upload_suffix}"
    return {
        "upload_id": upload_id,
        "source": "studycheck-desktop",
        "schema_version": "1.0",
        "batch": {
            "batch_id": f"batch-{upload_id}",
            "class_name": "一班",
            "school_name": SCHOOL,
            "assignment_name": ASSIGNMENT,
            "assignment_id": ASSIGNMENT,
            "learning_day_key": day_key,
            "learning_day_label": day_label,
            "learning_day_index": day_index,
            "learning_total_days": total_days,
            "is_final_learning_day": day_index == total_days,
            "checked_at": "2026-10-22T01:00:00+08:00",
        },
        "results": [
            {
                "student_id": STUDENT_ID,
                "student_name": STUDENT,
                "score": 88,
                "max_score": 100,
                "status": "passed",
                "summary": f"{day_label} 作业完整。",
                "issues": [],
                "suggestions": [],
                "extra": {
                    "submission_id": submission_id,
                    "content_sha256": content_sha256,
                },
            }
        ],
    }


def day_rows(db_path: Path) -> list[dict]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """
        SELECT learning_day_key, learning_day_label, learning_day_index,
               learning_total_days, is_final_learning_day, student_name, status
        FROM review_results
        WHERE school_name = ? AND assignment_key = ?
        ORDER BY learning_day_index
        """,
        (SCHOOL, ASSIGNMENT),
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def submissions(db_path: Path) -> dict[str, dict]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT submission_id, version, content_sha256, learning_day_key, parent_submission_id "
        "FROM submissions ORDER BY version"
    ).fetchall()
    conn.close()
    return {str(row["submission_id"]): dict(row) for row in rows}


def main() -> int:
    import tempfile

    workdir = Path(tempfile.mkdtemp(prefix="sc-v072-multiday-"))
    review_db = workdir / "review_results.db"
    django_db = workdir / "accounts.sqlite3"
    learning_db = workdir / "learning_sessions.db"
    init_db(review_db)
    sqlite3.connect(django_db).close()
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

    day01_hash = sha("day01 作业内容：电阻的作用")
    day02_hash = sha("day02 作业内容：整流电路")
    day01_hash_v2 = sha("day01 作业内容（补充）：电阻的作用 + 单位")

    checker = Checker()
    try:
        checker.group("A. 只做第 1 天就能提交")
        status, payload = call(
            base, "/api/review-results", method="POST", token=TOKEN,
            body=day_payload(day_key="day01", day_label="第 1 天", day_index=1, total_days=2,
                             submission_id="sub-day01-v1", content_sha256=day01_hash),
        )
        checker.check("第 1 天单独提交 200", status == 200, str(payload)[:300])
        rows = day_rows(review_db)
        checker.check("结果落库 1 条", len(rows) == 1, str(rows))
        checker.check("学习日为 day01", rows and rows[0]["learning_day_key"] == "day01", str(rows))
        checker.check("不是最后一天", rows and rows[0]["is_final_learning_day"] == 0, str(rows))
        checker.check("总天数 2", rows and rows[0]["learning_total_days"] == 2, str(rows))

        checker.group("B. 第 2 天单独提交，不覆盖第 1 天")
        status, payload = call(
            base, "/api/review-results", method="POST", token=TOKEN,
            body=day_payload(day_key="day02", day_label="第 2 天", day_index=2, total_days=2,
                             submission_id="sub-day02-v1", content_sha256=day02_hash),
        )
        checker.check("第 2 天单独提交 200", status == 200, str(payload)[:300])
        rows = day_rows(review_db)
        checker.check("两天各一条", len(rows) == 2, str(rows))
        checker.check("按天排序 day01/day02",
                      [row["learning_day_key"] for row in rows] == ["day01", "day02"], str(rows))
        checker.check("第 2 天标记最后一天", rows and rows[1]["is_final_learning_day"] == 1, str(rows))
        checker.check("两天都保留为已提交",
                      rows and rows[0]["status"] == "passed" and rows[1]["status"] == "passed", str(rows))

        checker.group("C. 两天的内容哈希不同，不会被当成重复提交")
        records = submissions(review_db)
        checker.check("两条提交记录", len(records) == 2, str(records))
        checker.check("哈希都已落库且互不相同",
                      {row["content_sha256"] for row in records.values()} == {day01_hash, day02_hash},
                      str(records))
        checker.check("第 2 天没有父提交（不串到第 1 天）",
                      records.get("sub-day02-v1", {}).get("parent_submission_id") in (None, ""),
                      str(records.get("sub-day02-v1")))

        checker.group("D. 同一天重复上传是幂等的")
        status, payload = call(
            base, "/api/review-results", method="POST", token=TOKEN,
            body=day_payload(day_key="day01", day_label="第 1 天", day_index=1, total_days=2,
                             submission_id="sub-day01-v1", content_sha256=day01_hash),
        )
        checker.check("重复上传 200", status == 200, str(payload)[:300])
        checker.check("结果仍是两条", len(day_rows(review_db)) == 2, str(day_rows(review_db)))
        checker.check("没有多出版本", len(submissions(review_db)) == 2, str(submissions(review_db)))

        checker.group("E. 同一 submission_id 内容不同 → 409")
        # 真实客户端的 upload_id 里带内容哈希，内容变了 upload_id 也会变；
        # 这里用新的 upload_id 把同 submission_id 的冲突路径真正走到。
        status, payload = call(
            base, "/api/review-results", method="POST", token=TOKEN,
            body=day_payload(day_key="day01", day_label="第 1 天", day_index=1, total_days=2,
                             submission_id="sub-day01-v1", content_sha256=sha("被篡改的内容"),
                             upload_suffix="-changed"),
        )
        checker.check("冲突返回 409", status == 409, f"{status} {str(payload)[:200]}")
        checker.check("冲突后数据不变", len(day_rows(review_db)) == 2, str(day_rows(review_db)))

        checker.group("F. 第 1 天补交新版本只影响自己")
        status, payload = call(
            base, "/api/review-results", method="POST", token=TOKEN,
            body=day_payload(day_key="day01", day_label="第 1 天", day_index=1, total_days=2,
                             submission_id="sub-day01-v2", content_sha256=day01_hash_v2),
        )
        checker.check("第 1 天重交 200", status == 200, str(payload)[:300])
        rows = day_rows(review_db)
        checker.check("结果仍是两条", len(rows) == 2, str(rows))
        records = submissions(review_db)
        checker.check("第 2 天的提交没被顶掉", "sub-day02-v1" in records, str(list(records)))
        checker.check("第 1 天新版本的父提交是同一天上一次",
                      records.get("sub-day01-v2", {}).get("parent_submission_id") == "sub-day01-v1",
                      str(records.get("sub-day01-v2")))
        checker.check("第 1 天保留自己的新哈希",
                      records.get("sub-day01-v2", {}).get("content_sha256") == day01_hash_v2,
                      str(records.get("sub-day01-v2")))
        checker.check("第 2 天哈希未变",
                      records.get("sub-day02-v1", {}).get("content_sha256") == day02_hash,
                      str(records.get("sub-day02-v1")))
    finally:
        cloud.shutdown()

    print("\n" + "=" * 60)
    print(f"多天分天提交联调：{checker.passed} 项通过，{len(checker.failed)} 项失败")
    if checker.failed:
        for name in checker.failed:
            print(f"  - {name}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
