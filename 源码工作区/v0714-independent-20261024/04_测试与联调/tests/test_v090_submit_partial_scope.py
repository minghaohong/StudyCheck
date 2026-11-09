"""v0.9.0 验收：提交范围按「做了几个就交几个」，不再要求整份课程全部完成。

背景（2026-10-25 用户口径）：
    同学课表不一样，这周要自由安排时间提交。原来代码在三条链路上都要求
    「本学习日所有视频全部完成」才能交，单池模式下等于 192 个视频全做完才允许提交：

    1. ``day_readiness`` 的 ``answers`` / ``watch`` 检查按全部视频统计，
       少一个就 ``ready=False``，桌面端直接拦在「还不能开始自查」；
    2. ``validate_day_submission`` 对没有作业文件的视频报 ``missing_file``，
       对已保存但少填一题的视频报 ``missing_answer``，``_validate_submit_bundle``
       只要看到任何一条就报错；
    3. ``build_learning_audit_scope`` 告诉 Codex「应审核视频数量 = 全部」，
       只做几个的学生必然被当成大面积缺交，卡在自查通过线下。

新口径：
    - 提交范围 = 已保存作业的视频；没做的算「还没开始」，不是缺交、不扣分。
    - 少填几道题不挡提交（只在材料里标「未填写」）。
    - 仍然拦：作业文件损坏、附件丢失/路径越界、观看未达标、一个视频都没做。
    - 自查环节不受影响：没有自查结果 / 自查低于通过线，依然不能提交。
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

from tests.test_v079_learning_flow import isolated  # noqa: E402,F401
from learning import day_submit_store  # noqa: E402
from workflows import submit_review  # noqa: E402

TASK_CONFIG = {
    "homework_fields": [
        {"key": "q1", "label": "题一"},
        {"key": "q2", "label": "题二"},
    ],
    "output_files": {},
    "homework_dir": "homework",
}


def _item(number: int, day_dir: Path, *, watched: bool = True) -> dict:
    # 每个视频有独立作业目录（真实下载目录就是按视频分开的），
    # 否则所有视频会读到同一份 homework JSON，无法区分「做了哪个」。
    task_dir = day_dir / f"video{number}"
    task_dir.mkdir(parents=True, exist_ok=True)
    return {
        "index": number,
        "video_number": number,
        "id": f"video{number}",
        "title": f"视频{number}",
        "url": f"https://www.bilibili.com/video/BV1bk{number:04d}/",
        "day_key": "day01",
        "task_dir": str(task_dir),
        "files": [],
        "asset_files": [],
        "watch_summary": {
            "effective_watch_ratio": 1.0 if watched else 0.2,
            "max_position_ratio": 1.0 if watched else 0.2,
        },
        "completed": watched,
    }


def _write_homework(item: dict, payload: dict) -> None:
    candidates = day_submit_store._homework_json_candidates(item, TASK_CONFIG)
    assert candidates, "item 必须带 task_dir"
    path = candidates[0]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


@pytest.fixture()
def day_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "course" / "day01"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


# ---------------------------------------------------------------- 就绪清单


def test_one_saved_video_is_enough_to_submit(day_dir: Path) -> None:
    """3 个视频只做了 1 个 → 允许提交，其余算「还没开始」。"""
    items = [_item(i, day_dir) for i in range(1, 4)]
    _write_homework(items[0], {"answers": {"q1": "答案一", "q2": "答案二"}})

    result = day_submit_store.day_readiness(items, TASK_CONFIG["homework_fields"], TASK_CONFIG, "day01", {})

    assert result["ready"] is True, [check for check in result["checks"] if not check["passed"]]
    assert result["submitted_video_count"] == 1
    assert result["skipped_video_count"] == 2
    assert result["video_count"] == 3
    scope = next(check for check in result["checks"] if check["code"] == "scope")
    assert scope["passed"] is True
    assert "做几个交几个" in scope["detail"]
    assert "不算缺交" in scope["detail"]


def test_nothing_done_cannot_submit(day_dir: Path) -> None:
    """一个视频都没做 → 没有可提交内容，仍然拦（唯一保留的数量底线）。"""
    items = [_item(i, day_dir) for i in range(1, 3)]

    result = day_submit_store.day_readiness(items, TASK_CONFIG["homework_fields"], TASK_CONFIG, "day01", {})

    assert result["ready"] is False
    assert result["submitted_video_count"] == 0
    scope = next(check for check in result["checks"] if check["code"] == "scope")
    assert scope["passed"] is False
    assert "完成任意 1 个即可提交" in scope["detail"]


def test_partial_answers_do_not_block_submission(day_dir: Path) -> None:
    """已保存但只填了一半题目 → 不影响提交，只在明细里标出。"""
    items = [_item(1, day_dir)]
    _write_homework(items[0], {"answers": {"q1": "只填了第一题"}})

    result = day_submit_store.day_readiness(items, TASK_CONFIG["homework_fields"], TASK_CONFIG, "day01", {})

    assert result["ready"] is True, [check for check in result["checks"] if not check["passed"]]
    answers = next(check for check in result["checks"] if check["code"] == "answers")
    assert answers["passed"] is True
    assert "不挡提交" in answers["detail"]
    assert result["missing_answers"], "少填的题目仍要在明细里可见"


def test_unwatched_saved_video_still_blocks(day_dir: Path) -> None:
    """做了作业但这个视频没看完 → 仍拦（保留「必须真的看」的底线）。"""
    items = [_item(1, day_dir, watched=False)]
    _write_homework(items[0], {"answers": {"q1": "答案一", "q2": "答案二"}})

    result = day_submit_store.day_readiness(items, TASK_CONFIG["homework_fields"], TASK_CONFIG, "day01", {})

    assert result["ready"] is False
    watch = next(check for check in result["checks"] if check["code"] == "watch")
    assert watch["passed"] is False


# ---------------------------------------------------------------- 提交前校验


def test_validate_skips_videos_never_started(day_dir: Path) -> None:
    """没保存过作业的视频不再报 missing_file。"""
    items = [_item(i, day_dir) for i in range(1, 4)]
    _write_homework(items[0], {"answers": {"q1": "答案一", "q2": "答案二"}})

    issues = day_submit_store.validate_day_submission(items, TASK_CONFIG["homework_fields"], TASK_CONFIG, day_key="day01")

    assert issues == [], issues


def test_validate_allows_missing_answers(day_dir: Path) -> None:
    """少填题不再报 missing_answer。"""
    items = [_item(1, day_dir)]
    _write_homework(items[0], {"answers": {"q1": "只填一题"}})

    issues = day_submit_store.validate_day_submission(items, TASK_CONFIG["homework_fields"], TASK_CONFIG, day_key="day01")

    assert issues == [], issues


def test_validate_still_reports_lost_attachment(day_dir: Path) -> None:
    """附件丢失是真错误，仍然要拦。"""
    items = [_item(1, day_dir)]
    _write_homework(
        items[0],
        {
            "answers": {"q1": "答案一", "q2": "答案二"},
            "attachments": {"q1": [{"saved_path": "missing.txt", "file_name": "missing.txt"}]},
        },
    )

    issues = day_submit_store.validate_day_submission(items, TASK_CONFIG["homework_fields"], TASK_CONFIG, day_key="day01")

    assert [issue["code"] for issue in issues] == ["missing_attachment"]


def test_validate_still_reports_broken_json(day_dir: Path) -> None:
    """作业文件损坏读不出 → 仍然报 invalid_file。"""
    items = [_item(1, day_dir)]
    candidates = day_submit_store._homework_json_candidates(items[0], TASK_CONFIG)
    candidates[0].parent.mkdir(parents=True, exist_ok=True)
    candidates[0].write_text("{ 这不是合法 json", encoding="utf-8")

    issues = day_submit_store.validate_day_submission(items, TASK_CONFIG["homework_fields"], TASK_CONFIG, day_key="day01")

    assert [issue["code"] for issue in issues] == ["invalid_file"]


# ---------------------------------------------------------------- 课程级：材料与自查范围


def test_regenerate_requires_at_least_one_video(isolated: dict) -> None:
    """一个视频都没做时，生成提交材料直接给出可执行提示，而不是空材料。"""
    markdown_path = Path(isolated["markdown_path"])

    with pytest.raises(RuntimeError) as error:
        day_submit_store.regenerate_day_submission(markdown_path, "day01")

    assert "至少完成 1 个视频" in str(error.value)


def test_regenerate_reports_submitted_scope(isolated: dict) -> None:
    """提交材料写清「本次提交几个、其余不算缺交」。"""
    markdown_path = Path(isolated["markdown_path"])
    course = day_submit_store._course_for_markdown(markdown_path.resolve())
    task_config = day_submit_store._task_config_for_course(markdown_path.resolve(), course)
    item = next(iter(course.get("items").values()))
    _write_homework(item, {"answers": {"question_1": "电阻限制电流", "question_2": "见图"}})

    bundle = day_submit_store.regenerate_day_submission(markdown_path, "day01")

    assert bundle["submitted_video_count"] == 1
    assert bundle["submitted_video_ids"] == [isolated["video_id"]]
    # 本任务只放开「没做 / 少填」，观看未达标仍属既有底线，这里不把它当成本次断言对象。
    codes = [issue["code"] for issue in bundle["validation_issues"]]
    assert "missing_file" not in codes
    assert "missing_answer" not in codes
    text = Path(bundle["submit_markdown"]).read_text(encoding="utf-8")
    assert "本次提交视频数量：1" in text
    assert "不计入缺交" in text


def test_audit_scope_only_counts_submitted(isolated: dict) -> None:
    """自查范围只认本次提交的视频，并明确「不得计为缺交」。"""
    markdown_path = Path(isolated["markdown_path"]).resolve()

    scope = submit_review.build_learning_audit_scope(markdown_path, "day01", submitted_ids={isolated["video_id"]})

    assert "本次实际提交视频数量：1" in scope
    assert "不得把未提交的视频计为缺交" in scope
    assert "应审核视频数量" not in scope
