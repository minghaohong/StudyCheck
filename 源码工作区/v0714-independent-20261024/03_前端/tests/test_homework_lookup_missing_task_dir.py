"""回归：进度里 task_dir 丢失、但磁盘答案还在时，已保存作业不得被判"没保存"。

现场（2026-11-20）：用户的课程进度被「本地数据清理」清洗过，143 个视频的
``task_dir`` 全空、``homework_files`` 也空，但 ``downloads/<课程>/DayNN/VideoNNN_…/homework/``
下答案 JSON 完好。只读路径（readiness / 自查前置检查）不跑结构同步、不会重建
task_dir，于是 ``_homework_json_candidates`` 因 task_dir 空直接返回 []，最终
把已经做完并保存的作业判成「还没有保存任何视频作业」，学生点自查被拦死。
"""
from __future__ import annotations

import json
from pathlib import Path

from learning import day_submit_store, homework_store, video_items
from storage import runtime_utils


def _seed_answer(tmp_path: Path, *, day_key: str, number: int, title: str, video_id: str) -> tuple[Path, dict]:
    """按课程目录规范造一份落盘答案，返回 (课程下载根, task_config)。"""
    course_root = tmp_path / "downloads" / "course_key"
    day_dir = course_root / video_items.day_dir_name(day_key, safe_filename=runtime_utils.safe_filename)
    task_dir = day_dir / video_items.video_dir_name(number, title, safe_filename=runtime_utils.safe_filename)
    hw_dir = task_dir / "homework"
    hw_dir.mkdir(parents=True, exist_ok=True)
    answer_file = hw_dir / "student_work.json"
    data = {
        "schema_version": 2,
        "video_id": video_id,
        "video_number": number,
        "title": title,
        "day_key": day_key,
        "answers": {"L001_q1": "我填的答案"},
        "attachments": {},
    }
    answer_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    task_config = {"output_files": {"json": "student_work.json", "markdown": "student_work.md"}, "homework_dir": "homework"}
    return course_root, task_config


def test_finds_saved_homework_when_task_dir_missing(tmp_path: Path, monkeypatch) -> None:
    """task_dir 空、download_dir 挂在 item 上时，仍能按课程目录找回答案。"""
    md = tmp_path / "course.md"
    md.write_text("# 课程\n", encoding="utf-8")
    course_root, task_config = _seed_answer(
        tmp_path, day_key="day01", number=1, title="第一集 电压电流", video_id="v001"
    )
    item = {
        "id": "v001",
        "markdown_path": str(md),
        "download_dir": str(course_root),
        "day_key": "day01",
        "video_number": 1,
        "title": "第一集 电压电流",
        "task_dir": "",  # 现场：被清洗过
        "homework_files": {},
    }
    cands = day_submit_store._homework_json_candidates(item, task_config)
    assert any(path.is_file() for path in cands), "应能按课程目录重建出真实答案文件"
    data = day_submit_store._load_homework_json(item, task_config)
    assert data.get("answers", {}).get("L001_q1") == "我填的答案"
    assert day_submit_store._has_saved_homework(
        item, task_config, [{"key": "L001_q1", "label": "第1题"}]
    ) is True


def test_no_false_positive_without_answer_file(tmp_path: Path) -> None:
    """目录重建到了，但没有答案文件时，仍判未保存——不制造假绿。"""
    md = tmp_path / "course.md"
    md.write_text("# 课程\n", encoding="utf-8")
    course_root = tmp_path / "downloads" / "course_key"
    day_dir = course_root / "Day01"
    task_dir = day_dir / video_items.video_dir_name(1, "第一集", safe_filename=runtime_utils.safe_filename)
    task_dir.mkdir(parents=True, exist_ok=True)  # 目录在，homework/ 里没有 json
    item = {
        "id": "v002", "markdown_path": str(md), "download_dir": str(course_root),
        "day_key": "day01", "video_number": 1, "title": "第一集", "task_dir": "",
    }
    task_config = {"output_files": {"json": "student_work.json", "markdown": "student_work.md"}, "homework_dir": "homework"}
    assert not any(p.is_file() for p in day_submit_store._homework_json_candidates(item, task_config))
    assert day_submit_store._has_saved_homework(item, task_config) is False


def test_explicit_task_dir_still_wins(tmp_path: Path) -> None:
    """有真实 task_dir 时按原路径找，不被重建逻辑干扰。"""
    md = tmp_path / "course.md"
    md.write_text("# 课程\n", encoding="utf-8")
    real_dir = tmp_path / "custom_task"
    real_dir.mkdir()
    answer = real_dir / "homework" / "student_work.json"
    answer.parent.mkdir(parents=True, exist_ok=True)
    answer.write_text(json.dumps({"answers": {"q": "答案"}, "attachments": {}}, ensure_ascii=False), encoding="utf-8")
    item = {
        "id": "v003", "markdown_path": str(md), "download_dir": str(tmp_path / "wrong_root"),
        "day_key": "day01", "video_number": 1, "title": "第一集", "task_dir": str(real_dir),
    }
    task_config = {"output_files": {"json": "student_work.json", "markdown": "student_work.md"}, "homework_dir": "homework"}
    data = day_submit_store._load_homework_json(item, task_config)
    assert data.get("answers", {}).get("q") == "答案"


def test_annotate_items_restores_markdown_and_download(tmp_path: Path) -> None:
    """_course_for_markdown 给被清洗的 item 补溯源字段，且不覆盖已有真实值。"""
    md = tmp_path / "course.md"
    md.write_text("# 课程\n", encoding="utf-8")
    course = {
        "markdown_path": str(md),
        "download_dir": str(tmp_path / "downloads" / "course_key"),
        "items": {
            "a": {"markdown_path": None, "download_dir": ""},
            "b": {"markdown_path": "KEEP_ME", "download_dir": "KEEP_DIR"},
        },
    }
    day_submit_store._annotate_items_for_homework_lookup(course, md)
    assert course["items"]["a"]["markdown_path"] == str(md)
    assert course["items"]["a"]["download_dir"] == course["download_dir"]
    assert course["items"]["b"]["markdown_path"] == "KEEP_ME"
    assert course["items"]["b"]["download_dir"] == "KEEP_DIR"
