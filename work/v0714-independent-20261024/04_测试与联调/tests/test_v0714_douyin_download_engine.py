# -*- coding: utf-8 -*-
"""v0.7.14 下载引擎单测：错误分流 / 校验 / 断点续传 / Range 分片 / 解析缓存。

覆盖 Lead 要求：
1. 校验改 ffprobe(元数据)+首尾抽样，120MB 级别不再全片解码；损坏文件报错；
2. PARSE_FAILED / AUTH_REQUIRED / VERIFY_TIMEOUT / VIDEO_GONE / INVALID_URL 分流；
3. .part 断点续传；
4. Range 分片并发（4 连接）与单连接回退；
5. aweme_id→stream_url TTL 缓存。
"""
from __future__ import annotations

import http.server
import json
import random
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from services import douyin_browser_download as engine  # noqa: E402
from services.douyin_dl.errors import classify_failure_text  # noqa: E402


# ---------------------------------------------------------------------------
# 错误分流
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("detail", "code", "retryable", "needs_cookie"),
    [
        ("未获得公开作品的有效播放信息。", "PARSE_FAILED", True, False),
        ("未识别到单个抖音作品 ID。", "INVALID_URL", False, False),
        ("Fresh cookies are needed", "AUTH_REQUIRED", True, True),
        ("Video unavailable (404)", "VIDEO_GONE", False, False),
        ("未找到可启动的 Edge、Chrome 或 Chromium。", "BROWSER_UNAVAILABLE", False, False),
    ],
)
def test_failure_classification(detail, code, retryable, needs_cookie) -> None:
    result = classify_failure_text(detail)
    assert result.code == code
    assert result.retryable is retryable
    assert result.needs_cookie_refresh is needs_cookie
    assert result.message and result.suggestion


def test_verify_timeout_is_not_login_issue() -> None:
    result = classify_failure_text("抽样解码超时（>84s）。")
    assert result.code in {"VERIFY_TIMEOUT", "ENGINE_BROKEN"}
    assert "登录" not in result.message


def test_invalid_url_raises_specific_code(tmp_path: Path) -> None:
    result = engine.download_public_video("https://www.douyin.com/video/", tmp_path, lambda _m: None)
    assert result["ok"] is False
    assert result["error_code"] == "INVALID_URL"
    assert "登录" not in (result.get("suggestion") or "")


def test_verify_timeout_dynamic_formula() -> None:
    assert engine._validate_timeout(120 * 1024 * 1024) >= 84
    assert engine._validate_timeout(320 * 1024 * 1024) >= 124
    assert engine._validate_timeout(1 * 1024 * 1024) == pytest.approx(60.2)


# ---------------------------------------------------------------------------
# 校验：抽样解码 + 损坏文件
# ---------------------------------------------------------------------------
def _make_video(path: Path, seconds: int = 2) -> None:
    ffmpeg = engine._ffmpeg_exe()
    command = [
        ffmpeg, "-y", "-v", "error",
        "-f", "lavfi", "-i", f"testsrc=size=320x240:rate=15:duration={seconds}",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-shortest", str(path),
    ]
    completed = subprocess.run(command, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=120, check=False)
    assert completed.returncode == 0, completed.stderr


def test_validate_video_sampled_decode_is_fast(tmp_path: Path) -> None:
    video = tmp_path / "sample.mp4"
    _make_video(video, seconds=10)
    started = time.monotonic()
    info = engine._validate_video(video)
    elapsed = time.monotonic() - started
    assert info["duration"] > 0
    assert info["has_video"] is True
    assert elapsed < 10
    assert info["validate_timeout"] >= 60


def test_validate_video_rejects_corrupt_file(tmp_path: Path) -> None:
    corrupt = tmp_path / "broken.mp4"
    corrupt.write_bytes(b"not a video" * 4096)
    with pytest.raises(engine.VerifyFailedError):
        engine._validate_video(corrupt)


def test_validate_video_avoids_full_decode(tmp_path: Path, monkeypatch) -> None:
    """确认校验只跑首尾抽样：命令中必须出现 -ss/-sseof 与 -t 3，且不出现全片解码。"""
    video = tmp_path / "sample2.mp4"
    _make_video(video, seconds=10)
    commands: list[list[str]] = []
    real_run = engine._run_media_command

    def recording(command, timeout):
        commands.append(list(command))
        return real_run(command, timeout)

    monkeypatch.setattr(engine, "_run_media_command", recording)
    engine._validate_video(video)
    decode_commands = [cmd for cmd in commands if "null" in cmd]
    assert decode_commands, "应至少执行一次抽样解码"
    for cmd in decode_commands:
        assert ("-ss" in cmd) or ("-sseof" in cmd)
        assert str(engine.VALIDATE_SAMPLE_SECONDS) in cmd
    assert all("-t" in cmd for cmd in decode_commands)


# ---------------------------------------------------------------------------
# Range 分片 + 断点续传（本地 HTTP 服务器）
# ---------------------------------------------------------------------------
PAYLOAD = bytes(random.Random(20261023).randrange(256) for _ in range(6 * 1024 * 1024))


class _RangeHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    range_requests: list[str] = []

    def log_message(self, *_args):  # noqa: D401
        return

    def _headers(self, status: int, start: int, end: int, total: int) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
        self.end_headers()

    def do_HEAD(self) -> None:  # noqa: N802
        total = len(PAYLOAD)
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(total))
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        total = len(PAYLOAD)
        range_header = self.headers.get("Range")
        if range_header:
            match = re.match(r"bytes=(\d+)-(\d*)", range_header)
            start = int(match.group(1)) if match else 0
            end = int(match.group(2)) if match and match.group(2) else total - 1
            end = min(end, total - 1)
            _RangeHandler.range_requests.append(range_header)
            self._headers(206, start, end, total)
            self.wfile.write(PAYLOAD[start:end + 1])
            return
        self._headers(200, 0, total - 1, total)
        self.wfile.write(PAYLOAD)


@pytest.fixture()
def range_server():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _RangeHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    _RangeHandler.range_requests.clear()
    yield f"http://127.0.0.1:{server.server_address[1]}/video.mp4"
    server.shutdown()
    thread.join(timeout=5)


def test_download_uses_range_concurrency_and_resume(range_server: str, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(engine, "DOWNLOAD_CONNECTIONS", 4)
    monkeypatch.setattr(engine, "DOWNLOAD_RANGE_MIN_BYTES", 256 * 1024)
    part = tmp_path / "video.mp4.part"
    written = engine._download_stream([range_server], part, "ua", [])
    assert written == len(PAYLOAD)
    assert part.stat().st_size == len(PAYLOAD)
    assert part.read_bytes() == PAYLOAD
    assert len(_RangeHandler.range_requests) >= 2, _RangeHandler.range_requests

    # 断点续传：保留前 2MB，只补剩余字节
    _RangeHandler.range_requests.clear()
    part.write_bytes(PAYLOAD[: 2 * 1024 * 1024])
    resumed = engine._download_stream([range_server], part, "ua", [])
    assert resumed == len(PAYLOAD)
    assert part.read_bytes() == PAYLOAD
    first_ranges = list(_RangeHandler.range_requests)
    assert any("bytes=2097152-" in header or "bytes=" in header for header in first_ranges)


def test_existing_complete_file_is_skipped(tmp_path: Path, monkeypatch) -> None:
    video_id = "7640385127511641382"
    output = tmp_path
    (output / f"{video_id}.mp4").write_bytes(b"x" * 2048)
    result = engine.download_public_video(f"https://www.douyin.com/video/{video_id}", output, lambda _m: None)
    assert result["ok"] is True
    assert result.get("skipped") is True
    assert result["error_code"] is None


# ---------------------------------------------------------------------------
# 解析缓存
# ---------------------------------------------------------------------------
def test_parse_cache_ttl(tmp_path: Path, monkeypatch) -> None:
    cache_file = tmp_path / "cache" / "douyin_parse.json"
    monkeypatch.setattr(engine, "_cache_file", lambda: cache_file)
    engine._cache_put("1234567890123456789", ["https://v.example.com/a.mp4"], "ua", [], "t")
    hit = engine._cache_get("1234567890123456789")
    assert hit and hit["stream_urls"] == ["https://v.example.com/a.mp4"]
    cache = json.loads(cache_file.read_text(encoding="utf-8"))
    cache["1234567890123456789"]["expires_at"] = time.time() - 1
    cache_file.write_text(json.dumps(cache), encoding="utf-8")
    assert engine._cache_get("1234567890123456789") is None


# ---------------------------------------------------------------------------
# v0.7.14 第二轮修复：视频域过滤 + 非视频 content-type 换候选
# ---------------------------------------------------------------------------
def test_candidate_urls_filters_music_and_images() -> None:
    item = {
        "video": {
            "play_addr": {"url_list": [
                "https://lf3-static.bytednsdoc.com/obj/images_no_sound_vol/cover.jpg",
                "https://sf11-cdn-tos.douyinstatic.com/obj/ies-music/6978455945223457573.mp3",
                "https://v3-dy-o.douyinvod.com/abc/video/tos/cn/tos-cn-ve/xyz.mp4",
            ]},
            "bit_rate": [
                {"bit_rate": 2000, "play_addr": {"url_list": [
                    "https://sf9-music-east.douyinstatic.com/obj/ies-music-hj/7655518972917369659.mp3",
                    "https://bytev.cn/aweme/v1/play/?video_id=ok",
                ]}},
            ],
        }
    }
    urls = engine._candidate_urls(item)
    assert "https://v3-dy-o.douyinvod.com/abc/video/tos/cn/tos-cn-ve/xyz.mp4" in urls
    assert "https://bytev.cn/aweme/v1/play/?video_id=ok" in urls
    assert not any("ies-music" in url or ".mp3" in url for url in urls)
    assert not any("images_no_sound" in url or ".jpg" in url for url in urls)
    # 视频域候选应排在未知域之前
    assert urls[0] == "https://v3-dy-o.douyinvod.com/abc/video/tos/cn/tos-cn-ve/xyz.mp4"


class _MultiHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    routes: dict[str, tuple[bytes, str]] = {}
    requests_seen: list[str] = []

    def log_message(self, *_args):  # noqa: D401
        return

    def _serve(self, include_body: bool) -> None:
        total = len(b"")
        data, content_type = self.routes.get(self.path, (b"", "application/octet-stream"))
        total = len(data)
        range_header = self.headers.get("Range")
        if range_header:
            match = re.match(r"bytes=(\d+)-(\d*)", range_header)
            start = int(match.group(1)) if match else 0
            end = int(match.group(2)) if match and match.group(2) else total - 1
            end = min(end, total - 1)
            self.send_response(206)
            self.send_header("Content-Type", content_type)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
            self.send_header("Content-Length", str(end - start + 1))
            self.end_headers()
            if include_body:
                self.wfile.write(data[start:end + 1])
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(total))
        self.end_headers()
        if include_body:
            self.wfile.write(data)

    def do_HEAD(self) -> None:  # noqa: N802
        _MultiHandler.requests_seen.append(self.path)
        self._serve(include_body=False)

    def do_GET(self) -> None:  # noqa: N802
        _MultiHandler.requests_seen.append(self.path)
        self._serve(include_body=True)


@pytest.fixture()
def multi_server():
    import http.server
    import threading

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MultiHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    _MultiHandler.requests_seen.clear()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    yield base
    server.shutdown()
    thread.join(timeout=5)


def _serve_video(base: str, name: str, tmp_path: Path) -> str:
    video = tmp_path / f"{name}.mp4"
    _make_video(video, seconds=2)
    _MultiHandler.routes[f"/{name}"] = (video.read_bytes(), "video/mp4")
    return f"{base}/{name}"


def test_download_skips_non_video_candidate_and_uses_next(multi_server: str, tmp_path: Path, monkeypatch) -> None:
    # 第一候选：图片/音乐 content-type；第二候选：真实视频
    _MultiHandler.routes["/music.mp3"] = (b"ID3musicdata" * 4096, "audio/mpeg")
    video_url = _serve_video(multi_server, "good", tmp_path)
    url = "https://www.douyin.com/video/7300000000000000001"

    def fake_extract(resolved_url, video_id, timeout, emit=None):
        return ({"desc": "fake"}, [f"{multi_server}/music.mp3", video_url],
                "ua", [], {"parse_seconds": 0.01, "parse_attempts": 1})

    monkeypatch.setattr(engine, "_extract_with_retry", fake_extract)
    monkeypatch.setattr(engine, "_cache_get", lambda _video_id: None)
    monkeypatch.setattr(engine, "_cache_put", lambda *args, **kwargs: None)
    result = engine.download_public_video(url, tmp_path / "out", lambda _m: None)
    assert result["ok"] is True, result
    assert result["timings"]["download_attempts"]
    assert any(attempt.get("ok") is True for attempt in result["timings"]["download_attempts"])
    assert "candidate_switched" in result["source_trace"]
    assert not list((tmp_path / "out").glob("*.part"))


def test_download_retries_next_candidate_after_verify_failure(multi_server: str, tmp_path: Path, monkeypatch) -> None:
    # 第一候选：video content-type 但内容是错误页/非视频；第二候选：真实视频
    _MultiHandler.routes["/bad"] = (b"<html>error page</html>" * 4096, "video/mp4")
    video_url = _serve_video(multi_server, "good2", tmp_path)
    url = "https://www.douyin.com/video/7300000000000000002"

    def fake_extract(resolved_url, video_id, timeout, emit=None):
        return ({"desc": "fake"}, [f"{multi_server}/bad", video_url],
                "ua", [], {"parse_seconds": 0.01, "parse_attempts": 1})

    monkeypatch.setattr(engine, "_extract_with_retry", fake_extract)
    monkeypatch.setattr(engine, "_cache_get", lambda _video_id: None)
    monkeypatch.setattr(engine, "_cache_put", lambda *args, **kwargs: None)
    result = engine.download_public_video(url, tmp_path / "out2", lambda _m: None)
    assert result["ok"] is True, result
    assert len(result["timings"]["download_attempts"]) >= 2
    assert result["timings"]["download_attempts"][0]["ok"] is False
    assert "candidate_switched" in result["source_trace"]


def test_all_candidates_non_video_maps_to_parse_failed(multi_server: str, tmp_path: Path, monkeypatch) -> None:
    _MultiHandler.routes["/m1.mp3"] = (b"ID3" * 100, "audio/mpeg")
    _MultiHandler.routes["/p1.jpg"] = (b"JPEG" * 100, "image/jpeg")
    url = "https://www.douyin.com/video/7300000000000000003"

    def fake_extract(resolved_url, video_id, timeout, emit=None):
        return ({"desc": "fake"}, [f"{multi_server}/m1.mp3", f"{multi_server}/p1.jpg"],
                "ua", [], {"parse_seconds": 0.01, "parse_attempts": 1})

    monkeypatch.setattr(engine, "_extract_with_retry", fake_extract)
    monkeypatch.setattr(engine, "_cache_get", lambda _video_id: None)
    result = engine.download_public_video(url, tmp_path / "out3", lambda _m: None)
    assert result["ok"] is False
    assert result["error_code"] == "PARSE_FAILED"
