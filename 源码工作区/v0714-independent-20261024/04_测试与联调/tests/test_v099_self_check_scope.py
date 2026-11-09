"""v0.9.9 自查只审本次改动，不翻旧账（客户端）。

真实反馈（CvBN 2026-10-28）：
    任务一自查通过后，交任务二时自查把任务一的旧答案又拉进来重判，
    已经通过的内容被判不合格；他为了绕过它删附件、放大图片才通过。
    核心诉求：不要做到第 10 个任务时把前面 9 个全翻出来打旧账。

口径（对应《方向纠正与验收方案》P0 第一条）：
* 上次已通过、之后**一个字都没改**的视频 → 不再进入自查；
* 改过答案或附件 → 指纹变化，照常重新核验；
* 失败不写「已通过」标记，所以失败的任务下次一定还会查；
* 同一天里全部都没改动 → 明确告知「无需重复自查」，而不是报错或重判。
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


@pytest.fixture(autouse=True)
def _isolate_state_dir(tmp_path, monkeypatch):
    """状态文件写到真实数据目录会污染本机，测试里必须隔离。"""
    monkeypatch.setattr(day_submit_store.path_context, "DATA_DIR", tmp_path / "data")


def _item(tmp_path: Path, name: str, answer: str, *, attachments: dict | None = None) -> dict:
    task_dir = tmp_path / name
    homework = task_dir / "homework"
    homework.mkdir(parents=True, exist_ok=True)
    (homework / "student_work.json").write_text(
        json.dumps(
            {
                "answers": {"q1": answer},
                "attachments": attachments or {},
                "homework_fields": [{"key": "q1", "label": "第一题"}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return {
        "task_dir": str(task_dir),
        "url": f"https://example.com/{name}",
        "title": name,
        "day_key": "day01",
    }


def test_saved_homework_is_submitted_by_default(tmp_path: Path) -> None:
    """没打开跳过开关时行为不变：保存了就要交。"""
    first = _item(tmp_path, "Video001", "第一题答案")
    second = _item(tmp_path, "Video002", "第二题答案")

    submitted = day_submit_store._submitted_items([first, second], {})

    assert submitted == [first, second]


def test_passed_and_unchanged_is_skipped(tmp_path: Path) -> None:
    first = _item(tmp_path, "Video001", "第一题答案")
    second = _item(tmp_path, "Video002", "第二题答案")
    assert day_submit_store.mark_self_check_passed(first, {}) is True

    submitted = day_submit_store._submitted_items(
        [first, second], {}, skip_unchanged_passed=True
    )

    assert submitted == [second], "已通过且没改的视频不该再被拉进来重判"


def test_edited_after_pass_is_checked_again(tmp_path: Path) -> None:
    first = _item(tmp_path, "Video001", "第一题答案")
    assert day_submit_store.mark_self_check_passed(first, {}) is True

    _item(tmp_path, "Video001", "第一题答案，改两个字")

    submitted = day_submit_store._submitted_items(
        [first], {}, skip_unchanged_passed=True
    )
    assert submitted == [first], "内容变了就必须重查，不能拿旧通过记录混过去"


def test_attachment_change_is_also_detected(tmp_path: Path) -> None:
    first = _item(
        tmp_path,
        "Video001",
        "第一题答案",
        attachments={"q1": [{"file_name": "答案.png", "size": 1024, "saved_path": "/old/a.png"}]},
    )
    assert day_submit_store.mark_self_check_passed(first, {}) is True

    # 同一张图原样重加：文件名、大小一致，只是绝对路径变了 → 不该重判。
    first = _item(
        tmp_path,
        "Video001",
        "第一题答案",
        attachments={"q1": [{"file_name": "答案.png", "size": 1024, "saved_path": "/new/a.png"}]},
    )
    assert day_submit_store._submitted_items([first], {}, skip_unchanged_passed=True) == []

    # 换了一张图（大小不同）→ 必须重查。
    first = _item(
        tmp_path,
        "Video001",
        "第一题答案",
        attachments={"q1": [{"file_name": "答案2.png", "size": 4096, "saved_path": "/new/b.png"}]},
    )
    assert day_submit_store._submitted_items([first], {}, skip_unchanged_passed=True) == [first]


def test_failure_does_not_mark_passed(tmp_path: Path) -> None:
    """没调用 mark 就等于没通过：失败的任务下次一定还会被查。"""
    first = _item(tmp_path, "Video001", "第一题答案")

    assert day_submit_store._passed_and_unchanged(first, {}) is False
    assert day_submit_store._submitted_items([first], {}, skip_unchanged_passed=True) == [first]


def test_no_marker_file_keeps_old_behaviour(tmp_path: Path) -> None:
    """老版本装的客户端没有状态文件，升级后第一次提交不能被误跳过。"""
    first = _item(tmp_path, "Video001", "第一题答案")

    assert day_submit_store._passed_and_unchanged(first, {}) is False
    assert day_submit_store._submitted_items([first], {}, skip_unchanged_passed=True) == [first]
    assert day_submit_store._self_check_state_path(first, {}) is not None
    assert not day_submit_store._self_check_state_path(first, {}).exists()


def test_state_file_is_not_written_into_homework_dir(tmp_path: Path) -> None:
    """状态文件不能落进作业目录：那会被打包进 Codex 的输入索引。"""
    first = _item(tmp_path, "Video001", "第一题答案")
    assert day_submit_store.mark_self_check_passed(first, {}) is True

    homework_dir = Path(first["task_dir"]) / "homework"
    assert not (homework_dir / day_submit_store.SELF_CHECK_STATE_FILENAME).exists()
    assert not list(homework_dir.glob("*self_check*"))
    assert day_submit_store._self_check_state_path(first, {}).exists()
