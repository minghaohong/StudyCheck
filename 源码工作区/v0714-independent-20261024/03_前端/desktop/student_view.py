# -*- coding: utf-8 -*-
"""StudyCheck 学生端视图（v0.1.9 浅色玻璃磨砂海洋蓝 UI）

仅重写视觉与布局层。所有 `app.xxx` 属性 / 回调引用保持与 v0.1.8 一致，
逻辑层（workflows / services / controller 调用）零改动。
"""

from __future__ import annotations

import importlib
import json
import tkinter as tk
from tkinter import ttk

from desktop import result_controller  # noqa: F401  仅保持命名空间兼容
from desktop.ui_kit import RoundBadge

PAGE_BG = "#F3F6FA"


def format_teacher_result(row: dict | None) -> dict[str, str]:
    """把本地/云端教师结论统一成学生端可直接展示的三行文本。"""
    row = row or {}
    status = str(row.get("teacher_status") or row.get("status") or "none").strip().lower()
    note = str(row.get("teacher_note") or "").strip()
    reviewer = str(row.get("teacher_reviewer") or "").strip()
    final_score = row.get("final_score")
    teacher_score = row.get("teacher_score")
    ai_score = row.get("score")
    ai_weight = row.get("ai_weight_percent")
    approved = status in {"approved", "teacher_confirmed", "passed"}
    returned = status in {"returned", "rejected", "teacher_check_failed", "manual_rejected", "returned_for_revision"}

    if returned:
        return {
            "status": "已退回",
            "detail": "老师已退回本次提交。" + (f"备注：{note}" if note else ""),
            "meta": f"评价教师：{reviewer}" if reviewer else "",
        }
    if approved and final_score not in (None, ""):
        final_text = f"{float(final_score):.1f} 分"
        if ai_weight not in (None, "") and int(ai_weight) == 0:
            detail = "教师独立评分，不参考 AI 初评"
            meta_bits = ["教师 100%"]
        else:
            detail_bits = []
            if teacher_score not in (None, ""):
                detail_bits.append(f"教师评分 {float(teacher_score):.1f} 分")
            if ai_score not in (None, ""):
                detail_bits.append(f"AI 初评 {float(ai_score):.1f} 分")
            detail = "；".join(detail_bits) or "老师已确认本次最终成绩。"
            meta_bits = []
            if ai_weight not in (None, ""):
                weight = int(ai_weight)
                meta_bits.append(f"AI {weight}% · 教师 {100 - weight}%")
        if reviewer:
            meta_bits.append(f"评价教师：{reviewer}")
        if note:
            meta_bits.append(f"备注：{note}")
        return {"status": final_text, "detail": detail, "meta": " · ".join(meta_bits)}
    if approved:
        return {
            "status": "已确认",
            "detail": "老师已确认本次结果。" + (f"备注：{note}" if note else ""),
            "meta": f"评价教师：{reviewer}" if reviewer else "",
        }
    return {
        "status": "待教师评分",
        "detail": "云端已收件，等待老师给出正式成绩。" + (f"备注：{note}" if note else ""),
        "meta": f"评价教师：{reviewer}" if reviewer else "",
    }


def _rounded_card(parent: tk.Misc, inner_style: str = "TimelineCard.TFrame",
                  radius: int = 16) -> tuple[ttk.Frame, ttk.Frame]:
    """创建轻量卡片。

    页面滚动区不再使用嵌套 Canvas 绘制圆角和半透明阴影。Windows Tk
    在滚动或全屏调整尺寸时会反复重绘这些多边形，导致明显卡顿。
    """
    del radius
    card = ttk.Frame(parent, style=inner_style)
    inner = ttk.Frame(card, style=inner_style, padding=(18, 14))
    inner.pack(fill=tk.BOTH, expand=True)
    return card, inner


def build_ui(app: tk.Misc) -> None:
    root = ttk.Frame(app, style="App.TFrame")
    root.pack(fill=tk.BOTH, expand=True)

    # ---- 浅色海洋玻璃背景（Canvas 铺渐变图，露边由底色兜底） ----
    bg_canvas = tk.Canvas(root, highlightthickness=0, bd=0, bg=PAGE_BG)
    bg_canvas.pack(fill=tk.BOTH, expand=True)
    app._bg_canvas = bg_canvas
    # 浅色工作台使用纯色底，避免大面积深色背景压迫正文区域。

    # ---- 玻璃头部 ----
    header = ttk.Frame(bg_canvas, style="Hero.TFrame", padding=(24, 14, 24, 14))
    header_window = bg_canvas.create_window(0, 0, anchor=tk.NW, window=header)
    header.columnconfigure(1, weight=1)

    brand = ttk.Frame(header, style="Hero.TFrame")
    brand.grid(row=0, column=0, sticky=tk.W)
    ttk.Label(brand, text="StudyCheck", style="HeroTitle.TLabel").pack(side=tk.LEFT)
    ttk.Label(brand, text="  学习作业自查助手", style="HeroSub.TLabel").pack(side=tk.LEFT, padx=(10, 0))

    status_area = ttk.Frame(header, style="Hero.TFrame")
    status_area.grid(row=0, column=2, sticky=tk.E)
    ttk.Label(status_area, text="●", style="Status.TLabel").pack(side=tk.LEFT)
    ttk.Label(status_area, textvariable=app.status_text, style="Status.TLabel").pack(side=tk.LEFT, padx=(4, 14))
    ttk.Label(status_area, textvariable=app.update_status_text, style="HeroSub.TLabel").pack(side=tk.LEFT, padx=(0, 12))
    ttk.Button(status_area, text="使用指南", style="Secondary.TButton", command=app.show_operation_guide).pack(side=tk.LEFT, padx=(0, 8))
    ttk.Button(
        status_area,
        textvariable=app.fullscreen_button_text,
        style="Secondary.TButton",
        command=app.toggle_fullscreen,
    ).pack(side=tk.LEFT, padx=(0, 8))
    ttk.Button(status_area, text="检查更新", style="Secondary.TButton", command=lambda: app.start_update_check(force=True)).pack(side=tk.LEFT)

    # ---- 内容滚动区（逻辑引用保持不变） ----
    body = ttk.Frame(bg_canvas, style="App.TFrame")
    app.body_canvas = tk.Canvas(body, highlightthickness=0, bd=0, bg=PAGE_BG)
    app.body_scrollbar = ttk.Scrollbar(body, orient=tk.VERTICAL, command=app.body_canvas.yview)
    app.body_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
    app.body_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    app.student_tab = ttk.Frame(app.body_canvas, style="App.TFrame", padding=(30, 22, 30, 26))
    app.student_tab_window = app.body_canvas.create_window((0, 0), window=app.student_tab, anchor=tk.NW)
    app.body_canvas.configure(yscrollcommand=app.body_scrollbar.set)
    app.body_canvas.bind("<Configure>", app._on_body_canvas_configure)
    app.student_tab.bind("<Configure>", app._on_body_frame_configure)
    app.body_canvas.bind("<Enter>", lambda _event: app.body_canvas.focus_set())
    # 单一应用级滚轮入口，避免 Canvas/子控件/bind_all 多次处理同一事件。
    app.bind_all("<MouseWheel>", app._on_mousewheel)
    app.bind_all("<Button-4>", app._on_mousewheel)
    app.bind_all("<Button-5>", app._on_mousewheel)

    root.columnconfigure(0, weight=1)
    root.rowconfigure(0, weight=1)

    # body 作为背景画布上的固定窗口（只创建一次）
    body_window = bg_canvas.create_window(0, 64, anchor=tk.NW, window=body)

    def _resize_header(_event: tk.Event | None = None) -> None:
        try:
            bg_canvas.coords(header_window, 0, 0)
            bg_canvas.itemconfigure(header_window, width=bg_canvas.winfo_width())
            bg_canvas.coords(body_window, 0, 64)
            bg_canvas.itemconfigure(
                body_window,
                width=bg_canvas.winfo_width(),
                height=max(0, bg_canvas.winfo_height() - 64),
            )
        except Exception:
            pass

    bg_canvas.bind("<Configure>", _resize_header)
    _resize_header()
    app.homework_section = body

    # 构建完整学生页（逻辑引用所需控件在此创建）
    build_student_tab(app)



def build_student_tab(app: tk.Misc) -> None:
    student_tab = app.student_tab
    student_tab.columnconfigure(0, weight=1)
    student_tab.rowconfigure(3, weight=1)

    # 局部样式：日历与任务类型切换
    style = ttk.Style(app)
    style.configure("CalendarDay.TButton", padding=(14, 12), font=("Microsoft YaHei UI", 10, "bold"),
                    background="#EEF3F8", foreground="#334155", bordercolor="#D7E0EA", borderradius=10)
    style.configure("CalendarActive.TButton", padding=(14, 12), font=("Microsoft YaHei UI", 10, "bold"),
                    background="#2563EB", foreground="#FFFFFF", bordercolor="#2563EB", borderradius=10)
    style.map("CalendarDay.TButton",
              background=[("active", "#DCE9ED"), ("pressed", "#CFDDE1")],
              foreground=[("disabled", "#9AA8AD")])
    style.map("CalendarActive.TButton",
              background=[("active", "#1F7893"), ("pressed", "#17667F")])
    style.configure("Pill.TButton", padding=(18, 10), font=("Microsoft YaHei UI", 10, "bold"),
                    background="#E8F1F5", foreground="#35506B", bordercolor="#C8DCE2", borderradius=12)
    style.configure("PillActive.TButton", padding=(18, 10), font=("Microsoft YaHei UI", 10, "bold"),
                    background="#0F3A50", foreground="#FFFFFF", bordercolor="#0F3A50", borderradius=12)
    style.map("Pill.TButton", background=[("active", "#DCE9ED")])
    style.map("PillActive.TButton", background=[("active", "#0A2C3E")])
    style.configure("GlassTitle.TLabel", background="#FBFCFE", foreground="#172033", font=("Microsoft YaHei UI", 13, "bold"))
    style.configure("GlassText.TLabel", background="#FBFCFE", foreground="#526173", font=("Microsoft YaHei UI", 10))
    style.configure("GlassSub.TLabel", background="#FBFCFE", foreground="#8190A3", font=("Microsoft YaHei UI", 9))
    style.configure("ResultCard.TFrame", background="#FFFFFF")
    style.configure("ResultTitle.TLabel", background="#FFFFFF", foreground="#172033", font=("Microsoft YaHei UI", 12, "bold"))
    style.configure("ResultDot.TLabel", background="#FFFFFF", font=("Microsoft YaHei UI", 13, "bold"))
    style.configure("ResultState.TLabel", background="#FFFFFF", foreground="#0F3A50", font=("Microsoft YaHei UI", 11, "bold"))
    style.configure("ResultText.TLabel", background="#FFFFFF", foreground="#3A5A6A", font=("Microsoft YaHei UI", 9))
    style.configure("ResultMeta.TLabel", background="#FFFFFF", foreground="#9AA8AD", font=("Microsoft YaHei UI", 8))
    style.configure("SectionTitle.TLabel", background=PAGE_BG, foreground="#172033", font=("Microsoft YaHei UI", 17, "bold"))
    style.configure("SectionSub.TLabel", background=PAGE_BG, foreground="#66758A", font=("Microsoft YaHei UI", 10))
    style.configure("SideBar.TFrame", background="#183B56")
    style.configure("SideBarTitle.TLabel", background="#183B56", foreground="#FFFFFF", font=("Microsoft YaHei UI", 13, "bold"))
    style.configure("SideBarSub.TLabel", background="#183B56", foreground="#C7DBE8", font=("Microsoft YaHei UI", 9))
    style.configure("Workspace.TNotebook", background=PAGE_BG, borderwidth=0, tabmargins=(0, 0, 0, 8))
    style.configure(
        "Workspace.TNotebook.Tab",
        padding=(24, 11),
        font=("Microsoft YaHei UI", 11, "bold"),
        background="#E7EDF5",
        foreground="#526173",
        borderwidth=0,
    )
    style.map(
        "Workspace.TNotebook.Tab",
        background=[("selected", "#183B56"), ("active", "#D9E5EF")],
        foreground=[("selected", "#FFFFFF"), ("active", "#183B56")],
    )
    style.configure("Task.TNotebook", background="#FFFFFF", borderwidth=0, tabmargins=(0, 0, 0, 8))
    style.configure(
        "Task.TNotebook.Tab",
        padding=(18, 10),
        font=("Microsoft YaHei UI", 10, "bold"),
        background="#EEF3F8",
        foreground="#526173",
        borderwidth=0,
    )
    style.map(
        "Task.TNotebook.Tab",
        background=[("selected", "#2563EB"), ("active", "#DCE7F8")],
        foreground=[("selected", "#FFFFFF"), ("active", "#1E4FA3")],
    )

    # ============ 欢迎区 ============
    welcome = ttk.Frame(student_tab, style="App.TFrame")
    welcome.grid(row=0, column=0, sticky=tk.EW)
    welcome.columnconfigure(0, weight=1)
    ttk.Label(welcome, text="欢迎使用 StudyCheck", style="SectionTitle.TLabel").grid(row=0, column=0, sticky=tk.W)
    ttk.Label(welcome, textvariable=app.next_step_text, style="SectionSub.TLabel", wraplength=760, justify=tk.LEFT).grid(row=1, column=0, sticky=tk.W, pady=(6, 0))

    # ============ 本周学习日历 ============
    calendar_card, calendar_inner = _rounded_card(student_tab)
    calendar_card.grid(row=1, column=0, sticky=tk.EW, pady=(16, 0))
    calendar_inner.columnconfigure(0, weight=1)
    ttk.Label(calendar_inner, text="本周学习日历", style="GlassTitle.TLabel").grid(row=0, column=0, sticky=tk.W)
    ttk.Label(calendar_inner, text="选择提交时间后，自查范围会按当天作业生成。", style="GlassText.TLabel").grid(row=1, column=0, sticky=tk.W, pady=(2, 8))
    app.calendar_days_row = ttk.Frame(calendar_inner, style="TimelineCard.TFrame")
    app.calendar_days_row.grid(row=2, column=0, sticky=tk.EW, pady=(4, 0))
    app.calendar_day_buttons: list[ttk.Button] = []
    app.calendar_day_selected_index = tk.IntVar(value=-1)
    app._calendar_selected_style_index = -1

    def _select_calendar_day(index: int) -> None:
        if app.learning_day_combobox is not None:
            try:
                app.learning_day_combobox.current(index)
            except Exception:
                return
        for btn_index, button in enumerate(app.calendar_day_buttons):
            button.configure(style="CalendarActive.TButton" if btn_index == index else "CalendarDay.TButton")
        app._calendar_selected_style_index = index
        app.on_learning_day_selected()

    def _refresh_calendar() -> None:
        options = list(getattr(app, "learning_day_options", None) or [])
        for button in app.calendar_day_buttons:
            button.destroy()
        app.calendar_day_buttons.clear()
        if not options:
            return
        for index, option in enumerate(options):
            label = str(option.get("label") or "")
            head = label.split("（", 1)[0] if "（" in label else label
            count = label.split("（", 1)[1].rstrip("）") if "（" in label else ""
            cell = ttk.Frame(app.calendar_days_row, style="TimelineCard.TFrame")
            cell.grid(row=0, column=index, padx=(0, 8), sticky=tk.EW)
            app.calendar_days_row.columnconfigure(index, weight=1)
            button = ttk.Button(cell, text=head, style="CalendarDay.TButton",
                                command=lambda i=index: _select_calendar_day(i))
            button.pack(fill=tk.X)
            if count:
                ttk.Label(cell, text=count, style="GlassSub.TLabel").pack(pady=(2, 0))
            app.calendar_day_buttons.append(button)

    app._refresh_calendar = _refresh_calendar
    app._select_calendar_day = _select_calendar_day
    _refresh_calendar()

    # 学习日选项更新后联动刷新日历按钮（UI 层挂接，不动逻辑）
    try:
        _orig_refresh_day_options = app._refresh_learning_day_options

        def _wrapped_refresh_day_options(course: dict) -> None:
            _orig_refresh_day_options(course)
            try:
                app._refresh_calendar()
            except Exception:
                pass

        app._refresh_learning_day_options = _wrapped_refresh_day_options
    except Exception:
        pass

    # ============ 当前任务状态 ============
    bridge_card, bridge_inner = _rounded_card(student_tab)
    bridge_card.grid(row=2, column=0, sticky=tk.EW, pady=(14, 0))
    bridge_inner.columnconfigure(0, weight=1)
    ttk.Label(bridge_inner, text="当前学习任务", style="GlassTitle.TLabel").grid(row=0, column=0, sticky=tk.W)
    ttk.Label(bridge_inner, textvariable=app.video_download_status, style="GlassText.TLabel", wraplength=720, justify=tk.LEFT).grid(row=1, column=0, sticky=tk.W, pady=(2, 8))
    app.operation_guide_toggle = check_toggle(
        bridge_inner,
        text="熟练后不再自动弹出操作指南",
        variable=app.hide_operation_guide_on_startup,
        command=app.set_operation_guide_hidden,
    )
    app.operation_guide_toggle.grid(row=2, column=0, sticky=tk.W, pady=(4, 0))

    # ============ 主工作区：固定页签替代超长滚动页 ============
    workspace_tabs = ttk.Notebook(student_tab, style="Workspace.TNotebook")
    workspace_tabs.grid(row=3, column=0, sticky=tk.NSEW, pady=(16, 0))
    workflow_page = ttk.Frame(workspace_tabs, style="App.TFrame", padding=(4, 12, 4, 4))
    result_page = ttk.Frame(workspace_tabs, style="App.TFrame", padding=(16, 16))
    workspace_tabs.add(workflow_page, text="  学习工作台  ")
    workspace_tabs.add(result_page, text="  结果与反馈  ")
    app.workspace_tabs = workspace_tabs

    workflow_page.columnconfigure(0, weight=1)
    workflow_page.rowconfigure(0, weight=1)
    dashboard = ttk.Frame(workflow_page, style="App.TFrame")
    dashboard.grid(row=0, column=0, sticky=tk.NSEW)
    dashboard.columnconfigure(0, weight=7)
    dashboard.columnconfigure(1, weight=3)
    dashboard.rowconfigure(0, weight=1)

    task_tabs = ttk.Notebook(dashboard, style="Task.TNotebook")
    task_tabs.grid(row=0, column=0, sticky=tk.NSEW, padx=(0, 20))
    prepare_tab = ttk.Frame(task_tabs, style="App.TFrame", padding=(12, 14))
    learn_tab = ttk.Frame(task_tabs, style="App.TFrame", padding=(12, 14))
    submit_tab = ttk.Frame(task_tabs, style="App.TFrame", padding=(12, 14))
    task_tabs.add(prepare_tab, text="  ① 准备任务  ")
    task_tabs.add(learn_tab, text="  ② 学习作业  ")
    task_tabs.add(submit_tab, text="  ③ 自查提交  ")
    app.task_tabs = task_tabs
    for page in (prepare_tab, learn_tab, submit_tab):
        page.columnconfigure(0, weight=1)
    prepare_tab.rowconfigure(1, weight=1)
    learn_tab.rowconfigure(0, weight=1)
    submit_tab.rowconfigure(0, weight=1)

    # ---- 步骤 1：检查 Codex CLI ----
    codex_card, codex_inner = _rounded_card(prepare_tab)
    codex_card.grid(row=0, column=0, sticky=tk.EW, pady=(0, 14))
    codex_inner.columnconfigure(1, weight=1)
    RoundBadge(codex_inner, "1", bg="#2563EB").grid(row=0, column=0, rowspan=2, sticky=tk.NW, padx=(0, 12))
    ttk.Label(codex_inner, text="检查 Codex CLI", style="TimelineTitle.TLabel").grid(row=0, column=1, sticky=tk.W)
    ttk.Label(codex_inner, textvariable=app.codex_progress_text, style="TimelineText.TLabel", wraplength=460).grid(row=1, column=1, sticky=tk.W, pady=(2, 8))
    codex_actions = ttk.Frame(codex_inner, style="TimelineCard.TFrame")
    codex_actions.grid(row=2, column=1, columnspan=2, sticky=tk.W, pady=(6, 0))
    app.codex_repair_button = ttk.Button(codex_actions, text="检测/修复 Codex CLI", style="Secondary.TButton", command=app.start_codex_repair)
    app.codex_repair_button.pack(side=tk.LEFT)
    app.codex_check_button = ttk.Button(codex_actions, text="开始自查", style="Accent.TButton", command=app.start_codex_check)
    app.codex_check_button.pack(side=tk.LEFT, padx=(10, 0))

    # ---- 步骤 2：导入学习任务 ----
    parse_card, parse_inner = _rounded_card(prepare_tab)
    parse_card.grid(row=1, column=0, sticky=tk.EW, pady=(0, 14))
    parse_inner.columnconfigure(1, weight=1)
    RoundBadge(parse_inner, "2", bg="#2563EB").grid(row=0, column=0, rowspan=2, sticky=tk.NW, padx=(0, 12))
    ttk.Label(parse_inner, text="导入学习任务", style="TimelineTitle.TLabel").grid(row=0, column=1, sticky=tk.W)
    ttk.Label(parse_inner, textvariable=app.learning_md_path, style="TimelineText.TLabel", wraplength=460, justify=tk.LEFT).grid(row=1, column=1, sticky=tk.W, pady=(2, 8))
    parse_actions = ttk.Frame(parse_inner, style="TimelineCard.TFrame")
    parse_actions.grid(row=2, column=1, columnspan=2, sticky=tk.W, pady=(6, 0))
    ttk.Button(parse_actions, text="选择学习任务", style="Secondary.TButton", command=app.choose_learning_md).pack(side=tk.LEFT)
    app.learning_md_parse_button = ttk.Button(parse_actions, text="解析学习任务", style="Accent.TButton", command=app.parse_selected_learning_md)
    app.learning_md_parse_button.pack(side=tk.LEFT, padx=(10, 0))
    app.learning_md_cancel_button = ttk.Button(parse_actions, text="取消解析", style="Secondary.TButton", command=app.cancel_learning_md_parse, state=tk.DISABLED)
    app.learning_md_cancel_button.pack(side=tk.LEFT, padx=(10, 0))
    app.learning_video_download_button = ttk.Button(
        parse_actions,
        text="下载视频",
        style="Accent.TButton",
        command=app.start_video_download,
        state=tk.DISABLED,
    )
    app.learning_video_download_button.pack(side=tk.LEFT, padx=(10, 0))

    # ---- 步骤 3：观看下载视频并填写作业 ----
    watch_card, watch_inner = _rounded_card(learn_tab)
    watch_card.grid(row=0, column=0, sticky=tk.NSEW)
    watch_inner.columnconfigure(0, weight=1)
    watch_inner.rowconfigure(5, weight=1)
    RoundBadge(watch_inner, "3", bg="#2563EB").grid(row=0, column=0, rowspan=2, sticky=tk.NW, padx=(0, 12))
    ttk.Label(watch_inner, text="观看下载视频并填写作业", style="TimelineTitle.TLabel").grid(row=0, column=1, sticky=tk.W)
    ttk.Label(watch_inner, textvariable=app.video_download_status, style="TimelineText.TLabel", wraplength=440).grid(row=1, column=1, sticky=tk.W, pady=(2, 8))
    watch_actions = ttk.Frame(watch_inner, style="TimelineCard.TFrame")
    watch_actions.grid(row=2, column=1, columnspan=2, sticky=tk.W, pady=(6, 0))
    ttk.Button(watch_actions, text="打开文件夹", style="Secondary.TButton", command=app.open_current_learning_video_dir).pack(side=tk.LEFT)
    app.learning_play_button = ttk.Button(watch_actions, text="播放并填写作业", style="Accent.TButton", command=app.open_selected_learning_video)
    app.learning_play_button.pack(side=tk.LEFT, padx=(10, 0))
    progress_row = ttk.Frame(watch_inner, style="TimelineCard.TFrame")
    progress_row.grid(row=3, column=1, columnspan=2, sticky=tk.EW, pady=(10, 0))
    progress_row.columnconfigure(0, weight=1)
    app.learning_progress = ttk.Progressbar(progress_row, mode="determinate", maximum=100, length=260, style="Download.Horizontal.TProgressbar")
    app.learning_progress.grid(row=0, column=0, sticky=tk.EW)
    ttk.Label(progress_row, textvariable=app.learning_progress_text, width=22, style="TimelineText.TLabel").grid(row=0, column=1, padx=(12, 0))
    details_actions = ttk.Frame(watch_inner, style="TimelineCard.TFrame")
    details_actions.grid(row=4, column=1, columnspan=2, sticky=tk.W, pady=(12, 0))
    ttk.Button(details_actions, text="查看要求", style="Secondary.TButton", command=app.show_learning_requirements_detail).pack(side=tk.LEFT)
    ttk.Button(details_actions, text="查看详情", style="Secondary.TButton", command=app.show_learning_evidence_detail).pack(side=tk.LEFT, padx=(8, 0))
    ttk.Button(details_actions, text="打开记录目录", style="Secondary.TButton", command=app.open_selected_learning_task_dir).pack(side=tk.LEFT, padx=(8, 0))
    ttk.Button(details_actions, text="刷新清单", style="Secondary.TButton", command=lambda: app.schedule_learning_video_list_refresh(sync=True, delay_ms=0, notify=True)).pack(side=tk.LEFT, padx=(8, 0))

    details = ttk.Frame(watch_inner, style="TimelineCard.TFrame")
    details.grid(row=5, column=1, columnspan=2, sticky=tk.NSEW, pady=(12, 0))
    details.columnconfigure(0, weight=1)
    details.rowconfigure(0, weight=1)
    app.learning_error_box = ttk.Frame(details, padding=(10, 8), style="ErrorBox.TFrame")
    app.learning_error_label = ttk.Label(app.learning_error_box, textvariable=app.learning_error_text, style="ErrorText.TLabel", wraplength=600, justify=tk.LEFT)
    app.learning_error_label.pack(anchor=tk.W, fill=tk.X)
    list_box = ttk.Frame(details, style="Card.TFrame")
    list_box.grid(row=0, column=0, sticky=tk.NSEW)
    list_box.columnconfigure(0, weight=1)
    list_box.rowconfigure(0, weight=1)
    learning_columns = ("status", "title", "source")
    app.learning_tree = ttk.Treeview(list_box, columns=learning_columns, show="tree headings", height=4)
    app.learning_tree.heading("#0", text="序号")
    app.learning_tree.heading("status", text="状态")
    app.learning_tree.heading("title", text="视频")
    app.learning_tree.heading("source", text="来源")
    app.learning_tree.column("#0", width=56, anchor=tk.CENTER, stretch=False)
    app.learning_tree.column("status", width=88, anchor=tk.CENTER, stretch=False)
    app.learning_tree.column("title", width=360)
    app.learning_tree.column("source", width=220)
    app.learning_tree.grid(row=0, column=0, sticky=tk.NSEW)
    app.learning_tree.bind("<Double-1>", lambda _event: app.open_selected_learning_video())
    app.learning_tree.bind("<<TreeviewSelect>>", app.on_learning_video_selected)
    app.learning_tree.bind("<Enter>", lambda _event: app.learning_tree.focus_set())
    app.learning_tree.bind("<MouseWheel>", app._on_learning_tree_mousewheel)
    app.learning_tree.bind("<Button-4>", app._on_learning_tree_mousewheel)
    app.learning_tree.bind("<Button-5>", app._on_learning_tree_mousewheel)
    learning_scroll = ttk.Scrollbar(list_box, orient=tk.VERTICAL, command=app.learning_tree.yview)
    learning_scroll.grid(row=0, column=1, sticky="ns")
    app.learning_tree.configure(yscrollcommand=learning_scroll.set)

    # ---- 步骤 4：自查并提交 ----
    submit_card, submit_inner = _rounded_card(submit_tab)
    submit_card.grid(row=0, column=0, sticky=tk.NSEW)
    submit_inner.columnconfigure(1, weight=1)
    RoundBadge(submit_inner, "4", bg="#2563EB").grid(row=0, column=0, rowspan=3, sticky=tk.NW, padx=(0, 12))
    ttk.Label(submit_inner, text="自查并提交", style="TimelineTitle.TLabel").grid(row=0, column=1, columnspan=2, sticky=tk.W)
    ttk.Label(submit_inner, text="选择提交时间后，自查范围会按当天作业生成。", style="TimelineText.TLabel").grid(row=1, column=1, columnspan=2, sticky=tk.W, pady=(2, 8))
    ttk.Label(submit_inner, text="提交时间", style="Field.TLabel").grid(row=2, column=1, sticky=tk.W, padx=(0, 10))
    app.learning_day_combobox = ttk.Combobox(submit_inner, state="readonly", width=28)
    app.learning_day_combobox.grid(row=2, column=2, sticky=tk.W)
    app.learning_day_combobox.bind("<<ComboboxSelected>>", app.on_learning_day_selected)
    submit_actions = ttk.Frame(submit_inner, style="TimelineCard.TFrame")
    submit_actions.grid(row=3, column=1, columnspan=2, sticky=tk.W, pady=(10, 0))
    app.student_submit_button = ttk.Button(submit_actions, text="自查并提交", style="Accent.TButton", command=app.start_student_submit)
    app.student_submit_button.pack(side=tk.LEFT)
    app.codex_cancel_button = ttk.Button(submit_actions, text="取消自查", style="Secondary.TButton", command=app.cancel_student_submit, state=tk.DISABLED)
    app.codex_cancel_button.pack(side=tk.LEFT, padx=(10, 0))
    app.view_result_button = ttk.Button(submit_actions, text="查看结果", style="Secondary.TButton", command=app.show_current_result, state=tk.DISABLED)
    app.view_result_button.pack(side=tk.LEFT, padx=(10, 0))
    app.retry_cloud_submit_button = ttk.Button(submit_actions, text="重试云端提交", style="Secondary.TButton", command=app.retry_cloud_submit, state=tk.DISABLED)
    app.retry_cloud_submit_button.pack(side=tk.LEFT, padx=(10, 0))
    options_row = ttk.Frame(submit_inner, style="TimelineCard.TFrame")
    options_row.grid(row=4, column=1, columnspan=2, sticky=tk.W, pady=(10, 0))
    check_toggle(options_row, text="提交成功后删除本地关于此作业的信息（包括视频、答案、记录等）", variable=app.delete_videos_after_submit).pack(side=tk.LEFT)

    # ---- 隐藏资料域（逻辑引用保留） ----
    hidden_profile = ttk.Frame(app.student_tab, style="App.TFrame")
    app.student_name_text = tk.StringVar()
    app.school_name_text = tk.StringVar()
    app.assignment_name_text = tk.StringVar()
    app.student_name = ttk.Entry(hidden_profile, textvariable=app.student_name_text)
    app.school_name = ttk.Entry(hidden_profile, textvariable=app.school_name_text)
    app.assignment_name = ttk.Entry(hidden_profile, textvariable=app.assignment_name_text)
    app.assignment_name.configure(state="readonly")

    # ---- 右侧栏：学生与任务 ----
    context_card, context = _rounded_card(dashboard, inner_style="Card.TFrame")
    context_card.grid(row=0, column=1, sticky=tk.NSEW)
    context_card.configure(width=330)
    context_card.grid_propagate(False)
    context.columnconfigure(1, weight=1)
    sidebar_bar = ttk.Frame(context, style="SideBar.TFrame", padding=(14, 10))
    sidebar_bar.grid(row=0, column=0, columnspan=2, sticky=tk.EW, pady=(0, 16))
    ttk.Label(sidebar_bar, text="学生与任务", style="SideBarTitle.TLabel").pack(side=tk.LEFT)
    ttk.Label(sidebar_bar, text="个人信息", style="SideBarSub.TLabel").pack(side=tk.LEFT, padx=(10, 0))
    ttk.Label(context, text="姓名", style="ContextKey.TLabel").grid(row=1, column=0, sticky=tk.W, pady=8)
    ttk.Label(context, textvariable=app.student_name_text, style="ContextValue.TLabel", wraplength=190).grid(row=1, column=1, sticky=tk.W, pady=8)
    ttk.Label(context, text="学校", style="ContextKey.TLabel").grid(row=2, column=0, sticky=tk.W, pady=8)
    ttk.Label(context, textvariable=app.school_name_text, style="ContextValue.TLabel", wraplength=190).grid(row=2, column=1, sticky=tk.W, pady=8)
    ttk.Label(context, text="作业", style="ContextKey.TLabel").grid(row=3, column=0, sticky=tk.W, pady=8)
    ttk.Label(context, textvariable=app.assignment_name_text, style="ContextValue.TLabel", wraplength=190).grid(row=3, column=1, sticky=tk.W, pady=8)
    ttk.Label(context, text="当前状态", style="ContextKey.TLabel").grid(row=4, column=0, sticky=tk.W, pady=8)
    ttk.Label(context, textvariable=app.status_text, style="ContextValue.TLabel", wraplength=190).grid(row=4, column=1, sticky=tk.W, pady=8)
    ttk.Label(context, text="下载状态", style="ContextKey.TLabel").grid(row=5, column=0, sticky=tk.W, pady=8)
    ttk.Label(context, textvariable=app.video_download_status, style="ContextValue.TLabel", wraplength=190).grid(row=5, column=1, sticky=tk.W, pady=8)

    app.daily_reminder_box = ttk.Frame(context, padding=(12, 10), style="ReminderNeutral.TFrame")
    app.daily_reminder_box.grid(row=6, column=0, columnspan=2, sticky=tk.EW, pady=(22, 0))
    app.daily_reminder_box.columnconfigure(1, weight=1)
    reminder_image = app.asset_images.get("reminder")
    app.daily_reminder_bell = ttk.Label(app.daily_reminder_box, text="" if reminder_image is not None else "○", image=reminder_image, style="ReminderNeutralDot.TLabel")
    app.daily_reminder_bell.grid(row=0, column=0, rowspan=2, sticky=tk.NW, padx=(0, 10))
    app.daily_reminder_title = ttk.Label(app.daily_reminder_box, text="今日提交提醒", style="ReminderNeutralTitle.TLabel")
    app.daily_reminder_title.grid(row=0, column=1, sticky=tk.W)
    app.daily_reminder_label = ttk.Label(app.daily_reminder_box, textvariable=app.daily_reminder_text, style="ReminderNeutralText.TLabel", wraplength=220, justify=tk.LEFT)
    app.daily_reminder_label.grid(row=1, column=1, sticky=tk.EW, pady=(2, 0))
    ttk.Button(context, text="刷新提醒", style="Secondary.TButton", command=app.start_daily_reminder_check).grid(row=7, column=0, sticky=tk.W, pady=(10, 0))
    # prof-batch2 第 6 项：平台提醒可关闭横幅；有提醒时才显示，关闭后 24 小时内不重复弹。
    app.dismiss_reminder_button = ttk.Button(context, text="关闭提醒", style="Secondary.TButton", command=app.dismiss_platform_reminder)
    app.dismiss_reminder_button.grid(row=7, column=1, sticky=tk.E, pady=(10, 0))
    app.dismiss_reminder_button.grid_remove()

    progress_summary = ttk.Frame(context, padding=(12, 12), style="ProgressSummary.TFrame")
    progress_summary.grid(row=8, column=0, columnspan=2, sticky=tk.EW, pady=(18, 0))
    progress_summary.columnconfigure(0, weight=1)
    ttk.Label(progress_summary, text="当前进度", style="ProgressSummaryTitle.TLabel").grid(row=0, column=0, sticky=tk.W)
    ttk.Label(progress_summary, textvariable=app.learning_progress_text, style="ProgressSummaryText.TLabel", wraplength=260).grid(row=1, column=0, sticky=tk.W, pady=(8, 0))
    ttk.Label(progress_summary, textvariable=app.video_download_status, style="ProgressSummaryText.TLabel", wraplength=260).grid(row=2, column=0, sticky=tk.W, pady=(4, 0))
    ttk.Label(progress_summary, textvariable=app.next_step_text, style="NextStep.TLabel", wraplength=260, justify=tk.LEFT).grid(row=3, column=0, sticky=tk.EW, pady=(10, 0))

    # ============ 三层结果区 ============
    result_section = ttk.Frame(result_page, style="App.TFrame")
    result_section.pack(fill=tk.BOTH, expand=True)
    result_section.columnconfigure(0, weight=1)
    ttk.Label(result_section, text="提交状态与结果", style="SectionTitle.TLabel").grid(row=0, column=0, sticky=tk.W)
    refresh_cloud_button = ttk.Button(
        result_section,
        text="刷新云端状态",
        style="Secondary.TButton",
    )
    refresh_cloud_button.grid(row=0, column=1, rowspan=2, sticky=tk.E)
    ttk.Label(result_section, text="AI 自查通过 ≠ 正式成绩；云端已收件 ≠ 老师已确认。", style="SectionSub.TLabel").grid(row=1, column=0, sticky=tk.W, pady=(4, 8))

    result_row = ttk.Frame(result_section, style="App.TFrame")
    result_row.grid(row=2, column=0, columnspan=2, sticky=tk.EW)
    for col in range(3):
        result_row.columnconfigure(col, weight=1)

    app.result_ai_status_var = tk.StringVar(value="尚未开始")
    app.result_ai_detail_var = tk.StringVar(value="完成“自查并提交”后，这里会显示 Codex 的评价。")
    app.result_ai_meta_var = tk.StringVar(value="")
    app.result_cloud_status_var = tk.StringVar(value="尚未上传")
    app.result_cloud_detail_var = tk.StringVar(value="自查通过并提交后，这里会显示云端收件回执。")
    app.result_cloud_meta_var = tk.StringVar(value="")
    app.result_teacher_status_var = tk.StringVar(value="待确认")
    app.result_teacher_detail_var = tk.StringVar(value="老师确认前，本结果不视为正式成绩。")
    app.result_teacher_meta_var = tk.StringVar(value="")
    app.latest_remote_status_rows = []
    app.latest_remote_assignment_name = ""

    def _result_card(row: ttk.Frame, col: int, title: str, dot_color: str,
                     status_var: tk.StringVar, detail_var: tk.StringVar, meta_var: tk.StringVar) -> None:
        card, inner = _rounded_card(row, inner_style="ResultCard.TFrame", radius=14)
        card.grid(row=0, column=col, sticky=tk.EW, padx=(0 if col == 0 else 8, 0 if col == 2 else 8))
        inner.columnconfigure(0, weight=1)
        ttk.Label(inner, text=title, style="ResultTitle.TLabel").grid(row=0, column=0, sticky=tk.W)
        ttk.Label(inner, text="●", style="ResultDot.TLabel", foreground=dot_color).grid(row=1, column=0, sticky=tk.W, pady=(8, 2))
        ttk.Label(inner, textvariable=status_var, style="ResultState.TLabel").grid(row=1, column=1, sticky=tk.W, pady=(8, 2))
        ttk.Label(inner, textvariable=detail_var, style="ResultText.TLabel", wraplength=250, justify=tk.LEFT).grid(row=2, column=0, columnspan=2, sticky=tk.W)
        ttk.Label(inner, textvariable=meta_var, style="ResultMeta.TLabel", wraplength=280, justify=tk.LEFT).grid(row=3, column=0, columnspan=2, sticky=tk.W, pady=(6, 0))

    _result_card(result_row, 0, "AI 自查", "#2563EB", app.result_ai_status_var, app.result_ai_detail_var, app.result_ai_meta_var)
    _result_card(result_row, 1, "云端收件", "#809BA6", app.result_cloud_status_var, app.result_cloud_detail_var, app.result_cloud_meta_var)
    _result_card(result_row, 2, "教师最终成绩", "#16A34A", app.result_teacher_status_var, app.result_teacher_detail_var, app.result_teacher_meta_var)

    # ---- 三层结果刷新（数据源：本地提交记录，无自动网络请求） ----
    def _refresh_three_layer_cards() -> None:
        latest: dict | None = None
        context: dict | None = None
        try:
            controller = app.result_controller
            context = controller.current_context(show_message=False)
            rows = controller.current_rows(context) if context else []
            latest = rows[0] if rows else None
        except Exception:
            latest = None
        if latest is None:
            app.result_ai_status_var.set("尚未开始")
            app.result_ai_detail_var.set("完成“自查并提交”后，这里会显示 Codex 的评价。")
            app.result_ai_meta_var.set("")
            app.result_cloud_status_var.set("尚未上传")
            app.result_cloud_detail_var.set("自查通过并提交后，这里会显示云端收件回执。")
            app.result_cloud_meta_var.set("")
            app.result_teacher_status_var.set("待确认")
            app.result_teacher_detail_var.set("老师确认前，本结果不视为正式成绩。")
            app.result_teacher_meta_var.set("")
            if app.latest_remote_status_rows:
                _apply_remote_status(app.latest_remote_status_rows, app.latest_remote_assignment_name)
            return
        try:
            self_check = json.loads(str(latest.get("self_check_json") or "{}"))
            if not isinstance(self_check, dict):
                self_check = {}
        except Exception:
            self_check = {}
        check_status = str(self_check.get("status") or "")
        if check_status == "error":
            app.result_ai_status_var.set("服务不可用")
            app.result_ai_detail_var.set("AI 自查服务暂时不可用，作业没有被判定为不合格，请稍后重试。")
        elif check_status == "needs_manual_review":
            app.result_ai_status_var.set("待人工复核")
            app.result_ai_detail_var.set("本次作业需要老师人工复核，不自动判定通过或不通过。")
        elif check_status == "warning":
            app.result_ai_status_var.set("基本符合")
            app.result_ai_detail_var.set(str(self_check.get("summary") or "作业基本符合要求，但有需要留意的问题。"))
        elif check_status == "passed":
            app.result_ai_status_var.set("已通过")
            app.result_ai_detail_var.set(str(self_check.get("summary") or "作业符合要求。"))
        else:
            app.result_ai_status_var.set("未通过")
            app.result_ai_detail_var.set(str(self_check.get("summary") or "本次作业需要修改。"))
        meta_bits = []
        if self_check.get("rule_version"):
            meta_bits.append("规则 " + str(self_check["rule_version"]))
        if self_check.get("input_snapshot_id"):
            meta_bits.append("快照 " + str(self_check["input_snapshot_id"])[:8])
        if self_check.get("attempt_id"):
            meta_bits.append("批次 " + str(self_check["attempt_id"])[:8])
        if self_check.get("submission_version"):
            meta_bits.append("v" + str(self_check["submission_version"]))
        binding = str(self_check.get("binding_status") or "")
        if binding == "stale":
            meta_bits.append("结果已过期")
        app.result_ai_meta_var.set("；".join(meta_bits))

        row_status = str(latest.get("status") or "")
        if row_status in {"submitted", "approved", "pending_teacher", "received"}:
            app.result_cloud_status_var.set("已收件")
            app.result_cloud_detail_var.set("云端已收到本次提交，等待处理。")
        elif row_status in {"cloud_submit_failed", "self_check_error"}:
            app.result_cloud_status_var.set("提交失败")
            app.result_cloud_detail_var.set("云端提交未成功，可点击“重试云端提交”。")
        elif row_status == "self_check_passed":
            app.result_cloud_status_var.set("等待提交")
            app.result_cloud_detail_var.set("自查已通过，尚未提交云端。")
        else:
            app.result_cloud_status_var.set("暂无回执")
            app.result_cloud_detail_var.set("云端已收件：暂无云端回执（可能尚未上传或查询暂不可用）。")
        cloud_meta = []
        if latest.get("updated_at"):
            cloud_meta.append(str(latest["updated_at"]))
        app.result_cloud_meta_var.set("；".join(cloud_meta))

        teacher_result = format_teacher_result(latest)
        app.result_teacher_status_var.set(teacher_result["status"])
        app.result_teacher_detail_var.set(teacher_result["detail"])
        app.result_teacher_meta_var.set(teacher_result["meta"])
        if app.latest_remote_status_rows:
            _apply_remote_status(app.latest_remote_status_rows, app.latest_remote_assignment_name)

    def _apply_remote_status(rows: list[dict], assignment_name: str) -> None:
        matched = []
        for row in rows:
            candidate = str(row.get("assignment_name") or row.get("assignment_id") or "").strip()
            if not assignment_name or not candidate or candidate == assignment_name:
                matched.append(row)
        if not matched:
            app.result_cloud_status_var.set("暂无回执")
            app.result_cloud_detail_var.set("云端未找到当前作业的提交记录。")
            app.result_cloud_meta_var.set("")
            app.result_teacher_status_var.set("待确认")
            app.result_teacher_detail_var.set("老师确认前，本结果不视为正式成绩。")
            return
        latest = sorted(
            matched,
            key=lambda row: str(row.get("updated_at") or row.get("checked_at") or row.get("created_at") or ""),
            reverse=True,
        )[0]
        status = str(latest.get("status") or latest.get("review_status") or "").strip().lower()
        teacher_status = str(latest.get("teacher_status") or "none").strip().lower()
        app.result_cloud_status_var.set("已收件")
        app.result_cloud_detail_var.set(app.remote_status_label(status) or "云端已收到本次提交。")
        app.result_cloud_meta_var.set(str(latest.get("updated_at") or latest.get("checked_at") or ""))
        teacher_row = dict(latest)
        teacher_row["teacher_status"] = teacher_status
        teacher_result = format_teacher_result(teacher_row)
        app.result_teacher_status_var.set(teacher_result["status"])
        app.result_teacher_detail_var.set(teacher_result["detail"])
        app.result_teacher_meta_var.set(teacher_result["meta"])

    def _refresh_remote_status(*, silent: bool = False) -> None:
        context = app.result_controller.current_context(show_message=False)
        if context is None:
            if not silent:
                app._show_warning("未选择学习任务", "请先导入学习任务，再刷新云端状态。")
            return
        student_id = str(context.get("student_id") or "").strip()
        if not student_id:
            if not silent:
                app._show_warning("学生信息不完整", "请先填写学生姓名，再刷新云端状态。")
            return
        assignment_name = str(context.get("assignment_name") or "").strip()
        app.result_cloud_status_var.set("查询中")
        app.result_cloud_detail_var.set("正在读取腾讯云收件与教师确认状态……")
        refresh_cloud_button.configure(state=tk.DISABLED)

        def worker() -> None:
            rows = app.fetch_remote_status(student_id)

            def finish() -> None:
                refresh_cloud_button.configure(state=tk.NORMAL)
                app.latest_remote_status_rows = rows
                app.latest_remote_assignment_name = assignment_name
                _apply_remote_status(rows, assignment_name)

            app.task_runner.call_soon(finish)

        app.task_runner.run_thread(worker)

    refresh_cloud_button.configure(command=lambda: _refresh_remote_status(silent=False))
    app.refresh_cloud_status_button = refresh_cloud_button

    # 教师在云端评分后，学生不应必须重启或手动反复点刷新。
    # 仅在已选作业且学生信息完整时静默轮询，避免空页弹窗。
    def _schedule_teacher_score_refresh() -> None:
        try:
            _refresh_remote_status(silent=True)
        finally:
            app.after(60_000, _schedule_teacher_score_refresh)

    app.after(5_000, _schedule_teacher_score_refresh)

    app._refresh_three_layer_cards = _refresh_three_layer_cards

    # ---- 响应式布局：全屏时扩大正文，窄窗口时给主流程更多空间 ----
    responsive_labels: list[tuple[ttk.Label, int]] = []
    for widget in student_tab.winfo_children():
        stack = [widget]
        while stack:
            current = stack.pop()
            stack.extend(current.winfo_children())
            if isinstance(current, ttk.Label):
                try:
                    original = int(current.cget("wraplength") or 0)
                except (TypeError, ValueError, tk.TclError):
                    original = 0
                if original > 0:
                    responsive_labels.append((current, original))

    def _apply_responsive_layout(viewport_width: int) -> None:
        width = max(900, int(viewport_width or 0))
        scale = max(0.88, min(1.55, width / 1220.0))
        student_tab.configure(padding=(48 if width >= 1500 else 30, 22, 48 if width >= 1500 else 30, 26))
        dashboard.columnconfigure(0, weight=8 if width >= 1500 else 7)
        dashboard.columnconfigure(1, weight=3)
        context_card.configure(width=max(300, min(410, int(width * 0.24))))
        for label, original in responsive_labels:
            try:
                label.configure(wraplength=max(160, int(original * scale)))
            except tk.TclError:
                continue

    app._apply_responsive_layout = _apply_responsive_layout
    _apply_responsive_layout(app.body_canvas.winfo_width())

    # ---- 状态变化自动刷新三层卡片（UI 层联动，不动逻辑） ----
    def _schedule_three_layer_refresh(*_args: object) -> None:
        try:
            app.after(250, _refresh_three_layer_cards)
        except Exception:
            pass

    try:
        app.status_text.trace_add("write", _schedule_three_layer_refresh)
    except Exception:
        pass
    _schedule_three_layer_refresh()

    app.log = None

    # ---- 功能增量挂载点（doubao feature hooks：timer / assignment，缺模块时静默） ----
    _invoke_student_tab_feature_hooks(app)


def _invoke_student_tab_feature_hooks(app: tk.Misc) -> None:
    """可选调用桌面功能增量模块的 install(app)。

    目前支持 desktop.timer_feature 与 desktop.assignment_feature；
    模块缺失或 install 抛错时静默跳过，保证基线行为不变。
    """
    for _module_name in ("desktop.timer_feature", "desktop.assignment_feature"):
        try:
            _mod = importlib.import_module(_module_name)
            _install = getattr(_mod, "install", None)
            if _install is not None:
                _install(app)
        except Exception:
            continue


def check_toggle(
    parent: ttk.Frame,
    text: str,
    variable: tk.BooleanVar,
    command=None,
) -> ttk.Checkbutton:
    check = ttk.Checkbutton(parent, text=text, variable=variable, command=command, style="TCheckbutton")
    return check


def entry_row(parent: ttk.Frame, label: str, row: int, placeholder: str = "") -> ttk.Entry:
    ttk.Label(parent, text=label, style="Field.TLabel").grid(row=row, column=0, sticky=tk.W, pady=7, padx=(0, 10))
    entry = ttk.Entry(parent)
    entry.grid(row=row, column=1, sticky=tk.EW, pady=7)
    parent.columnconfigure(1, weight=1)
    if placeholder:
        _attach_entry_placeholder(entry, placeholder)
    return entry


def _attach_entry_placeholder(entry: ttk.Entry, placeholder: str) -> None:
    placeholder_color = "#8d9aa8"
    normal_color = "#16211d"
    entry._placeholder_text = placeholder  # type: ignore[attr-defined]
    entry._placeholder_active = True  # type: ignore[attr-defined]
    entry.insert(0, placeholder)
    entry.configure(foreground=placeholder_color)

    def clear_placeholder(_event: tk.Event | None = None) -> None:
        if getattr(entry, "_placeholder_active", False):
            entry.delete(0, tk.END)
            entry.configure(foreground=normal_color)
            entry._placeholder_active = False  # type: ignore[attr-defined]

    def restore_placeholder(_event: tk.Event | None = None) -> None:
        if not entry.get().strip():
            entry.delete(0, tk.END)
            entry.insert(0, placeholder)
            entry.configure(foreground=placeholder_color)
            entry._placeholder_active = True  # type: ignore[attr-defined]

    entry.bind("<FocusIn>", clear_placeholder, add="+")
    entry.bind("<Button-1>", clear_placeholder, add="+")
    entry.bind("<FocusOut>", restore_placeholder, add="+")
