"""跨进程文件锁。

进程内线程锁（`threading.RLock`）挡不住「软件开了两个窗口」「学生双击两次」
「更新器与主程序同时写」这类情况。作业答案与学习进度都是「读-改-写」，
两个进程同时写就会互相覆盖，表现是「刚填的答案没了」。

这里用系统级文件锁把临界区串起来：
- Windows：`msvcrt.locking`（非阻塞轮询 + 超时）
- POSIX：`fcntl.flock`

锁文件与目标文件同目录、同名加 `.lock`，不删除——删除会引入「A 刚释放、
B 拿到旧 inode 的锁」这类竞态。留一个 0 字节文件比丢数据便宜得多。
"""

from __future__ import annotations

import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

if os.name == "nt":  # pragma: no branch
    import msvcrt
else:  # pragma: no cover - 主要运行环境是 Windows
    import fcntl

DEFAULT_LOCK_TIMEOUT_SECONDS = 10.0


class FileLockTimeout(RuntimeError):
    """等锁超时：调用方应提示「另一个窗口正在保存」，而不是静默失败。"""


def _lock(handle) -> None:
    if os.name == "nt":
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:  # pragma: no cover
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(handle) -> None:
    if os.name == "nt":
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:  # pragma: no cover
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextmanager
def exclusive_file_lock(
    target: Path,
    *,
    timeout: float = DEFAULT_LOCK_TIMEOUT_SECONDS,
) -> Iterator[None]:
    """对 `target` 的写入加跨进程互斥锁。超时抛 :class:`FileLockTimeout`。"""
    target = Path(target)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        # 目录都建不出来时，让上层的真实写错误去报，这里不掩盖。
        yield
        return
    lock_path = target.with_name(f"{target.name}.lock")
    handle = open(lock_path, "a+b")
    acquired = False
    try:
        # Windows 的 msvcrt 需要锁区内有字节可锁；空文件先补一个字节。
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
            os.fsync(handle.fileno())
        deadline = time.monotonic() + max(0.1, float(timeout))
        while True:
            try:
                _lock(handle)
                acquired = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise FileLockTimeout(
                        f"另一个窗口正在保存 {target.name}，请稍等一秒再试。"
                    )
                time.sleep(0.05)
        yield
    finally:
        if acquired:
            try:
                _unlock(handle)
            except OSError:
                pass
        handle.close()
