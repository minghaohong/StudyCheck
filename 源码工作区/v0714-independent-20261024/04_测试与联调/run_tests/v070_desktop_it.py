# -*- coding: utf-8 -*-
"""v0.7.0 桌面端换机恢复本地联调（真实 HTTP 全链路，不 mock）。

链路：学生端页面（web_ui_probe/p1.js 调的本地路由）
  → 桌面本地服务（web_desktop_app.StudyCheckHandler）
  → cloud_flow.fetch_profile_export / post_profile_restore
  → 真 receiver 进程（receiver_server.ReceiverHTTPServer）

覆盖：
- 本地鉴权：三条 /api/v06/profile/* 路由无令牌 401
- 导出：经云端链路拿到档案（六项计数、排除他人）
- 设备状态：本机提交库压成可对比结构
- 恢复：本机已有同内容 → already_present；本机同范围不同内容 → conflicts + safe_to_restore=false
- 非法档案（bundle 非对象）→ 400
- 服务端只读：联调前后 receiver 三个数据库文件摘要不变

用法：
    python run_tests/v070_desktop_it.py
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "source" / "debug"))
sys.path.insert(0, str(ROOT / "source" / "cloud_services" / "receiver"))
sys.path.insert(0, str(ROOT / "tests"))

CLOUD_TOKEN = "v070-it-token"
LOCAL_TOKEN = "v070-local-token"
STUDENT_ID = "张三@示例学校"
SCHOOL = "示例学校"
STUDENT = "张三"

import test_v070_profile_restore as seed_mod  # noqa: E402
from receiver_server import ReceiverConfig, ReceiverHTTPServer, ReceiverHandler  # noqa: E402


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
        request.add_header("X-StudyCheck-Session", token)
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
    workdir = Path(tempfile.mkdtemp(prefix="sc-v070-desktop-it-"))

    # ---- 1. 云端 receiver（真进程） -------------------------------------
    review_db = workdir / "review_results.db"
    django_db = workdir / "accounts.sqlite3"
    learning_db = workdir / "learning_sessions.db"
    seed_mod._make_db(review_db)
    seed_mod._make_db(django_db)
    seed_mod._make_learning_db(learning_db)
    seed_mod._seed(review_db)
    seed_mod._seed_feedback(django_db)

    # 建真实的 submissions 表并补两行：归档导出要从这里取提交编号与内容摘要
    from receiver_server import init_db  # noqa: E402

    init_db(review_db)
    with __import__("sqlite3").connect(review_db) as conn:
        conn.execute(
            "INSERT INTO submissions (submission_id, school_name, assignment_key, learning_day_key,"
            " student_id, student_name, content_sha256, version, upload_id, review_result_id,"
            " received_at, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)",
            ("1", SCHOOL, "A-1", "day-1", STUDENT_ID, STUDENT, "", "U-1", 1,
             "2026-10-20T03:00:00+00:00", "2026-10-20T03:00:00+00:00"),
        )
        conn.execute(
            "INSERT INTO submissions (submission_id, school_name, assignment_key, learning_day_key,"
            " student_id, student_name, content_sha256, version, upload_id, review_result_id,"
            " received_at, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)",
            ("S-2", SCHOOL, "A-1", "day-2", STUDENT_ID, STUDENT, "", "U-2", 2,
             "2026-10-21T03:00:00+00:00", "2026-10-21T03:00:00+00:00"),
        )
        conn.commit()

    cloud = ReceiverHTTPServer(("127.0.0.1", 0), ReceiverHandler)
    cloud.config = ReceiverConfig(  # type: ignore[attr-defined]
        host="127.0.0.1", port=0, database_path=review_db, api_token=CLOUD_TOKEN,
        admin_token=CLOUD_TOKEN, auto_close_after_final=False, auto_close_time="10:00",
        auto_close_check_interval_seconds=300, teacher_feedback_db_path=django_db,
    )
    cloud_port = int(cloud.server_address[1])
    cloud_base = f"http://127.0.0.1:{cloud_port}"
    threading.Thread(target=cloud.serve_forever, daemon=True).start()

    # ---- 2. 桌面本地服务 ------------------------------------------------
    from storage import path_context
    from workflows import runtime_context

    data_dir = workdir / "data"
    user_dir = workdir / "user_data"
    for path in (data_dir, user_dir):
        path.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "homework.db"
    path_context.DATA_DIR = data_dir
    path_context.USER_DATA_DIR = user_dir
    runtime_context.DB_PATH = db_path

    from storage import submission_outbox, submission_store
    submission_store.init_db(db_path, lambda: db_path.parent.mkdir(parents=True, exist_ok=True))
    submission_outbox.init_db(db_path)

    # 本机已有两条提交：一条与服务端 day-1 同范围同指纹，一条同范围不同内容
    submission_store.save_submission(db_path, {
        "id": "1", "student_name": STUDENT, "student_id": STUDENT_ID,
        "class_name": "一班", "school_name": SCHOOL, "assignment_name": "作业一",
        "source_path": "", "zip_path": "", "shared_path": "", "package_size": 0,
        "package_sha256": "", "content_sha256": "", "status": "cloud_submitted",
        "self_check_json": "{}", "teacher_check_json": "", "teacher_note": "",
        "created_at": "2026-10-20T01:00:00+00:00", "updated_at": "2026-10-20T01:00:00+00:00",
        "review_upload_json_path": "", "cloud_receipt_json": "", "cloud_status": "received",
        "cloud_submitted_at": "2026-10-20T01:30:00+00:00",
        "assignment_id": "A-1", "learning_day_key": "day-1",
    })
    submission_store.save_submission(db_path, {
        "id": "local-day2", "student_name": STUDENT, "student_id": STUDENT_ID,
        "class_name": "一班", "school_name": SCHOOL, "assignment_name": "作业一",
        "source_path": "", "zip_path": "", "shared_path": "", "package_size": 0,
        "package_sha256": "", "content_sha256": "hash-local", "status": "cloud_submitted",
        "self_check_json": "{}", "teacher_check_json": "", "teacher_note": "",
        "created_at": "2026-10-21T01:00:00+00:00", "updated_at": "2026-10-21T01:00:00+00:00",
        "review_upload_json_path": "", "cloud_receipt_json": "", "cloud_status": "received",
        "cloud_submitted_at": "2026-10-21T01:30:00+00:00",
        "assignment_id": "A-1", "learning_day_key": "day-2",
    })
    # 范围键（作业公开编号 + 学习日）存在 outbox 里，设备状态从这里取
    submission_outbox.enqueue(
        db_path, submission_id="1", student_id=STUDENT_ID,
        assignment_key="A-1", learning_day_key="day-1", content_sha256="",
    )
    submission_outbox.enqueue(
        db_path, submission_id="local-day2", student_id=STUDENT_ID,
        assignment_key="A-1", learning_day_key="day-2", content_sha256="hash-local",
    )

    # 把桌面端的云端配置指向本地 receiver
    from storage.config_store import AppConfig

    def _fake_load_config():
        return AppConfig(
            school_name=SCHOOL, assignment_name="作业一", codex_model="",
            backend_base_url=cloud_base, backend_api_token=CLOUD_TOKEN,
            update_manifest_url="", allow_submit_when_codex_unavailable=False,
        )

    runtime_context.load_config = _fake_load_config  # type: ignore[assignment]

    import web_desktop_app

    local = ThreadingHTTPServer(("127.0.0.1", 0), web_desktop_app.StudyCheckHandler)
    local.session_token = LOCAL_TOKEN  # type: ignore[attr-defined]
    local_port = int(local.server_address[1])
    base = f"http://127.0.0.1:{local_port}"
    threading.Thread(target=local.serve_forever, daemon=True).start()

    checker = Checker()
    try:
        checker.group("A. 本地鉴权")
        status, _ = call(base, "/api/v06/profile/export?student_id=" + urllib.request.quote(STUDENT_ID))
        checker.check("导出无本地令牌 401", status == 401, str(status))
        status, _ = call(base, "/api/v06/profile/device-state")
        checker.check("设备状态无本地令牌 401", status == 401, str(status))
        status, _ = call(base, "/api/v06/profile/restore", method="POST",
                         body={"bundle": {"submissions": []}})
        checker.check("恢复无本地令牌 401", status == 401, str(status))

        checker.group("B. 经云端链路导出档案")
        export_path = "/api/v06/profile/export?student_id=" + urllib.request.quote(STUDENT_ID) \
            + "&school_name=" + urllib.request.quote(SCHOOL) + "&student_name=" + urllib.request.quote(STUDENT)
        status, exported = call(base, export_path, token=LOCAL_TOKEN)
        checker.check("导出 200", status == 200, str(status))
        checker.check("导出 ok", exported.get("ok") is True, str(exported)[:160])
        profile = exported.get("data") or {}
        counts = profile.get("counts") or {}
        checker.check("档案含 2 份提交", counts.get("submissions") == 2, str(counts))
        checker.check("档案带身份信息",
                      (profile.get("identity") or {}).get("student_id") == STUDENT_ID,
                      str(profile.get("identity")))
        bundle = {"submissions": profile.get("submissions") or [],
                  "answer_windows": profile.get("answer_windows") or []}

        checker.group("C. 本机设备状态")
        status, device = call(base, "/api/v06/profile/device-state", token=LOCAL_TOKEN)
        checker.check("设备状态 200", status == 200, str(status))
        items = (device.get("device_state") or {}).get("submissions") or []
        checker.check("设备状态含 2 条本机提交", len(items) == 2, str(len(items)))
        keys = {(str(item.get("assignment_key")), str(item.get("learning_day_key"))) for item in items}
        checker.check("设备状态范围键正确", keys == {("A-1", "day-1"), ("A-1", "day-2")}, str(keys))

        checker.group("D. 恢复清单（经云端计算）")
        status, restored = call(base, "/api/v06/profile/restore", method="POST",
                                body={"bundle": bundle}, token=LOCAL_TOKEN)
        checker.check("恢复 200", status == 200, str(status))
        result = restored.get("data") or {}
        counts = result.get("counts") or {}
        checker.check("day-1 同内容 → 已存在 1", counts.get("already_present") == 1, str(counts))
        checker.check("day-2 不同内容 → 冲突 1", counts.get("conflicts") == 1, str(counts))
        checker.check("无需直接恢复 0", counts.get("restore") == 0, str(counts))
        checker.check("safe_to_restore=false", result.get("safe_to_restore") is False,
                      str(result)[:160])

        checker.group("E. 非法档案")
        status, _ = call(base, "/api/v06/profile/restore", method="POST",
                         body={"bundle": "not-an-object"}, token=LOCAL_TOKEN)
        checker.check("bundle 非对象 → 400", status == 400, str(status))

        checker.group("F. 服务端只读")
        before = {p.name: digest(p) for p in (review_db, django_db, learning_db)}
        call(base, export_path, token=LOCAL_TOKEN)
        call(base, "/api/v06/profile/restore", method="POST", body={"bundle": bundle}, token=LOCAL_TOKEN)
        after = {p.name: digest(p) for p in (review_db, django_db, learning_db)}
        checker.check("receiver 三个数据库摘要不变", before == after,
                      str({k: (before[k] == after[k]) for k in before}))
    finally:
        local.shutdown()
        local.server_close()
        cloud.shutdown()
        cloud.server_close()

    print("\n" + "=" * 56)
    total = checker.passed + len(checker.failed)
    print(f"桌面端换机恢复联调：{checker.passed}/{total} 通过")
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
