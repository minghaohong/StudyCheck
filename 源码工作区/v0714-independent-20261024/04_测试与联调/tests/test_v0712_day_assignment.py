"""v0.7.12 修复：课程册按学习日分配任务；自查/提交只校验当前学习日。

根因（V8 实测）：课程册配置里 179 个 video_tasks 全部 day01；随后 course_view 的
「按 md 行重新探测学习日」又把卡片标题里的「第1节/第一课/第X讲」当成学习日，
把 179 个视频打散成 124/9/1/1/44 这种假天数 —— 学生某一天要面对 100+ 视频，
今天永远交不了。

修复后：显式 ``Day01/第X天`` 结构 → 按标记分配；没有结构 → 按卡片顺序自动均分
（每天最多 ARCHIVE_AUTO_DAY_MAX_TASKS 个）并显式标注「自动分配」；course_view
以配置里的分天为准，不再被逐行误判覆盖。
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

from learning import day_submit_store, md_parser, progress_store  # noqa: E402
from services import codex_service, video_service  # noqa: E402
from storage import path_context  # noqa: E402
from workflows import import_md, runtime_context, task_config_generate as tcg  # noqa: E402
import workflows.course_view as course_view  # noqa: E402

V8_PATH = Path(r"C:\Users\hong2\.copilot\免费课源核验与逐视频作业册_V8_2026-10-21.md")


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
    (data_dir / "learning_progress.json").write_text("{}", encoding="utf-8")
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


def _write(user_data: Path, name: str, text: str) -> Path:
    path = user_data / "imports" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _day_md(cards: int = 6, day_headings: bool = False) -> str:
    lines = ["# 分天课程册测试", ""]
    for index in range(1, cards + 1):
        if day_headings and (index - 1) % 2 == 0:
            lines.extend([f"## 第{(index - 1) // 2 + 1}天", ""])
        lines.extend(
            [
                f"L{index:03d} / 测试课程 {index:02d}｜封面与任务",
                f"01 设置与界面｜指定来源（完整保留）｜A{index:02d} 原位置1｜00:01:01｜测试作者",
                f"https://www.bilibili.com/video/BV1day{index:04d}/",
                "免费/可达核验：页面200；付费标记无。",
                "作业1｜建立最小成果。提交可打开的源文件。",
                "作业2｜做一次变化或反证，比较前后验收方式。",
                "",
            ]
        )
    return "\n".join(lines)


# ---------- 自动分配 ----------

def test_archive_tasks_are_split_into_auto_days(isolated, monkeypatch) -> None:
    monkeypatch.setattr(codex_service, "find_codex_command", lambda: None)
    md_path = _write(isolated, "course-book.md", _day_md(cards=6))

    result = import_md.initialize_course(md_path)
    task_config = runtime_context.load_task_config(md_path)

    tasks = task_config["video_tasks"]
    assert len(tasks) == 6
    assert {task["day_key"] for task in tasks} == {"day01"}
    summary = result["import_summary"]
    assert summary["day_count"] == 1
    assert summary["auto_assigned_days"] is True
    # 自动分配这件事必须能从配置里读出来，但"1 天"的时候不该再补一条
    # 「未发现 Day 结构，已自动分配 1 天」的警告——6 张卡本来就只有一天，
    # 再提示一次等于自相矛盾（`task_config_generate.py` 里 auto_days and
    # day_count > 1 的判据就是为这个写的）。所以判据放在 day_label 上：
    # 每个任务都带「自动分配」字样，且没有被误判成老师显式排的天。
    assert all("自动分配" in str(task.get("day_label") or "") for task in tasks)
    assert not any("未发现 Day" in str(item) for item in task_config["parse_warnings"]), \
        task_config["parse_warnings"]


def test_assign_archive_task_days_caps_each_day_under_limit() -> None:
    tasks = [{"url": f"https://www.bilibili.com/video/BV1u{i:04d}/", "day_key": ""} for i in range(45)]

    meta = tcg._assign_archive_task_days(tasks)

    assert meta["auto_assigned_days"] is True
    assert meta["day_count"] == 3
    assert [meta["per_day_counts"][key] for key in ("day01", "day02", "day03")] == [20, 20, 5]
    assert max(meta["per_day_counts"].values()) <= tcg.ARCHIVE_AUTO_DAY_MAX_TASKS
    assert all("自动分配" in task["day_label"] for task in tasks)


# ---------- 显式 Day 结构 ----------

def test_archive_tasks_follow_explicit_day_headings(isolated, monkeypatch) -> None:
    monkeypatch.setattr(codex_service, "find_codex_command", lambda: None)
    md_path = _write(isolated, "course-book-days.md", _day_md(cards=6, day_headings=True))
    analysis = md_parser.analyze_markdown_structure(md_path)
    task_config = tcg.generate_catalog_config(md_path, analysis=analysis)

    keys = [task["day_key"] for task in task_config["video_tasks"]]
    assert keys == ["day01", "day01", "day02", "day02", "day03", "day03"]
    assert task_config["import_summary"]["auto_assigned_days"] is False
    assert task_config["import_summary"]["day_count"] == 3


# ---------- 真实 V8：每天任务数合理 + 配置与课程视图一致 ----------

@pytest.mark.skipif(not V8_PATH.exists(), reason="本机没有 V8 归档 md")
def test_v8_import_distributes_tasks_and_readiness_per_day(isolated, monkeypatch) -> None:
    monkeypatch.setattr(codex_service, "find_codex_command", lambda: None)
    target = isolated / "imports" / V8_PATH.name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(V8_PATH.read_bytes())

    result = import_md.initialize_course(target)
    task_config = runtime_context.load_task_config(target)
    tasks = task_config["video_tasks"]

    assert len(tasks) == 179
    day_counts: dict[str, int] = {}
    for task in tasks:
        day_counts[task["day_key"]] = day_counts.get(task["day_key"], 0) + 1
    assert len(day_counts) >= 2
    assert max(day_counts.values()) <= tcg.ARCHIVE_AUTO_DAY_MAX_TASKS

    item_counts: dict[str, int] = {}
    item_urls: dict[str, set[str]] = {}
    for item in result["items"]:
        day_key = str(item.get("day_key") or "")
        item_counts[day_key] = item_counts.get(day_key, 0) + 1
        item_urls.setdefault(day_key, set()).add(str(item.get("url") or ""))
    assert item_counts == day_counts  # 配置分天没有被 md 逐行误判覆盖
    assert item_urls["day01"].isdisjoint(item_urls["day02"])

    readiness_day01 = day_submit_store.course_day_readiness(target, "day01")
    readiness_day02 = day_submit_store.course_day_readiness(target, "day02")
    assert readiness_day01["video_count"] == day_counts["day01"] <= tcg.ARCHIVE_AUTO_DAY_MAX_TASKS
    assert readiness_day02["video_count"] == day_counts["day02"] <= tcg.ARCHIVE_AUTO_DAY_MAX_TASKS
    assert all("119" not in check["label"] for check in readiness_day01["checks"])


# ---------- 「今天完成、明天未完成」互不阻塞 ----------

def _video_item(number: int, day_key: str, *, watched: bool, task_dir: Path) -> dict:
    return {
        "index": number,
        "video_number": number,
        "title": f"视频{number}",
        "url": f"https://www.bilibili.com/video/BV1bk{number:04d}/",
        "day_key": day_key,
        "task_dir": str(task_dir),
        "files": [],
        "asset_files": [],
        "watch_summary": {
            "effective_watch_ratio": 1.0 if watched else 0.2,
            "max_position_ratio": 1.0 if watched else 0.2,
        },
        "completed": watched,
    }


def _write_homework(item: dict, task_config: dict, answers: dict[str, str]) -> None:
    """按软件真实口径把作业写到 task_dir/homework/student_work.json。

    v0.9.0 起提交范围按「已保存作业的视频」计算，所以测试必须真的落一份作业，
    否则会被判定为「本次不提交」。
    """
    candidates = day_submit_store._homework_json_candidates(item, task_config)
    assert candidates, "测试数据必须给 item 设置 task_dir"
    path = candidates[0]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"answers": answers}, ensure_ascii=False), encoding="utf-8")


def test_today_ready_while_tomorrow_incomplete_does_not_block(tmp_path) -> None:
    task_config: dict = {"homework_fields": [], "output_files": {}, "homework_dir": "homework"}
    day_dir = tmp_path / "course"
    (day_dir / "day01").mkdir(parents=True, exist_ok=True)
    (day_dir / "day02").mkdir(parents=True, exist_ok=True)
    day01_items = [_video_item(i, "day01", watched=True, task_dir=day_dir / "day01") for i in range(1, 4)]
    day02_items = [_video_item(i, "day02", watched=False, task_dir=day_dir / "day02") for i in range(4, 7)]
    for item in day01_items + day02_items:
        _write_homework(item, task_config, {"answer": "已作答"})

    today = day_submit_store.day_readiness(day01_items, [], task_config, "day01", {})
    tomorrow = day_submit_store.day_readiness(day02_items, [], task_config, "day02", {})

    assert today["video_count"] == 3
    assert today["ready"] is True, [c for c in today["checks"] if not c["passed"]]
    assert tomorrow["video_count"] == 3
    assert tomorrow["ready"] is False
    # 今天的结果只包含今天 3 个视频；明天的未完成项不出现在今天的结果里
    today_videos = " ".join(str(entry.get("video")) for entry in today["per_item"])
    tomorrow_videos = " ".join(str(entry.get("video")) for entry in tomorrow["per_item"])
    assert "视频1" in today_videos and "视频3" in today_videos
    assert "视频4" not in today_videos and "视频6" not in today_videos
    assert "视频4" in tomorrow_videos and "视频1" not in tomorrow_videos


# ---------- 旧版半截缓存失效 ----------

@pytest.mark.skipif(not V8_PATH.exists(), reason="本机没有 V8 归档 md")
def test_old_truncated_catalog_cache_is_ignored(isolated, monkeypatch) -> None:
    monkeypatch.setattr(codex_service, "find_codex_command", lambda: None)
    target = isolated / "imports" / V8_PATH.name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(V8_PATH.read_bytes())
    first = import_md.initialize_course(target)
    assert len(runtime_context.load_task_config(target)["video_tasks"]) == 179

    # 模拟 v0.7.4 旧配置：只有 4 道题、没有 video_tasks（全部算一天）
    config_path = runtime_context.task_config_path_for_markdown(target)
    old_config = json.loads(config_path.read_text(encoding="utf-8"))
    old_config.pop("video_tasks", None)
    old_config["generated_by"] = "codex"
    old_config["homework_fields"] = [
        {"key": f"q{i}", "label": f"旧题{i}", "source_text": "作业1｜建立最小成果"} for i in range(1, 5)
    ]
    config_path.write_text(json.dumps(old_config, ensure_ascii=False), encoding="utf-8")

    # 旧缓存必须被识别为无效，重新生成带分天的课程册配置
    with pytest.raises(ValueError):
        runtime_context.load_task_config(target)
    again = import_md.initialize_course(target)
    new_config = runtime_context.load_task_config(target)
    assert len(new_config["video_tasks"]) == 179
    assert max(new_config["import_summary"]["per_day_counts"].values()) <= tcg.ARCHIVE_AUTO_DAY_MAX_TASKS
    assert again["import_summary"]["day_count"] == new_config["import_summary"]["day_count"]
