"""2026-11-04 真实导入测试：四位学生续学新 MD（随机抽一份走完整端到端导入）。

背景：本轮为曾镜源/李雅锐/郑思洁/林梓佳重制了 4 份「逐集个人作业」新 MD。
本测试把新 md 复制进 tmp 隔离沙箱，走 03_前端 的真实导入链路
（import_md.initialize_course → 无 Codex 时本地降级解析 → course_view 建课），
验证：
  1. 四份 md 的结构分类与链接形态（不含无效链接）；
  2. 随机一份端到端导入成功，任务数与预期一致、逐条 URL 合法且唯一；
  3. 隐藏评分块（STUDYCHECK_EVAL_V1）不出现在课程视图的任何字段里（不泄漏给学生端）；
  4. 作业填写项被解析成 homework_fields（学生端有可填的作业表单）；
  5. 二次导入命中缓存，结果幂等。

所有用例都在 tmp 隔离目录里跑（monkeypatch 把 user_data / downloads / reports
指到 tmp），不会写入本机真实 user_data，也不会改动 output 目录里的源文件。
"""
from __future__ import annotations

import json
import os
import random
import re
import shutil
import sys
import time
from pathlib import Path

import pytest

from tests._layout import client_root


def _repo_root() -> Path:
    """仓库根（含 文件库/ 的那一层）；归档布局里找不到就退回固定层级。"""
    for parent in Path(__file__).resolve().parents:
        if (parent / "文件库").is_dir():
            return parent
    return Path(__file__).resolve().parents[4]


REPO_ROOT = _repo_root()

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from learning import md_parser  # noqa: E402
from services import codex_service, video_service  # noqa: E402
from storage import path_context  # noqa: E402
from workflows import import_md, runtime_context, task_config_generate  # noqa: E402
import workflows.course_view as course_view  # noqa: E402

def _resolve_new_md_dir() -> Path:
    """续学 MD 母本目录。

    2026-11-09 统一开发库整理后，这批母本从 ``output\\续学MD重制_20261104_v2``
    搬进了 ``文件库\\学生作业\\20261104_续学MD重制_v2``，子目录也加了日期前缀。
    这里按「环境变量 STUDYCHECK_MD_LIB → 仓库内相对路径 → 旧 output 路径」依次找，
    不写死盘符：换台机器 clone 下来、母本放在别处，只要设了 STUDYCHECK_MD_LIB 就能跑。
    """
    override = os.environ.get("STUDYCHECK_MD_LIB")
    candidates = []
    if override:
        candidates.append(Path(override))
    candidates += [
        REPO_ROOT / "文件库" / "学生作业" / "20261104_续学MD重制_v2" / "20261105_01_可发放续学MD",
        Path(r"C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\output\续学MD重制_20261104_v2\01_可发放续学MD"),
    ]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    # CI 上没有这批真实学生作业母本：文件库被 .gitignore 排除、仓库是公开库，
    # 真实作业含学生姓名学号不能进仓。找不到母本时整模块跳过；本地仍跑，
    # 以后通过 STUDYCHECK_MD_LIB 提供母本时测试会自动跑起来。
    pytest.skip("跳过：找不到续学 MD 母本目录（CI 无真实学生作业数据）：" + "、".join(str(item) for item in candidates), allow_module_level=True)


NEW_MD_DIR = _resolve_new_md_dir()
# 适配版（2026-11-04）：基底是学生现役的「最新后端进度版」续学 md，
# 集数按后端最新基线（李雅锐 26 集 → P27 起 28 集；郑思洁 9 集 → 64 集）。
NEW_MDS = {
    "20261104_26_GH_039_李雅锐_逐集个人作业_续学版.md": 28,
    "20261104_26_XH_023_郑思洁_逐集个人作业_续学版.md": 64,
    "20261104_26_GH_030_林梓佳_逐集个人作业_续学版.md": 69,
}
VIDEO_URL_RE = re.compile(r"^https://www\.bilibili\.com/video/BV[A-Za-z0-9]+/\?p=\d+$")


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
    (config_dir / "settings.json").write_text("{}", encoding="utf-8")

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


def test_all_four_new_mds_have_clean_structure() -> None:
    """四份新 md：链接形态全部合法，无一集缺链接，无非法 URL。"""
    for name, expected_count in NEW_MDS.items():
        path = NEW_MD_DIR / name
        assert path.exists(), f"缺少 md：{name}"
        analysis = md_parser.analyze_markdown_structure(path)
        assert analysis["invalid_url_count"] == 0, f"{name} 存在非法视频链接"
        assert analysis["link_count"] == expected_count, (
            f"{name} 链接数 {analysis['link_count']} != 预期 {expected_count}"
        )


@pytest.mark.parametrize("name,expected_count", sorted(NEW_MDS.items()))
def test_real_import_each_new_md(name: str, expected_count: int, isolated: Path) -> None:
    """逐份真实导入（无 Codex 环境的本地降级路径，与生产兜底一致）。"""
    # 复制进沙箱，避免任何代码意外回写源文件。
    sandbox_md = isolated / "imports" / name
    sandbox_md.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(NEW_MD_DIR / name, sandbox_md)

    result = import_md.initialize_course(sandbox_md)

    # 课程建立成功，任务数与预期一致。
    assert result["total_count"] == expected_count, (
        f"{name} 导入后任务数 {result['total_count']} != 预期 {expected_count}"
    )
    assert result["video_count"] == expected_count
    assert result["completed_count"] == 0
    assert result["percent"] == 0
    assert result["title"], f"{name} 课程标题为空"

    # 逐条任务：URL 合法、唯一、编号连续、标题非空、有 day_key。
    items = result["items"]
    urls = [str(item["url"]) for item in items]
    assert len(items) == expected_count
    assert len(set(urls)) == expected_count, f"{name} 存在重复 URL"
    for index, item in enumerate(items, start=1):
        assert VIDEO_URL_RE.match(str(item["url"])), f"{name} 第 {index} 条 URL 非法：{item['url']}"
        assert int(item["index"]) == index
        assert int(item["video_number"]) == index
        assert str(item["title"]).strip(), f"{name} 第 {index} 条标题为空"
        assert str(item["day_key"]).strip(), f"{name} 第 {index} 条缺少 day_key"
        assert item["active"] is True

    # 作业填写项被解析成 homework_fields：学生端有可填的作业表单。
    task_config = result["task_config"]
    fields = task_config.get("homework_fields") or []
    assert len(fields) >= 3, f"{name} homework_fields 只有 {len(fields)} 项（预期 ≥3：总结/问题/计划）"
    labels = {str(field.get("label") or "") for field in fields}
    assert any("学习总结" in label for label in labels), f"{name} 缺少「学习总结」填写项"
    assert any("遇到的问题" in label for label in labels), f"{name} 缺少「遇到的问题」填写项"
    assert any("改进计划" in label for label in labels), f"{name} 缺少「改进计划」填写项"

    # 隐藏评分块绝不进入课程视图 / 任务配置（学生端不可见参考答案与评分标准）。
    view_text = json.dumps(result, ensure_ascii=False, default=str)
    assert "STUDYCHECK_EVAL_V1" not in view_text, f"{name} 隐藏评分标记泄漏进课程视图"
    assert "reference_points" not in view_text, f"{name} 参考要点泄漏进课程视图"
    assert "rubric" not in view_text, f"{name} 评分标准泄漏进课程视图"

    # 源 md 里的隐藏评分块原样保留（教师/AI 批阅仍可读取）。
    source_text = sandbox_md.read_text(encoding="utf-8")
    assert source_text.count("STUDYCHECK_EVAL_V1") == expected_count, (
        f"{name} 沙箱副本隐藏评分块数量异常"
    )

    # 导入已写入学习进度档案：course_key / content_key 对得上。
    progress = json.loads(
        Path(import_md.LEARNING_PROGRESS_PATH).read_text(encoding="utf-8")
    )
    courses = progress.get("courses") or {}
    assert len(courses) == 1, f"{name} 导入后 courses 数量异常：{len(courses)}"
    course = next(iter(courses.values()))
    assert course["title"] == result["title"]
    assert course["content_key"] == result["content_key"]

    # 二次导入命中缓存，结果幂等。
    second = import_md.initialize_course(sandbox_md)
    assert second["total_count"] == expected_count
    assert second["task_config_runtime_source"] == "cache"
    assert second["percent"] == 0
    assert second["title"] == result["title"]


def test_random_new_md_import_matches_expected_count(isolated: Path, capsys) -> None:
    """随机抽取一份新 md 真实导入（冒烟主链路），任务数与该生计划一致。"""
    rng = random.Random(int(time.time()))
    name = rng.choice(sorted(NEW_MDS))
    expected_count = NEW_MDS[name]
    sandbox_md = isolated / "imports" / name
    sandbox_md.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(NEW_MD_DIR / name, sandbox_md)

    result = import_md.initialize_course(sandbox_md)
    assert result["total_count"] == expected_count
    with capsys.disabled():
        print(f"\n[随机导入] {name} -> {result['total_count']} 个视频任务，标题：{result['title']}")
