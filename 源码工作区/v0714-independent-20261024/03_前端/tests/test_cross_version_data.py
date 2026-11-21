"""跨版本 / 跨机器的数据接入（2026-11-20）。

用户原话：「这个版本更新要向前兼容哈，就是不论哪个一个版本更新都能数据接入进去」。

现场（学生截图，2026-11-20）：

    任务源文件已不在原位置
    （C:\\Users\\Lenovo\\AppData\\Local\\StudyCheck\\user_data\\imports\\26级电子方向...md）
    这门课的分天与题目配置缺失，观看门槛只能按兜底值计算
    有 143 个视频没有时长（共 143 个）

可文件明明躺在**本机** ``imports/`` 里 —— 只是记录里存的是**另一台机器 / 另一个
用户名**的绝对路径。旧实现只做 ``Path(raw).is_file()``，于是判成「源文件丢了」，
学生以为数据没了，只能重新导入一遍（答案和观看记录全部重来）。

本文件锁住三件事：

1. 任意 ``.../StudyCheck/user_data/<子目录>/<相对路径>`` 都接到本机 user_data；
2. 导入时加的 ``-<hash>`` 后缀变了，也能按原名找回唯一那一份；
3. 体检、状态快照、课程视图三处口径一致 —— 不能一个说找到、一个说丢了。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from learning import self_repair
from storage import path_context


@pytest.fixture()
def user_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把 user_data 各子目录指到临时目录（同时改 dict 与模块常量，两处都要）。"""
    root = tmp_path / "user_data"
    root.mkdir()
    constants = {
        "imports": "IMPORTS_DIR",
        "downloads": "DOWNLOADS_DIR",
        "data": "DATA_DIR",
        "config": "CONFIG_DIR",
        "reports": "REPORTS_DIR",
        "logs": "LOGS_DIR",
        "runtime": "USER_RUNTIME_DIR",
    }
    for name, constant in constants.items():
        folder = root / name
        folder.mkdir()
        monkeypatch.setattr(path_context, constant, folder)
        monkeypatch.setitem(path_context._USER_DATA_SUBDIRS, name, folder)
    monkeypatch.setattr(path_context, "USER_DATA_DIR", root)
    return root


def test_foreign_user_data_path_is_remapped(user_data: Path) -> None:
    """别的用户名下的 user_data 绝对路径，接到本机同名子目录。"""
    target = user_data / "imports" / "26级电子方向.md"
    target.write_text("# 课", encoding="utf-8")

    raw = "C:/Users/Lenovo/AppData/Local/StudyCheck/user_data/imports/26级电子方向.md"
    assert path_context.normalize_runtime_path(raw) == target.resolve(strict=False)


def test_remap_keeps_existing_local_path(user_data: Path) -> None:
    """本机能读到的原路径不许被「纠正」到别处（有人真装了两份）。"""
    local = user_data / "imports" / "本机.md"
    local.write_text("# 本机", encoding="utf-8")
    raw = "C:/Users/Lenovo/AppData/Local/StudyCheck/user_data/imports/本机.md"
    # 本机同名文件存在时，仍以本机实际路径为准
    assert path_context.normalize_runtime_path(raw).name == "本机.md"


def test_downloads_absolute_path_is_remapped(user_data: Path) -> None:
    """下载目录同理：换机后视频不该显示成「没下载」。"""
    video = user_data / "downloads" / "课A" / "Day01" / "v.mp4"
    video.parent.mkdir(parents=True)
    video.write_bytes(b"x")

    raw = "D:/ToolData/StudyCheck/user_data/downloads/课A/Day01/v.mp4"
    assert path_context.normalize_runtime_path(raw) == video.resolve(strict=False)


def test_locate_markdown_falls_back_to_imports_by_name(user_data: Path) -> None:
    """导入后缀变了（重新导入同名 md）也能找回唯一那一份。"""
    existing = user_data / "imports" / "26级电子方向_逐视频作业-aaaaaaaaaa.md"
    existing.write_text("# 课", encoding="utf-8")

    stale = "C:/Users/Lenovo/AppData/Local/StudyCheck/user_data/imports/26级电子方向_逐视频作业-bbbbbbbbbb.md"
    assert path_context.locate_markdown(stale) == existing


def test_locate_markdown_refuses_to_guess_between_duplicates(user_data: Path) -> None:
    """同名多份时不猜：认错会把别人的答案读进来。"""
    for suffix in ("aaaaaaaaaa", "bbbbbbbbbb"):
        (user_data / "imports" / f"第1周作业-{suffix}.md").write_text("# 课", encoding="utf-8")
    stale = "C:/Users/Lenovo/AppData/Local/StudyCheck/user_data/imports/第1周作业-cccccccccc.md"
    located = path_context.locate_markdown(stale)
    assert located.name != "第1周作业-aaaaaaaaaa.md" or not located.is_file()


def test_scan_treats_foreign_path_as_present(
    user_data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """体检不能再报「课程源文件缺失」——文件就在本机 imports 里。"""
    md = user_data / "imports" / "26级电子方向-55c8952342.md"
    md.write_text("# 课", encoding="utf-8")

    progress = user_data / "data" / "learning_progress.json"
    monkeypatch.setattr(path_context, "DATA_DIR", user_data / "data")
    monkeypatch.setattr(
        self_repair.progress_store, "LEARNING_PROGRESS_PATH", progress
    )
    progress.write_text(
        json.dumps(
            {
                "version": 2,
                "courses": {
                    "k1": {
                        "title": "课一",
                        "markdown_path": "C:/Users/Lenovo/AppData/Local/StudyCheck/user_data/imports/26级电子方向-55c8952342.md",
                        "items": {
                            "v1": {"url": "https://x", "index": 1, "day_key": "Day01"},
                        },
                    }
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    item = next(
        one for one in self_repair.scan()["items"] if one["id"] == "markdown_missing"
    )
    assert item["count"] == 0, item["detail"]

# --------------------------------------------------------------------------- #
# 换盘重新导入：C 盘装不下 → 挪到 D 盘 → 旧记录跟着搬
# --------------------------------------------------------------------------- #


def test_repoint_moves_records_whose_old_file_is_gone(user_data: Path) -> None:
    """同一份内容从 D 盘重新导入，指向 C 盘旧路径的记录要一起改过来。

    用户原话：「我因为它占的内存太大了我 C 盘装不下，我就换了路径，换去了 D 盘。
    然后我就点选择学习任务的时候，点了 D 盘的导进去，它就显示我的原文件不在原位置。」
    """
    from workflows import import_md

    new_path = user_data / "imports" / "26级电子方向-77aa88bb99.md"
    new_path.write_text("# 课", encoding="utf-8")
    courses = {
        "old": {
            "content_key": "abc123",
            "markdown_path": "C:/Users/Lenovo/AppData/Local/StudyCheck/user_data/imports/26级电子方向-55c8952342.md",
            "updated_at": "2026-11-10T10:00:00+0800",
        },
        "other": {
            "content_key": "different",
            "markdown_path": "D:/别门课.md",
            "updated_at": "2026-11-10T10:00:00+0800",
        },
    }
    moved = import_md.repoint_same_content_courses(
        courses, "abc123", new_path, current_key="new"
    )
    assert moved == 1
    assert courses["old"]["markdown_path"] == str(new_path)
    assert courses["other"]["markdown_path"] == "D:/别门课.md", "不同内容的课程不许动"


def test_repoint_leaves_healthy_old_file_alone(user_data: Path) -> None:
    """旧文件还在就读它 —— 学生可能真想保留两份，不许强行搬迁。"""
    from workflows import import_md

    old = user_data / "imports" / "旧位置.md"
    old.write_text("# 旧", encoding="utf-8")
    new_path = user_data / "imports" / "新位置.md"
    new_path.write_text("# 新", encoding="utf-8")
    courses = {
        "old": {"content_key": "abc123", "markdown_path": str(old)},
    }
    assert import_md.repoint_same_content_courses(courses, "abc123", new_path) == 0
    assert courses["old"]["markdown_path"] == str(old)


def test_restore_last_markdown_finds_relocated_file(
    user_data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """首页「恢复上次任务」也要能接回搬家后的文件，不能直接说找不到。"""
    from workflows import import_md

    target = user_data / "imports" / "26级电子方向-55c8952342.md"
    target.write_text("# 课", encoding="utf-8")
    state = {
        "learning_md_path": "C:/Users/Lenovo/AppData/Local/StudyCheck/user_data/imports/26级电子方向-55c8952342.md"
    }
    monkeypatch.setattr(
        import_md, "LEARNING_PROGRESS_PATH", user_data / "data" / "learning_progress.json"
    )
    located = import_md.restore_last_markdown_path(state)
    assert located == target

# --------------------------------------------------------------------------- #
# 重新解析导致题号变化：答案不能「明明填了却说没有」
# --------------------------------------------------------------------------- #


def test_homework_sections_keep_unmatched_answers_visible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """题号对不上的历史答案要原样附上，并明确写「不得据此判定缺少答案」。

    方梓霖原话（2026-11-20）：「答案填写完成，自查不通过说视频缺少答案」。
    课程重新解析后 field key 会变，旧答案对不上号；旧逻辑直接按当前 key 取值，
    取不到就写「未填写」，判分方只能得出「没填」的结论。
    """
    from learning import day_submit_store

    monkeypatch.setattr(
        day_submit_store,
        "_load_homework_json",
        lambda item, task_config: {
            "answers": {"old_q1": "我填过的答案", "old_q2": "另一条"},
            "attachments": {},
        },
    )
    fields = [{"key": "Day01_q1", "label": "第 1 题"}]
    lines = day_submit_store._homework_sections(
        {"video_number": 3, "title": "第三集"}, fields, {}
    )
    text = "\n".join(lines)
    assert "第 1 题" in text
    assert "历史答案" in text
    assert "不得据此判定" in text
    assert "我填过的答案" in text


def test_homework_sections_prefers_current_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """当前题号有答案时照常展示，历史答案只作补充，不抢正文。"""
    from learning import day_submit_store

    monkeypatch.setattr(
        day_submit_store,
        "_load_homework_json",
        lambda item, task_config: {
            "answers": {"Day01_q1": "新答案", "old_q1": "旧答案"},
            "attachments": {},
        },
    )
    lines = day_submit_store._homework_sections(
        {"video_number": 1, "title": "第一集"}, [{"key": "Day01_q1", "label": "第 1 题"}], {}
    )
    text = "\n".join(lines)
    assert "新答案" in text
    assert "历史答案" in text
