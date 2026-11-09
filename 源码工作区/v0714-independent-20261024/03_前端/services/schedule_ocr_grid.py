"""课表网格重建：把 OCR 出来的文字块按坐标还原成「星期 × 时间段」条目。

适用：彩色格子课表截图（行=时间段、列=星期）——大学课表最常见样式。
输入：winocr 的 words（带 bounding box）。
输出：与 schedule_model.parse_simple_lines 相同结构的条目列表。
"""
from __future__ import annotations

import re
from typing import Any

WEEKDAY_BY_NAME = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "日": 7, "天": 7}
TIME_RE = re.compile(r"(\d{1,2})\s*[:：]\s*(\d{2})")
COURSE_ROOM_RE = re.compile(r"[A-Za-z]?\d{2,4}[A-Za-z]?$")


def _words_from_result(result) -> list[dict[str, Any]]:
    """winocr 结果 → [{text, x, y, w, h}]，坐标取词的左上角。"""
    words = []
    for line in getattr(result, "lines", None) or []:
        for w in getattr(line, "words", None) or []:
            text = str(getattr(w, "text", "") or "").strip()
            bb = getattr(w, "bounding_rect", None)
            if not text or bb is None:
                continue
            words.append({
                "text": text,
                "x": float(getattr(bb, "x", 0)),
                "y": float(getattr(bb, "y", 0)),
                "w": float(getattr(bb, "width", 0)),
                "h": float(getattr(bb, "height", 0)),
            })
    return words


def _find_weekday_columns(words: list[dict]) -> dict[int, float]:
    """找表头「周X」，返回 {星期序号: 列中心 x}。"""
    cols: dict[int, float] = {}
    for i, w in enumerate(words):
        t = w["text"]
        m = re.fullmatch(r"周([一二三四五六日天])", t)
        if m:
            num = WEEKDAY_BY_NAME[m.group(1)]
            cols[num] = w["x"] + w["w"] / 2
        # 有些表头被拆成「周」「一」两个词
        elif t == "周" and i + 1 < len(words):
            nxt = words[i + 1]
            m2 = re.fullmatch(r"([一二三四五六日天])", nxt["text"])
            if m2 and abs(nxt["y"] - w["y"]) < max(w["h"], 12):
                num = WEEKDAY_BY_NAME[m2.group(1)]
                cols[num] = (w["x"] + nxt["x"] + nxt["w"]) / 2
    return cols


def _find_time_rows(words: list[dict]) -> list[tuple[float, float, str, str]]:
    """找左侧时间标签，返回 [(y_top, y_bottom, "HH:MM", "HH:MM"), ...] 按 y 排序。

    形如「08:00-09:40」「8:00」单个时间点；两个时间点夹的区间用行高推断。
    """
    rows = []
    for i, w in enumerate(words):
        t = w["text"]
        times = TIME_RE.findall(t)
        if len(times) >= 2:
            s = f"{int(times[0][0]):02d}:{times[0][1]}"
            e = f"{int(times[1][0]):02d}:{times[1][1]}"
            rows.append((w["y"], w["y"] + w["h"], s, e))
        elif len(times) == 1 and re.match(r"^[\d\s:：\-–~]+$", t):
            s = f"{int(times[0][0]):02d}:{times[0][1]}"
            rows.append((w["y"], w["y"] + w["h"], s, ""))
    rows.sort(key=lambda r: r[0])
    # 单时间点的行：结束时间用下一行的开始，最后一行 +50 分钟
    filled = []
    for idx, (y0, y1, s, e) in enumerate(rows):
        if not e:
            if idx + 1 < len(rows):
                e = rows[idx + 1][2]
            else:
                hh, mm = int(s[:2]), int(s[3:])
                total = hh * 60 + mm + 50
                e = f"{total // 60:02d}:{total % 60:02d}"
        filled.append((y0, y1, s, e))
    return filled


def _cluster_text_into_cells(words, day_cols, time_rows) -> dict[tuple[int, int], list[str]]:
    """把非表头、非时间词按 (时间行, 星期列) 归入格子。"""
    day_xs = sorted(day_cols.items())  # [(num, x)]
    cells: dict[tuple[int, int], list[str]] = {}
    header_y_max = max((w["y"] + w["h"] for w in words if re.match(r"^周[一二三四五六日天]?$", w["text"])), default=0)

    for w in words:
        t = w["text"]
        if re.match(r"^周[一二三四五六日天]?$", t):
            continue
        if TIME_RE.search(t) and re.match(r"^[\d\s:：\-–~]+$", t):
            continue
        cx = w["x"] + w["w"] / 2
        cy = w["y"] + w["h"] / 2
        if cy < header_y_max - 2:
            continue
        # 归列：找最近的星期列
        col_num = None
        best = float("inf")
        for num, dx in day_xs:
            d = abs(cx - dx)
            if d < best:
                best, col_num = d, num
        # 归行
        row_idx = None
        for ridx, (y0, y1, _s, _e) in enumerate(time_rows):
            if y0 - 2 <= cy <= y1 + 30 or (cy > y0 and row_idx is None):
                row_idx = ridx
        if row_idx is None and time_rows:
            # 在所有时间行下方取最后一行
            row_idx = len(time_rows) - 1 if cy > time_rows[-1][0] else None
        if col_num is None or row_idx is None:
            continue
        cells.setdefault((row_idx, col_num), []).append(t)
    return cells


def _cell_to_entry(texts: list[str], weekday: int, start: str, end: str) -> dict[str, Any] | None:
    joined = " ".join(texts).strip()
    if not joined:
        return None
    tokens = [t for t in re.split(r"[\s,，、|]+", joined) if t]
    location = ""
    if tokens and COURSE_ROOM_RE.fullmatch(tokens[-1]):
        location = tokens[-1]
        tokens = tokens[:-1]
    course = "".join(tokens) if all(len(t) <= 2 for t in tokens) else " ".join(tokens)
    course = course.strip()
    if not course:
        return None
    return {
        "course": course,
        "weekday": weekday,
        "start": start,
        "end": end,
        "location": location,
        "source": "image",
        "confidence": 0.7,
        "evidence": joined,
    }


def parse_grid(words: list[dict]) -> list[dict[str, Any]]:
    """words → 课表条目。识别不出网格结构时返回空列表（如实）。"""
    day_cols = _find_weekday_columns(words)
    time_rows = _find_time_rows(words)
    if len(day_cols) < 2 or len(time_rows) < 1:
        return []
    cells = _cluster_text_into_cells(words, day_cols, time_rows)
    entries = []
    for (row_idx, col_num), texts in sorted(cells.items()):
        _y0, _y1, start, end = time_rows[row_idx]
        entry = _cell_to_entry(texts, col_num, start, end)
        if entry:
            entries.append(entry)
    return entries


def parse_grid_result(result) -> list[dict[str, Any]]:
    """便捷入口：直接吃 winocr 的 OCR 结果。"""
    return parse_grid(_words_from_result(result))
