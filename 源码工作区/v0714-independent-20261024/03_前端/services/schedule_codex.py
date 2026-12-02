"""课表图片/PDF 的本地解析适配层：Codex 输出 / 表格 / 兜底文本 → 结构化节次。

设计口径
--------
- 解析结果必须可核对：每条都带 ``evidence``（原文片段）与 ``confidence``（0–1），
  学生能在预览里逐条回看原文再确认。
- 读不出来就明确失败：``ok=False``，没读懂的行留在 ``unparsed``；
  **禁止**出现 ``ok=True`` 但 ``entries`` 为空的「假成功」。
- 结构一律经 ``services.schedule_model.normalize`` 收敛，本模块不另立字段，
  避免客户端与服务端对「合法课表」的理解漂移。
- ``probe()`` 只检查本地 Codex 可执行文件是否存在，**不启动模型**、不跑子进程。

支持三种模型输出形态（可混在对话里，前后有解释文字也能提取）：
1. ```` ```json ```` 围栏里的 JSON 对象或数组；
2. 裸 JSON 数组（或 ``{"entries": [...]}`` 这类包一层对象）；
3. Markdown 表格，表头顺序可变（``| 星期 | 时间 | 课程 | 地点 |``）。
"""

from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path
from typing import Any

from services import schedule_model


ENGINE_CODEX = "codex"
ENGINE_TEXT = "text"

DEFAULT_CONFIDENCE = {
    "json": 0.9,
    "table": 0.7,
    "text": 0.6,
}

CODEX_MISSING_REASON = "未检测到本地 Codex，可用手工录入"
CODEX_READY_REASON = "已检测到本地 Codex，可解析图片/PDF 课表"

_WEEKDAY_CHARS = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "日": 7, "天": 7}
_WEEKDAY_EN = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")

# 模型可能用中文字段名；只为「读得回来」做别名，输出永远用契约字段。
_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "course": ("course", "课程", "课程名", "课程名称", "科目", "subject", "title", "name"),
    "weekday": ("weekday", "week_day", "星期", "星期几", "周几", "day"),
    "start": ("start", "start_time", "begin", "开始", "开始时间"),
    "end": ("end", "end_time", "finish", "结束", "结束时间"),
    "time": ("time", "period", "时间", "上课时间", "时段"),
    "location": ("location", "room", "place", "classroom", "地点", "教室", "上课地点"),
    "weeks": ("weeks", "week_range", "周次", "周数", "周范围"),
    "parity": ("parity", "单双周"),
    "confidence": ("confidence", "confidence_score", "置信度"),
    "evidence": ("evidence", "raw", "text", "原文", "原句"),
}

_TABLE_HEADERS: dict[str, tuple[str, ...]] = {
    "course": ("课程", "课程名", "课程名称", "科目", "course", "subject"),
    "weekday": ("星期", "星期几", "周几", "weekday", "day"),
    "start": ("开始", "开始时间", "start", "start_time"),
    "end": ("结束", "结束时间", "end", "end_time"),
    "time": ("时间", "上课时间", "time", "period", "时段"),
    "location": ("地点", "教室", "上课地点", "location", "room", "place", "classroom"),
    "weeks": ("周次", "周数", "周范围", "weeks", "week_range", "week"),
    "parity": ("单双周", "parity"),
}

_CLOCK_RANGE_RE = re.compile(r"(\d{1,2}\s*[:：]\s*\d{2})\s*[-–—~～至到]\s*(\d{1,2}\s*[:：]\s*\d{2})")
_NUMBER_RE = re.compile(r"\d+")
_SEPARATOR_CELL_RE = re.compile(r"^:?-{2,}:?$")


# ---------------------------------------------------------------- 可用性探测

def _candidate_paths() -> list[Path]:
    """参照 ``services.codex_cli_runtime.codex_candidate_paths`` 的常见安装位置。"""
    candidates: list[Path] = []
    env_path = os.environ.get("CODEX_CLI_PATH", "").strip()
    if env_path:
        candidates.append(Path(env_path))
    try:
        from services import codex_cli_runtime

        candidates.extend(codex_cli_runtime.codex_candidate_paths())
    except Exception:  # 运行时目录结构变化时不能因为探测失败而拖垮解析
        pass
    home = Path.home()
    candidates.extend(
        [
            home / ".codex" / "bin" / "codex.exe",
            home / ".codex" / ".sandbox-bin" / "codex.exe",
        ]
    )
    return candidates


def find_codex_executable() -> str:
    """返回本地 Codex 可执行文件路径；没有就返回空串。只查存在性，不执行。"""
    for candidate in _candidate_paths():
        try:
            if candidate.exists():
                return str(candidate)
        except OSError:
            continue
    names = ("codex.cmd", "codex.exe", "codex") if os.name == "nt" else ("codex",)
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return ""


def probe() -> dict[str, Any]:
    """桌面端启动时调用：有没有本地 Codex，能不能走图片/PDF 解析。"""
    if not find_codex_executable():
        return {"available": False, "reason": CODEX_MISSING_REASON}
    return {"available": True, "reason": CODEX_READY_REASON}


# ---------------------------------------------------------------- JSON 提取

def _strip_fences(text: str) -> list[str]:
    blocks: list[str] = []
    current: list[str] = []
    inside = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            if inside:
                blocks.append("\n".join(current))
                current = []
                inside = False
            else:
                inside = True
                current = []
            continue
        if inside:
            current.append(line)
    if inside and current:
        blocks.append("\n".join(current))
    return blocks


def _balanced(text: str, opener: str, closer: str) -> str:
    start = text.find(opener)
    if start < 0:
        return ""
    depth = 0
    in_string = False
    escape = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == opener:
            depth += 1
        elif char == closer:
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return ""


def _json_variants(text: str) -> list[str]:
    """容忍尾逗号之类的常见模型手滑，但绝不猜测缺失字段。"""
    return [text, re.sub(r",\s*([}\]])", r"\1", text)]


def _loads(text: str) -> Any:
    for variant in _json_variants(text):
        try:
            return json.loads(variant)
        except ValueError:
            continue
    return None


def _records_from_json(value: Any, depth: int = 0) -> list[dict[str, Any]] | None:
    if depth > 3:
        return None
    if isinstance(value, list):
        records = [item for item in value if isinstance(item, dict)]
        return records or None
    if isinstance(value, dict):
        lowered = {str(key).strip().lower() for key in value}
        for key in ("entries", "courses", "items", "data", "schedule", "课表", "课程"):
            if key.lower() in lowered:
                original = next(item for item in value if str(item).strip().lower() == key.lower())
                nested = _records_from_json(value[original], depth + 1)
                if nested:
                    return nested
        if any(alias in lowered for alias in _FIELD_ALIASES["course"]):
            return [value]
    return None


def _json_records(text: str) -> tuple[list[dict[str, Any]] | None, Any]:
    """返回 (记录列表, 解析出的 JSON 文档)；第二个值用来区分「空数组」和「压根不是 JSON」。"""
    candidates: list[str] = []

    def add(value: str) -> None:
        value = value.strip()
        if value and value not in candidates:
            candidates.append(value)

    for block in _strip_fences(text):
        add(block)
        add(_balanced(block, "[", "]"))
        add(_balanced(block, "{", "}"))
    add(text)
    add(_balanced(text, "[", "]"))
    add(_balanced(text, "{", "}"))

    document: Any = None
    for candidate in candidates:
        parsed = _loads(candidate)
        if parsed is None:
            continue
        if document is None:
            document = parsed
        records = _records_from_json(parsed)
        if records:
            return records, parsed
    return None, document


# ---------------------------------------------------------------- Markdown 表格

def _cells(line: str) -> list[str]:
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|"):
        text = text[:-1]
    return [cell.strip() for cell in text.split("|")]


def _header_key(cell: str) -> str:
    normalized = re.sub(r"[\s*`]", "", str(cell or "")).lower()
    for key, aliases in _TABLE_HEADERS.items():
        if normalized in {alias.lower() for alias in aliases}:
            return key
    return ""


def _is_separator(cells: list[str]) -> bool:
    meaningful = [cell for cell in cells if cell]
    return bool(meaningful) and all(_SEPARATOR_CELL_RE.match(cell) for cell in meaningful)


def _table_records(text: str) -> list[tuple[dict[str, Any], str]]:
    lines = [line for line in str(text or "").splitlines() if line.strip()]
    for index, line in enumerate(lines):
        if "|" not in line:
            continue
        mapping: dict[str, int] = {}
        for position, cell in enumerate(_cells(line)):
            key = _header_key(cell)
            if key and key not in mapping:
                mapping[key] = position
        if "course" not in mapping or "weekday" not in mapping:
            continue
        records: list[tuple[dict[str, Any], str]] = []
        cursor = index + 1
        while cursor < len(lines) and "|" in lines[cursor]:
            row_cells = _cells(lines[cursor])
            if _is_separator(row_cells):
                cursor += 1
                continue
            record: dict[str, Any] = {}
            for key, position in mapping.items():
                if position < len(row_cells):
                    record[key] = row_cells[position]
            records.append((record, lines[cursor].strip()))
            cursor += 1
        if records:
            return records
    return []


# ---------------------------------------------------------------- 单条语料收敛

def _lookup(record: dict[str, Any], field: str) -> Any:
    lowered = {str(key).strip().lower(): value for key, value in record.items()}
    for alias in _FIELD_ALIASES[field]:
        if alias.lower() in lowered:
            return lowered[alias.lower()]
    return None


def _weekday(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 1 <= value <= 7 else None
    text = str(value or "").strip()
    if not text:
        return None
    if text.isdigit():
        number = int(text)
        return number if 1 <= number <= 7 else None
    lowered = text.lower()
    for position, name in enumerate(_WEEKDAY_EN, start=1):
        if name in lowered:
            return position
    for char, number in _WEEKDAY_CHARS.items():
        if char in text:
            return number
    return None


def _clock(value: Any) -> str:
    minutes = schedule_model.parse_clock(str(value or "").replace("：", ":").strip())
    return schedule_model.format_clock(minutes) if minutes is not None else ""


def _clock_range(text: Any) -> tuple[str, str]:
    match = _CLOCK_RANGE_RE.search(str(text or ""))
    if not match:
        return "", ""
    return _clock(match.group(1)), _clock(match.group(2))


def _parity(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text in schedule_model.PARITIES:
        return text
    if "单" in text:
        return "odd"
    if "双" in text:
        return "even"
    return ""


def _weeks(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        numbers = [_positive_int(value.get("from")), _positive_int(value.get("to"))]
        parity = _parity(value.get("parity"))
    else:
        text = str(value or "").strip()
        if not text:
            return None
        numbers = [_positive_int(item) for item in _NUMBER_RE.findall(text)][:2]
        parity = _parity(text)
    numbers = [number for number in numbers if number]
    if not numbers:
        return None
    start = numbers[0]
    end = numbers[1] if len(numbers) > 1 else start
    weeks = {"from": start, "to": max(start, end)}
    if parity:
        weeks["parity"] = parity
    return weeks


def _positive_int(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 1 else None


def _confidence(value: Any, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number:  # NaN
        return default
    return round(max(0.0, min(1.0, number)), 3)


def _coerce_entry(
    record: dict[str, Any],
    *,
    evidence: str,
    source: str,
    default_confidence: float,
) -> tuple[dict[str, Any] | None, str]:
    """把一条原始记录收敛成 ``schedule_model`` 认得的条目；读不出就返回原因。"""
    course = str(_lookup(record, "course") or "").strip()
    if not course:
        return None, "缺少课程名"
    weekday = _weekday(_lookup(record, "weekday"))
    if weekday is None:
        return None, "星期无法识别"

    start = _clock(_lookup(record, "start"))
    end = _clock(_lookup(record, "end"))
    if not (start and end):
        combined = _lookup(record, "time") or evidence
        start, end = _clock_range(combined)
    if not (start and end):
        return None, "缺少可识别的时间"
    if schedule_model.parse_clock(end) <= schedule_model.parse_clock(start):
        return None, "结束时间不晚于开始时间"

    entry: dict[str, Any] = {
        "course": course,
        "weekday": weekday,
        "start": start,
        "end": end,
        "location": str(_lookup(record, "location") or "").strip(),
        "source": source,
        "confidence": _confidence(_lookup(record, "confidence"), default_confidence),
        "evidence": evidence,
    }
    weeks = _weeks(_lookup(record, "weeks"))
    if weeks:
        parity = _parity(_lookup(record, "parity"))
        if parity:
            weeks["parity"] = parity
        entry["weeks"] = weeks
    return entry, ""


def _record_evidence(record: dict[str, Any]) -> str:
    text = str(_lookup(record, "evidence") or "").strip()
    if text:
        return text
    try:
        return json.dumps(record, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(record)


# ---------------------------------------------------------------- 对外接口

def parse_model_output(raw: str) -> dict[str, Any]:
    """解析模型/表格输出。读不出任何课程时 ``ok=False``，绝不返回空成功。"""
    text = str(raw or "").replace("\ufeff", "").strip()

    records: list[tuple[dict[str, Any], str]] = []
    source = ENGINE_CODEX
    default_confidence = DEFAULT_CONFIDENCE["json"]
    json_records, document = _json_records(text)
    if json_records:
        records = [(record, _record_evidence(record)) for record in json_records]
    else:
        table_records = _table_records(text)
        if table_records:
            records = table_records
            default_confidence = DEFAULT_CONFIDENCE["table"]

    entries: list[dict[str, Any]] = []
    unparsed: list[str] = []
    for record, evidence in records:
        entry, _reason = _coerce_entry(
            record,
            evidence=evidence,
            source=source,
            default_confidence=default_confidence,
        )
        if entry:
            entries.append(entry)
        else:
            unparsed.append(evidence or _reason)

    if not records:
        # 既不是 JSON 也不是表格：把原文行原样留出来，让学生看到哪一行没读懂。
        # 只有「模型明确返回了空数组」这种情况才算读完了但没有课，不制造假的未读行。
        if isinstance(document, list) and not document:
            unparsed = []
        else:
            unparsed = [line.strip() for line in text.splitlines() if line.strip()]

    normalized = schedule_model.normalize({"entries": entries})["entries"]
    ok = bool(normalized)
    confidence = (
        round(sum(entry["confidence"] for entry in normalized) / len(normalized), 3) if ok else 0.0
    )
    return {
        "ok": ok,
        "engine": ENGINE_CODEX,
        "entries": normalized,
        "unparsed": unparsed,
        "schema_version": schedule_model.SCHEMA_VERSION,
        "confidence": confidence,
    }


def parse_course_text(text: str) -> dict[str, Any]:
    """先按模型输出解析；不是 JSON/表格时退回 ``parse_simple_lines``，标 ``engine="text"``。"""
    result = parse_model_output(text)
    if result["ok"]:
        return result

    entries = schedule_model.parse_simple_lines(text)
    normalized = schedule_model.normalize({"entries": entries})["entries"]
    if normalized:
        parsed_lines = {entry["evidence"] for entry in normalized}
        unparsed = [
            line.strip()
            for line in str(text or "").splitlines()
            if line.strip() and line.strip() not in parsed_lines
        ]
        confidence = round(sum(entry["confidence"] for entry in normalized) / len(normalized), 3)
    else:
        unparsed = result["unparsed"] or [
            line.strip() for line in str(text or "").splitlines() if line.strip()
        ]
        confidence = 0.0
    return {
        "ok": bool(normalized),
        "engine": ENGINE_TEXT,
        "entries": normalized,
        "unparsed": unparsed,
        "schema_version": schedule_model.SCHEMA_VERSION,
        "confidence": confidence,
    }


def build_prompt(evidence_text: str) -> str:
    """给 Codex 的解析提示：只出 JSON 数组，字段固定，读不出就留空、不许编。"""
    body = str(evidence_text or "").strip()
    return (
        "你是课表解析器。把下面的课表原文（可能是图片/PDF 里抽取的文字）整理成 JSON 数组，"
        "除这个数组外不要输出任何文字。\n"
        "\n"
        "规则：\n"
        "1. 只输出一个 JSON 数组，不要 Markdown 代码块，不要解释、不要注释。\n"
        "2. 每个元素固定包含这些字段：course、weekday、start、end、weeks、location、source、confidence、evidence。\n"
        "   - course：课程名，字符串，必填。\n"
        "   - weekday：1–7 的整数（周一起，周日为 7）。\n"
        "   - start / end：本地墙上时间，24 小时制 HH:MM（例如 08:00、14:00）。\n"
        "   - weeks：对象 {\"from\": 起始周, \"to\": 结束周, \"parity\": \"all\" | \"odd\" | \"even\"}。"
        "读不出周次就省略这个字段，不要猜。\n"
        "   - location：上课地点，读不出就留空字符串。\n"
        "   - source：固定填 \"codex\"。\n"
        "   - confidence：0–1 的小数，表示你对这一条的把握；不确定就给低分。\n"
        "   - evidence：这一条对应的原文片段，原样抄写，不要改写、不要翻译。\n"
        "3. 不要编造课程：原文里没有的课、时间、地点一律不写。读不出的字段留空字符串，"
        "不要用「未知」「待定」之类的占位词。\n"
        "4. 分不清星期或时间的条目，宁可不输出，也不要猜一个值。\n"
        "5. 原文里没有任何课程时，输出 []。\n"
        "\n"
        "示例输出：\n"
        "[{\"course\": \"高等数学\", \"weekday\": 1, \"start\": \"08:00\", \"end\": \"09:40\", "
        "\"weeks\": {\"from\": 1, \"to\": 16, \"parity\": \"all\"}, \"location\": \"A101\", "
        "\"source\": \"codex\", \"confidence\": 0.9, "
        "\"evidence\": \"周一 08:00-09:40 高等数学 A101\"}]\n"
        "\n"
        "课表原文：\n"
        "<<<\n"
        f"{body}\n"
        ">>>\n"
    )
