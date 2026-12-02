"""S07 回归：提交 MD 必须带自查索引器认得的题号。

2026-12-01 真机 S07：提交 MD 里题目行只有“第 N 讲”与“视频 N”，既无
“第 N 题”、也无 T 编号、也无评分块，索引守卫报 no_recognizable_question_ids，
自查在调 Codex 之前就失败（incomplete_input_index，0 分，不可重试）。
修法见 learning/day_submit_store.py `_homework_sections`：题面行带
“第 N 题”（有 T 卡号时前缀 T 编号），答案包进 STUDENT_ANSWER 标记。
"""

from __future__ import annotations

from pathlib import Path

import pytest

# S07 当天 P001 的真实题面与答案（证据
# docs/evidence/SC-21/smoke-m1m2-real-machine-20261201.md §S06/S07）。
SC42_P001_LABEL = (
    "P001 Python 入门第 1 讲：第 1 讲：结合本集内容，"
    "说明一个核心概念并给出可验证的操作步骤。"
)
SC42_P001_ANSWER = "核心概念：Python 是解释型、动态类型语言；可验证操作：python --version。"


def _sections(monkeypatch: pytest.MonkeyPatch, answers, fields, item=None):
    from learning import day_submit_store

    monkeypatch.setattr(
        day_submit_store,
        "_load_homework_json",
        lambda item, task_config: {"answers": answers, "attachments": {}},
    )
    return "\n".join(
        day_submit_store._homework_sections(
            item or {"video_number": 1, "title": "Python 入门第 1 讲"},
            fields,
            {},
        )
    )


def test_sc42_question_gets_number_and_task_id(monkeypatch: pytest.MonkeyPatch) -> None:
    """SC-42 样例原样：题面行带 T001 与“第 1 题”，答案进 T001 标记。"""
    text = _sections(
        monkeypatch,
        {"T001_q1": SC42_P001_ANSWER},
        [{"key": "T001_q1", "label": SC42_P001_LABEL}],
    )

    assert "T001 第 1 题" in text
    assert "<!-- STUDENT_ANSWER_START:T001 -->" in text
    assert "<!-- STUDENT_ANSWER_END:T001 -->" in text
    assert SC42_P001_ANSWER in text
    assert "第 1 讲" in text


def test_generated_md_passes_index_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """生成器输出直接过索引守卫：不再是 no_recognizable_question_ids。"""
    from services import codex_input_index

    text = _sections(
        monkeypatch,
        {"T001_q1": SC42_P001_ANSWER},
        [{"key": "T001_q1", "label": SC42_P001_LABEL}],
    )
    md_path = tmp_path / "Day01_正式提交作业.md"
    md_path.write_text("# Day01 正式提交作业\n\n" + text, encoding="utf-8")

    result = codex_input_index.build_input_index(
        md_path, {}, reports_dir=tmp_path / "reports"
    )
    completeness = result["index_completeness"]

    assert completeness["complete"] is True
    assert completeness["incomplete_reason"] == ""
    assert completeness["source_task_ids"] == ["T001"]
    assert completeness["source_questions"] == [1]
    assert completeness["detected_schemes"] == ["question_number", "task_id"]


def test_field_without_task_id_still_gets_question_number(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """无 T 卡号的题（如 episode_<sha>_q1）至少要有“第 N 题”。"""
    text = _sections(
        monkeypatch,
        {"episode_abc12345_q1": "答案正文"},
        [{"key": "episode_abc12345_q1", "label": "P001 Python 入门第 1 讲：第 1 讲：问题。"}],
    )

    assert "第 1 题" in text
    assert "STUDENT_ANSWER_START" not in text


def test_work_item_follows_question_numbering(monkeypatch: pytest.MonkeyPatch) -> None:
    """同一卡的 q 题与 work 项不撞号：work 项按渲染序顺延。"""
    text = _sections(
        monkeypatch,
        {"T001_q1": "问答", "T001_work1": "实践"},
        [
            {"key": "T001_q1", "label": "P001 第 1 讲：问题。"},
            {"key": "T001_work1", "label": "P001 第 1 讲：实践。"},
        ],
    )

    assert text.count("第 1 题") == 1
    assert "第 2 题" in text


def test_unanswered_field_still_carries_id(monkeypatch: pytest.MonkeyPatch) -> None:
    """只挂附件、没写文字答案的题，题面行仍带题号（守卫按题面行计数）。"""
    from learning import day_submit_store

    monkeypatch.setattr(
        day_submit_store,
        "_load_homework_json",
        lambda item, task_config: {
            "answers": {},
            "attachments": {"T001_q1": [{"file_name": "shot.png", "saved_path": "", "size": 10}]},
        },
    )
    text = "\n".join(
        day_submit_store._homework_sections(
            {"video_number": 1, "title": "Python 入门第 1 讲"},
            [{"key": "T001_q1", "label": SC42_P001_LABEL}],
            {},
        )
    )

    assert "T001 第 1 题" in text
    assert "见附件" in text
