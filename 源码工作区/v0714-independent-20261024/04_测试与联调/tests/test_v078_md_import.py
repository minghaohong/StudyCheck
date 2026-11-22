"""v0.7.8 md 导入修复回归：模型 404 回退、结构校验、课程册拆分、单卡不退化。

所有用例都在 tmp 隔离目录里跑（monkeypatch 把 user_data / downloads / reports
指到 tmp），不会写入本机真实 user_data。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from learning import md_parser  # noqa: E402
from services import codex_service, video_service  # noqa: E402
from storage import path_context  # noqa: E402
from workflows import import_md, runtime_context, task_config_generate  # noqa: E402
import workflows.course_view as course_view  # noqa: E402

V8_PATH = Path(r"C:\Users\hong2\.copilot\免费课源核验与逐视频作业册_V8_2026-10-21.md")
BROKEN_MODEL = "gpt-5.6-luna"
MODEL_404_TEXT = f'404 Not Found: Model "{BROKEN_MODEL}" is not available for this group'

SINGLE_CARD_MD = """# 第1天 电阻练习

## 学习目标
理解电阻作用。

## 学习材料
https://www.bilibili.com/video/BV1nkpm6bEPJ/

## 作业填写项
1. 解释电阻作用

问题：解释电阻作用
"""

# 模型返回的配置必须带 `video_tasks` 与「题目挂到哪一集」的 `video_url`：
# `ensure_task_config` 现在会拿模型结果和本地确定性解析逐项比对（任务 URL 序列、
# 每集时长、每集题目数），不一致就退回本地并在告警里写明。旧夹具只有
# homework_fields，于是永远"模型 0 条 / 本地 1 条"，本用例断言 source == codex
# 注定红——红的是夹具不完整，不是产品退化。这两个字段补齐后，用例才真正在验
# 「模型 404 → 去掉 --model 重试 → 采纳模型结果」。
VALID_TASK_CONFIG = {
    "schema_version": 2,
    "generated_by": "codex",
    "course_title": "第1天 电阻练习",
    "subject": "general",
    "homework_dir": "homework",
    "output_files": {"json": "电阻练习.json", "markdown": "电阻练习.md"},
    "video_tasks": [
        {"url": "https://www.bilibili.com/video/BV1nkpm6bEPJ/", "title": "第1天 电阻练习"}
    ],
    "homework_fields": [
        {"key": "question_1", "label": "解释电阻作用", "source_text": "问题：解释电阻作用",
         "video_url": "https://www.bilibili.com/video/BV1nkpm6bEPJ/"}
    ],
}


@pytest.fixture()
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point every runtime path at tmp_path so tests never touch real user_data."""
    user_data = tmp_path / "user_data"
    data_dir = user_data / "data"
    config_dir = user_data / "config"
    downloads_dir = user_data / "downloads"
    reports_dir = user_data / "reports"
    logs_dir = user_data / "logs"
    task_config_dir = data_dir / "learning_task_configs"
    for directory in (data_dir, config_dir, downloads_dir, reports_dir, logs_dir, task_config_dir):
        directory.mkdir(parents=True, exist_ok=True)
    (config_dir / "settings.json").write_text(json.dumps({"codex_model": BROKEN_MODEL}), encoding="utf-8")

    monkeypatch.setattr(path_context, "USER_DATA_DIR", user_data)
    monkeypatch.setattr(path_context, "DATA_DIR", data_dir)
    monkeypatch.setattr(path_context, "CONFIG_DIR", config_dir)
    monkeypatch.setattr(path_context, "DOWNLOADS_DIR", downloads_dir)
    monkeypatch.setattr(path_context, "REPORTS_DIR", reports_dir)
    monkeypatch.setattr(path_context, "LOGS_DIR", logs_dir)
    monkeypatch.setattr(path_context, "USER_RUNTIME_DIR", user_data / "runtime")
    monkeypatch.setattr(path_context, "IMPORTS_DIR", user_data / "imports")
    monkeypatch.setattr(path_context, "LEARNING_TASK_CONFIG_DIR", task_config_dir)
    monkeypatch.setattr(path_context, "CONFIG_PATH", config_dir / "settings.json")
    monkeypatch.setattr(path_context, "CLIENT_CONFIG_PATH", config_dir / "client_settings.json")
    monkeypatch.setattr(path_context, "SYSTEM_CONFIG_PATH", tmp_path / "system" / "settings.json")
    monkeypatch.setattr(path_context, "UI_STATE_PATH", config_dir / "ui_state.json")

    progress_path = data_dir / "learning_progress.json"
    monkeypatch.setattr(import_md, "LEARNING_PROGRESS_PATH", progress_path)
    monkeypatch.setattr(import_md, "LEARNING_TASK_CONFIG_DIR", task_config_dir)
    monkeypatch.setattr(course_view, "LEARNING_PROGRESS_PATH", progress_path)
    monkeypatch.setattr(video_service, "DEFAULT_DOWNLOADS_DIR", downloads_dir)
    monkeypatch.setattr(video_service, "CURRENT_DOWNLOADS_DIR", downloads_dir)
    for name, value in {
        "USER_DATA_DIR": user_data,
        "DATA_DIR": data_dir,
        "CONFIG_DIR": config_dir,
        "DOWNLOADS_DIR": downloads_dir,
        "REPORTS_DIR": reports_dir,
        "LOGS_DIR": logs_dir,
        "USER_RUNTIME_DIR": user_data / "runtime",
        "LEARNING_TASK_CONFIG_DIR": task_config_dir,
        "CONFIG_PATH": config_dir / "settings.json",
        "CLIENT_CONFIG_PATH": config_dir / "client_settings.json",
        "SYSTEM_CONFIG_PATH": tmp_path / "system" / "settings.json",
    }.items():
        monkeypatch.setattr(runtime_context, name, value, raising=False)
    return user_data


def _write_md(user_data: Path, name: str, text: str) -> Path:
    path = user_data / "imports" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _archive_md(cards: int = 5, excluded: bool = False) -> str:
    lines = ["# 完整课程册 测试版", ""]
    for index in range(1, cards + 1):
        lines.extend(
            [
                f"L{index:03d} / 测试课程 {index:02d}｜封面与任务",
                f"01 设置与界面｜指定来源（完整保留）｜A{index:02d} 原位置1｜00:01:0{index % 10}｜测试作者",
                f"https://www.bilibili.com/video/BV1test{index:04d}/",
                "免费/可达核验：页面200；付费标记无。",
                "观看后回答：3题，每题10分",
                f"1. 【概念与证据】第 {index} 张卡的第一道题，说明工具功能与学习目标如何区分。",
                f"2. 【过程与因果】第 {index} 张卡的第二道题，重建输入、动作与结果。",
                f"3. 【迁移与边界】第 {index} 张卡的第三道题，提出一个反例。",
                "实践作业：2项，每项30分",
                f"作业1｜第 {index} 张卡建立最小成果。提交可打开的源文件。",
                f"作业2｜第 {index} 张卡做一次变化或反证，比较前后验收方式。",
                f"本页专属验收点：目标具体；成果可检查。",
                "",
            ]
        )
    if excluded:
        lines.extend(
            [
                "A099 / 收费课程：明确删除",
                "https://www.bilibili.com/cheese/play/ep999001",
                "排除：所属课程为付费课程，不把试看章节作为全课免费",
                "",
            ]
        )
    return "\n".join(lines)


def _fake_codex(mode: str):
    calls: list[list[str]] = []

    def runner(command, *, cwd, timeout, input_text=None, cancel_event=None):
        calls.append(list(command))
        if mode == "404_then_ok" and "--model" in command:
            return subprocess.CompletedProcess(command, 1, "", MODEL_404_TEXT)
        if mode == "always_404":
            return subprocess.CompletedProcess(command, 1, "", MODEL_404_TEXT)
        output_file = Path(command[command.index("--output-last-message") + 1])
        output_file.write_text(
            json.dumps({"task_config_json": json.dumps(VALID_TASK_CONFIG, ensure_ascii=False)}, ensure_ascii=False),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(command, 0, "ok", "")

    return runner, calls


# ---------- P0: 模型 404 -> 去 --model 重试 -> 仍失败回退本地解析 ----------

def test_model_404_retries_without_model_and_keeps_codex(isolated, monkeypatch) -> None:
    runner, calls = _fake_codex("404_then_ok")
    monkeypatch.setattr(codex_service, "find_codex_command", lambda: ["fake-codex"])
    monkeypatch.setattr(codex_service, "run_codex_process", runner)
    md_path = _write_md(isolated, "single-card.md", SINGLE_CARD_MD)

    result = import_md.initialize_course(md_path)

    assert len(calls) == 2, calls
    assert "--model" in calls[0]
    assert "--model" not in calls[1]
    assert result["task_config_runtime_source"] == "codex"
    assert any(BROKEN_MODEL in warning or "不可用" in warning for warning in result["import_warnings"])


def test_model_404_twice_falls_back_to_local_parser(isolated, monkeypatch) -> None:
    runner, calls = _fake_codex("always_404")
    monkeypatch.setattr(codex_service, "find_codex_command", lambda: ["fake-codex"])
    monkeypatch.setattr(codex_service, "run_codex_process", runner)
    md_path = _write_md(isolated, "single-card.md", SINGLE_CARD_MD)

    result = import_md.initialize_course(md_path)

    assert len(calls) == 2
    assert result["task_config_runtime_source"] == "local"
    assert int(result["total_count"]) >= 1
    assert any("本地" in warning or "不可用" in warning for warning in result["import_warnings"])


def test_unsupported_structure_reports_reason_and_suggestions(isolated, monkeypatch) -> None:
    monkeypatch.setattr(codex_service, "find_codex_command", lambda: None)
    md_path = _write_md(isolated, "no-structure.md", "# 只是一段说明\n\n这里没有视频链接和任务章节。\n")

    with pytest.raises(RuntimeError) as excinfo:
        import_md.initialize_course(md_path)

    message = str(excinfo.value)
    assert "原因" in message and "建议" in message
    assert "解析失败" != message.strip()


# ---------- P1: 结构校验与完整课程册拆分 ----------

def test_structure_analysis_classifies_course_book(isolated) -> None:
    md_path = _write_md(isolated, "course-book.md", _archive_md(cards=6))

    analysis = md_parser.analyze_markdown_structure(md_path)

    assert analysis["kind"] == "course_archive"
    assert analysis["card_count"] == 6
    assert analysis["video_count"] == 6
    assert analysis["issues"] and analysis["suggestions"]


def test_structure_analysis_flags_unreadable_markdown(isolated) -> None:
    md_path = _write_md(isolated, "empty.md", "# 说明\n\n没有任务。\n")

    analysis = md_parser.analyze_markdown_structure(md_path)

    assert analysis["kind"] == "unsupported_structure"
    assert analysis["issues"]
    assert any("章节" in suggestion or "拆分" in suggestion for suggestion in analysis["suggestions"])


def test_course_book_import_splits_into_video_tasks(isolated, monkeypatch) -> None:
    monkeypatch.setattr(codex_service, "find_codex_command", lambda: None)
    md_path = _write_md(isolated, "course-book.md", _archive_md(cards=6, excluded=True))

    result = import_md.initialize_course(md_path)

    assert result["task_config_runtime_source"] == "local-archive"
    assert result["total_count"] == 6
    items = result["items"]
    assert [item["title"].split("｜")[0] for item in items[:2]] == ["测试课程 01", "测试课程 02"]
    summary = result["import_summary"]
    assert summary["mode"] == "course_catalog"
    assert summary["video_count"] == 6
    assert summary["expected_download_count"] == 6
    assert summary["excluded_count"] == 1
    assert summary["excluded_links"][0]["url"] == "https://www.bilibili.com/cheese/play/ep999001"
    # v0.7.14：课程册按卡生成逐卡填写项（每卡 3 题 + 2 作业），不再留空数组，
    # 否则学生端每张卡都没有本卡题目可填。
    fields = result["task_config"]["homework_fields"]
    assert len(fields) == 6 * 5
    assert [field["key"] for field in fields[:5]] == [
        "L001_q1", "L001_q2", "L001_q3", "L001_work1", "L001_work2"
    ]
    assert {field["day_key"] for field in fields} == {"day01"}


def test_single_card_import_without_codex_still_works(isolated, monkeypatch) -> None:
    monkeypatch.setattr(codex_service, "find_codex_command", lambda: None)
    md_path = _write_md(isolated, "single-card.md", SINGLE_CARD_MD)

    result = import_md.initialize_course(md_path)

    assert result["task_config_runtime_source"] == "local"
    assert result["total_count"] == 1
    assert result["task_config"]["homework_fields"]
    assert result["import_summary"]["mode"] == "single_card"
    assert result["import_summary"]["video_count"] == 1


# ---------- V8 真实文件（存在时才跑） ----------

@pytest.mark.skipif(not V8_PATH.exists(), reason="本机没有 V8 归档 md")
def test_real_v8_course_book_import(isolated, monkeypatch) -> None:
    monkeypatch.setattr(codex_service, "find_codex_command", lambda: None)
    target = isolated / "imports" / V8_PATH.name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(V8_PATH.read_bytes())

    result = import_md.initialize_course(target)

    assert result["task_config_runtime_source"] == "local-archive"
    assert result["total_count"] == 179
    summary = result["import_summary"]
    # v0.7.14：课程册只把「排程卡」当任务；目录/候选卡不再混进必做（V10 修复的核心口径）。
    # 识别到的卡数 ≠ 任务数：「_parse_archive_card」遇到没有任何视频链接的卡会返回
    # None（md_parser.py 第 460 行），所以纯文字的附录卡不计入。当前归档 211 个卡号中
    # 193 张带链接被识别，其中 179 张是排程卡任务。
    assert md_parser.analyze_markdown_structure(target)["card_count"] == 193
    assert summary["card_count"] == 179
    assert summary["video_count"] == 179
    assert summary["expected_download_count"] == 179
    # 被排除的是「识别到链接但不进排程」的卡：193 - 179 = 14。
    # 旧口径写 27（206-179），那 13 张差值是完全没有视频链接的附录卡，
    # 现在根本不会被识别成卡，自然也不该出现在排除数里。
    assert summary["excluded_count"] == 14
    assert "Codex 功能课 00" in result["items"][0]["title"]


# ---------- 前端文案 / 下载确认 ----------

def test_frontend_import_copy_and_download_confirmation() -> None:
    app_js = (CLIENT_ROOT / "web_ui_probe" / "app.js").read_text(encoding="utf-8")

    assert "importSummaryText" in app_js
    assert "完整课程册" in app_js
    assert "预计下载" in app_js
    assert "confirmDownloadCount" in app_js
    assert "即将下载" in app_js
    assert "学习任务已导入（${sourceText}）" in app_js
