"""回归：逐集作业 MD 的形态识别、观看门槛与模型/本地一致性（2026-11-09）。

覆盖的四个真实故障：
1. 逐集 MD 没有「作业填写项」章节时被误判成 ``course_archive`` →
   ``archive_cards=0``、``homework_fields=0``，学生每集答题窗口是空的；
2. 逐集任务的观看门槛缺失 → 云端统一 1200 秒规则生效，3 分钟的短片也要看 20 分钟；
3. ``_load_cached_config_sanitized`` 自调用导致无限递归，没缓存时导入直接崩；
4. 模型解析与本地解析可能把题挂到别的集上，没有任何对账。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from desktop.playback_controller import resolve_required_seconds  # noqa: E402
from learning import md_parser  # noqa: E402
from workflows import task_config_generate as config_mod  # noqa: E402

SAMPLE = """# 测试学员｜个人课程逐集学习作业

## 先看这里

- 每一集就是一份独立作业，交一集也算。

## 逐集任务

### Day01｜第 1 段建议

- P048 流程控制语句-02-if的第一种格式｜00:18:57｜https://www.bilibili.com/video/BV1Xa4y1k7LU/?p=48
  - 题目：写一个单分支 if，读入液位，低于 20 时输出补水警告。
  - 学生作答（正式作答以软件内的本集答题窗口为准；这里可写草稿）：
<!--STUDYCHECK_EVAL_V1:eyJ0YXNrX2lkIjoiVDAwMSIsIndhdGNoX3JlcXVpcmVkX3NlY29uZHMiOjExMzcsInZpZGVvX2R1cmF0aW9uX3NlY29uZHMiOjExMzcsInRvdGFsIjoxMH0=-->
- P058 流程控制语句-12-vc当中for循环的书写方式｜00:03:29｜https://www.bilibili.com/video/BV1Xa4y1k7LU/?p=58
  - 题目：把 for 里声明变量的写法改成兼容旧 VC 的写法。
  - 学生作答（正式作答以软件内的本集答题窗口为准；这里可写草稿）：
<!--STUDYCHECK_EVAL_V1:eyJ0YXNrX2lkIjoiVDAwMiIsIndhdGNoX3JlcXVpcmVkX3NlY29uZHMiOjIwOSwidmlkZW9fZHVyYXRpb25fc2Vjb25kcyI6MjA5LCJ0b3RhbCI6MTB9-->
"""


@pytest.fixture()
def sample_md(tmp_path: Path) -> Path:
    path = tmp_path / "sample_episode.md"
    path.write_text(SAMPLE, encoding="utf-8")
    return path


def test_episode_markdown_is_not_course_archive(sample_md: Path) -> None:
    analysis = md_parser.analyze_markdown_structure(sample_md)
    assert analysis["kind"] == "single_card"
    assert analysis["episode_card_count"] == 2
    assert analysis["video_count"] == 2


def test_local_config_binds_question_and_real_duration(sample_md: Path) -> None:
    config = config_mod.generate_local_config(sample_md)
    assert config is not None
    tasks = config["video_tasks"]
    assert [task["video_number"] for task in tasks] == [1, 2]
    assert tasks[0]["video_duration_seconds"] == 1137
    assert tasks[0]["watch_required_seconds"] == 1137
    assert tasks[1]["video_duration_seconds"] == 209
    assert tasks[1]["watch_required_seconds"] == 209
    assert tasks[1]["task_tier"] == "medium"

    fields = config["homework_fields"]
    assert len(fields) == 2
    assert {field["video_url"] for field in fields} == {task["url"] for task in tasks}


def test_short_episode_gate_uses_actual_duration_not_global_rule(sample_md: Path) -> None:
    config = config_mod.generate_local_config(sample_md)
    short = config["video_tasks"][1]
    required, declared, source = resolve_required_seconds(short, {"min_learning_seconds": 1200})
    assert required == 209
    assert declared == 209
    assert source == "declared"  # 取自卡内声明时长，未被 1200 秒云端规则抬高


def test_compare_configs_flags_url_mismatch(sample_md: Path) -> None:
    local = config_mod.generate_local_config(sample_md)
    assert local is not None
    model = {
        "video_tasks": [
            {"url": "https://www.bilibili.com/video/BV1Xa4y1k7LU/?p=58", "video_duration_seconds": 209},
            {"url": "https://www.bilibili.com/video/BV1Xa4y1k7LU/?p=48", "video_duration_seconds": 1137},
        ],
        "homework_fields": [],
    }
    problems = config_mod.compare_task_configs(model, local)
    assert problems and "顺序或数量" in problems[0]


def test_compare_configs_flags_question_bound_to_wrong_episode(sample_md: Path) -> None:
    local = config_mod.generate_local_config(sample_md)
    assert local is not None
    model = {
        "video_tasks": [dict(task) for task in local["video_tasks"]],
        "homework_fields": [
            {"key": "T001_q1", "video_url": "https://www.bilibili.com/video/BV1Xa4y1k7LU/?p=58"}
        ],
    }
    problems = config_mod.compare_task_configs(model, local)
    assert any("题目未挂到对应分集" in item for item in problems)


def test_compare_configs_accepts_identical_catalogs(sample_md: Path) -> None:
    local = config_mod.generate_local_config(sample_md)
    assert local is not None
    assert config_mod.compare_task_configs(local, local) == []
