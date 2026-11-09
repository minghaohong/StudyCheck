# -*- coding: utf-8 -*-
"""v0.6.0 真实 HTTP 联调（端到端，不 mock）。

启动一个真实的 receiver_server 进程（临时库 + 临时端口），然后用
urllib 打真实 HTTP，验证六项 P0 承诺在接口层的落地：

A. 统一契约 /api/v1/contract
B. 绝对答题窗口：重开不重置
C. 任务诊断：阻塞项结构化 + 可跳转
D. 提交追踪：四阶段状态
E. 退回补做清单
F. 评分完整回流：AI 分 / 教师分 / 权重 / 最终分 / 教师姓名 / 评语
G. 提交回执编号：服务器返回 receipt_no，且重复提交得到同一编号（幂等）

用法：
    python run_tests/v060_it.py
"""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
from project_layout import BACKEND_ROOT
RECEIVER = BACKEND_ROOT / "receiver" / "receiver_server.py"

SCHOOL = "联调示例学校"
STUDENT = "张三"
SID = f"{STUDENT}@{SCHOOL}"
ASSIGNMENT = "第 3 周作业"
ASSIGNMENT_ID = "A-IT-0001"
DAY = "day-01"
TOKEN = "it-token-v060"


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


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def build_databases(base: Path) -> Path:
    data = base / "data"
    data.mkdir(parents=True, exist_ok=True)
    review_db = data / "review_results.sqlite3"
    django_db = data / "accounts.sqlite3"
    learning_db = data / "learning_sessions.db"

    conn = sqlite3.connect(django_db)
    conn.executescript(
        """
        CREATE TABLE auth_user (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            first_name TEXT NOT NULL DEFAULT '',
            last_name TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE accounts_profile (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            role TEXT NOT NULL DEFAULT 'student',
            school_name TEXT NOT NULL DEFAULT '',
            student_name TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE dashboard_teacherfeedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            review_record_id INTEGER NOT NULL DEFAULT 0,
            submission_id TEXT NOT NULL DEFAULT '',
            student_id TEXT NOT NULL DEFAULT '',
            assignment_key TEXT NOT NULL DEFAULT '',
            school_name TEXT NOT NULL DEFAULT '',
            student_name TEXT NOT NULL DEFAULT '',
            assignment_name TEXT NOT NULL DEFAULT '',
            decision TEXT NOT NULL,
            comment TEXT NOT NULL DEFAULT '',
            teacher_score REAL,
            ai_weight_percent INTEGER NOT NULL DEFAULT 40,
            final_score REAL,
            reviewer_id INTEGER,
            created_at TEXT NOT NULL,
            redo_allowed INTEGER NOT NULL DEFAULT 0,
            redo_deadline_at TEXT,
            redo_max_attempts INTEGER NOT NULL DEFAULT 1,
            redo_note TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE dashboard_assignment (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            assignment_id TEXT NOT NULL,
            title TEXT NOT NULL,
            school_name TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'published',
            task_version INTEGER NOT NULL DEFAULT 1,
            opens_at TEXT,
            deadline_at TEXT,
            min_learning_seconds INTEGER NOT NULL DEFAULT 0,
            self_check_pass_score INTEGER NOT NULL DEFAULT 70,
            required_videos TEXT NOT NULL DEFAULT '[]',
            fields_schema TEXT NOT NULL DEFAULT '{}',
            rubric TEXT NOT NULL DEFAULT '{}'
        );
        INSERT INTO auth_user (id, username, first_name, last_name) VALUES (11, 'teacher_wang', '建国', '王');
        INSERT INTO accounts_profile (user_id, role, school_name, student_name)
            VALUES (11, 'teacher', '联调示例学校', '王建国');
        INSERT INTO dashboard_assignment
            (assignment_id, title, school_name, status, task_version, min_learning_seconds, self_check_pass_score)
            VALUES ('A-IT-0001', '第 3 周作业', '联调示例学校', 'published', 1, 0, 70);
        """
    )
    conn.commit()
    conn.close()

    # receiver 启动时会自己 init review_results / learning_sessions 主表，
    # 这里只补它不会建的业务表（诊断与追踪要读）。
    conn = sqlite3.connect(review_db)
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS dashboard_assignment (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            assignment_id TEXT NOT NULL,
            title TEXT NOT NULL,
            school_name TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'published',
            task_version INTEGER NOT NULL DEFAULT 1,
            opens_at TEXT,
            deadline_at TEXT,
            min_learning_seconds INTEGER NOT NULL DEFAULT 0,
            self_check_pass_score INTEGER NOT NULL DEFAULT 70,
            required_videos TEXT NOT NULL DEFAULT '[]',
            fields_schema TEXT NOT NULL DEFAULT '{}',
            rubric TEXT NOT NULL DEFAULT '{}'
        );
        """
    )
    conn.commit()
    conn.close()

    conn = sqlite3.connect(learning_db)
    conn.close()
    return data


def write_config(base: Path, port: int, data: Path) -> Path:
    payload = {
        "host": "127.0.0.1",
        "port": port,
        "database_path": str(data / "review_results.sqlite3"),
        "api_token": TOKEN,
        "admin_token": TOKEN,
        "auto_close_after_final": False,
        "teacher_feedback_db_path": str(data / "accounts.sqlite3"),
    }
    path = base / "config.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def request(base_url: str, path: str, *, method: str = "GET", body: dict | None = None,
            token: str = TOKEN, params: dict | None = None) -> tuple[int, dict]:
    url = base_url + path
    if params:
        from urllib.parse import urlencode
        url += "?" + urlencode({k: v for k, v in params.items() if str(v or "").strip()})
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json; charset=utf-8")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            raw = response.read().decode("utf-8", errors="replace")
            return response.status, json.loads(raw or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw or "{}")
        except json.JSONDecodeError:
            return exc.code, {"raw": raw}


def wait_ready(base_url: str, timeout: float = 30.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            status, _ = request(base_url, "/api/v1/contract", token="")
            if status == 200:
                return True
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(0.3)
    return False


def review_payload(*, upload_id: str, score: float = 80.0) -> dict:
    return {
        "upload_id": upload_id,
        "source": "studycheck-desktop",
        "schema_version": "1.0",
        "batch": {
            "batch_id": upload_id,
            "class_name": "一班",
            "school_name": SCHOOL,
            "assignment_name": ASSIGNMENT,
            "assignment_id": ASSIGNMENT_ID,
            "learning_day_key": DAY,
            "learning_day_label": "第 1 天",
            "checked_at": "2026-10-22T01:00:00+08:00",
        },
        "results": [
            {
                "student_id": SID,
                "student_name": STUDENT,
                "score": score,
                "max_score": 100,
                "status": "passed",
                "summary": "结构完整，步骤清楚。",
                "issues": [],
                "suggestions": [],
                "content_sha256": f"sha-{upload_id}",
            }
        ],
    }


def main() -> int:
    base = ROOT / "run_tests" / "_it_v060"
    if base.exists():
        import shutil
        shutil.rmtree(base)
    base.mkdir(parents=True, exist_ok=True)

    data = build_databases(base)
    port = free_port()
    config_path = write_config(base, port, data)
    base_url = f"http://127.0.0.1:{port}"

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    process = subprocess.Popen(
        [sys.executable, str(RECEIVER), "--config", str(config_path)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, text=True,
        encoding="utf-8", errors="replace",
    )
    checker = Checker()
    try:
        if not wait_ready(base_url):
            output = ""
            if process.poll() is not None and process.stdout is not None:
                output = process.stdout.read()
            print("receiver 未能启动：\n" + output)
            return 1
        print(f"receiver 已启动：{base_url}")

        student_params = {
            "student_id": SID, "school_name": SCHOOL, "student_name": STUDENT,
            "assignment_key": ASSIGNMENT_ID, "learning_day": DAY,
        }

        # ---------------- A. 统一契约 ----------------
        checker.group("A. 统一契约 /api/v1/contract")
        status, payload = request(base_url, "/api/v1/contract", token="")
        checker.check("契约端点无需鉴权即可访问", status == 200, str(status))
        checker.check("api_version 为 v1", payload.get("data", {}).get("api_version") == "v1", str(payload)[:200])
        checker.check("错误码字典非空", len(payload.get("data", {}).get("error_codes", {})) >= 10)
        for key in ("ok", "data", "error", "request_id", "server_time", "api_version"):
            checker.check(f"信封字段 {key} 存在", key in payload)

        # ---------------- B. 绝对答题窗口 ----------------
        checker.group("B. 绝对答题窗口")
        status, first = request(base_url, "/api/v1/answer-window", method="POST", body={
            "student_id": SID, "assignment_key": ASSIGNMENT_ID, "school_name": SCHOOL,
            "learning_day_key": DAY,
        })
        checker.check("首次开窗 200", status == 200, str(status))
        window1 = first.get("data", {}).get("answer_window", {})
        checker.check("首次开窗新建（非复用）", window1.get("reused") is False, str(window1)[:200])
        checker.check("默认 20 分钟", int(window1.get("limit_minutes") or 0) == 20)

        time.sleep(1.2)
        status, second = request(base_url, "/api/v1/answer-window", method="POST", body={
            "student_id": SID, "assignment_key": ASSIGNMENT_ID, "school_name": SCHOOL,
            "learning_day_key": DAY,
        })
        window2 = second.get("data", {}).get("answer_window", {})
        checker.check("重开复用同一窗口", window2.get("reused") is True, str(window2)[:200])
        checker.check("重开不刷新开始时间", window2.get("started_at") == window1.get("started_at"))
        checker.check("重开不延长截止时间", window2.get("deadline_at") == window1.get("deadline_at"))
        checker.check("剩余时间在递减", float(window2.get("remaining_seconds") or 0) < float(window1.get("remaining_seconds") or 0))

        status, queried = request(base_url, "/api/v1/answer-window", params=student_params)
        checker.check("GET 可查询窗口", status == 200 and queried.get("data", {}).get("answer_window", {}).get("started_at") == window1.get("started_at"))

        # ---------------- G. 提交回执（先提交，后面诊断/追踪才有数据） ----------------
        checker.group("G. 提交回执编号与幂等")
        status, accepted = request(base_url, "/api/review-results", method="POST",
                                   body=review_payload(upload_id="it-upload-1", score=80))
        checker.check("提交被服务器接收", status == 200, str(status)[:300])
        receipt_no = str(accepted.get("receipt_no") or "")
        checker.check("顶层返回 receipt_no", receipt_no.startswith("SC-"), receipt_no)
        receipts = accepted.get("receipts") or []
        checker.check("receipts 非空", bool(receipts))
        submission_id = str((receipts[0] or {}).get("submission_id") or "") if receipts else ""
        checker.check("receipts[0] 带 submission_id", bool(submission_id))

        status, again = request(base_url, "/api/review-results", method="POST",
                               body=review_payload(upload_id="it-upload-1", score=80))
        checker.check("重复提交仍 200", status == 200, str(status)[:300])
        checker.check("重复提交回执编号一致", str(again.get("receipt_no") or "") == receipt_no,
                      f"{again.get('receipt_no')} != {receipt_no}")

        status, looked_up = request(base_url, "/api/submissions/" + urllib.parse.quote(submission_id, safe=""))
        checker.check("按提交编号可回查", status == 200, str(status)[:200])

        # ---------------- C. 任务诊断 ----------------
        checker.group("C. 任务诊断 /api/v1/diagnosis")
        status, diag = request(base_url, "/api/v1/diagnosis", params=student_params)
        checker.check("诊断返回 200", status == 200, str(status))
        diag_data = diag.get("data", {})
        checker.check("带作业信息", isinstance(diag_data.get("assignment"), dict))
        checker.check("带答题窗口", isinstance(diag_data.get("answer_window"), dict))
        blockers = diag_data.get("blockers") or []
        checker.check("阻塞项是列表", isinstance(blockers, list))
        checker.check("can_submit 与阻塞项一致",
                      bool(diag_data.get("can_submit")) == (len([b for b in blockers if b.get("level") == "block"]) == 0))
        for item in blockers:
            if item.get("level") == "block":
                checker.check(f"阻塞项 {item.get('code')} 带处理入口", bool((item.get("fix") or {}).get("action")))
                break

        # ---------------- D. 提交追踪 ----------------
        checker.group("D. 提交追踪 /api/v1/tracking")
        status, track = request(base_url, "/api/v1/tracking", params=student_params)
        checker.check("追踪返回 200", status == 200, str(status))
        steps = track.get("data", {}).get("steps") or []
        checker.check("四阶段齐全", len(steps) == 4, str(len(steps)))
        codes = [str(step.get("code") or "") for step in steps]
        checker.check("阶段顺序正确",
                      codes == ["server_received", "self_checked", "teacher_pending", "teacher_scored"],
                      str(codes))
        checker.check("每步状态合法",
                      all(str(step.get("state") or "") in {"done", "current", "pending"} for step in steps))
        checker.check("已提交时首阶段为 done", steps[0].get("state") == "done", str(steps[0]))

        # ---------------- F. 评分完整回流 ----------------
        checker.group("F. 评分完整回流 /api/v1/grade")
        status, grade = request(base_url, "/api/v1/grade", params=student_params)
        checker.check("评分接口 200", status == 200, str(status))
        grade_data = grade.get("data", {})
        checker.check("带 AI 分", grade_data.get("ai", {}).get("percent") is not None,
                      str(grade_data.get("ai"))[:200])
        checker.check("带权重说明", "ai_percent" in (grade_data.get("weights") or {}))
        checker.check("未评分时 decided 为 False",
                      grade_data.get("teacher", {}).get("decided") is False)

        # 写入一条教师评分，验证回流
        conn = sqlite3.connect(data / "accounts.sqlite3")
        conn.execute(
            """
            INSERT INTO dashboard_teacherfeedback
                (assignment_key, school_name, student_name, student_id, assignment_name,
                 decision, comment, teacher_score, ai_weight_percent, final_score, reviewer_id, created_at)
            VALUES (?, ?, ?, ?, ?, 'approved', '步骤完整，继续保持。', 92, 40, 87.2, 11, ?)
            """,
            (ASSIGNMENT_ID, SCHOOL, STUDENT, SID, ASSIGNMENT, "2026-10-22T03:00:00+08:00"),
        )
        conn.commit()
        conn.close()

        status, graded = request(base_url, "/api/v1/grade", params=student_params)
        graded_data = graded.get("data", {})
        checker.check("评分后 decided 为 True", graded_data.get("teacher", {}).get("decided") is True)
        checker.check("教师分回流", float(graded_data.get("teacher", {}).get("score") or 0) == 92.0)
        checker.check("最终分回流", float(graded_data.get("final_score") or 0) == 87.2)
        checker.check("教师姓名回流", graded_data.get("teacher", {}).get("name") == "王建国",
                      str(graded_data.get("teacher", {}).get("name")))
        checker.check("教师评语回流", "继续保持" in str(graded_data.get("teacher", {}).get("comment") or ""))
        checker.check("评分更新时间回流", bool(graded_data.get("teacher", {}).get("updated_at")))
        checker.check("提交编号回流", bool(graded_data.get("receipt_no")))

        # ---------------- E. 退回补做 ----------------
        checker.group("E. 退回补做 /api/v1/redo-tasks")
        status, redo_empty = request(base_url, "/api/v1/redo-tasks", params={
            "student_id": SID, "school_name": SCHOOL, "student_name": STUDENT,
        })
        checker.check("补做清单 200", status == 200, str(status))
        checker.check("通过状态下没有待补做", int(redo_empty.get("data", {}).get("todo_count") or 0) == 0,
                      str(redo_empty.get("data"))[:200])

        conn = sqlite3.connect(data / "accounts.sqlite3")
        # 退回时刻必须晚于本次运行已经产生的提交。原来写死
        # 2026-10-22T04:00:00+08:00，比本次提交还早，于是「退回后有新提交」
        # 会把旧提交算成补做，状态被判定为 resubmitted —— 那是夹具失真。
        from datetime import datetime, timedelta

        returned_at = (datetime.now().astimezone() + timedelta(seconds=2)).isoformat()
        conn.execute(
            """
            INSERT INTO dashboard_teacherfeedback
                (assignment_key, school_name, student_name, student_id, assignment_name,
                 decision, comment, teacher_score, ai_weight_percent, final_score, reviewer_id,
                 created_at, redo_allowed, redo_deadline_at, redo_max_attempts, redo_note)
            VALUES (?, ?, ?, ?, ?, 'returned', '第 2 题需要补充推导。', 70, 40, 74.0, 11,
                    ?, 1, '2026-10-30T23:59:00+08:00', 2, '补充第 2 题的完整推导过程')
            """,
            (ASSIGNMENT_ID, SCHOOL, STUDENT, SID, ASSIGNMENT, returned_at),
        )
        conn.commit()
        conn.close()

        status, redo = request(base_url, "/api/v1/redo-tasks", params={
            "student_id": SID, "school_name": SCHOOL, "student_name": STUDENT,
        })
        redo_data = redo.get("data", {})
        checker.check("退回后出现待补做", int(redo_data.get("todo_count") or 0) == 1, str(redo_data)[:300])
        items = redo_data.get("items") or []
        if items:
            checker.check("补做原因来自教师", "补充" in str(items[0].get("reason") or ""))
            checker.check("补做带截止时间", bool(items[0].get("redo_deadline_at")))
            checker.check("补做状态为 todo", items[0].get("status") == "todo")

    finally:
        process.terminate()
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()

    print("\n" + "=" * 56)
    total = checker.passed + len(checker.failed)
    print(f"联调结果：{checker.passed}/{total} 通过")
    if checker.failed:
        print("失败项：")
        for name in checker.failed:
            print("  - " + name)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
