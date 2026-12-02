"""v0.9.7：自查只审「本次提交」，不再翻旧账。

背景（2026-10-28 反馈，CvBN）：
    同一天里先交了任务一，再交任务三时，自查把任务一的旧答案也拉进来重判，
    已经通过的内容被判不合格。学生为了绕过它删附件、放大图片，最后"不敢做了"。

做法：
    ``regenerate_day_submission`` 现在同时给出 ``submitted_task_dirs``，
    自查输入索引只收这批目录（外加本次生成的 05_submit 材料），
    同一天其它视频目录一律不进入索引。
"""
from __future__ import annotations

import json
import sys

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from services import codex_input_index  # noqa: E402


def _video_dir(day_dir, name: str, answer: str):
    task_dir = day_dir / name
    homework = task_dir / "homework"
    homework.mkdir(parents=True, exist_ok=True)
    (homework / "homework.json").write_text(
        json.dumps(
            {
                "answers": {"q1": answer},
                "attachments": {},
                "homework_fields": [{"key": "q1", "label": "第一题"}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return task_dir


def test_index_only_contains_submitted_video(tmp_path):
    day_dir = tmp_path / "Day01"
    day_dir.mkdir()
    submitted = _video_dir(day_dir, "Video003_新作业", "这是本次提交的答案")
    _video_dir(day_dir, "Video001_上次已通过", "这是上次的旧答案不该出现")

    submit_dir = day_dir / "05_submit"
    submit_dir.mkdir()
    (submit_dir / "Day01_正式提交作业.md").write_text("# Day01 正式提交作业\n本次提交 1 个视频\n", encoding="utf-8")

    meta = {
        "learning_day_key": "day01",
        "learning_day_label": "第 1 天",
        "learning_submitted_task_dirs": str(submitted),
    }
    index = codex_input_index.build_input_index(day_dir, meta, reports_dir=tmp_path / "reports")
    text = index.get("text", "")

    assert "这是本次提交的答案" in text
    assert "这是上次的旧答案不该出现" not in text
    assert "本次提交 1 个视频" in text


def test_index_without_scope_keeps_old_behaviour(tmp_path):
    """没给范围（老客户端 / 单卡作业）时，行为保持原样，不能把文件全过滤掉。"""
    day_dir = tmp_path / "Day01"
    day_dir.mkdir()
    _video_dir(day_dir, "Video001_甲", "甲答案")
    _video_dir(day_dir, "Video002_乙", "乙答案")

    index = codex_input_index.build_input_index(
        day_dir, {"learning_day_key": "day01"}, reports_dir=tmp_path / "reports"
    )
    text = index.get("text", "")
    assert "甲答案" in text
    assert "乙答案" in text
