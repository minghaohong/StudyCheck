"""多天作业「按天提交」回归测试。

背景：任务 md 用「第一天 / 第二天」这类中文数字标注分天计划时，旧版本只认
``第1天`` / ``Day1``，于是整门课的视频和题目全部落到 day01，学生必须把所有
天数一起做完才能提交。这里把识别、归属、按天校验三条链路一起钉住。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from tests._layout import client_root

APP_ROOT = client_root()
sys.path.insert(0, str(APP_ROOT))

from learning import day_submit_store, homework_field_scope, md_parser, video_items  # noqa: E402
from workflows import task_config_generate  # noqa: E402


MULTI_DAY_MARKDOWN = """# 电路基础

题目清单：解释电阻的作用；画出整流电路

## 第一天

- 观看视频：https://www.bilibili.com/video/BV1aa41111
- 问题：解释电阻的作用

## 第二天

- 观看视频：https://www.bilibili.com/video/BV1bb42222
- 问题：画出整流电路
"""

FIELDS = [
    {"key": "question_1", "label": "解释电阻的作用", "source_text": "解释电阻的作用"},
    {"key": "question_2", "label": "画出整流电路", "source_text": "画出整流电路"},
]


def test_chinese_numeral_day_headings_are_detected() -> None:
    assert video_items.detect_day_from_line("## 第一天")[0] == "day01"
    assert video_items.detect_day_from_line("## 第二天")[0] == "day02"
    assert video_items.detect_day_from_line("## 第三日")[0] == "day03"
    assert video_items.detect_day_from_line("## 第一讲")[0] == "day01"
    assert video_items.detect_day_from_line("## 第十天")[0] == "day10"
    assert video_items.detect_day_from_line("## 第二十三天")[0] == "day23"
    assert video_items.detect_day_from_line("### 【第二天】学习计划")[0] == "day02"


def test_arabic_headings_still_work() -> None:
    assert video_items.detect_day_from_line("## 第1天")[0] == "day01"
    assert video_items.detect_day_from_line("## Day 2")[0] == "day02"
    assert video_items.detect_day_from_line("## DAY2")[0] == "day02"


def test_chinese_numeral_is_not_detected_without_day_unit() -> None:
    # 「一步到位」「第二次作业」不是天标题，不能误判成 day01 / day02
    assert video_items.detect_day_from_line("## 一步到位") is None
    assert video_items.detect_day_from_line("## 第二次作业") is None
    assert video_items.detect_day_from_line("# 电路基础") is None


def test_chinese_number_parsing() -> None:
    assert video_items.chinese_number("一") == 1
    assert video_items.chinese_number("十") == 10
    assert video_items.chinese_number("十一") == 11
    assert video_items.chinese_number("二十") == 20
    assert video_items.chinese_number("二十三") == 23
    assert video_items.chinese_number("两") == 2
    assert video_items.chinese_number("一百") == 100
    assert video_items.chinese_number("3") == 3
    assert video_items.chinese_number("甲") is None


def test_md_parser_groups_videos_by_chinese_day_headings(tmp_path: Path) -> None:
    markdown = tmp_path / "电路基础.md"
    markdown.write_text(MULTI_DAY_MARKDOWN, encoding="utf-8")
    items = md_parser.extract_video_items(markdown)
    assert [item["day_key"] for item in items] == ["day01", "day02"]


def test_day_key_for_text_skips_the_overview_list() -> None:
    # 开头的「题目清单」把两道题都列了一遍，但归属要看各自的学习日小节
    assert video_items.day_key_for_text(MULTI_DAY_MARKDOWN, "解释电阻的作用") == "day01"
    assert video_items.day_key_for_text(MULTI_DAY_MARKDOWN, "画出整流电路") == "day02"
    assert video_items.day_key_for_text(MULTI_DAY_MARKDOWN, "不存在的题目") == ""


def test_fields_are_scoped_with_chinese_day_headings() -> None:
    scope = homework_field_scope.resolve_field_days(MULTI_DAY_MARKDOWN, FIELDS)
    assert [field["key"] for field in homework_field_scope.fields_for_day(FIELDS, "day01", scope)] == ["question_1"]
    assert [field["key"] for field in homework_field_scope.fields_for_day(FIELDS, "day02", scope)] == ["question_2"]


def test_declared_day_key_wins_over_text_matching() -> None:
    fields = [{"key": "question_1", "label": "解释电阻的作用", "source_text": "解释电阻的作用", "day_key": "day05"}]
    scope = homework_field_scope.resolve_field_days(MULTI_DAY_MARKDOWN, fields)
    assert scope["question_1"] == {"day05"}


def test_scope_cache_is_keyed_by_default_day(tmp_path: Path) -> None:
    markdown = tmp_path / "cache.md"
    markdown.write_text("# 课程\n- 问题：通用提问\n## 第1天\n- 问题：通用提问\n", encoding="utf-8")
    fields = [{"key": "q", "label": "通用提问", "source_text": "通用提问"}]
    first = homework_field_scope.resolve_field_days_cached(markdown, fields, "day01")
    second = homework_field_scope.resolve_field_days_cached(markdown, fields, "day02")
    assert first == second  # 都命中学习日小节，结果一致
    assert first["q"] == {"day01"}


def _build_day_item(root: Path, day_dir: str, day_key: str, answers: dict[str, str]) -> dict:
    task_dir = root / day_dir / "Video001_测试视频"
    homework_dir = task_dir / "homework"
    homework_dir.mkdir(parents=True, exist_ok=True)
    (homework_dir / "student_work.json").write_text(
        json.dumps({"answers": answers}, ensure_ascii=False), encoding="utf-8"
    )
    return {
        "day_key": day_key,
        "video_number": 1,
        "title": f"测试视频-{day_dir}",
        "task_dir": str(task_dir),
        "active": True,
        "watch_summary": {"effective_watch_ratio": 0.98, "max_position_ratio": 0.99},
    }


def test_day_can_be_submitted_before_other_days_are_finished(tmp_path: Path) -> None:
    """核心回归：第 1 天做完就能交，不需要第 2 天的答案。"""
    day01_item = _build_day_item(tmp_path, "Day01", "day01", {"question_1": "电阻限制电流"})
    task_config = {"homework_fields": FIELDS, "course_title": "电路基础"}
    scope = homework_field_scope.resolve_field_days(MULTI_DAY_MARKDOWN, FIELDS)

    issues = day_submit_store.validate_day_submission(
        [day01_item], FIELDS, task_config, day_key="day01", field_days=scope
    )
    assert issues == []

    readiness = day_submit_store.day_readiness([day01_item], FIELDS, task_config, "day01", scope)
    assert readiness["ready"] is True
    assert readiness["required_field_count"] == 1
    assert readiness["course_field_count"] == 2
    assert readiness["generic_field_count"] == 0


def test_unrelated_day_questions_do_not_block_submission(tmp_path: Path) -> None:
    """第 2 天的题没写，也不该拦住第 1 天。"""
    day01_item = _build_day_item(tmp_path, "Day01", "day01", {"question_1": "电阻限制电流", "question_2": ""})
    task_config = {"homework_fields": FIELDS, "course_title": "电路基础"}
    scope = homework_field_scope.resolve_field_days(MULTI_DAY_MARKDOWN, FIELDS)
    issues = day_submit_store.validate_day_submission(
        [day01_item], FIELDS, task_config, day_key="day01", field_days=scope
    )
    assert [issue["code"] for issue in issues] == []


def test_generic_fields_are_reported_instead_of_silently_blocking(tmp_path: Path) -> None:
    day01_item = _build_day_item(tmp_path, "Day01", "day01", {"question_1": "电阻限制电流"})
    generic_field = {"key": "question_3", "label": "画出时间轴", "source_text": "md 里根本没有这句话"}
    fields = FIELDS + [generic_field]
    scope = homework_field_scope.resolve_field_days(MULTI_DAY_MARKDOWN, fields)
    assert homework_field_scope.generic_fields(fields, scope) == [generic_field]
    task_config = {"homework_fields": fields, "course_title": "电路基础"}
    readiness = day_submit_store.day_readiness([day01_item], fields, task_config, "day01", scope)
    # 无法归属的题目确实要在每一天填写，但必须明确告诉学生，而不是静默地把人卡住
    assert readiness["generic_field_count"] == 1
    assert readiness["generic_labels"] == ["画出时间轴"]
    answers_check = next(check for check in readiness["checks"] if check["code"] == "answers")
    assert "全课程通用题目" in answers_check["detail"]


def test_task_config_fields_carry_explicit_day_key() -> None:
    normalized = task_config_generate._normalize_homework_fields(
        [
            {"key": "q1", "label": "解释电阻的作用", "source_text": "解释电阻的作用"},
            {"key": "q2", "label": "画出整流电路", "source_text": "画出整流电路"},
        ],
        MULTI_DAY_MARKDOWN,
    )
    assert [(item["key"], item.get("day_key")) for item in normalized] == [
        ("question_q1", "day01"),
        ("question_q2", "day02"),
    ]


def test_declared_day_key_survives_task_config_normalization() -> None:
    normalized = task_config_generate._normalize_homework_fields(
        [{"key": "q1", "label": "解释电阻的作用", "source_text": "解释电阻的作用", "day_key": "第3天"}],
        MULTI_DAY_MARKDOWN,
    )
    assert normalized[0]["day_key"] == "day03"


def test_normalized_fields_resolve_without_reparsing() -> None:
    """生成期写入 day_key 后，即使原文匹配不上也能按天归属。"""
    normalized = task_config_generate._normalize_homework_fields(
        [{"key": "q1", "label": "解释电阻的作用", "source_text": "解释电阻的作用"}],
        MULTI_DAY_MARKDOWN,
    )
    scope = homework_field_scope.resolve_field_days("", normalized)
    assert scope == {"question_q1": {"day01"}}
