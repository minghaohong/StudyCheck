"""桥接层测试：video_service.download_douyin_learning_item 接入 F 板块调度器。

覆盖：
- _douyin_dl_available：F 可导入（候选基线内为 True）
- _douyin_dl_result_to_contract：字段映射完整
- F 可用且调度返回 → 走 F（engine=douyin-dl）
- F 调度异常/不可用 → 回退 B（原逻辑不变）
- _download_douyin_via_f 适配器组装：仅 b_contract（yt_dlp/third_party 未配置跳过）

运行：python -m pytest douyin_dl/tests/test_video_service_bridge.py -q
"""
from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))  # → debug/

from services import video_service  # noqa: E402


class _FakeB:
    def download_learning_item(self, url, task_dir, cookies, emit, max_attempts=2):
        return {"ok": True, "engine": "douyin-downloader", "title": "via-b",
                "files": [str(pathlib.Path(task_dir) / "b.mp4")], "attempts": 1}


class _FakeDl:
    def to_dict(self):
        return {
            "ok": True, "url": "https://www.douyin.com/video/1", "source": "b_contract",
            "title": "via-f", "files": ["C:/tmp/f.mp4"], "failure_reason": None,
            "retryable": False, "needs_cookie_refresh": False, "error": None,
            "detail": None, "suggestion": None, "attempts": 1,
            "cleaned_partial_files": [], "source_trace": ["b_contract"],
        }


def test_douyin_dl_available_in_candidate():
    assert video_service._douyin_dl_available() is True


def test_result_to_contract_mapping():
    out = video_service._douyin_dl_result_to_contract(_FakeDl(), "https://x", "https://x")
    assert out["ok"] is True
    assert out["engine"] == "douyin-dl"
    assert out["source"] == "b_contract"
    assert out["source_trace"] == ["b_contract"]
    assert out["files"] == ["C:/tmp/f.mp4"]
    assert out["non_video_direct_link"] is False
    # 失败态映射
    fail = _FakeDl()
    fail.to_dict = lambda: {
        "ok": False, "url": "u", "source": "b_contract", "title": None, "files": [],
        "failure_reason": "cookie_missing", "retryable": True,
        "needs_cookie_refresh": True, "error": "需要登录", "detail": None,
        "suggestion": "请导入", "attempts": 1, "cleaned_partial_files": [],
        "source_trace": ["b_contract"],
    }
    out2 = video_service._douyin_dl_result_to_contract(fail, "u", "u")
    assert out2["ok"] is False
    assert out2["failure_reason"] == "cookie_missing"
    assert out2["needs_cookie_refresh"] is True
    assert out2["retryable"] is True


def test_fallback_to_b_when_f_unavailable(monkeypatch, tmp_path):
    monkeypatch.setattr(video_service, "_download_douyin_via_f", lambda *a, **k: None)
    monkeypatch.setattr(video_service.douyin_service, "download_learning_item",
                        _FakeB().download_learning_item)
    r = video_service.download_douyin_learning_item(
        "https://www.douyin.com/video/1", tmp_path, {}, lambda m: None)
    assert r["ok"] is True
    assert r["title"] == "via-b"


def test_use_f_when_f_returns(monkeypatch, tmp_path):
    monkeypatch.setattr(video_service, "_download_douyin_via_f",
                        lambda *a, **k: video_service._douyin_dl_result_to_contract(
                            _FakeDl(), "u", "u"))
    r = video_service.download_douyin_learning_item(
        "https://www.douyin.com/video/1", tmp_path, {}, lambda m: None)
    assert r["ok"] is True
    assert r["engine"] == "douyin-dl"
    assert r["source"] == "b_contract"


def test_via_f_assembles_only_available_adapters(monkeypatch, tmp_path):
    """yt_dlp/third_party 未配置 → 仅 b_contract 参与；调度返回 F 契约。"""
    import services.douyin_dl.engine.b_contract as bmod

    from services.douyin_dl.engine.base import DouyinResult, VerifyOutcome

    class FakeAdapter:
        name = "b_contract"

        def __init__(self, *a, **k):
            pass

        def health(self):
            return True

        def needs_cookie(self):
            return True

        def verify(self, url, cookies):
            return VerifyOutcome(ok=True)

        def download(self, task, emit):
            return DouyinResult(ok=True, url=task.url, source=self.name,
                                title="via-f", files=[])

    monkeypatch.setattr(bmod, "BContractAdapter", FakeAdapter)
    r = video_service._download_douyin_via_f(
        "https://www.douyin.com/video/1", tmp_path, {}, lambda m: None, 2)
    assert r is not None
    assert r["ok"] is True
    assert r["source"] == "b_contract"


def test_via_f_none_when_scheduler_exception(monkeypatch, tmp_path):
    """调度自身异常 → 返回 None（由调用方回退 B）。"""
    import services.douyin_dl.scheduler as smod

    class Boom:
        def __init__(self, adapters, order=None):
            raise RuntimeError("boom")

    monkeypatch.setattr(smod, "SourceScheduler", Boom)
    r = video_service._download_douyin_via_f(
        "https://www.douyin.com/video/1", tmp_path, {}, lambda m: None, 2)
    assert r is None
