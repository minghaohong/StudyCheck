"""写盘守卫：把「只看到一个 Permission denied」变成「知道哪个文件、下一步做什么」。

现场问题（2026-11-09）：两名学生点「开始自查」直接弹
``[Errno 13] Permission denied``，没有任何路径信息，学生和老师都无法处理。
根因是链路上大量裸 ``open()`` / ``Path.write_text`` 直接把 OSError 抛到最外层，
而最外层（``web_desktop_app._run_self_check_job``）只做 ``str(exc)``。

本模块提供两层能力：

1. **必失败也要说清楚**：``write_text`` / ``ensure_dir`` / ``remove_or_explain``
   失败时抛 :class:`WriteGuardError`，消息里带**绝对路径**与中文可行动提示。
   这在 Windows 上尤其重要——``open()`` 失败只给 errno 13，不给文件名。
2. **能不失败就不失败**：``write_text_or_redirect`` 在主路径不可写时退到兜底目录
   （``user_data`` 下必然可写），把「课程目录只读」这种环境问题挡在提交链路之外。

约定：本模块不改变任何业务语义，只做「写入 + 失败说明 + 兜底」三件事。
被包住的路径必须是「提示物」（如 ``review_requirements.md``、正式提交 md 的兜底副本），
不能是「判定依据」。
"""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Iterable

logger = logging.getLogger(__name__)

CODE_PERMISSION = "EACCES_WRITE"
CODE_OTHER = "WRITE_FAILED"

# 学生能照着做的动作。不要写「请联系管理员」这种空话，先给能立刻试的。
_ACTION_HINT = (
    "请关闭可能正在使用该文件的程序（Word/WPS/播放器）或安全软件后重试；"
    "仍然失败请把该目录设为可写，或用启动器的「修复权限」重试。"
)
_LOCKED_HINT = "该文件正在被其他程序占用，请先关闭播放页/下载页或正在打开它的软件后重试。"


class WriteGuardError(RuntimeError):
    """写盘失败，消息里已经带路径与下一步动作。"""

    def __init__(self, path: Path | str, reason: str, *, code: str = CODE_OTHER, hint: str = _ACTION_HINT) -> None:
        self.path = str(path)
        self.reason = str(reason or "未知原因")
        self.code = code
        self.hint = hint
        super().__init__(f"无法写入 {self.path}（{self.reason}）。{hint}")


def _reason_of(exc: BaseException) -> str:
    text = getattr(exc, "strerror", "") or ""
    if text:
        return str(text)
    return str(exc) or exc.__class__.__name__


def _code_of(exc: BaseException) -> str:
    return CODE_PERMISSION if isinstance(exc, PermissionError) else CODE_OTHER


def explain(exc: BaseException, path: Path | str | None = None) -> tuple[str, str, str]:
    """把异常翻成 (错误码, 路径, 给学生看的一句话)。

    已经带路径的 :class:`WriteGuardError` 原样透传，避免二次包装出现两层「无法写入」。
    """
    if isinstance(exc, WriteGuardError):
        return exc.code, exc.path, str(exc)
    if not isinstance(exc, OSError):
        # Only OSError goes through the write-failure template; other
        # exceptions carry their own message (2026-12-05 click-through:
        # a missing-MD ValueError was misreported as a write failure).
        return CODE_OTHER, "", str(exc) or exc.__class__.__name__
    target = str(path or getattr(exc, "filename", "") or "").strip()
    reason = _reason_of(exc)
    if target:
        message = f"无法写入 {target}（{reason}）。{_ACTION_HINT}"
    else:
        message = f"写入失败（{reason}）。{_ACTION_HINT}"
    return _code_of(exc), target, message


def from_oserror(exc: BaseException, path: Path | str, *, what: str = "文件") -> "WriteGuardError":
    """把已经捕获的 OSError 转成带路径的 :class:`WriteGuardError`。

    调用方写 ``raise write_guard.from_oserror(exc, some_dir) from exc``，
    比自己拼消息更不容易漏路径。
    """
    return WriteGuardError(path, _reason_of(exc), code=_code_of(exc))


def note_warning(text: str) -> None:
    """把「降级但没拦住用户」的记录落到 user_data\\logs，失败一律吞掉。

    项目没有 logging 配置、打包版是 --windowed（没有控制台），
    只写 logging 等于没写，所以这里再落一份文件。
    """
    try:
        logger.warning("%s", text)
    except Exception:
        pass
    try:
        from storage import path_context

        log_dir = path_context.LOGS_DIR
        log_dir.mkdir(parents=True, exist_ok=True)
        line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {text}"
        with (log_dir / "self_check_writes.log").open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except Exception:
        # 记录失败不能再制造一个错误：调用方本来就在降级路径上。
        pass


def ensure_dir(path: Path | str, *, what: str = "目录") -> Path:
    target = Path(path)
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise WriteGuardError(target, _reason_of(exc), code=_code_of(exc)) from exc
    return target


def write_text(
    path: Path | str,
    text: str,
    *,
    encoding: str = "utf-8",
    what: str = "文件",
    skip_if_same: bool = True,
) -> Path:
    """写文本；失败抛带路径的 :class:`WriteGuardError`。

    ``skip_if_same=True`` 时内容没变就不写（每次刷新都重写只读目录里的同名文件，
    会重复撞 EACCES，也没有任何收益）。
    """
    target = Path(path)
    if skip_if_same:
        try:
            if target.is_file() and target.read_text(encoding=encoding, errors="ignore") == text:
                return target
        except OSError:
            pass
    ensure_dir(target.parent, what=f"{what}所在目录")
    try:
        with target.open("w", encoding=encoding, newline="") as handle:
            handle.write(text)
    except OSError as exc:
        raise WriteGuardError(target, _reason_of(exc), code=_code_of(exc)) from exc
    return target


def write_text_or_redirect(
    path: Path | str,
    text: str,
    *,
    fallback_root: Path | str,
    tag: str = "",
    encoding: str = "utf-8",
    what: str = "文件",
) -> tuple[Path, list[str]]:
    """先写主路径；不可写就写兜底目录，返回 (实际写入路径, 警告列表)。

    兜底目录（``user_data`` 下）也写不进去时才真正抛错——那时说明整个数据目录
    都不可写，程序确实没法继续，必须让学生看到路径。
    """
    target = Path(path)
    try:
        return write_text(target, text, encoding=encoding, what=what), []
    except WriteGuardError as exc:
        primary_error = exc
    folder = Path(fallback_root) / (tag or target.stem or "fallback")
    fallback_path = folder / target.name
    try:
        write_text(fallback_path, text, encoding=encoding, what=what, skip_if_same=False)
    except WriteGuardError as exc:
        raise WriteGuardError(
            target,
            f"{primary_error.reason}；兜底目录也不可写（{exc.path}：{exc.reason}）",
            code=primary_error.code,
        ) from exc
    warning = f"{what}原位置不可写，已改用兜底位置：{target} -> {fallback_path}"
    note_warning(warning)
    return fallback_path, [warning]


def remove_or_explain(path: Path | str, *, what: str = "文件") -> bool:
    """删除文件；被占用/无权限时抛带路径的 :class:`WriteGuardError`。

    给「删除某个已下载视频、重新下载」这条链路用：视频文件常被播放页或杀软占着，
    直接 ``unlink()`` 只会给一个没有上下文的 WinError 32/5。
    """
    target = Path(path)
    if not target.exists():
        return False
    try:
        target.unlink()
    except OSError as exc:
        raise WriteGuardError(
            target,
            _reason_of(exc),
            code=_code_of(exc),
            hint=_LOCKED_HINT,
        ) from exc
    return True


def remove_tree_or_explain(path: Path | str, *, what: str = "目录") -> bool:
    """递归删除目录；被占用时给出「先关闭播放页」的提示。"""
    import shutil

    target = Path(path)
    if not target.exists():
        return False
    try:
        shutil.rmtree(target)
    except OSError as exc:
        raise WriteGuardError(
            target,
            _reason_of(exc),
            code=_code_of(exc),
            hint=_LOCKED_HINT,
        ) from exc
    return True


def join_warnings(notes: Iterable[str]) -> str:
    """把多条降级说明合成一句，给界面/日志用。"""
    items = [str(note).strip() for note in notes if str(note or "").strip()]
    return "；".join(items)
