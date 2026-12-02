from __future__ import annotations

import json
from pathlib import Path

import pytest

from learning import day_submit_store, md_parser, progress_io
from storage import runtime_utils, submission_store
from workflows import import_md, runtime_context


@pytest.mark.parametrize(
    ("title", "fallback", "expected"),
    [
        ("V02 | 第 1 天 | douyin | 视频 02：安装与接入", 1, 2),
        ("Video003 上手教程", 1, 3),
        ("第 4 个视频：知识管理", 1, 4),
        ("视频第 5 节：复习", 1, 5),
        ("第 7 天学习任务", 9, 9),
        ("第 3 课学习任务", 8, 8),
    ],
)
def test_video_number_requires_explicit_video_context(title: str, fallback: int, expected: int) -> None:
    from learning.video_items import video_number_from_text

    assert video_number_from_text(title, fallback) == expected


def _write_task_config(markdown_path: Path) -> dict[str, object]:
    config = {
        "schema_version": 2,
        "generated_by": "video_number_business_test",
        "source_policy": import_md.LEARNING_TASK_CONFIG_SOURCE_POLICY,
        "source_markdown_path": str(markdown_path.resolve()),
        "source_content_key": runtime_utils.learning_course_content_key(
            markdown_path.resolve(), submission_store.file_sha256
        ),
        "course_title": "视频编号业务测试",
        "subject": "general",
        "homework_dir": "homework",
        "output_files": {"json": "作业.json", "markdown": "作业.md"},
        "homework_fields": [{"key": "question_1", "label": "学习总结"}],
        "deliverables": [],
        "questions": [],
        "red_flags": [],
        "grading_rules": [],
        "status_flow": [],
        "submission_rule": {},
        "student_check_rule": "",
        "teacher_review_rule": "",
        "review_requirements_text": "",
        "updated_at": runtime_utils.now_text(),
    }
    config_path = runtime_context.task_config_path_for_markdown(markdown_path)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return config


def test_video_numbers_flow_from_markdown_to_submission(isolated_runtime: Path) -> None:
    markdown_path = runtime_context.DATA_DIR / "视频编号业务测试.md"
    rows = [
        f"| V{number:02d} | 第 1 天 | douyin | 视频 {number:02d}：测试标题 {number} | "
        f"https://www.douyin.com/video/{7600000000000000000 + number} | 必看 |"
        for number in range(1, 11)
    ]
    markdown_path.write_text("# 视频编号业务测试\n\n" + "\n".join(rows) + "\n", encoding="utf-8")
    task_config = _write_task_config(markdown_path)

    parsed = md_parser.extract_video_items(markdown_path)
    assert [item["video_number"] for item in parsed] == list(range(1, 11))

    assert import_md._ensure_course_progress_from_config(markdown_path, task_config) is True
    progress = progress_io.load_progress(import_md.LEARNING_PROGRESS_PATH)
    course_key = runtime_utils.learning_course_key(markdown_path.resolve())
    course = progress["courses"][course_key]
    items = list(course["items"].values())
    assert [item["video_number"] for item in items] == list(range(1, 11))

    course_dir = runtime_context.DOWNLOADS_DIR / "视频编号业务测试"
    for item in items:
        number = int(item["video_number"])
        task_dir = course_dir / "Day01" / f"Video{number:03d}"
        item["task_dir"] = str(task_dir)
        item["watch_summary"] = {"effective_watch_ratio": 1.0, "max_position_ratio": 1.0}
        homework_dir = task_dir / "homework"
        homework_dir.mkdir(parents=True, exist_ok=True)
        (homework_dir / "作业.json").write_text(
            json.dumps({"answers": {"question_1": f"视频 {number} 的测试答案"}}, ensure_ascii=False),
            encoding="utf-8",
        )

    first_item = items[0]
    first_item.update(
        {
            "active": False,
            "inactive_reason": "invalid_video_link",
            "inactive_detail": "测试中的失效视频",
        }
    )
    progress_io.save_progress(import_md.LEARNING_PROGRESS_PATH, progress)

    result = day_submit_store.regenerate_day_submission(markdown_path, "day01")
    assert result["video_count"] == 9
    assert result["inactive_video_count"] == 1
    submission = Path(result["submit_markdown"]).read_text(encoding="utf-8")
    headings = [line for line in submission.splitlines() if line.startswith("### 视频 ")]
    assert headings == [f"### 视频 {number}：{items[number - 1]['title']}" for number in range(2, 11)]
    assert "### 视频 1：" not in submission
