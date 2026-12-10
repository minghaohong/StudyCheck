# -*- coding: utf-8 -*-
"""作业名归并：把同一份作业的副本写法认成一份。

为什么需要
----------
教师端下发给学生的是 Markdown 文件名（`source_filename`，没有时用公开编号兜底）。
学生在 Windows 上另存/下载副本时，文件名会变成 `X_1_`、`X (1)`、`X - 副本`，
同步上来就成了**另一个作业名**。

线上实测（2026-10-27）：

- `StudyCheck_自检任务_导入自查提交_20261024-1d15d25b62`  16 人 / 6 校
- `StudyCheck_自检任务_导入自查提交_20261024_1_-1d15d25b62` 4 人 / 2 校

这两组是同一份作业，教师按其中一个名字查，只能看到一半人。

归并规则
--------
1. 保留文件末尾的内容 hash（`-1d15d25b62`）——它是区分不同内容的唯一凭据，
   去掉会把两份不同作业并在一起。
2. 只去掉**副本标记**：紧挨 hash 前的 `_1_`、结尾的 `(1)`/`（1）`、
   结尾的 `- 副本` / `- copy` / ` copy`。
3. 只做比较键，不写回数据库、不修改任何记录。

安全边界：归并键里保留 hash，所以「同名不同内容」不会被合并；
`X_1_` 与 `X` 只有在 hash 相同（即内容相同）时才归并。
"""

from __future__ import annotations

import re

# 末尾内容 hash：`-1d15d25b62` 这类 10–16 位十六进制
_HASH_TAIL = re.compile(r"^(?P<stem>.*?)(?P<hash>-[0-9a-f]{10,16})$", re.IGNORECASE)

# 副本标记，从主干末尾逐个剥离
_COPY_MARKERS = (
    re.compile(r"(\s*_\d{1,3}_)$"),
    re.compile(r"(\s*[\(（]\d+[\)）])$"),
    re.compile(r"(\s*-\s*副本)$"),
    re.compile(r"(\s*-\s*copy)$", re.IGNORECASE),
    re.compile(r"(\s+copy)$", re.IGNORECASE),
)

# 太短的名字不适合参与模糊归并，容易把「1」「测试」这类误并。
MIN_SAFE_LENGTH = 8


def normalize_assignment_name(name: object) -> str:
    """把作业名压成归并键。

    文件名末尾带内容 hash（`-1d15d25b62`）时，**直接把 hash 当归并键**：
    内容相同就是同一份作业，不管学生把它另存成 `X`、`X_1_` 还是
    `X_20261009225015`；内容不同则 hash 不同，绝不会被合并。

    没有 hash 的名字才退回去副本标记再比较。
    """
    text = str(name or "").strip()
    if not text:
        return ""
    matched = _HASH_TAIL.match(text)
    if matched:
        return "h:" + matched.group("hash")[1:].lower()
    stem = text
    changed = True
    while changed:
        changed = False
        for pattern in _COPY_MARKERS:
            trimmed = pattern.sub("", stem).strip()
            if trimmed and trimmed != stem:
                stem = trimmed
                changed = True
    return "n:" + stem.casefold()


def looks_safe(name: object) -> bool:
    """名字是否长到可以安全参与归并。"""
    return len(str(name or "").strip()) >= MIN_SAFE_LENGTH


def pick_display_title(counts) -> str:
    """同一份作业多个写法时选展示名：出现最多者优先，平局取最短。

    ``counts`` 是 {写法: 出现次数}。最常见的写法就是学生实际在用的那份，
    比「最短」更可信（最短可能是截断残名，如「…逐视频三-…」）。
    """
    items = [(str(t).strip(), int(n)) for t, n in dict(counts).items()
             if str(t or "").strip()]
    return sorted(items, key=lambda item: (-item[1], len(item[0]), item[0]))[0][0]


# 下发拦截用的强测试标记（SC-26，2026-12-11）：只拦基本不可能是正式课的
# 写法。刻意比看板默认分类更严——宽口径含「示例」「测试」子串，会把
# 「示例课」「软件测试技术」这类正式名误拦；这里只拦强标记 + 已观测到的
# 测试名 + 纯数字名。
_PUBLISH_BLOCK_MARKERS = (
    "联测", "自检", "e2e", "哈哈", "测试用",
    "v0.3.", "v0.4.", "v0.5.", "0.5.0", "抖音全流程", "空作业",
)
_PUBLISH_BLOCKED_EXACT = frozenset({"1", "111", "哈哈哈", "测试b", "测试", "任务"})


def looks_like_test_name(name: object) -> bool:
    """MD 库下发时是否应拦截的测试名。"""
    text = str(name or "").strip()
    if not text:
        return True
    if text in _PUBLISH_BLOCKED_EXACT:
        return True
    if re.fullmatch(r"\d+", text):
        return True
    lowered = text.casefold()
    return any(marker in lowered for marker in _PUBLISH_BLOCK_MARKERS)


def variants_for(name: object, pool) -> list[str]:
    """在给定作业名池里，找出与本名归并后相同的所有写法。

    返回值按长度升序，短的（更像原始名）排前面。``name`` 本身总会包含在内，
    即使池里没有它，保证调用方拿到至少一个可用名。
    """
    target = normalize_assignment_name(name)
    raw = str(name or "").strip()
    if not target:
        return []
    found = {str(item).strip() for item in pool
             if str(item).strip() and normalize_assignment_name(item) == target}
    if raw:
        found.add(raw)
    return sorted(found, key=lambda item: (len(item), item))


def group_names(names) -> dict[str, list[str]]:
    """按归并键给一批作业名分组，供总览使用。"""
    grouped: dict[str, list[str]] = {}
    for item in names:
        text = str(item or "").strip()
        if not text:
            continue
        grouped.setdefault(normalize_assignment_name(text), []).append(text)
    return grouped
