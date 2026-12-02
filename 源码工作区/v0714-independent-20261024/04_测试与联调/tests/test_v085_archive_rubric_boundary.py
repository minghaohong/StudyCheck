"""Archive card homework must not swallow the following rubric section."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tests._layout import client_root


CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from learning.md_parser import _join_continuation  # noqa: E402


@pytest.mark.parametrize("rubric", [
    "专属验收点：给出检查方法",
    "本页专属验收点：给出检查方法",
    "等级 本卡评价条件",
    "A（90-100）全部完成",
    "评价：按证据评分",
    "不及格：未提交证据",
])
def test_homework_stops_before_rubric_heading(rubric: str) -> None:
    lines = ["作业2｜写出一个实施计划。", "计划包含时间与复核方法。", rubric, "B（80-89）基本完成"]
    text, next_index = _join_continuation(lines, 0)
    assert text == "作业2｜写出一个实施计划。计划包含时间与复核方法。"
    assert next_index == 2


def test_narrative_evaluation_word_is_not_truncated() -> None:
    lines = ["作业2｜评价自己的计划并说明原因。", "请根据结果进行评价，再写改进方式。", "专属验收点：完成"]
    text, next_index = _join_continuation(lines, 0)
    assert "评价自己的计划" in text
    assert "进行评价" in text
    assert next_index == 2


def test_option_a_in_question_is_not_mistaken_for_grade_band() -> None:
    lines = ["作业2｜选择合理做法。", "A（检查网络）并记录原因。", "B（90-100）评分说明"]
    text, next_index = _join_continuation(lines, 0)
    assert "A（检查网络）" in text
    assert next_index == 2
