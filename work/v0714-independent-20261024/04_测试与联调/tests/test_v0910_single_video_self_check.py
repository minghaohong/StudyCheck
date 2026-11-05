"""v0.9.10 三个新能力的专项测试（此前零覆盖）。

背景：0.9.10 的改动落在 `learning/day_submit_store.py`、`web_desktop/actions.py`、
`workflows/submission_bus.py`，但当时**没有为它们新增任何测试**——v099 系列全是
0.9.9 的旧用例。本文件补上三条主线：

1. **附件指纹 = 真实文件 SHA256**（`attachment_fingerprint`）
   旧 0.9.9 测试里附件用绝对路径，全部落在 ``outside-homework-dir`` 分支，
   新的 SHA256 分支从来没被执行过。
2. **单视频自查范围**（`regenerate_day_submission(video_id=…)`）
   选了哪个视频就只生成/提交哪个，别的视频不再拖进来。
3. **自查通过但云端上传失败 → 直接重试云端，不再逼学生重新自查**
   （`run_self_check` 的 `unchanged_only` 分支）。

对应反馈：图片替换后仍沿用旧结果；同一学习日无法分别提交不同视频；
断网后自查白做一遍。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from learning import day_submit_store  # noqa: E402
from web_desktop import actions  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_state_dir(tmp_path, monkeypatch):
    """状态文件写到真实数据目录会污染本机，测试里必须隔离。"""
    monkeypatch.setattr(day_submit_store.path_context, "DATA_DIR", tmp_path / "data")


def _write_homework_json(task_dir: Path, attachments: dict) -> None:
    homework = task_dir / "homework"
    homework.mkdir(parents=True, exist_ok=True)
    (homework / "student_work.json").write_text(
        json.dumps(
            {
                "answers": {"q1": "第一题答案"},
                "attachments": attachments,
                "homework_fields": [{"key": "q1", "label": "第一题"}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _write_attachment(task_dir: Path, payload: bytes, *, filename: str = "pic.png") -> dict:
    """把附件真实写进 homework 目录，返回 homework.json 里的附件登记项。"""
    homework = task_dir / "homework"
    homework.mkdir(parents=True, exist_ok=True)
    (homework / filename).write_bytes(payload)
    return {"file_name": filename, "size": len(payload), "saved_path": filename}


def _item(task_dir: Path, attachments: dict | None = None) -> dict:
    _write_homework_json(task_dir, attachments or {})
    return {
        "task_dir": str(task_dir),
        "url": f"https://example.com/{task_dir.name}",
        "title": task_dir.name,
        "day_key": "day01",
    }


# ---------------------------------------------------------------------------
# 一、附件指纹：真实文件 SHA256
# ---------------------------------------------------------------------------

def test_same_name_same_size_different_content_must_recheck(tmp_path: Path) -> None:
    """核心场景：同名、同大小、内容不同（换图）→ 必须重新自查。

    这是用户反馈「图片替换后仍沿用旧结果」的正主。旧指纹只用「文件名+大小」，
    这种替换完全检测不到。
    """
    task_dir = tmp_path / "Video001"
    entry = _write_attachment(task_dir, b"A" * 1024)
    item = _item(task_dir, {"q1": [entry]})
    assert day_submit_store.mark_self_check_passed(item, {}) is True
    assert day_submit_store._passed_and_unchanged(item, {}) is True

    entry = _write_attachment(task_dir, b"B" * 1024)  # 同样 1024 字节，内容不同
    item = _item(task_dir, {"q1": [entry]})

    assert day_submit_store._passed_and_unchanged(item, {}) is False, (
        "同名同大小但字节不同（换图）必须触发重查"
    )
    assert day_submit_store._submitted_items([item], {}, skip_unchanged_passed=True) == [item]


def test_content_fingerprint_is_path_independent(tmp_path: Path) -> None:
    """目录挪了位置（换盘符/换目录）→ 指纹必须不变。

    docstring 明确承诺「绝对路径不进指纹」，否则换移动硬盘、复制到别的盘会把
    已通过任务全部打回重查。注意：通过标记本身按 task_dir 哈希存（见
    `_self_check_state_path`），挪目录会换标记 key，所以挪完第一次仍会重查一次
    再重新记通过——这是已知现状，这里只锁指纹的路径无关性。
    """
    payload = bytes(range(256)) * 4
    task_dir = tmp_path / "Video001"
    entry = _write_attachment(task_dir, payload)
    item = _item(task_dir, {"q1": [entry]})
    hash_before = day_submit_store.homework_content_hash(item, {}, None)

    moved_root = tmp_path / "moved"
    moved_root.mkdir()
    task_dir.rename(moved_root / "Video001")
    moved_item = _item(moved_root / "Video001", {"q1": [entry]})
    hash_after = day_submit_store.homework_content_hash(moved_item, {}, None)

    assert hash_before, "指纹不能为空"
    assert hash_after == hash_before, (
        "同一份内容换个目录，指纹必须一致（路径不得入指纹）"
    )


def test_deleted_attachment_cannot_keep_passed_status(tmp_path: Path) -> None:
    """附件文件被删（登记还在）→ 视为 missing，不得沿用旧通过记录。"""
    task_dir = tmp_path / "Video001"
    entry = _write_attachment(task_dir, b"A" * 512)
    item = _item(task_dir, {"q1": [entry]})
    assert day_submit_store.mark_self_check_passed(item, {}) is True

    (task_dir / "homework" / "pic.png").unlink()

    assert day_submit_store._passed_and_unchanged(item, {}) is False
    assert day_submit_store._submitted_items([item], {}, skip_unchanged_passed=True) == [item]


def test_attachment_outside_homework_dir_cannot_keep_passed_status(tmp_path: Path) -> None:
    """登记指向作业目录之外的文件 → 明确标记，不得沿用旧通过记录。"""
    task_dir = tmp_path / "Video001"
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"X" * 256)
    entry = {
        "file_name": "pic.png",
        "size": 256,
        "saved_path": str(outside),  # 绝对路径，落在作业目录之外
    }
    item = _item(task_dir, {"q1": [entry]})

    state = day_submit_store._read_self_check_state(item, {})
    assert state == {}, "新作业不应有通过记录"

    assert day_submit_store._submitted_items([item], {}, skip_unchanged_passed=True) == [item]


# ---------------------------------------------------------------------------
# 二、单视频自查范围
# ---------------------------------------------------------------------------

def _course_fixture(tmp_path: Path) -> tuple[Path, dict, dict, dict]:
    """构造一份最小课程：day01 下有两个视频，task_config 带一个作业字段。"""
    markdown_path = tmp_path / "course.md"
    markdown_path.write_text("# 课程\n", encoding="utf-8")

    first = {
        "id": "video-0001",
        "title": "第一个视频",
        "day_key": "day01",
        "video_number": 1,
        "task_dir": str(tmp_path / "v1"),
    }
    second = {
        "id": "video-0002",
        "title": "第二个视频",
        "day_key": "day01",
        "video_number": 2,
        "task_dir": str(tmp_path / "v2"),
    }
    course = {"items": {"video-0001": first, "video-0002": second}}
    task_config = {
        "course_title": "测试课程",
        "homework_fields": [{"key": "q1", "label": "第一题", "days": ["day01"]}],
    }
    return markdown_path, course, first, second


@pytest.mark.parametrize(
    ("selection", "expected"),
    [
        ({"video_id": "video-0001"}, ["video-0001"]),
        ({"video_ids": ["video-0001", "video-0002"]}, ["video-0001", "video-0002"]),
    ],
)
def test_regenerate_only_includes_selected_video(tmp_path, monkeypatch, selection, expected) -> None:
    """选了 video-0001 就只提交它；video-0002 不能被拖进来。"""
    markdown_path, course, first, _ = _course_fixture(tmp_path)
    captured: dict = {}

    def fake_regenerate(items, fields, task_config, day_key="", field_days=None):
        captured["items"] = list(items)
        return {"issues": [], "missing": [], "problems": [], "ok": True}

    monkeypatch.setattr(day_submit_store, "_course_for_markdown", lambda path: course)
    monkeypatch.setattr(
        day_submit_store,
        "_task_config_for_course",
        lambda path, c: {"course_title": "测试课程",
                          "homework_fields": [{"key": "q1", "label": "第一题", "days": ["day01"]}]},
    )
    monkeypatch.setattr(day_submit_store.homework_field_scope, "resolve_field_days",
                        lambda text, fields, default_day_key=None: {"day01": fields})
    monkeypatch.setattr(day_submit_store.homework_field_scope, "fields_for_day",
                        lambda fields, day_key, field_days=None: fields)
    monkeypatch.setattr(day_submit_store, "validate_day_submission", fake_regenerate)
    monkeypatch.setattr(day_submit_store, "_submitted_items",
                        lambda items, task_config, day_fields=None, skip_unchanged_passed=False: list(items))
    monkeypatch.setattr(day_submit_store, "_resolve_day_dir",
                        lambda course, items, day_key: tmp_path / "day_dir")
    monkeypatch.setattr(day_submit_store, "_mark_stale_docx", lambda submit_dir, prefix: None)
    monkeypatch.setattr(day_submit_store, "_day_number", lambda day_key: 1)
    monkeypatch.setattr(day_submit_store, "_watch_line", lambda item: f"- {item.get('title')}")
    monkeypatch.setattr(day_submit_store.runtime_utils, "now_text", lambda: "2026-10-29 09:00:00")

    def task_config_of(course):
        return {
            "course_title": "测试课程",
            "homework_fields": [{"key": "q1", "label": "第一题", "days": ["day01"]}],
        }


    result = day_submit_store.regenerate_day_submission(markdown_path, "day01", **selection)

    assert [str(item.get("id")) for item in captured["items"]] == expected, (
        "只能包含所选视频，第二个视频不得混进本次自查/提交"
    )
    assert result.get("submitted_video_count") == len(expected)


def test_regenerate_with_unknown_video_id_fails_friendly(tmp_path, monkeypatch) -> None:
    """选了一个不存在的视频 id → 给可操作的提示，而不是静默交全天。"""
    markdown_path, course, _, _ = _course_fixture(tmp_path)
    monkeypatch.setattr(day_submit_store, "_course_for_markdown", lambda path: course)
    monkeypatch.setattr(
        day_submit_store,
        "_task_config_for_course",
        lambda path, c: {"course_title": "测试课程", "homework_fields": []},
    )

    with pytest.raises(RuntimeError) as excinfo:
        day_submit_store.regenerate_day_submission(markdown_path, "day01", "video-9999")

    assert "没有找到当前选择的视频作业" in str(excinfo.value)


# ---------------------------------------------------------------------------
# 三、unchanged_only：直接重试云端，不逼学生重新自查
# ---------------------------------------------------------------------------

def _patch_self_check_env(monkeypatch, tmp_path: Path, bundle: dict) -> list:
    """把 run_self_check 依赖的外部环境全部换成可预测的桩。"""
    markdown_path, course, _, _ = _course_fixture(tmp_path)
    # run_self_check 按「列表」遍历 course["items"] 取 day_label（与 store 的 dict 形状不同）
    view_course = {
        **course,
        "items": [
            {**course["items"]["video-0001"], "day_label": "第 1 天"},
            {**course["items"]["video-0002"], "day_label": "第 1 天"},
        ],
        "download_dir": str(tmp_path / "downloads"),
    }
    course = view_course
    calls: list = []

    monkeypatch.setattr(actions, "_load_ui_state", lambda: {"student_name": "张三", "school_name": "测试学校"})
    monkeypatch.setattr(actions, "_current_course", lambda *a, **k: (markdown_path, course))

    def fake_retry(submission_id: str) -> dict:
        calls.append(submission_id)
        return bundle.get("retry_result", {"ok": True, "receipt_no": "SC-20261029-AAAA01"})

    monkeypatch.setattr(actions.submission_bus, "retry", fake_retry)
    monkeypatch.setattr(actions.day_submit, "regenerate_day_submission", lambda *a, **k: bundle)
    return calls


def test_unchanged_only_retries_cloud_instead_of_erroring(tmp_path, monkeypatch) -> None:
    """自查已通过、内容没改、但云端没交上 → 重试云端，不再要求重新自查。"""
    bundle = {
        "unchanged_only": True,
        "previous_submission_ids": ["SUB-0001"],
        "message": "这些视频上次已经自查通过，本次不需要重复自查。",
        "deadline": {},
    }
    calls = _patch_self_check_env(monkeypatch, tmp_path, bundle)

    result = actions.run_self_check("day01", None, "video-0001")

    assert calls == ["SUB-0001"], "必须去重试上次的云端提交"
    assert result["passed"] is True
    assert result["check_status"] == "passed"
    assert result["cloud"]["ok"] is True
    assert result["cloud"]["retry_of_unchanged_self_check"] is True


def test_unchanged_only_retry_failure_is_structured_not_raised(tmp_path, monkeypatch) -> None:
    """重试也失败（比如还是断网）→ 返回结构化结果，不能抛异常把 UI 打爆。"""
    bundle = {
        "unchanged_only": True,
        "previous_submission_ids": ["SUB-0001", "SUB-0002"],
        "message": "这些视频上次已经自查通过，本次不需要重复自查。",
        "deadline": {},
    }

    calls = _patch_self_check_env(monkeypatch, tmp_path, bundle)

    def failing_retry(submission_id: str) -> dict:
        raise RuntimeError("无法连接云端：网络不可达")

    # 必须在 _patch_self_check_env 之后打桩，否则会被它里面的成功桩覆盖。
    monkeypatch.setattr(actions.submission_bus, "retry", failing_retry)

    result = actions.run_self_check("day01", None, "video-0001")

    retries = result.get("cloud_retry_results") or []
    assert [item.get("submission_id") for item in retries] == ["SUB-0001", "SUB-0002"], (
        "多个上次提交要逐个尝试，失败也要逐个记录"
    )
    assert all(item.get("ok") is not True for item in retries), "两个都失败，不能报成功"
    assert result["passed"] is True
    assert result["cloud"]["ok"] is not True
    assert result["cloud"]["error"] == "无法连接云端：网络不可达"
    assert result["cloud"]["retry_of_unchanged_self_check"] is True


def test_unchanged_only_without_previous_ids_still_tells_user(tmp_path, monkeypatch) -> None:
    """没有上次提交号（老版本数据）→ 维持原来的提示，不算成功也不算崩溃。"""
    bundle = {"unchanged_only": True, "previous_submission_ids": [], "message": "无需重复自查"}
    _patch_self_check_env(monkeypatch, tmp_path, bundle)

    with pytest.raises(ValueError) as excinfo:
        actions.run_self_check("day01", None, "video-0001")

    assert "无需重复自查" in str(excinfo.value)
