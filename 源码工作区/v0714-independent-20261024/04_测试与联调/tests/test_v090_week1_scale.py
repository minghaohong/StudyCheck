"""v0.9.0 真实规模验证：单池 133 个视频里只做 1 个，仍然可以提交。

为什么单独做一次：单元测试用的是 1-3 个视频的小课程，跑得通不代表真实课程册
（第 1 周 133 个视频全部归到 day01）也能跑通。这一层专门验证「量大了以后」

  * 就绪清单只统计已做的视频，未做的不算待办、不算缺交；
  * 就绪判定不会因为 133 个视频而变慢到不可用（逐个读作业 JSON 是 O(已做)）；
  * 提交前校验不会因为 132 个视频"没开始"而报一堆 missing_file。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from learning import day_submit_store  # noqa: E402

VIDEO_COUNT = 133
TASK_CONFIG = {
    "homework_fields": [
        {"key": "q1", "label": "看懂"},
        {"key": "q2", "label": "分清"},
    ],
    "output_files": {},
    "homework_dir": "homework",
}


def _item(number: int, root: Path) -> dict:
    task_dir = root / f"video{number:03d}"
    task_dir.mkdir(parents=True, exist_ok=True)
    return {
        "id": f"vid{number:03d}",
        "index": number,
        "video_number": number,
        "title": f"第 {number} 条视频",
        "url": f"https://www.bilibili.com/video/BV{number:07d}/",
        "day_key": "day01",
        "task_dir": str(task_dir),
        "files": [],
        "asset_files": [],
        "watch_summary": {"effective_watch_ratio": 1.0, "max_position_ratio": 1.0},
        "completed": True,
    }


@pytest.fixture()
def pool(tmp_path: Path) -> list[dict]:
    root = tmp_path / "course" / "day01"
    root.mkdir(parents=True, exist_ok=True)
    return [_item(number, root) for number in range(1, VIDEO_COUNT + 1)]


def _write_homework(item: dict, answers: dict[str, str]) -> None:
    candidates = day_submit_store._homework_json_candidates(item, TASK_CONFIG)
    path = candidates[0]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"answers": answers}, ensure_ascii=False), encoding="utf-8")


def test_one_done_out_of_133_is_ready(pool: list[dict]) -> None:
    """做了 1 个、还剩 132 个没开始 → 依然可以提交。"""
    _write_homework(pool[0], {"q1": "只看了一集", "q2": "分清了两处"})

    started = time.perf_counter()
    result = day_submit_store.day_readiness(
        pool, TASK_CONFIG["homework_fields"], TASK_CONFIG, "day01", {}
    )
    elapsed = time.perf_counter() - started

    assert result["ready"] is True, [check for check in result["checks"] if not check["passed"]]
    assert result["video_count"] == VIDEO_COUNT
    assert result["submitted_video_count"] == 1
    assert result["skipped_video_count"] == VIDEO_COUNT - 1
    # 只遍历已做的视频，不该随总量线性变慢（留足机器差异余量）
    assert elapsed < 2.0, f"就绪判定耗时 {elapsed:.2f}s，真实规模下过慢"
    print(f"\n133 个视频、只做 1 个：就绪判定耗时 {elapsed * 1000:.1f} ms")


def test_validate_does_not_report_132_missing(pool: list[dict]) -> None:
    """132 个没开始的视频不再各报一条 missing_file。"""
    _write_homework(pool[0], {"q1": "答一", "q2": "答二"})

    issues = day_submit_store.validate_day_submission(
        pool, TASK_CONFIG["homework_fields"], TASK_CONFIG, day_key="day01"
    )

    assert issues == [], issues[:5]


def test_half_filled_video_still_submittable_at_scale(pool: list[dict]) -> None:
    """真实规模下少填一道题也不挡提交。"""
    _write_homework(pool[0], {"q1": "只填了第一题"})

    result = day_submit_store.day_readiness(
        pool, TASK_CONFIG["homework_fields"], TASK_CONFIG, "day01", {}
    )
    issues = day_submit_store.validate_day_submission(
        pool, TASK_CONFIG["homework_fields"], TASK_CONFIG, day_key="day01"
    )

    assert result["ready"] is True
    assert issues == []
