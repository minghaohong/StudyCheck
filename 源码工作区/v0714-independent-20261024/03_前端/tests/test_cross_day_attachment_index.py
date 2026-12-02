from __future__ import annotations

import zipfile
from pathlib import Path

from services import codex_input_index


def _write_docx(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f'<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>'
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", document)


def test_cross_day_submitted_attachment_is_indexed(tmp_path: Path) -> None:
    course = tmp_path / "course"
    work_dir = course / "Day06"
    task_dir = course / "Day01" / "Video002_1.前言"
    work_dir.mkdir(parents=True)
    attachment = task_dir / "homework" / "attachments" / "question_08" / "第二个任务的附件.docx"
    _write_docx(attachment, "跨天附件正文可以被自查读取")

    result = codex_input_index.build_input_index(
        work_dir,
        {
            "student_name": "测试学生",
            "course_source_path": str(course),
            "learning_day_key": "day06",
            "learning_submitted_task_dirs": str(task_dir),
        },
        reports_dir=tmp_path / "reports",
    )

    assert result["file_count"] == 1
    assert result["extracted_count"] == 1
    assert "第二个任务的附件.docx" in result["text"]
    assert "跨天附件正文可以被自查读取" in result["text"]


def test_submitted_root_outside_course_is_ignored(tmp_path: Path) -> None:
    course = tmp_path / "course"
    work_dir = course / "Day06"
    work_dir.mkdir(parents=True)
    outside = tmp_path / "other_course" / "Video001"
    _write_docx(outside / "homework" / "attachments" / "outside.docx", "不应被读取")

    result = codex_input_index.build_input_index(
        work_dir,
        {
            "course_source_path": str(course),
            "learning_day_key": "day06",
            "learning_submitted_task_dirs": str(outside),
        },
        reports_dir=tmp_path / "reports",
    )

    assert result["file_count"] == 0
    assert "不应被读取" not in result["text"]
