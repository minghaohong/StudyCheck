from __future__ import annotations

import sys
from pathlib import Path

from tests._layout import client_root


CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from services import codex_input_index  # noqa: E402


def test_single_card_review_includes_explicit_submit_markdown(tmp_path: Path) -> None:
    """单卡目录与 05_submit 是兄弟目录时，正式答案仍必须进入 Codex 索引。"""
    day_dir = tmp_path / "Day01"
    card_dir = day_dir / "Video001"
    card_dir.mkdir(parents=True)
    submit_dir = day_dir / "05_submit"
    submit_dir.mkdir()
    submit_md = submit_dir / "Day01_正式提交作业.md"
    submit_md.write_text("# 正式提交\n\n学习总结：这是学生已经保存的答案。", encoding="utf-8")

    files = codex_input_index._collect_submission_files(
        card_dir,
        {
            "learning_day_key": "day01",
            "learning_submit_markdown": str(submit_md),
        },
    )

    assert submit_md.resolve() in files


def test_missing_explicit_submit_file_is_ignored(tmp_path: Path) -> None:
    card_dir = tmp_path / "Day01" / "Video001"
    card_dir.mkdir(parents=True)

    assert codex_input_index._collect_submission_files(
        card_dir,
        {"learning_submit_markdown": str(tmp_path / "missing.md")},
    ) == []
