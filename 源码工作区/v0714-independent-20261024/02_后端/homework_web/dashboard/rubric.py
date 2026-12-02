# -*- coding: utf-8 -*-
"""评分量表（rubric）的规范形与兼容解析。

背景：`Assignment.rubric` 一直是教师手填的自由 JSON（wizard 里就是个 textarea），
没有任何 schema，也从来没有参与打分——`TeacherFeedbackForm` 只有一个 0–100 的
`teacher_score`。结果是：量表存在库里、只在 md_library 校验「分项之和 = 题分」时
被读过一次，教师真正打分时看不到任何一个维度。

这里做三件事，都不碰旧数据：
1. `normalize_rubric()` 把各种可能的历史写法收敛成同一个规范形；
2. `total_max()` 给出量表满分（用于前端提示与后端越界校验）；
3. `summarize()` 把分项得分压成一句可读文本，给列表页/反馈文案用。

规范形（也是 wizard 里推荐教师填的形状）::

    {"version": "v1",
     "items": [{"name": "准确性", "max_score": 40, "desc": "结论与参考要点一致"}]}

兼容的写法（顺序即优先级）：
- `{"items": [...]}` / `{"dimensions": [...]}`：元素取 name/title/point/label + max_score/score/points/weight
- `[...]`：直接是条目数组
- `{"准确性": 40, "完整性": 20}`：老式的「名称 → 分值」映射
- 条目只有名称没有分值：max_score 记 0，由前端提示补全，不参与越界校验
"""

from __future__ import annotations

from typing import Any, Iterable

# 一个条目在历史上可能出现过的键名，按可信度排序取第一个命中的。
_NAME_KEYS = ("name", "title", "point", "label", "item")
_SCORE_KEYS = ("max_score", "score", "points", "weight", "max")

MAX_ITEMS = 20


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _clean_item(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, str):
        name = raw.strip()
        return {"name": name, "max_score": 0.0, "desc": ""} if name else None
    if not isinstance(raw, dict):
        return None
    name = ""
    for key in _NAME_KEYS:
        candidate = str(raw.get(key) or "").strip()
        if candidate:
            name = candidate
            break
    if not name:
        return None
    max_score = None
    for key in _SCORE_KEYS:
        if key in raw:
            max_score = _as_float(raw.get(key))
            if max_score is not None:
                break
    if max_score is None or max_score < 0:
        max_score = 0.0
    desc = str(raw.get("desc") or raw.get("description") or raw.get("note") or "").strip()
    return {"name": name[:80], "max_score": round(max_score, 2), "desc": desc[:200]}


def normalize_rubric(raw: Any) -> list[dict[str, Any]]:
    """把任意历史写法的量表收敛成 `[{"name", "max_score", "desc"}]`。

    无法识别时返回空列表——调用方据此回退到「只打总分」的老行为，
    绝不因为量表格式不认识就让教师打不了分。
    """
    if not raw:
        return []

    candidates: Iterable[Any]
    if isinstance(raw, dict):
        for key in ("items", "dimensions", "criteria", "rows"):
            value = raw.get(key)
            if isinstance(value, list):
                candidates = value
                break
        else:
            # 老式映射：{"准确性": 40, "完整性": 20}，或 {"准确性": {"score": 40}}。
            # 值既不是数字也不是对象的键直接丢掉——{"note": "随便写的说明"}
            # 这种顺手塞进来的字段不该被当成一个 0 分维度。
            candidates = [
                {"name": key, **(_score_dict(value) or {})}
                for key, value in raw.items()
                if _score_dict(value)
            ]
    elif isinstance(raw, list):
        candidates = raw
    else:
        return []

    items: list[dict[str, Any]] = []
    for candidate in candidates:
        item = _clean_item(candidate)
        if item is None:
            continue
        if any(existing["name"] == item["name"] for existing in items):
            continue
        items.append(item)
        if len(items) >= MAX_ITEMS:
            break
    return items


def _score_dict(value: Any) -> dict[str, Any]:
    """把 `{"准确性": 40}` 里那个 40 或 `{"score": 40}` 统一成条目字段。"""
    if isinstance(value, dict):
        return dict(value)
    score = _as_float(value)
    return {"max_score": score} if score is not None else {}


def total_max(items: list[dict[str, Any]]) -> float:
    return round(sum(float(item.get("max_score") or 0) for item in items), 2)


def has_weights(items: list[dict[str, Any]]) -> bool:
    """至少有一项写了分值，才谈得上「按分项合计」。"""
    return any(float(item.get("max_score") or 0) > 0 for item in items)


def summarize(scores: Any) -> str:
    """把已保存的分项得分压成 `准确性 32/40 · 完整性 18/20`，给历史列表用。"""
    if not isinstance(scores, list):
        return ""
    parts = []
    for row in scores:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        score = _as_float(row.get("score")) or 0.0
        max_score = _as_float(row.get("max_score")) or 0.0
        parts.append(f"{name} {score:g}/{max_score:g}" if max_score else f"{name} {score:g}")
    return " · ".join(parts)


def items_for_assignment_key(assignment_key: Any) -> list[dict[str, Any]]:
    """按提交记录上的 `assignment_key` 找回这份作业的量表。

    找不到作业、量表为空、或量表一个分值都没写，都返回空列表——
    调用方据此退回「只打总分」，保证任何历史数据都不会把打分卡死。
    """
    key = str(assignment_key or "").strip()
    if not key:
        return []
    # 延迟导入：rubric 是纯函数模块，不该在 app 加载期就把 models 拉进来。
    from .models import Assignment

    # 评审库里的 `assignment_key` 就是作业的公开编号 `Assignment.assignment_id`
    # （见 views/common.py 的 `_ensure_assignment_snapshot`）。历史提交可能还带
    # 更早的键，匹配不上时按「没量表」处理。
    assignment = Assignment.objects.filter(assignment_id=key).first()
    if assignment is None:
        return []
    items = normalize_rubric(assignment.rubric)
    return items if has_weights(items) else []
