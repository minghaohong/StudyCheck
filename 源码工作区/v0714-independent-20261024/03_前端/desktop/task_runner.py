from __future__ import annotations

import queue
import threading
import tkinter as tk
from collections.abc import Callable
from tkinter import messagebox
from typing import Any


class TkTaskRunner:
    def __init__(self, root: tk.Misc, on_error: Callable[[BaseException], None] | None = None) -> None:
        self.root = root
        self.on_error = on_error
        self._main_thread_id = threading.get_ident()
        self._queue: queue.Queue[tuple[Callable[..., Any], tuple[Any, ...], dict[str, Any]]] = queue.Queue()
        self._drain_scheduled = False

    def run_thread(self, target: Callable[..., Any], *args: Any, name: str | None = None) -> threading.Thread:
        thread = threading.Thread(target=target, args=args, daemon=True, name=name)
        thread.start()
        return thread

    def is_main_thread(self) -> bool:
        return threading.get_ident() == self._main_thread_id

    def call_soon(self, callback: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        self._queue.put((callback, args, kwargs))

    def drain(self) -> None:
        self._drain_scheduled = False
        while True:
            try:
                callback, args, kwargs = self._queue.get_nowait()
            except queue.Empty:
                break
            try:
                callback(*args, **kwargs)
            except Exception as exc:
                self._handle_callback_error(exc)

    def start_polling(self, interval_ms: int = 50) -> None:
        if self._drain_scheduled:
            return
        self._drain_scheduled = True

        def poll() -> None:
            self.drain()
            self._drain_scheduled = True
            self.root.after(interval_ms, poll)

        self.root.after(interval_ms, poll)

    def set_var(self, variable: tk.Variable, value: Any) -> None:
        if self.is_main_thread():
            variable.set(value)
            return
        self.call_soon(variable.set, value)

    def set_attr(self, target: Any, name: str, value: Any) -> None:
        if self.is_main_thread():
            setattr(target, name, value)
            return
        self.call_soon(setattr, target, name, value)

    def show_info(self, title: str, message: str) -> None:
        self.call_soon(messagebox.showinfo, title, message)

    def show_warning(self, title: str, message: str) -> None:
        self.call_soon(messagebox.showwarning, title, message)

    def show_error(self, title: str, message: str) -> None:
        self.call_soon(messagebox.showerror, title, message)

    def _handle_callback_error(self, exc: BaseException) -> None:
        if self.on_error is not None:
            try:
                self.on_error(exc)
                return
            except Exception:
                pass
        try:
            messagebox.showerror("界面更新失败", "界面刷新时出现异常，请关闭软件后重新打开。")
        except Exception:
            pass
