"""v0.9.2 分单元课册：跨机器解析一致 + 每单元都能「做几个交几个」。

背景：同一份课册 md 在不同学生机器上解析结果不一样，有的机器会把整册并成一个
作业，于是学生必须一次做完 133 个视频、292 道题才能提交。根因有两个：

1. md 在「写文件 - 记事本另存 - 微信/QQ 转发 - 邮件下载」之间转一圈，行尾从
   ``\\r\\n`` 变成 ``\\r\\r\\n``，按行解析的正则因此大面积失配；
2. 课程册判定把「册子里有一个 ## 作业 小标题」当成单卡任务，整册被并成一份作业。

这一层用**真实课册文件**验证：换行怎么变，解析结果都一致；并且任一提交单元里
只做 1 个视频就能提交。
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

from learning import day_submit_store, md_parser  # noqa: E402
from workflows import task_config_generate  # noqa: E402

SOURCE = Path(
    r"C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\outputs"
    r"\Codex课程完整实施手册_V11_第1周_自由安排_分单元_20261026.md"
)

EXPECTED_CARDS = 133
EXPECTED_DAYS = 7
MAX_VIDEOS_PER_DAY = 21


pytestmark = pytest.mark.skipif(
    not SOURCE.is_file(), reason="分单元课册不在本机（outputs 目录）"
)


def test_course_book_is_always_parsed_as_archive() -> None:
    """课册必须判成 course_archive，绝不能退回 single_card。"""
    analysis = md_parser.analyze_markdown_structure(SOURCE)
    assert analysis["kind"] == "course_archive", analysis["kind"]


@pytest.mark.parametrize(
    "variant",
    ["lf", "crlf", "double_cr_lf", "cr_only", "bom_crlf"],
)
def test_parse_result_is_stable_across_newline_styles(variant: str, tmp_path: Path) -> None:
    """换行写法怎么变，卡片数 / 题数 / 学习日划分都不能变。"""
    raw = SOURCE.read_bytes()
    text = raw.decode("utf-8-sig").replace("\r\r\n", "\n").replace("\r\n", "\n").replace("\r", "\n")
    if variant == "lf":
        data = text.encode("utf-8")
    elif variant == "crlf":
        data = text.replace("\n", "\r\n").encode("utf-8")
    elif variant == "double_cr_lf":
        # 微信/记事本转一圈后最常见的坏行尾
        data = text.replace("\n", "\r\r\n").encode("utf-8")
    elif variant == "cr_only":
        data = text.replace("\n", "\r").encode("utf-8")
    else:
        data = b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode("utf-8")

    path = tmp_path / f"{variant}.md"
    path.write_bytes(data)

    analysis = md_parser.analyze_markdown_structure(path)
    cards = md_parser.extract_archive_cards(path)
    days = {card["day_key"] for card in cards}

    assert analysis["kind"] == "course_archive", f"{variant}: {analysis['kind']}"
    assert len(cards) == EXPECTED_CARDS, f"{variant}: 卡片 {len(cards)}"
    assert len(days) == EXPECTED_DAYS, f"{variant}: 学习日 {sorted(days)}"
    assert sum(len(c["questions"]) for c in cards) == 292, variant


def test_every_unit_has_a_manageable_video_count() -> None:
    """任何一个提交单元都不能大到「必须一次做完」。"""
    config = task_config_generate.generate_catalog_config(SOURCE)
    per_day: dict[str, int] = {}
    for task in config["video_tasks"]:
        per_day[task["day_key"]] = per_day.get(task["day_key"], 0) + 1
    assert len(per_day) == EXPECTED_DAYS, per_day
    assert max(per_day.values()) <= MAX_VIDEOS_PER_DAY, per_day
    assert sum(per_day.values()) == EXPECTED_CARDS, per_day


def _day_items(config: dict, day_key: str, root: Path) -> list[dict]:
    items = []
    for number, task in enumerate(
        [t for t in config["video_tasks"] if t["day_key"] == day_key], start=1
    ):
        task_dir = root / f"video{number:03d}"
        task_dir.mkdir(parents=True, exist_ok=True)
        items.append(
            {
                "id": task.get("task_id") or f"vid{number:03d}",
                "index": number,
                "video_number": number,
                "title": task.get("title") or f"第 {number} 条视频",
                "url": task.get("url") or "",
                "day_key": day_key,
                "task_dir": str(task_dir),
                "files": [],
                "asset_files": [],
                "watch_summary": {"effective_watch_ratio": 1.0, "max_position_ratio": 1.0},
                "completed": True,
            }
        )
    return items


def test_one_done_in_each_unit_is_ready(tmp_path: Path) -> None:
    """每个单元只做 1 个视频，也都能提交（抽样 day01 / day04 / day07）。"""
    config = task_config_generate.generate_catalog_config(SOURCE)
    fields = config["homework_fields"]
    task_config = {
        "homework_fields": fields,
        "output_files": config.get("output_files") or {},
        "homework_dir": config.get("homework_dir") or "homework",
    }

    for day_key in ("day01", "day04", "day07"):
        root = tmp_path / day_key
        items = _day_items(config, day_key, root)
        assert items, day_key
        # 只做第一个视频
        first_fields = [f for f in fields if f.get("video_url") == items[0]["url"]] or fields[:2]
        answers = {f["key"]: f"答：{f.get('label') or '已看'}" for f in first_fields[:2]}
        candidates = day_submit_store._homework_json_candidates(items[0], task_config)
        candidates[0].parent.mkdir(parents=True, exist_ok=True)
        candidates[0].write_text(
            json.dumps({"answers": answers}, ensure_ascii=False), encoding="utf-8"
        )

        readiness = day_submit_store.day_readiness(items, fields, task_config, day_key, {})
        assert readiness["ready"] is True, [
            check for check in readiness["checks"] if not check["passed"]
        ]
        assert readiness["submitted_video_count"] == 1, readiness
        assert readiness["skipped_video_count"] == len(items) - 1, readiness

        issues = day_submit_store.validate_day_submission(
            items, fields, task_config, day_key=day_key
        )
        assert issues == [], issues[:5]
