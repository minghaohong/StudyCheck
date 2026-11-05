"""作业答案 JSON 的原子写、备份与损坏恢复（2026-11-04）。

学生答案原先直接 `path.write_text`：写到一半被杀/断电会留下截断 JSON，
下次打开显示空白，旧内容也已丢失。现在改为临时文件 + fsync + 原子替换，
并把上一份有效内容备份成 `.bak`；读取时主文件坏了自动用备份恢复。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from tests._layout import client_root
from tests.test_v20261104_multi_card_self_check import course_env  # noqa: F401 - pytest fixture

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from storage import runtime_utils  # noqa: E402


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_second_write_keeps_previous_version_as_backup(tmp_path) -> None:
    path = tmp_path / "student_work.json"
    runtime_utils.write_json_if_changed(path, {"answers": {"q1": "第一次"}})
    runtime_utils.write_json_if_changed(path, {"answers": {"q1": "第二次"}})

    assert _read(path) == {"answers": {"q1": "第二次"}}
    assert _read(path.with_name("student_work.json.bak")) == {"answers": {"q1": "第一次"}}


def test_unchanged_content_does_not_touch_file(tmp_path) -> None:
    path = tmp_path / "student_work.json"
    runtime_utils.write_json_if_changed(path, {"answers": {"q1": "同上"}})
    before = path.stat().st_mtime_ns
    runtime_utils.write_json_if_changed(path, {"answers": {"q1": "同上"}})
    assert path.stat().st_mtime_ns == before
    assert not path.with_name("student_work.json.bak").exists()


def test_truncated_file_is_recovered_from_backup(tmp_path) -> None:
    """模拟写到一半中断：主文件只剩半截，读取必须拿回上一版。"""
    path = tmp_path / "student_work.json"
    runtime_utils.write_json_if_changed(path, {"answers": {"q1": "旧答案"}})
    runtime_utils.write_json_if_changed(path, {"answers": {"q1": "新答案"}})
    # 把主文件写成截断内容
    path.write_text('{"answers": {"q1": "新答', encoding="utf-8")

    recovered = runtime_utils.read_json_with_backup(path)

    assert recovered == {"answers": {"q1": "旧答案"}}
    assert _read(path) == {"answers": {"q1": "旧答案"}}, "恢复后主文件必须可用，否则下次保存又基于坏文件"
    damaged = path.with_name("student_work.json.damaged")
    assert damaged.exists() and "新答" in damaged.read_text(encoding="utf-8-sig")


def test_missing_backup_and_broken_file_returns_empty(tmp_path) -> None:
    path = tmp_path / "student_work.json"
    path.write_text("not json at all", encoding="utf-8")
    assert runtime_utils.read_json_with_backup(path) == {}


def test_broken_file_is_preserved_when_overwritten(tmp_path) -> None:
    """主文件坏了还要再写：坏文件留成 .damaged，便于事后追查。"""
    path = tmp_path / "student_work.json"
    path.write_text("{broken", encoding="utf-8")
    runtime_utils.write_json_if_changed(path, {"answers": {"q1": "重填"}})

    assert _read(path) == {"answers": {"q1": "重填"}}
    assert path.with_name("student_work.json.damaged").exists()


def test_no_temp_files_left_behind(tmp_path) -> None:
    path = tmp_path / "student_work.json"
    runtime_utils.write_json_if_changed(path, {"answers": {"q1": "a"}})
    runtime_utils.write_json_if_changed(path, {"answers": {"q1": "b"}})
    leftovers = [item.name for item in tmp_path.iterdir() if item.name.endswith(".tmp")]
    assert leftovers == []


def test_self_check_still_reads_homework_after_truncation(course_env) -> None:
    """保存写到一半中断后重启：自查仍要读到上一次的答案，而不是判成「没做」。"""
    import shutil

    from learning import day_submit_store
    from tests.test_v20261104_multi_card_self_check import V1_ANSWER

    homework_path = Path(course_env.v1["task_dir"]) / "homework" / "student_work.json"
    assert homework_path.is_file(), "夹具应已写入作业文件"
    shutil.copy2(homework_path, homework_path.with_name("student_work.json.bak"))
    homework_path.write_text('{"answers": {"question_1": "电阻限', encoding="utf-8")

    bundle = day_submit_store.regenerate_day_submission(
        course_env.markdown, "day01", video_ids=["video-0001"]
    )

    submit_text = Path(bundle["submit_markdown"]).read_text(encoding="utf-8")
    assert V1_ANSWER in submit_text, "主文件损坏时必须用 .bak 恢复出上一次的答案"
    assert bundle["submitted_video_ids"] == ["video-0001"]
