"""课表图片/PDF → 结构化节次的本地解析适配层（services/schedule_codex.py）。

锁死四件事：
1. 三种输入形态（fenced JSON / 裸 JSON 数组 / 表头乱序的 Markdown 表格）都能读；
2. 归一化走 schedule_model：``9:00`` → ``09:00``，evidence 原文保留；
3. 读不出来必须 ok=False 且 unparsed 非空，缺 course 的条目只丢自己、不连坐；
4. 没有本地 Codex 时 probe() 报不可用，parse_course_text 退回 engine="text"。
"""

from __future__ import annotations

import sys
from pathlib import Path

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from services import schedule_codex  # noqa: E402


FENCED_JSON = """这是模型返回的结果：

```json
[
  {
    "course": "高等数学",
    "weekday": 1,
    "start": "9:00",
    "end": "9:40",
    "weeks": {"from": 1, "to": 16, "parity": "all"},
    "location": "A101",
    "confidence": 0.92,
    "evidence": "周一 9:00-9:40 高等数学 A101"
  }
]
```
以上。"""


# ---------------------------------------------------------------- JSON

def test_fenced_json_normalizes_clock_and_keeps_evidence() -> None:
    result = schedule_codex.parse_model_output(FENCED_JSON)
    assert result["ok"] is True
    assert result["engine"] == "codex"
    assert result["schema_version"] == "1.0"
    assert result["unparsed"] == []
    assert len(result["entries"]) == 1

    entry = result["entries"][0]
    assert entry["start"] == "09:00"
    assert entry["end"] == "09:40"
    assert entry["course"] == "高等数学"
    assert entry["weekday"] == 1
    assert entry["location"] == "A101"
    assert entry["evidence"] == "周一 9:00-9:40 高等数学 A101"
    assert entry["confidence"] == 0.92
    assert entry["source"] == "codex"
    assert entry["weeks"] == {"from": 1, "to": 16, "parity": "all"}
    assert result["confidence"] == 0.92


def test_json_object_wrapper_is_accepted() -> None:
    raw = '{"entries": [{"course": "大学英语", "weekday": 3, "start": "14:00", "end": "15:40"}]}'
    result = schedule_codex.parse_model_output(raw)
    assert result["ok"] is True
    assert [entry["course"] for entry in result["entries"]] == ["大学英语"]


def test_bare_json_array_uses_default_confidence() -> None:
    raw = (
        '[{"course": "线性代数", "weekday": "周二", "start": "08:00", "end": "09:40", '
        '"location": "B203", "evidence": "周二 08:00-09:40 线性代数 B203"},'
        '{"course": "大学物理", "weekday": 4, "start": "10:00", "end": "11:40"}]'
    )
    result = schedule_codex.parse_model_output(raw)
    assert result["ok"] is True
    assert [entry["course"] for entry in result["entries"]] == ["线性代数", "大学物理"]
    # 模型没给 confidence 时按 JSON 默认 0.9，并夹在 0–1 之间。
    assert all(entry["confidence"] == 0.9 for entry in result["entries"])
    assert result["entries"][0]["weekday"] == 2


# ---------------------------------------------------------------- 表格

def test_markdown_table_with_shuffled_header() -> None:
    raw = """下面是从图片里认出来的课表：

| 地点 | 课程 | 时间 | 星期 |
| --- | --- | --- | --- |
| B203 | 大学物理 | 10:00-11:40 | 周三 |
| A101 | 高等数学 | 08:00-09:40 | 周一 |
"""
    result = schedule_codex.parse_model_output(raw)
    assert result["ok"] is True
    assert len(result["entries"]) == 2
    # normalize 按星期排序，周一排在周三前面。
    assert [entry["course"] for entry in result["entries"]] == ["高等数学", "大学物理"]

    physics = result["entries"][1]
    assert physics["weekday"] == 3
    assert physics["start"] == "10:00"
    assert physics["end"] == "11:40"
    assert physics["location"] == "B203"
    assert physics["confidence"] == 0.7
    assert "B203" in physics["evidence"] and "大学物理" in physics["evidence"]


# ---------------------------------------------------------------- 失败必须明确

def test_garbage_input_fails_with_unparsed_lines() -> None:
    raw = "这是课表截图的说明文字\n第二行也没有课程和时间\n"
    result = schedule_codex.parse_model_output(raw)
    assert result["ok"] is False
    assert result["entries"] == []
    assert result["unparsed"] == ["这是课表截图的说明文字", "第二行也没有课程和时间"]
    assert result["confidence"] == 0.0
    assert result["schema_version"] == "1.0"


def test_empty_input_never_reports_success() -> None:
    result = schedule_codex.parse_model_output("   ")
    assert result["ok"] is False
    assert result["entries"] == []
    assert result["confidence"] == 0.0


def test_entry_without_course_is_dropped_into_unparsed_only() -> None:
    raw = (
        '[{"course": "", "weekday": 2, "start": "08:00", "end": "09:40", '
        '"evidence": "周二 08:00-09:40 ？"},'
        '{"course": "概率论", "weekday": 5, "start": "14:00", "end": "15:40", '
        '"evidence": "周五 14:00-15:40 概率论"}]'
    )
    result = schedule_codex.parse_model_output(raw)
    assert result["ok"] is True
    assert [entry["course"] for entry in result["entries"]] == ["概率论"]
    assert result["unparsed"] == ["周二 08:00-09:40 ？"]
    assert result["confidence"] == 0.9


# ---------------------------------------------------------------- 可用性

def test_probe_reports_unavailable_when_no_codex(monkeypatch) -> None:
    monkeypatch.setattr(schedule_codex, "find_codex_executable", lambda: "")
    assert schedule_codex.probe() == {
        "available": False,
        "reason": "未检测到本地 Codex，可用手工录入",
    }


def test_probe_reports_available_when_codex_found(monkeypatch) -> None:
    monkeypatch.setattr(schedule_codex, "find_codex_executable", lambda: "C:/fake/codex.exe")
    probed = schedule_codex.probe()
    assert probed["available"] is True
    assert probed["reason"]


# ---------------------------------------------------------------- 文本兜底

def test_parse_course_text_falls_back_to_text_engine() -> None:
    result = schedule_codex.parse_course_text("周一 08:00-09:40 高数 A101\n图片底部还有一行备注")
    assert result["engine"] == "text"
    assert result["ok"] is True
    assert result["schema_version"] == "1.0"

    entry = result["entries"][0]
    assert entry["course"] == "高数"
    assert entry["weekday"] == 1
    assert entry["start"] == "08:00"
    assert entry["end"] == "09:40"
    assert entry["location"] == "A101"
    assert entry["source"] == "text"
    assert entry["confidence"] == 0.6
    assert entry["evidence"] == "周一 08:00-09:40 高数 A101"
    assert result["unparsed"] == ["图片底部还有一行备注"]
    assert result["confidence"] == 0.6


def test_parse_course_text_prefers_model_output_when_present() -> None:
    result = schedule_codex.parse_course_text(FENCED_JSON)
    assert result["ok"] is True
    assert result["engine"] == "codex"
    assert result["entries"][0]["start"] == "09:00"


def test_parse_course_text_without_any_course_fails() -> None:
    result = schedule_codex.parse_course_text("只有一段无关的说明")
    assert result["ok"] is False
    assert result["engine"] == "text"
    assert result["unparsed"] == ["只有一段无关的说明"]
    assert result["confidence"] == 0.0


def test_build_prompt_demands_json_only_and_no_fabrication() -> None:
    prompt = schedule_codex.build_prompt("周一 08:00-09:40 高等数学 A101")
    assert "只输出一个 JSON 数组" in prompt
    assert "不要编造" in prompt
    assert "evidence" in prompt and "confidence" in prompt
    assert "周一 08:00-09:40 高等数学 A101" in prompt
