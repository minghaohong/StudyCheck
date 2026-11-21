"""Regression tests for the self-check index guard (G5 / v0.12.1).

``check_index_completeness`` used to count only "第 N 题". Real逐集 MDs
(P001/T001 format) carry no such numbering — their questions are marked by
``STUDENT_ANSWER_START/END:Tnnn`` and ``STUDYCHECK_EVAL_V1`` blocks — so a
143-question MD truncated to 22/143 blocks still reported complete=True.
The guard now recognises all three schemes (union) and, when no scheme can
identify any question at all, reports incomplete instead of defaulting to
complete=True.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

from services import codex_input_index


def _eval_block(task_id: str) -> str:
    payload = base64.urlsafe_b64encode(
        json.dumps(
            {"schema": "STUDYCHECK_EVAL_V1", "task_id": task_id, "total": 10},
            ensure_ascii=False,
        ).encode("utf-8")
    ).decode("ascii").rstrip("=")
    return f"<!--STUDYCHECK_EVAL_V1:{payload}-->"


def _question_block(number: int, *, with_eval: bool = True, pad: int = 60) -> str:
    task_id = f"T{number:03d}"
    lines = [
        f"- P{number:03d} 视频标题 {number}",
        f"  - 题目：请写出第 {number} 个视频最重要的一个知识点。",
        f"    <!-- STUDENT_ANSWER_START:{task_id} -->",
        f"    答案{'x' * pad}",
        f"    <!-- STUDENT_ANSWER_END:{task_id} -->",
    ]
    if with_eval:
        lines.append(_eval_block(task_id))
    return "\n".join(lines) + "\n"


def _md(numbers, **kwargs) -> str:
    return "".join(_question_block(n, **kwargs) for n in numbers)


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _check(md_path: Path, excerpt: str) -> dict:
    return codex_input_index.check_index_completeness(
        {}, [md_path], "## 可读文本摘录\n" + excerpt
    )


def test_eval_blocks_counted_truncated_index_is_incomplete(tmp_path: Path) -> None:
    """Real-format MD: excerpt with 3/10 questions must not pass."""
    md_path = _write(tmp_path, "ten.md", _md(range(1, 11)))
    result = _check(md_path, _md(range(1, 4)))

    assert result["complete"] is False
    assert result["incomplete_reason"] == "missing_task_ids"
    assert result["source_task_ids"] == [f"T{n:03d}" for n in range(1, 11)]
    assert result["excerpt_task_ids"] == ["T001", "T002", "T003"]
    assert result["missing_task_ids"] == [f"T{n:03d}" for n in range(4, 11)]
    assert result["missing_task_id_ranges"] == "T004–T010"
    assert result["source_eval_blocks"] == 10
    assert result["excerpt_eval_blocks"] == 3
    assert result["detected_schemes"] == ["task_id", "eval_block"]


def test_task_ids_counted_without_eval_blocks(tmp_path: Path) -> None:
    """T numbers alone (no EVAL blocks) are enough to judge completeness."""
    md_path = _write(tmp_path, "no_eval.md", _md(range(1, 6), with_eval=False))
    result = _check(md_path, _md(range(1, 4), with_eval=False))

    assert result["complete"] is False
    assert result["incomplete_reason"] == "missing_task_ids"
    assert result["missing_task_ids"] == ["T004", "T005"]
    assert result["source_eval_blocks"] == 0
    assert result["detected_schemes"] == ["task_id"]


def test_no_recognizable_ids_is_conservatively_incomplete(tmp_path: Path) -> None:
    """No 第 N 题, no T ids, no EVAL blocks: never default to complete."""
    md_path = _write(tmp_path, "plain.md", "自由文本答案，没有任何题号。\n" * 5)
    result = _check(md_path, "自由文本答案，没有任何题号。\n")

    assert result["complete"] is False
    assert result["incomplete_reason"] == "no_recognizable_question_ids"
    assert result["detected_schemes"] == []


def test_complete_small_md_passes(tmp_path: Path) -> None:
    """A small MD whose excerpt holds every question still passes."""
    full = _md(range(1, 4))
    md_path = _write(tmp_path, "small.md", full)
    result = _check(md_path, full)

    assert result["complete"] is True
    assert result["incomplete_reason"] == ""
    assert result["missing_task_ids"] == []
    assert result["missing_questions"] == []


def test_question_number_scheme_still_guards(tmp_path: Path) -> None:
    """The original 第 N 题 scheme keeps working alongside the new ones."""
    md_path = _write(tmp_path, "numbered.md", "第 1 题 A\n第 2 题 B\n第 3 题 C\n")
    result = _check(md_path, "第 1 题 A\n")

    assert result["complete"] is False
    assert result["incomplete_reason"] == "missing_questions"
    assert result["missing_questions"] == [2, 3]


def test_eval_blocks_only_falls_back_to_count(tmp_path: Path) -> None:
    """EVAL markers with no extractable task_id are judged by block count."""
    text = "<!--STUDYCHECK_EVAL_V1:AAAA-->\n" * 3
    md_path = _write(tmp_path, "eval_only.md", text)
    result = _check(md_path, "<!--STUDYCHECK_EVAL_V1:AAAA-->\n")

    assert result["complete"] is False
    assert result["incomplete_reason"] == "missing_eval_blocks"
    assert result["source_eval_blocks"] == 3
    assert result["excerpt_eval_blocks"] == 1
    assert result["missing_eval_blocks"] == 2
    assert result["detected_schemes"] == ["eval_block"]


def test_build_input_index_truncates_real_format_md(tmp_path: Path) -> None:
    """End to end: a 30-question MD over the 20k per-file cap is blocked."""
    full = _md(range(1, 31), pad=900)
    assert len(full) > 20000
    md_path = _write(tmp_path, "thirty.md", full)

    result = codex_input_index.build_input_index(
        md_path, {}, reports_dir=tmp_path / "reports"
    )
    completeness = result["index_completeness"]

    assert result["truncated_files"] == [md_path.name]
    assert completeness["complete"] is False
    assert completeness["missing_task_ids"]
    assert completeness["source_eval_blocks"] == 30
    assert completeness["excerpt_eval_blocks"] < 30


def test_build_input_index_complete_small_md(tmp_path: Path) -> None:
    """End to end: a small complete MD still passes through the index."""
    full = _md(range(1, 4))
    md_path = _write(tmp_path, "small.md", full)

    result = codex_input_index.build_input_index(
        md_path, {}, reports_dir=tmp_path / "reports"
    )

    assert result["truncated_files"] == []
    assert result["index_completeness"]["complete"] is True


def test_call_codex_never_runs_on_truncated_index(
    tmp_path: Path, monkeypatch
) -> None:
    """The gate in call_codex blocks Codex instead of sending half a MD."""
    from services import codex_service

    full = _md(range(1, 31), pad=900)
    md_path = _write(tmp_path, "thirty.md", full)
    monkeypatch.setattr(codex_service, "find_codex_command", lambda: ["codex"])
    monkeypatch.setattr(
        codex_service,
        "run_codex_process",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("Codex must not run on an incomplete index")
        ),
    )

    result = codex_service.call_codex(
        md_path,
        tmp_path / "rules.md",
        "student",
        {},
        reports_dir=tmp_path / "reports",
    )

    assert result["passed"] is False
    assert result["technical_error"]["code"] == "incomplete_input_index"
    assert result["input_index_stats"]["missing_task_ids"]
    assert "T" in result["summary"]
    assert "未调用 Codex" in result["summary"]
