"""2026-11-04 逐集题目 + 隐藏评分口径进入 Codex 自查输入（端到端）。

用户要求「绝对 Codex 解析」：本地解析只做确定性结构（视频/分天），
**判分依据必须由 Codex 看到**——即每集自己的题目，以及卡尾隐藏块里的
参考要点与评分标准。本测试验证这条链路真的通：

  导入 md → task_config 里有逐集题目（按 video_url 绑到那一集），
        隐藏评分块只留在 md 里、不进配置
        → 每集答题窗口只出现本集题目
        → Codex 输入索引里出现「本次提交的逐集题目与判分口径」段落
"""
from __future__ import annotations

import json
import os
import shutil
import sys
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

from learning import homework_field_scope  # noqa: E402
from services import codex_input_index  # noqa: E402
from storage import path_context  # noqa: E402
from workflows import import_md, runtime_context, submit_review  # noqa: E402
import workflows.course_view as course_view  # noqa: E402

def _resolve_new_md_dir() -> Path:
    """续学 MD 母本目录（2026-11-09 统一开发库整理后换了位置，见 real_md_import 测试）。

    按「环境变量 STUDYCHECK_MD_LIB → 仓库内相对路径 → 旧 output 路径」依次找，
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
SAMPLE_MD = NEW_MD_DIR / "20261104_26_GH_039_李雅锐_逐集个人作业_续学版.md"
EXPECTED_TASKS = 28


@pytest.fixture()
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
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
    # 下载目录必须一起隔离：task_config 的 sidecar 缓存在下载目录里，
    # 不隔离会读到上一次运行的缓存，导入根本不重新解析（2026-11-04 实测踩过）。
    from services import video_service

    monkeypatch.setattr(video_service, "DEFAULT_DOWNLOADS_DIR", downloads_dir)
    monkeypatch.setattr(video_service, "CURRENT_DOWNLOADS_DIR", downloads_dir)

    progress_path = data_dir / "learning_progress.json"
    monkeypatch.setattr(import_md, "LEARNING_PROGRESS_PATH", progress_path)
    monkeypatch.setattr(import_md, "LEARNING_TASK_CONFIG_DIR", task_config_dir)
    monkeypatch.setattr(course_view, "LEARNING_PROGRESS_PATH", progress_path)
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


def _import_sample(isolated: Path) -> tuple[Path, dict]:
    sandbox_md = isolated / "imports" / SAMPLE_MD.name
    sandbox_md.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SAMPLE_MD, sandbox_md)
    result = import_md.initialize_course(sandbox_md)
    return sandbox_md, result


def test_episode_questions_are_bound_to_each_video(isolated: Path) -> None:
    """每集题目进配置，并按 video_url 绑到那一集。"""
    sandbox_md, result = _import_sample(isolated)
    assert result["total_count"] == EXPECTED_TASKS

    task_config = runtime_context.load_task_config(sandbox_md)
    fields = task_config.get("homework_fields") or []
    episode_fields = [field for field in fields if field.get("video_url")]
    assert len(episode_fields) == EXPECTED_TASKS, (
        f"逐集题目字段 {len(episode_fields)} 个，预期 {EXPECTED_TASKS}"
    )
    # 每集的答题窗口：只出现本集题目 + 课程级通用填写项。
    first_item = result["items"][0]
    scoped = homework_field_scope.fields_for_video(fields, str(first_item["url"]))
    scoped_episode = [field for field in scoped if field.get("video_url")]
    assert len(scoped_episode) == 1, scoped_episode
    assert scoped_episode[0]["source_text"], "逐集题目正文为空"
    # 别的集不能串到这一集。
    second_item = result["items"][1]
    other_scoped = homework_field_scope.fields_for_video(fields, str(second_item["url"]))
    assert scoped_episode[0]["source_text"] != next(
        field["source_text"] for field in other_scoped if field.get("video_url")
    )


def test_hidden_rubric_is_not_stored_in_student_visible_config(isolated: Path) -> None:
    """隐藏评分块**不落进 task_config**——task_config 会随课程视图返回前端，
    落进去等于把参考答案摆到学生眼前；它只在自查时从 md 现场解析。"""
    sandbox_md, _result = _import_sample(isolated)
    task_config = runtime_context.load_task_config(sandbox_md)
    config_text = json.dumps(task_config, ensure_ascii=False, default=str)
    assert "reference_points" not in config_text, "参考要点落进了 task_config"
    assert "card_rubrics" not in config_text, "评分口径落进了 task_config"
    # 学生可见的字段里不能出现参考答案/评分标准字样。
    fields_text = json.dumps(task_config.get("homework_fields") or [], ensure_ascii=False)
    assert "参考要点" not in fields_text
    assert "评分标准" not in fields_text
    # 但 md 里的隐藏块仍然完好（教师/AI 批阅要读它）。
    source_text = sandbox_md.read_text(encoding="utf-8")
    assert source_text.count("STUDYCHECK_EVAL_V1") == EXPECTED_TASKS


def test_episode_scope_reaches_codex_input_index(isolated: Path) -> None:
    """Codex 自查输入里必须出现本集题目与判分口径。"""
    sandbox_md, result = _import_sample(isolated)
    submitted_ids = {str(result["items"][0]["id"]), str(result["items"][1]["id"])}
    scope = submit_review.build_episode_question_scope(sandbox_md, submitted_ids)
    assert scope, "没有生成逐集题目段落"
    assert "本集题目：" in scope
    assert "判分参考要点" in scope
    assert "评分标准" in scope

    meta = {
        "student_name": "李雅锐",
        "student_id": "26-GH-039",
        "school_name": "广航",
        "assignment_name": "逐集作业",
        "learning_md_path": str(sandbox_md),
        "learning_episode_scope": scope,
        "learning_audit_scope": "本次提交 2 个视频。",
    }
    index = codex_input_index.build_input_index(
        isolated / "workdir", meta, reports_dir=isolated / "reports"
    )
    text = index.get("text", "")
    assert "本次提交的逐集题目与判分口径" in text
    assert "本集题目：" in text
    assert "判分参考要点" in text


def test_import_without_codex_still_works_and_says_so(isolated: Path, monkeypatch) -> None:
    """没有 Codex CLI 时导入不能断：本地结构照常，警告写明语义规则未校验。"""
    from services import codex_service

    monkeypatch.setattr(codex_service, "find_codex_command", lambda: None)
    sandbox_md, result = _import_sample(isolated)
    assert result["total_count"] == EXPECTED_TASKS
    task_config = runtime_context.load_task_config(sandbox_md)
    warnings = " ".join(str(item) for item in (task_config.get("parse_warnings") or []))
    assert "Codex" in warnings, warnings
    # 逐集题目进配置（学生可见部分）不受影响；评分口径不落配置，
    # 只在自查时从 md 现场解析（2026-11-04“不落配置”后的新口径）。
    episode_fields = [
        field for field in (task_config.get("homework_fields") or [])
        if field.get("video_url")
    ]
    assert len(episode_fields) == EXPECTED_TASKS
    assert "card_rubrics" not in json.dumps(task_config, ensure_ascii=False)
    scope = submit_review.build_episode_question_scope(
        sandbox_md, {str(result["items"][0]["id"])}
    )
    assert "本集题目：" in scope and "判分参考要点" in scope


def test_codex_owns_course_rules_when_available(isolated: Path, monkeypatch) -> None:
    """有 Codex 时：课程级规则由 Codex 产出，本地结构（逐集题目/评分块）保持不变。"""
    import subprocess

    from services import codex_service

    fake_policy = {
        "schema_version": 2,
        "generated_by": "codex",
        "course_title": "李雅锐｜个人课程逐集学习作业（新题版）",
        "subject": "general",
        "homework_dir": "homework",
        "output_files": {"json": "x.json", "markdown": "x.md"},
        "homework_fields": [
            {"key": "q1", "label": "提交范围", "source_text": "请复述本课程的提交范围与提交节奏。"}
        ],
        "teacher_review_rule": "每集按本集自己的题目判分，不得用通用题目替代。",
        "student_check_rule": "先独立作答再核对；每集作答不得整段留空。",
        "grading_rules": [
            {"name": "按本集题目给分", "source_text": "请复述本课程的提交范围与提交节奏。"}
        ],
    }
    calls: list[list[str]] = []

    def runner(command, *, cwd, timeout, input_text=None, cancel_event=None):
        calls.append(list(command))
        output_file = Path(command[command.index("--output-last-message") + 1])
        output_file.write_text(
            json.dumps({"task_config_json": json.dumps(fake_policy, ensure_ascii=False)}, ensure_ascii=False),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(command, 0, "ok", "")

    monkeypatch.setattr(codex_service, "find_codex_command", lambda: ["fake-codex"])
    monkeypatch.setattr(codex_service, "run_codex_process", runner)

    sandbox_md, result = _import_sample(isolated)
    task_config = runtime_context.load_task_config(sandbox_md)
    warnings_text = " | ".join(str(item) for item in (task_config.get("parse_warnings") or []))
    assert calls, f"Codex 没有被调用；警告：{warnings_text}"
    assert task_config.get("teacher_review_rule"), task_config.get("teacher_review_rule")
    assert "本集" in str(task_config.get("teacher_review_rule"))
    assert "每集作答不得整段留空" in str(task_config.get("student_check_rule"))
    # 本地确定性结构不被覆盖：逐集题目仍在配置里；评分口径不落配置，
    # 只留在 md 隐藏块里（自查时现场解析）。
    assert "card_rubrics" not in json.dumps(task_config, ensure_ascii=False)
    assert (
        sandbox_md.read_text(encoding="utf-8").count("STUDYCHECK_EVAL_V1")
        == EXPECTED_TASKS
    )
    episode_fields = [
        field for field in (task_config.get("homework_fields") or []) if field.get("video_url")
    ]
    assert len(episode_fields) == EXPECTED_TASKS
    assert result["total_count"] == EXPECTED_TASKS
