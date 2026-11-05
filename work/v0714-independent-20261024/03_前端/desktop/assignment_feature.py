# -*- coding: utf-8 -*-
"""Desktop UI mount for teacher-delivered assignment rules.

Loaded by student_view._invoke_student_tab_feature_hooks via ``install(app)``.
Everything here is best-effort: if any dependency (tkinter, result context,
network) is missing the feature degrades silently and never breaks the student
tab. It shows the live rule version from the server and, when offline, the
cached version number.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk


def install(app) -> None:  # noqa: ANN001 - intentionally duck-typed for UI host
    try:
        from workflows import assignment_sync

        parent = getattr(app, "student_tab", None)
        if parent is None:
            return

        status_var = tk.StringVar(value="作业规则：尚未加载")
        button_text = tk.StringVar(value="同步并导入最新作业")
        app.assignment_rule_status_var = status_var

        frame = ttk.LabelFrame(parent, text="教师下发的作业规则", padding=(12, 8))
        # student_tab already uses grid rows 0..4; append below them.
        frame.grid(row=5, column=0, sticky=tk.EW, padx=(0, 0), pady=(12, 6))
        frame.columnconfigure(0, weight=1)

        ttk.Label(frame, textvariable=status_var, wraplength=720, justify=tk.LEFT).grid(
            row=0, column=0, sticky=tk.W
        )

        def _render(result: dict) -> None:
            try:
                source = result.get("source")
                from learning.assignment_delivery import assignment_display, sorted_assignments

                assignments = sorted_assignments(result.get("assignments") or [])
                version = result.get("task_version")
                rubric = result.get("rubric_version")
                fetched = result.get("fetched_at")
                if source == "live" and assignments:
                    summaries = []
                    for assignment in assignments[:3]:
                        display = assignment_display(assignment)
                        summaries.append(
                            f"{assignment.get('title') or '未命名作业'}"
                            f"〔{display['priority_label']}〕：{display['availability']}"
                        )
                    names = "；".join(summaries)
                    status_var.set(
                        f"已连接教师端：{names}（任务 v{version} / 量表 {rubric}）"
                    )
                elif source == "cache":
                    hint = f"（缓存于 {fetched}）" if fetched else ""
                    status_var.set(f"当前为离线缓存版本：任务 v{version} / 量表 {rubric}{hint}")
                else:
                    status_var.set(f"暂无作业规则：{result.get('error') or '未连接且无缓存'}")
            except Exception:
                status_var.set("作业规则：状态解析失败")

        def _resolve_student_id() -> str:
            # Assignment sync must also work before a local task has been
            # selected; result_controller has no context at that point.
            for attribute in ("student_id", "student_name"):
                value = getattr(app, attribute, None)
                try:
                    resolved = str(value.get() if hasattr(value, "get") else value or "").strip()
                except Exception:
                    resolved = ""
                if resolved:
                    return resolved
            try:
                controller = getattr(app, "result_controller", None)
                context = controller.current_context(show_message=False) if controller else None
                return str((context or {}).get("student_id") or "").strip()
            except Exception:
                return ""

        def _on_refresh() -> None:
            status_var.set("正在从教师端读取作业规则……")

            def worker() -> None:
                school_value = getattr(app, "school_name", None)
                try:
                    school_name = str(school_value.get() if hasattr(school_value, "get") else school_value or "").strip()
                except Exception:
                    school_name = ""
                result = assignment_sync.refresh_assignment_rules(student_id=_resolve_student_id(), school_name=school_name)
                documents = assignment_sync.sync_assignment_documents(result.get("assignments") or [])
                runner = getattr(app, "task_runner", None)
                def finish() -> None:
                    _render(result)
                    saved = documents.get("saved") or []
                    errors = documents.get("errors") or []
                    if saved:
                        path = saved[0]["path"]
                        selected = bool(app._select_learning_md(path, reset_day=True))
                        if selected:
                            status_var.set(
                                status_var.get() + f"\n已导入“{saved[0]['title']}”。下一步：点击“解析 md 文件”。"
                            )
                    if errors:
                        detail = "；".join(f"{item['title']}：{item['error']}" for item in errors[:3])
                        status_var.set(status_var.get() + f"\n未同步：{detail}")
                if runner is not None:
                    runner.call_soon(finish)
                else:
                    finish()

            runner = getattr(app, "task_runner", None)
            if runner is not None:
                runner.run_thread(worker)
            else:
                worker()

        ttk.Button(frame, textvariable=button_text, command=_on_refresh).grid(
            row=0, column=1, sticky=tk.E, padx=(10, 0)
        )

        # Show whatever we have cached right away (offline-first, no network on open).
        try:
            cached = assignment_sync.refresh_assignment_rules()
            if cached.get("source") == "cache":
                _render(cached)
        except Exception:
            pass
    except Exception:
        # The mount point explicitly wants silent degradation.
        return
