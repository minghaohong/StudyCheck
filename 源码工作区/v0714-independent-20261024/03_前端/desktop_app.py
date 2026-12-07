from __future__ import annotations

import atexit
import json
import os
import re
import threading
import time
import traceback
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk
from typing import Any

import app_logging
from desktop.dialogs import (
    LearningEvidenceDialog,
    LearningHomeworkDialog,
    LogViewerDialog,
    OperationGuideDialog,
    StudentProfileDialog,
    TextPreviewDialog,
)
from desktop.codex_setup_controller import CodexSetupController
from desktop.download_controller import DownloadController
from desktop.playback_controller import PlaybackController
from desktop.result_controller import ResultController
from desktop import student_view
from desktop.submit_controller import SubmitController
from desktop.task_runner import TkTaskRunner
from desktop.update_controller import UpdateController
from learning import file_locator, progress_store, video_items, view_model
from services.codex_cli_runtime import CodexProcessCancelled
from services import video_service
from storage import config_store, runtime_utils, startup_storage_check, submission_store
from workflows import cloud_status, codex_setup, course_view, import_md, learning_progress, platform_reminders, runtime_context, submit_review


_INSTANCE_LOCK_HANDLE: Any | None = None
_INSTANCE_MUTEX_HANDLE: Any | None = None
PLAYBACK_SESSIONS_PATH = runtime_context.DATA_DIR / "playback_sessions.json"
WINDOWS_APP_ID = "StudyCheck.LearningHomeworkSelfCheck.Debug"


def acquire_single_instance_lock() -> bool:
    """Keep only one desktop app instance open on Windows."""
    global _INSTANCE_LOCK_HANDLE, _INSTANCE_MUTEX_HANDLE
    if os.name != "nt":
        return True
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        handle = kernel32.CreateMutexW(None, True, "Local\\StudyCheckDesktopAppSingleInstance")
        last_error = ctypes.get_last_error()
        if not handle:
            return True
        if last_error == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            return False
        _INSTANCE_MUTEX_HANDLE = handle
    except Exception:
        _INSTANCE_MUTEX_HANDLE = None
    try:
        import msvcrt

        runtime_context.ensure_dirs()
        lock_path = runtime_context.DATA_DIR / "StudyCheck.lock"
        handle = lock_path.open("a+b")
        handle.seek(0)
        if not handle.read(1):
            handle.seek(0)
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            handle.close()
            return False
        handle.seek(0)
        handle.truncate()
        handle.write(str(os.getpid()).encode("ascii", errors="ignore"))
        handle.flush()
        handle.seek(0)
        _INSTANCE_LOCK_HANDLE = handle
        return True
    except Exception:
        return True


def release_single_instance_lock() -> None:
    global _INSTANCE_LOCK_HANDLE, _INSTANCE_MUTEX_HANDLE
    if os.name == "nt":
        if _INSTANCE_LOCK_HANDLE is not None:
            try:
                import msvcrt

                _INSTANCE_LOCK_HANDLE.seek(0)
                msvcrt.locking(_INSTANCE_LOCK_HANDLE.fileno(), msvcrt.LK_UNLCK, 1)
            except Exception:
                pass
            try:
                _INSTANCE_LOCK_HANDLE.close()
            except Exception:
                pass
        if _INSTANCE_MUTEX_HANDLE is not None:
            try:
                import ctypes

                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.ReleaseMutex(_INSTANCE_MUTEX_HANDLE)
                kernel32.CloseHandle(_INSTANCE_MUTEX_HANDLE)
            except Exception:
                pass
    _INSTANCE_LOCK_HANDLE = None
    _INSTANCE_MUTEX_HANDLE = None


atexit.register(release_single_instance_lock)


class HomeworkDesktopApp(tk.Tk):
    def __init__(self) -> None:
        self._set_windows_app_user_model_id()
        super().__init__()
        runtime_context.ensure_dirs()
        self.title("学习作业自查助手")
        self.geometry("1220x820")
        self.minsize(1080, 720)
        self.resizable(True, True)
        self._fullscreen = False
        self._windowed_geometry = "1220x820"
        self.fullscreen_button_text = tk.StringVar(value="全屏")
        self._body_scroll_pixels = 0.0
        self._body_scroll_after_id: str | None = None
        self._responsive_after_id: str | None = None
        self._responsive_pending_width = 0
        icon_path = runtime_context.SYSTEM_DIR / "assets" / "app_icon.ico"
        if icon_path.exists():
            self.iconbitmap(str(icon_path))
        self.asset_images: dict[str, tk.PhotoImage] = {}
        reminder_icon_path = runtime_context.SYSTEM_DIR / "assets" / "app_icon_24.png"
        if reminder_icon_path.exists():
            self.asset_images["reminder"] = tk.PhotoImage(file=str(reminder_icon_path))
        ocean_bg_path = runtime_context.SYSTEM_DIR / "assets" / "ocean-bg.png"
        if ocean_bg_path.exists():
            try:
                self.asset_images["ocean_bg"] = tk.PhotoImage(file=str(ocean_bg_path))
            except Exception:
                self.asset_images["ocean_bg"] = None
        self.learning_md_path = tk.StringVar()
        self.learning_storage_dir = tk.StringVar(value=str(video_service.downloads_dir()))
        self.learning_storage_text = tk.StringVar()
        self.learning_day_scope = tk.StringVar(value=video_items.LEARNING_ALL_DAYS_KEY)
        self.video_cookie_mode = tk.StringVar(value="自动下载，失败时引导登录")
        self.video_cookies_file = tk.StringVar()
        self.learning_day_options: list[dict[str, str]] = []
        self.video_cookie_options = [
            {"label": "自动下载，失败时引导登录", "value": ""},
            {"label": "使用 Edge 登录信息", "value": "edge"},
            {"label": "使用 Chrome 登录信息", "value": "chrome"},
            {"label": "使用登录信息文件", "value": "file"},
        ]
        self.learning_day_combobox: ttk.Combobox | None = None
        self.video_download_status = tk.StringVar(value="未选择学习任务 md")
        self.learning_error_text = tk.StringVar()
        self.learning_cleanup_error_signature: tuple[str, ...] = ()
        self.learning_cleanup_error_message = ""
        self.learning_progress_text = tk.StringVar(value="学习进度：0/0")
        self.learning_evidence_text = tk.StringVar(value="学习证据：请选择一个视频")
        self.learning_requirements_text = tk.StringVar(value="结构化要求：未导入 md")
        self.next_step_text = tk.StringVar(value="下一步：先选择老师发的 md 文件。")
        self.learning_items: list[dict[str, Any]] = []
        self.student_id = tk.StringVar()
        self.class_name = tk.StringVar()
        self.source_kind = tk.StringVar(value="learning_course")
        self.delete_videos_after_submit = tk.BooleanVar(value=False)
        self.status_text = tk.StringVar(value="就绪")
        self.codex_progress_text = tk.StringVar(value="Codex 检测：未开始")
        self.codex_check_running = False
        self.codex_check_started_at: float | None = None
        self.codex_check_last_progress_at: float | None = None
        self.codex_install_running = False
        self.current_result_available = False
        self.startup_codex_check_done = False
        self.video_download_running = False
        self.video_download_requires_restart = False
        self.learning_list_refresh_running = False
        self.learning_list_refresh_pending = False
        self.learning_list_refresh_notify = False
        self.learning_list_refresh_after_id: str | None = None
        self.learning_list_refresh_last_at = 0.0
        self.learning_md_loading = False
        self.learning_md_pending_parse = False
        self.learning_md_cancel_event: threading.Event | None = None
        self.ui_state_save_after_id: str | None = None
        self.learning_md_started_at = 0.0
        self.learning_md_last_heartbeat = 0
        self.learning_md_load_mode = ""
        self.learning_md_active_path = ""
        self.douyin_cookie_capture_running = False
        self.codex_probe_timeout_seconds = 120
        self.log_viewer: LogViewerDialog | None = None
        self.log_buffer: list[str] = []
        self.full_log_buffer: list[str] = []
        self.full_log_lines: list[str] = []
        self.log_flush_scheduled = False
        self.full_log_flush_scheduled = False
        self.log_lock = threading.Lock()
        self.task_runner = TkTaskRunner(self, on_error=self._handle_task_runner_error)
        self.task_runner.start_polling()
        self.codex_setup_controller = CodexSetupController(self)
        self.download_controller = DownloadController(self)
        self.result_controller = ResultController(self)
        self.submit_controller = SubmitController(self)
        self.update_controller = UpdateController(self)
        self.playback = PlaybackController(
            sessions_path=PLAYBACK_SESSIONS_PATH,
            log_callback=self._append_log,
            run_on_ui=self.task_runner.call_soon,
            refresh_learning_list=lambda: self.schedule_learning_video_list_refresh(sync=False),
            student_context_provider=lambda: self.result_controller.current_context(show_message=False),
            timer_status_callback=lambda result: __import__("desktop.timer_feature", fromlist=["render_timer_result"]).render_timer_result(self, result),
            # 0.15.0 C 轨：首次使用摄像头监测时的知情同意弹窗（点“同意”才开启）。
            consent_prompt=lambda text: messagebox.askyesno("摄像头监测", text),
        )
        self.playback_tokens = self.playback.tokens
        self.formal_codex_waiting = False
        self.formal_codex_started_at = 0.0
        self.formal_codex_last_heartbeat = 0
        self.daily_reminder_text = tk.StringVar(value="未连接云端，今日提交提醒暂未启用。")
        self.daily_reminder_detail: dict[str, Any] = {}
        self.update_status_text = tk.StringVar(value=f"版本：v{config_store.APP_VERSION}")
        self.update_check_running = False
        self.update_required = False
        self.update_manifest = None
        self.update_last_checked_date = ""
        self.update_last_notified_version = ""
        self.student_profile_completed = False
        self.hide_operation_guide_on_startup = tk.BooleanVar(value=False)
        self.operation_guide_dialog: OperationGuideDialog | None = None
        self._build_style()
        self._build_ui()
        self._load_settings()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.bind("<F11>", self.toggle_fullscreen)
        self.bind("<Escape>", self.exit_fullscreen)
        self.after(50, self.prompt_student_profile_if_needed)
        self.after(220, self.prompt_operation_guide_if_needed)
        self.after(100, self.start_background_startup_init)
        self.after(900, self.start_startup_codex_check)
        self.after(500, self.start_daily_reminder_check)
        self.after(2500, self.start_update_check)

    @staticmethod
    def _set_windows_app_user_model_id() -> None:
        if os.name != "nt":
            return
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(WINDOWS_APP_ID)
        except Exception:
            pass

    def _build_style(self) -> None:
        # 浅色学习工作台：低对比背景、白色卡片、统一蓝色主操作。
        self.configure(bg="#F3F6FA")
        style = ttk.Style(self)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("App.TFrame", background="#F3F6FA")
        style.configure("Hero.TFrame", background="#FFFFFF")
        style.configure("Card.TFrame", background="#FFFFFF", relief=tk.FLAT)
        style.configure("Panel.TFrame", background="#FFFFFF", relief=tk.FLAT)
        style.configure("Soft.TFrame", background="#EAF4F8")
        style.configure("Stepper.TFrame", background="#E8F1F5")
        style.configure("Step.TFrame", background="#FFFFFF")
        style.configure("StepDot.TLabel", background="#2E8CA6", foreground="#FFFFFF", font=("Microsoft YaHei UI", 10, "bold"))
        style.configure("StepTitle.TLabel", background="#FFFFFF", foreground="#0F3A50", font=("Microsoft YaHei UI", 10, "bold"))
        style.configure("StepText.TLabel", background="#FFFFFF", foreground="#7A95A3", font=("Microsoft YaHei UI", 8))
        style.configure("Workbench.TFrame", background="#F3F6FA")
        style.configure("StatusPanel.TFrame", background="#F6FAFC")
        style.configure("SubmitPanel.TFrame", background="#EFF8F6")
        style.configure("DownloadPanel.TFrame", background="#F1F8FC")
        style.configure("ReminderNeutral.TFrame", background="#F6FAFC")
        style.configure("ReminderLoading.TFrame", background="#EFF6FC")
        style.configure("ReminderMissing.TFrame", background="#FDF1F1")
        style.configure("ReminderOk.TFrame", background="#EAF6EF")
        style.configure("TLabel", padding=(0, 2), background="#F3F6FA", foreground="#203042", font=("Microsoft YaHei UI", 10))
        style.configure("HeroTitle.TLabel", background="#FFFFFF", foreground="#172033", font=("Microsoft YaHei UI", 20, "bold"))
        style.configure("HeroSub.TLabel", background="#FFFFFF", foreground="#66758A", font=("Microsoft YaHei UI", 10))
        style.configure("PageTitle.TLabel", background="#F3F6FA", foreground="#172033", font=("Microsoft YaHei UI", 20, "bold"))
        style.configure("Status.TLabel", background="#FFFFFF", foreground="#16845B", font=("Microsoft YaHei UI", 10, "bold"))
        style.configure("CardTitle.TLabel", background="#FFFFFF", foreground="#0F3A50", font=("Microsoft YaHei UI", 13, "bold"))
        style.configure("CardText.TLabel", background="#FFFFFF", foreground="#3A5A6A", font=("Microsoft YaHei UI", 10))
        style.configure("CardHint.TLabel", background="#FFFFFF", foreground="#7A95A3", font=("Microsoft YaHei UI", 9))
        style.configure("StatusPanelTitle.TLabel", background="#F6FAFC", foreground="#0F3A50", font=("Microsoft YaHei UI", 11, "bold"))
        style.configure("StatusPanelText.TLabel", background="#F6FAFC", foreground="#64748B", font=("Microsoft YaHei UI", 9))
        style.configure("SubmitPanelTitle.TLabel", background="#EFF8F6", foreground="#0F3A50", font=("Microsoft YaHei UI", 12, "bold"))
        style.configure("SubmitPanelText.TLabel", background="#EFF8F6", foreground="#3A5A6A", font=("Microsoft YaHei UI", 9))
        style.configure("DownloadPanelTitle.TLabel", background="#F1F8FC", foreground="#0F3A50", font=("Microsoft YaHei UI", 11, "bold"))
        style.configure("DownloadPanelText.TLabel", background="#F1F8FC", foreground="#3A5A6A", font=("Microsoft YaHei UI", 9))
        style.configure("TimelineCard.TFrame", background="#FBFCFE")
        style.configure("TimelineTitle.TLabel", background="#FBFCFE", foreground="#172033", font=("Microsoft YaHei UI", 13, "bold"))
        style.configure("TimelineText.TLabel", background="#FBFCFE", foreground="#526173", font=("Microsoft YaHei UI", 10))
        style.configure("ContextKey.TLabel", background="#FFFFFF", foreground="#7A95A3", font=("Microsoft YaHei UI", 9))
        style.configure("ContextValue.TLabel", background="#FFFFFF", foreground="#0F3A50", font=("Microsoft YaHei UI", 10))
        style.configure("ProgressSummary.TFrame", background="#EDF6F9")
        style.configure("ProgressSummaryTitle.TLabel", background="#EDF6F9", foreground="#0F3A50", font=("Microsoft YaHei UI", 12, "bold"))
        style.configure("ProgressSummaryText.TLabel", background="#EDF6F9", foreground="#3A5A6A", font=("Microsoft YaHei UI", 10))
        style.configure("NextStep.TLabel", background="#E7F3EC", foreground="#166534", font=("Microsoft YaHei UI", 10, "bold"))
        style.configure("ReminderNeutralDot.TLabel", background="#F6FAFC", foreground="#64748B", font=("Microsoft YaHei UI", 20, "bold"))
        style.configure("ReminderNeutralTitle.TLabel", background="#F6FAFC", foreground="#334155", font=("Microsoft YaHei UI", 12, "bold"))
        style.configure("ReminderNeutralText.TLabel", background="#F6FAFC", foreground="#3A5A6A", font=("Microsoft YaHei UI", 10))
        style.configure("ReminderLoadingDot.TLabel", background="#EFF6FC", foreground="#2563EB", font=("Microsoft YaHei UI", 20, "bold"))
        style.configure("ReminderLoadingTitle.TLabel", background="#EFF6FC", foreground="#1E3A8A", font=("Microsoft YaHei UI", 12, "bold"))
        style.configure("ReminderLoadingText.TLabel", background="#EFF6FC", foreground="#1E40AF", font=("Microsoft YaHei UI", 10))
        style.configure("ReminderMissingDot.TLabel", background="#FDF1F1", foreground="#E11D48", font=("Microsoft YaHei UI", 20, "bold"))
        style.configure("ReminderMissingTitle.TLabel", background="#FDF1F1", foreground="#9F1239", font=("Microsoft YaHei UI", 12, "bold"))
        style.configure("ReminderMissingText.TLabel", background="#FDF1F1", foreground="#9F1239", font=("Microsoft YaHei UI", 10))
        style.configure("ReminderOkDot.TLabel", background="#EAF6EF", foreground="#16A34A", font=("Microsoft YaHei UI", 20, "bold"))
        style.configure("ReminderOkTitle.TLabel", background="#EAF6EF", foreground="#166534", font=("Microsoft YaHei UI", 12, "bold"))
        style.configure("ReminderOkText.TLabel", background="#EAF6EF", foreground="#166534", font=("Microsoft YaHei UI", 10, "bold"))
        style.configure("ErrorText.TLabel", background="#FDF1F1", foreground="#B42318", font=("Microsoft YaHei UI", 10, "bold"))
        style.configure("ErrorBox.TFrame", background="#FDF1F1")
        style.configure("SoftText.TLabel", background="#EAF4F8", foreground="#35506B", font=("Microsoft YaHei UI", 10))
        style.configure("Field.TLabel", background="#FFFFFF", foreground="#0F3A50", font=("Microsoft YaHei UI", 10, "bold"))
        style.configure("TEntry", padding=(10, 8), font=("Microsoft YaHei UI", 10), fieldbackground="#FFFFFF", foreground="#203442")
        style.configure("TCombobox", padding=(10, 8), font=("Microsoft YaHei UI", 10), fieldbackground="#FFFFFF", foreground="#203442")
        style.configure("Treeview", font=("Microsoft YaHei UI", 10), rowheight=30, background="#FFFFFF", fieldbackground="#FFFFFF", foreground="#203442")
        style.configure("Treeview.Heading", font=("Microsoft YaHei UI", 10, "bold"), background="#E8F1F5", foreground="#0F3A50")
        style.configure("TButton", padding=(16, 9), font=("Microsoft YaHei UI", 10), background="#E8F1F5", foreground="#0F3A50", borderradius=10)
        style.configure("Accent.TButton", padding=(22, 11), font=("Microsoft YaHei UI", 11, "bold"), background="#2563EB", foreground="#FFFFFF", bordercolor="#2563EB", borderradius=12)
        style.configure("Secondary.TButton", padding=(16, 9), font=("Microsoft YaHei UI", 10), background="#F4F7FA", foreground="#334155", bordercolor="#D7E0EA", borderradius=10)
        style.configure("TCheckbutton", background="#FBFCFE", foreground="#526173", font=("Microsoft YaHei UI", 9))
        style.map(
            "Accent.TButton",
            background=[("disabled", "#AFC7F8"), ("pressed", "#1D4ED8"), ("active", "#1E55D5")],
            foreground=[("disabled", "#F2F6F7")],
            bordercolor=[("disabled", "#AFC7F8")],
        )
        style.map(
            "Secondary.TButton",
            background=[("disabled", "#F0F4F5"), ("pressed", "#D3DEE1"), ("active", "#DCE9ED")],
            foreground=[("disabled", "#9AA8AD")],
            bordercolor=[("disabled", "#E1E7EA")],
        )
        style.configure("Horizontal.TProgressbar", troughcolor="#E2E8F0", background="#2563EB", bordercolor="#E2E8F0", lightcolor="#2563EB", darkcolor="#2563EB")
        style.configure("Download.Horizontal.TProgressbar", troughcolor="#D6E4EA", background="#2563EB", bordercolor="#D6E4EA", lightcolor="#2563EB", darkcolor="#2563EB")

    def start_background_startup_init(self) -> None:
        self.task_runner.run_thread(self._background_startup_init_worker)

    def _background_startup_init_worker(self) -> None:
        try:
            submission_store.init_db(runtime_context.DB_PATH, runtime_context.ensure_dirs)
        except Exception as exc:
            self._append_log(f"启动初始化数据库失败：{exc}")
            self._append_user_log("本地数据初始化失败，暂时不能保存或提交作业。请重启软件；如果仍失败，请联系管理员。")
            self.task_runner.call_soon(
                self._show_error,
                "本地数据初始化失败",
                f"软件无法初始化本地作业数据库：\n{exc}\n\n请重启软件后重试。",
            )

    def _build_ui(self) -> None:
        student_view.build_ui(self)

    def _build_student_tab(self) -> None:
        student_view.build_student_tab(self)

    def _entry_row(self, parent: ttk.Frame, label: str, row: int) -> ttk.Entry:
        return student_view.entry_row(parent, label, row)
    def show_homework_page(self) -> None:
        self.homework_section.pack(fill=tk.BOTH, expand=True)
        self.status_text.set("做作业 / 自查提交")
        self.task_runner.call_soon(self.body_canvas.yview_moveto, 0)

    def show_self_check_page(self) -> None:
        self.task_runner.call_soon(self.body_canvas.yview_moveto, 1)

    def choose_learning_md(self) -> None:
        if self.video_download_running or self.douyin_cookie_capture_running:
            messagebox.showinfo("正在下载视频", "请等待视频下载或登录信息获取完成后再选择新的 md。")
            return
        if self.learning_md_loading:
            messagebox.showinfo("正在解析 md", "md 文件正在解析中，请等待解析完成后再选择新的 md。")
            return
        path = filedialog.askopenfilename(
            title="选择学习任务 md 文件",
            filetypes=[("Markdown files", "*.md *.markdown"), ("All files", "*.*")],
        )
        if path:
            self._select_learning_md(Path(path), reset_day=True)

    def _select_learning_md(self, path: Path, reset_day: bool) -> bool:
        self._set_learning_error("")
        try:
            import_md.validate_markdown_path(path)
        except Exception as exc:
            self._append_log(f"md 文件不可用：{exc}")
            messagebox.showwarning("md 文件不可用", "请选择老师发的 .md 学习任务文件。")
            return False
        self.learning_md_path.set(str(path))
        self._set_assignment_name_from_md(path)
        if reset_day:
            self.learning_day_scope.set(video_items.LEARNING_ALL_DAYS_KEY)
            self.current_result_available = False
            button = getattr(self, "view_result_button", None)
            if button is not None:
                button.configure(state=tk.DISABLED)
        self._clear_learning_view_for_pending_md("已选择 md，请点击“解析 md 文件”。")
        self._save_ui_state()
        return True

    def parse_selected_learning_md(self) -> None:
        if self._update_blocks_core_actions():
            return
        if self.video_download_running or self.douyin_cookie_capture_running:
            messagebox.showinfo("正在下载视频", "请等待视频下载或登录信息获取完成后再解析 md。")
            return
        if self.learning_md_loading:
            messagebox.showinfo("正在解析 md", "md 文件正在解析中，请等待解析完成后再操作。")
            return
        path = self._current_learning_md()
        if path is None:
            messagebox.showinfo("未选择 md", "请先选择学习任务 md 文件。")
            return
        self._start_learning_md_load(path, reset_day=True)

    def cancel_learning_md_parse(self) -> None:
        if not self.learning_md_loading or self.learning_md_cancel_event is None:
            messagebox.showinfo("没有正在解析的 md", "当前没有正在解析的 md 文件。")
            return
        self.learning_md_cancel_event.set()
        self.video_download_status.set("正在取消 md 解析...")
        self._set_busy("正在取消 md 解析...")
        self._append_user_log("已请求取消 md 解析，正在停止正在运行的 Codex 进程...")
        button = getattr(self, "learning_md_cancel_button", None)
        if button is not None:
            button.configure(state=tk.DISABLED)

    def _find_restorable_learning_md(self, state: dict[str, Any]) -> Path | None:
        return import_md.restore_last_markdown_path(state)

    def apply_learning_storage_dir(self, path: str | Path | None, persist: bool = True) -> bool:
        try:
            target = video_service.set_downloads_dir(path)
        except Exception as exc:
            message = (
                "学习资料保存位置不可用。\n\n"
                f"位置：{path}\n"
                "怎么做：请选择一个有写入权限、剩余空间足够的文件夹。"
            )
            self._append_log(f"学习资料保存位置不可用：{path}；{exc}")
            self._set_learning_error(message)
            self._append_user_log(message)
            return False
        self.learning_storage_dir.set(str(target))
        self.refresh_learning_storage_text()
        if persist:
            self._save_ui_state()
        return True

    def open_learning_storage_dir(self) -> None:
        try:
            target = video_service.set_downloads_dir(self.learning_storage_dir.get().strip() or None)
            self.learning_storage_dir.set(str(target))
            self.refresh_learning_storage_text()
            self.open_path(target)
        except Exception as exc:
            self._append_log(f"打开当前保存位置失败：{exc}")
            self._show_warning(
                "保存位置打不开",
                f"无法打开当前保存位置：\n{self.learning_storage_dir.get()}\n\n请检查软件所在文件夹是否有写入权限，或把整个软件文件夹移动到可用磁盘。",
            )

    def refresh_learning_storage_text(self) -> None:
        try:
            info = video_service.downloads_dir_info(self.learning_storage_dir.get().strip() or None)
            self.learning_storage_text.set(
                f"视频、资料、作业记录会保存在软件所在文件夹内。"
                f"可用空间：{info['free_text']} / 总容量：{info['total_text']}。"
            )
        except Exception as exc:
            self._append_log(f"无法读取保存位置状态：{exc}")
            self.learning_storage_text.set("无法读取保存位置状态，请检查文件夹是否存在。")

    def _learning_md_load_message(self, path: Path) -> str:
        return import_md.load_message(path)

    def _clear_learning_view_for_md_load(self) -> None:
        self.learning_md_pending_parse = True
        self.learning_items = []
        if getattr(self, "learning_tree", None) is not None:
            for item_id in self.learning_tree.get_children():
                self.learning_tree.delete(item_id)
        if self.learning_day_combobox is not None:
            self.learning_day_options = [{"key": video_items.LEARNING_ALL_DAYS_KEY, "label": "全部视频"}]
            self.learning_day_combobox.configure(values=["全部视频"])
            self.learning_day_combobox.current(0)
        if self.learning_day_combobox is not None:
            self.learning_day_options = []
            self.learning_day_combobox.configure(values=[])
            self.learning_day_combobox.set("")
            self.learning_day_scope.set(video_items.LEARNING_ALL_DAYS_KEY)
        self.learning_progress["value"] = 0
        self.learning_progress_text.set("学习进度：解析中")
        self.learning_evidence_text.set("学习证据：等待 md 解析完成")
        self.learning_requirements_text.set("结构化要求：正在等待 Codex 处理 md 文件")

    def _clear_learning_view_for_pending_md(self, status: str) -> None:
        self.learning_md_pending_parse = True
        self.learning_items = []
        if getattr(self, "learning_tree", None) is not None:
            for item_id in self.learning_tree.get_children():
                self.learning_tree.delete(item_id)
        if self.learning_day_combobox is not None:
            self.learning_day_options = [{"key": video_items.LEARNING_ALL_DAYS_KEY, "label": "全部视频"}]
            self.learning_day_combobox.configure(values=["全部视频"])
            self.learning_day_combobox.current(0)
        if self.learning_day_combobox is not None:
            self.learning_day_options = []
            self.learning_day_combobox.configure(values=[])
            self.learning_day_combobox.set("")
            self.learning_day_scope.set(video_items.LEARNING_ALL_DAYS_KEY)
        self.learning_progress["value"] = 0
        self.learning_progress_text.set("学习进度：等待解析 md")
        self.learning_evidence_text.set("学习证据：请先解析 md 文件")
        self.learning_requirements_text.set("结构化要求：md 已选择，尚未解析")
        self.video_download_status.set(status)
        self._refresh_learning_action_buttons()

    def _learning_task_ready(self) -> bool:
        if self.learning_md_pending_parse:
            return False
        markdown_path = self._current_learning_md()
        if markdown_path is None or self.learning_md_loading:
            return False
        try:
            runtime_context.load_task_config(markdown_path)
        except Exception:
            return False
        return True

    @staticmethod
    def _learning_item_openable(item: dict[str, Any] | None) -> bool:
        if not item:
            return False
        if item.get("no_video"):
            return True
        return any(Path(str(file_path)).exists() for file_path in item.get("files", [])) or any(
            Path(str(file_path)).exists() for file_path in item.get("asset_files", [])
        )

    def _refresh_learning_action_buttons(self) -> None:
        update_blocked = self._update_blocks_core_actions(show_message=False)
        task_ready = self._learning_task_ready()
        selected_item = self._selected_learning_item(show_message=False, fresh=True) if task_ready else None
        play_enabled = task_ready and self._learning_item_openable(selected_item)
        button = getattr(self, "learning_play_button", None)
        if button is not None:
            button.configure(state=tk.NORMAL if play_enabled else tk.DISABLED)
        button = getattr(self, "learning_md_parse_button", None)
        if button is not None:
            button.configure(state=tk.DISABLED if update_blocked or self.learning_md_loading or self.video_download_running or self.douyin_cookie_capture_running else tk.NORMAL)
        button = getattr(self, "learning_video_download_button", None)
        if button is not None:
            no_video_task = bool(selected_item and selected_item.get("no_video"))
            download_enabled = task_ready and not no_video_task and not update_blocked and not self.video_download_running and not self.douyin_cookie_capture_running
            button.configure(state=tk.NORMAL if download_enabled else tk.DISABLED)
        button = getattr(self, "student_submit_button", None)
        if button is not None:
            button.configure(state=tk.NORMAL if task_ready and not update_blocked else tk.DISABLED)
        button = getattr(self, "learning_md_cancel_button", None)
        if button is not None:
            button.configure(state=tk.NORMAL if self.learning_md_loading else tk.DISABLED)
        self._refresh_next_step_text(task_ready=task_ready, play_enabled=play_enabled)

    def _refresh_next_step_text(self, *, task_ready: bool, play_enabled: bool) -> None:
        if self._update_blocks_core_actions(show_message=False):
            message = "下一步：发现新版本，请先点击“检查更新”完成更新。"
        elif self.learning_md_loading:
            message = "下一步：等待 md 解析完成，再点击“下载视频”。"
        elif self._current_learning_md() is None:
            message = "下一步：先选择老师发的 md 文件。"
        elif self.learning_md_pending_parse or not task_ready:
            message = "下一步：点击“解析 md 文件”。"
        elif self.video_download_running:
            message = "下一步：等待视频下载完成。"
        elif play_enabled:
            message = "下一步：点击“播放并填写作业”。"
        else:
            message = "下一步：点击“下载视频”，补下失败或缺失的视频。"
        self.next_step_text.set(message)

    def _start_learning_md_load(self, path: Path, reset_day: bool) -> None:
        self._set_learning_error("")
        try:
            import_md.validate_markdown_path(path)
        except Exception as exc:
            self._finish_learning_md_load_failed(exc)
            return
        self.learning_md_path.set(str(path))
        self._set_assignment_name_from_md(path)
        if reset_day:
            self.learning_day_scope.set(video_items.LEARNING_ALL_DAYS_KEY)
            self.current_result_available = False
            button = getattr(self, "view_result_button", None)
            if button is not None:
                button.configure(state=tk.DISABLED)
        self._clear_learning_view_for_md_load()
        self.learning_md_loading = True
        self.learning_md_cancel_event = threading.Event()
        self.learning_md_started_at = time.time()
        self.learning_md_last_heartbeat = 0
        self.learning_md_active_path = str(path.resolve())
        self.learning_md_load_mode = self._learning_md_load_message(path)
        self._refresh_learning_action_buttons()
        self.video_download_status.set(self.learning_md_load_mode)
        self._set_busy("正在解析学习任务...")
        self._append_user_log(f"开始解析学习任务 md：{path.name}")
        self._append_log(f"开始解析学习任务 md：{path}")
        self._tick_learning_md_load(str(path.resolve()))
        self.task_runner.run_thread(self._learning_md_load_worker, path, reset_day)

    def _learning_md_load_worker(self, path: Path, reset_day: bool) -> None:
        try:
            course = import_md.initialize_course_from_cache(path)
            if self.learning_md_cancel_event is not None and self.learning_md_cancel_event.is_set():
                raise CodexProcessCancelled()
            if course is None:
                self.task_runner.call_soon(self.video_download_status.set, "正在检测 Codex 调用能力...")
                self.task_runner.call_soon(self._set_busy, "正在检测 Codex 调用能力...")
                readiness = codex_setup.require_structured_json_ready(
                    timeout=self.codex_probe_timeout_seconds,
                    cancel_event=self.learning_md_cancel_event,
                )
                if not readiness.get("ok"):
                    probe_status = readiness.get("probe_status") or readiness.get("command_status") or readiness
                    summary = str(probe_status.get("summary") or "Codex 调用能力检测未通过。")
                    suggestion = str(probe_status.get("suggestion") or "").strip()
                    error = str(probe_status.get("error") or "").strip()
                    detail = "\n".join(part for part in (summary, error, suggestion) if part)
                    self.task_runner.call_soon(
                        self.video_download_status.set,
                        "Codex 调用能力检测未完全通过，继续尝试解析 md 文件...",
                    )
                    self.task_runner.call_soon(
                        self._append_user_log,
                        "Codex 调用能力检测未完全通过，正在继续尝试解析 md 文件。",
                    )
                    self.task_runner.call_soon(
                        self._append_log,
                        "Codex 前置检测未通过，继续尝试真实 md 解析。\n"
                        + detail
                        + "\n检测原始结果：\n"
                        + json.dumps(readiness, ensure_ascii=False, indent=2),
                    )
                self.task_runner.call_soon(self.video_download_status.set, "正在调用 Codex 解析 md 文件，首次导入可能需要几分钟...")
                self.task_runner.call_soon(self._set_busy, "正在解析 md（最长约 300 秒）...")
                course = import_md.initialize_course(path, cancel_event=self.learning_md_cancel_event)
            else:
                self.task_runner.call_soon(self._append_log, f"已命中有效 Codex 解析缓存，跳过 Codex 调用检测：{path}")
        except CodexProcessCancelled:
            self.task_runner.call_soon(self._finish_learning_md_load_cancelled, path)
            return
        except Exception as exc:
            self.task_runner.call_soon(self._finish_learning_md_load_failed, exc, path)
            return
        self.task_runner.call_soon(self._finish_learning_md_load, path, course, reset_day)

    def _finish_learning_md_load(self, path: Path, course: dict[str, Any], reset_day: bool) -> None:
        if Path(self.learning_md_path.get()).resolve() != path.resolve():
            self.learning_md_loading = False
            self.learning_md_cancel_event = None
            self._refresh_learning_action_buttons()
            return
        self.learning_md_loading = False
        self.learning_md_cancel_event = None
        self.learning_md_pending_parse = False
        self._set_learning_error("")
        if reset_day:
            self.learning_day_scope.set(video_items.LEARNING_ALL_DAYS_KEY)
        else:
            requested_day = video_items.day_key(self.learning_day_scope.get(), safe_filename=runtime_utils.safe_filename)
            available_days = {str(day.get("key")) for day in course.get("days", [])}
            if requested_day != video_items.LEARNING_ALL_DAYS_KEY and requested_day not in available_days:
                self.learning_day_scope.set(video_items.LEARNING_ALL_DAYS_KEY)
        self._refresh_learning_day_options(course)
        runtime_source = str(course.get("task_config_runtime_source") or "")
        if runtime_source == "codex":
            status = f"Codex 已解析 md 文件，识别到 {course.get('total_count', 0)} 个视频链接"
            log_line = f"Codex 已解析 md 文件：{path}"
        else:
            status = f"已读取 Codex 解析结果，识别到 {course.get('total_count', 0)} 个视频链接"
            log_line = f"已读取已有 Codex 解析结果：{path}"
        if course.get("no_video_task"):
            self.video_download_status.set("任务不含视频链接，无需下载；可直接进入作答。")
        else:
            self.video_download_status.set(status + "。点击“下载视频”开始或重试下载。")
        self._append_user_log(status)
        self._append_log(log_line)
        self._append_log(f"学习任务目录：{course.get('download_dir', '')}")
        self._refresh_learning_requirements_summary(path)
        self._save_ui_state()
        self.refresh_learning_video_list_from_course(course)
        self.refresh_current_result_availability()
        self._set_busy("就绪")
        self._refresh_learning_action_buttons()

    def _finish_learning_md_load_cancelled(self, path: Path) -> None:
        try:
            if Path(self.learning_md_path.get()).resolve() != path.resolve():
                self.learning_md_loading = False
                self.learning_md_cancel_event = None
                self._refresh_learning_action_buttons()
                return
        except Exception:
            pass
        self.learning_md_loading = False
        self.learning_md_cancel_event = None
        self.learning_md_pending_parse = True
        self.video_download_status.set("md 解析已取消")
        self._set_learning_error("md 解析已取消。需要继续时，请重新点击“解析 md 文件”。")
        self._append_user_log("md 解析已取消。")
        self._append_log(f"用户取消解析学习任务 md：{path}")
        self._set_busy("就绪")
        self._refresh_learning_action_buttons()

    def _finish_learning_md_load_failed(self, exc: Exception, path: Path | None = None) -> None:
        if path is not None:
            try:
                if Path(self.learning_md_path.get()).resolve() != path.resolve():
                    self.learning_md_loading = False
                    self.learning_md_cancel_event = None
                    self._refresh_learning_action_buttons()
                    return
            except Exception:
                pass
        self.learning_md_loading = False
        self.learning_md_cancel_event = None
        self.learning_md_pending_parse = True
        detail = str(exc).strip() or "未知错误"
        message = "md 解析失败，已停止导入。请点击“检测”确认 Codex 状态，或换一个更清晰的老师 md 后重试。"
        self.video_download_status.set("md 解析失败，已停止导入")
        self.learning_requirements_text.set("结构化要求：md 解析失败，未生成可用要求")
        self._set_learning_error(message)
        self._append_user_log(message)
        self._append_log(message + "\n详细原因：\n" + detail)
        self._set_busy("就绪")
        self._refresh_learning_action_buttons()
        self._show_warning("md 解析失败，已停止导入", message)

    def _refresh_learning_requirements_summary(self, markdown_path: Path) -> None:
        try:
            requirements = runtime_context.learning_task_requirements(markdown_path)
            counts = {
                "填写项": len(requirements.get("homework_fields") or []),
                "交付物": len(requirements.get("deliverables") or []),
                "问题": len(requirements.get("questions") or []),
                "红线": len(requirements.get("red_flags") or []),
                "评分规则": len(requirements.get("grading_rules") or []),
            }
            count_text = "，".join(f"{name}{count}项" for name, count in counts.items() if count)
            if not count_text:
                count_text = "暂未解析到明确要求"
            warning_count = len(requirements.get("parse_warnings") or [])
            warning_text = f" 有 {warning_count} 条提醒，可点“查看要求”。" if warning_count else ""
            self.learning_requirements_text.set(f"结构化要求：Codex 已处理过 md 文件，{count_text}。{warning_text}")
        except Exception as exc:
            self._append_log(f"读取任务要求摘要失败：{exc}")
            self.learning_requirements_text.set("任务要求：读取失败，请重新解析 md 文件。")

    def show_learning_requirements_detail(self) -> None:
        markdown_path = self._current_learning_md()
        if markdown_path is None:
            messagebox.showinfo("未选择 md", "请先选择学习任务 md 文件。")
            return
        try:
            text = runtime_context.format_learning_task_requirements(markdown_path, max_items=50)
        except Exception as exc:
            self._append_log(f"任务要求读取失败：{exc}")
            messagebox.showwarning("任务要求读取失败", "暂时无法读取任务要求，请重新解析 md 文件。")
            return
        if not text:
            text = "Codex 已处理过 md 文件，但没有解析到附加通用要求。"
        TextPreviewDialog(self, "结构化任务要求", text)

    def _tick_learning_md_load(self, active_path: str | None = None) -> None:
        if not self.learning_md_loading:
            return
        if active_path and active_path != self.learning_md_active_path:
            return
        elapsed = max(0, int(time.time() - self.learning_md_started_at))
        minutes, seconds = divmod(elapsed, 60)
        status = f"{self.learning_md_load_mode} 已等待 {minutes:02d}:{seconds:02d}，请不要关闭软件。"
        self.video_download_status.set(status)
        self._set_busy("正在解析学习任务...")
        if elapsed >= self.learning_md_last_heartbeat + 30:
            self.learning_md_last_heartbeat = elapsed
            self._append_user_log(
                f"md 解析仍在进行：已等待 {minutes:02d}:{seconds:02d}。"
                "这一步在等待 Codex 或读取缓存，程序没有卡死。"
            )
        self.after(1000, lambda: self._tick_learning_md_load(active_path))

    def _set_learning_error(self, message: str) -> None:
        self.learning_error_text.set(message)
        if message:
            self.learning_error_box.grid(row=5, column=0, columnspan=3, sticky=tk.EW, pady=(10, 0))
        else:
            self.learning_error_box.grid_remove()

    def _show_learning_cleanup_errors(self, course: dict[str, Any], *, show_warning: bool = True) -> bool:
        raw_errors = course.get("local_data_cleanup_errors")
        errors = tuple(
            dict.fromkeys(
                str(error).strip()
                for error in (raw_errors if isinstance(raw_errors, list) else [])
                if str(error).strip()
            )
        )
        if not errors:
            previous_message = str(getattr(self, "learning_cleanup_error_message", "") or "")
            current_message = str(self.learning_error_text.get() or "")
            if previous_message and current_message == previous_message:
                self._set_learning_error("")
            self.learning_cleanup_error_signature = ()
            self.learning_cleanup_error_message = ""
            return False

        message = "本地作业数据清理未完成：\n" + "\n".join(f"- {error}" for error in errors)
        self._set_learning_error(message)
        if errors == getattr(self, "learning_cleanup_error_signature", ()):
            return True

        self.learning_cleanup_error_signature = errors
        self.learning_cleanup_error_message = message
        self._append_user_log("本地作业数据清理未完成，请关闭正在占用的文件后刷新学习清单。")
        self._append_log("本地作业数据清理错误详情：" + " | ".join(errors))
        if show_warning:
            self._show_warning(
                "本地作业数据清理未完成",
                f"{message}\n\n请关闭正在占用的视频或作业文件，然后刷新学习清单；软件会自动重试。",
            )
        return True

    def _refresh_learning_day_options(self, course: dict[str, Any]) -> None:
        days = list(course.get("days", []))
        existing_day_keys = {str(day.get("key") or "") for day in days}
        task_config = course.get("task_config") if isinstance(course.get("task_config"), dict) else {}
        for field in list(task_config.get("homework_fields") or []):
            if not isinstance(field, dict):
                continue
            text = " ".join(
                str(field.get(key) or "")
                for key in ("key", "label", "source_text")
            )
            detected = video_items.detect_day_from_line(text)
            if not detected:
                continue
            day_key, day_label = detected
            if day_key in existing_day_keys:
                continue
            days.append(
                {
                    "key": day_key,
                    "label": day_label,
                    "total_count": 0,
                    "completed_count": 0,
                }
            )
            existing_day_keys.add(day_key)
        options = [{"key": video_items.LEARNING_ALL_DAYS_KEY, "label": "全部视频"}]
        options.extend(
            {
                "key": str(day.get("key") or video_items.LEARNING_UNDATED_DAY_KEY),
                "label": f"{day.get('label') or video_items.day_label(str(day.get('key') or video_items.LEARNING_UNDATED_DAY_KEY))}（{day.get('completed_count', 0)}/{day.get('total_count', 0)}）",
            }
            for day in sorted(days, key=lambda day: int("".join(ch for ch in str(day.get("key") or "") if ch.isdigit()) or "9999"))
        )
        options = [option for option in options if option["key"] != video_items.LEARNING_ALL_DAYS_KEY]
        self.learning_day_options = options
        labels = [option["label"] for option in options]
        if self.learning_day_combobox is not None:
            self.learning_day_combobox.configure(values=labels)
            if not options:
                self.learning_day_scope.set(video_items.LEARNING_ALL_DAYS_KEY)
                self.refresh_current_result_availability()
                return
            current_key = self.learning_day_scope.get()
            matching_index = next((index for index, option in enumerate(options) if option["key"] == current_key), None)
            if matching_index is None:
                matching_index = 0
                self.learning_day_scope.set(options[matching_index]["key"])
            self.learning_day_combobox.current(matching_index)

    def on_learning_day_selected(self, _event: tk.Event | None = None) -> None:
        if self.learning_day_combobox is None:
            return
        index = self.learning_day_combobox.current()
        if index < 0 or index >= len(self.learning_day_options):
            return
        self.learning_day_scope.set(self.learning_day_options[index]["key"])
        self._save_ui_state()
        self.refresh_current_result_availability()
        self.schedule_learning_video_list_refresh(sync=False, delay_ms=0)

    def _current_learning_day_key(self) -> str:
        return video_items.day_key(self.learning_day_scope.get(), safe_filename=runtime_utils.safe_filename)

    def _current_learning_day_label(self) -> str:
        day_key = self._current_learning_day_key()
        if day_key == video_items.LEARNING_ALL_DAYS_KEY:
            return "全部视频"
        return video_items.day_label(day_key)

    def _current_video_cookie_value(self) -> str:
        label = self.video_cookie_mode.get()
        for option in self.video_cookie_options:
            if option["label"] == label:
                return option["value"]
        return ""

    def _current_video_cookies_file(self) -> str:
        if self._current_video_cookie_value() != "file":
            return ""
        return self.video_cookies_file.get().strip()

    def choose_video_cookies_file(self) -> None:
        path = filedialog.askopenfilename(
            title="选择登录信息文件",
            filetypes=[("登录信息文件", "*.txt"), ("所有文件", "*.*")],
        )
        if not path:
            return
        self.video_cookies_file.set(path)
        self.video_cookie_mode.set("使用登录信息文件")
        self._append_log(f"已选择登录信息文件：{path}")

    def open_douyin_login_page(self) -> None:
        if self.douyin_cookie_capture_running:
            messagebox.showinfo("正在获取登录状态", "抖音登录状态获取正在进行中，请在弹出的 Edge 窗口里完成登录。")
            return
        self.douyin_cookie_capture_running = True
        self.video_download_status.set("正在打开 Edge 获取抖音登录状态...")
        self._set_busy("正在获取抖音登录状态...")
        self._append_log("开始获取抖音登录状态：会弹出 Edge 窗口。首次使用需要登录，后续会复用软件保存的登录状态。")
        self.task_runner.run_thread(self._douyin_cookie_capture_worker)

    def _douyin_cookie_capture_worker(self) -> None:
        try:
            def progress(message: str) -> None:
                self._append_log(message)
                shown = message.strip().replace("\n", " ")
                if len(shown) > 120:
                    shown = shown[:117] + "..."
                if shown:
                    self.task_runner.set_var(self.video_download_status, self._student_friendly_text(shown))

            result = video_service.capture_douyin_cookies_with_edge(progress_callback=progress)
            self._append_log("抖音登录状态获取结果：\n" + json.dumps(result, ensure_ascii=False, indent=2))
            if result.get("ok"):
                summary = str(result.get("summary") or "抖音登录状态已保存。")
                self._append_user_log(summary)
                self.task_runner.set_var(self.video_download_status, summary)
                self._show_info("抖音登录状态已保存", summary + "\n\n软件会在需要时自动继续下载视频。")
            else:
                message = str(result.get("error") or "抖音登录状态获取失败。")
                suggestion = str(result.get("suggestion") or "请重新登录后再试。")
                self._append_user_log(f"抖音登录状态获取失败：{message}")
                self.task_runner.set_var(self.video_download_status, "抖音登录状态获取失败")
                self._show_warning("抖音登录状态获取失败", f"{message}\n\n建议：{suggestion}")
        except Exception as exc:
            self._append_log(f"抖音登录状态获取异常：{exc}")
            self._append_user_log("抖音登录状态获取失败，请重试。")
            self.task_runner.set_var(self.video_download_status, "抖音登录状态获取失败")
            self._show_error("抖音登录状态获取失败", "获取抖音登录状态时出错，请关闭弹出的浏览器窗口后重试。")
        finally:
            self.task_runner.set_attr(self, "douyin_cookie_capture_running", False)
            self._set_busy("就绪")

    def _current_learning_md(self) -> Path | None:
        value = self.learning_md_path.get().strip()
        if not value:
            return None
        path = Path(value)
        if not path.exists() or not path.is_file() or path.suffix.lower() not in {".md", ".markdown"}:
            return None
        return path

    def _learning_source_label(self, item: dict[str, Any]) -> str:
        return view_model.source_label(item)
    @staticmethod
    def _format_seconds(value: Any) -> str:
        return view_model.format_seconds(value)
    @staticmethod
    def _format_ratio(value: Any) -> str:
        return view_model.format_ratio(value)
    @staticmethod
    def _homework_status_text(item: dict[str, Any] | None) -> str:
        return view_model.homework_status_text(item)

    def _learning_evidence_summary_text(self, item: dict[str, Any] | None) -> str:
        return view_model.evidence_summary_text(item)
    def _fresh_learning_item(self, video_id: str) -> dict[str, Any] | None:
        markdown_path = self._current_learning_md()
        if markdown_path is None:
            return None
        try:
            course = course_view.get_learning_course(markdown_path, sync=False)
        except Exception as exc:
            self._append_log(f"刷新学习证据失败：{exc}")
            return None
        for item in course.get("items", []):
            if item.get("id") == video_id:
                return item
        return None

    def _selected_learning_item(self, show_message: bool = True, fresh: bool = False) -> dict[str, Any] | None:
        selection = self.learning_tree.selection()
        if not selection:
            if show_message:
                messagebox.showinfo("请选择视频", "请先在学习视频清单中选择一条视频。")
            return None
        video_id = selection[0]
        if fresh:
            fresh_item = self._fresh_learning_item(video_id)
            if fresh_item:
                return fresh_item
        for item in self.learning_items:
            if item.get("id") == video_id:
                return item
        if show_message:
            messagebox.showinfo("视频不存在", "选中的视频记录不存在，请刷新清单。")
        return None

    def on_learning_video_selected(self, _event: tk.Event | None = None) -> None:
        item = self._selected_learning_item(show_message=False, fresh=True)
        self.learning_evidence_text.set(self._learning_evidence_summary_text(item))
        self._refresh_learning_action_buttons()

    def show_learning_evidence_detail(self) -> None:
        item = self._selected_learning_item(show_message=True, fresh=True)
        if not item:
            return
        try:
            LearningEvidenceDialog(self, item)
        except Exception as exc:
            self._append_log(f"打开学习证据详情失败：{type(exc).__name__}: {exc}\n{traceback.format_exc()}")
            self._append_user_log("学习证据详情打开失败，请重试或联系管理员。")
            messagebox.showerror("详情打不开", "学习证据详情打开失败，请重试或联系管理员。")

    def open_selected_learning_task_dir(self) -> None:
        item = self._selected_learning_item(show_message=True, fresh=True)
        if not item:
            return
        markdown_path = self._current_learning_md()
        if markdown_path is None:
            messagebox.showwarning("未选择 md", "请先选择学习任务 md 文件。")
            return
        homework_dir = file_locator.homework_dir_for_item(markdown_path, item)
        if homework_dir is None:
            messagebox.showwarning("记录目录不存在", "该视频还没有生成记录目录，请先重新选择 md 或刷新清单。")
            return
        self.open_path(homework_dir)
        self._append_log(f"已打开作业记录目录：{homework_dir}")

    def open_current_learning_video_dir(self) -> None:
        markdown_path = self._current_learning_md()
        if markdown_path is None:
            self.open_path(video_service.downloads_dir())
            return
        try:
            course = course_view.get_learning_course(markdown_path, sync=False)
            base_dir = Path(str(course.get("download_dir") or video_service.downloads_dir()))
        except Exception as exc:
            self._append_log(f"打开当前视频目录失败：{exc}")
            self.open_path(video_service.downloads_dir())
            return
        day_key = self._current_learning_day_key()
        target = file_locator.day_video_dir(course, day_key, base_dir)
        self.open_path(target)
        if day_key == video_items.LEARNING_ALL_DAYS_KEY:
            self.video_download_status.set("已打开学习任务下载目录")
            self._append_log(f"已打开学习任务下载目录：{target}")
        else:
            self.video_download_status.set(f"已打开{self._current_learning_day_label()}目录")
            self._append_log(f"已打开当前学习范围目录：{target}")
    def open_learning_homework_editor(self) -> None:
        item = self._selected_learning_item(show_message=True, fresh=True)
        markdown_path = self._current_learning_md()
        if not item or markdown_path is None:
            return
        try:
            existing = learning_progress.load_video_homework(markdown_path, str(item["id"]))
        except Exception as exc:
            self._append_log(f"读取作业失败：{exc}")
            messagebox.showerror("读取作业失败", "暂时无法读取这条视频的作业记录，请刷新清单后重试。")
            return
        LearningHomeworkDialog(self, markdown_path, item, existing)

    def refresh_learning_video_list(self, sync: bool = True) -> None:
        selected_before = self.learning_tree.selection()[0] if self.learning_tree.selection() else ""
        for item_id in self.learning_tree.get_children():
            self.learning_tree.delete(item_id)
        self.learning_items = []
        markdown_path = self._current_learning_md()
        if markdown_path is None:
            self.learning_progress["value"] = 0
            self.learning_progress_text.set("学习进度：0/0")
            self.learning_evidence_text.set("学习证据：请选择一个视频")
            self._refresh_learning_action_buttons()
            return
        try:
            course = course_view.get_learning_course(markdown_path, sync=sync)
        except Exception as exc:
            self.learning_progress["value"] = 0
            self.learning_progress_text.set("学习进度：读取失败")
            self._append_log(f"读取学习清单失败：{exc}")
            self._refresh_learning_action_buttons()
            return

        self.refresh_learning_video_list_from_course(course, selected_before=selected_before)

    def schedule_learning_video_list_refresh(self, sync: bool = True, delay_ms: int = 250, notify: bool = False) -> None:
        if self.learning_list_refresh_running:
            self.learning_list_refresh_pending = True
            self.learning_list_refresh_notify = self.learning_list_refresh_notify or notify
            return
        markdown_path = self._current_learning_md()
        if markdown_path is None:
            return
        self.learning_list_refresh_running = True
        self.learning_list_refresh_notify = bool(notify)
        if notify:
            self.video_download_status.set("正在刷新清单...")
        selected_before = self.learning_tree.selection()[0] if self.learning_tree.selection() else ""

        def worker(path: Path, selected: str, should_sync: bool) -> None:
            try:
                course = course_view.get_learning_course(path, sync=should_sync)
                self.task_runner.call_soon(self._finish_async_learning_video_list_refresh, path, course, selected)
            except Exception as exc:
                self.task_runner.call_soon(self._finish_async_learning_video_list_refresh_failed, exc)

        self.learning_list_refresh_after_id = self.after(
            delay_ms,
            lambda path=markdown_path, selected=selected_before, should_sync=sync: self.task_runner.run_thread(
                worker,
                path,
                selected,
                should_sync,
            ),
        )

    def _finish_async_learning_video_list_refresh(self, path: Path, course: dict[str, Any], selected_before: str) -> None:
        self.learning_list_refresh_after_id = None
        self.learning_list_refresh_running = False
        should_notify = self.learning_list_refresh_notify
        self.learning_list_refresh_notify = False
        current_md = self._current_learning_md()
        if current_md is not None and current_md.resolve() == path.resolve():
            self.refresh_learning_video_list_from_course(course, selected_before=selected_before)
            if should_notify:
                self.video_download_status.set("已刷新")
                self._append_user_log("学习视频清单已刷新。")
                self._append_log(f"学习视频清单已刷新：{path}")
                self._show_info("已刷新", "学习视频清单已刷新。")
        if self.learning_list_refresh_pending:
            self.learning_list_refresh_pending = False
            self.schedule_learning_video_list_refresh(sync=False, delay_ms=400)

    def _finish_async_learning_video_list_refresh_failed(self, exc: Exception) -> None:
        self.learning_list_refresh_after_id = None
        self.learning_list_refresh_running = False
        self.learning_list_refresh_notify = False
        self.learning_progress["value"] = 0
        self.learning_progress_text.set("学习进度：读取失败")
        self._append_user_log(f"读取学习清单失败：{exc}")
        self._append_log(f"读取学习清单失败：{exc}")
        self._refresh_learning_action_buttons()
        if self.learning_list_refresh_pending:
            self.learning_list_refresh_pending = False
            self.schedule_learning_video_list_refresh(sync=False, delay_ms=800)

    def refresh_learning_video_list_from_course(self, course: dict[str, Any], selected_before: str | None = None) -> None:
        self._show_learning_cleanup_errors(course, show_warning=True)
        if selected_before is None:
            selected_before = self.learning_tree.selection()[0] if self.learning_tree.selection() else ""
        for item_id in self.learning_tree.get_children():
            self.learning_tree.delete(item_id)
        self.learning_items = []
        self._refresh_learning_day_options(course)
        selected_day = self._current_learning_day_key()
        course_items = list(course.get("items", []))
        if selected_day == video_items.LEARNING_ALL_DAYS_KEY:
            self.learning_items = course_items
        else:
            self.learning_items = [
                item
                for item in course_items
                if video_items.day_key(item.get("day_key"), safe_filename=runtime_utils.safe_filename) == selected_day
            ]
        inserted_ids: list[str] = []
        for item in self.learning_items:
            watch_summary = progress_store.watch_summary(item)
            has_local_video = bool(item.get("files"))
            has_local_assets = bool(item.get("asset_files"))
            if item.get("no_video"):
                status = "无需下载"
            elif video_service.is_non_retryable_video_inactive_reason(item.get("inactive_reason")):
                status = "找不到视频"
            elif item.get("completed"):
                status = "已完成"
            elif has_local_video and float(watch_summary.get("effective_watch_seconds") or 0) > 0:
                status = "学习中"
            elif has_local_video:
                status = "已下载"
            elif has_local_assets:
                status = "资料"
            elif video_service.is_douyin_url(str(item.get("url") or "")):
                status = "在线视频"
            else:
                status = "未下载"
            title = item.get("title") or f"视频 {item.get('index', '')}"
            title = f"[{item.get('day_label') or video_items.day_label(str(item.get('day_key') or video_items.LEARNING_UNDATED_DAY_KEY))}] {title}"
            self.learning_tree.insert(
                "",
                tk.END,
                iid=item["id"],
                text=f"V{int(item.get('video_number') or item.get('index') or 0):03d}",
                values=(status, title, self._learning_source_label(item)),
            )
            inserted_ids.append(str(item["id"]))
        total = len(self.learning_items)
        completed = sum(1 for item in self.learning_items if item.get("completed"))
        percent = int(completed / total * 100) if total else 0
        self.learning_progress["value"] = percent
        self.learning_progress_text.set(f"{self._current_learning_day_label()}：{completed}/{total}（{percent}%）")
        if selected_before and selected_before in inserted_ids:
            self.learning_tree.selection_set(selected_before)
        elif inserted_ids:
            self.learning_tree.selection_set(inserted_ids[0])
        self.on_learning_video_selected()
        self.refresh_current_result_availability()

    def open_selected_learning_video(self) -> None:
        if self.learning_md_loading:
            messagebox.showinfo("正在解析 md", "md 文件正在解析中，请等待解析完成后再播放并填写作业。")
            return
        if not self._learning_task_ready():
            messagebox.showinfo("请先解析 md", "请先点击“解析 md 文件”，解析完成后再播放并填写作业。")
            return
        item = self._selected_learning_item(fresh=True)
        if not item:
            return
        if item.get("no_video"):
            self.open_learning_homework_editor()
            return
        if video_service.is_non_retryable_video_inactive_reason(item.get("inactive_reason")):
            detail = str(item.get("inactive_detail") or "此链接找不到视频，视频可能已删除、下架或链接不是具体作品页。")
            suggestion = str(item.get("inactive_suggestion") or "请重新复制可正常打开的抖音作品分享链接，然后重新解析 md 文件。")
            messagebox.showwarning(
                "此链接找不到视频",
                self._student_friendly_text(f"{detail}\n\n{suggestion}"),
            )
            self._append_log(f"此链接找不到视频：{item.get('url', '')}；{detail}")
            return
        markdown_path = self._current_learning_md()
        for file_path in item.get("files", []):
            path = Path(file_path)
            if path.exists():
                if markdown_path is None:
                    messagebox.showwarning("未选择 md", "请先选择学习任务 md 文件。")
                    return
                self.open_learning_video_player(markdown_path, item, path)
                return
        if any(Path(str(file_path)).exists() for file_path in item.get("asset_files", [])):
            asset_file = file_locator.first_existing_learning_file({"asset_files": item.get("asset_files", [])})
            if asset_file:
                self._append_log(f"选中链接是图文/资料，已定位本地资料：{asset_file}")
                self.open_file_location(asset_file)
            else:
                task_dir = Path(str(item.get("task_dir") or ""))
                self._append_log(f"选中链接是图文/资料，已打开任务目录：{task_dir}")
                self.open_path(task_dir)
            messagebox.showinfo("已保存为资料", "这个链接没有可播放的视频文件，已为你定位本地资料。")
            return
        # G 板块：抖音链接在线播放（套壳监控，不落盘），无需先下载
        if video_service.is_douyin_url(str(item.get("url") or "")):
            if markdown_path is None:
                messagebox.showwarning("未选择 md", "请先选择学习任务 md 文件。")
                return
            try:
                self.open_learning_video_player(markdown_path, item, None)
            except Exception as exc:
                messagebox.showwarning(
                    "在线视频暂不可用",
                    self._student_friendly_text(str(exc)),
                )
                self._append_log(f"在线视频打开失败：{item.get('url', '')}；{exc}")
            return
        self._append_log(f"选中视频尚未下载到本地，未打开外部网页：{item.get('url', '')}")
        messagebox.showinfo(
            "需下载本地视频才能观看",
            "该视频还没有本地文件。请点击“下载视频”下载或重试；已下载的视频会自动跳过，无需重新解析 md。",
        )

    def open_learning_video_player(self, markdown_path: Path, item: dict[str, Any], video_path: Path | None = None) -> None:
        self.playback.open_player(markdown_path, item, video_path)

    def on_close(self) -> None:
        self._save_ui_state()
        self.playback.shutdown_server()
        if self.log_viewer is not None:
            try:
                self.log_viewer.destroy()
            except Exception:
                pass
            self.log_viewer = None
        release_single_instance_lock()
        self.destroy()

    def _delete_learning_videos_after_submit(self, markdown_path_text: str, day_key: str) -> dict[str, Any] | None:
        return self.download_controller.delete_after_submit(markdown_path_text, day_key)

    def start_video_download(self) -> None:
        if self._update_blocks_core_actions():
            return
        if not self._learning_task_ready():
            messagebox.showinfo("请先解析 md", "请先完成当前 md 文件的解析，再点击“下载视频”。")
            return
        if self.douyin_cookie_capture_running:
            messagebox.showinfo("正在获取登录信息", "请等待登录信息获取完成后再下载。")
            return
        self.download_controller.start_video_download(
            day_key=video_items.LEARNING_ALL_DAYS_KEY,
            scope_label="全部视频",
            auto=False,
        )

    def start_student_submit(self) -> None:
        if self._update_blocks_core_actions():
            return
        if self.learning_md_loading:
            messagebox.showinfo("正在解析 md", "md 文件正在解析中，请等待解析完成后再自查提交。")
            return
        if not self._learning_task_ready():
            messagebox.showinfo("请先解析 md", "请先点击“解析 md 文件”，解析完成后再自查提交。")
            return
        # 保险：若上次自查/检测卡死未复位（codex_check_running 长时间无进度），自动复位
        # 避免首次使用时按钮被永久锁定、点不动。
        if self.codex_check_running:
            stuck_seconds = 20 * 60
            now = time.time()
            last_progress = self.codex_check_last_progress_at or self.codex_check_started_at or now
            if now - last_progress > stuck_seconds:
                self._append_log("检测到 Codex 自查/检测状态卡死（超过 20 分钟无进度），自动复位。")
                self._finish_codex_progress("检测到上次自查状态异常，已自动复位；请重新点击“自查并提交”。")
        if self.codex_check_running:
            messagebox.showinfo("正在检测", "Codex 检测正在进行中，请稍等。")
            return
        self.submit_controller.start_student_submit()

    def cancel_student_submit(self) -> None:
        self.submit_controller.cancel_student_submit()

    def retry_cloud_submit(self) -> None:
        if self._update_blocks_core_actions():
            return
        self.submit_controller.start_cloud_retry()

    def start_codex_check(self) -> None:
        self.codex_setup_controller.start_codex_check()

    def start_startup_codex_check(self) -> None:
        self.codex_setup_controller.start_startup_codex_check()

    def start_codex_repair(self) -> None:
        self.codex_setup_controller.start_repair()

    def prompt_codex_repair(self, setup_status: dict[str, Any], from_startup: bool = False) -> None:
        self.codex_setup_controller.prompt_repair(setup_status, from_startup=from_startup)

    def start_codex_cli_install(self) -> None:
        self.codex_setup_controller.start_install()

    def _student_fields(self) -> dict[str, str] | None:
        assignment_name = self._current_assignment_name()
        self._set_entry(self.assignment_name, assignment_name)
        markdown_path = self._current_learning_md()
        data = {
            "student_name": self._entry_value(self.student_name),
            "student_id": self._entry_value(self.student_name),
            "class_name": "",
            "school_name": self._entry_value(self.school_name),
            "assignment_name": assignment_name,
            "source_path": "",
            "source_kind": "learning_course",
        }
        missing = [key for key in ["student_name", "school_name", "assignment_name"] if not data[key]]
        if missing:
            messagebox.showwarning("信息不完整", "请填写姓名和学校。")
            return None
        if markdown_path is None:
            messagebox.showwarning("未选择学习任务", "请先导入老师给的学习任务 md，再进行自查提交。")
            return None
        try:
            course = course_view.get_learning_course(markdown_path, sync=True)
        except Exception as exc:
            self._append_log(f"学习任务未准备好：{exc}")
            messagebox.showwarning("学习任务未准备好", "无法读取当前学习任务目录，请重新解析 md 或刷新清单。")
            return None
        course_dir = Path(str(course.get("download_dir") or "")).resolve()
        if not course_dir.exists() or not course_dir.is_dir():
            messagebox.showwarning(
                "学习任务目录不存在",
                "当前 md 的学习任务目录还没有生成。请先导入 md 并刷新清单，再进行自查提交。",
            )
            return None
        day_key = self._current_learning_day_key()
        if day_key == video_items.LEARNING_ALL_DAYS_KEY and course.get("no_video_task"):
            day_key = video_items.LEARNING_UNDATED_DAY_KEY
        if day_key == video_items.LEARNING_ALL_DAYS_KEY:
            messagebox.showwarning(
                "请选择提交时间",
                "请先在“提交时间”里选择具体第几天，再点击“自查并提交”。\n\n"
                "云端统计按每天提交情况生成，不能用“全部视频”作为提交范围。",
            )
            return None
        else:
            day_label = "无视频任务" if course.get("no_video_task") else self._current_learning_day_label()
            source_path = file_locator.day_video_dir(course, day_key, course_dir).resolve()
            if not source_path.exists() or not source_path.is_dir():
                submit_dir = course_dir / "05_submit"
                day_digits = "".join(ch for ch in day_key if ch.isdigit())
                day_prefix = f"Day{int(day_digits):02d}" if day_digits else day_key
                has_day_submit = (
                    submit_dir.exists()
                    and any(submit_dir.glob(f"{day_prefix}_*.md"))
                )
                if has_day_submit:
                    source_path = course_dir
                else:
                    messagebox.showwarning(
                        "当天任务目录不存在",
                        f"未找到{day_label}的任务目录。请先选择该天数并刷新清单，或先拉取/打开当天视频生成目录。",
                    )
                    return None
        data["source_path"] = str(source_path)
        data["course_source_path"] = str(course_dir)
        data["learning_day_key"] = day_key
        data["learning_day_label"] = day_label
        try:
            review_requirements_path = runtime_context.ensure_review_requirements(markdown_path)
        except Exception as exc:
            self._append_log(f"缺少评审规则：{exc}")
            messagebox.showwarning("缺少评审规则", "无法读取当前 md 的评审规则，请重新解析 md 文件。")
            return None
        review_docs = [review_requirements_path.name]
        review_docs.extend(
            item
            for item in submit_review.find_review_documents(course_dir)
            if item not in review_docs
        )
        data["review_docs"] = "\n".join(review_docs[:20])
        data["review_requirements_path"] = str(review_requirements_path)
        return data

    def show_current_result(self) -> None:
        self.result_controller.show_current_result()

    def show_student_status(self) -> None:
        self.show_current_result()

    def refresh_current_result_availability(self, _event: tk.Event | None = None) -> bool:
        return self.result_controller.refresh_availability(_event)

    def fetch_remote_status(self, student_id: str) -> list[dict[str, Any]]:
        try:
            return cloud_status.list_remote_status_items(student_id, self._entry_value(self.school_name))
        except Exception as exc:
            self._append_log(f"查询审核后端失败：{exc}")
            return []

    def start_daily_reminder_check(self) -> None:
        config = runtime_context.load_config()
        if not config.backend_base_url.strip():
            self.apply_daily_reminder_result({"ok": True, "success": True, "cloud_disabled": True})
            return
        assignment_name = self._current_assignment_name()
        student_name = self._entry_value(self.student_name)
        school_name = self._entry_value(self.school_name)
        if not student_name or not school_name:
            self.apply_daily_reminder_result({"ok": True, "success": True, "identity_incomplete": True})
            return
        self.daily_reminder_text.set("正在检查今日提交状态...")
        self._set_daily_reminder_style("loading")
        self.task_runner.run_thread(self._daily_reminder_check_worker, assignment_name, student_name, school_name)

    def _daily_reminder_check_worker(self, assignment_name: str, student_name: str, school_name: str) -> None:
        try:
            result = self.fetch_daily_reminders(student_name, school_name)
            result["assignment_name"] = assignment_name
            # prof-batch2 第 6 项：平台内自动提醒（只返回本人），与每日缺交提醒同框展示。
            result["platform_reminder"] = platform_reminders.fetch_platform_reminder()
            self.task_runner.call_soon(self.apply_daily_reminder_result, result)
        except Exception as exc:
            error_text = str(exc)
            self.task_runner.call_soon(self.apply_daily_reminder_result, {"ok": False, "error": error_text})

    def dismiss_platform_reminder(self) -> None:
        """关闭平台提醒横幅：服务端记 24 小时抑制，本地立即隐藏。"""
        kind = str(getattr(self, "_platform_reminder_kind", "") or "")
        button = getattr(self, "dismiss_reminder_button", None)
        if button is not None:
            button.grid_remove()
        self._platform_reminder_kind = ""
        if kind:
            self.task_runner.run_thread(platform_reminders.dismiss_platform_reminder, kind)
        self.daily_reminder_text.set("提醒已关闭，24 小时内不再弹出。")
        self._set_daily_reminder_style("neutral")

    def fetch_daily_reminders(self, student_name: str = "", school_name: str = "") -> dict[str, Any]:
        return cloud_status.fetch_daily_reminders(student_name, school_name)

    def apply_daily_reminder_result(self, result: dict[str, Any]) -> None:
        self.daily_reminder_detail = result
        if result.get("cloud_disabled"):
            self._set_daily_reminder_style("neutral")
            self.daily_reminder_text.set("未连接云端，今日提交提醒暂未启用。请联系老师或管理员获取最新版软件。")
            return
        if result.get("identity_incomplete"):
            self._set_daily_reminder_style("neutral")
            self.daily_reminder_text.set("请先填写姓名和学校，客户端才能同步云端进度与教师提醒。")
            return
        # prof-batch2 第 6 项：平台内自动提醒优先展示（可关闭横幅，文案只含本人情况）。
        platform_reminder = result.get("platform_reminder")
        if isinstance(platform_reminder, dict) and str(platform_reminder.get("message") or "").strip():
            self._platform_reminder_kind = str(platform_reminder.get("kind") or "")
            self._set_daily_reminder_style("missing")
            self.daily_reminder_text.set(str(platform_reminder["message"]).strip())
            button = getattr(self, "dismiss_reminder_button", None)
            if button is not None:
                button.grid()
            return
        button = getattr(self, "dismiss_reminder_button", None)
        if button is not None:
            button.grid_remove()
        if result.get("local_no_assignment"):
            self._set_daily_reminder_style("neutral")
            self.daily_reminder_text.set("请选择学习任务 md；当前作业提交过一次后，后续会自动提醒每日缺交。")
            return
        if result.get("local_no_history"):
            self._set_daily_reminder_style("neutral")
            assignment_name = str(result.get("assignment_name") or "当前作业").strip()
            self.daily_reminder_text.set(f"{assignment_name} 还没有本机提交记录；提交过一次后，后续会自动提醒每日缺交。")
            return
        if not result.get("ok") and not result.get("success"):
            self._set_daily_reminder_style("missing")
            self.daily_reminder_text.set(
                "云端连接失败，可能是服务器到期、地址变更或网络不可用。"
                f"请联系老师或管理员获取最新版软件。错误：{result.get('error') or result.get('message') or '未知错误'}"
            )
            return
        notifications = list(result.get("notifications") or [])
        if notifications:
            messages_text = "\n\n".join(
                str(item.get("message") or "老师发来一条作业提醒").strip() for item in notifications
            )
            self._set_daily_reminder_style("missing")
            self.daily_reminder_text.set(f"收到 {len(notifications)} 条老师提醒，请点击刷新提醒查看。")
            self._show_info("老师发来新提醒", messages_text)
            notification_ids = [str(item.get("notification_id") or "") for item in notifications]
            self.task_runner.run_thread(
                cloud_status.acknowledge_notifications,
                self._entry_value(self.student_name),
                self._entry_value(self.school_name),
                notification_ids,
            )
            return
        date_text = self._format_reminder_date(str(result.get("date") or "").strip() or runtime_utils.now_text()[:10])
        assignment_name = str(result.get("assignment_name") or "").strip()
        missing = list(result.get("missing_assignments") or [])
        if assignment_name:
            missing = [item for item in missing if self._daily_reminder_assignment_matches(item, assignment_name)]
        if missing:
            names = []
            for item in missing:
                name = str(item.get("assignment_name") or item.get("assignment_id") or "").strip()
                if name:
                    names.append(name)
            shown = "、".join(names[:8]) or "未命名作业"
            if len(names) > 8:
                shown += f" 等 {len(names)} 项"
            self._set_daily_reminder_style("missing")
            self.daily_reminder_text.set(f"{date_text} 未检测到这台电脑今天提交：{shown}。请完成作业后自查并提交。")
            return
        expected_count = int(result.get("expected_count") or 0)
        if expected_count <= 0 and not assignment_name:
            self._set_daily_reminder_style("neutral")
            self.daily_reminder_text.set("云端还没有这台电脑的历史作业类型；提交过一次后，后续会自动提醒每日缺交。")
            return
        self._set_daily_reminder_style("ok")
        if assignment_name:
            self.daily_reminder_text.set(f"{date_text} {assignment_name} 今日提交状态正常，云端未发现缺交项。")
        else:
            self.daily_reminder_text.set(f"{date_text} 今日作业提交状态正常，云端未发现缺交项。")

    @staticmethod
    def _daily_reminder_assignment_matches(item: dict[str, Any], assignment_name: str) -> bool:
        target = assignment_name.strip()
        if not target:
            return False
        candidates = (
            str(item.get("assignment_name") or "").strip(),
            str(item.get("assignment_id") or "").strip(),
        )
        return any(candidate == target for candidate in candidates)

    @staticmethod
    def _format_reminder_date(value: str) -> str:
        parts = value.split("-")
        if len(parts) == 3:
            try:
                return f"{int(parts[1])}月{int(parts[2])}日"
            except ValueError:
                return value
        return value

    def _set_daily_reminder_style(self, state: str) -> None:
        styles = {
            "neutral": ("ReminderNeutral.TFrame", "", "ReminderNeutralDot.TLabel", "ReminderNeutralTitle.TLabel", "ReminderNeutralText.TLabel"),
            "loading": ("ReminderLoading.TFrame", "", "ReminderLoadingDot.TLabel", "ReminderLoadingTitle.TLabel", "ReminderLoadingText.TLabel"),
            "missing": ("ReminderMissing.TFrame", "", "ReminderMissingDot.TLabel", "ReminderMissingTitle.TLabel", "ReminderMissingText.TLabel"),
            "ok": ("ReminderOk.TFrame", "", "ReminderOkDot.TLabel", "ReminderOkTitle.TLabel", "ReminderOkText.TLabel"),
        }
        frame_style, dot_text, dot_style, title_style, text_style = styles.get(state, styles["neutral"])
        self.daily_reminder_box.configure(style=frame_style)
        image = self.asset_images.get("reminder")
        if image is not None:
            self.daily_reminder_bell.configure(image=image, text="", style=dot_style)
        else:
            self.daily_reminder_bell.configure(text=dot_text or "○", style=dot_style)
        self.daily_reminder_title.configure(style=title_style)
        self.daily_reminder_label.configure(style=text_style)

    def remote_status_label(self, status: str) -> str:
        return {
            "pending_teacher": "云端已收件，待教师确认",
            "received": "云端已收件",
            "submitted": "云端已收件",
            "teacher_confirmed": "教师已确认",
            "approved": "已通过",
            "rejected": "已退回",
            "passed": "本地自查通过",
            "failed": "本地自查未通过",
            "warning": "本地自查需关注",
            "error": "本地自查异常",
        }.get(status, status)

    def _load_settings(self) -> None:
        try:
            config = runtime_context.load_config()
        except Exception as exc:
            self._append_log(f"读取配置失败：{exc}")
            self._show_warning(
                "配置文件无法读取",
                f"软件配置文件格式错误或无法读取：\n{exc}\n\n"
                "软件将使用默认界面设置继续启动；云端提交前请修复配置文件。",
            )
            config = config_store.AppConfig(
                school_name="作业智能自查系统",
                assignment_name="课程作业",
                codex_model="",
                backend_base_url=config_store.DEFAULT_BACKEND_BASE_URL,
                backend_api_token="",
                update_manifest_url=config_store.DEFAULT_UPDATE_MANIFEST_URL,
                allow_submit_when_codex_unavailable=False,
            )
        self._set_entry(self.assignment_name, config.assignment_name)
        self.assignment_name.configure(state="readonly")
        state: dict[str, Any] = {}
        try:
            if runtime_context.UI_STATE_PATH.exists():
                state = json.loads(runtime_context.UI_STATE_PATH.read_text(encoding="utf-8"))
        except Exception as exc:
            self._append_log(f"读取界面状态失败：{exc}")
            state = {}
        saved_storage_dir = str(state.get("learning_storage_dir") or "").strip()
        if saved_storage_dir:
            if not self.apply_learning_storage_dir(saved_storage_dir, persist=False):
                target = video_service.restore_downloads_dir(saved_storage_dir)
                self.learning_storage_dir.set(str(target))
                self._append_user_log(
                    f"上次学习资料保存位置无法使用：{saved_storage_dir}。请在软件中选择新的保存位置。"
                )
        else:
            self.apply_learning_storage_dir(video_service.default_downloads_dir(), persist=False)
        student_name = str(state.get("student_name") or "").strip()
        school_name = str(state.get("school_name") or "").strip()
        self.student_profile_completed = state.get("student_profile_completed") is True
        self.hide_operation_guide_on_startup.set(state.get("hide_operation_guide_on_startup") is True)
        if student_name:
            self._set_entry(self.student_name, student_name)
        if school_name:
            self._set_entry(self.school_name, school_name)
        self.update_last_checked_date = str(state.get("update_last_checked_date") or "").strip()
        self.update_last_notified_version = str(state.get("update_last_notified_version") or "").strip()
        if config.update_manifest_url.strip():
            if self.update_last_notified_version:
                self.update_status_text.set(f"版本：v{config_store.APP_VERSION} | 上次提醒：v{self.update_last_notified_version}")
            else:
                self.update_status_text.set(f"版本：v{config_store.APP_VERSION} | 更新：待检查")
        else:
            self.update_status_text.set(f"版本：v{config_store.APP_VERSION} | 更新：未配置")
        try:
            learning_md = self._find_restorable_learning_md(state)
            if learning_md is not None:
                self.learning_md_path.set(str(learning_md))
                self._set_assignment_name_from_md(learning_md)
                requested_day = video_items.day_key(state.get("learning_day_scope"), safe_filename=runtime_utils.safe_filename)
                self.learning_day_scope.set(requested_day)
                self._clear_learning_view_for_pending_md("已恢复上次 md，请点击“解析 md 文件”。")
            else:
                self.learning_md_path.set("")
                self._set_entry(self.assignment_name, "")
                if self.learning_day_combobox is not None:
                    self.learning_day_options = []
                    self.learning_day_combobox.configure(values=[])
                    self.learning_day_combobox.set("")
                    self.learning_day_scope.set(video_items.LEARNING_ALL_DAYS_KEY)
        except Exception as exc:
            self._append_log(f"恢复学习任务失败：{exc}")
            self.learning_md_path.set("")
            self._set_entry(self.assignment_name, "")

    def prompt_student_profile_if_needed(self) -> None:
        if self.student_profile_completed:
            return
        dialog = StudentProfileDialog(
            self,
            student_name=self._entry_value(self.student_name),
            school_name=self._entry_value(self.school_name),
        )
        if getattr(dialog, "cancelled", False):
            self.after(0, self.on_close)
            return
        if not dialog.result:
            self.after(50, self.prompt_student_profile_if_needed)
            return
        self._set_entry(self.student_name, dialog.result["student_name"])
        self._set_entry(self.school_name, dialog.result["school_name"])
        self.student_profile_completed = True
        self._save_ui_state()
        self.refresh_current_result_availability()

    def prompt_operation_guide_if_needed(self) -> None:
        if self.hide_operation_guide_on_startup.get():
            return
        if not self.student_profile_completed:
            self.after(200, self.prompt_operation_guide_if_needed)
            return
        self.show_operation_guide()

    def show_operation_guide(self) -> None:
        if self.operation_guide_dialog and self.operation_guide_dialog.winfo_exists():
            self.operation_guide_dialog.lift()
            self.operation_guide_dialog.focus_force()
            return
        self.operation_guide_dialog = OperationGuideDialog(
            self,
            hide_on_startup=self.hide_operation_guide_on_startup.get(),
            on_close=self._on_operation_guide_closed,
        )

    def _on_operation_guide_closed(self, result: dict[str, bool]) -> None:
        self.operation_guide_dialog = None
        self.hide_operation_guide_on_startup.set(result.get("hide_on_startup") is True)
        toggle = getattr(self, "operation_guide_toggle", None)
        sync_check_state = getattr(toggle, "sync_check_state", None)
        if callable(sync_check_state):
            sync_check_state()
        self._save_ui_state()

    def set_operation_guide_hidden(self) -> None:
        self._save_ui_state()

    def _set_entry(self, entry: ttk.Entry, value: str) -> None:
        old_state = str(entry.cget("state"))
        if old_state == "readonly":
            entry.configure(state="normal")
        entry.delete(0, tk.END)
        entry.insert(0, value)
        placeholder = str(getattr(entry, "_placeholder_text", ""))
        if placeholder:
            is_placeholder = not value or value == placeholder
            entry._placeholder_active = is_placeholder  # type: ignore[attr-defined]
            entry.configure(foreground="#8d9aa8" if is_placeholder else "#16211d")
        if old_state == "readonly":
            entry.configure(state="readonly")

    @staticmethod
    def _entry_value(entry: ttk.Entry) -> str:
        value = entry.get().strip()
        if getattr(entry, "_placeholder_active", False):
            return ""
        placeholder = str(getattr(entry, "_placeholder_text", ""))
        if placeholder and value == placeholder:
            return ""
        return value

    def _assignment_name_from_path(self, path: Path) -> str:
        return runtime_utils.assignment_name_from_markdown_path(path)

    def _set_assignment_name_from_md(self, markdown_path: Path) -> None:
        self._set_entry(self.assignment_name, self._assignment_name_from_path(markdown_path))

    def _current_assignment_name(self) -> str:
        markdown_path = self._current_learning_md()
        if markdown_path is not None:
            return self._assignment_name_from_path(markdown_path)
        return self.assignment_name.get().strip()

    def show_cloud_failure_notice(self, error_text: str) -> None:
        if "作业已截止" in error_text or "不再接收" in error_text:
            messagebox.showwarning(
                "作业已截止",
                f"{error_text}\n\n本地自查结果已保存，但不会再上传到云端。",
            )
            return
        if any(key in error_text for key in ("连接被重置", "超时", "连接被拒绝", "DNS", "无法解析", "无法连接")):
            messagebox.showwarning(
                "云端提交未完成",
                f"{error_text}\n\n本地自查结果已保存，可以稍后点击“重试云端提交”重新上传，不需要重新自查。",
            )
            return
        if "提交凭证无效" in error_text or "UNAUTHORIZED" in error_text:
            messagebox.showwarning(
                "云端提交未完成",
                f"{error_text}\n\n本地自查结果已保存。请先联系老师确认软件版本，再点击“重试云端提交”。",
            )
            return
        messagebox.showwarning(
            "云端连接失败",
            "云端提交失败，可能是服务器到期、地址变更或网络不可用。\n\n"
            f"具体原因：{error_text}\n\n"
            "本地自查结果已保存，可以稍后点击“重试云端提交”。不建议学生自行修改云端地址。",
        )

    def start_update_check(self, force: bool = False) -> None:
        self.update_controller.start_update_check(force=force)

    def _update_blocks_core_actions(self, show_message: bool = True) -> bool:
        if not getattr(self, "update_required", False):
            return False
        manifest = getattr(self, "update_manifest", None)
        version = getattr(manifest, "remote_version", "") or self.update_last_notified_version or "新版"
        if show_message:
            if messagebox.askyesno(
                "请先更新软件",
                f"发现新版本 v{version}。\n\n"
                "当前版本较旧，为避免解析、下载、自查或提交结果不一致，请先更新后再使用。\n\n"
                "是否现在下载并安装新版？",
            ):
                self.update_controller.start_update_download(manifest)
        return True

    def _save_ui_state(self) -> None:
        self.ui_state_save_after_id = None
        try:
            runtime_context.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            state = {
                "learning_md_path": self.learning_md_path.get().strip(),
                "learning_storage_dir": self.learning_storage_dir.get().strip(),
                "learning_day_scope": self._current_learning_day_key(),
                "student_name": self._entry_value(self.student_name),
                "school_name": self._entry_value(self.school_name),
                "student_profile_completed": self.student_profile_completed,
                "hide_operation_guide_on_startup": bool(self.hide_operation_guide_on_startup.get()),
                "update_last_checked_date": self.update_last_checked_date,
                "update_last_notified_version": self.update_last_notified_version,
                "updated_at": runtime_utils.now_text(),
            }
            runtime_context.UI_STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:
            self._append_log(f"保存界面状态失败：{exc}")

    def schedule_ui_state_save(self, delay_ms: int = 600) -> None:
        if self.ui_state_save_after_id:
            try:
                self.after_cancel(self.ui_state_save_after_id)
            except Exception:
                pass
        self.ui_state_save_after_id = self.after(delay_ms, self._save_ui_state)

    def _start_formal_codex_timer(self) -> None:
        if not self.task_runner.is_main_thread():
            self.task_runner.call_soon(self._start_formal_codex_timer)
            return
        self.formal_codex_waiting = True
        self.formal_codex_started_at = time.time()
        self.formal_codex_last_heartbeat = 0
        self.task_runner.call_soon(self._tick_formal_codex_timer)

    def _stop_formal_codex_timer(self) -> None:
        if not self.task_runner.is_main_thread():
            self.task_runner.call_soon(self._stop_formal_codex_timer)
            return
        self.formal_codex_waiting = False

    def _tick_formal_codex_timer(self) -> None:
        if not self.formal_codex_waiting:
            return
        elapsed = max(0, int(time.time() - self.formal_codex_started_at))
        minutes, seconds = divmod(elapsed, 60)
        self.codex_progress_text.set(
            f"Codex 正式自查中，已等待 {minutes:02d}:{seconds:02d}，正在等待模型返回..."
        )
        if elapsed >= self.formal_codex_last_heartbeat + 30:
            self.formal_codex_last_heartbeat = elapsed
            self._append_user_log(
                f"Codex 正式自查仍在运行：已等待 {minutes:02d}:{seconds:02d}。"
                "这一步无法显示模型内部正在读哪一行，但程序没有卡死。"
            )
        self.after(1000, self._tick_formal_codex_timer)

    def _append_log(self, text: str) -> None:
        with self.log_lock:
            line = text + "\n"
            self.full_log_lines.append(line)
            self.full_log_buffer.append(line)
            if self.full_log_flush_scheduled:
                return
            self.full_log_flush_scheduled = True
        if self.task_runner.is_main_thread():
            self.after(120, self._flush_full_log_buffer)
        else:
            self.task_runner.call_soon(lambda: self.after(120, self._flush_full_log_buffer))

    def _append_user_log(self, text: str) -> None:
        self._append_log(text)
        shown = self._student_friendly_text(text)
        with self.log_lock:
            self.log_buffer.append(shown + "\n")
            if self.log_flush_scheduled:
                return
            self.log_flush_scheduled = True
        if self.task_runner.is_main_thread():
            self.after(120, self._flush_log_buffer)
        else:
            self.task_runner.call_soon(lambda: self.after(120, self._flush_log_buffer))

    def _handle_task_runner_error(self, exc: BaseException) -> None:
        self._append_log(f"界面回调异常：{exc}")

    def _flush_log_buffer(self) -> None:
        with self.log_lock:
            self.log_flush_scheduled = False
            if not self.log_buffer:
                return
            chunk = "".join(self.log_buffer)
            self.log_buffer.clear()
        if self.log is None:
            return
        self.log.insert(tk.END, chunk)
        self.log.see(tk.END)

    def _flush_full_log_buffer(self) -> None:
        with self.log_lock:
            self.full_log_flush_scheduled = False
            if not self.full_log_buffer:
                return
            chunk = "".join(self.full_log_buffer)
            self.full_log_buffer.clear()
        if self.log_viewer is not None and self.log_viewer.winfo_exists():
            self.log_viewer.append_text(chunk)

    def open_log_viewer(self) -> None:
        if self.log_viewer is not None and self.log_viewer.winfo_exists():
            self.log_viewer.lift()
            self.log_viewer.focus_force()
            return
        self.log_viewer = LogViewerDialog(self, "".join(self.full_log_lines))
        self.log_viewer.protocol("WM_DELETE_WINDOW", self._close_log_viewer)

    def _close_log_viewer(self) -> None:
        if self.log_viewer is not None and self.log_viewer.winfo_exists():
            self.log_viewer.destroy()
        self.log_viewer = None

    def _set_busy(self, text: str) -> None:
        self.task_runner.set_var(self.status_text, self._student_friendly_text(text))

    def _on_body_frame_configure(self, _event: tk.Event) -> None:
        self.body_canvas.configure(scrollregion=self.body_canvas.bbox("all"))

    def _on_body_canvas_configure(self, event: tk.Event) -> None:
        self.body_canvas.itemconfigure(self.student_tab_window, width=event.width)
        self._responsive_pending_width = int(event.width)
        if self._responsive_after_id is not None:
            self.after_cancel(self._responsive_after_id)
        self._responsive_after_id = self.after(80, self._flush_responsive_layout)

    def _flush_responsive_layout(self) -> None:
        self._responsive_after_id = None
        responsive = getattr(self, "_apply_responsive_layout", None)
        if callable(responsive):
            responsive(self._responsive_pending_width)

    def toggle_fullscreen(self, _event: tk.Event | None = None) -> str:
        if not self._fullscreen:
            self._windowed_geometry = self.geometry()
            self._fullscreen = True
            self.attributes("-fullscreen", True)
            self.fullscreen_button_text.set("退出全屏")
        else:
            self.exit_fullscreen()
        return "break"

    def exit_fullscreen(self, _event: tk.Event | None = None) -> str:
        if self._fullscreen:
            self.attributes("-fullscreen", False)
            self._fullscreen = False
            self.fullscreen_button_text.set("全屏")
            if self._windowed_geometry:
                self.geometry(self._windowed_geometry)
        return "break"

    def _flush_body_scroll(self) -> None:
        self._body_scroll_after_id = None
        pixels = self._body_scroll_pixels
        self._body_scroll_pixels = 0.0
        bbox = self.body_canvas.bbox("all")
        if not bbox:
            return
        content_height = max(1, int(bbox[3] - bbox[1]))
        first, last = self.body_canvas.yview()
        visible_fraction = max(0.0, last - first)
        maximum = max(0.0, 1.0 - visible_fraction)
        next_first = max(0.0, min(maximum, first + pixels / content_height))
        self.body_canvas.yview_moveto(next_first)

    def _on_mousewheel(self, event: tk.Event) -> str | None:
        widget = getattr(event, "widget", None)
        if widget is None:
            widget = self.winfo_containing(event.x_root, event.y_root)
        if widget is None:
            return
        if self._widget_is_or_child(widget, self.learning_tree):
            return
        if self.log is not None and widget == self.log:
            return
        if isinstance(widget, tk.Text):
            return
        if getattr(event, "num", None) == 4:
            pixels = -72.0
        elif getattr(event, "num", None) == 5:
            pixels = 72.0
        else:
            delta = int(getattr(event, "delta", 0) or 0)
            if not delta:
                return "break"
            # 鼠标每格约 72 像素；精密触控板的小增量按比例累计。
            if abs(delta) < 120:
                pixels = -delta * 1.8
            else:
                pixels = max(-360.0, min(360.0, -delta / 120.0 * 72.0))
        self._body_scroll_pixels += pixels
        if self._body_scroll_after_id is None:
            self._body_scroll_after_id = self.after(16, self._flush_body_scroll)
        return "break"

    @staticmethod
    def _student_friendly_text(text: str) -> str:
        value = str(text or "")
        replacements = {
            "cookies.txt": "登录信息文件",
            "Cookie": "登录状态",
            "cookies": "登录状态",
            "Codex CLI": "Codex 命令行工具",
            "CLI": "命令行工具",
            "JSON": "结构化结果",
            "schema": "格式规则",
            "HTTP": "云端接口",
            "SSL": "网络连接",
            "yt-dlp": "视频下载组件",
            "douyin-downloader": "抖音下载组件",
            "DPAPI": "系统加密",
            "Netscape 格式": "浏览器导出格式",
            "base_url": "接口地址",
            "provider": "模型服务",
            "returncode": "返回状态",
            "stderr": "错误输出",
            "stdout": "运行输出",
            "non_video_direct_link": "此链接找不到视频",
            "direct_link": "视频链接",
            "shipin 聚合页": "抖音中转页",
            "真实视频 ID": "真实视频",
            "视频 ID": "视频编号",
        }
        for old, new in replacements.items():
            value = value.replace(old, new)
        value = re.sub(r"\bID\b", "编号", value)
        return value

    @staticmethod
    def _clean_codex_status_text(text: str) -> str:
        value = str(text or "").strip()
        prefix, separator, rest = value.partition("|")
        if separator and prefix.strip().endswith("%"):
            number = prefix.strip()[:-1].strip()
            if number.isdigit():
                return HomeworkDesktopApp._student_friendly_text(rest.strip())
        return HomeworkDesktopApp._student_friendly_text(value)

    @staticmethod
    def _widget_is_or_child(widget: tk.Widget, parent: tk.Widget | None) -> bool:
        current: tk.Widget | None = widget
        while current is not None:
            if current == parent:
                return True
            current = getattr(current, "master", None)
        return False

    def _on_learning_tree_mousewheel(self, event: tk.Event) -> str:
        if getattr(event, "num", None) == 4:
            units = -3
        elif getattr(event, "num", None) == 5:
            units = 3
        else:
            delta = int(getattr(event, "delta", 0) or 0)
            units = -int(delta / 120) if delta else 0
            if units == 0 and delta:
                units = -1 if delta > 0 else 1
        if units:
            self.learning_tree.yview_scroll(units, "units")
        return "break"

    def _on_log_mousewheel(self, event: tk.Event) -> str:
        if self.log is None:
            return "break"
        self.log.yview_scroll(int(-event.delta / 120), "units")
        return "break"

    def _start_codex_progress(self, text: str) -> None:
        def start() -> None:
            self.codex_check_running = True
            self.codex_check_started_at = time.time()
            self.codex_check_last_progress_at = time.time()
            self.codex_check_button.configure(state=tk.DISABLED)
            self.codex_repair_button.configure(state=tk.DISABLED)
            if getattr(self, "codex_cancel_button", None) is not None:
                self.codex_cancel_button.configure(state=tk.NORMAL)
            self.codex_progress_text.set(self._clean_codex_status_text(text))

        self.task_runner.call_soon(start)

    def _set_codex_progress(self, value: int, text: str) -> None:
        def update() -> None:
            self.codex_check_last_progress_at = time.time()
            self.codex_progress_text.set(self._clean_codex_status_text(text))

        self.task_runner.call_soon(update)

    def _finish_codex_progress(self, text: str) -> None:
        def finish() -> None:
            self.codex_check_running = False
            self.codex_check_started_at = None
            self.codex_check_last_progress_at = None
            self.codex_check_button.configure(state=tk.NORMAL)
            self.codex_repair_button.configure(state=tk.NORMAL)
            if getattr(self, "codex_cancel_button", None) is not None:
                self.codex_cancel_button.configure(state=tk.DISABLED)
            self.codex_progress_text.set(self._clean_codex_status_text(text))

        self.task_runner.call_soon(finish)

    def _show_info(self, title: str, message: str) -> None:
        self.task_runner.show_info(self._student_friendly_text(title), self._student_friendly_text(message))

    def _show_warning(self, title: str, message: str) -> None:
        self.task_runner.show_warning(self._student_friendly_text(title), self._student_friendly_text(message))

    def _show_error(self, title: str, message: str) -> None:
        self.task_runner.show_error(self._student_friendly_text(title), self._student_friendly_text(message))

    def open_path(self, path: Path) -> None:
        try:
            if path.suffix:
                path.parent.mkdir(parents=True, exist_ok=True)
            else:
                path.mkdir(parents=True, exist_ok=True)
            if not path.exists() and path.suffix:
                path.write_text("", encoding="utf-8")
            os.startfile(path)
        except Exception as exc:
            self._append_log(f"打开路径失败：{path}；{exc}")
            messagebox.showwarning(
                "打开失败",
                f"无法打开：\n{path}\n\n请检查文件是否被占用，或者换一个有权限的位置。",
            )

    def open_file_location(self, path: Path) -> None:
        path = path.resolve()
        if not path.exists():
            messagebox.showwarning("文件不存在", f"找不到本地文件：\n{path}")
            return
        if path.is_dir():
            self.open_path(path)
            return
        self.open_path(path.parent)


def main() -> None:
    # R3 / T-C1C2C3：legacy UI 启动也挂同一套进程日志与异常钩子。
    app_logging.setup_logging()
    app_logging.install_all_hooks()
    try:
        startup_storage_check.ensure_startup_storage_ready()
    except startup_storage_check.StartupStorageCheckError as exc:
        root = tk.Tk()
        root.withdraw()
        try:
            messagebox.showerror("软件无法保存数据", str(exc), parent=root)
        finally:
            root.destroy()
        return
    if not acquire_single_instance_lock():
        return
    try:
        HomeworkDesktopApp().mainloop()
    finally:
        release_single_instance_lock()


if __name__ == "__main__":
    main()
