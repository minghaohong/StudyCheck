"""附件路径穿越与文件名处理（2026-11-04，测试小组 T3）。

学生可以给作业加附件：文件名来自浏览器（不可信），`saved_path` 来自前端（也不可信）。
这组用例专门打「能不能写到作业目录之外」和「能不能读到别的文件」。
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from learning import progress_store  # noqa: E402
from web_desktop import actions  # noqa: E402


@pytest.fixture()
def env(tmp_path, monkeypatch):
    task_dir = tmp_path / "Day01" / "Video001_电阻"
    homework_dir = task_dir / "homework"
    homework_dir.mkdir(parents=True)
    (homework_dir / "student_work.json").write_text('{"answers": {}}', encoding="utf-8")
    (tmp_path / "secret.txt").write_text("不该被读到", encoding="utf-8")

    item = {
        "id": "video-0001",
        "title": "电阻",
        "task_dir": str(task_dir),
        "url": "",
        "active": True,
    }
    markdown = tmp_path / "电路基础.md"
    markdown.write_text("# 电路基础\n", encoding="utf-8")
    course = {"items": [item], "download_dir": str(tmp_path)}

    monkeypatch.setattr(actions, "_current_course", lambda *a, **k: (markdown, course))
    monkeypatch.setattr(progress_store, "task_config", lambda _p: {"homework_fields": []})
    return SimpleNamespace(tmp_path=tmp_path, task_dir=task_dir, homework_dir=homework_dir,
                           item=item, markdown=markdown)


@pytest.mark.parametrize("saved_path", [
    "../secret.txt",
    "../../secret.txt",
    "..\\secret.txt",
    "/etc/passwd",
    str(Path("C:/Windows/win.ini")),
])
def test_preview_rejects_paths_outside_homework_dir(env, saved_path) -> None:
    with pytest.raises(ValueError):
        actions.preview_homework_file("video-0001", "q1", saved_path)


def test_preview_rejects_absolute_path_even_when_it_exists(env) -> None:
    """绝对路径即使真实存在也必须拒绝，否则等于任意文件读取。"""
    with pytest.raises(ValueError) as excinfo:
        actions.preview_homework_file("video-0001", "q1", str(env.tmp_path / "secret.txt"))
    assert "路径" in str(excinfo.value)


def test_preview_rejects_unsupported_suffix_inside_dir(env) -> None:
    target = env.homework_dir / "payload.exe"
    target.write_bytes(b"MZ")
    with pytest.raises(ValueError) as excinfo:
        actions.preview_homework_file("video-0001", "q1", "payload.exe")
    assert "暂不支持预览" in str(excinfo.value)


def test_preview_reports_missing_file_clearly(env) -> None:
    with pytest.raises(ValueError) as excinfo:
        actions.preview_homework_file("video-0001", "q1", "nope.png")
    assert "不存在" in str(excinfo.value)
