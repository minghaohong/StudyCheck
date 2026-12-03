"""G1（P11）：学习进度里 markdown_path 串到另一用户目录，播放打不开。

根因：课程 key 是「文件名 + 绝对路径哈希」
（``storage/runtime_utils.learning_course_key``），播放页
（``workflows/playback_page.build_page_context``）把进度里存的
``markdown_path`` 原样传给 ``runtime_context.load_task_config``；
路径指向旧用户目录（报告里是 ``D:\\Users\\牧馬\\...``，文件已不在）
时，算出的 key 对不上真实配置，``FileNotFoundError``。
P08 的自愈只处理「配置缺失经备份恢复」，且同样按传入的 key 去找，
不覆盖「路径本身就是错的」。

修复：两个加载 choke point 先用共用口径
``storage/path_context.locate_markdown`` 归一化——原路径 → 按
user_data 结构重映射（``StudyCheck/user_data`` 后面的部分归位）→
按文件名在 ``imports/`` 兜底；找不到时保持原路径、如实报错。
``course_view.get_learning_course`` 里再加一道有条件迁移：记录的
路径已失效，但定位到的真实文件正文摘要与课程 ``content_key``
一致时，只改 ``markdown_path`` 一个字段，items/completed 一行不动
（报告明确 P176 仍为未完成）；摘要对不上时绝不迁移。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from learning import progress_store
from storage import path_context, runtime_utils, submission_store
from workflows import course_view, playback_page, runtime_context

MD_TEXT = """# 激光焊接 276 集

## 作业填写项

1. 本集学到了什么
2. 焊接时要注意什么

https://www.bilibili.com/video/BV1nkpm6bEPJ/
https://www.bilibili.com/video/BV1nkpm6bEBR/
"""

URL_P176 = "https://www.bilibili.com/video/BV1nkpm6bEPJ/"
URL_DONE = "https://www.bilibili.com/video/BV1nkpm6bEBR/"


@pytest.fixture()
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """把学习进度、任务配置、下载目录、imports 全部钉到临时目录。"""
    user_data = tmp_path / "user_data"
    imports = user_data / "imports"
    imports.mkdir(parents=True)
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
    monkeypatch.setattr(path_context, "IMPORTS_DIR", imports)
    from services import video_service

    monkeypatch.setattr(video_service, "CURRENT_DOWNLOADS_DIR", downloads)
    return tmp_path, user_data, imports, progress_path, config_dir, downloads


def _content_key(md: Path) -> str:
    return runtime_utils.learning_course_content_key(md, submission_store.file_sha256)


def _config(md: Path) -> dict:
    return {
        "generated_by": "codex",
        "source_policy": runtime_context.LEARNING_TASK_CONFIG_SOURCE_POLICY,
        "source_content_key": _content_key(md),
        "video_tasks": [
            {"url": URL_P176, "video_duration_seconds": 300, "title": "P176"},
            {"url": URL_DONE, "video_duration_seconds": 300, "title": "P175"},
        ],
        "homework_fields": [
            {"key": "q1", "label": "本集学到了什么"},
            {"key": "q2", "label": "焊接时要注意什么"},
        ],
    }


def _setup(isolated, *, md_text: str = MD_TEXT) -> tuple[Path, Path, str]:
    """真实 md 在 imports/ 里；记录里的路径指向不存在的旧用户目录。"""
    tmp_path, _user_data, imports, progress_path, config_dir, downloads = isolated
    md = imports / "laser-welding-276.md"
    md.write_text(md_text, encoding="utf-8")
    stale = (
        tmp_path / "old-machine" / "Users" / "牧馬" / "StudyCheck" / "user_data"
        / "imports" / "laser-welding-276.md"
    )
    key = runtime_utils.learning_course_key(md)
    (config_dir / f"{key}_{runtime_context.LEARNING_TASK_CONFIG_NAME}").write_text(
        json.dumps(_config(md), ensure_ascii=False), encoding="utf-8"
    )
    items = {
        runtime_utils.learning_video_id(URL_P176): {
            "url": URL_P176,
            "video_duration_seconds": 300,
            "completed": False,
            "answers": {},
            "task_dir": "",
            "files": [],
        },
        runtime_utils.learning_video_id(URL_DONE): {
            "url": URL_DONE,
            "video_duration_seconds": 300,
            "completed": True,
            "answers": {"q1": "已答"},
            "task_dir": "",
            "files": [],
        },
    }
    course = {
        "markdown_path": str(stale),
        "content_key": _content_key(md),
        "download_dir": str(downloads / key),
        "items": items,
    }
    progress_path.write_text(
        json.dumps({"version": 1, "courses": {key: course}}, ensure_ascii=False), encoding="utf-8"
    )
    return md, stale, key


def _disk_course(isolated, key: str) -> dict:
    _tmp, _ud, _imp, progress_path, _cfg, _dl = isolated
    data = json.loads(progress_path.read_text(encoding="utf-8"))
    return data["courses"][key]


def test_stale_user_dir_path_heals_on_playback_path(isolated) -> None:
    """旧用户目录路径：load + 课程视图都能打开，P176 仍未完成，记录路径已迁移。"""
    md, stale, key = _setup(isolated)

    config = runtime_context.load_task_config(stale)
    assert config["source_content_key"] == _content_key(md)

    view = course_view.get_learning_course(stale, sync=False)
    assert view.get("download_dir")
    p176 = next(e for e in view["items"] if e.get("url") == URL_P176)
    assert p176["completed"] is False
    done = next(e for e in view["items"] if e.get("url") == URL_DONE)
    assert done["completed"] is True

    course = _disk_course(isolated, key)
    assert course["markdown_path"] == str(md)
    assert course["items"][runtime_utils.learning_video_id(URL_P176)]["completed"] is False
    assert course["items"][runtime_utils.learning_video_id(URL_DONE)]["answers"] == {"q1": "已答"}


def test_playback_page_opens_with_stale_path(isolated) -> None:
    """播放页入口：用旧路径的记录也能建出页面上下文，P176 仍未完成。"""
    md, stale, key = _setup(isolated)
    video_id = runtime_utils.learning_video_id(URL_P176)

    ctx = playback_page.build_page_context(
        "token", {"markdown_path": str(stale), "video_id": video_id}
    )
    assert ctx.get("title")
    assert ctx.get("item_id_json") == json.dumps(video_id)
    assert ctx.get("initial_completed") == "false"


def test_same_name_different_content_is_not_healed(isolated) -> None:
    """同名但内容不同：绝不认错文件，加载失败、磁盘记录一行不动。"""
    _tmp, _ud, imports, progress_path, config_dir, _dl = isolated
    original = (
        "＃ 激光焊接 276 集\n\n## 作业填写项\n\n1. 本集学到了什么\n\n"
        "https://www.bilibili.com/video/BV1nkpm6bEPJ/\n"
    )
    md = imports / "laser-welding-276.md"
    md.write_text("＃ 另一门课：完全不一样的内容\n\nhttps://example.com/x\n", encoding="utf-8")
    stale = (
        _tmp / "old-machine" / "Users" / "牧馬" / "StudyCheck" / "user_data"
        / "imports" / "laser-welding-276.md"
    )
    key = runtime_utils.learning_course_key(md)
    course = {
        "markdown_path": str(stale),
        "content_key": "laser-welding-276_" + "0" * 12,
        "download_dir": "",
        "items": {
            runtime_utils.learning_video_id(URL_P176): {
                "url": URL_P176,
                "video_duration_seconds": 300,
                "completed": False,
                "answers": {},
                "task_dir": "",
                "files": [],
            }
        },
    }
    # content_key 写成原始 md 的指纹：与 imports/ 里那份不同内容对不上。
    # 指纹 = 文件名 + 正文 sha256[:12]，文件名必须是原始 md 的 stem，
    # 所以直接对原始文本算摘要再拼，不用 probe 文件（stem 会错）。
    import hashlib

    digest = hashlib.sha256(original.encode("utf-8")).hexdigest()[:12]
    course["content_key"] = f"laser-welding-276_{digest}"
    progress_path.write_text(
        json.dumps({"version": 1, "courses": {key: course}}, ensure_ascii=False), encoding="utf-8"
    )
    before = progress_path.read_bytes()

    with pytest.raises(FileNotFoundError):
        runtime_context.load_task_config(stale)
    with pytest.raises(FileNotFoundError):
        course_view.get_learning_course(stale, sync=False)
    assert progress_path.read_bytes() == before


def test_unlocatable_path_fails_closed(isolated) -> None:
    """哪都找不到：行为与修复前一致（FileNotFoundError），不伪造成功。"""
    md, stale, key = _setup(isolated)
    (isolated[2] / "laser-welding-276.md").unlink()
    (isolated[4] / f"{key}_{runtime_context.LEARNING_TASK_CONFIG_NAME}").unlink()
    before = isolated[3].read_bytes()

    with pytest.raises(FileNotFoundError):
        runtime_context.load_task_config(stale)
    with pytest.raises(FileNotFoundError):
        course_view.get_learning_course(stale, sync=False)
    assert isolated[3].read_bytes() == before
