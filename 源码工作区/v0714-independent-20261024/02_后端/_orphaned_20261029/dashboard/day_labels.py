# -*- coding: utf-8 -*-
"""学习日排序口径（全平台只算一次）。

首页执行单、数据看板、报表如果各写一套排序，就会出现"第 10 天"
被排到"第 2 天"前面、老师以为漏了一天的情况。这里给出唯一实现。
"""

from __future__ import annotations


def sort_key(day_key, day_label=""):
    """学习日排序键：day01 < day02 < … < undated/未标注。"""
    text = str(day_key or "").strip().lower()
    digits = "".join(ch for ch in text if ch.isdigit())
    if text.startswith("day") and digits:
        return (0, int(digits), "")
    if text in {"", "undated", "__all__"}:
        return (2, 0, str(day_label or text))
    return (1, 0, text or str(day_label))


def label_key(label, day_key=""):
    """按展示标签排序的便捷入口（记录里往往只有 label）。

    「第 1 天」「第 10 天」这类中文标签没有 day 前缀，只能取其中的数字
    比较，否则第 10 天会被排到第 2 天前面。
    """
    text = str(day_key or "").strip()
    if text:
        return sort_key(text, label)
    cleaned = str(label or "").strip()
    digits = "".join(ch for ch in cleaned if ch.isdigit())
    if digits:
        return (0, int(digits), cleaned)
    return (1, 0, cleaned)
