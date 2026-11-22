# -*- coding: utf-8 -*-
"""0.12.0 真实进程端到端联动：真 Django + 真 receiver + 真客户端代码。

和 `v074_server_it.py`（只看服务能不能起来）与 `tests_assignment_delivery.py`
（Django LiveServer，同进程 WSGI）都不同，这条链路刻意做到"三真"：

1. **真进程**：`manage.py runserver` 与 `receiver_server.py` 各起一个独立子进程，
   走的是线上同一套入口脚本，而不是测试夹具里的内存通道；
2. **真网络**：全部请求走 127.0.0.1 上的真实 HTTP，含登录 cookie、CSRF、multipart
   上传、查询串编码——文件名里的中文、`+`、空格都在这一层被真实处理；
3. **真客户端**：学生侧不用裸 urllib 模拟，而是直接调用客户端自己的
   `AssignmentClient` / `sync_assignment_documents` / `initialize_course` /
   `ensure_task_config`，也就是学生双击软件后真正跑的那几个函数。

覆盖的旅程（教师 → 学生 → 教师可见）：

    [1] 服务起来：Django /health/ 与 receiver /api/status 都 200
    [2] 教师开课：登录后台 → 建草稿 → 未发布时学生看不到（负向）→ 发布
    [3] 学生同步：AssignmentClient 拿到作业，原文随包下发
    [4] 落地导入：sync_assignment_documents 写 md + 来源标记 → initialize_course
        → ensure_task_config 产出视频任务（默认不调 Codex）
    [5] 交付校验：md 摘要与下发原文一致；agent 侧来源标记命中（跳过模型）
    [6] 提交回执：客户端 review JSON 经真 HTTP 打进 receiver → 回执可反查
    [7] 教师可见：教师后台页面能打开且带出该作业

用法：
    python run_tests/e2e_real_server.py            # 全跑，结束自动清理临时目录
    python run_tests/e2e_real_server.py --keep     # 保留临时目录便于排查

退出码 0 = 全绿；非 0 = 有失败项（每步都打 [PASS]/[FAIL] 与失败原因）。
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

RUN_TESTS = Path(__file__).resolve().parent
WORKSPACE = RUN_TESTS.parents[1]          # 源码工作区/v0714-independent-20261024
WEB_ROOT = WORKSPACE / "02_后端" / "homework_web"
RECEIVER_SCRIPT = WORKSPACE / "02_后端" / "receiver" / "receiver_server.py"
CLIENT_ROOT = WORKSPACE / "03_前端"

PY = sys.executable
SCHOOL = "E2E 联调学校"
STUDENT_NAME = "联调学生甲"
TEACHER_PASSWORD = "e2e-pass-20261119"

results: list[tuple[bool, str, str]] = []


def check(ok: bool, label: str, detail: str = "") -> bool:
    results.append((bool(ok), label, detail))
    print(("  [PASS] " if ok else "  [FAIL] ") + label + (f"  -> {detail}" if detail and not ok else ""))
    return ok


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class Http:
    """带 cookie 的最小客户端：登录态、CSRF、multipart 都走真实 HTTP 语义。"""

    def __init__(self) -> None:
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def cookie(self, name: str) -> str:
        for item in self.jar:
            if item.name == name:
                return item.value or ""
        return ""

    def get(self, url: str, timeout: float = 20.0) -> tuple[int, str]:
        try:
            with self.opener.open(urllib.request.Request(url), timeout=timeout) as response:
                return response.status, response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode("utf-8", "replace")

    def post(self, url: str, *, data: bytes = b"", headers: dict[str, str] | None = None,
             timeout: float = 60.0) -> tuple[int, str]:
        request = urllib.request.Request(url, data=data, method="POST", headers=dict(headers or {}))
        try:
            with self.opener.open(request, timeout=timeout) as response:
                return response.status, response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode("utf-8", "replace")


def form_post(http: Http, url: str, fields: dict[str, str], files: dict[str, tuple[str, bytes]] | None = None) -> tuple[int, str]:
    boundary = f"----studycheck{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for key, value in fields.items():
        chunks.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode("utf-8")
        )
    for key, (filename, payload) in (files or {}).items():
        chunks.append(
            (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"; filename=\"{filename}\"\r\n"
             "Content-Type: text/markdown\r\n\r\n").encode("utf-8")
        )
        chunks.append(payload + b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    headers = {
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "Referer": url,
    }
    token = http.cookie("csrftoken")
    if token:
        headers["X-CSRFToken"] = token
    return http.post(url, data=b"".join(chunks), headers=headers)


def wait_for(url: str, timeout: float = 90.0, *, any_status: bool = False) -> bool:
    """等一个真进程就绪。

    ``any_status=True`` 用于那种"必须带身份参数才返回 200"的探活口：receiver 的
    ``/api/status`` 缺 student_id 会返回 400（这是设计如此，不是没起来）。此时只要
    能拿回一个 HTTP 响应就说明端口已在监听，别把 400 当成"服务没起"。
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as response:
                if response.status == 200 or any_status:
                    return True
        except urllib.error.HTTPError:
            if any_status:
                return True
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(0.5)
    return False


def sample_markdown() -> tuple[str, bytes]:
    """一份合法的逐集 md：两张卡、每天一集、带作业项与隐藏评分块。"""
    import base64

    def block(task_id: str, question: str) -> str:
        payload = {
            "schema": "STUDYCHECK_EVAL_V1",
            "task_id": task_id,
            "watch_required_seconds": 600,
            "video_duration_seconds": 600,
            "answer_window_minutes": 30,
            "total": 10,
            "questions": [{
                "id": "Q1", "question": question, "points": 10,
                "reference_answer": "按视频顺序写出关键操作。",
                "rubric": [{"point": "操作步骤准确", "score": 10}],
            }],
        }
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    text = (
        "# E2E 逐集联调课\n\n## 逐集任务\n\n"
        "### Day01｜第 1 天\n\n"
        "- P001 第一集 联调示例｜00:10:00｜https://www.bilibili.com/video/BV1sqNb6TEss/?p=1\n"
        "  - 题目：写出第一集里最关键的一步操作\n"
        f"<!--STUDYCHECK_EVAL_V1:{block('T001', '写出第一集里最关键的一步操作')}-->\n\n"
        "### Day02｜第 2 天\n\n"
        "- P002 第二集 联调示例｜00:10:00｜https://www.bilibili.com/video/BV1sqNb6TEss/?p=2\n"
        "  - 题目：写出第二集里最关键的一步操作\n"
        f"<!--STUDYCHECK_EVAL_V1:{block('T002', '写出第二集里最关键的一步操作')}-->\n"
    )
    return "E2E 逐集联调课.md", text.encode("utf-8")


def seed_accounts(env: dict[str, str]) -> tuple[bool, str]:
    script = (
        "from django.contrib.auth.models import User\n"
        "from accounts.models import Profile\n"
        f"t, _ = User.objects.get_or_create(username='e2e_teacher')\n"
        f"t.set_password('{TEACHER_PASSWORD}'); t.is_staff = True; t.is_superuser = True; t.save()\n"
        "Profile.objects.update_or_create(user=t, defaults={'role': 'teacher', "
        f"'school_name': '{SCHOOL}', 'student_name': 'E2E 教师'}})\n"
        "s, _ = User.objects.get_or_create(username='e2e_student')\n"
        f"s.set_password('{TEACHER_PASSWORD}'); s.save()\n"
        "Profile.objects.update_or_create(user=s, defaults={'role': 'student', "
        f"'school_name': '{SCHOOL}', 'student_name': '{STUDENT_NAME}'}})\n"
        "print('SEED', Profile.objects.count())\n"
    )
    completed = subprocess.run(
        [PY, "manage.py", "shell"], cwd=str(WEB_ROOT), env=env, input=script,
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
    )
    output = (completed.stdout or "") + (completed.stderr or "")
    ok = completed.returncode == 0 and "SEED" in output
    return ok, output.strip().splitlines()[-1][:160] if output.strip() else "no output"


def review_payload(assignment: dict, content_sha256: str, submission_id: str) -> dict:
    """客户端真正上传的那份 review JSON（字段与 `test_v098_submission_receipt` 同源）。

    ``submission_id`` 必须放在 ``results[].extra`` 里——服务端以它为回执主键，放错
    层级会"提交成功但事后反查不到"，这正是学生说「我交了老师看不到」的成因之一。
    """
    return {
        "upload_id": f"e2e-upload-{uuid.uuid4().hex[:10]}",
        "source": "local-codex-reviewer",
        "schema_version": "1.0",
        "batch": {
            "batch_id": f"e2e-batch-{uuid.uuid4().hex[:8]}",
            "school_name": SCHOOL,
            "assignment_name": assignment["title"],
            "assignment_id": assignment["assignment_id"],
            "learning_day_key": "day01",
            "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
        },
        "results": [{
            "student_id": STUDENT_NAME,
            "student_name": STUDENT_NAME,
            "school_name": SCHOOL,
            "score": 88,
            "max_score": 100,
            "status": "passed",
            "issues": [],
            "answers": {"T001": "第一步先确认输入框聚焦"},
            "content_sha256": content_sha256,
            "extra": {
                "submission_id": submission_id,
                "submission_version": 1,
                "school_name": SCHOOL,
                "content_sha256": content_sha256,
            },
        }],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", action="store_true", help="保留临时目录便于排查")
    args = parser.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="sc_e2e_"))
    user_data = tmp / "user_data"
    for sub in ("data", "config", "downloads", "reports", "logs", "imports"):
        (user_data / sub).mkdir(parents=True, exist_ok=True)
    (tmp / "receiver").mkdir(parents=True, exist_ok=True)

    web_env = dict(os.environ)
    web_env.update({
        "DJANGO_DATABASE_PATH": str(tmp / "web.sqlite3"),
        "REVIEW_DATABASE_PATH": str(tmp / "review.sqlite3"),
        "SUBMISSION_FILES_DIR": str(tmp / "submission_files"),
        "PERSONAL_LINEAGE_MANIFEST_PATH": str(tmp / "lineage.json"),
        "PERSONAL_LINEAGE_SCHEDULE_PATH": str(tmp / "schedule.sqlite3"),
        "PERSONAL_HOMEWORK_BASELINE_PATH": str(tmp / "baseline.json"),
        "PYTHONIOENCODING": "utf-8",
    })
    receiver_env = dict(os.environ)
    receiver_env["PYTHONIOENCODING"] = "utf-8"

    django_port, receiver_port = free_port(), free_port()
    base = f"http://127.0.0.1:{django_port}"
    receiver_base = f"http://127.0.0.1:{receiver_port}"

    web_log = open(tmp / "django.log", "w", encoding="utf-8")
    receiver_log = open(tmp / "receiver.log", "w", encoding="utf-8")
    web_proc = receiver_proc = None
    try:
        print("=" * 72)
        print("0.12.0 真实进程端到端联动")
        print("=" * 72)
        print(f"临时目录：{tmp}")

        print("\n[1] 起真服务")
        # 迁移必须先跑：runserver 不会自动建表，生产靠部署脚本，这里等价执行。
        migrate = subprocess.run(
            [PY, "manage.py", "migrate", "--noinput"], cwd=str(WEB_ROOT), env=web_env,
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
        )
        check(migrate.returncode == 0, "Django 迁移成功",
              (migrate.stdout or migrate.stderr or "")[-200:])

        web_proc = subprocess.Popen(
            [PY, "manage.py", "runserver", f"127.0.0.1:{django_port}", "--noreload"],
            cwd=str(WEB_ROOT), env=web_env, stdout=web_log, stderr=subprocess.STDOUT,
        )
        check(wait_for(f"{base}/health/"), f"Django /health/ 就绪（:{django_port}）")

        config_path = tmp / "receiver" / "config.json"
        config_path.write_text(json.dumps({
            "host": "127.0.0.1",
            "port": receiver_port,
            "database_path": str(tmp / "receiver" / "review_results.db"),
            "api_token": "",
            "admin_token": "",
            "auto_close_after_final": False,
            "auto_close_time": "10:00",
            "auto_close_check_interval_seconds": 300,
        }, ensure_ascii=False), encoding="utf-8")
        receiver_proc = subprocess.Popen(
            [PY, str(RECEIVER_SCRIPT), "--config", str(config_path)],
            cwd=str(RECEIVER_SCRIPT.parent), env=receiver_env,
            stdout=receiver_log, stderr=subprocess.STDOUT,
        )
        check(wait_for(f"{receiver_base}/api/status", any_status=True), f"receiver 端口已在监听（:{receiver_port}）")
        # 客户端所有"发回执/反查回执"都读这一份配置，不是测试里临时拼的 URL。
        (user_data / "config" / "settings.json").write_text(
            json.dumps({"backend_base_url": receiver_base, "backend_api_token": ""}, ensure_ascii=False),
            encoding="utf-8",
        )

        print("\n[2] 教师开课（真登录 + 真上传 + 发布闸门）")
        ok, detail = seed_accounts(web_env)
        check(ok, "账号与档案就绪（教师 1 / 学生 1）", detail)

        teacher = Http()
        status, _ = teacher.get(f"{base}/login/")
        check(status == 200 and bool(teacher.cookie("csrftoken")), "教师登录页可取，拿到 CSRF", f"status={status}")
        status, body = form_post(teacher, f"{base}/login/", {
            "username": "e2e_teacher", "password": TEACHER_PASSWORD,
            "csrfmiddlewaretoken": teacher.cookie("csrftoken"), "next": "/teacher/assignments/",
        })
        status, page = teacher.get(f"{base}/teacher/assignments/")
        check(status == 200 and "作业" in page, "教师登录后能打开布置作业页", f"status={status}")

        filename, markdown = sample_markdown()
        now = time.localtime()
        opens = time.strftime("%Y-%m-%dT%H:%M", time.localtime(time.time() - 3600))
        deadline = time.strftime("%Y-%m-%dT%H:%M", time.localtime(time.time() + 7 * 86400))
        status, body = form_post(teacher, f"{base}/teacher/assignments/", {
            "title": "E2E 逐集联调课",
            "school_name": SCHOOL,
            # 适用对象留空 = 发给全校；`audience` 在模型里是自由文本（班级/对象），
            # 不是枚举，填 "school" 会被 DDL 接受但匹配不到任何学生。
            "audience": "",
            "task_version": "1",
            "rubric_version": "1",
            "instructions": "端到端联调用作业",
            "priority": "50",
            "opens_at": opens,
            "deadline_at": deadline,
            "status": "draft",
            "self_check_pass_score": "70",
            "csrfmiddlewaretoken": teacher.cookie("csrftoken"),
        }, {"source_markdown": (filename, markdown)})
        check(status in (200, 302), "教师上传 md 并保存草稿", f"status={status}")

        # 学生侧：所有客户端调用都走真实模块，先把 import 路径与环境隔离好。
        sys.path.insert(0, str(CLIENT_ROOT))
        os.environ["STUDYCHECK_USER_DATA_DIR"] = str(user_data)
        from learning.assignment_client import AssignmentClient  # noqa: E402

        client = AssignmentClient(base, STUDENT_NAME, cache_path=tmp / "rules.json", school_name=SCHOOL)
        draft_assignments = client.fetch_assignments()
        check(draft_assignments == [], "草稿对学生不可见（闸门有效）", f"got={len(draft_assignments)}")

        status, page = teacher.get(f"{base}/teacher/assignments/")
        import re as _re

        match = _re.search(r"/teacher/assignments/(\d+)/publish/", page)
        check(bool(match), "教师页能定位到草稿作业的发布入口")
        if match:
            pk = match.group(1)
            status, _ = form_post(teacher, f"{base}/teacher/assignments/{pk}/publish/", {
                "csrfmiddlewaretoken": teacher.cookie("csrftoken"),
            })
            check(status in (200, 302), "教师发布作业", f"status={status}")

        print("\n[3] 学生同步（真客户端 → 真服务）")
        assignments = client.fetch_assignments()
        check(len(assignments) == 1, "学生端同步到 1 份已发布作业", f"got={len(assignments)}")
        assignment = assignments[0] if assignments else {}
        check(str(assignment.get("source_markdown") or "").strip() == markdown.decode("utf-8").strip(),
              "下发原文与学生端收到的内容逐字一致")

        print("\n[4] 落地导入（真实落盘 + 真实配置生成）")
        from workflows import assignment_sync  # noqa: E402

        sync = assignment_sync.sync_assignment_documents(assignments)
        check(sync.get("ok") and len(sync.get("saved") or []) == 1,
              "作业 md 落地到 imports/teacher_assignments", json.dumps(sync.get("errors") or [], ensure_ascii=False)[:120])
        saved = (sync.get("saved") or [{}])[0]
        markdown_path = Path(saved.get("path") or "")

        from learning.assignment_delivery import is_teacher_vetted  # noqa: E402

        landed = check(markdown_path.is_file(), "md 文件真实存在", str(markdown_path))
        check(landed and is_teacher_vetted(markdown_path), "来源标记命中（成品跳过模型）")
        if not landed:
            raise RuntimeError("作业 md 没有落地，后续步骤没有意义")

        from workflows import import_md  # noqa: E402

        imported = import_md.initialize_course(markdown_path)
        check(bool(imported), "initialize_course 导入成功", str(imported)[:120])

        from workflows import task_config_generate  # noqa: E402

        calls: list[int] = []
        original = task_config_generate.generate_with_codex

        def _forbid(*_a, **_k):
            calls.append(1)
            raise AssertionError("教师库下发的成品不应调用 Codex")

        task_config_generate.generate_with_codex = _forbid  # type: ignore[assignment]
        try:
            config = task_config_generate.ensure_task_config(markdown_path, prefer_codex=True)
        finally:
            task_config_generate.generate_with_codex = original  # type: ignore[assignment]
        videos = config.get("video_tasks") or []
        check(not calls, "导入成品全程未调用 Codex")
        check(len(videos) == 2, "任务配置产出 2 个视频任务", f"got={len(videos)}")
        check(all(str(item.get("url") or "").startswith("http") for item in videos), "每个任务都有可用视频直链")
        warnings_list = [str(item) for item in (config.get("parse_warnings") or [])]
        check(bool(warnings_list), "解析来源有明确说明（不留空话）", "；".join(warnings_list[:1]))

        print("\n[5] 提交回执（客户端 review JSON → 真 receiver）")
        from workflows import cloud_submit  # noqa: E402

        content_sha = saved.get("sha256") or ""
        submission_id = f"e2e-sub-{uuid.uuid4().hex[:8]}"
        payload = review_payload(assignment, str(content_sha), submission_id)
        receipt = cloud_submit.post_review_results_json(f"{receiver_base}/api/review-results", payload, "")
        check(bool(receipt.get("ok") or receipt.get("success")), "receiver 接收提交",
              json.dumps(receipt, ensure_ascii=False)[:200])
        check(int(receipt.get("accepted_count") or 0) >= 1, "至少 1 条被接收",
              f"accepted={receipt.get('accepted_count')}")

        looked_up = cloud_submit.fetch_submission_receipt(submission_id)
        check(bool(looked_up.get("found")), "回执可反查（交了就能确认在不在）",
              json.dumps(looked_up, ensure_ascii=False)[:200])
        latest = looked_up.get("latest") or {}
        check(str(latest.get("receipt_no") or "") == str(receipt.get("receipt_no") or "")
              and bool(receipt.get("receipt_no")),
              "反查到的回执号与提交时拿到的一致",
              f"submit={receipt.get('receipt_no')} lookup={latest.get('receipt_no')}")

        print("\n[6] 教师侧可见")
        status, page = teacher.get(f"{base}/teacher/assignments/")
        check(status == 200 and "E2E 逐集联调课" in page, "教师后台页面显示该作业", f"status={status}")

        web_log.flush()
        log_text = (tmp / "django.log").read_text(encoding="utf-8", errors="replace")
        bad = [line for line in log_text.splitlines()
               if " 500 " in line or "Traceback (most recent call last)" in line]
        check(not bad, "整条链路没有 500 / 未捕获异常", "；".join(bad[:2])[:200])
    finally:
        for proc in (web_proc, receiver_proc):
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
        web_log.close()
        receiver_log.close()

        passed = sum(1 for ok, *_ in results if ok)
        failed = len(results) - passed
        print("\n" + "=" * 72)
        print(f"合计：{passed} 项通过，{failed} 项失败")
        for ok, label, detail in results:
            if not ok:
                print(f"  [FAIL] {label}  {detail}")
        print("=" * 72)
        if not args.keep:
            shutil.rmtree(tmp, ignore_errors=True)
        else:
            print(f"临时目录已保留：{tmp}")
    return 0 if all(ok for ok, *_ in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
