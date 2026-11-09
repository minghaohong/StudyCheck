"""v0.7.13 yt-dlp 兜底引擎：错误分类 / health / Cookie 兜底 / .part 清理。

离线测试：注入 fake yt_dlp 模块，不访问网络。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # services 目录

from douyin_dl.engine.base import DouyinResult, DouyinTask  # noqa: E402
from douyin_dl.engine.yt_dlp_source import (  # noqa: E402
    COOKIE_BROWSER_ENV,
    YtDlpSourceAdapter,
    _cookie_browser_name,
)
from douyin_dl.errors import classify_failure_text, external_code  # noqa: E402
from douyin_dl.scheduler import SourceScheduler  # noqa: E402


class FakeDownloadError(Exception):
    pass


class FakeYDL:
    """最小 YoutubeDL 替身：可抛错 / 写文件 / 返回元数据。"""

    def __init__(self, module: "FakeModule"):
        self.module = module
        self.opts: dict = {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def extract_info(self, url: str, download: bool = True):
        if self.opts.get("cookiefile"):
            cookiefile = Path(self.opts["cookiefile"])
            self.module.cookie_file_path = cookiefile
            self.module.cookie_text = cookiefile.read_text(encoding="utf-8")
        if self.module.error is not None:
            raise self.module.error
        outtmpl = str(self.opts.get("outtmpl") or "")
        target_dir = Path(outtmpl).parent if outtmpl else self.module.workdir
        target_dir.mkdir(parents=True, exist_ok=True)
        if self.module.partial_then_ok:
            part = target_dir / "demo.mp4.part"
            part.write_bytes(b"partial")
            final = target_dir / "demo.mp4"
            part.replace(final)  # 模拟 yt-dlp 先写 .part 再原子改名
        elif self.module.leave_partial:
            (target_dir / "demo.mp4.part").write_bytes(b"partial")
        return {"title": self.module.title}


class FakeModule:
    version = "2026.08.19"

    def __init__(
        self,
        error: Exception | None = None,
        title: str = "测试抖音视频",
        partial_then_ok: bool = True,
        leave_partial: bool = False,
        workdir: Path | None = None,
    ):
        self.error = error
        self.title = title
        self.partial_then_ok = partial_then_ok
        self.leave_partial = leave_partial
        self.workdir = workdir
        self.last_opts: dict = {}
        self.cookie_file_path: Path | None = None
        self.cookie_text: str = ""

    def YoutubeDL(self, opts):
        self.last_opts = opts
        instance = FakeYDL(self)
        instance.opts = opts
        return instance


def _task(tmp_path: Path, cookies: dict | None = None) -> DouyinTask:
    return DouyinTask(url="https://www.douyin.com/video/7300000000000000000",
                      output_dir=tmp_path / "task", cookies=cookies or {})


def _adapter(module: FakeModule | None) -> YtDlpSourceAdapter:
    return YtDlpSourceAdapter(yt_dlp=module)


# ---------- 错误分类（5 类 + 地区） ----------

@pytest.mark.parametrize(
    ("error_text", "reason", "code", "retryable", "needs_cookie"),
    [
        (
            'ERROR: [Douyin] 7300000000000000000: Fresh cookies (not necessarily logged in) are needed',
            "cookie_missing", "AUTH_REQUIRED", True, True,
        ),
        ("ERROR: [Douyin] 7300000000000000000: Video unavailable (404)", "video_unavailable", "VIDEO_GONE", False, False),
        ("ERROR: HTTP Error 429: Too Many Requests", "temporary_service_error", "RATE_LIMITED", True, False),
        ("ERROR: Unsupported URL: https://example.com/x", "video_link_unresolved", "INVALID_URL", False, False),
        ("ERROR: [Douyin] 7300000000000000000: something exploded", "download_failed", "ENGINE_BROKEN", True, False),
        ("ERROR: HTTP Error 403: Forbidden (not available in your country)", "temporary_service_error", "GEO_BLOCKED", True, False),
        ("未找到可启动的 Edge、Chrome 或 Chromium。", "source_error", "BROWSER_UNAVAILABLE", False, False),
    ],
)
def test_classify_failure_text(error_text, reason, code, retryable, needs_cookie) -> None:
    result = classify_failure_text(error_text)
    assert result.reason == reason
    assert result.code == code
    assert result.retryable is retryable
    assert result.needs_cookie_refresh is needs_cookie
    assert result.message and result.suggestion


def test_external_code_alias() -> None:
    assert external_code("cookie_missing") == "AUTH_REQUIRED"
    assert external_code("video_unavailable") == "VIDEO_GONE"
    assert external_code(None) == "ENGINE_BROKEN"


def test_browser_unavailable_has_actionable_suggestion() -> None:
    result = classify_failure_text("未找到可启动的 Edge、Chrome 或 Chromium。")
    assert result.code == "BROWSER_UNAVAILABLE"
    assert result.retryable is False
    assert "Edge" in result.suggestion


@pytest.mark.parametrize(
    ("error_text", "code"),
    [
        ('ERROR: [Douyin] 1: Fresh cookies (not necessarily logged in) are needed', "AUTH_REQUIRED"),
        ("ERROR: [Douyin] 1: Video unavailable (404)", "VIDEO_GONE"),
        ("ERROR: HTTP Error 429: Too Many Requests", "RATE_LIMITED"),
        ("ERROR: Unsupported URL: https://example.com/x", "INVALID_URL"),
        ("ERROR: boom", "ENGINE_BROKEN"),
    ],
)
def test_adapter_download_classifies_errors(tmp_path, error_text, code) -> None:
    adapter = _adapter(FakeModule(error=FakeDownloadError(error_text), workdir=tmp_path / "task"))

    result = adapter.download(_task(tmp_path), emit=lambda _m: None)

    assert result.ok is False
    assert result.source == "yt_dlp"
    assert result.error_code == code
    assert result.error
    assert result.suggestion


def test_cookie_required_sets_refresh_flag(tmp_path) -> None:
    adapter = _adapter(FakeModule(
        error=FakeDownloadError('ERROR: [Douyin] 1: Fresh cookies (not necessarily logged in) are needed'),
        workdir=tmp_path / "task",
    ))

    result = adapter.download(_task(tmp_path), emit=lambda _m: None)

    assert result.needs_cookie_refresh is True
    assert result.retryable is True
    assert "登录" in (result.suggestion or "")


def test_removed_video_is_fail_fast(tmp_path) -> None:
    adapter = _adapter(FakeModule(error=FakeDownloadError("ERROR: Video unavailable (404)"),
                                  workdir=tmp_path / "task"))

    result = adapter.download(_task(tmp_path), emit=lambda _m: None)

    assert result.retryable is False
    assert result.needs_cookie_refresh is False


# ---------- health / version ----------

def test_health_and_version_with_real_module_shape() -> None:
    adapter = _adapter(FakeModule())
    assert adapter.health() is True
    assert adapter.version == "2026.08.19"


def test_health_accepts_version_module_object() -> None:
    """真实 yt-dlp 的 ``yt_dlp.version`` 是模块（__version__），不能把 health 判死。"""
    from types import SimpleNamespace

    module = SimpleNamespace(
        version=SimpleNamespace(__version__="2026.08.19"),
        YoutubeDL=lambda opts: FakeYDL(SimpleNamespace(error=None, title="t", workdir=None)),
    )
    adapter = YtDlpSourceAdapter(yt_dlp=module)

    assert adapter.health() is True
    assert adapter.version == "2026.08.19"


def test_scheduler_fills_missing_error_code_from_reason(tmp_path) -> None:
    """b_contract 等没有原始 stderr 的源，也要补统一错误码。"""
    from douyin_dl.engine.base import VerifyOutcome

    class CookieMissingAdapter:
        name = "b_contract"

        def health(self):
            return True

        def needs_cookie(self):
            return True

        def verify(self, url, cookies):
            return VerifyOutcome(ok=False, failure_reason="cookie_missing",
                                 needs_cookie_refresh=True, error="缺少 Cookie")

        def download(self, task, emit):
            raise AssertionError("verify 失败后不应下载")

    sched = SourceScheduler({"b_contract": CookieMissingAdapter()}, order=["b_contract"])
    task = DouyinTask(url="https://www.douyin.com/video/1", output_dir=tmp_path / "task")
    result = sched.run(task, emit=lambda _m: None)

    assert result.ok is False
    assert result.failure_reason == "cookie_missing"
    assert result.error_code == "AUTH_REQUIRED"


def test_health_false_when_yt_dlp_missing() -> None:
    class Broken:
        pass

    assert YtDlpSourceAdapter(yt_dlp=Broken()).health() is False


def test_download_returns_engine_broken_without_yt_dlp(tmp_path) -> None:
    adapter = YtDlpSourceAdapter(yt_dlp=None)
    adapter._yt_dlp = None

    class Broken:
        pass

    adapter._yt_dlp = Broken()
    result = adapter.download(_task(tmp_path), emit=lambda _m: None)
    assert result.ok is False
    assert result.error_code == "ENGINE_BROKEN"


# ---------- Cookie 兜底 ----------

def test_empty_cookies_fall_back_to_browser_cookies(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv(COOKIE_BROWSER_ENV, raising=False)
    module = FakeModule(workdir=tmp_path / "task")
    adapter = _adapter(module)

    result = adapter.download(_task(tmp_path), emit=lambda _m: None)

    assert result.ok is True
    captured = _last_opts(adapter)
    assert captured["cookiesfrombrowser"] == ("edge",)
    assert "http_headers" not in captured


def test_explicit_cookies_use_temp_netscape_cookiefile(tmp_path, monkeypatch) -> None:
    """显式 Cookie 必须写成 Netscape cookiefile（yt-dlp 已弃用 http_headers Cookie）。"""
    monkeypatch.delenv(COOKIE_BROWSER_ENV, raising=False)
    module = FakeModule(workdir=tmp_path / "task")
    adapter = _adapter(module)

    result = adapter.download(_task(tmp_path, cookies={"ttwid": "abc", "odin_tt": "def"}),
                             emit=lambda _m: None)

    assert result.ok is True
    captured = _last_opts(adapter)
    assert "cookiefile" in captured
    assert "http_headers" not in captured
    assert "cookiesfrombrowser" not in captured
    # 下载时文件存在且为 Netscape 格式
    assert module.cookie_file_path is not None
    assert module.cookie_text.splitlines()[0] == "# Netscape HTTP Cookie File"
    assert ".douyin.com\tTRUE\t/\tTRUE\t0\tttwid\tabc" in module.cookie_text
    assert ".douyin.com\tTRUE\t/\tTRUE\t0\todin_tt\tdef" in module.cookie_text
    # 下载结束后临时文件已删除
    assert not Path(captured["cookiefile"]).exists()
    assert not module.cookie_file_path.exists()


def test_temp_cookiefile_is_removed_on_failure(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv(COOKIE_BROWSER_ENV, raising=False)
    module = FakeModule(error=FakeDownloadError("ERROR: boom"), workdir=tmp_path / "task")
    adapter = _adapter(module)

    result = adapter.download(_task(tmp_path, cookies={"ttwid": "abc"}), emit=lambda _m: None)

    assert result.ok is False
    captured = _last_opts(adapter)
    assert captured["cookiefile"]
    assert not Path(captured["cookiefile"]).exists()


def test_browser_cookie_can_be_disabled_by_env(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(COOKIE_BROWSER_ENV, "none")
    assert _cookie_browser_name() == ""
    module = FakeModule(workdir=tmp_path / "task")
    adapter = _adapter(module)

    adapter.download(_task(tmp_path), emit=lambda _m: None)

    assert "cookiesfrombrowser" not in _last_opts(adapter)


# ---------- .part 原子改名 / 清理 ----------

def test_success_uses_part_then_final_file(tmp_path) -> None:
    module = FakeModule(workdir=tmp_path / "task", partial_then_ok=True)
    adapter = _adapter(module)

    result = adapter.download(_task(tmp_path), emit=lambda _m: None)

    assert result.ok is True
    names = [Path(path).name for path in result.files]
    assert names == ["demo.mp4"]
    assert not any(name.endswith(".part") for name in names)


def test_failure_cleans_partial_files(tmp_path) -> None:
    task_dir = tmp_path / "task"
    task_dir.mkdir(parents=True, exist_ok=True)
    (task_dir / "old.mp4.part").write_bytes(b"partial")
    module = FakeModule(error=FakeDownloadError("ERROR: boom"), workdir=task_dir)
    adapter = _adapter(module)

    result = adapter.download(_task(tmp_path), emit=lambda _m: None)

    assert result.ok is False
    assert result.cleaned_partial_files
    assert not (task_dir / "old.mp4.part").exists()


# ---------- 调度器降级链：错误码/trace 贯通 ----------

class _FailingAdapter:
    name = "b_contract"

    def health(self):
        return True

    def needs_cookie(self):
        return True

    def verify(self, url, cookies):
        from douyin_dl.engine.base import VerifyOutcome
        return VerifyOutcome(ok=True)

    def download(self, task, emit):
        return DouyinResult(ok=False, url=task.url, source=self.name,
                            failure_reason="download_failed", retryable=True,
                            error="主引擎失败", error_code="ENGINE_BROKEN")


def test_scheduler_propagates_cookie_code_and_trace(tmp_path) -> None:
    adapter = _adapter(FakeModule(
        error=FakeDownloadError("ERROR: [Douyin] 1: Fresh cookies (not necessarily logged in) are needed"),
        workdir=tmp_path / "task",
    ))

    sched = SourceScheduler({"b_contract": _FailingAdapter(), "yt_dlp": adapter},
                            order=["b_contract", "yt_dlp"])
    task = DouyinTask(url="https://www.douyin.com/video/1", output_dir=tmp_path / "task")
    result = sched.run(task, emit=lambda _m: None)

    assert result.ok is False
    assert result.source_trace == ["b_contract", "yt_dlp"]
    assert result.needs_cookie_refresh is True
    assert result.error_code == "AUTH_REQUIRED"


# ---------- helpers ----------

_LAST_OPTS: dict[str, dict] = {}


def _last_opts(adapter: YtDlpSourceAdapter) -> dict:
    """FakeModule.YoutubeDL 每次新建 FakeYDL；借 fake 模块记录最后一次 opts。"""
    module = adapter._yt_dlp
    return getattr(module, "last_opts", {}) if module is not None else {}
