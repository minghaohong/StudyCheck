"""课程册“书本式”测试（书架首页 + 打开一本书 + 一人多选）。

只测 services/course_catalog.py 的新增面：选课判定（selected）、已选汇总
（selected_count / select_limit）、分架（split_shelves）、详情入口输入
（markdown_path + course_key + 每集 homework_status）。

全部用 pytest 临时目录与合成数据，无真实网络访问，不碰真实进度文件与
真实下载目录（与 test_course_catalog.py 同款夹具口径）。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from learning import progress_store
from services import course_catalog, video_service
from storage import runtime_utils

BIG = 40 * 1024  # >= 32 KB：算已下载的真视频


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    monkeypatch.setattr(video_service, "CURRENT_DOWNLOADS_DIR", downloads)
    progress_path = tmp_path / "learning_progress.json"
    monkeypatch.setattr(progress_store, "LEARNING_PROGRESS_PATH", progress_path)
    monkeypatch.setattr(course_catalog, "prefs_path", lambda: tmp_path / "catalog_prefs.json")
    return {"tmp": tmp_path, "downloads": downloads, "progress_path": progress_path}


def _write(path: Path, size: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x00" * size)
    return path


def _make_course(
    env: dict[str, Any],
    *,
    title: str = "仪器上位机C++与Qt",
    episodes: int = 3,
    watched: int = 2,
    homework_filled: int = 2,
    downloaded: int = 2,
) -> tuple[dict[str, Any], Path, str]:
    tmp_path = env["tmp"]
    downloads = env["downloads"]
    md_path = tmp_path / "imports" / f"{title}.md"
    _write(md_path, 64)
    course_key = runtime_utils.learning_course_key(md_path)
    download_dir = downloads / course_key
    items: dict[str, Any] = {}
    for index in range(1, episodes + 1):
        video_id = f"v{index:02d}"
        task_dir = download_dir / "Day01" / f"Video{index:03d}_{title}"
        video_path = task_dir / "video.mp4"
        files: list[str] = []
        if index <= downloaded:
            _write(video_path, BIG)
            files.append(str(video_path))
        items[video_id] = {
            "index": index,
            "video_number": index,
            "title": f"视频 {index}",
            "day_key": "day01",
            "day_label": "第 1 天",
            "url": f"https://www.bilibili.com/video/BV1test{index}/",
            "completed": index <= watched,
            "homework_status": "filled" if index <= homework_filled else "not_started",
            "video_duration_seconds": 600,
            "files": files,
            "task_dir": str(task_dir),
        }
    course = {
        "title": title,
        "markdown_path": str(md_path),
        "items": items,
        "updated_at": "2026-12-04 10:00:00",
    }
    progress = {"courses": {course_key: course}}
    env["progress_path"].write_text(json.dumps(progress, ensure_ascii=False), encoding="utf-8")
    return progress, md_path, course_key


def _library_item(item_id: str = "cpp-qt-124", title: str = "仪器上位机C++与Qt") -> dict[str, Any]:
    return {
        "library_item_id": item_id,
        "course_key": item_id,
        "title": title,
        "episode_count": 3,
        "estimated_hours": 8.0,
        "difficulty": "B",
        "audience_text": "测试学生",
        "visibility_school": "广州新华学院",
        "status": "listed",
    }


def _claim(item_id: str = "cpp-qt-124", status: str = "active") -> dict[str, Any]:
    return {
        "claim_id": "CLM-TEST-" + item_id,
        "library_item_id": item_id,
        "course_key": item_id,
        "status": status,
        "status_label": status,
        "deadline_at": "2026-12-19T00:00:00+08:00",
        "school_name": "广州新华学院",
    }


def _entries(env, progress, items=None, claims=None):
    return course_catalog.build_catalog(items or [], claims or [], progress)


@pytest.mark.parametrize(
    "status,expected",
    [
        ("active", True),
        ("extended", True),
        ("overdue", True),
        ("completed", True),
        ("withdrawn", False),
        ("abandoned", False),
    ],
)
def test_selected_from_claim_status(env, status, expected):
    progress, _md, _key = _make_course(env)
    catalog = _entries(env, progress, [_library_item()], [_claim(status=status)])
    entry = catalog["entries"][0]
    assert entry["selected"] is expected, f"认领状态 {status} 的 selected 应为 {expected}"


def test_not_selected_without_claim(env):
    progress, _md, _key = _make_course(env)
    catalog = _entries(env, progress, [_library_item()], [])
    assert catalog["entries"][0]["selected"] is False, "没有认领的书不能算已选"


def test_selected_count_and_limit(env):
    progress, _md, _key = _make_course(env)
    items = [
        _library_item("cpp-qt-124", "仪器上位机C++与Qt"),
        _library_item("stm32-012", "STM32 板载开发"),
        _library_item("fpga-011", "FPGA 板载开发"),
    ]
    claims = [_claim("cpp-qt-124", "active"), _claim("stm32-012", "withdrawn")]
    catalog = _entries(env, progress, items, claims)
    assert catalog["select_limit"] == 3, "选课上限与学习库 LIBRARY_MAX_ACTIVE 同值 3"
    assert course_catalog.SELECT_LIMIT == 3
    assert catalog["selected_count"] == 1, "只有 active 的那门算已选，withdrawn 不算"
    selected = [entry for entry in catalog["entries"] if entry["selected"]]
    assert [entry["course_key"] for entry in selected] == ["cpp-qt-124"]


def test_split_shelves(env):
    progress, _md, _key = _make_course(env)
    items = [
        _library_item("cpp-qt-124", "仪器上位机C++与Qt"),
        _library_item("stm32-012", "STM32 板载开发"),
    ]
    claims = [_claim("cpp-qt-124", "active")]
    catalog = _entries(env, progress, items, claims)
    shelves = course_catalog.split_shelves(catalog["entries"])
    assert [entry["course_key"] for entry in shelves["mine"]] == ["cpp-qt-124"]
    assert [entry["course_key"] for entry in shelves["library"]] == ["stm32-012"]


def test_split_shelves_local_only_goes_to_library(env):
    progress, _md, key = _make_course(env)
    catalog = _entries(env, progress, [], [])
    shelves = course_catalog.split_shelves(catalog["entries"])
    assert shelves["mine"] == []
    assert len(shelves["library"]) == 1
    assert shelves["library"][0]["course_key"] == key, "本地-only 的课没有认领，进书库不进我的书架"


def test_split_shelves_empty(env):
    shelves = course_catalog.split_shelves([])
    assert shelves == {"mine": [], "library": []}


def test_selected_prefers_active_claim_over_withdrawn(env):
    """退回后重选：同一门课先有一条 withdrawn 认领、再有一条 active 认领，
    无论列表顺序如何，都算已选，且 claim_id 必须是 active 那条的
    （取消选课按钮要拿这条 id 去调 withdraw，拿旧的会被后端 409 拒掉）。"""
    progress, _md, _key = _make_course(env)
    old = _claim(status="withdrawn")
    old["claim_id"] = "CLM-OLD"
    old["claimed_at"] = "2026-12-05T10:00:00+08:00"
    new = _claim(status="active")
    new["claim_id"] = "CLM-NEW"
    new["claimed_at"] = "2026-12-05T16:32:30+08:00"
    for claims in ([old, new], [new, old]):
        catalog = _entries(env, progress, [_library_item()], claims)
        entry = catalog["entries"][0]
        assert entry["selected"] is True, "退回后重选的课必须算已选"
        assert entry["claim_id"] == "CLM-NEW", "取消选课按钮必须拿 active 认领的 id"
        assert catalog["selected_count"] == 1
    detail = course_catalog.course_detail("cpp-qt-124", [_library_item()], [old, new], progress)
    assert detail["entry"]["selected"] is True
    assert detail["entry"]["claim_id"] == "CLM-NEW"


def test_withdrawn_only_status_still_withdrawn(env):
    """只有一条 withdrawn 认领时，状态章仍是“已退回”，不是“进行中”。
    （fix2 只把 active 认领传给 build_entry，丢了这条状态信息；fix3 起
    状态章看最新认领、已选看当前认领。）"""
    progress, _md, _key = _make_course(env)
    catalog = _entries(env, progress, [_library_item()], [_claim(status="withdrawn")])
    entry = catalog["entries"][0]
    assert entry["status"] == "已退回"
    assert entry["selected"] is False


def test_multi_claim_status_follows_latest_active(env):
    """退回后重选：状态章跟最新那条 active 认领走（进行中），已选与 claim_id
    也跟它走；顺序换过来结果一样。"""
    progress, _md, _key = _make_course(env)
    old = _claim(status="withdrawn")
    old["claim_id"] = "CLM-OLD"
    old["claimed_at"] = "2026-12-05T10:00:00+08:00"
    new = _claim(status="active")
    new["claim_id"] = "CLM-NEW"
    new["claimed_at"] = "2026-12-05T16:32:30+08:00"
    for claims in ([old, new], [new, old]):
        catalog = _entries(env, progress, [_library_item()], claims)
        entry = catalog["entries"][0]
        assert entry["status"] == "进行中"
        assert entry["selected"] is True
        assert entry["claim_id"] == "CLM-NEW"
    detail = course_catalog.course_detail("cpp-qt-124", [_library_item()], [old, new], progress)
    assert detail["entry"]["status"] == "进行中"
    assert detail["entry"]["selected"] is True
    assert detail["entry"]["claim_id"] == "CLM-NEW"


def test_detail_carries_homework_entry_inputs(env):
    progress, md_path, _key = _make_course(env)
    detail = course_catalog.course_detail("cpp-qt-124", [_library_item()], [_claim()], progress)
    entry = detail["entry"]
    assert entry["markdown_path"] == str(md_path), "作业入口要调 assignments/activate，需课程 markdown_path"
    assert entry["course_key"] == "cpp-qt-124"
    assert entry["selected"] is True
    assert len(detail["episodes"]) == 3
    for episode in detail["episodes"]:
        assert episode["homework_status"] in ("filled", "not_started"), "每集都要带作业状态，书里才画得出来"
    assert detail["episodes"][0]["homework_status"] == "filled"
    assert detail["episodes"][2]["homework_status"] == "not_started"
