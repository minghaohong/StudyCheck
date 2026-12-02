"""P0-1 dy_q 过期校验 + P0-2 播放失败自动换链 + P1 WinError 5 / 本地缺失提示 + P2 自愈审计日志。

2026-11-29 播放卡顿修复（利佳瑜报告）：
- 265 个会话里 195 个创建时直链已过期、单条链接最多复用 15 次；
  根因是缓存的抖音直链过期后仍被拿去播放。
- 观看时长自愈回写曾报 WinError 5（.repair.tmp -> learning_progress.json）。
- P041 6774 秒补录缺少播放会话支撑，且无审计日志可查。

覆盖：
- dy_q 解析 / 过期判定（含 5 分钟安全余量、无 dy_q 不误杀）；
- resolve_fresh_stream_url（新链不同、未过期才返回）；
- /video 播放前校验：过期直链重解析后用新链并写回记录，重解析失败不拿过期链接去播；
- 后台解析到已过期直链不入库；
- 播放页 error 自动重试（3 次）与本地缺失横幅的渲染标记；
- open_player / build_page_context 的 local_file_missing 透传；
- _write_json_atomic：唯一临时名 + replace 退避重试 + 清理不掩盖错误；
- 自愈回写审计日志（操作人、来源、前后值、依据）。
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
from pathlib import Path

import pytest

from services import douyin_online


# ---------------------------------------------------------------------------
# P0-1：dy_q 解析与过期判定
# ---------------------------------------------------------------------------
def test_stream_url_expiry_parses_dy_q() -> None:
    now = int(time.time())
    url = f"https://cdn.example/v.mp4?dy_q={now + 3600}&x=1"
    assert douyin_online.stream_url_expiry(url) == float(now + 3600)


def test_stream_url_expiry_missing_dy_q_returns_none() -> None:
    assert douyin_online.stream_url_expiry("https://cdn.example/v.mp4?x=1") is None
    assert douyin_online.stream_url_expiry("https://cdn.example/v.mp4") is None
    assert douyin_online.stream_url_expiry("") is None


def test_is_stream_url_expired_cases() -> None:
    now = time.time()
    expired = f"https://cdn.example/v.mp4?dy_q={int(now - 60)}"
    assert douyin_online.is_stream_url_expired(expired, now=now) is True
    # 5 分钟安全余量内过期也算过期（播到一半会断）。
    soon = f"https://cdn.example/v.mp4?dy_q={int(now + 120)}"
    assert douyin_online.is_stream_url_expired(soon, now=now) is True
    fresh = f"https://cdn.example/v.mp4?dy_q={int(now + 3600)}"
    assert douyin_online.is_stream_url_expired(fresh, now=now) is False
    # 没有 dy_q 无法判断，按未过期（不误杀非抖音 CDN 链接）。
    assert douyin_online.is_stream_url_expired("https://cdn.example/v.mp4", now=now) is False


def test_resolve_fresh_stream_url_returns_only_fresh(monkeypatch) -> None:
    now = int(time.time())
    old_url = f"https://cdn.example/old.mp4?dy_q={now - 60}"
    fresh_url = f"https://cdn.example/new.mp4?dy_q={now + 3600}"
    monkeypatch.setattr(
        douyin_online,
        "resolve_online_stream",
        lambda url: {"ok": True, "stream_url": fresh_url, "source": "official_page"},
    )
    assert douyin_online.resolve_fresh_stream_url("https://www.douyin.com/video/1", old_url) == fresh_url


def test_resolve_fresh_stream_url_rejects_same_url(monkeypatch) -> None:
    now = int(time.time())
    old_url = f"https://cdn.example/old.mp4?dy_q={now - 60}"
    monkeypatch.setattr(
        douyin_online,
        "resolve_online_stream",
        lambda url: {"ok": True, "stream_url": old_url, "source": "official_page"},
    )
    assert douyin_online.resolve_fresh_stream_url("https://www.douyin.com/video/1", old_url) == ""


def test_resolve_fresh_stream_url_rejects_expired_new_url(monkeypatch) -> None:
    now = int(time.time())
    old_url = f"https://cdn.example/old.mp4?dy_q={now - 60}"
    stale_new = f"https://cdn.example/new.mp4?dy_q={now - 10}"
    monkeypatch.setattr(
        douyin_online,
        "resolve_online_stream",
        lambda url: {"ok": True, "stream_url": stale_new, "source": "official_page"},
    )
    assert douyin_online.resolve_fresh_stream_url("https://www.douyin.com/video/1", old_url) == ""


def test_resolve_fresh_stream_url_empty_source() -> None:
    assert douyin_online.resolve_fresh_stream_url("", "https://cdn.example/old.mp4") == ""


# ---------------------------------------------------------------------------
# P0-1：后台解析到已过期直链不入库
# ---------------------------------------------------------------------------
def test_background_resolve_does_not_store_expired_url(tmp_path, monkeypatch) -> None:
    from desktop.playback_controller import PlaybackController

    now = int(time.time())
    expired_url = f"https://cdn.example/stale.mp4?dy_q={now - 60}"
    monkeypatch.setattr(
        douyin_online,
        "resolve_online_stream",
        lambda url, timeout=15: {"ok": True, "stream_url": expired_url, "source": "official_page"},
    )
    controller = PlaybackController(
        sessions_path=tmp_path / "sessions.json",
        log_callback=lambda _: None,
        run_on_ui=lambda f, *a: f(*a),
        refresh_learning_list=lambda: None,
    )
    token = "tok-expired-resolve"
    record = {
        "markdown_path": str(tmp_path / "lesson.md"),
        "video_id": "P001",
        "source_url": "https://www.douyin.com/video/1",
        "stream_resolving": True,
    }
    controller.tokens[token] = record
    controller._resolve_online_stream_in_background(token, "https://www.douyin.com/video/1")
    assert "online_stream_url" not in record, "已过期的直链不应入库"
    assert record.get("stream_resolving") is False
    assert record.get("stream_source") == "missing_local_file"


def test_background_resolve_stores_fresh_url(tmp_path, monkeypatch) -> None:
    from desktop.playback_controller import PlaybackController

    now = int(time.time())
    fresh_url = f"https://cdn.example/fresh.mp4?dy_q={now + 3600}"
    monkeypatch.setattr(
        douyin_online,
        "resolve_online_stream",
        lambda url, timeout=15: {"ok": True, "stream_url": fresh_url, "source": "official_page"},
    )
    controller = PlaybackController(
        sessions_path=tmp_path / "sessions.json",
        log_callback=lambda _: None,
        run_on_ui=lambda f, *a: f(*a),
        refresh_learning_list=lambda: None,
    )
    token = "tok-fresh-resolve"
    record = {
        "markdown_path": str(tmp_path / "lesson.md"),
        "video_id": "P001",
        "source_url": "https://www.douyin.com/video/1",
        "stream_resolving": True,
    }
    controller.tokens[token] = record
    controller._resolve_online_stream_in_background(token, "https://www.douyin.com/video/1")
    assert record.get("online_stream_url") == fresh_url
    assert record.get("stream_resolving") is False


# ---------------------------------------------------------------------------
# P0-1：/video 播放前校验（真起本地 HTTP 服务）
# ---------------------------------------------------------------------------
class _FakeResponse:
    def __init__(self, status: int = 200, body: bytes = b"", headers: dict | None = None) -> None:
        self.status = status
        self._body = body
        self.headers = headers or {}
        self._pos = 0

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            size = len(self._body) - self._pos
        chunk = self._body[self._pos : self._pos + size]
        self._pos += len(chunk)
        return chunk

    def close(self) -> None:
        pass


class _FakeOpener:
    def __init__(self, actions) -> None:
        self.actions = list(actions)
        self.requests: list[str] = []

    def open(self, request, timeout=None):
        self.requests.append(request.full_url)
        action = self.actions.pop(0)
        if isinstance(action, Exception):
            raise action
        return action


def _start_video_server(record: dict):
    from services import playback_http_service

    callbacks = playback_http_service.PlaybackCallbacks(
        record_for_token=lambda token: record if token == "tok-video" else None,
        expired_message=lambda: "播放页已过期。",
        render_player=lambda token, rec: "<html></html>",
        refresh_learning_list=lambda: None,
        log=lambda message: None,
        save_homework=lambda rec, payload: {},
        upload_attachment=lambda rec, payload: {},
        delete_attachment=lambda rec, payload: {},
        record_progress=lambda rec, payload: {"ok": True},
        complete_video=lambda rec, payload: {"ok": True},
        request_resubmit=lambda rec, payload: {},
        resubmit_status=lambda rec: {},
        save_sessions=lambda: None,
    )
    return playback_http_service.start_server(callbacks)


def _http_get(url: str):
    import urllib.request

    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def test_video_endpoint_refreshes_expired_url(monkeypatch, tmp_path) -> None:
    now = int(time.time())
    old_url = f"https://cdn.example/old.mp4?dy_q={now - 60}"
    fresh_url = f"https://cdn.example/new.mp4?dy_q={now + 3600}"
    record = {
        "markdown_path": str(tmp_path / "lesson.md"),
        "video_id": "P001",
        "online_stream_url": old_url,
        "source_url": "https://www.douyin.com/video/1",
        "stream_source": "official_page",
    }
    monkeypatch.setattr(
        douyin_online,
        "resolve_online_stream",
        lambda url: {"ok": True, "stream_url": fresh_url, "source": "official_page"},
    )
    resp = _FakeResponse(
        status=200, body=b"NEWBYTES",
        headers={"Content-Type": "video/mp4", "Content-Length": "8"},
    )
    opener = _FakeOpener([resp])
    monkeypatch.setattr(douyin_online, "_DIRECT_OPENER", opener)
    server, thread, server_url = _start_video_server(record)
    try:
        status, body = _http_get(f"{server_url}/video?token=tok-video")
    finally:
        server.shutdown()
        server.server_close()
    assert status == 200, body
    assert body == b"NEWBYTES"
    # 用的是新直链，不是过期那条；记录也被写回新直链。
    assert opener.requests == [fresh_url]
    assert record.get("online_stream_url") == fresh_url
    assert record.get("stream_source") == "refreshed_stream"


def test_video_endpoint_refresh_failure_does_not_serve_expired(monkeypatch, tmp_path) -> None:
    now = int(time.time())
    old_url = f"https://cdn.example/old.mp4?dy_q={now - 60}"
    record = {
        "markdown_path": str(tmp_path / "lesson.md"),
        "video_id": "P001",
        "online_stream_url": old_url,
        "source_url": "https://www.douyin.com/video/1",
        "stream_source": "official_page",
    }
    monkeypatch.setattr(douyin_online, "resolve_online_stream", lambda url: {"ok": False})
    opener = _FakeOpener([])
    monkeypatch.setattr(douyin_online, "_DIRECT_OPENER", opener)
    server, thread, server_url = _start_video_server(record)
    try:
        status, body = _http_get(f"{server_url}/video?token=tok-video")
    finally:
        server.shutdown()
        server.server_close()
    assert status == 502, body
    # 重解析失败时绝不能拿过期链接去播（opener 一次都没被调）。
    assert opener.requests == []
    assert record.get("online_stream_url") == old_url


# ---------------------------------------------------------------------------
# P0-2 / P1：播放页渲染标记（error 自动重试、本地缺失横幅）
# ---------------------------------------------------------------------------
def _rendered_page_and_script():
    from services.playback_page_service import render_player_page

    inputs = json.loads(
        (Path(__file__).parent / "js" / "fixtures" / "render_inputs.json").read_text(
            encoding="utf-8"
        )
    )
    page = render_player_page(inputs)
    match = re.search(r"<script[^>]*>(.*?)</script>", page, re.S)
    assert match, "渲染结果里没有 script"
    return page, match.group(1)


def test_error_auto_retry_markers() -> None:
    _, script = _rendered_page_and_script()
    assert "errorRetryCount" in script
    assert "ERROR_RETRY_MAX" in script
    assert "正在自动重试" in script
    # error 处理器里自动重试走 retryVideoPlayback（重新 load，服务端重解析）。
    assert "retryVideoPlayback()" in script


def test_local_missing_banner_markers() -> None:
    page, script = _rendered_page_and_script()
    assert 'id="localMissingBanner"' in page
    assert "本地视频未下载，当前为在线播放" in page
    assert "localFileMissing" in script
    assert "updateLocalMissingBanner" in script


# ---------------------------------------------------------------------------
# P1：open_player / build_page_context 的 local_file_missing 透传
# ---------------------------------------------------------------------------
def test_open_player_marks_local_file_missing(tmp_path, monkeypatch) -> None:
    from desktop.playback_controller import PlaybackController
    from services import video_service

    controller = PlaybackController(
        sessions_path=tmp_path / "sessions.json",
        log_callback=lambda _: None,
        run_on_ui=lambda f, *a: f(*a),
        refresh_learning_list=lambda: None,
    )
    monkeypatch.setattr(video_service, "is_douyin_url", lambda url: True)
    monkeypatch.setattr(
        "desktop.playback_controller.duration_backfill.ensure_item_duration",
        lambda *a, **k: 0,
    )
    # 后台解析线程不要真的联网；规则同步不要读真实配置。
    monkeypatch.setattr(
        douyin_online, "resolve_online_stream", lambda url, timeout=15: {"ok": False}
    )
    monkeypatch.setattr(
        "desktop.playback_controller.assignment_sync.cached_rule_for_assignment",
        lambda name: {},
    )
    item = {"id": "P001", "title": "测试视频", "url": "https://www.douyin.com/video/1"}
    url = controller.open_player(
        tmp_path / "lesson.md", item, video_path=None, open_browser=False
    )
    assert url.startswith("http://127.0.0.1:")
    record = controller.sessions.record_for_token(url.split("token=")[-1])
    assert record is not None
    assert record.get("local_file_missing") is True
    assert record.get("needs_download") is True


def test_build_page_context_passes_local_file_missing(tmp_path, monkeypatch) -> None:
    from workflows import playback_page

    monkeypatch.setattr(
        "workflows.playback_page.learning_progress.load_video_homework",
        lambda *a, **k: {},
    )
    monkeypatch.setattr(
        "workflows.playback_page.course_view.get_learning_course",
        lambda *a, **k: {"items": []},
    )
    monkeypatch.setattr(
        "workflows.playback_page.runtime_context.load_task_config",
        lambda *a, **k: {},
    )
    # 其余 progress_store / 字段解析不碰真实文件。
    monkeypatch.setattr(
        "workflows.playback_page.progress_store.watch_summary", lambda *a, **k: {}
    )
    monkeypatch.setattr(
        "workflows.playback_page.progress_store.homework_output_files",
        lambda *a, **k: {"json": "homework.json", "markdown": "homework.md"},
    )
    monkeypatch.setattr(
        "workflows.playback_page.progress_store.homework_fields", lambda *a, **k: []
    )
    monkeypatch.setattr(
        "workflows.playback_page.homework_field_scope.fields_for_video",
        lambda *a, **k: [],
    )
    record = {
        "markdown_path": str(tmp_path / "lesson.md"),
        "video_id": "P001",
        "title": "测试视频",
        "session_id": "s1",
        "local_file_missing": True,
        "needs_download": False,
    }
    page = playback_page.build_page_context("tok-x", record)
    assert page.get("local_file_missing") == "true"
    record2 = dict(record, local_file_missing=False)
    page2 = playback_page.build_page_context("tok-x", record2)
    assert page2.get("local_file_missing") == "false"


# ---------------------------------------------------------------------------
# P1：_write_json_atomic（唯一临时名 + replace 退避重试 + 清理不掩盖错误）
# ---------------------------------------------------------------------------
def test_write_json_atomic_roundtrip(tmp_path) -> None:
    from learning import repair_durations

    target = tmp_path / "learning_progress.json"
    repair_durations._write_json_atomic(target, {"a": 1})
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 1}
    repair_durations._write_json_atomic(target, {"a": 2})
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 2}
    # 临时文件不残留。
    assert list(tmp_path.glob("*.repair.tmp")) == []


def test_write_json_atomic_retries_locked_replace(tmp_path, monkeypatch) -> None:
    from learning import repair_durations

    target = tmp_path / "learning_progress.json"
    target.write_text(json.dumps({"a": 0}), encoding="utf-8")
    calls = {"n": 0}
    real_replace = Path.replace

    def _flaky_replace(self, other):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise PermissionError(13, "Permission denied")
        return real_replace(self, other)

    monkeypatch.setattr(Path, "replace", _flaky_replace)
    repair_durations._write_json_atomic(target, {"a": 3})
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 3}
    assert calls["n"] == 3, "前两次 WinError 5 应重试、第三次成功"


def test_write_json_atomic_replace_always_locked_raises(tmp_path, monkeypatch) -> None:
    from learning import repair_durations

    target = tmp_path / "learning_progress.json"
    target.write_text(json.dumps({"a": 0}), encoding="utf-8")

    def _always_locked(self, other):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "replace", _always_locked)
    with pytest.raises(PermissionError):
        repair_durations._write_json_atomic(target, {"a": 4})
    # 原文件不动（原子性：失败不丢旧数据）。
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 0}


# ---------------------------------------------------------------------------
# P2：自愈回写审计日志
# ---------------------------------------------------------------------------
def _sample_progress(tmp_path: Path) -> Path:
    progress = {
        "courses": {
            "course-1": {
                "items": {
                    "P041": {
                        "url": "https://www.douyin.com/video/41",
                        "title": "P041 测试",
                        "watch_sessions": {
                            "s1": {
                                "duration_seconds": 1200,
                                "max_position_seconds": 701,
                                "last_position_seconds": 701,
                                "watched_seconds": 100,
                            }
                        },
                        "watch_summary": {},
                    }
                }
            }
        }
    }
    path = tmp_path / "learning_progress.json"
    path.write_text(json.dumps(progress, ensure_ascii=False), encoding="utf-8")
    return path


def test_patch_progress_file_writes_audit_log(tmp_path, monkeypatch) -> None:
    from learning import repair_durations
    from storage import path_context

    progress_path = _sample_progress(tmp_path)
    # 审计日志落到隔离的 user_data/logs（playback_suite conftest 已隔离）。
    report = {
        "revision": 1,
        "courses": [
            {
                "course_key": "course-1",
                "changes": [
                    {
                        "video_id": "P041",
                        "title": "P041 测试",
                        "url": "https://www.douyin.com/video/41",
                        "declared_seconds": 41,
                        "sessions": [
                            {
                                "session_id": "s1",
                                "supervision_mode": "",
                                "before": {
                                    "duration_seconds": 1200,
                                    "max_position_seconds": 701,
                                    "last_position_seconds": 701,
                                },
                                "after": {
                                    "duration_seconds": 41,
                                    "max_position_seconds": 41,
                                    "last_position_seconds": 41,
                                },
                            }
                        ],
                        "summary_before": {},
                        "summary_after": {},
                    }
                ],
            }
        ],
    }
    result = repair_durations.patch_progress_file(progress_path, report)
    assert result["ok"] is True
    assert result["patched_items"] == 1
    # 磁盘值已修。
    payload = json.loads(progress_path.read_text(encoding="utf-8"))
    session = payload["courses"]["course-1"]["items"]["P041"]["watch_sessions"]["s1"]
    assert session["duration_seconds"] == 41
    assert session["max_position_seconds"] == 41
    # 审计日志有记录：前后值、依据、操作人、来源齐全。
    audit_path = Path(path_context.LOGS_DIR) / repair_durations.AUDIT_LOG_NAME
    assert audit_path.exists(), "自愈回写后应产生审计日志"
    entries = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert entries, "审计日志为空"
    duration_entries = [e for e in entries if e.get("field") == "duration_seconds"]
    assert duration_entries, "审计日志里没有 duration_seconds 的变更记录"
    entry = duration_entries[0]
    assert entry["before"] == 1200
    assert entry["after"] == 41
    assert entry["basis"]["declared_seconds"] == 41
    assert entry["video_id"] == "P041"
    assert entry["session_id"] == "s1"
    assert entry["source"] == "repair_durations.patch_progress_file"
    assert entry["operator"]
    assert entry["ts"]
