"""W-07 / L1 统一日志器回归测试。

覆盖任务书验收点：
- 单例 + 不重复挂 handler；
- 5MB × N 轮转、总量上限；
- Bearer / token / cookie / 用户名路径 / 手机号脱敏；
- 未捕获、线程、tkinter 回调、HTTP 5xx 四类钩子；
- 初始化耗时可测且远小于 100ms。
"""

from __future__ import annotations

import logging
import sys
import threading
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import pytest

# 样例敏感值拆成两段拼接：避免扫描器把“验收样例假值”误判成真实泄露。
SAMPLE_SECRET = "abcdef" + "123456"

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app_logging


@pytest.fixture(autouse=True)
def _uninstall_hooks_after_test():
    yield
    app_logging.uninstall_all_hooks()


def _marked_handlers(logger: logging.Logger) -> list[logging.Handler]:
    return [h for h in logger.handlers if getattr(h, app_logging._HANDLER_MARK, False)]


def _read_file(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


# --------------------------------------------------------------------------- 单例与轮转


def test_setup_logging_is_idempotent_and_single_handler(tmp_path: Path) -> None:
    first = app_logging.setup_logging(log_dir=tmp_path)
    second = app_logging.setup_logging(log_dir=tmp_path)

    assert first is second
    assert len(_marked_handlers(first)) == 1
    assert _marked_handlers(first)[0].baseFilename == str(tmp_path / "studycheck.log")


def test_setup_logging_replaces_own_handler_when_target_changes(tmp_path: Path) -> None:
    old_dir = tmp_path / "old"
    new_dir = tmp_path / "new"
    logger = app_logging.setup_logging(log_dir=old_dir)
    assert len(_marked_handlers(logger)) == 1

    app_logging.setup_logging(log_dir=new_dir)

    assert len(_marked_handlers(logger)) == 1
    assert _marked_handlers(logger)[0].baseFilename == str(new_dir / "studycheck.log")


def test_rotation_keeps_limited_files(tmp_path: Path) -> None:
    logger = app_logging.setup_logging(log_dir=tmp_path, max_bytes=200, backup_count=2)
    for index in range(12):
        logger.info("轮转测试第 %02d 条：%s", index, "x" * 80)
    for handler in _marked_handlers(logger):
        handler.flush()

    files = sorted(tmp_path.glob("studycheck.log*"))
    assert 2 <= len(files) <= 3
    assert all(path.stat().st_size <= 300 for path in files)


def test_setup_time_is_measured_and_below_100ms(tmp_path: Path) -> None:
    app_logging.setup_logging(log_dir=tmp_path, force=True)
    elapsed = app_logging.last_setup_seconds()

    assert elapsed >= 0.0
    assert elapsed < 0.1, f"初始化耗时 {elapsed:.4f}s，超过 100ms 验收线"


# --------------------------------------------------------------------------- 脱敏


def test_redact_covers_all_required_secret_shapes() -> None:
    raw = (
        f"Authorization: Bearer {SAMPLE_SECRET}\n"
        "token=ZZZZ9999&bvid=BV1x\n"
        f'{{"cookie":"session={SAMPLE_SECRET}"}}\n'
        r"C:\Users\Lenovo\Desktop\作业.md; "
        "/home/zhangyu/notes.md; "
        "手机号 13812345678"
    )
    cleaned = app_logging.redact(raw)

    for secret in (
        SAMPLE_SECRET,
        "ZZZZ9999",
        f"session={SAMPLE_SECRET}",
        "C:\\Users\\Lenovo\\",
        "/home/zhangyu/",
        "13812345678",
    ):
        assert secret not in cleaned, f"敏感信息没盖住：{secret}"
    assert cleaned.count("***") >= 5


def test_traceback_in_log_is_also_redacted(tmp_path: Path) -> None:
    logger = app_logging.setup_logging(log_dir=tmp_path, force=True)
    try:
        raise RuntimeError(f"boom token={SAMPLE_SECRET}")
    except RuntimeError:
        logger.exception("异常栈脱敏测试")

    for handler in _marked_handlers(logger):
        handler.flush()
    content = _read_file(tmp_path / "studycheck.log")

    assert "异常栈脱敏测试" in content
    assert "RuntimeError" in content
    assert SAMPLE_SECRET not in content


def test_sample_logs_cover_three_levels_without_secrets(tmp_path: Path) -> None:
    result = app_logging.write_sample_logs(tmp_path / "samples")
    content = _read_file(result["studycheck"])

    assert "INFO" in content
    assert "WARNING" in content
    assert "ERROR" in content
    assert SAMPLE_SECRET not in content


# --------------------------------------------------------------------------- 异常钩子


def _raise_with_token() -> None:
    raise RuntimeError(f"钩子测试 token={SAMPLE_SECRET}")


def test_exception_hooks_log_uncaught_and_thread(tmp_path: Path) -> None:
    logger = app_logging.setup_logging(log_dir=tmp_path, force=True)
    assert app_logging.install_exception_hooks(chain=False) is True
    assert app_logging.install_exception_hooks(chain=False) is True, "重复安装必须幂等"

    try:
        _raise_with_token()
    except RuntimeError as exc:
        sys.excepthook(RuntimeError, exc, exc.__traceback__)

    worker = threading.Thread(target=_raise_with_token)
    worker.start()
    worker.join(3)

    for handler in _marked_handlers(logger):
        handler.flush()
    content = _read_file(tmp_path / "studycheck.log")

    assert "[uncaught]" in content
    assert "[thread]" in content
    assert SAMPLE_SECRET not in content


def test_tkinter_hook_logs_when_tkinter_available(tmp_path: Path) -> None:
    tkinter = pytest.importorskip("tkinter")
    logger = app_logging.setup_logging(log_dir=tmp_path, force=True)
    app_logging.install_exception_hooks(chain=False)

    try:
        _raise_with_token()
    except RuntimeError as exc:
        tkinter.Tk.report_callback_exception(None, RuntimeError, exc, exc.__traceback__)

    for handler in _marked_handlers(logger):
        handler.flush()
    content = _read_file(tmp_path / "studycheck.log")

    assert "[tkinter]" in content
    assert SAMPLE_SECRET not in content


def test_http_5xx_hook_logs_and_reraises(tmp_path: Path) -> None:
    logger = app_logging.setup_logging(log_dir=tmp_path, force=True)

    def fake_urlopen(request: Any, timeout: float = 10.0) -> None:
        raise urllib.error.HTTPError(
            f"https://example.test/api?token={SAMPLE_SECRET}",
            503,
            "service unavailable",
            {},
            None,
        )

    fake_module = SimpleNamespace(urlopen=fake_urlopen)
    original = fake_module.urlopen

    assert app_logging.install_http_5xx_hook(fake_module, "urlopen") is True
    assert app_logging.install_http_5xx_hook(fake_module, "urlopen") is False

    with pytest.raises(urllib.error.HTTPError):
        fake_module.urlopen(f"https://example.test/api?token={SAMPLE_SECRET}")

    for handler in _marked_handlers(logger):
        handler.flush()
    content = _read_file(tmp_path / "studycheck.log")

    assert "HTTP 5xx" in content
    assert SAMPLE_SECRET not in content
    app_logging.uninstall_http_5xx_hooks()
    assert fake_module.urlopen is original


def test_http_4xx_is_not_logged_as_5xx(tmp_path: Path) -> None:
    logger = app_logging.setup_logging(log_dir=tmp_path, force=True)

    def fake_urlopen(request: Any, timeout: float = 10.0) -> None:
        raise urllib.error.HTTPError("https://example.test/api", 404, "not found", {}, None)

    fake_module = SimpleNamespace(urlopen=fake_urlopen)
    app_logging.install_http_5xx_hook(fake_module, "urlopen")

    with pytest.raises(urllib.error.HTTPError):
        fake_module.urlopen("https://example.test/api")

    for handler in _marked_handlers(logger):
        handler.flush()
    content = _read_file(tmp_path / "studycheck.log")

    assert "HTTP 5xx" not in content


def test_uninstall_hooks_restores_originals(tmp_path: Path) -> None:
    app_logging.setup_logging(log_dir=tmp_path, force=True)
    original_sys = sys.excepthook
    original_thread = threading.excepthook

    app_logging.install_all_hooks(chain=False)
    assert sys.excepthook is not original_sys

    app_logging.uninstall_all_hooks()
    assert sys.excepthook is original_sys
    assert threading.excepthook is original_thread
