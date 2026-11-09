# -*- coding: utf-8 -*-
"""v0.7.0 换机恢复链路真实 HTTP 联调（receiver 起真进程，不 mock）。

目标：证明学生端「换机恢复」依赖的两条服务端链路真的通：
- GET  /api/v1/profile/export    拉取该学生的服务端学习档案
- POST /api/v1/profile/restore   按档案 + 新机器现状算出恢复清单

联调覆盖（避免只测 happy path）：
- 统一信封结构 {ok, data, error, request_id, server_time, api_version}
- 鉴权：无令牌 / 错令牌 401
- 导出：六项计数、排除他人记录、学习时长汇总
- 服务端只读：导出与恢复调用前后三个数据库文件 sha256 不变
- 恢复三态：可直接恢复 / 新机器已有同内容 / 内容冲突（含冲突原因文案）
- 答题窗口规划：新机器没有的窗口才进计划
- 非法 payload：缺 bundle / bundle 非对象 / device_state 非对象 → 400

用法：
    python run_tests/v070_receiver_it.py
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
from project_layout import BACKEND_ROOT
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(BACKEND_ROOT / "receiver"))
sys.path.insert(0, str(ROOT / "tests"))

TOKEN = "v070-it-token"
STUDENT_ID = "张三@示例学校"
SCHOOL = "示例学校"
STUDENT = "张三"

import receiver_server  # noqa: E402
from receiver_server import ReceiverConfig, ReceiverHTTPServer, ReceiverHandler  # noqa: E402

import test_v070_profile_restore as seed_mod  # noqa: E402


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
        with urllib.request.urlopen(request, timeout=20) as response:
            raw = response.read().decode("utf-8", errors="replace")
            return response.status, json.loads(raw or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw or "{}")
        except json.JSONDecodeError:
            return exc.code, {"raw": raw}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else ""


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="sc-v070-it-"))
    review_db = workdir / "review_results.db"
    django_db = workdir / "accounts.sqlite3"
    learning_db = workdir / "learning_sessions.db"
    seed_mod._make_db(review_db)
    seed_mod._make_db(django_db)
    seed_mod._make_learning_db(learning_db)
    seed_mod._seed(review_db)
    seed_mod._seed_feedback(django_db)
    # 补一条更早的学习会话，验证汇总是"全部会话"而不是只算活跃的
    conn = sqlite3.connect(learning_db)
    conn.execute(
        "INSERT INTO learning_sessions (student_id, assignment_key, status, required_seconds,"
        " accumulated_seconds, created_at, updated_at) VALUES (?, ?, 'closed', 600, 900,"
        " '2026-10-19T01:00:00+00:00', '2026-10-19T02:00:00+00:00')",
        (STUDENT_ID, "A-0"),
    )
    conn.commit()
    conn.close()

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
    server = ReceiverHTTPServer(("127.0.0.1", 0), ReceiverHandler)
    server.config = config  # type: ignore[attr-defined]
    port = int(server.server_address[1])
    base = f"http://127.0.0.1:{port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    checker = Checker()
    try:
        checker.group("A. 契约与鉴权")
        status, contract = call(base, "/api/v1/contract")
        checker.check("契约接口免鉴权 200", status == 200, str(status))
        checker.check("契约带 api_version", bool(contract.get("data", {}).get("api_version")),
                      str(contract)[:120])

        status, denied = call(base, "/api/v1/profile/export?student_id=" + urllib.request.quote(STUDENT_ID))
        checker.check("导出无令牌 401", status == 401, str(status))
        status, denied = call(base, "/api/v1/profile/export?student_id=" + urllib.request.quote(STUDENT_ID),
                              token="wrong-token")
        checker.check("导出错令牌 401", status == 401, str(status))
        status, denied = call(base, "/api/v1/profile/restore", method="POST",
                              body={"bundle": {"submissions": []}})
        checker.check("恢复无令牌 401", status == 401, str(status))

        checker.group("B. 档案导出")
        export_path = "/api/v1/profile/export?student_id=" + urllib.request.quote(STUDENT_ID) \
            + "&school_name=" + urllib.request.quote(SCHOOL) + "&student_name=" + urllib.request.quote(STUDENT)
        status, exported = call(base, export_path, token=TOKEN)
        checker.check("导出 200", status == 200, str(status))
        envelope_keys = {"ok", "data", "error", "request_id", "server_time", "api_version"}
        checker.check("统一信封字段齐全", envelope_keys <= set(exported), str(sorted(exported))[:160])
        checker.check("信封 ok=true", exported.get("ok") is True, str(exported)[:120])
        profile = (exported.get("data") or {}).get("profile") or {}
        counts = profile.get("counts") or {}
        checker.check("提交计数 = 2（不含他人）", counts.get("submissions") == 2, str(counts))
        checker.check("答题窗口计数 = 2", counts.get("answer_windows") == 2, str(counts))
        checker.check("成绩计数 = 1", counts.get("grades") == 1, str(counts))
        checker.check("补做计数 = 1", counts.get("redos") == 1, str(counts))
        checker.check("通知计数 = 1", counts.get("notifications") == 1, str(counts))
        names = [str(item.get("student_name") or "") for item in profile.get("submissions") or []]
        checker.check("档案里没有李四的记录", all(name != "李四" for name in names), str(names))
        summary = profile.get("learning_summary") or {}
        checker.check("学习会话汇总 = 3 段 / 6300 秒",
                      summary.get("session_count") == 3 and summary.get("accumulated_seconds") == 6300,
                      str(summary))

        checker.group("C. 服务端只读（导出不写库）")
        before = {p.name: digest(p) for p in (review_db, django_db, learning_db)}
        call(base, export_path, token=TOKEN)
        after = {p.name: digest(p) for p in (review_db, django_db, learning_db)}
        checker.check("三个数据库文件摘要不变", before == after,
                      str({k: (before[k] == after[k]) for k in before}))

        checker.group("D. 恢复：全新机器（全部可恢复）")
        status, restored = call(base, "/api/v1/profile/restore", method="POST",
                                body={"bundle": profile, "device_state": {}}, token=TOKEN)
        checker.check("恢复 200", status == 200, str(status))
        result = (restored.get("data") or {}).get("restore") or {}
        plan = result.get("plan") or {}
        checker.check("两份提交全部可恢复", result.get("counts", {}).get("restore") == 2,
                      str(result.get("counts")))
        checker.check("无冲突 → safe_to_restore", result.get("safe_to_restore") is True, str(result)[:160])
        checker.check("答题窗口规划 = 2", result.get("counts", {}).get("answer_windows") == 2,
                      str(result.get("counts")))
        checker.check("摘要文案含份数", "2 份提交" in str(result.get("summary") or ""),
                      str(result.get("summary"))[:120])

        checker.group("E. 恢复：新机器已有同内容 / 内容冲突")
        device_state = {
            "submissions": [
                # 与 day-1 同范围同指纹 → 已存在
                {"assignment_key": "A-1", "learning_day_key": "day-1", "id": 1},
                # 与 day-2 同范围但指纹不同 → 冲突
                {"assignment_key": "A-1", "learning_day_key": "day-2",
                 "submission_id": "local-day2", "content_sha256": "local-hash"},
            ],
            "answer_windows": [
                {"assignment_key": "A-1", "learning_day_key": "day-1"},
            ],
        }
        status, mixed = call(base, "/api/v1/profile/restore", method="POST",
                             body={"bundle": profile, "device_state": device_state}, token=TOKEN)
        checker.check("恢复 200", status == 200, str(status))
        result = (mixed.get("data") or {}).get("restore") or {}
        counts = result.get("counts") or {}
        checker.check("已有同内容 = 1", counts.get("already_present") == 1, str(counts))
        checker.check("内容冲突 = 1", counts.get("conflicts") == 1, str(counts))
        checker.check("可恢复 = 0", counts.get("restore") == 0, str(counts))
        checker.check("有冲突 → safe_to_restore=false", result.get("safe_to_restore") is False,
                      str(result)[:160])
        conflicts = (result.get("plan") or {}).get("conflicts") or []
        # 注意：review_results 表没有 content_sha256 列时服务端摘要本就是空串，
        # 这里只要求字段存在、设备侧摘要与冲突原因非空
        checker.check("冲突条目带双方提交编号与原因",
                      bool(conflicts) and bool(conflicts[0].get("device_submission_id"))
                      and "server_content_sha256" in conflicts[0] and bool(conflicts[0].get("reason")),
                      str(conflicts)[:200])
        checker.check("窗口计划排除新机器已有的 day-1", counts.get("answer_windows") == 1,
                      str(counts))

        checker.group("F. 服务端只读（恢复也不写库）")
        after = {p.name: digest(p) for p in (review_db, django_db, learning_db)}
        checker.check("三个数据库文件摘要仍不变", before == after,
                      str({k: (before[k] == after[k]) for k in before}))

        checker.group("G. 非法 payload")
        status, bad = call(base, "/api/v1/profile/restore", method="POST",
                           body={"device_state": {}}, token=TOKEN)
        checker.check("缺 bundle → 400", status == 400, str(status))
        checker.check("错误码 INVALID_PAYLOAD",
                      (bad.get("data") or {}).get("error", {}).get("code") == "INVALID_PAYLOAD"
                      or (bad.get("error") or {}).get("code") == "INVALID_PAYLOAD",
                      str(bad)[:160])
        status, _ = call(base, "/api/v1/profile/restore", method="POST",
                         body={"bundle": "not-an-object"}, token=TOKEN)
        checker.check("bundle 非对象 → 400", status == 400, str(status))
        status, _ = call(base, "/api/v1/profile/restore", method="POST",
                         body={"bundle": {"submissions": []}, "device_state": "nope"}, token=TOKEN)
        checker.check("device_state 非对象 → 400", status == 400, str(status))
        status, _ = call(base, "/api/v1/profile/restore", method="POST",
                         body={"bundle": {"submissions": []}, "device_state": {}}, token=TOKEN)
        checker.check("空档案也可恢复（空清单）", status == 200, str(status))

        checker.group("H. 未知路由")
        status, _ = call(base, "/api/v1/profile/unknown", token=TOKEN)
        checker.check("未知 v1 端点 404", status == 404, str(status))
    finally:
        server.shutdown()
        server.server_close()

    print("\n" + "=" * 56)
    total = checker.passed + len(checker.failed)
    print(f"receiver 换机恢复联调：{checker.passed}/{total} 通过")
    if checker.failed:
        print("失败项：")
        for name in checker.failed:
            print("  - " + name)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    raise SystemExit(main())
