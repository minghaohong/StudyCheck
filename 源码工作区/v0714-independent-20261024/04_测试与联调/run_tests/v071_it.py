# -*- coding: utf-8 -*-
"""v0.7.1 学生端复盘中心真实 HTTP 联调（receiver 与桌面服务都起真进程）。

链路：浏览器 → 桌面本地服务 `/api/v06/review/*` → `cloud_flow` → receiver `/api/v1/*`

验证四件事：
1. **鉴权与身份**：没有会话令牌 401；没有学生身份 400 / IDENTITY_NOT_FOUND；
2. **口径**：同一天多次提交只算最新、他人记录不进结果、跨天主题能合并；
3. **聚合正确**：错题条数与主题数、薄弱点趋势方向、日历分钟数与热力等级、
   成绩趋势的教师分合并与复合分权重；
4. **只读**：四个接口调完，三个数据库文件摘要不变。

用法：
    python run_tests/v071_it.py
"""

from __future__ import annotations

import hashlib
import json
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

TOKEN = "v071-it-token"
LOCAL_TOKEN = "v071-local-token"
SCHOOL = "示例学校"
STUDENT = "张三"
STUDENT_ID = "张三@示例学校"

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


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else ""


def seed_review_db(path: Path) -> None:
    """一个月内三次作业，其中第一次交了两遍（后一遍覆盖前一遍）。"""
    seed._make_review_db(path)
    # 第 1 天先交一版（会被后一版覆盖）
    seed._insert(
        path, learning_day_key="day-1", learning_day_label="第 1 天",
        checked_at="2026-10-01T09:00:00+08:00", updated_at="2026-10-01T09:00:00+08:00",
        score=60, status="warning",
        issues=[{"level": "warn", "message": "标点符号错误。", "location": "第1题"}],
    )
    # 同一天重交，只有这一版参与统计
    seed._insert(
        path, learning_day_key="day-1", learning_day_label="第 1 天",
        checked_at="2026-10-01T09:00:00+08:00", updated_at="2026-10-01T11:00:00+08:00",
        score=72, status="passed",
        issues=[{"level": "info", "message": "格式", "location": "开头"}],
    )
    seed._insert(
        path, learning_day_key="day-2", learning_day_label="第 2 天", assignment_name="作业二",
        assignment_key="A-2", checked_at="2026-10-10T09:00:00+08:00",
        updated_at="2026-10-10T09:00:00+08:00", score=85, status="passed",
        issues=[{"level": "error", "message": "标点符号错误", "location": "第3题"}],
    )
    seed._insert(
        path, learning_day_key="day-3", learning_day_label="第 3 天", assignment_name="作业三",
        assignment_key="A-3", checked_at="2026-10-20T09:00:00+08:00",
        updated_at="2026-10-20T09:00:00+08:00", score=90, status="passed",
        issues=[{"level": "error", "message": "标点符号错误", "location": "第1题"}],
    )
    # 别人的记录，任何接口都不能返回
    seed._insert(
        path, school_name="另一所学校", student_name="李四", student_id="李四@另一所学校",
        checked_at="2026-10-10T09:00:00+08:00", updated_at="2026-10-10T09:00:00+08:00",
        issues=[{"level": "error", "message": "别人的问题"}],
    )


def main() -> int:
    import tempfile

    workdir = Path(tempfile.mkdtemp(prefix="sc-v071-it-"))
    review_db = workdir / "review_results.db"
    django_db = workdir / "accounts.sqlite3"
    learning_db = workdir / "learning_sessions.db"
    seed_review_db(review_db)
    seed._make_django_db(django_db)
    seed._insert_feedback(django_db, teacher_score=70, assignment_key="A-1")
    seed._insert_feedback(django_db, teacher_score=95, assignment_key="A-3")
    seed._make_learning_db(learning_db)
    seed._insert_session(learning_db, started_at="2026-10-01T09:00:00+08:00", seconds=600)
    seed._insert_session(learning_db, started_at="2026-10-01T10:00:00+08:00", seconds=300)
    seed._insert_session(learning_db, started_at="2026-10-10T09:00:00+08:00", seconds=900)
    seed._insert_session(learning_db, student_id="李四@另一所学校",
                         started_at="2026-10-01T09:00:00+08:00", seconds=3600)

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

    # ---- 桌面本地服务（走 cloud_flow 代理到上面的 receiver） ----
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

    checker = Checker()
    try:
        checker.group("A. 鉴权与身份（receiver 直连）")
        for endpoint in ("wrong-book", "weak-points", "calendar", "score-trend"):
            status, _ = call(cloud_base, f"/api/v1/{endpoint}" + identity_query)
            checker.check(f"{endpoint} 无令牌 401", status == 401, str(status))
            status, _ = call(cloud_base, f"/api/v1/{endpoint}" + identity_query, token="wrong")
            checker.check(f"{endpoint} 错令牌 401", status == 401, str(status))

        status, denied = call(cloud_base, "/api/v1/wrong-book", token=TOKEN)
        checker.check("错题本缺身份 400", status == 400, str(status))
        checker.check("缺身份错误码 INVALID_PAYLOAD",
                      (denied.get("error") or {}).get("code") == "INVALID_PAYLOAD", str(denied)[:160])

        checker.group("B. 错题本")
        status, payload = call(cloud_base, "/api/v1/wrong-book" + identity_query, token=TOKEN)
        checker.check("错题本 200", status == 200, str(status))
        envelope_keys = {"ok", "data", "error", "request_id", "server_time", "api_version"}
        checker.check("统一信封字段齐全", envelope_keys <= set(payload), str(sorted(payload))[:160])
        data = payload.get("data") or {}
        counts = data.get("counts") or {}
        checker.check("错题条目 = 3（覆盖掉旧版本，且不含他人）", counts.get("items") == 3, str(counts))
        checker.check("主题数 = 2（标点符号错误 / 格式）", counts.get("topics") == 2, str(counts))
        checker.check("重复出现条目 = 2", counts.get("repeat") == 2, str(counts))
        messages = [item["message"] for item in data.get("items") or []]
        checker.check("不含他人记录", "别人的问题" not in messages, str(messages))
        checker.check("被覆盖的旧问题不出现", "标点符号错误。" not in messages, str(messages))
        severities = {item["topic"]: item["severity"] for item in data.get("items") or []}
        checker.check("标点符号错误判为 high", severities.get("标点符号错误") == "high", str(severities))
        checker.check("格式判为 low", severities.get("格式") == "low", str(severities))
        checker.check("身份回显", (data.get("identity") or {}).get("student_id") == STUDENT_ID,
                      str(data.get("identity")))

        status, limited = call(cloud_base, "/api/v1/wrong-book" + identity_query + "&limit=1", token=TOKEN)
        limited_data = limited.get("data") or {}
        checker.check("limit=1 只返回 1 条", len(limited_data.get("items") or []) == 1,
                      str(len(limited_data.get("items") or [])))
        checker.check("limit 不影响总数统计", (limited_data.get("counts") or {}).get("items") == 3,
                      str(limited_data.get("counts")))

        checker.group("C. 薄弱点")
        status, payload = call(cloud_base, "/api/v1/weak-points" + identity_query, token=TOKEN)
        checker.check("薄弱点 200", status == 200, str(status))
        data = payload.get("data") or {}
        summary = data.get("summary") or {}
        checker.check("参考日期 = 最近一条记录", summary.get("reference_date") == "2026-10-20", str(summary))
        trends = {item["topic"]: item["trend"] for item in data.get("topics") or []}
        checker.check("标点符号错误 = worsening", trends.get("标点符号错误") == "worsening", str(trends))
        checker.check("格式 = improving", trends.get("格式") == "improving", str(trends))
        checker.check("窗口天数默认 14", summary.get("window_days") == 14, str(summary))
        checker.check("统计了 3 条记录", summary.get("reviewed_records") == 3, str(summary))

        checker.group("D. 学习日历")
        status, payload = call(cloud_base, "/api/v1/calendar" + identity_query + "&month=2026-10", token=TOKEN)
        checker.check("日历 200", status == 200, str(status))
        data = payload.get("data") or {}
        checker.check("月份 = 2026-10", data.get("month") == "2026-10", str(data.get("month")))
        checker.check("31 天", len(data.get("days") or []) == 31, str(len(data.get("days") or [])))
        summary = data.get("summary") or {}
        checker.check("总学习时长 = 30 分钟（不含他人）", summary.get("total_minutes") == 30.0, str(summary))
        checker.check("活跃天数 = 3（10-01 / 10-10 / 10-20）", summary.get("active_days") == 3, str(summary))
        checker.check("提交总数 = 3", summary.get("total_submissions") == 3, str(summary))
        day_one = next(item for item in data.get("days") or [] if item["date"] == "2026-10-01")
        checker.check("10-01 学习 15 分钟", day_one.get("minutes") == 15.0, str(day_one))
        checker.check("10-01 热力等级 2", day_one.get("level") == 2, str(day_one))
        checker.check("10-01 只有 1 次提交（当天重交去重）", day_one.get("submissions") == 1, str(day_one))
        streak = data.get("streak") or {}
        checker.check("最长连续 = 1", streak.get("longest") == 1, str(streak))

        status, payload = call(cloud_base, "/api/v1/calendar" + identity_query, token=TOKEN)
        checker.check("不传月份落到有数据的月份",
                      (payload.get("data") or {}).get("month") == "2026-10", str(payload.get("data", {}).get("month")))

        checker.group("E. 成绩趋势")
        status, payload = call(cloud_base, "/api/v1/score-trend" + identity_query, token=TOKEN)
        checker.check("趋势 200", status == 200, str(status))
        data = payload.get("data") or {}
        points = data.get("points") or []
        checker.check("3 个数据点", len(points) == 3, str(len(points)))
        checker.check("按时间正序", [p["date"] for p in points] == ["2026-10-01", "2026-10-10", "2026-10-20"],
                      str([p["date"] for p in points]))
        checker.check("百分制换算", points[0]["percent"] == 72.0, str(points[0]))
        checker.check("教师分已合并（A-1 = 70）", points[0]["teacher_percent"] == 70.0, str(points[0]))
        # 72*0.4 + 70*0.6 = 70.8
        checker.check("复合分按 40% 权重", points[0]["final_percent"] == 70.8, str(points[0]))
        summary = data.get("summary") or {}
        checker.check("趋势为上升", summary.get("trend") == "up", str(summary))
        checker.check("首末差值 = 18", summary.get("delta") == 18.0, str(summary))
        checker.check("移动平均点数与数据点一致",
                      len(data.get("moving_average") or []) == 3, str(len(data.get("moving_average") or [])))

        checker.group("F. 服务端只读")
        before = {p.name: digest(p) for p in (review_db, django_db, learning_db)}
        for endpoint in ("wrong-book", "weak-points", "calendar", "score-trend"):
            call(cloud_base, f"/api/v1/{endpoint}" + identity_query, token=TOKEN)
        after = {p.name: digest(p) for p in (review_db, django_db, learning_db)}
        checker.check("三个数据库摘要不变", before == after,
                      str({key: before[key] == after[key] for key in before}))

        checker.group("G. 桌面端代理（含本地会话鉴权）")
        for kind in ("wrong-book", "weak-points", "calendar", "score-trend"):
            status, _ = call(local_base, f"/api/v06/review/{kind}" + identity_query)
            checker.check(f"{kind} 无会话令牌 401", status == 401, str(status))

        status, payload = call(local_base, "/api/v06/review/wrong-book" + identity_query, session=LOCAL_TOKEN)
        checker.check("代理错题本 200", status == 200, str(status))
        checker.check("代理带回 kind", payload.get("kind") == "wrong-book", str(payload.get("kind"))[:80])
        checker.check("代理透传条目数", len((payload.get("data") or {}).get("items") or []) == 3,
                      str(payload)[:160])

        status, payload = call(local_base, "/api/v06/review/weak-points" + identity_query, session=LOCAL_TOKEN)
        checker.check("代理薄弱点 200", status == 200 and bool((payload.get("data") or {}).get("topics")),
                      str(payload)[:160])

        status, payload = call(local_base, "/api/v06/review/calendar" + identity_query + "&month=2026-10",
                               session=LOCAL_TOKEN)
        checker.check("代理日历 200", status == 200 and len((payload.get("data") or {}).get("days") or []) == 31,
                      str(payload)[:160])

        status, payload = call(local_base, "/api/v06/review/score-trend" + identity_query, session=LOCAL_TOKEN)
        checker.check("代理趋势 200", status == 200 and len((payload.get("data") or {}).get("points") or []) == 3,
                      str(payload)[:160])

        status, payload = call(local_base, "/api/v06/review/unknown-kind" + identity_query, session=LOCAL_TOKEN)
        checker.check("未知复盘类型 404 NOT_FOUND",
                      (payload.get("error") or {}).get("code") == "NOT_FOUND", str(payload)[:160])

        status, payload = call(local_base, "/api/v06/review/wrong-book", session=LOCAL_TOKEN)
        checker.check("没有学生身份时返回 IDENTITY_NOT_FOUND",
                      (payload.get("error") or {}).get("code") == "IDENTITY_NOT_FOUND", str(payload)[:160])
    finally:
        local.shutdown()
        cloud.shutdown()

    print(f"\n{'=' * 60}")
    print(f"通过 {checker.passed} 项，失败 {len(checker.failed)} 项")
    if checker.failed:
        for name in checker.failed:
            print(f"  - {name}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
