"""Z2（P09）：任务配置是旧解析器版本时，下载目录归位被 ValueError 卡死。

根因：``runtime_context.load_valid_task_config_cache`` 在缓存配置的
``archive_parser_version < md_parser.MD_PARSER_VERSION`` 时直接抛
``ValueError: 课程册解析器已升级，请重新导入 md 以生成逐卡作业``；
``self_repair.fix_download_dir`` 经 ``course_view.get_learning_course``
调到这一步就炸了，根本走不到重算 ``download_dir`` 的
``_sync_course_structure``。修复：认出这句报错就整本重解析
（``task_config_generate.initialize_course``，课程册走本地确定性拆卡，
不走 Codex、不动学习记录），再用重解析返回的视图归位；重解析失败
如实报失败，不谎报已归位。

对照：P08 的自愈只处理「配置缺失经备份恢复」，不覆盖「配置还在、
版本被门禁拦住」；本补丁补的就是这条。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from learning import progress_store
from storage import runtime_utils, submission_store
from learning.self_repair import repair, scan
from workflows import runtime_context, task_config_generate
from workflows import course_view

MD_PARSER_VERSION = 3

ARCHIVE_MD = """# AI技能视频与图文学习任务

L001 / 第一课：认识 AI 技能
https://www.bilibili.com/video/BV1nkpm6bEPJ/
1. 说出本课的三个要点。

L002 / 第二课：数据从哪里来
https://www.bilibili.com/video/BV1nkpm6bEBR/
1. 说出本课的三个要点。

L003 / 第三课：提示词怎么写
https://www.bilibili.com/video/BV1nkpm6bEC1/
1. 说出本课的三个要点。

L004 / 第四课：图片怎么生成
https://www.bilibili.com/video/BV1nkpm6bEC2/
1. 说出本课的三个要点。

L005 / 第五课：做一个自己的小工具
https://www.bilibili.com/video/BV1nkpm6bEC3/
1. 说出本课的三个要点。
"""

URLS = [
    "https://www.bilibili.com/video/BV1nkpm6bEPJ/",
    "https://www.bilibili.com/video/BV1nkpm6bEBR/",
    "https://www.bilibili.com/video/BV1nkpm6bEC1/",
    "https://www.bilibili.com/video/BV1nkpm6bEC2/",
    "https://www.bilibili.com/video/BV1nkpm6bEC3/",
]


@pytest.fixture()
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """把学习进度、任务配置、下载目录全部钉到临时目录。"""
    user_data = tmp_path / "user_data"
    (user_data / "imports").mkdir(parents=True)
    progress_path = user_data / "learning_progress.json"
    config_dir = user_data / "task_configs"
    config_dir.mkdir()
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    monkeypatch.setattr(progress_store, "LEARNING_PROGRESS_PATH", progress_path)
    monkeypatch.setattr(runtime_context, "DB_PATH", user_data)
    monkeypatch.setattr(runtime_context, "DOWNLOADS_DIR", downloads)
    monkeypatch.setattr(runtime_context, "DATA_DIR", user_data)
    monkeypatch.setattr(runtime_context, "LEARNING_TASK_CONFIG_DIR", config_dir)
    monkeypatch.setattr(progress_store, "LEARNING_TASK_CONFIG_DIR", config_dir)
    monkeypatch.setattr(course_view, "LEARNING_PROGRESS_PATH", progress_path)
    from services import video_service

    monkeypatch.setattr(video_service, "CURRENT_DOWNLOADS_DIR", downloads)
    return tmp_path, user_data, progress_path, config_dir, downloads


def _stale_config(md: Path, *, version: int) -> dict:
    return {
        "generated_by": "local-archive",
        "archive_parser_version": version,
        "source_policy": runtime_context.LEARNING_TASK_CONFIG_SOURCE_POLICY,
        "source_content_key": runtime_utils.learning_course_content_key(md, submission_store.file_sha256),
        "video_tasks": [
            {"url": url, "video_duration_seconds": 300, "title": f"第{i + 1}课"}
            for i, url in enumerate(URLS)
        ],
        "homework_fields": [],
    }


def _setup_course(isolated, *, config_version: int) -> tuple[Path, str, Path]:
    tmp_path, _user_data, progress_path, config_dir, downloads = isolated
    md = tmp_path / "course.md"
    md.write_text(ARCHIVE_MD, encoding="utf-8")
    key = runtime_utils.learning_course_key(md)
    config_path = config_dir / f"{key}_{runtime_context.LEARNING_TASK_CONFIG_NAME}"
    config_path.write_text(json.dumps(_stale_config(md, version=config_version), ensure_ascii=False), encoding="utf-8")
    items = {
        runtime_utils.learning_video_id(url): {
            "video_url": url,
            "video_duration_seconds": 300,
            "completed": i == 0,
            "answers": {"L001_q1": "已答"} if i == 0 else {},
            "task_dir": "",
            "files": [],
        }
        for i, url in enumerate(URLS)
    }
    course = {
        "markdown_path": str(md),
        "content_key": runtime_utils.learning_course_content_key(md, submission_store.file_sha256),
        "download_dir": str(tmp_path / "old-machine" / "downloads" / key),
        "items": items,
    }
    progress_path.write_text(
        json.dumps({"version": 1, "courses": {key: course}}, ensure_ascii=False), encoding="utf-8"
    )
    return md, key, downloads



def _drift_count(result: dict) -> int:
    """scan() 的 summary 只有 total/needs_repair 等汇总键；单项计数在 items 里按 id 取。"""
    item = next(i for i in result["items"] if i["id"] == "download_dir_drift")
    return int(item["count"])


def test_stale_parser_config_heals_download_dir(isolated, monkeypatch: pytest.MonkeyPatch) -> None:
    """旧解析器版本配置 + 下载目录漂移：修复后归位、配置已重解析、学习记录不动。"""
    md, key, downloads = _setup_course(isolated, config_version=2)

    before = scan()
    assert _drift_count(before) == 1

    result = repair(use_codex=False, only=["download_dir_drift"])
    assert result["ok"] is True
    step = next(s for s in result["steps"] if s["id"] == "download_dir_drift")
    assert step["status"] == "done"
    assert step["fixed"] == 1
    assert "重新解析" in step["message"]

    data = json.loads(isolated[2].read_text(encoding="utf-8"))
    course = data["courses"][key]
    assert Path(course["download_dir"]).resolve() == (downloads / key).resolve()
    first = course["items"][runtime_utils.learning_video_id(URLS[0])]
    assert first["completed"] is True
    assert first["answers"] == {"L001_q1": "已答"}
    config = json.loads((isolated[3] / f"{key}_{runtime_context.LEARNING_TASK_CONFIG_NAME}").read_text(encoding="utf-8"))
    assert int(config.get("archive_parser_version") or 0) >= MD_PARSER_VERSION

    after = scan()
    assert _drift_count(after) == 0


def test_current_config_heals_without_reparse(isolated, monkeypatch: pytest.MonkeyPatch) -> None:
    """配置已是当前版本：归位照常走，但不能触发重解析（守卫）。"""
    md, key, downloads = _setup_course(isolated, config_version=3)

    def _boom(_markdown):
        raise AssertionError("当前版本配置不应触发重解析")

    monkeypatch.setattr(task_config_generate, "initialize_course", _boom)

    result = repair(use_codex=False, only=["download_dir_drift"])
    assert result["ok"] is True
    step = next(s for s in result["steps"] if s["id"] == "download_dir_drift")
    assert step["status"] == "done"
    assert step["fixed"] == 1
    assert "重新解析" not in step["message"]


def test_reparse_failure_reported_honestly(isolated, monkeypatch: pytest.MonkeyPatch) -> None:
    """重解析本身失败：步骤标 failed、不谎报已归位、漂移仍在。"""
    md, key, downloads = _setup_course(isolated, config_version=2)

    def _boom(_markdown):
        raise RuntimeError("parse boom")

    monkeypatch.setattr(task_config_generate, "initialize_course", _boom)

    result = repair(use_codex=False, only=["download_dir_drift"])
    assert result["ok"] is False
    step = next(s for s in result["steps"] if s["id"] == "download_dir_drift")
    assert step["status"] == "failed"
    assert step["fixed"] == 0
    assert "重解析失败" in step["message"]

    after = scan()
    assert _drift_count(after) == 1
