# -*- coding: utf-8 -*-
"""SC-34 / Gate 5：看板可见性端到端验证。

链路（全程本地、≤300 秒）：
  1. 用 CI 同款测试环境变量拉起真实 Django WSGI HTTP 服务（127.0.0.1 随机端口）。
  2. 通过 HTTP ``POST /api/telemetry/events/``（Bearer 令牌）投递一条契约合规的
     ``video_error`` 事件（payload 用 ``failure_reason``、BV+10 位 ``bvid``、
     正整数 ``p``）——不手插数据库，事件只能来自 API。
  3. 轮询「服务端可见性」：查 ``ClientEvent`` + H2 聚合，并用 Django test client
     登录教师/管理员账号访问 ``GET /teacher/api/telemetry-visibility``。
  4. 事件首次可见 → 记录可见时间与耗时，退出码 0；超 300 秒退出码 1。

注意：教师只读路由已入库；本脚本用 Django test client ``force_login`` 验证
路由 + 角色 + JSON 契约，**不是浏览器 GUI 冒烟**。真实教师浏览器链路仍需
Gate 3 / SC-22 矩阵执行。

用法：
    py -3.14 tools/verify/dashboard_visibility.py
    py -3.14 tools/verify/dashboard_visibility.py --timeout 120
    py -3.14 tools/verify/dashboard_visibility.py --md-out <path> --json-out <path>

退出码：0 = API/service 层可见 PASS；1 = 超时或链路失败；2 = 用法/环境错误。
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone as dt_timezone
from pathlib import Path
from urllib import request as urlrequest
from urllib.error import HTTPError
from wsgiref.simple_server import WSGIRequestHandler, make_server

# ---------------------------------------------------------------------------
# 路径与环境（先于 django.setup 设好，settings 全部从环境变量读）
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parents[4]  # .../StudyCheck
WORKSPACE = Path(__file__).resolve().parents[2]  # .../v0714-independent-20261024
BACKEND_DIR = WORKSPACE / "02_后端" / "homework_web"

DEFAULT_JSON_OUT = REPO_ROOT / "docs" / "evidence" / "SC-34" / "dashboard-visibility-20261201.json"
DEFAULT_MD_OUT = REPO_ROOT / "docs" / "evidence" / "SC-34" / "dashboard-visibility-20261201.md"

# CI 同款测试专用假密钥（.github/workflows/ci.yml），绝非生产密钥。
CI_DUMMY_SECRET = "ci-test-only-dummy-secret-key-not-for-production-0123456789abcdef0123456789"

sys.path.insert(0, str(BACKEND_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")
os.environ["DJANGO_SECRET_KEY"] = CI_DUMMY_SECRET
os.environ.setdefault("DJANGO_DEBUG", "false")
os.environ.setdefault("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost,testserver")
# 测试库与产物目录全部指向临时目录，不碰仓库里的真实库文件。
_tmp = Path(tempfile.mkdtemp(prefix="gate5_visibility_"))
os.environ["DJANGO_DATABASE_PATH"] = str(_tmp / "gate5_visibility.sqlite3")
os.environ["REVIEW_DATABASE_PATH"] = str(_tmp / "review_results.sqlite3")
# 令牌运行时随机生成，只走环境变量；不进代码常量、不进证据与日志（脱敏输出）。
TELEMETRY_TOKEN = secrets.token_urlsafe(24)
os.environ["TELEMETRY_API_TOKEN"] = TELEMETRY_TOKEN

import django  # noqa: E402

django.setup()


def _utcnow_iso() -> str:
    return datetime.now(dt_timezone.utc).isoformat(timespec="milliseconds")


class _QuietHandler(WSGIRequestHandler):
    """不往 stderr 刷请求日志，验证输出只保留结论。"""

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        pass


def start_server() -> tuple[object, int]:
    """在 127.0.0.1 随机端口拉起真实 Django WSGI HTTP 服务（daemon 线程）。"""
    from django.core.wsgi import get_wsgi_application

    server = make_server("127.0.0.1", 0, get_wsgi_application(), handler_class=_QuietHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return server, port


def http_post_events(port: int, body: dict) -> tuple[int, str]:
    """真实 HTTP POST /api/telemetry/events/，Bearer 令牌认证。"""
    url = f"http://127.0.0.1:{port}/api/telemetry/events/"
    data = json.dumps(body).encode("utf-8")
    req = urlrequest.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {TELEMETRY_TOKEN}",
        },
        method="POST",
    )
    try:
        with urlrequest.urlopen(req, timeout=15) as resp:
            return resp.status, resp.read().decode("utf-8")
    except HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")


def check_visibility(dedup_key: str, assignment_id: str, bvid: str, part: int) -> dict:
    """服务端可见性检查：事件行存在 + H2 聚合（看板/清单数据源）消费到该事件。"""
    from dashboard.repair_queue import build_repair_queue, group_id_of
    from telemetry.models import ClientEvent, EventFingerprint

    row = ClientEvent.objects.filter(dedup_key=dedup_key).first()
    if row is None:
        return {"visible": False}
    fingerprints = list(
        EventFingerprint.objects.filter(fingerprint=row.fingerprint).values(
            "fingerprint", "event_type", "count", "first_seen", "last_seen"
        )
    )
    events = list(ClientEvent.objects.filter(dedup_key=dedup_key))
    items = build_repair_queue(events)
    expected_group = group_id_of(assignment_id, bvid, part)
    in_queue = any(item["group_id"] == expected_group for item in items)
    return {
        "visible": True,
        "event_pk": row.pk,
        "fingerprint": row.fingerprint,
        "correlation_id": row.correlation_id,
        "created_at": row.created_at.isoformat(),
        "payload": row.payload,
        "event_fingerprints": fingerprints,
        "expected_group_id": expected_group,
        "repair_queue_items": items,
        "repair_queue_hit": in_queue,
    }


def check_teacher_route(correlation_id: str) -> dict:
    """教师只读路由层验证：不是浏览器 GUI，但验证登录 + 角色 + JSON 契约。"""
    from django.contrib.auth import get_user_model
    from django.test import Client

    User = get_user_model()
    username = f"gate5-teacher-{uuid.uuid4().hex[:10]}"
    user = User.objects.create_user(username=username, password=uuid.uuid4().hex, is_staff=True)
    client = Client()
    client.force_login(user)
    response = client.get(
        "/teacher/api/telemetry-visibility",
        {"correlation_id": correlation_id},
    )
    body = response.content.decode("utf-8", errors="replace")
    parsed: dict = {}
    try:
        parsed = json.loads(body)
    except Exception:
        parsed = {}
    return {
        "url": "/teacher/api/telemetry-visibility",
        "status_code": response.status_code,
        "json": parsed,
        "event_found": parsed.get("event", {}).get("correlation_id") == correlation_id,
    }


def run(timeout_seconds: int, json_out: Path, md_out: Path, course: str) -> int:
    from django.core.management import call_command

    call_command("migrate", interactive=False, verbosity=0)

    server, port = start_server()
    machine_id = f"gate5-{uuid.uuid4().hex}"
    dedup_key = f"gate5-{uuid.uuid4().hex}"
    correlation_id = uuid.uuid4().hex
    assignment_id = "GATE5-VIS-VERIFY"
    bvid = "BV1GATE5XY01"  # BV + 10 位合法字符
    part = 1
    event_body = {
        "event_type": "video_error",
        "student_id": "gate5-verify-student",
        "machine_id": machine_id,
        "assignment_id": assignment_id,
        "app_version": "0.13.0",
        "payload": {
            "course": course,
            "bvid": bvid,
            "p": part,
            "failure_reason": "video_unavailable",
        },
        "dedup_key": dedup_key,
        "correlation_id": correlation_id,
        "client_event_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }

    evidence: dict = {
        "task": "SC-34 Gate 5 看板可见性",
        "ran_at": _utcnow_iso(),
        "base_url": f"http://127.0.0.1:{port}",
        "request": {
            "method": "POST",
            "url": f"http://127.0.0.1:{port}/api/telemetry/events/",
            "headers": {
                "Content-Type": "application/json",
                # 令牌脱敏：只留前 4 位可辨识前缀。
                "Authorization": f"Bearer {TELEMETRY_TOKEN[:4]}***（运行时随机生成，全文不入证据）",
            },
            "body": event_body,
        },
        "delivery": {},
        "visibility": {},
        "conclusion": {},
    }

    print(f"[gate5] 本地 HTTP 服务已启动: http://127.0.0.1:{port}")
    sent_at = _utcnow_iso()
    t0 = time.monotonic()
    status, resp_text = http_post_events(port, event_body)
    print(f"[gate5] POST /api/telemetry/events/ -> {status} {resp_text[:200]}")
    evidence["delivery"] = {
        "sent_at": sent_at,
        "http_status": status,
        "response_body": resp_text,
        "dedup_key": dedup_key,
        "correlation_id": correlation_id,
    }
    if status != 200:
        evidence["conclusion"] = {
            "api_service_layer": "FAIL",
            "reason": f"投递失败 HTTP {status}",
            "teacher_browser_gui": "BLOCKED",
        }
        _write_evidence(evidence, json_out, md_out)
        print(f"[gate5] FAIL: 投递失败 HTTP {status}")
        return 1

    # 轮询服务端可见（看板 ORM 数据源 + H2 聚合）。
    deadline = t0 + timeout_seconds
    poll_count = 0
    while True:
        poll_count += 1
        found = check_visibility(dedup_key, assignment_id, bvid, part)
        if found.get("visible") and found.get("repair_queue_hit"):
            route = check_teacher_route(found.get("correlation_id") or correlation_id)
            elapsed = time.monotonic() - t0
            first_visible_at = _utcnow_iso()
            print(f"[gate5] 事件服务端可见（含 H2 聚合命中）: {dedup_key} 耗时 {elapsed:.3f}s")
            evidence["visibility"] = {
                "method": "HTTP 投递 + ORM/H2 聚合 + 教师只读路由 test client",
                "poll_count": poll_count,
                "first_visible_at": first_visible_at,
                "elapsed_seconds": round(elapsed, 3),
                **found,
                "teacher_route": route,
            }
            evidence["conclusion"] = {
                "api_service_layer": "PASS",
                "teacher_api_route": "PASS" if route["status_code"] == 200 and route["event_found"] else "FAIL",
                "detail": (
                    "事件经真实 HTTP API 投递并入库；ClientEvent、H2 聚合与教师只读路由"
                    "均可取到该事件"
                ),
                "teacher_browser_gui": "BLOCKED",
                "blocked_reason": (
                    "教师只读路由已入库，但仍缺真实浏览器登录/页面渲染/点击链路；"
                    "本脚本使用 Django test client force_login，不等于浏览器 GUI 冒烟。"
                ),
            }
            _write_evidence(evidence, json_out, md_out)
            print(f"[gate5] PASS (API/service + teacher API route)，耗时 {elapsed:.3f}s；GUI BLOCKED")
            return 0 if route["status_code"] == 200 and route["event_found"] else 1
        if time.monotonic() >= deadline:
            elapsed = time.monotonic() - t0
            print(f"[gate5] FAIL: 超时 {timeout_seconds}s，事件不可见")
            evidence["visibility"] = {
                "method": "ORM 轮询 ClientEvent + dashboard.repair_queue.build_repair_queue",
                "poll_count": poll_count,
                "timeout_seconds": timeout_seconds,
                "elapsed_seconds": round(elapsed, 3),
                "last_check": found,
            }
            evidence["conclusion"] = {
                "api_service_layer": "FAIL",
                "reason": f"{timeout_seconds}s 内事件未在服务端可见",
                "teacher_browser_gui": "BLOCKED",
            }
            _write_evidence(evidence, json_out, md_out)
            return 1
        time.sleep(0.5)


def _write_evidence(evidence: dict, json_out: Path, md_out: Path) -> None:
    json_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8"
    )
    md_out.parent.mkdir(parents=True, exist_ok=True)
    c = evidence["conclusion"]
    d = evidence.get("delivery", {})
    v = evidence.get("visibility", {})
    lines = [
        "# SC-34 Gate 5：看板可见性端到端验证证据（2026-12-01）",
        "",
        f"- 运行时间：{evidence['ran_at']}",
        f"- 服务：本地真实 Django WSGI HTTP（{evidence['base_url']}，CI 同款测试环境变量，库为临时目录）",
        "",
        "## 请求",
        "",
        f"- `{evidence['request']['method']} {evidence['request']['url']}`",
        f"- 认证：`{evidence['request']['headers']['Authorization']}`",
        f"- 请求体（脱敏，均为验证专用合成值）：`{json.dumps(evidence['request']['body'], ensure_ascii=False)}`",
        "",
        "## 投递",
        "",
        f"- 投递时间：{d.get('sent_at')}",
        f"- HTTP 状态：{d.get('http_status')}",
        f"- 响应体：`{d.get('response_body')}`",
        f"- dedup_key：`{d.get('dedup_key')}`",
        f"- correlation_id：`{d.get('correlation_id')}`",
        "",
        "## 可见性",
        "",
        f"- 验证方式：{v.get('method')}",
        f"- 首次可见时间：{v.get('first_visible_at')}",
        f"- 耗时：{v.get('elapsed_seconds')} 秒（轮询 {v.get('poll_count')} 次）",
        f"- fingerprint：`{(v.get('fingerprint') or '-')}`",
        f"- H2 聚合 group_id：`{(v.get('expected_group_id') or '-')}`，命中：{v.get('repair_queue_hit')}",
        "",
        "## 结论",
        "",
        f"- API/service 层：**{c.get('api_service_layer')}**",
        f"- 教师浏览器真链路：**BLOCKED** — {c.get('blocked_reason', '')}",
        "",
    ]
    md_out.write_text("\n".join(lines), encoding="utf-8")
    print(f"[gate5] 证据已写入: {json_out}")
    print(f"[gate5] 证据已写入: {md_out}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="dashboard_visibility.py",
        description="SC-34 Gate 5：telemetry API 投递 → 入库 → 看板/服务端可见 的本地端到端验证（≤300 秒）",
    )
    parser.add_argument("--timeout", type=int, default=300, help="可见性轮询超时秒数（默认 300）")
    parser.add_argument("--course", default="验证课程-GATE5", help="事件 payload.course（默认验证课程）")
    parser.add_argument("--json-out", type=Path, default=DEFAULT_JSON_OUT, help="证据 JSON 输出路径")
    parser.add_argument("--md-out", type=Path, default=DEFAULT_MD_OUT, help="证据 Markdown 输出路径")
    args = parser.parse_args(argv)
    try:
        return run(args.timeout, args.json_out, args.md_out, args.course)
    except Exception as exc:  # noqa: BLE001
        print(f"[gate5] ERROR: {exc!r}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
