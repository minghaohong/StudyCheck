"""面向学生的校验文案：说清「哪里不合规 + 上限是多少 + 你的内容没有被改」。

为什么要单独一层
----------------
A 的 ``plan_sync`` 里有一句值得抄的口径：超限时明确告诉用户"原内容未截断"。
我们各模块现在口径不一——有的只说"太长"，有的在保存前悄悄截断，学生以为写进去了，
回头发现少一截，再重填一遍。

约定
----
1. 每条文案必须含三件事：字段的**学生叫法**、具体上限/期望、**没有修改他的内容**；
2. 不出现内部字段名（``title`` / ``minutes`` / ``payload``），一律用界面上的叫法（标题 / 预计时长）；
3. 单位跟着字段走（字 / 分钟 / 个 / MB），不写死"字"；
4. 文案给人看，不带堆栈、不带错误码、不带英文短语。

谁调我 / 我不做什么
-------------------
- 调用方（表单提交、计划保存、资源投稿）用 :func:`check_text` / :func:`check_int` 直接拿
  "错误文案或 None"，不必自己拼句子；
- 本模块只产出**文案**：不写盘、不抛业务异常（只有调用方把 ``limit()`` 的两个上限都留空
  这种写错参数的情况才会抛 ``ValueError``）。

用法
----
    message = check_text("标题", title, max_chars=160)
    if message:
        show_error(message)          # "标题最多 160 字。已输入的内容没有被截断，请修改后重试。"

    raise PlanError("too_long", limit("备注", max_value=200, unit="字"))
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "FILE_NOT_CHANGED",
    "NOT_CHANGED",
    "NOT_TRUNCATED",
    "bad_format",
    "check_file_size",
    "check_int",
    "check_text",
    "limit",
    "missing",
]

# 「没有改动用户输入」的统一说法：三条模板都带，避免某个分支漏掉。
NOT_TRUNCATED = "已输入的内容没有被截断，请修改后重试。"
NOT_CHANGED = "已输入的内容没有被修改，请修改后重试。"
FILE_NOT_CHANGED = "原文件没有被改动，请换一个文件或压缩后重试。"


def _append_hint(text: str, hint: str) -> str:
    hint = str(hint or "").strip()
    return f"{text}{hint}" if hint else text


def limit(
    field: str,
    *,
    max_value: int | None = None,
    min_value: int | None = None,
    unit: str = "",
    hint: str = "",
    promise: str | None = None,
) -> str:
    """超上限/不足下限的文案。``max_value`` 优先；两者都没给属于调用方错误。

    ``promise`` 用来替换结尾那句"没有改动你的内容"——文件类校验要换成
    :data:`FILE_NOT_CHANGED`，否则会出现"输入的内容没有被截断"这种跟文件不搭的话。
    """
    if max_value is not None:
        return _append_hint(f"{field}最多 {max_value}{unit}。{promise or NOT_TRUNCATED}", hint)
    if min_value is not None:
        return _append_hint(f"{field}至少 {min_value}{unit}。{promise or NOT_CHANGED}", hint)
    raise ValueError("limit() 需要给出 max_value 或 min_value")


def missing(field: str, *, hint: str = "", promise: str | None = None) -> str:
    """必填项缺失的文案。"""
    return _append_hint(f"请填写{field}。{promise or NOT_CHANGED}", hint)


def bad_format(field: str, *, expect: str, hint: str = "", promise: str | None = None) -> str:
    """格式不对的文案；``expect`` 用学生看得懂的说法（如"日期，例如 2026-11-20"）。"""
    return _append_hint(f"{field}格式不对：{expect}。{promise or NOT_CHANGED}", hint)


def check_file_size(
    field: str,
    size_bytes: int,
    *,
    max_bytes: int,
    hint: str = "",
) -> str | None:
    """文件大小校验：合规返回 ``None``，超限返回可直接展示的文案（单位按 MB 取整）。"""
    try:
        size = int(size_bytes)
    except (TypeError, ValueError):
        return bad_format(field, expect="需要文件大小（字节数）", promise=FILE_NOT_CHANGED)
    if max_bytes <= 0 or size <= max_bytes:
        return None
    megabytes = max(1, int(max_bytes) // (1024 * 1024))
    return limit(field, max_value=megabytes, unit="MB", hint=hint, promise=FILE_NOT_CHANGED)


def check_text(
    field: str,
    value: Any,
    *,
    max_chars: int | None = None,
    min_chars: int | None = None,
    required: bool = False,
    unit: str = "字",
    hint: str = "",
) -> str | None:
    """文本长度校验：合规返回 ``None``，不合规返回可直接展示的文案。

    按 ``len(str(value).strip())`` 计长度（与界面看到的字符数一致，不做字节截断）。
    """
    text = "" if value is None else str(value).strip()
    if not text:
        return missing(field, hint=hint) if required else None
    length = len(text)
    if max_chars is not None and length > max_chars:
        return limit(field, max_value=max_chars, unit=unit, hint=hint)
    if min_chars is not None and length < min_chars:
        return limit(field, min_value=min_chars, unit=unit, hint=hint)
    return None


def check_int(
    field: str,
    value: Any,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
    unit: str = "",
    required: bool = False,
    expect: str = "需要填写整数",
    hint: str = "",
) -> str | None:
    """整数范围校验：合规返回 ``None``，不合规返回可直接展示的文案。"""
    if value in (None, ""):
        return missing(field, hint=hint) if required else None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return bad_format(field, expect=expect, hint=hint)
    if maximum is not None and number > maximum:
        return limit(field, max_value=maximum, unit=unit, hint=hint)
    if minimum is not None and number < minimum:
        return limit(field, min_value=minimum, unit=unit, hint=hint)
    return None
