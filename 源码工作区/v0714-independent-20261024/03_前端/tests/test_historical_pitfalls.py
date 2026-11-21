# -*- coding: utf-8 -*-
"""历史坑回访（知识库 PIT/问题集 → 全自动守门用例）。

来源：`D:\\Dev\\AI-KB\\20_项目\\StudyCheck\\23_踩坑.md`（PIT-001~018）与
`29_全量问题集.md`（A~F 组）。目的不是再测一遍新功能，而是把**已经踩过的坑**
钉成用例：同样的输入、同样的触发条件，今天必须仍然是对的。

本文件覆盖的坑（其余坑已由既有用例守着，清单见
`04_测试与联调/历史问题回归矩阵_20261119.md`）：

* C1/C2/C3：缺文件/改名导致模块 import 就崩 → 全量模块导入冒烟
* B1/PIT-002：课程册导入默认走本地解析，不再阻塞 300 秒
* B7：`_load_cached_config_sanitized` 曾自调用死循环 → 无缓存时抛错而非递归
* A1/PIT-001：41 秒卡被 1200 秒作答窗口常量当门槛 → 门槛必须等于片长
* F2：明文口令脚本不得进 Git（只在 .gitignore 里不算，要确认真的没跟踪）
"""
from __future__ import annotations

import base64
import importlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[1]
if str(FRONTEND) not in sys.path:
    sys.path.insert(0, str(FRONTEND))

# 顶层就被排除的目录：测试自身、浏览器端静态资源、随包运行时、依赖目录。
_SKIP_DIRS = {"tests", "web_ui_probe", "system", "node_modules", "__pycache__", ".pytest_tmp", "fixtures", "build", "dist"}
# 这两个是"一 import 就开跑"的学生端模拟脚本（本该有 __main__ 守卫），
# 不属于产品模块；它们的存在本身由下面的断言显式记录，避免以后又混进来。
_IMPORT_SIDE_EFFECT_SCRIPTS = {"tools.student_e2e_sim", "tools.student_submit_sim"}


def _project_modules() -> list[str]:
    modules: list[str] = []
    for path in sorted(FRONTEND.rglob("*.py")):
        rel = path.relative_to(FRONTEND)
        if any(part in _SKIP_DIRS or part.startswith(".") for part in rel.parts[:-1]):
            continue
        if path.name.startswith("test_"):
            continue
        module = ".".join(rel.with_suffix("").parts)
        if module.endswith(".__init__"):
            module = module[: -len(".__init__")]
        modules.append(module)
    return modules


def test_every_production_module_can_be_imported() -> None:
    """C1/C2/C3 回访：任何产品模块缺依赖/缺文件都不能到运行时才炸。"""
    modules = _project_modules()
    assert len(modules) > 100, f"模块清单异常，只扫到 {len(modules)} 个"

    failures: list[str] = []
    for module in modules:
        if module in _IMPORT_SIDE_EFFECT_SCRIPTS:
            continue
        try:
            importlib.import_module(module)
        except BaseException as exc:  # noqa: BLE001 - 收集后统一报，避免只看到第一个
            failures.append(f"{module}: {type(exc).__name__}: {exc}")
    assert not failures, "以下模块无法导入：\n" + "\n".join(failures)


def _archive_markdown(cards: int = 6) -> str:
    lines = ["# 课程册｜逐集学习作业", ""]
    for index in range(1, cards + 1):
        lines += [
            f"L{index:03d} / 第{index}课 示例标题",
            f"https://www.bilibili.com/video/BV1sqNb6TEss/?p={index}",
            "1. 写出本集的关键操作",
            f"作业1｜完成第{index}课的练习",
            "",
        ]
    return "\n".join(lines)


def test_course_archive_import_does_not_call_codex(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """B1/PIT-002 回访：课程册默认本地解析，不能再去等 Codex（学生端会显示卡死）。"""
    from workflows import runtime_context, task_config_generate

    markdown = tmp_path / "book.md"
    markdown.write_text(_archive_markdown(), encoding="utf-8")
    monkeypatch.setattr(runtime_context, "LEARNING_TASK_CONFIG_DIR", tmp_path / "cfg")
    monkeypatch.setattr(task_config_generate.runtime_context, "REPORTS_DIR", tmp_path / "reports")
    monkeypatch.delenv("STUDYCHECK_ARCHIVE_CODEX", raising=False)

    def _boom(*_args, **_kwargs):
        raise AssertionError("课程册默认路径不该调用 Codex")

    monkeypatch.setattr(task_config_generate, "_generate_archive_with_codex", _boom)
    monkeypatch.setattr(task_config_generate, "generate_with_codex", _boom)

    config = task_config_generate.ensure_task_config(markdown, prefer_codex=True)

    assert config["video_tasks"], "课程册必须拆出视频任务"
    warnings = " ".join(str(item) for item in config.get("parse_warnings") or [])
    assert "本地解析" in warnings, warnings


def test_cached_config_loader_raises_instead_of_recursing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """B7 回访：`_load_cached_config_sanitized` 曾自己调自己（RecursionError）。"""
    from workflows import runtime_context, task_config_generate

    markdown = tmp_path / "lesson.md"
    markdown.write_text("# 课\n", encoding="utf-8")
    monkeypatch.setattr(runtime_context, "LEARNING_TASK_CONFIG_DIR", tmp_path / "no_cfg")

    with pytest.raises(FileNotFoundError):
        task_config_generate._load_cached_config_sanitized(markdown)


def test_short_card_keeps_its_own_threshold(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A1/PIT-001 回访：41 秒卡的观看门槛必须是 41 秒，不是 20 分钟（1200 秒）。"""
    from workflows import runtime_context, task_config_generate

    block = {
        "schema": "STUDYCHECK_EVAL_V1", "task_id": "T001",
        "video_duration_seconds": 41, "watch_required_seconds": 41,
        "answer_window_minutes": 20, "total": 10,
        "questions": [{"id": "Q1", "question": "写一步操作", "points": 10,
                       "reference_answer": "复述一步", "rubric": [{"point": "准确", "score": 10}]}],
    }
    encoded = base64.urlsafe_b64encode(json.dumps(block, ensure_ascii=False).encode()).decode().rstrip("=")
    markdown = tmp_path / "short.md"
    markdown.write_text(
        "# 41 秒卡\n\n## 逐集任务\n\n### Day01｜第 1 天\n\n"
        "- P001 短片｜00:00:41｜https://www.bilibili.com/video/BV1tDsgzxECr/\n"
        "  - 题目：写一步操作\n"
        f"<!--STUDYCHECK_EVAL_V1:{encoded}-->\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(runtime_context, "LEARNING_TASK_CONFIG_DIR", tmp_path / "cfg")

    config = task_config_generate.generate_local_config(markdown)

    assert config and config["video_tasks"], "本地解析必须给出视频任务"
    task = config["video_tasks"][0]
    assert task["watch_required_seconds"] == 41, task
    assert task["video_duration_seconds"] == 41, task
    # 作答窗口是"看完后答题的时间"，只能单独记，绝不能被当成观看门槛
    assert task["answer_window_minutes"] == 20, task
    assert task["watch_required_seconds"] != task["answer_window_minutes"] * 60


def test_secret_script_is_not_tracked() -> None:
    """F2 回访：带明文口令的脚本只能留在 .gitignore，不能被 Git 跟踪。"""
    repo = FRONTEND.parents[1]
    target = "create_aiyu_account.py"
    try:
        result = subprocess.run(
            ["git", "ls-files", "--error-unmatch", target],
            cwd=repo, capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:  # 没有 git 的环境跳过，不假失败
        pytest.skip(f"无法调用 git：{exc}")
    if result.returncode not in (0, 1, 128):
        pytest.skip(f"git 返回异常状态 {result.returncode}: {result.stderr[:120]}")
    if result.returncode == 128:
        pytest.skip("当前目录不是 git 仓库")
    assert result.returncode == 1, f"{target} 已被 Git 跟踪，明文口令泄露在版本历史里"


def test_grading_block_dict_rubric_is_flattened_not_printed_raw() -> None:
    """E3 回访：评分标准不能把 Python 字面量原样喂给判分模型。

    旧评分块写成 `{"criterion": ..., "points": N}`，`str(dict)` 会给出
    `{'criterion': '...', 'points': 5}`，模型读不懂字段含义，rubric 形同虚设。
    """
    from workflows import submit_review

    flat = submit_review._rubric_lines_from_payload(
        {"rubric": [{"criterion": "操作准确", "points": 10}, "能复述一步"]}
    )
    assert flat == ["操作准确 10 分", "能复述一步"], flat
    assert not any("{" in line for line in flat), flat

    per_question = submit_review._rubric_lines_from_payload({
        "questions": [{
            "kind": "题1", "points": 10,
            "rubric": [{"criterion": "准确", "points": 6}, {"point": "完整", "score": 4}],
        }]
    })
    assert per_question == ["题110 分：准确 6 分；完整 4 分"], per_question
    assert "None" not in per_question[0], per_question


def test_client_runtime_dependencies_are_importable() -> None:
    """运行时依赖必须在跑用例前就装齐，缺了要立刻红在"环境"上。

    2026-11-19 实测：`imageio_ffmpeg` / `requests` 缺失时，抖音下载引擎 18 条
    用例里 7 条失败，报的是「下载组件异常，已尝试切换备用引擎」。这种红会被
    当成"业务老问题"忽略，实际只是 venv 少包。所以单独钉一条：谁缺了，这里
    第一时间说清楚缺什么、装哪里（`03_前端/requirements.txt`）。
    """
    import importlib

    missing = []
    for name in ("requests", "imageio_ffmpeg"):
        try:
            importlib.import_module(name)
        except ImportError:
            missing.append(name)
    assert not missing, (
        "客户端运行时依赖缺失：" + "、".join(missing)
        + "；请执行 python -m pip install -r 03_前端/requirements.txt"
    )
