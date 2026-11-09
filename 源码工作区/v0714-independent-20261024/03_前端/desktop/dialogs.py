from __future__ import annotations

import tkinter as tk
import json
from datetime import datetime
from tkinter import messagebox, scrolledtext, ttk
from typing import Any, Callable

from learning import progress_store, view_model
from workflows import learning_progress, runtime_context


def _format_path(value: Any) -> str:
    text = str(value or "").strip()
    return text or "暂无"


def _format_seconds(value: Any) -> str:
    try:
        seconds = max(0, int(float(value or 0)))
    except Exception:
        seconds = 0
    minute, second = divmod(seconds, 60)
    hour, minute = divmod(minute, 60)
    if hour:
        return f"{hour}:{minute:02d}:{second:02d}"
    return f"{minute}:{second:02d}"


def check_toggle(
    parent: tk.Widget,
    *,
    text: str,
    variable: tk.BooleanVar,
    style: str = "Secondary.TButton",
) -> ttk.Button:
    button = ttk.Button(parent, style=style)

    def sync_text() -> None:
        mark = "\u2705" if variable.get() else "\u25a1"
        button.configure(text=f"{mark} {text}")

    def toggle() -> None:
        variable.set(not variable.get())
        sync_text()

    variable.trace_add("write", lambda *_: sync_text())
    button.configure(command=toggle)
    sync_text()
    return button


class OperationGuideDialog(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Tk,
        hide_on_startup: bool = False,
        on_close: Callable[[dict[str, bool]], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.result: dict[str, bool] | None = None
        self.on_close = on_close
        self.hide_on_startup_var = tk.BooleanVar(value=hide_on_startup)

        self.title("操作指南")
        self.geometry("620x500")
        self.minsize(580, 460)
        self.resizable(True, True)
        self.protocol("WM_DELETE_WINDOW", self._close)

        frame = ttk.Frame(self, padding=24)
        frame.pack(fill=tk.BOTH, expand=True)
        frame.columnconfigure(1, weight=1)

        ttk.Label(frame, text="操作指南", font=("Microsoft YaHei UI", 16, "bold")).grid(
            row=0,
            column=0,
            columnspan=2,
            sticky=tk.W,
            pady=(0, 18),
        )

        steps = [
            ("1", "填写姓名和学校。"),
            ("2", "检测 Codex CLI 状态，成功后再进行 md 解析。"),
            ("3", "解析 md 文件。"),
            ("4", "等待视频下载完成，播放并填写作业。"),
            ("5", "选择提交时间，Codex 自查范围取决于提交时间。"),
            ("6", "点击“自查并提交”。"),
        ]
        for row, (number, text) in enumerate(steps, start=1):
            badge = ttk.Label(frame, text=number, font=("Microsoft YaHei UI", 12, "bold"), width=3, anchor=tk.CENTER)
            badge.grid(row=row, column=0, sticky=tk.N, padx=(0, 12), pady=7)
            ttk.Label(frame, text=text, font=("Microsoft YaHei UI", 12), wraplength=490).grid(
                row=row,
                column=1,
                sticky=tk.W,
                pady=7,
            )

        check_toggle(
            frame,
            text="我已熟悉，以后启动不再弹出",
            variable=self.hide_on_startup_var,
        ).grid(row=7, column=0, columnspan=2, sticky=tk.W, pady=(18, 0))

        actions = ttk.Frame(frame)
        actions.grid(row=8, column=0, columnspan=2, sticky=tk.EW, pady=(20, 0))
        ttk.Button(actions, text="我知道了", command=self._close).pack(side=tk.RIGHT)

        self.bind("<Return>", lambda _event: self._close())
        self.after(50, self.focus_force)

    def _close(self) -> None:
        self.result = {"hide_on_startup": bool(self.hide_on_startup_var.get())}
        if self.on_close:
            self.on_close(self.result)
        self.destroy()


class LearningHomeworkDialog(tk.Toplevel):
    def __init__(self, parent: tk.Tk, markdown_path, item: dict[str, Any], existing: dict[str, Any]) -> None:
        super().__init__(parent)
        self.parent = parent
        self.markdown_path = markdown_path
        self.item = item
        self.fields = progress_store.homework_fields(markdown_path)
        self.title("填写作业（无需视频）")
        self.geometry("760x620")
        self.transient(parent)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        ttk.Label(self, text="此任务不含视频，无需下载，可直接填写作业。", font=("Microsoft YaHei UI", 12, "bold")).grid(
            row=0, column=0, sticky=tk.W, padx=16, pady=(16, 8)
        )
        form = ttk.Frame(self, padding=16)
        form.grid(row=1, column=0, sticky=tk.NSEW)
        form.columnconfigure(0, weight=1)
        self.texts: dict[str, tk.Text] = {}
        for row, field in enumerate(self.fields):
            key = str(field.get("key") or "")
            ttk.Label(form, text=str(field.get("label") or key), font=("Microsoft YaHei UI", 10, "bold")).grid(
                row=row * 2, column=0, sticky=tk.W, pady=(0, 4)
            )
            text = tk.Text(form, height=5, wrap=tk.WORD)
            text.grid(row=row * 2 + 1, column=0, sticky=tk.NSEW, pady=(0, 12))
            text.insert("1.0", str(existing.get(key) or ""))
            self.texts[key] = text
        actions = ttk.Frame(self, padding=(16, 0, 16, 16))
        actions.grid(row=2, column=0, sticky=tk.EW)
        self.status = tk.StringVar(value="草稿会在点击保存后写入本地作业文件。")
        ttk.Label(actions, textvariable=self.status).pack(side=tk.LEFT)
        ttk.Button(actions, text="保存作业", command=self._save).pack(side=tk.RIGHT)
        ttk.Button(actions, text="关闭", command=self.destroy).pack(side=tk.RIGHT, padx=(0, 8))

    def _save(self) -> None:
        payload = {key: widget.get("1.0", tk.END).strip() for key, widget in self.texts.items()}
        try:
            learning_progress.save_video_homework(self.markdown_path, str(self.item["id"]), payload)
        except Exception as exc:
            self.status.set(str(exc))
            return
        self.status.set("作业已保存。")
        try:
            self.parent.schedule_learning_video_list_refresh(sync=True, delay_ms=0, notify=False)
        except Exception:
            pass


class StudentProfileDialog(tk.Toplevel):
    def __init__(self, parent: tk.Tk, student_name: str = "", school_name: str = "") -> None:
        super().__init__(parent)
        self.result: dict[str, str] | None = None
        self.cancelled = False
        self.student_name_var = tk.StringVar(value=student_name)
        self.school_name_var = tk.StringVar(value=school_name)

        self.title("填写资料")
        self.geometry("520x330")
        self.minsize(500, 320)
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        frame = ttk.Frame(self, padding=20)
        frame.pack(fill=tk.BOTH, expand=True)
        frame.columnconfigure(1, weight=1)

        ttk.Label(frame, text="填写资料", font=("Microsoft YaHei UI", 14, "bold")).grid(
            row=0,
            column=0,
            columnspan=2,
            sticky=tk.W,
            pady=(0, 8),
        )
        ttk.Label(frame, text="后续作业提交会使用这里填写的姓名（实名）和学校。").grid(
            row=1,
            column=0,
            columnspan=2,
            sticky=tk.W,
            pady=(0, 14),
        )
        ttk.Label(frame, text="姓名（实名）").grid(row=2, column=0, sticky=tk.W, padx=(0, 10), pady=7)
        self.student_entry = ttk.Entry(frame, textvariable=self.student_name_var)
        self.student_entry.grid(row=2, column=1, sticky=tk.EW, pady=7)
        ttk.Label(frame, text="学校").grid(row=3, column=0, sticky=tk.W, padx=(0, 10), pady=7)
        self.school_entry = ttk.Entry(frame, textvariable=self.school_name_var)
        self.school_entry.grid(row=3, column=1, sticky=tk.EW, pady=7)
        ttk.Label(frame, text="学校请填写全称，不要填写简称。").grid(
            row=4,
            column=1,
            sticky=tk.W,
            pady=(0, 10),
        )

        actions = ttk.Frame(frame)
        actions.grid(row=5, column=0, columnspan=2, sticky=tk.EW, pady=(8, 0))
        ttk.Button(actions, text="保存", command=self._save).pack(side=tk.RIGHT)

        self.bind("<Return>", lambda _event: self._save())
        self.after(50, self._focus_first_empty)
        self.wait_window()

    def _focus_first_empty(self) -> None:
        if not self.student_name_var.get().strip():
            self.student_entry.focus_set()
        else:
            self.school_entry.focus_set()

    def _save(self) -> None:
        student_name = self.student_name_var.get().strip()
        school_name = self.school_name_var.get().strip()
        if not student_name or not school_name:
            messagebox.showwarning("资料不完整", "请填写姓名（实名）和学校。", parent=self)
            return
        self.result = {
            "student_name": student_name,
            "school_name": school_name,
        }
        self.destroy()

    def _on_close(self) -> None:
        self.cancelled = True
        self.destroy()


class LearningEvidenceDialog(tk.Toplevel):
    def __init__(self, parent: tk.Tk, item: dict[str, Any]) -> None:
        super().__init__(parent)
        self.title("学习证据详情")
        self.geometry("760x620")
        self.minsize(640, 460)
        self.transient(parent)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        title = str(item.get("title") or item.get("name") or "未命名视频")
        ttk.Label(self, text=title, font=("Microsoft YaHei UI", 13, "bold")).grid(
            row=0, column=0, sticky=tk.W, padx=16, pady=(16, 8)
        )

        content = scrolledtext.ScrolledText(self, wrap=tk.WORD, font=("Microsoft YaHei UI", 10), padx=12, pady=12)
        content.grid(row=1, column=0, sticky=tk.NSEW, padx=16, pady=(0, 12))
        content.insert(tk.END, self._build_text(item))
        content.configure(state=tk.DISABLED)

        actions = ttk.Frame(self)
        actions.grid(row=2, column=0, sticky=tk.EW, padx=16, pady=(0, 14))
        ttk.Button(actions, text="复制详情", command=lambda: self._copy_text(content)).pack(side=tk.LEFT)
        ttk.Button(actions, text="关闭", command=self.destroy).pack(side=tk.RIGHT)

        self.lift()
        self.focus_force()

    def _build_text(self, item: dict[str, Any]) -> str:
        summary = progress_store.watch_summary(item)
        homework_files = item.get("homework_files") if isinstance(item.get("homework_files"), dict) else {}
        sessions = item.get("watch_sessions") if isinstance(item.get("watch_sessions"), dict) else {}

        lines = [
            "基本信息",
            f"视频 ID：{item.get('id') or '暂无'}",
            f"来源：{item.get('source') or item.get('platform') or '暂无'}",
            f"链接：{item.get('url') or item.get('link') or '暂无'}",
            f"本地视频：{_format_path(item.get('local_video_path') or item.get('video_path'))}",
            f"记录目录：{_format_path(item.get('task_dir'))}",
            "",
            "观看记录",
            f"状态：{'已完成' if item.get('completed') else '未完成'}",
            f"完成时间：{item.get('completed_at') or '暂无'}",
            f"视频时长：{_format_seconds(summary.get('duration_seconds'))}",
            f"有效观看：{_format_seconds(summary.get('effective_watch_seconds'))}",
            f"观看比例：{view_model.format_ratio(summary.get('effective_watch_ratio'))}",
            f"最大进度：{view_model.format_ratio(summary.get('max_position_ratio'))}",
            f"最近记录：{summary.get('last_event_at') or '暂无'}",
            f"观看会话数：{len(sessions)}",
            "",
            "作业记录",
            f"作业状态：{progress_store.homework_status_text(item)}",
            f"作业更新时间：{item.get('homework_updated_at') or '暂无'}",
        ]
        if homework_files:
            lines.append("作业文件：")
            for name, path in homework_files.items():
                lines.append(f"- {name}：{path}")
        else:
            lines.append("作业文件：暂无")

        lines.extend(
            [
                "",
                "原始证据数据",
                json.dumps(item, ensure_ascii=False, indent=2, default=str),
            ]
        )
        return "\n".join(lines)

    def _copy_text(self, widget: scrolledtext.ScrolledText) -> None:
        content = widget.get("1.0", tk.END).strip()
        self.clipboard_clear()
        self.clipboard_append(content)
        messagebox.showinfo("已复制", "学习证据详情已复制。", parent=self)


class ResultDialog(tk.Toplevel):
    def __init__(self, parent: tk.Tk, title: str, content: str) -> None:
        super().__init__(parent)
        self.title(title)
        self.geometry("820x620")
        self.minsize(660, 460)
        self.transient(parent)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        ttk.Label(self, text=title, font=("Microsoft YaHei UI", 13, "bold")).grid(
            row=0, column=0, sticky=tk.W, padx=16, pady=(16, 8)
        )
        self.text = scrolledtext.ScrolledText(self, wrap=tk.WORD, font=("Microsoft YaHei UI", 10), padx=12, pady=12)
        self.text.grid(row=1, column=0, sticky=tk.NSEW, padx=16, pady=(0, 12))
        self.text.insert(tk.END, content)
        self.text.configure(state=tk.DISABLED)

        actions = ttk.Frame(self)
        actions.grid(row=2, column=0, sticky=tk.EW, padx=16, pady=(0, 14))
        ttk.Button(actions, text="复制结果", command=self.copy_result).pack(side=tk.LEFT)
        ttk.Button(actions, text="关闭", command=self.destroy).pack(side=tk.RIGHT)
        self.lift()
        self.focus_force()

    def copy_result(self) -> None:
        content = self.text.get("1.0", tk.END).strip()
        self.clipboard_clear()
        self.clipboard_append(content)
        messagebox.showinfo("已复制", "结果内容已复制。", parent=self)

    def set_content(self, content: str) -> None:
        self.text.configure(state=tk.NORMAL)
        self.text.delete("1.0", tk.END)
        self.text.insert(tk.END, content)
        self.text.configure(state=tk.DISABLED)


class TextPreviewDialog(tk.Toplevel):
    def __init__(self, parent: tk.Tk, title: str, text: str) -> None:
        super().__init__(parent)
        self.title(title)
        self.geometry("760x560")
        self.minsize(620, 420)
        self.transient(parent)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        box = scrolledtext.ScrolledText(self, wrap=tk.WORD, font=("Microsoft YaHei UI", 10), padx=12, pady=12)
        box.grid(row=0, column=0, sticky=tk.NSEW, padx=12, pady=12)
        box.insert(tk.END, text)
        box.configure(state=tk.DISABLED)
        ttk.Button(self, text="关闭", command=self.destroy).grid(row=1, column=0, pady=(0, 12))


class LogViewerDialog(tk.Toplevel):
    def __init__(self, parent: tk.Tk, content: str) -> None:
        super().__init__(parent)
        self.parent = parent
        self.title("完整运行日志")
        self.geometry("980x680")
        self.minsize(760, 480)
        ttk.Label(self, text="这里会显示完整技术日志，适合老师或管理员排查问题。").pack(anchor=tk.W, padx=12, pady=(12, 4))
        self.text = scrolledtext.ScrolledText(
            self,
            wrap=tk.WORD,
            bd=0,
            relief=tk.FLAT,
            background="#101a17",
            foreground="#e7f0e7",
            insertbackground="#e7f0e7",
            font=("Consolas", 10),
        )
        self.text.pack(fill=tk.BOTH, expand=True, padx=12, pady=8)
        self.text.insert(tk.END, content)
        self.text.see(tk.END)
        self.text.bind("<MouseWheel>", self._on_mousewheel, add="+")
        actions = ttk.Frame(self)
        actions.pack(fill=tk.X, padx=12, pady=(0, 12))
        ttk.Button(actions, text="导出日志 txt", command=self.export_log).pack(side=tk.LEFT)
        ttk.Button(actions, text="复制日志", command=self.copy_log).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(actions, text="关闭", command=self.destroy).pack(side=tk.RIGHT)
        self.transient(parent)

    def append_text(self, text: str) -> None:
        self.text.insert(tk.END, text)
        self.text.see(tk.END)

    def _on_mousewheel(self, event: tk.Event) -> str:
        self.text.yview_scroll(int(-event.delta / 120), "units")
        return "break"

    def copy_log(self) -> None:
        content = self.text.get("1.0", tk.END).strip()
        self.parent.clipboard_clear()
        self.parent.clipboard_append(content)
        messagebox.showinfo("已复制", "完整日志已复制到剪贴板。")

    def export_log(self) -> None:
        runtime_context.LOGS_DIR.mkdir(parents=True, exist_ok=True)
        path = runtime_context.LOGS_DIR / f"run-log-{datetime.now().strftime('%Y%m%d-%H%M%S')}.txt"
        path.write_text(self.text.get("1.0", tk.END), encoding="utf-8")
        messagebox.showinfo("已导出", f"日志已导出：\n{path}")
