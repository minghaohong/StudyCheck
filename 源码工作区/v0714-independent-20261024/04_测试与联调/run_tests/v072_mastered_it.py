# -*- coding: utf-8 -*-
"""v0.7.2 错题「已掌握」真实 HTTP 联调（receiver 与桌面服务都起真进程）。

历史问题：v0.7.1 勾选「已掌握」只写浏览器 localStorage，换机、清缓存、重装
后标记全丢，学习档案也带不走。

链路：浏览器 → 桌面本地服务 `POST /api/v06/review/mastered`
      → `cloud_flow.post_mastered` → receiver `POST /api/v1/wrong-book/mastered`
      → `dashboard_masteredissue` → 再 `GET /api/v06/review/wrong-book` 读回来

验证六件事：

1. 本地会话鉴权：没有/错误 `X-StudyCheck-Session` → 401；receiver 无令牌 → 401；
2. 标记成功落库，`GET wrong-book` 能读到 `mastered: true`（只有那一条）；
3. 重复标记幂等（唯一约束 upsert，不产生第二行）；
4. 取消勾选是真删除，读回来又变 false；
5. 跨学生隔离：李四标记同一道错题，张三看不到；
6. receiver 挂掉时本地降级成 `ok: false`（HTTP 200，不是 500），前端可退回本地标记。

用法：
    python run_tests/v072_mastered_it.py
"""

from __future__ import annotations

import json
import sqlite3
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
from project_layout import BACKEND_ROOT, CLIENT_ROOT
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(BACKEND_ROOT / "receiver"))
sys.path.insert(0, str(CLIENT_ROOT))
sys.path.insert(0, str(ROOT / "tests"))

TOKEN = "v072-mastered-it-token"
LOCAL_TOKEN = "v072-mastered-local-token"
SCHOOL = "示例学校"
STUDENT = "张三"
STUDENT_ID = "张三@示例学校"
OTHER_STUDENT = "李四"
OTHER_ID = "李四@示例学校"
ASSIGNMENT = "A-1"
ISSUE = "标点符号错误"

from receiver_server import ReceiverConfig, ReceiverHTTPServer, ReceiverHandler  # noqa: E402

import test_v071_review_hub as seed  # noqa: E402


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
         token: str = "", session: str = "") -> tuple[int, dict]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    request = urllib.request.Request(base + path, data=data, method=method)
    request.add_header("Content-Type", "application/json; charset=utf-8")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    if session:
        request.add_header("X-StudyCheck-Session", session)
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


# ---------------------------------------------------------------------------
# 造库
# ---------------------------------------------------------------------------


def make_mastered_table(path: Path) -> None:
    """与 dashboard/migrations/0012_masteredissue.py 一致的表结构。"""
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS dashboard_masteredissue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_ref TEXT NOT NULL DEFAULT '',
            school_name TEXT NOT NULL DEFAULT '',
            student_name TEXT NOT NULL DEFAULT '',
            assignment_key TEXT NOT NULL,
            issue_key TEXT NOT NULL,
            issue_message TEXT NOT NULL DEFAULT '',
            mastered_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS unique_mastered_issue
            ON dashboard_masteredissue (student_ref, assignment_key, issue_key);
        """
    )
    conn.commit()
    conn.close()


def mastered_rows(path: Path) -> list[dict]:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT * FROM dashboard_masteredissue ORDER BY id").fetchall()
    conn.close()
    return [dict(row) for row in rows]


def seed_review_db(path: Path) -> None:
    seed._make_review_db(path)
    seed._insert(
        path, learning_day_key="day-1", learning_day_label="第 1 天",
        checked_at="2026-10-01T09:00:00+08:00", updated_at="2026-10-01T09:00:00+08:00",
        score=72, status="passed",
        issues=[{"level": "error", "message": "标点符号错误", "location": "第1题"},
                {"level": "info", "message": "格式", "location": "开头"}],
    )


def main() -> int:
    import tempfile

    workdir = Path(tempfile.mkdtemp(prefix="sc-v072-mastered-"))
    review_db = workdir / "review_results.db"
    django_db = workdir / "accounts.sqlite3"
    learning_db = workdir / "learning_sessions.db"
    seed_review_db(review_db)
    seed._make_django_db(django_db)
    make_mastered_table(django_db)
    seed._make_learning_db(learning_db)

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
    cloud_base = f"http://127.0.0.1:{int(cloud.server_address[1])}"
    threading.Thread(target=cloud.serve_forever, daemon=True).start()

    # ---- 桌面本地服务（经 cloud_flow 代理到上面的 receiver） ----
    from storage import path_context
    from workflows import runtime_context

    data_dir = workdir / "data"
    user_dir = workdir / "user_data"
    for path in (data_dir, user_dir):
        path.mkdir(parents=True, exist_ok=True)
    path_context.DATA_DIR = data_dir
    path_context.USER_DATA_DIR = user_dir
    runtime_context.DB_PATH = data_dir / "homework.db"

    from storage.config_store import AppConfig

    def _fake_load_config():
        return AppConfig(
            school_name=SCHOOL, assignment_name="作业一", codex_model="",
            backend_base_url=cloud_base, backend_api_token=TOKEN,
            update_manifest_url="", allow_submit_when_codex_unavailable=False,
        )

    runtime_context.load_config = _fake_load_config  # type: ignore[assignment]

    import web_desktop_app

    local = ThreadingHTTPServer(("127.0.0.1", 0), web_desktop_app.StudyCheckHandler)
    local.session_token = LOCAL_TOKEN  # type: ignore[attr-defined]
    local_base = f"http://127.0.0.1:{int(local.server_address[1])}"
    threading.Thread(target=local.serve_forever, daemon=True).start()

    identity_query = (
        "?student_id=" + urllib.parse.quote(STUDENT_ID)
        + "&school_name=" + urllib.parse.quote(SCHOOL)
        + "&student_name=" + urllib.parse.quote(STUDENT)
    )

    def mark_body(**overrides) -> dict:
        body = {
            "student_id": STUDENT_ID,
            "school_name": SCHOOL,
            "student_name": STUDENT,
            "assignment_key": ASSIGNMENT,
            "issue_key": ISSUE,
            "issue_message": ISSUE,
            "mastered": True,
        }
        body.update(overrides)
        return body

    def wrong_item() -> dict:
        status, payload = call(local_base, "/api/v06/review/wrong-book" + identity_query,
                               session=LOCAL_TOKEN)
        items = (payload.get("data") or {}).get("items") or []
        for item in items:
            if item.get("topic") == ISSUE:
                return item
        return {}

    checker = Checker()
    try:
        checker.group("A. 鉴权")
        status, _ = call(local_base, "/api/v06/review/mastered", method="POST", body=mark_body())
        checker.check("本地无会话令牌 401", status == 401, str(status))
        status, _ = call(local_base, "/api/v06/review/mastered", method="POST",
                         body=mark_body(), session="wrong")
        checker.check("本地错会话令牌 401", status == 401, str(status))
        status, _ = call(cloud_base, "/api/v1/wrong-book/mastered", method="POST",
                         body=mark_body())
        checker.check("receiver 无令牌 401", status == 401, str(status))
        checker.check("鉴权失败不落库", mastered_rows(django_db) == [], str(mastered_rows(django_db)))

        checker.group("B. 标记成功并读回")
        checker.check("初始未标记", wrong_item().get("mastered") is False, str(wrong_item())[:200])
        status, payload = call(local_base, "/api/v06/review/mastered", method="POST",
                               body=mark_body(), session=LOCAL_TOKEN)
        checker.check("标记 200", status == 200, str(status)[:300])
        checker.check("ok = True", payload.get("ok") is True, str(payload)[:300])
        data = payload.get("data") or {}
        checker.check("返回 mastered = True", data.get("mastered") is True, str(data)[:200])
        checker.check("issue_key 归一 = 标点符号错误", data.get("issue_key") == ISSUE, str(data)[:200])
        rows = mastered_rows(django_db)
        checker.check("落库 1 行", len(rows) == 1, str(rows))
        checker.check("student_ref 正确", rows and rows[0]["student_ref"] == STUDENT_ID, str(rows))
        checker.check("assignment_key 正确", rows and rows[0]["assignment_key"] == ASSIGNMENT, str(rows))
        checker.check("issue_key 正确", rows and rows[0]["issue_key"] == ISSUE, str(rows))

        item = wrong_item()
        checker.check("错题本读回 mastered = True", item.get("mastered") is True, str(item)[:200])
        checker.check("topic_key 与服务端一致", item.get("topic_key") == ISSUE, str(item)[:200])
        status, payload = call(local_base, "/api/v06/review/wrong-book" + identity_query,
                               session=LOCAL_TOKEN)
        body_data = payload.get("data") or {}
        checker.check("mastered_available = True", body_data.get("mastered_available") is True,
                      str(body_data.get("mastered_available")))
        checker.check("counts.mastered = 1", (body_data.get("counts") or {}).get("mastered") == 1,
                      str(body_data.get("counts")))
        others = [entry for entry in body_data.get("items") or [] if entry.get("topic") != ISSUE]
        checker.check("其它错题仍是未掌握", all(entry.get("mastered") is False for entry in others),
                      str(others)[:200])

        checker.group("C. 重复标记幂等")
        before = mastered_rows(django_db)
        status, payload = call(local_base, "/api/v06/review/mastered", method="POST",
                               body=mark_body(), session=LOCAL_TOKEN)
        checker.check("重复标记 200", status == 200 and payload.get("ok") is True, str(payload)[:200])
        after = mastered_rows(django_db)
        checker.check("仍只有 1 行", len(after) == 1, str(after))
        checker.check("行 id 未变（同一条被更新）",
                      bool(before) and bool(after) and before[0]["id"] == after[0]["id"], str(after))
        checker.check("mastered_at 被刷新",
                      bool(after) and after[0]["mastered_at"] >= before[0]["mastered_at"], str(after))

        checker.group("D. 取消标记是真删除")
        status, payload = call(local_base, "/api/v06/review/mastered", method="POST",
                               body=mark_body(mastered=False), session=LOCAL_TOKEN)
        checker.check("取消 200", status == 200 and payload.get("ok") is True, str(payload)[:200])
        checker.check("返回 mastered = False", (payload.get("data") or {}).get("mastered") is False,
                      str(payload)[:200])
        checker.check("数据库已删除", mastered_rows(django_db) == [], str(mastered_rows(django_db)))
        checker.check("错题本读回 mastered = False", wrong_item().get("mastered") is False,
                      str(wrong_item())[:200])

        checker.group("E. 跨学生隔离")
        status, payload = call(local_base, "/api/v06/review/mastered", method="POST",
                               body=mark_body(student_id=OTHER_ID, student_name=OTHER_STUDENT),
                               session=LOCAL_TOKEN)
        checker.check("李四标记 200", status == 200 and payload.get("ok") is True, str(payload)[:200])
        rows = mastered_rows(django_db)
        checker.check("落库归属李四",
                      len(rows) == 1 and rows[0]["student_ref"] == OTHER_ID, str(rows))
        checker.check("张三读不到李四的标记", wrong_item().get("mastered") is False,
                      str(wrong_item())[:200])
        status, payload = call(local_base, "/api/v06/review/wrong-book"
                               + "?student_id=" + urllib.parse.quote(OTHER_ID)
                               + "&school_name=" + urllib.parse.quote(SCHOOL)
                               + "&student_name=" + urllib.parse.quote(OTHER_STUDENT),
                               session=LOCAL_TOKEN)
        checker.check("李四自己没有错题可看",
                      len((payload.get("data") or {}).get("items") or []) == 0, str(payload)[:200])

        checker.group("F. 缺身份 / 缺作业编号")
        status, payload = call(local_base, "/api/v06/review/mastered", method="POST",
                               body={"assignment_key": ASSIGNMENT, "issue_key": ISSUE},
                               session=LOCAL_TOKEN)
        checker.check("缺身份不 500", status == 200, str(status))
        checker.check("缺身份返回 IDENTITY_NOT_FOUND",
                      (payload.get("error") or {}).get("code") == "IDENTITY_NOT_FOUND",
                      str(payload)[:200])
        status, payload = call(local_base, "/api/v06/review/mastered", method="POST",
                               body=mark_body(assignment_key=""), session=LOCAL_TOKEN)
        checker.check("缺作业编号返回 INVALID_PAYLOAD",
                      (payload.get("error") or {}).get("code") == "INVALID_PAYLOAD",
                      str(payload)[:200])

        checker.group("G. 本机台账与换机恢复")
        status, payload = call(local_base, "/api/v06/review/mastered", method="POST",
                               body=mark_body(student_id=STUDENT_ID, student_name=STUDENT),
                               session=LOCAL_TOKEN)
        checker.check("重新标记张三 200", status == 200 and payload.get("ok") is True,
                      str(payload)[:200])
        status, payload = call(local_base, "/api/v06/profile/device-state", session=LOCAL_TOKEN)
        device = payload.get("device_state") or {}
        checker.check("本机台账记下这条标记",
                      {"assignment_key": ASSIGNMENT, "issue_key": ISSUE} in (device.get("mastered_issues") or []),
                      str(device.get("mastered_issues"))[:200])

        status, payload = call(local_base, "/api/v06/profile/export" + identity_query,
                               session=LOCAL_TOKEN)
        bundle = payload.get("data") or {}
        checker.check("档案带得走标记",
                      (bundle.get("counts") or {}).get("mastered_issues") == 1,
                      str(bundle.get("counts"))[:200])

        status, payload = call(local_base, "/api/v06/profile/restore", method="POST",
                               body={"bundle": bundle}, session=LOCAL_TOKEN)
        restore = payload.get("data") or {}
        checker.check("同一台机器不重复恢复标记",
                      (restore.get("counts") or {}).get("mastered_issues") == 0,
                      str(restore.get("counts"))[:200])

        # 模拟换机：本机台账清空（新机器没有本地标记），档案里仍有 → 应该进恢复清单
        (user_dir / "mastered_issues.json").unlink(missing_ok=True)
        status, payload = call(local_base, "/api/v06/profile/restore", method="POST",
                               body={"bundle": bundle}, session=LOCAL_TOKEN)
        restore = payload.get("data") or {}
        plan = (restore.get("plan") or {}).get("mastered_issues") or []
        checker.check("换机后标记进恢复清单",
                      (restore.get("counts") or {}).get("mastered_issues") == 1, str(restore)[:200])
        checker.check("恢复条目键正确",
                      bool(plan) and plan[0]["assignment_key"] == ASSIGNMENT
                      and plan[0]["issue_key"] == ISSUE, str(plan)[:200])

        checker.group("H. receiver 不可达时降级")
        cloud.shutdown()
        status, payload = call(local_base, "/api/v06/review/mastered", method="POST",
                               body=mark_body(), session=LOCAL_TOKEN)
        checker.check("降级不走 500", status == 200, str(status))
        checker.check("ok = False", payload.get("ok") is False, str(payload)[:200])
        checker.check("错误码 SERVER_TEMPORARILY_UNAVAILABLE",
                      (payload.get("error") or {}).get("code") == "SERVER_TEMPORARILY_UNAVAILABLE",
                      str(payload)[:200])
        checker.check("降级不写本机台账",
                      (user_dir / "mastered_issues.json").exists() is False,
                      str(user_dir / "mastered_issues.json"))
        status, payload = call(local_base, "/api/v06/review/wrong-book" + identity_query,
                               session=LOCAL_TOKEN)
        checker.check("错题本也降级为 ok: false", status == 200 and payload.get("ok") is False,
                      str(payload)[:200])
    finally:
        local.shutdown()

    print(f"\n{'=' * 60}")
    print(f"通过 {checker.passed} 项，失败 {len(checker.failed)} 项")
    if checker.failed:
        for name in checker.failed:
            print(f"  - {name}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
