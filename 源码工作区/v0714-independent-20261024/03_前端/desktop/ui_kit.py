# -*- coding: utf-8 -*-
"""StudyCheck 桌面 UI 组件库（v0.1.9）

提供浅色玻璃磨砂主题所需的基础组件：
- RoundedCard: 圆角白色玻璃卡片（Canvas 绘制圆角垫底 + 内容窗格）
- create_round_rect: 圆角矩形绘制
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk


def create_round_rect(
    canvas: tk.Canvas,
    x1: float, y1: float, x2: float, y2: float,
    radius: float,
    **kwargs: object,
) -> int:
    """用平滑多边形绘制圆角矩形，返回 canvas item id。"""
    r = max(0, min(radius, (x2 - x1) / 2, (y2 - y1) / 2))
    points = [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, **kwargs)


class RoundedCard(tk.Canvas):
    """圆角白色玻璃卡片容器。

    用法：
        card = RoundedCard(parent, page_bg="#EAF2F4", radius=16)
        inner = ttk.Frame(card, style="Card.TFrame", padding=...)
        card.attach(inner)
        # 之后向 inner 内 grid/pack 内容
    """

    def __init__(
        self,
        master: tk.Misc,
        *,
        radius: int = 16,
        fill: str = "#FFFFFF",
        outline: str = "#DFE6EE",
        page_bg: str = "#F3F6FA",
        shadow: bool = True,
        **kwargs: object,
    ) -> None:
        super().__init__(master, bg=page_bg, highlightthickness=0, bd=0, **kwargs)
        self._radius = radius
        self._fill = fill
        self._outline = outline
        self._page_bg = page_bg
        self._shadow = shadow
        self._inner: ttk.Frame | None = None
        self.bind("<Configure>", self._redraw, add="+")

    def attach(self, inner: ttk.Frame) -> None:
        self._inner = inner
        self.create_window(2, 2, anchor=tk.NW, window=inner, tags="content")
        self.bind("<Configure>", self._sync_size, add="+")
        self._redraw()
        self._sync_size()

    def _redraw(self, _event: tk.Event | None = None) -> None:
        self.delete("bg")
        w = self.winfo_width()
        h = self.winfo_height()
        if w <= 6 or h <= 6:
            return
        if self._shadow:
            # 浅色工作台只保留很轻的层次，避免深色“脏边”。
            create_round_rect(
                self, 4, 8, w - 2, h + 2,
                self._radius,
                fill="#D8E1EB", tags="bg", stipple="gray50",
            )
            create_round_rect(
                self, 2, 4, w - 2, h,
                self._radius,
                fill="#E6ECF2", tags="bg", stipple="gray75",
            )
        create_round_rect(
            self, 1, 1, w - 3, h - 3,
            self._radius,
            fill=self._fill, outline=self._outline, width=1, tags="bg",
        )

    def _sync_size(self, _event: tk.Event | None = None) -> None:
        if self._inner is None:
            return
        w = self.winfo_width()
        if w <= 6:
            return
        try:
            self.itemconfigure("content", width=max(0, w - 4))
        except Exception:
            pass


class RoundBadge(tk.Canvas):
    """圆形数字徽章（步骤编号等）。"""

    def __init__(
        self,
        master: tk.Misc,
        text: str,
        *,
        size: int = 36,
        bg: str = "#F7FAFB",
        fg: str = "#FFFFFF",
        font: tuple = ("Microsoft YaHei UI", 13, "bold"),
    ) -> None:
        super().__init__(master, width=size, height=size, bg=bg,
                         highlightthickness=0, bd=0)
        self._size = size
        self._bg = bg
        self._fg = fg
        self._text = text
        self._font = font
        self.bind("<Configure>", self._redraw, add="+")
        self._redraw()

    def set_text(self, text: str) -> None:
        self._text = text
        self._redraw()

    def _redraw(self, _event: tk.Event | None = None) -> None:
        self.delete("all")
        s = self._size
        r = s / 2 - 1
        cx = s / 2
        cy = s / 2
        # 微阴影圆
        self.create_oval(1, 2, s - 1, s, fill="#B8CAF5", stipple="gray50")
        self.create_oval(1, 1, s - 1, s - 1, fill=self._bg, outline="")
        self.create_text(cx, cy - 1, text=self._text, fill=self._fg, font=self._font)
