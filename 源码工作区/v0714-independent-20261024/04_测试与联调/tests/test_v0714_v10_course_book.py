"""Regression for the real V10 four-week course-book import."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from learning import homework_field_scope, md_parser, progress_store, video_items  # noqa: E402
from services import video_service  # noqa: E402
from storage import path_context, runtime_utils  # noqa: E402
from workflows import download_video, import_md, runtime_context  # noqa: E402
from workflows import task_config_generate  # noqa: E402
from workflows.task_config_generate import generate_catalog_config  # noqa: E402
import workflows.course_view as course_view  # noqa: E402

_V10_LEGACY_PATH = Path(r"D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\msg\file\2026-10\Codex课程完整实施手册_V10_4周64小时_2026-10-23(1).md")


def _resolve_v10_path() -> Path | None:
    """V10 手册解析：环境变量 > 仓库内 fixture > 微信本机原路径；都没有返回 None（用例跳过）。"""
    env = os.environ.get("STUDYCHECK_V10_MANUAL")
    if env and Path(env).exists():
        return Path(env)
    fixture = Path(__file__).resolve().parent / "fixtures" / "20261023_Codex课程实施手册_4周64小时.md"
    if fixture.exists():
        return fixture
    if _V10_LEGACY_PATH.exists():
        return _V10_LEGACY_PATH
    return None


V10_PATH = _resolve_v10_path()


@pytest.mark.skipif(V10_PATH is None, reason="V10 handoff document not present")
def test_v10_import_keeps_only_scheduled_required_cards() -> None:
    config = generate_catalog_config(V10_PATH, analysis=md_parser.analyze_markdown_structure(V10_PATH))
    tasks = config["video_tasks"]
    summary = config["import_summary"]
    assert len(tasks) == 180
    assert sorted(task["card_id"] for task in tasks) == [f"L{index:03d}" for index in range(1, 181)]
    assert summary["day_count"] == 24
    assert summary["per_day_counts"]["day01"] == 25
    assert summary["auto_assigned_days"] is False
    assert tasks[0]["question_count"] == 3
    assert tasks[0]["homework_count"] == 2
    fields = config["homework_fields"]
    assert len(fields) == 900
    assert len([field for field in fields if field["day_key"] == "day01"]) == 125
    assert [field["key"] for field in homework_field_scope.fields_for_video(fields, tasks[0]["url"])] == [
        "L001_q1", "L001_q2", "L001_q3", "L001_work1", "L001_work2"
    ]


@pytest.fixture()
def isolated_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把学习进度/配置/下载目录整体搬到 tmp，避免污染真实学生数据。"""
    user_data = tmp_path / "user_data"
    data_dir = user_data / "data"
    config_dir = user_data / "config"
    downloads_dir = user_data / "downloads"
    reports_dir = user_data / "reports"
    logs_dir = user_data / "logs"
    task_config_dir = data_dir / "learning_task_configs"
    imports_dir = user_data / "imports"
    for directory in (data_dir, config_dir, downloads_dir, reports_dir, logs_dir, task_config_dir, imports_dir):
        directory.mkdir(parents=True, exist_ok=True)
    progress_path = data_dir / "learning_progress.json"
    progress_path.write_text("{}", encoding="utf-8")
    (config_dir / "settings.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr(path_context, "USER_DATA_DIR", user_data)
    monkeypatch.setattr(path_context, "DATA_DIR", data_dir)
    monkeypatch.setattr(path_context, "CONFIG_DIR", config_dir)
    monkeypatch.setattr(path_context, "DOWNLOADS_DIR", downloads_dir)
    monkeypatch.setattr(path_context, "REPORTS_DIR", reports_dir)
    monkeypatch.setattr(path_context, "LOGS_DIR", logs_dir)
    monkeypatch.setattr(path_context, "USER_RUNTIME_DIR", user_data / "runtime")
    monkeypatch.setattr(path_context, "IMPORTS_DIR", imports_dir)
    monkeypatch.setattr(path_context, "LEARNING_TASK_CONFIG_DIR", task_config_dir)
    monkeypatch.setattr(path_context, "CONFIG_PATH", config_dir / "settings.json")
    monkeypatch.setattr(path_context, "CLIENT_CONFIG_PATH", config_dir / "client_settings.json")
    monkeypatch.setattr(path_context, "SYSTEM_CONFIG_PATH", tmp_path / "system" / "settings.json")
    monkeypatch.setattr(path_context, "UI_STATE_PATH", config_dir / "ui_state.json")
    monkeypatch.setattr(import_md, "LEARNING_PROGRESS_PATH", progress_path)
    monkeypatch.setattr(import_md, "LEARNING_TASK_CONFIG_DIR", task_config_dir)
    monkeypatch.setattr(progress_store, "LEARNING_PROGRESS_PATH", progress_path)
    monkeypatch.setattr(progress_store, "LEARNING_TASK_CONFIG_DIR", task_config_dir)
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


def _v10_copy(user_data: Path) -> Path:
    target = user_data / "imports" / V10_PATH.name
    shutil.copyfile(V10_PATH, target)
    return target


@pytest.mark.skipif(V10_PATH is None, reason="V10 handoff document not present")
def test_v10_download_scope_uses_task_config_not_raw_markdown() -> None:
    """P0：下载范围必须是 task_config.video_tasks（180），不能按原文重扫。

    2026-11-18 修订：0.11.4 起 `md_parser` 会跳过「候选备用卡 / 不作为必看」行
    （见 `learning/md_parser.py` 的候选卡过滤），裸解析在这份 V10 上也只得到 180 条，
    因此原先「len(raw) > 180 且 config ⊂ raw」的前提不再成立。
    真正要守住的不变式是：**裸解析不许比配置多出可下载的 url**——
    多出来就等于允许按原文下载不该下载的内容。
    """
    config = generate_catalog_config(V10_PATH, analysis=md_parser.analyze_markdown_structure(V10_PATH))
    items = course_view.effective_video_items(V10_PATH, config)
    assert len(items) == 180
    assert len({item["url"] for item in items}) == 180
    assert sum(1 for item in items if item["day_key"] == "day01") == 25
    assert len({item["day_key"] for item in items}) == 24
    # 整册（全部学习日）= 180，且不含候选卡/目录链接
    assert len(video_service._filter_learning_items_by_day(items, video_items.LEARNING_ALL_DAYS_KEY)) == 180
    raw_items = md_parser.extract_video_items(V10_PATH)
    config_urls = {item["url"] for item in items}
    raw_urls = {item["url"] for item in raw_items}
    assert raw_urls <= config_urls, f"裸解析多出 {len(raw_urls - config_urls)} 个不在下载范围里的 url"


@pytest.mark.skipif(V10_PATH is None, reason="V10 handoff document not present")
def test_v10_download_engine_receives_only_required_cards(monkeypatch: pytest.MonkeyPatch) -> None:
    """下载引擎入口拿到的条目必须是 180 条；首日只下 25 条。"""
    config = generate_catalog_config(V10_PATH, analysis=md_parser.analyze_markdown_structure(V10_PATH))
    captured: dict[str, object] = {}

    def fake_get_learning_course(*_args: object, **_kwargs: object) -> dict[str, object]:
        return {"task_config": config, "items": {}, "markdown_path": str(V10_PATH)}

    def fake_download(_markdown_path: Path, **kwargs: object) -> dict[str, object]:
        captured.update(kwargs)
        return {"ok": True, "results": []}

    monkeypatch.setattr(course_view, "get_learning_course", fake_get_learning_course)
    monkeypatch.setattr(video_service, "download_learning_videos", fake_download)
    monkeypatch.setattr(download_video, "record_learning_download_results", lambda *_a, **_k: {})

    result = download_video.download_learning_videos(V10_PATH, "day01", "file", "")
    assert result["ok"] is True
    items = captured["markdown_video_items"]
    assert isinstance(items, list)
    assert len(items) == 180
    first_day_links = [
        item for item in items
        if video_items.day_key(item.get("day_key"), safe_filename=runtime_utils.safe_filename) == "day01"
    ]
    assert len(first_day_links) == 25
    assert all("bilibili.com" in str(item["url"]) or "douyin.com" in str(item["url"]) for item in items)


@pytest.mark.skipif(V10_PATH is None, reason="V10 handoff document not present")
def test_v10_homepage_course_view_shows_180_required_cards(isolated_runtime: Path) -> None:
    """首页/播放页看到的课程目录同样只包含 180 张必学卡，候选卡不得激活。"""
    md_path = _v10_copy(isolated_runtime)
    config = generate_catalog_config(md_path, analysis=md_parser.analyze_markdown_structure(md_path))
    task_config_generate.write_task_config(md_path, config)

    view = course_view.get_learning_course(md_path)
    items = view["items"]
    assert isinstance(items, list)
    active = [item for item in items if item.get("active")]
    assert len(active) == 180
    assert sum(1 for item in active if item["day_key"] == "day01") == 25
    assert len({item["day_key"] for item in active}) == 24
    configured_urls = {str(task["url"]) for task in config["video_tasks"]}
    active_urls = {str(item["url"]) for item in active}
    assert active_urls == configured_urls
    assert len(view.get("days") or []) == 24



@pytest.mark.skipif(V10_PATH is None, reason="V10 handoff document not present")
def test_v10_titles_have_no_control_characters() -> None:
    """V10 原文件里 L024 标题带 \\x00（PDF 转换残留），不能跟进任务名/文件夹名。"""
    config = generate_catalog_config(V10_PATH, analysis=md_parser.analyze_markdown_structure(V10_PATH))
    titles = [str(task["title"]) for task in config["video_tasks"]]
    assert len(titles) == 180
    offenders = [title for title in titles if any(ord(char) < 32 for char in title)]
    assert offenders == [], f"标题里仍有控制字符：{offenders[:3]}"
    assert any("没有安装先看安装教程" in title for title in titles)


# Windows 单条路径上限 260（含结尾 NUL，实际可用 259）。超过就抛
# WinError 206，首页建目录会直接崩。这里按「真实安装目录」量一遍全册 180 张卡，
# 钉住最深的落盘路径，防止后续再把课程名/视频标题放宽回去。
WINDOWS_PATH_LIMIT = 259
REALISTIC_DOWNLOAD_ROOT = Path(
    r"C:/Users/Administrator.SCHOOL-DOMAIN/AppData/Local/StudyCheck/user_data/downloads"
)


@pytest.mark.skipif(V10_PATH is None, reason="V10 handoff document not present")
def test_v10_download_paths_fit_windows_limit() -> None:
    """整册 180 张卡在真实安装目录下，最深的文件路径必须留有余量。"""
    config = generate_catalog_config(V10_PATH, analysis=md_parser.analyze_markdown_structure(V10_PATH))
    course_dir = runtime_utils.course_dir_name(V10_PATH)
    assert len(course_dir) <= runtime_utils.COURSE_DIR_NAME_LIMIT

    deepest = 0
    deepest_sample = ""
    for task in config["video_tasks"]:
        day_dir = video_items.day_dir_name(task["day_key"], safe_filename=runtime_utils.safe_filename)
        video_dir = video_items.video_dir_name(
            int(task.get("video_number") or 1),
            str(task["title"]),
            safe_filename=runtime_utils.safe_filename,
        )
        assert len(video_dir) <= 60, video_dir
        # 「子目录 + 最长落盘文件名」比纯目录更深，直接算进去
        for subdir in ("reproduction", "codex_review", "homework"):
            for file_name in ("download_manifest.jsonl", "student_work.json", "video_notes.md"):
                path_text = str(REALISTIC_DOWNLOAD_ROOT / course_dir / day_dir / video_dir / subdir / file_name)
                if len(path_text) > deepest:
                    deepest = len(path_text)
                    deepest_sample = path_text

    assert deepest <= WINDOWS_PATH_LIMIT - 15, (
        f"最深处 {deepest} 字符，余量不足 15：{deepest_sample}"
    )
