"""下载失败修复（2026-11-29）的回归测试：零外网。

覆盖：
- dy_q 签名过期：解析缓存不再返回已过期的播放地址（报告 §4.2）；
- .part.alt* 残留：cleanup_partials 能删掉多候选切换残留的分片（报告 §4.3）；
- 登录态判定：detect_login_state 区分 logged_in / guest / unknown（任务 1）；
- 批量分批：下载池按批次推进、默认并发 2 路（任务 3）；
- douyin_service 的 is_partial_download_file / cleanup_stale_candidate_parts。

video_service / douyin_service 需要完整源码树（learning/storage 包），
在只有 douyin_dl 的最小环境里用 pytest.importorskip 跳过，在 MING 上全跑。
"""
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # services 目录

from douyin_dl.cookie import detect_login_state
from douyin_dl.engine.parse_cache import ParseCache, is_play_url_expired, play_url_signature_expiry
from douyin_dl.io import cleanup_partials


def _dy_url(expires_in: int, now: float) -> str:
    return f"https://v3-dy-o.zjcdn.com/abc.mp4?dy_q={int(now) + expires_in}&x=1"


# ---------- 1. dy_q 签名过期 ----------
class TestDyQExpiry:
    def test_expiry_parsed(self):
        now = time.time()
        assert play_url_signature_expiry(_dy_url(1800, now)) == int(now) + 1800

    def test_no_dy_q_means_no_expiry(self):
        assert play_url_signature_expiry("https://v3-dy-o.zjcdn.com/abc.mp4?x=1") is None
        assert play_url_signature_expiry("") is None

    def test_expired_with_margin(self):
        now = time.time()
        # 30 秒后过期、margin 60 秒 → 已判过期（留出下载耗时）
        assert is_play_url_expired(_dy_url(30, now), now=now, margin_seconds=60)
        # 1800 秒后过期 → 未过期
        assert not is_play_url_expired(_dy_url(1800, now), now=now, margin_seconds=60)

    def test_cache_drops_expired_play_addr(self, tmp_path):
        now = time.time()
        clock_holder = {"now": now}
        cache = ParseCache(tmp_path / "cache.json", ttl_seconds=1800, clock=lambda: clock_holder["now"])
        cache.set("vid1", {"play_addr": _dy_url(1800, now), "title": "t"})
        assert cache.get("vid1") is not None
        # 1790 秒后：条目 TTL 未过（1800），但 dy_q 已过期 → 按未命中处理
        clock_holder["now"] = now + 1790
        assert cache.get("vid1") is None
        # 且条目已被清理
        assert cache.get("vid1") is None

    def test_cache_keeps_fresh_play_addr(self, tmp_path):
        now = time.time()
        clock_holder = {"now": now}
        cache = ParseCache(tmp_path / "cache.json", ttl_seconds=1800, clock=lambda: clock_holder["now"])
        cache.set("vid1", {"play_addr": _dy_url(1800, now), "title": "t"})
        clock_holder["now"] = now + 60
        assert cache.get("vid1") is not None


# ---------- 2. .part.alt* 残留清理 ----------
class TestAltPartCleanup:
    def test_cleanup_partials_deletes_alt_parts(self, tmp_path):
        (tmp_path / "vid123.mp4.part.alt1").write_bytes(b"x")
        (tmp_path / "vid123.mp4.part.alt2").write_bytes(b"x")
        (tmp_path / "vid123.mp4.part").write_bytes(b"x")
        (tmp_path / "vid123.mp4").write_bytes(b"x")
        (tmp_path / "task.json").write_text("{}")
        deleted = cleanup_partials(tmp_path)
        assert not (tmp_path / "vid123.mp4.part.alt1").exists()
        assert not (tmp_path / "vid123.mp4.part.alt2").exists()
        assert not (tmp_path / "vid123.mp4.part").exists()
        assert (tmp_path / "vid123.mp4").exists()
        assert (tmp_path / "task.json").exists()
        assert len(deleted) == 3


# ---------- 3. 登录态判定 ----------
class TestLoginState:
    def test_logged_in(self):
        assert detect_login_state({"passport_csrf_token": "abc", "ttwid": "1"}) == "logged_in"
        assert detect_login_state({"sessionid": "x"}) == "logged_in"
        assert detect_login_state({"sid_guard": "x"}) == "logged_in"

    def test_guest(self):
        assert detect_login_state({"ttwid": "1", "odin_tt": "2"}) == "guest"

    def test_unknown(self):
        assert detect_login_state({}) == "unknown"
        assert detect_login_state({"msToken": "x"}) == "unknown"

    def test_empty_values_do_not_count(self):
        assert detect_login_state({"passport_csrf_token": ""}) == "unknown"


# ---------- 4. douyin_service 的残留判断（需完整源码树） ----------
class TestDouyinServicePartials:
    def test_is_partial_download_file(self, tmp_path):
        douyin_service = pytest.importorskip("services.douyin_service")
        assert douyin_service.is_partial_download_file(tmp_path / "a.mp4.part.alt1")
        assert douyin_service.is_partial_download_file(tmp_path / "a.mp4.part")
        assert not douyin_service.is_partial_download_file(tmp_path / "a.mp4")
        assert not douyin_service.is_partial_download_file(tmp_path / "task.json")

    def test_cleanup_stale_candidate_parts(self, tmp_path):
        douyin_service = pytest.importorskip("services.douyin_service")
        (tmp_path / "vid1.mp4.part.alt1").write_bytes(b"x")
        (tmp_path / "vid1.mp4.part.alt2").write_bytes(b"x")
        (tmp_path / "vid1.mp4").write_bytes(b"x")
        (tmp_path / "vid2.mp4.part.alt1").write_bytes(b"x")
        (tmp_path / "task.json").write_text("{}")
        deleted = douyin_service.cleanup_stale_candidate_parts(tmp_path, video_id="vid1")
        assert len(deleted) == 2
        assert not (tmp_path / "vid1.mp4.part.alt1").exists()
        assert (tmp_path / "vid2.mp4.part.alt1").exists()
        assert (tmp_path / "vid1.mp4").exists()
        assert (tmp_path / "task.json").exists()


# ---------- 5. 分批下载池与默认并发（需完整源码树） ----------
class TestBatchPool:
    def test_default_concurrency_is_two(self, monkeypatch):
        video_service = pytest.importorskip("services.video_service")
        monkeypatch.delenv("STUDYCHECK_DOUYIN_MAX_WORKERS", raising=False)
        assert video_service._douyin_course_concurrency(None) == 2

    def test_concurrency_env_override_and_cap(self, monkeypatch):
        video_service = pytest.importorskip("services.video_service")
        monkeypatch.setenv("STUDYCHECK_DOUYIN_MAX_WORKERS", "8")
        assert video_service._douyin_course_concurrency(None) == 8
        monkeypatch.setenv("STUDYCHECK_DOUYIN_MAX_WORKERS", "99")
        assert video_service._douyin_course_concurrency(None) == 8

    def test_pool_processes_in_batches(self, monkeypatch):
        video_service = pytest.importorskip("services.video_service")
        seen_batches: list[int] = []
        processed: list[str] = []

        def process_item(index, item):
            processed.append(item["url"])

        def result_for_url(url):
            return None

        items = [{"url": f"u{i}"} for i in range(25)]
        monkeypatch.setattr(video_service.time, "sleep", lambda s: seen_batches.append(int(s)))
        video_service._run_adaptive_download_pool(
            items, 2, process_item, result_for_url, lambda msg: None,
            batch_size=10, batch_pause_seconds=5,
        )
        assert processed == [f"u{i}" for i in range(25)]
        # 25 条分 10/10/5 三批，批间停顿两次
        assert seen_batches == [5, 5]

    def test_cleanup_course_download_partials(self, tmp_path):
        video_service = pytest.importorskip("services.video_service")
        task = tmp_path / "task1"
        task.mkdir()
        (task / "vid1.mp4.part.alt1").write_bytes(b"a" * 10)
        (task / "vid1.mp4.part").write_bytes(b"b" * 10)  # 成品不在，保留续传
        (task / "vid2.mp4.part").write_bytes(b"d" * 10)  # 成品在，.part 是残留
        (task / "vid2.mp4").write_bytes(b"e" * 2048)
        (task / "task.json").write_text("{}")
        report = video_service.cleanup_course_download_partials(tmp_path)
        assert not (task / "vid1.mp4.part.alt1").exists()
        assert (task / "vid1.mp4.part").exists()  # 保留：可断点续传
        assert not (task / "vid2.mp4.part").exists()
        assert (task / "vid2.mp4").exists()
        assert (task / "task.json").exists()
        assert report["freed_bytes"] == 20
