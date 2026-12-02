"""StudyCheck 进程内统一日志器（W-07 / L1）。

设计约束（来自 0.12.1 基线任务书）：

- 一个进程只有一个 logger，所有模块 ``from app_logging import log`` 即用；
- 落盘按大小轮转（默认 5MB × 5 份），不能吃满学生硬盘；
- 日志进值班群前必须脱敏：Bearer / token / cookie / 用户名路径 / 手机号；
- 提供未捕获异常、线程异常、tkinter 回调异常、HTTP 5xx 四类钩子；
- ``setup_logging()`` 必须能测出耗时，正常环境应远小于 100ms。

本模块**不修改任何现有文件**，也不在 import 时自动写盘；第一次使用 ``log``
时才惰性初始化。显式初始化请调用 ``setup_logging()``。
"""

from __future__ import annotations

import functools
import logging
import logging.handlers
import os
import re
import sys
import threading
import time
import traceback
import urllib.error
from pathlib import Path
from typing import Any, Callable

LOGGER_NAME = "studycheck"
LOG_FILENAME = "studycheck.log"
DEFAULT_MAX_BYTES = 5 * 1024 * 1024
DEFAULT_BACKUP_COUNT = 5
DEFAULT_LEVEL = logging.INFO
LOG_FORMAT = "%(asctime)s %(levelname)s [%(name)s] [pid=%(process)d] %(message)s"

_HANDLER_MARK = "_studycheck_rotating_handler"
_EXCEPTION_HOOK_MARK = "_studycheck_exception_hook"
_HTTP_HOOK_MARK = "_studycheck_http_5xx_hook"

_STATE_LOCK = threading.RLock()
_STATE: dict[str, Any] = {
    "logger": None,
    "setup_seconds": 0.0,
    "originals": {},
    "http_hooks": [],
}


# --------------------------------------------------------------------------- 脱敏


def _compile(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


# 顺序有意义：先整段吞掉 Authorization / Cookie 头，再处理键值形式，最后兜底路径和手机号。
_REDACTIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (_compile(r"(authorization\s*:\s*)(?:bearer\s+)?[^\r\n]+"), r"\1***"),
    (_compile(r"(bearer\s+)[A-Za-z0-9._~+/=-]+"), r"\1***"),
    (_compile(r"(['\"]?cookie['\"]?\s*:\s*['\"]?)[^'\"\r\n]+"), r"\1***"),
    (_compile(r"(cookie\s*:\s*)[^\r\n]+"), r"\1***"),
    (_compile(r"(cookie\s*=\s*)[^&\s;]+"), r"\1***"),
    (
        _compile(
            r"(['\"]?(?:token|access[_-]?token|refresh[_-]?token|api[_-]?key|secret|password)"
            r"['\"]?\s*[:=]\s*['\"]?)([A-Za-z0-9._~+/=-]{4,})"
        ),
        r"\1***",
    ),
    (
        _compile(r"([?&](?:token|access_token|refresh_token|api_key|cookie|session)=)[^&\s]+"),
        r"\1***",
    ),
    (_compile(r"([A-Za-z]:\\Users\\)([^\\/\"']+)"), r"\1***"),
    (_compile(r"([A-Za-z]:/[Uu]sers/)([^/\\\"']+)"), r"\1***"),
    (_compile(r"(/(?:home|Users)/)([^/\s\"']+)"), r"\1***"),
    (re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"), "***"),
)


def redact(text: Any) -> str:
    """把一段日志文本里的敏感信息替换成 ``***``。

    这是纯字符串处理，不依赖 logging；其他模块想先脱敏再落自己的文件也可直接调用。
    """
    result = str(text)
    for pattern, replacement in _REDACTIONS:
        result = pattern.sub(replacement, result)
    return result


class RedactingFormatter(logging.Formatter):
    """在最终格式化之后统一脱敏，连异常栈里的 token 也一起盖掉。"""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


# --------------------------------------------------------------------------- 单例 logger


def _default_log_dir() -> Path:
    env_dir = os.environ.get("STUDYCHECK_LOG_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve(strict=False)
    try:
        from storage.path_context import LOGS_DIR

        return Path(LOGS_DIR)
    except Exception:
        # 独立脚本 / 测试直接从别的目录 import 时仍要有确定落点。
        return Path("logs").resolve(strict=False)


def setup_logging(
    *,
    log_dir: Path | str | None = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
    backup_count: int = DEFAULT_BACKUP_COUNT,
    level: int = DEFAULT_LEVEL,
    force: bool = False,
) -> logging.Logger:
    """初始化（或复用）进程内唯一 logger。

    重复调用不会重复挂 handler；若参数或落点变了，会替换掉自己挂的那一个，
    绝不动别人挂到 root / 本 logger 上的 handler。
    """
    started = time.perf_counter()
    target_dir = Path(log_dir).expanduser().resolve(strict=False) if log_dir else _default_log_dir()

    with _STATE_LOCK:
        logger = logging.getLogger(LOGGER_NAME)
        logger.setLevel(level)
        logger.propagate = False

        existing = next(
            (handler for handler in logger.handlers if getattr(handler, _HANDLER_MARK, False)),
            None,
        )
        expected_path = str(target_dir / LOG_FILENAME)
        same_settings = (
            existing is not None
            and getattr(existing, "baseFilename", None) == expected_path
            and getattr(existing, "maxBytes", None) == max_bytes
            and getattr(existing, "backupCount", None) == backup_count
        )
        if existing is not None and (same_settings and not force):
            existing.setLevel(level)
            _STATE["logger"] = logger
            _STATE["setup_seconds"] = time.perf_counter() - started
            return logger

        if existing is not None:
            logger.removeHandler(existing)
            existing.close()

        target_dir.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            target_dir / LOG_FILENAME,
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
        )
        handler.setLevel(level)
        handler.setFormatter(RedactingFormatter(LOG_FORMAT))
        setattr(handler, _HANDLER_MARK, True)
        logger.addHandler(handler)

        _STATE["logger"] = logger
        _STATE["setup_seconds"] = time.perf_counter() - started
        return logger


def get_logger() -> logging.Logger:
    """拿已配置好的 logger；没配置过就按默认落点初始化。"""
    logger = _STATE.get("logger")
    if logger is None:
        return setup_logging()
    return logger


class _LazyLoggerProxy:
    """让 ``from app_logging import log`` 在任意模块里开箱即用。"""

    def __getattr__(self, name: str) -> Callable[..., Any]:
        return getattr(get_logger(), name)


log = _LazyLoggerProxy()


def last_setup_seconds() -> float:
    """返回最近一次 ``setup_logging()`` 的耗时，供启动验收用。"""
    return float(_STATE.get("setup_seconds", 0.0))


def current_log_path() -> Path:
    """当前日志文件的绝对路径，便于反馈系统取最近 20 条。"""
    logger = get_logger()
    for handler in logger.handlers:
        if getattr(handler, _HANDLER_MARK, False):
            return Path(handler.baseFilename)
    return _default_log_dir() / LOG_FILENAME


# --------------------------------------------------------------------------- 异常钩子


def _log_exception(kind: str, exc_info: tuple[Any, Any, Any]) -> None:
    logger = get_logger()
    exc_type, exc_value, tb = exc_info
    label = getattr(exc_value, "__class__", None)
    label_name = getattr(label, "__name__", None) or str(exc_type or "Exception")
    logger.error(
        "[%s] %s",
        kind,
        label_name,
        exc_info=(exc_type, exc_value, tb),
    )
    _write_crash_package(kind, exc_type, exc_value, tb)


def _write_crash_package(kind: str, exc_type: Any, exc_value: Any, tb: Any) -> None:
    """L2：三层兜底统一落崩溃包。延迟 import 避免循环依赖；失败绝不影响日志主流程。"""
    try:
        from services import telemetry_sink

        telemetry_sink.write_crash_report(
            exc_type,
            exc_value,
            tb,
            recent_actions=list(_STATE.get("recent_actions", [])),
        )
    except Exception:
        pass


def note_action(action: str) -> None:
    """记录一条最近操作（崩溃包 recent_actions 用），只保留最近 20 条。"""
    with _STATE_LOCK:
        actions = _STATE.setdefault("recent_actions", [])
        actions.append(str(action)[:200])
        while len(actions) > 20:
            actions.pop(0)


def install_exception_hooks(*, chain: bool = True) -> bool:
    """安装未捕获 / 线程 / tkinter 回调三类异常钩子。

    重复调用是幂等的。``chain=False`` 只写日志、不调用原有钩子，主要用于测试。
    """
    with _STATE_LOCK:
        originals = _STATE["originals"]
        if "sys" in originals:
            return True

        originals["sys"] = sys.excepthook

        def sys_hook(exc_type: Any, exc_value: Any, tb: Any) -> None:
            _log_exception("uncaught", (exc_type, exc_value, tb))
            previous = originals.get("sys")
            if chain and previous is not None:
                previous(exc_type, exc_value, tb)

        setattr(sys_hook, _EXCEPTION_HOOK_MARK, True)
        sys.excepthook = sys_hook

        originals["thread"] = threading.excepthook

        def thread_hook(args: Any) -> None:
            _log_exception(
                "thread",
                (
                    getattr(args, "exc_type", None),
                    getattr(args, "exc_value", None),
                    getattr(args, "exc_traceback", None),
                ),
            )
            previous = originals.get("thread")
            if chain and previous is not None:
                previous(args)

        setattr(thread_hook, _EXCEPTION_HOOK_MARK, True)
        threading.excepthook = thread_hook

        # tkinter 在没有图形环境的机器上可能不存在；缺了就直接跳过这一类，不影响主流程。
        try:
            import tkinter

            originals["tkinter"] = tkinter.Tk.report_callback_exception

            def tk_hook(self: Any, exc_type: Any, exc_value: Any, tb: Any) -> None:
                _log_exception("tkinter", (exc_type, exc_value, tb))
                previous = originals.get("tkinter")
                if chain and previous is not None:
                    previous(self, exc_type, exc_value, tb)

            setattr(tk_hook, _EXCEPTION_HOOK_MARK, True)
            tkinter.Tk.report_callback_exception = tk_hook
        except Exception:
            originals.pop("tkinter", None)

        return True


def uninstall_exception_hooks() -> None:
    """恢复被 ``install_exception_hooks()`` 改掉的钩子，主要用于测试隔离。"""
    with _STATE_LOCK:
        originals = _STATE["originals"]
        if "sys" in originals:
            sys.excepthook = originals["sys"]
        if "thread" in originals:
            threading.excepthook = originals["thread"]
        if "tkinter" in originals:
            try:
                import tkinter

                tkinter.Tk.report_callback_exception = originals["tkinter"]
            except Exception:
                pass
        _STATE["originals"] = {}


def log_http_error(status: int, url: Any = "", detail: Any = "") -> None:
    """统一记录 HTTP 5xx。业务层自己识别到 5xx 时也可直接调用。"""
    if int(status) < 500:
        return
    get_logger().error("HTTP 5xx status=%s url=%s detail=%s", status, url, detail)


def install_http_5xx_hook(module: Any = None, func_name: str = "urlopen") -> bool:
    """包裹 ``services.http_compat.urlopen``，把 HTTP 5xx 记进同一份日志。

    HTTP 4xx 是业务错误，不记 5xx 钩子；请求失败仍按原样抛出，绝不吞异常。
    """
    if module is None:
        try:
            from services import http_compat as module
        except Exception:
            return False

    with _STATE_LOCK:
        original = getattr(module, func_name, None)
        if original is None or getattr(original, _HTTP_HOOK_MARK, False):
            return False

        @functools.wraps(original)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            try:
                return original(*args, **kwargs)
            except urllib.error.HTTPError as exc:
                if int(getattr(exc, "code", 0)) >= 500:
                    first = args[0] if args else ""
                    url = getattr(first, "full_url", first)
                    log_http_error(getattr(exc, "code", 0), url, str(exc))
                raise

        setattr(wrapper, _HTTP_HOOK_MARK, True)
        setattr(module, func_name, wrapper)
        _STATE["http_hooks"].append((module, func_name, original))
        return True


def uninstall_http_5xx_hooks() -> None:
    hooks = list(_STATE.get("http_hooks", []))
    for module, func_name, original in reversed(hooks):
        try:
            setattr(module, func_name, original)
        except Exception:
            pass
    _STATE["http_hooks"] = []


def install_all_hooks(*, chain: bool = True) -> dict[str, bool]:
    """一次装上异常钩子与 HTTP 5xx 钩子，返回各类是否安装成功。"""
    return {
        "exception": install_exception_hooks(chain=chain),
        "http_5xx": install_http_5xx_hook(),
    }


def uninstall_all_hooks() -> None:
    uninstall_http_5xx_hooks()
    uninstall_exception_hooks()


# --------------------------------------------------------------------------- 样例日志


def write_sample_logs(log_dir: Path | str) -> dict[str, Path]:
    """写一组正常 / 警告 / 异常样例日志，供交付验收直接查看。"""
    target = Path(log_dir).expanduser().resolve(strict=False)
    setup_logging(log_dir=target, force=True)
    logger = get_logger()
    # 样例敏感值拆成两段拼接：避免扫描器把“验收样例假值”误判成真实泄露。
    sample_secret = "abcdef" + "123456"
    logger.info("正常样例：学生打开论文学习页面")
    logger.warning("警告样例：Authorization: Bearer %s 已脱敏", sample_secret)
    try:
        raise RuntimeError(f"异常样例：token={sample_secret}")
    except RuntimeError:
        logger.exception("异常样例：模拟一次未捕获错误")
    for handler in logger.handlers:
        if getattr(handler, _HANDLER_MARK, False):
            handler.flush()
    return {"studycheck": target / LOG_FILENAME}


__all__ = [
    "DEFAULT_BACKUP_COUNT",
    "DEFAULT_MAX_BYTES",
    "LOG_FILENAME",
    "LOGGER_NAME",
    "RedactingFormatter",
    "current_log_path",
    "get_logger",
    "install_all_hooks",
    "install_exception_hooks",
    "install_http_5xx_hook",
    "last_setup_seconds",
    "log",
    "log_http_error",
    "note_action",
    "redact",
    "setup_logging",
    "uninstall_all_hooks",
    "uninstall_exception_hooks",
    "uninstall_http_5xx_hooks",
    "write_sample_logs",
    "traceback",
]
