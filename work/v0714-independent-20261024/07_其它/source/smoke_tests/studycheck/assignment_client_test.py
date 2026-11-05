"""桌面端 assignment_client / assignment_sync 的本地循环端到端测试。

覆盖：拉取规则并带 task_version/rubric_version 落缓存、离线读取缓存版本、
未知字段透传、404/坏 JSON 的可读错误、以及 sync 在断网时降级到缓存。
"""

from __future__ import annotations

import json
import hashlib
import threading
from types import SimpleNamespace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

import pytest

from learning.assignment_client import (
    AssignmentCacheMissing,
    AssignmentClient,
    AssignmentClientError,
)
from workflows import assignment_sync
from workflows import runtime_context


ASSIGNMENT = {
    "assignment_id": "A-demo1",
    "title": "光学设计",
    "school_name": "示例学校",
    "audience": "一班",
    "task_version": 2,
    "rubric_version": "v2",
    "instructions": "看视频后提交",
    "required_videos": ["v1", "v2"],
    "min_learning_seconds": 900,
    "fields_schema": {"title": "作业标题"},
    "rubric": {"criteria": "完整度"},
    "future_field": "被旧客户端忽略",  # 向后兼容：未知字段
    "opens_at": None,
    "deadline_at": None,
    "status": "published",
    "source_filename": "cloud-task.md",
    "source_markdown": "# 云端课程\n\n请完成今天的学习任务。\n",
    "source_sha256": hashlib.sha256("# 云端课程\n\n请完成今天的学习任务。\n".encode("utf-8")).hexdigest(),
    "priority": 100,
    "priority_label": "紧急",
}


def test_default_assignment_url_keeps_public_studycheck_api_prefix(monkeypatch):
    monkeypatch.setattr(
        runtime_context,
        "load_config",
        lambda: SimpleNamespace(backend_base_url="https://example.test/studycheck-api"),
    )

    assert assignment_sync.default_base_url() == "https://example.test/studycheck-api"


class _Handler(BaseHTTPRequestHandler):
    server_version = "FakeAssignmentAPI/1.0"

    def log_message(self, *args):  # silence
        return

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        if not query.get("student_id"):
            self._send(400, {"error": {"code": "missing_student_id", "message": "缺少 student_id 参数。"}})
            return
        path = parsed.path.rstrip("/")
        if path == "/api/assignments":
            self._send(200, {"student_id": "STD-1", "assignments": [ASSIGNMENT]})
            return
        if path == "/api/assignments/A-missing":
            self._send(404, {"error": {"code": "assignment_not_found", "message": "作业不存在。"}})
            return
        if path.startswith("/api/assignments/A-") and path.endswith("/versions/1"):
            snap = dict(ASSIGNMENT)
            snap["task_version"] = 1
            snap["instructions"] = "旧版要求"
            self._send(200, snap)
            return
        self._send(404, {"error": {"code": "assignment_not_found", "message": "作业不存在。"}})


@pytest.fixture
def local_api():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield base
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_fetch_and_cache_carries_version(local_api: str, tmp_path: Path):
    cache = tmp_path / "cache.json"
    client = AssignmentClient(local_api, "STD-1", cache_path=cache)

    payload = client.refresh_cache()
    assert payload["task_version"] == 2
    assert payload["rubric_version"] == "v2"
    assert payload["assignments"][0]["required_videos"] == ["v1", "v2"]
    # unknown forward-compat field is preserved untouched
    assert payload["assignments"][0]["future_field"] == "被旧客户端忽略"

    cached = client.read_cache()
    assert cached["task_version"] == 2
    assert cached["fetched_at"]


def test_offline_reads_cached_version(local_api: str, tmp_path: Path):
    cache = tmp_path / "cache.json"
    AssignmentClient(local_api, "STD-1", cache_path=cache).refresh_cache()

    # Dead endpoint: live fetch must fail with a readable error.
    offline = AssignmentClient("http://127.0.0.1:1", "STD-1", cache_path=cache, timeout=1.0)
    with pytest.raises(AssignmentClientError) as exc:
        offline.fetch_assignments()
    assert exc.value.code == "network"

    # But the local cache still tells us which version we are running.
    cached = offline.read_cache()
    assert cached["task_version"] == 2  # UI shows "缓存版本 v2"


def test_missing_assignment_id_is_readable_404(local_api: str):
    client = AssignmentClient(local_api, "STD-1")
    with pytest.raises(AssignmentClientError) as exc:
        client.fetch_assignment("A-missing")
    assert exc.value.status == 404
    assert exc.value.code == "assignment_not_found"


def test_history_version_snapshot(local_api: str):
    client = AssignmentClient(local_api, "STD-1")
    old = client.fetch_version("A-demo1", 1)
    assert old["task_version"] == 1
    assert old["instructions"] == "旧版要求"


def test_no_cache_raises_readable(tmp_path: Path):
    client = AssignmentClient("http://127.0.0.1:1", "STD-1", cache_path=tmp_path / "nope.json", timeout=1.0)
    with pytest.raises(AssignmentCacheMissing):
        client.read_cache()


def test_sync_degrades_to_cache(local_api: str, tmp_path: Path):
    cache = tmp_path / "cache.json"
    live = assignment_sync.refresh_assignment_rules(base_url=local_api, student_id="STD-1", cache_path=cache)
    assert live["ok"] is True
    assert live["source"] == "live"
    assert live["task_version"] == 2

    # Server gone but cache present -> degrade, still report the cached version.
    degraded = assignment_sync.refresh_assignment_rules(base_url="http://127.0.0.1:1", student_id="STD-1", cache_path=cache)
    assert degraded["ok"] is False
    assert degraded["source"] == "cache"
    assert degraded["task_version"] == 2

    # No server and no cache -> explicit none with a readable error.
    none = assignment_sync.refresh_assignment_rules(base_url="http://127.0.0.1:1", student_id="STD-1", cache_path=tmp_path / "fresh.json")
    assert none["source"] == "none"
    assert none["error"]


def test_backend_payload_to_verified_user_data_markdown(local_api: str, tmp_path: Path):
    """真实本地HTTP payload → 缓存 → 校验落盘 → 导入入口可读取。"""
    cache = tmp_path / "data" / "assignment_rules_cache.json"
    result = assignment_sync.refresh_assignment_rules(
        base_url=local_api, student_id="STD-1", cache_path=cache
    )
    delivery = assignment_sync.sync_assignment_documents(
        result["assignments"], imports_dir=tmp_path / "user_data" / "imports"
    )
    assert delivery["ok"] is True
    target = delivery["saved"][0]["path"]
    assert target.name == "cloud-task.md"
    assert target.read_text(encoding="utf-8") == ASSIGNMENT["source_markdown"]
    # 桌面选择入口使用的同一项基础约束：文件存在且为 Markdown。
    assert target.is_file() and target.suffix == ".md"
