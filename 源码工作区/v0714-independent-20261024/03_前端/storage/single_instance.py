"""进程级单实例锁：防止两个客户端同时启动。

背景（2026-11-20 现场）：学生截图「127.0.0.1 未发送任何数据」。实测同一台机器上
有两个 StudyCheck.exe 同时活着，都绑到了 8765 —— Windows 的
``HTTPServer.allow_reuse_address=True`` 让第二个进程也能绑上同一端口，
原来的「绑不上再退随机端口」根本不触发。两个实例 session_token 各自随机、
WebView2 的 user-data-dir 又共用，请求被分到另一实例就拿到空响应。

端口探活（web_desktop_app._already_running）无法拦住「几乎同时双击两次」：
两个进程都在对方监听之前完成探活，于是都往下走。这里用**内核级命名互斥体**：

- Windows：``CreateMutexW`` 一个固定名字，第二个进程 ``GetLastError()==ERROR_ALREADY_EXISTS``
  即判定已有实例。互斥体是内核对象，进程崩溃/退出时系统自动释放，
  不会像锁文件那样留下「进程死了锁还在」的僵尸锁。
- 非 Windows（测试/开发）：用一个进程内持有的排他文件句柄，进程退出自动释放。

锁必须在整个 ``main()`` 生命周期内持有，因此返回的是 guard 对象而非上下文管理器；
调用方把它存在局部变量里，函数结束/进程退出即释放。拿不到锁返回 ``None``。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

MUTEX_NAME = "Local\\StudyCheck_SingleInstance_v1"
ERROR_ALREADY_EXISTS = 183


class InstanceGuard:
    """持有单实例锁的守卫；对象释放即解锁（进程退出系统也会回收）。"""

    def __init__(self, release: Any) -> None:
        self._release = release
        self._released = False

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        try:
            self._release()
        except Exception:
            pass


def _acquire_windows() -> InstanceGuard | None:
    import ctypes

    kernel32 = ctypes.windll.kernel32
    create_mutex = kernel32.CreateMutexW
    create_mutex.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    create_mutex.restype = ctypes.c_void_p
    get_last_error = kernel32.GetLastError
    get_last_error.argtypes = []
    get_last_error.restype = ctypes.c_uint32
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = [ctypes.c_void_p]
    close_handle.restype = ctypes.c_bool

    handle = create_mutex(None, True, MUTEX_NAME)
    if not handle:
        # 连互斥体都创建不出来是正常的降级场景（权限/沙箱）：宁可放行，
        # 也不要因为保护措施本身把学生挡在门外。端口探活仍是第二道防线。
        return InstanceGuard(lambda: None)
    if get_last_error() == ERROR_ALREADY_EXISTS:
        close_handle(handle)
        return None
    return InstanceGuard(lambda: close_handle(handle))


def _acquire_posix(lock_path: Path) -> InstanceGuard | None:
    import fcntl

    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(lock_path, "a+b")
    except OSError:
        return InstanceGuard(lambda: None)
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return InstanceGuard(handle.close)


def acquire_instance_lock(lock_path: Path | None = None) -> InstanceGuard | None:
    """拿到锁返回 guard（需持有到进程结束）；已有实例返回 ``None``。

    ``lock_path`` 只用于非 Windows 兜底；不传时放在系统临时目录。
    """
    if os.name == "nt":
        return _acquire_windows()
    target = lock_path or (Path(os.environ.get("TEMP", "/tmp")) / "studycheck_single_instance.lock")
    return _acquire_posix(Path(target))
