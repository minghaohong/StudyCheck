"""douyin_dl 离线测试：零外网。b_contract 注入 fake ds；third_party 用本地假 HTTP 服务。"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # services 目录，使 import douyin_dl 生效

from douyin_dl.engine.b_contract import BContractAdapter
from douyin_dl.engine.third_party import ThirdPartySourceAdapter
from douyin_dl.engine.yt_dlp_source import YtDlpSourceAdapter
from douyin_dl.errors import ERROR_TABLE, describe
from douyin_dl.scheduler import SourceScheduler
from douyin_dl.tasks import DouyinTaskRunner
from douyin_dl.cookie import validate_cookies, load_cookie_dict
from douyin_dl.io import append_manifest, cleanup_partials
from douyin_dl.engine.base import DouyinTask, DouyinResult


# ---------- fake B 板块 douyin_service ----------
class FakeDouyinService:
    """可编程的假 B 板块（只实现白名单函数）。"""
    def __init__(self):
        self.verify_result = None      # 设置后 verify 直接返回
        self.download_result = None
        self.resolve_result = None

    def resolve_douyin_download_target(self, url):
        if self.resolve_result is not None:
            return self.resolve_result
        return {"ok": True, "url": url, "download_url": "https://www.douyin.com/video/123",
                "resolve_reason": "", "video_id": "123"}

    def verify_download_ready(self, url, cookies):
        if self.verify_result is not None:
            return self.verify_result
        return {"ok": True, "title": "测试视频"}

    def download_learning_item(self, url, task_dir, cookies, emit, max_attempts=2):
        if self.download_result is not None:
            return self.download_result
        task_dir = Path(task_dir)
        task_dir.mkdir(parents=True, exist_ok=True)
        f = task_dir / "video.mp4"
        f.write_bytes(b"fake")
        return {"ok": True, "engine": "douyin-downloader", "title": "测试视频",
                "files": [str(f)], "success_count": 1, "skipped_count": 0,
                "failed_count": 0, "attempts": 1, "cleaned_partial_files": []}

    def load_cookie_dict(self, cookies_file=None):
        return {}


# ---------- 本地假 HTTP 服务（第三方解析） ----------
class _Handler(BaseHTTPRequestHandler):
    mode = "ok"  # ok / bad / timeout / malformed
    def log_message(self, *a):
        pass
    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()
    def do_GET(self):
        if self.mode == "timeout":
            return  # 挂起
        if self.mode == "bad":
            self.send_response(403)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        if self.mode == "malformed":
            self.wfile.write(b"not-json")
            return
        # video_url 指向假服务自身（动态端口），使 download 阶段也可达
        video_url = f"http://127.0.0.1:{self.server.server_port}/video.mp4"
        body = json.dumps({"status": 0, "data": {"video_url": video_url}}).encode()
        self.wfile.write(body)


@pytest.fixture(scope="module")
def fake_third_party():
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()


# ---------- 1. 错误映射表 ----------
class TestErrors:
    def test_all_reasons_present(self):
        # 必须覆盖 B 全部枚举 + F 新增
        assert "video_unavailable" in ERROR_TABLE
        assert "all_sources_failed" in ERROR_TABLE
        assert "source_error" in ERROR_TABLE

    def test_video_unavailable_not_retryable(self):
        info = describe("video_unavailable")
        assert info.retryable is False

    def test_cookie_missing_needs_refresh(self):
        assert describe("cookie_missing").needs_cookie_refresh is True
        assert describe("cookie_expired").needs_cookie_refresh is True


# ---------- 2. 调度器降级链 ----------
def _mk_scheduler(b_fake, tp_endpoint, yt_available=False):
    b = BContractAdapter(ds=b_fake)
    tp = ThirdPartySourceAdapter(endpoint=tp_endpoint, enabled=True)
    yt = YtDlpSourceAdapter(yt_dlp=_FakeYtDlp() if yt_available else None)
    return SourceScheduler({"b_contract": b, "yt_dlp": yt, "third_party_api": tp})


class _FakeYtDlp:
    """假的 yt_dlp：版本存在，download 抛异常（模拟 extractor 失效）。"""
    version = "2025.6.0"
    class YoutubeDL:
        def __init__(self, *a, **k):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def extract_info(self, *a, **k):
            raise RuntimeError("douyin extractor failed")


class TestScheduler:
    def test_b_success_no_fallback(self, fake_third_party, tmp_path):
        b_fake = FakeDouyinService()
        sched = _mk_scheduler(b_fake, f"http://127.0.0.1:{fake_third_party.server_port}/parse")
        r = sched.run(DouyinTask(url="https://www.douyin.com/video/123", output_dir=tmp_path), emit=lambda m: None)
        assert r.ok and r.source == "b_contract"
        assert r.source_trace == ["b_contract"]

    def test_b_network_error_fallback_to_third_party(self, fake_third_party, tmp_path):
        b_fake = FakeDouyinService()
        b_fake.verify_result = {"ok": False, "failure_reason": "temporary_network_error",
                                "retryable": True, "needs_cookie_refresh": False,
                                "error": "网络", "suggestion": "重试"}
        sched = _mk_scheduler(b_fake, f"http://127.0.0.1:{fake_third_party.server_port}/parse")
        r = sched.run(DouyinTask(url="https://www.douyin.com/video/123", output_dir=tmp_path), emit=lambda m: None)
        # b_contract 失败 → 自动降级到 third_party（yt_dlp 未装被跳过）
        assert r.ok and r.source == "third_party_api"
        assert r.source_trace == ["b_contract", "third_party_api"]

    def test_video_unavailable_no_fallback(self, fake_third_party, tmp_path):
        b_fake = FakeDouyinService()
        b_fake.verify_result = {"ok": False, "failure_reason": "video_unavailable",
                                "retryable": False, "needs_cookie_refresh": False,
                                "error": "失效", "suggestion": "换链接"}
        sched = _mk_scheduler(b_fake, f"http://127.0.0.1:{fake_third_party.server_port}/parse")
        r = sched.run(DouyinTask(url="https://www.douyin.com/video/123", output_dir=tmp_path), emit=lambda m: None)
        assert not r.ok and r.failure_reason == "video_unavailable"
        assert r.source_trace == ["b_contract"]  # 不换源

    def test_all_sources_failed(self, tmp_path):
        b_fake = FakeDouyinService()
        b_fake.verify_result = {"ok": False, "failure_reason": "temporary_network_error",
                                "retryable": True, "needs_cookie_refresh": False, "error": "x"}
        sched = _mk_scheduler(b_fake, "")  # third_party 未配置
        r = sched.run(DouyinTask(url="https://www.douyin.com/video/123", output_dir=tmp_path), emit=lambda m: None)
        assert not r.ok and r.failure_reason == "all_sources_failed"
        assert len(r.source_trace) == 1  # 只有 b_contract 尝试了

    def test_cookie_missing_tries_cookie_free_source(self, fake_third_party, tmp_path):
        b_fake = FakeDouyinService()
        b_fake.verify_result = {"ok": False, "failure_reason": "cookie_missing",
                                "retryable": True, "needs_cookie_refresh": True,
                                "error": "缺 cookie", "suggestion": "导入"}
        sched = _mk_scheduler(b_fake, f"http://127.0.0.1:{fake_third_party.server_port}/parse")
        r = sched.run(DouyinTask(url="https://www.douyin.com/video/123", output_dir=tmp_path), emit=lambda m: None)
        # 无 Cookie 的源（third_party）仍可尝试并成功
        assert r.ok and r.source == "third_party_api"

    def test_ytdlp_extractor_fail_fallback(self, fake_third_party, tmp_path):
        b_fake = FakeDouyinService()
        b_fake.verify_result = {"ok": False, "failure_reason": "temporary_network_error",
                                "retryable": True, "needs_cookie_refresh": False, "error": "x"}
        sched = _mk_scheduler(b_fake, f"http://127.0.0.1:{fake_third_party.server_port}/parse", yt_available=True)
        r = sched.run(DouyinTask(url="https://www.douyin.com/video/123", output_dir=tmp_path), emit=lambda m: None)
        # b_contract 失败 → yt_dlp 尝试但 extractor 失败 → third_party 成功
        assert r.ok and r.source == "third_party_api"
        assert r.source_trace == ["b_contract", "yt_dlp", "third_party_api"]


# ---------- 3. b_contract 适配器映射 ----------
class TestBContract:
    def test_resolve_maps_fields(self):
        b = BContractAdapter(ds=FakeDouyinService())
        out = b.resolve("https://www.douyin.com/video/123")
        assert out.ok and out.video_id == "123" and out.download_url.endswith("/video/123")

    def test_verify_cookie_missing_passthrough(self):
        ds = FakeDouyinService()
        ds.verify_result = {"ok": False, "failure_reason": "cookie_missing",
                            "needs_cookie_refresh": True, "retryable": True, "error": "e"}
        b = BContractAdapter(ds=ds)
        v = b.verify("u", {})
        assert not v.ok and v.failure_reason == "cookie_missing" and v.needs_cookie_refresh

    def test_download_success(self, tmp_path):
        b = BContractAdapter(ds=FakeDouyinService())
        r = b.download(DouyinTask(url="https://www.douyin.com/video/123", output_dir=tmp_path), emit=lambda m: None)
        assert r.ok and r.files and r.source == "b_contract"

    def test_download_exception_maps_to_downloader_error(self, tmp_path):
        ds = FakeDouyinService()
        def boom(*a, **k):
            raise RuntimeError("module missing")
        ds.download_learning_item = boom
        b = BContractAdapter(ds=ds)
        r = b.download(DouyinTask(url="u", output_dir=tmp_path), emit=lambda m: None)
        assert not r.ok and r.failure_reason == "downloader_error" and r.retryable


# ---------- 4. 任务队列 ----------
class TestTasks:
    def test_dedupe(self, tmp_path):
        ds = FakeDouyinService()
        sched = SourceScheduler({"b_contract": BContractAdapter(ds=ds)})
        runner = DouyinTaskRunner(sched)
        r1 = runner.submit("https://www.douyin.com/video/123", tmp_path)
        r2 = runner.submit("https://www.douyin.com/video/123", tmp_path)
        assert r1.ok and not r2.ok and r2.failure_reason == "cancelled"

    def test_timeout_cancels(self, tmp_path):
        ds = FakeDouyinService()
        import time
        def slow(*a, **k):
            time.sleep(5)
            return {"ok": True}
        ds.download_learning_item = slow
        sched = SourceScheduler({"b_contract": BContractAdapter(ds=ds)})
        runner = DouyinTaskRunner(sched, default_timeout=1)
        r = runner.submit("https://www.douyin.com/video/123", tmp_path)
        assert not r.ok and r.failure_reason == "cancelled"

    def test_cancel_flag(self, tmp_path):
        ds = FakeDouyinService()
        sched = SourceScheduler({"b_contract": BContractAdapter(ds=ds)})
        runner = DouyinTaskRunner(sched)
        runner.cancel()
        r = runner.submit("https://www.douyin.com/video/123", tmp_path)
        assert r.failure_reason == "cancelled"


# ---------- 5. Cookie / IO ----------
class TestCookieAndIO:
    def test_validate_cookies(self):
        ok, missing = validate_cookies({"ttwid": "1", "odin_tt": "2", "passport_csrf_token": "3"})
        assert ok and not missing
        ok, missing = validate_cookies({})
        assert not ok and set(missing) == {"ttwid", "odin_tt", "passport_csrf_token"}

    def test_load_cookie_json_file(self, tmp_path):
        p = tmp_path / "cookies.json"
        p.write_text(json.dumps({"ttwid": "a", "odin_tt": "b", "passport_csrf_token": "c"}), encoding="utf-8")
        c = load_cookie_dict(cookies_file=p)
        assert c["ttwid"] == "a"

    def test_load_cookie_header_text(self, tmp_path):
        p = tmp_path / "c.txt"
        p.write_text("ttwid=a; odin_tt=b; passport_csrf_token=c", encoding="utf-8")
        c = load_cookie_dict(cookies_file=p)
        assert c["ttwid"] == "a" and c["odin_tt"] == "b"

    def test_manifest_append(self, tmp_path):
        m = tmp_path / "download_manifest.jsonl"
        append_manifest(m, {"source": "b_contract", "url": "u"})
        append_manifest(m, {"source": "yt_dlp", "url": "u2"})
        lines = m.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 2 and json.loads(lines[0])["source"] == "b_contract"

    def test_cleanup_partials(self, tmp_path):
        tmp_path.mkdir(parents=True, exist_ok=True)
        (tmp_path / "a.mp4.part").write_bytes(b"x")
        (tmp_path / "b.mp4").write_bytes(b"x")
        deleted = cleanup_partials(tmp_path)
        assert len(deleted) == 1 and not (tmp_path / "a.mp4.part").exists()
        assert (tmp_path / "b.mp4").exists()
