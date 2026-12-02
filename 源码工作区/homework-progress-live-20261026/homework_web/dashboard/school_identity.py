# -*- coding: utf-8 -*-
"""学校写法归一与学生身份补位（只读判断，不改写任何记录）。

为什么需要这一层
----------------
提交、评审、学习档案三类数据都以 ``(school_name, student_name)`` 这组
**人类可读字符串**作为身份键。这组键一旦在两处写得不一样，记录就查不到：

- 账号库写「广州工商学院」，学生端上报「广州工商学院三水校区」；
- 教师把作业发布在 A 校，学生用 B 写法的账号提交。

结果是学生在教师端显示「未提交」，而服务器里其实有记录。这不是显示问题，
是身份键缺少归一化。

设计边界（重要）
----------------
1. **只做补位，不做合并。** 精确匹配永远优先；只有精确匹配为「没有」时，
   才用变体补位，并在结果里注明记录登记在哪个学校写法下。
2. **不改变分母。** 名单人数仍由 ``audience`` 唯一口径决定，本模块只影响
   「这一格显示已提交还是未提交」。
3. **弱匹配需人工核对。** 归一化后完全相同的算强匹配；仅前缀关系算弱匹配，
   调用方必须把 ``strength`` 透出给教师，不能悄悄当成已确认。
4. **拒绝独立法人。** 「广州工商学院」与「广州工商学院天河学院」差异部分含
   「学院」，判为不同学校，避免把独立学院并进母体。
"""

from __future__ import annotations

import re
import unicodedata

# 明显指向独立法人/独立办学层次的词。差异部分命中这些词时，不接受前缀匹配。
_INDEPENDENT_MARKERS = (
    "学院", "大学", "学校", "中学", "小学", "职院", "职业", "技校", "附中", "附小",
)

# 只用于比较、绝不用于落库的字符清理。
_BRACKETED = re.compile(r"[（(【\[][^）)】\]]*[）)】\]]")
_SEPARATORS = re.compile(r"[\s·・\-_—–/\\]+")
_CAMPUS_SUFFIXES = ("分校区", "校区", "分校")


def normalize_school(name: object) -> str:
    """把学校名压成比较键。

    只做无争议的清理：全角转半角、去括注、去空白与分隔符、去「校区/分校」
    后缀、大小写折叠。不做模糊替换，避免把不同学校并在一起。
    """
    text = unicodedata.normalize("NFKC", str(name or ""))
    text = _BRACKETED.sub("", text)
    text = _SEPARATORS.sub("", text)
    changed = True
    while changed:
        changed = False
        for suffix in _CAMPUS_SUFFIXES:
            if text.endswith(suffix) and len(text) > len(suffix) + 1:
                text = text[: -len(suffix)]
                changed = True
    return text.casefold()


def match_strength(left: object, right: object) -> str | None:
    """判断两个学校写法是否指向同一所学校。

    返回 ``"exact"`` / ``"normalized"`` / ``"prefix"`` / ``None``。
    ``"prefix"`` 表示只满足前缀关系，调用方应要求人工核对。
    """
    raw_left = str(left or "").strip()
    raw_right = str(right or "").strip()
    if not raw_left or not raw_right:
        return None
    if raw_left == raw_right:
        return "exact"
    left_key = normalize_school(raw_left)
    right_key = normalize_school(raw_right)
    if not left_key or not right_key:
        return None
    if left_key == right_key:
        return "normalized"
    short, long = sorted((left_key, right_key), key=len)
    # 过短的比较键做前缀匹配会大量误配（如「学院」「一中」）。
    if len(short) < 4 or not long.startswith(short):
        return None
    remainder = long[len(short):]
    if not remainder:
        return "normalized"
    if any(marker in remainder for marker in _INDEPENDENT_MARKERS):
        # 「广州工商学院」+「天河学院」= 独立学院，不是同一所学校。
        return None
    return "prefix"


def schools_for(school: object, pool) -> list[tuple[str, str]]:
    """在给定学校池内，找出与 ``school`` 指向同一所学校的其它写法。

    返回 ``[(实际写法, strength)]``，不含自身，按强度排序（强在前）。
    ``pool`` 必须是调用方已经算过权限范围的学校集合，本函数不做权限判断。
    """
    target = str(school or "").strip()
    if not target:
        return []
    found: list[tuple[str, str]] = []
    for candidate in pool:
        text = str(candidate or "").strip()
        if not text or text == target:
            continue
        strength = match_strength(target, text)
        if strength:
            found.append((text, strength))
    order = {"exact": 0, "normalized": 1, "prefix": 2}
    found.sort(key=lambda item: (order.get(item[1], 9), item[0]))
    return found


def identity_aliases(identity, pool) -> list[tuple[tuple[str, str], str]]:
    """给一个 ``(学校, 姓名)`` 身份补齐同校其它写法。

    姓名不参与模糊匹配：同名不同人必须仍然靠学校区分，本模块只放宽学校一侧。
    """
    school, name = identity
    name = str(name or "").strip()
    if not name:
        return []
    return [((variant, name), strength) for variant, strength in schools_for(school, pool)]


def _strip_markdown_suffix(value: str) -> str:
    lowered = value.lower()
    for suffix in (".markdown", ".md"):
        if lowered.endswith(suffix) and len(value) > len(suffix):
            return value[: -len(suffix)]
    return value


def assignment_key_aliases(assignments, known_keys=()) -> dict[int, tuple[str, ...]]:
    """算出每份作业可接受的作业标识，按优先级排列。

    学生端提交时 ``assignment_key = assignment_id or assignment_name``。只要有一端
    没带公开编号，同一个作业就会分裂成两个 key：一份记录挂在 ``A-xxxx`` 下，
    另一份挂在 md 文件名下，教师按其中任意一个查都只能看到一半。

    这里把「公开编号 + 下发给客户端的 Markdown 文件名 + 作业名称」合并成别名组，
    并做唯一性保护：

    - 精确 key（``assignment_id``）永不被别名抢占；
    - 某个别名同时属于两份作业时，该别名对双方都作废，宁可查不到也不能串数据；
    - 只保留在 ``known_keys`` 里真实出现过的别名，不无谓扩大查询范围。
    """
    known = {str(key).strip() for key in known_keys if str(key).strip()}
    per_assignment: dict[int, list[str]] = {}
    owners: dict[str, set[int]] = {}

    for assignment in assignments:
        pk = int(assignment.pk)
        primary = str(assignment.assignment_id or "").strip()
        candidates = [primary]
        filename = str(getattr(assignment, "source_filename", "") or "").strip()
        if filename:
            basename = filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
            candidates.extend([basename, _strip_markdown_suffix(basename)])
        title = str(getattr(assignment, "title", "") or "").strip()
        if title:
            candidates.append(title)
        ordered: list[str] = []
        for value in candidates:
            if value and value not in ordered:
                ordered.append(value)
        per_assignment[pk] = ordered
        for value in ordered:
            owners.setdefault(value, set()).add(pk)

    result: dict[int, tuple[str, ...]] = {}
    for pk, ordered in per_assignment.items():
        primary = ordered[0] if ordered else ""
        accepted: list[str] = []
        for value in ordered:
            if value == primary:
                accepted.append(value)
                continue
            if len(owners.get(value, ())) != 1:
                # 同名作业或别名撞车：放弃该别名，避免把别的作业记录算进来。
                continue
            if known and value not in known:
                continue
            accepted.append(value)
        result[pk] = tuple(accepted)
    return result
