"""桌面端学习计时 UI 挂载（authoritative_timer）。

student_view 在构建学生页末尾会自动调用 desktop.timer_feature.install(app)。
本模块必须：
- 实现 def install(app)；
- 挂载失败（无 Tk、缺依赖、后端未配置）时静默降级，绝不影响基线页面；
- 显示倒计时 / 有效时长 / 达标状态 / 暂停与离线提示；
- eligible 一律以服务端返回为准。
"""

from __future__ import annotations

from typing import Any


def install(app: Any) -> None:
    try:
        _install(app)
    except Exception:
        # 静默降级：基线行为不变。
        return


def _install(app: Any) -> None:
    import tkinter as tk
    from tkinter import ttk

    if app is None:
        return

    parent = getattr(app, "student_tab", None)
    if parent is None:
        return
    frame = ttk.LabelFrame(parent, text="学习计时（服务端权威）", padding=(12, 8))
    frame.grid(row=6, column=0, sticky=tk.EW, pady=(6, 6))
    frame.columnconfigure(0, weight=1)

    var = tk.StringVar(value="学习计时：打开视频后连接服务器")
    app.authoritative_timer_status_var = var
    label = ttk.Label(frame, textvariable=var)
    label.grid(row=0, column=0, sticky=tk.W)

    status_var = tk.StringVar(value="达标：等待服务端确认")
    app.authoritative_timer_eligible_var = status_var
    status_label = ttk.Label(frame, textvariable=status_var)
    status_label.grid(row=0, column=1, sticky=tk.E, padx=(12, 0))


def render_timer_result(app: Any, result: dict[str, Any]) -> None:
    """Render the latest server response on the student page."""
    status_var = getattr(app, "authoritative_timer_status_var", None)
    eligible_var = getattr(app, "authoritative_timer_eligible_var", None)
    if status_var is None or eligible_var is None:
        return
    if result.get("offline"):
        status_var.set("学习计时：网络中断，离线时间不累计")
        eligible_var.set("达标：等待恢复连接")
        return
    effective = int(float(result.get("effective_seconds") or 0))
    required = int(float(result.get("required_seconds") or 0))
    status_var.set(f"服务端有效学习：{effective}/{required} 秒")
    eligible_var.set("达标：已满足学习时长" if result.get("eligible") else "达标：尚未满足")


def update_ui(text: str, *, eligible: bool = False, offline: bool = False) -> None:
    """供播放流程回调更新文案（纯文本，不触碰 Tk，便于测试）。"""
    if offline:
        return f"{text}（计时暂停：离线）"
    if eligible:
        return f"{text}（已达标）"
    return text
