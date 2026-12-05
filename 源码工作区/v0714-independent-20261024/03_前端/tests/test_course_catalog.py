"""课程册一期服务层测试（services/course_catalog.py）。

全部用 pytest 临时目录与合成数据，无真实网络访问，不碰真实进度文件与
真实下载目录（progress_store.LEARNING_PROGRESS_PATH 与
video_service.CURRENT_DOWNLOADS_DIR 都 monkeypatch 到 tmp_path）。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from learning import progress_store
from services import course_catalog, video_service
from storage import runtime_utils

BIG = 40 * 1024  # >= 32 KB：算已下载的真视频
SMALL = 128  # 0 字节空壳 / 半截文件的代表：不算已下载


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
    small_file_episode: int = 0,
) -> tuple[dict[str, Any], Path, str]:
    """一门本地课：md + 进度 + 下载目录。

    集 1..downloaded 有 >= 32 KB 视频；small_file_episode 指定那集只放
    128 字节小文件；其余集无文件。watched / homework_filled 按集号从前往后算。
    """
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
        elif index == small_file_episode:
            _write(video_path, SMALL)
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
    # 作业与任务书：删视频时必须原样保留。
    homework_dir = download_dir / "Day01" / ("Video001_" + title) / "homework"
    homework_file = _write(homework_dir / "answer.json", 128)
    task_config = _write(download_dir / "task_config.json", 64)
    course = {
        "title": title,
        "markdown_path": str(md_path),
        "items": items,
        "updated_at": "2026-12-04 10:00:00",
    }
    progress = {"courses": {course_key: course}}
    env["progress_path"].write_text(json.dumps(progress, ensure_ascii=False), encoding="utf-8")
    return progress, md_path, course_key


def _library_item(title: str = "仪器上位机C++与Qt", **overrides: Any) -> dict[str, Any]:
    item = {
        "library_item_id": "cpp-qt-124",
        "course_key": "cpp-qt-124",
        "title": title,
        "episode_count": 3,
        "estimated_hours": 8.0,
        "difficulty": "B",
        "audience_text": "测试学生",
        "visibility_school": "广州新华学院",
        "status": "listed",
    }
    item.update(overrides)
    return item


def _claim(**overrides: Any) -> dict[str, Any]:
    claim = {
        "claim_id": "CLM-TEST-0001",
        "library_item_id": "cpp-qt-124",
        "course_key": "cpp-qt-124",
        "status": "active",
        "status_label": "进行中",
        "deadline_at": "2026-12-19T00:00:00+08:00",
        "school_name": "广州新华学院",
    }
    claim.update(overrides)
    return claim


def _entries(env, progress, items=None, claims=None):
    catalog = course_catalog.build_catalog(items or [], claims or [], progress)
    return catalog


def test_build_catalog_aggregates_progress_and_downloads(env):
    progress, _md, _key = _make_course(env)
    catalog = _entries(env, progress, [_library_item()], [_claim()])
    assert catalog["total_courses"] == 1
    entry = catalog["entries"][0]
    assert entry["title"] == "仪器上位机C++与Qt"
    assert entry["course_key"] == "cpp-qt-124"  # 库 course_key 优先于本地哈希 key
    assert entry["progress_completed"] == 2 and entry["progress_total"] == 3
    assert entry["progress_percent"] == 66
    assert entry["downloaded_count"] == 2 and entry["total_videos"] == 3
    assert entry["downloaded_bytes"] == 2 * BIG
    assert entry["status"] == "进行中"
    assert entry["school"] == "广州新华学院"
    assert entry["difficulty"] == "B"
    assert entry["has_local_course"] is True
    assert entry["teacher"] == ""  # 服务端学生侧条目不带教师字段，不编
    assert catalog["total_downloaded_bytes"] == 2 * BIG


def test_small_file_not_counted_as_downloaded(env):
    progress, _md, _key = _make_course(env, downloaded=1, small_file_episode=2)
    catalog = _entries(env, progress, [_library_item()], [_claim()])
    entry = catalog["entries"][0]
    assert entry["downloaded_count"] == 1, "128 字节半截文件不算已下载（>= 32 KB 口径）"
    assert entry["downloaded_bytes"] == BIG


def test_library_only_entry_without_local_course(env):
    catalog = _entries(env, {"courses": {}}, [_library_item()], [_claim()])
    entry = catalog["entries"][0]
    assert entry["status"] == "未开始"
    assert entry["has_local_course"] is False
    assert entry["downloaded_count"] == 0 and entry["downloaded_bytes"] == 0


def test_local_only_course_appears_without_library_item(env):
    progress, _md, key = _make_course(env)
    catalog = _entries(env, progress, [], [])
    assert catalog["total_courses"] == 1
    entry = catalog["entries"][0]
    assert entry["course_key"] == key  # 本地-only 的课用本地 key
    assert entry["status"] == "进行中"


def test_completed_definition_all_watched_and_homework_filled(env):
    progress, _md, _key = _make_course(env, watched=3, homework_filled=3)
    catalog = _entries(env, progress, [_library_item()], [_claim()])
    entry = catalog["entries"][0]
    assert entry["is_completed"] is True
    assert entry["status"] == "已完成"


def test_not_completed_when_homework_missing(env):
    progress, _md, _key = _make_course(env, watched=3, homework_filled=2)
    catalog = _entries(env, progress, [_library_item()], [_claim()])
    entry = catalog["entries"][0]
    assert entry["is_completed"] is False
    assert entry["status"] == "进行中"


def test_claim_status_badges(env):
    progress, _md, _key = _make_course(env)
    withdrawn = _entries(env, progress, [_library_item()], [_claim(status="withdrawn")])
    assert withdrawn["entries"][0]["status"] == "已退回"
    overdue = _entries(env, progress, [_library_item()], [_claim(status="overdue")])
    assert overdue["entries"][0]["status"] == "已逾期"
    abandoned = _entries(env, progress, [_library_item()], [_claim(status="abandoned")])
    assert abandoned["entries"][0]["status"] == "已放弃"


def test_filter_and_sort(env):
    progress, _md, _key = _make_course(env, title="仪器上位机C++与Qt")
    progress2, _md2, _key2 = _make_course(env, title="激光焊接到OCT")
    merged = {"courses": {**progress["courses"], **progress2["courses"]}}
    catalog = course_catalog.build_catalog([], [], merged)
    assert catalog["total_courses"] == 2
    by_size = course_catalog.filter_catalog(catalog["entries"], sort="size")
    assert by_size[0]["downloaded_bytes"] >= by_size[1]["downloaded_bytes"]
    by_keyword = course_catalog.filter_catalog(catalog["entries"], keyword="激光")
    assert [e["title"] for e in by_keyword] == ["激光焊接到OCT"]
    by_status = course_catalog.filter_catalog(catalog["entries"], status="进行中")
    assert len(by_status) == 2
    by_status_none = course_catalog.filter_catalog(catalog["entries"], status="已完成")
    assert by_status_none == []


def test_favorite_and_last_accessed_are_local_only(env):
    progress, _md, _key = _make_course(env)
    course_catalog.set_favorite("cpp-qt-124", True)
    course_catalog.record_access("cpp-qt-124")
    catalog = _entries(env, progress, [_library_item()], [_claim()])
    entry = catalog["entries"][0]
    assert entry["favorite"] is True
    assert entry["last_accessed_at"] != ""
    fav_only = course_catalog.filter_catalog(catalog["entries"], favorite_only=True)
    assert len(fav_only) == 1
    course_catalog.set_favorite("cpp-qt-124", False)
    catalog2 = _entries(env, progress, [_library_item()], [_claim()])
    assert catalog2["entries"][0]["favorite"] is False


def test_detail_episode_watch_states(env):
    progress, _md, _key = _make_course(env, watched=1, homework_filled=1)
    course = next(iter(progress["courses"].values()))
    course["items"]["v02"]["watch_summary"] = {
        "effective_watch_seconds": 120,
        "effective_watch_ratio": 0.2,
    }
    detail = course_catalog.course_detail("cpp-qt-124", [_library_item()], [_claim()], progress)
    assert detail["entry"]["title"] == "仪器上位机C++与Qt"
    episodes = detail["episodes"]
    assert [e["position"] for e in episodes] == [1, 2, 3]
    assert episodes[0]["watch_state"] == "看完"
    assert episodes[1]["watch_state"] == "在看"
    assert episodes[2]["watch_state"] == "未看"
    assert episodes[0]["downloaded"] is True and episodes[0]["size_bytes"] == BIG
    assert episodes[2]["downloaded"] is False and episodes[2]["size_bytes"] == 0
    assert episodes[0]["declared_seconds"] == 600


def test_delete_dry_run_counts_but_changes_nothing(env):
    progress, md_path, _key = _make_course(env)
    plan = course_catalog.delete_course_videos(
        "cpp-qt-124", library_items=[_library_item()], claims=[_claim()],
        progress=progress, dry_run=True,
    )
    assert plan["ok"] is True and plan["dry_run"] is True
    assert plan["file_count"] == 2 and plan["freed_bytes"] == 2 * BIG
    assert "进度" in plan["kept"]
    # dry-run 后文件必须还在
    course = next(iter(progress["courses"].values()))
    for item in course["items"].values():
        for raw in item["files"]:
            assert Path(raw).is_file()


def test_delete_moves_to_trash_and_keeps_homework_and_progress(env):
    progress, md_path, key = _make_course(env)
    course = next(iter(progress["courses"].values()))
    before_completed = [item["completed"] for item in course["items"].values()]
    result = course_catalog.delete_course_videos(
        "cpp-qt-124", library_items=[_library_item()], claims=[_claim()], progress=progress,
    )
    assert result["ok"] is True
    assert result["deleted_count"] == 2 and result["freed_bytes"] == 2 * BIG
    assert result["trash_dirs"], "整课删必须走 _trash，不直接删"
    assert "_trash" in result["trash_dirs"][0]
    # 视频文件已不在原位置，但进了回收站
    for item in course["items"].values():
        for raw in item["files"]:
            assert not Path(raw).exists()
    trash_files = list(Path(result["trash_dirs"][0]).glob("*.mp4"))
    assert len(trash_files) == 1, "第一组回收站里应只有 v01 的一个视频文件"
    # 任务书 / 作业 / md 必须原样保留
    assert md_path.is_file()
    download_dir = env["downloads"] / key
    assert (download_dir / "task_config.json").is_file()
    assert list(download_dir.rglob("answer.json")), "作业答案必须保留"
    # 进度记录不受影响：completed 与 watch_summary 原样保留
    saved = json.loads(env["progress_path"].read_text(encoding="utf-8"))
    saved_course = next(iter(saved["courses"].values()))
    assert [item["completed"] for item in saved_course["items"].values()] == before_completed
    assert all(item["files"] == [] for item in saved_course["items"].values())
    # 删后重算：已下载回到 0
    assert result["entry"] is not None
    assert result["entry"]["downloaded_count"] == 0


def test_delete_single_episode_only(env):
    progress, _md, _key = _make_course(env)
    result = course_catalog.delete_course_videos(
        "cpp-qt-124", ["v01"], library_items=[_library_item()], claims=[_claim()],
        progress=progress,
    )
    assert result["ok"] is True and result["deleted_count"] == 1
    detail = course_catalog.course_detail("cpp-qt-124", [_library_item()], [_claim()], progress)
    states = {e["id"]: e["downloaded"] for e in detail["episodes"]}
    assert states == {"v01": False, "v02": True, "v03": False}


def test_delete_refuses_when_downloading(env):
    progress, _md, _key = _make_course(env)
    with pytest.raises(ValueError, match="下载"):
        course_catalog.delete_course_videos(
            "cpp-qt-124", library_items=[_library_item()], claims=[_claim()],
            progress=progress, downloading=True,
        )


def test_delete_unknown_episode_rejected(env):
    progress, _md, _key = _make_course(env)
    with pytest.raises(ValueError, match="找不到"):
        course_catalog.delete_course_videos(
            "cpp-qt-124", ["v99"], library_items=[_library_item()], claims=[_claim()],
            progress=progress, dry_run=True,
        )


def test_delete_keeps_resume_part_but_removes_stale_part(env):
    progress, md_path, key = _make_course(env)
    download_dir = env["downloads"] / key
    course = next(iter(progress["courses"].values()))
    task1 = Path(course["items"]["v01"]["task_dir"])
    task3 = Path(course["items"]["v03"]["task_dir"])
    # v01：成品在，.mp4.part 是陈旧残留 → 应删；另有一个 .part.alt* 落选候选 → 应删
    _write(task1 / "video.mp4.part", 1024)
    _write(task1 / "video.mp4.part.alt0", 512)
    # v03：成品不在，.mp4.part 是断点续传 → 应保留（v03 本身没删）
    _write(task3 / "video.mp4.part", 2048)
    result = course_catalog.delete_course_videos(
        "cpp-qt-124", ["v01"], library_items=[_library_item()], claims=[_claim()],
        progress=progress,
    )
    assert result["ok"] is True
    assert not (task1 / "video.mp4.part").exists()
    assert not (task1 / "video.mp4.part.alt0").exists()
    assert (task3 / "video.mp4.part").is_file(), "未删集的断点续传 .part 必须保留"


def test_cleanup_residue_dry_run_and_real(env):
    root = env["downloads"]
    course_dir = root / "some-course"
    _write(course_dir / "Day01" / "Video001_x" / "video.mp4", BIG)
    _write(course_dir / "Day01" / "Video001_x" / "video.mp4.part.alt0", 512)
    _write(course_dir / "Day01" / "Video001_x" / "video.mp4.part", 1024)
    _write(course_dir / "Day01" / "Video002_y" / "video.mp4.part", 2048)  # 无成品，保留
    _write(course_dir / "Day01" / "Video002_y" / "other.tmp", 100)
    plan = course_catalog.cleanup_residue(dry_run=True)
    assert plan["deleted_count"] == 3, "alt* + 陈旧 .part + .tmp，共 3 个"
    assert plan["freed_bytes"] == 512 + 1024 + 100
    assert (course_dir / "Day01" / "Video001_x" / "video.mp4.part.alt0").is_file(), "dry-run 不删"
    done = course_catalog.cleanup_residue()
    assert done["deleted_count"] == 3
    assert not (course_dir / "Day01" / "Video001_x" / "video.mp4.part.alt0").exists()
    assert (course_dir / "Day01" / "Video002_y" / "video.mp4.part").is_file(), "断点续传保留"
    assert (course_dir / "Day01" / "Video001_x" / "video.mp4").is_file(), "成品绝不动"


def test_cleanup_residue_parity_with_existing_cleaners(env):
    """残留判定与两个现成清理函数同口径：同一夹具，两边删出的集合必须一致。"""
    from services import douyin_service

    root = env["downloads"]
    twin_a = root / "twin-a"
    twin_b = root / "twin-b"
    for twin in (twin_a, twin_b):
        _write(twin / "Day01" / "Video001_x" / "video.mp4", BIG)
        _write(twin / "Day01" / "Video001_x" / "video.mp4.part.alt0", 512)
        _write(twin / "Day01" / "Video001_x" / "video.mp4.part", 1024)
        _write(twin / "Day01" / "Video002_y" / "video.mp4.part", 2048)
        _write(twin / "Day01" / "Video002_y" / "other.tmp", 100)
    mine = course_catalog.cleanup_residue(downloads_root=twin_a)
    deleted_a = {Path(p).name for p in mine["deleted"]}
    before_b = {str(p) for p in twin_b.rglob("*") if p.is_file()}
    legacy1 = video_service.cleanup_course_download_partials(twin_b)
    legacy2 = douyin_service.cleanup_stale_candidate_parts(twin_b)
    after_b = {str(p) for p in twin_b.rglob("*") if p.is_file()}
    deleted_b = {Path(p).name for p in before_b - after_b}
    assert deleted_a == deleted_b, f"课程册残留判定与现成清理函数不一致：{deleted_a} vs {deleted_b}"


def test_cleanup_residue_refuses_when_downloading(env):
    with pytest.raises(ValueError, match="下载"):
        course_catalog.cleanup_residue(downloading=True)


def test_trash_prune_keeps_fresh_removes_expired(env):
    root = env["downloads"] / "_trash"
    old_group = root / "20261120_000000_delete_old"
    fresh_group = root / "20261204_100000_delete_new"
    _write(old_group / "video.mp4", BIG)
    _write(fresh_group / "video.mp4", BIG)
    old_time = 1700000000.0  # 2023-11-14，远超 7 天
    os.utime(old_group, (old_time, old_time))
    os.utime(old_group / "video.mp4", (old_time, old_time))
    result = course_catalog.prune_expired_trash()
    assert result["pruned"] == 1
    assert not old_group.exists()
    assert fresh_group.exists()


def test_trash_restore_roundtrip(env):
    progress, _md, key = _make_course(env)
    course_catalog.delete_course_videos(
        "cpp-qt-124", ["v01"], library_items=[_library_item()], claims=[_claim()],
        progress=progress,
    )
    groups = course_catalog.trash_list()
    assert len(groups) == 1 and groups[0]["has_manifest"] is True
    restored = course_catalog.restore_trash(groups[0]["name"])
    assert restored["ok"] is True and restored["restored_count"] == 1
    detail = course_catalog.course_detail("cpp-qt-124", [_library_item()], [_claim()], progress)
    states = {e["id"]: e["downloaded"] for e in detail["episodes"]}
    assert states["v01"] is True, "恢复后 Y02 重扫口径应重新认出该集已下载"


def test_trash_restore_without_manifest_fails(env):
    root = env["downloads"] / "_trash"
    _write(root / "20261204_100000_delete_legacy" / "video.mp4", BIG)
    with pytest.raises(ValueError, match="恢复记录"):
        course_catalog.restore_trash("20261204_100000_delete_legacy")


def test_empty_trash_dry_run_and_real(env):
    root = env["downloads"] / "_trash"
    _write(root / "g1" / "video.mp4", BIG)
    _write(root / "g2" / "video.mp4", BIG)
    plan = course_catalog.empty_trash(dry_run=True)
    assert plan["deleted_count"] == 2 and plan["freed_bytes"] == 2 * BIG
    assert (root / "g1").exists(), "dry-run 不删"
    done = course_catalog.empty_trash()
    assert done["deleted_count"] == 2
    assert not list(root.iterdir())


def test_batch_partial_failure_does_not_stop_others(env):
    progress, _md, _key = _make_course(env)
    result = course_catalog.delete_batch(
        ["cpp-qt-124", "no-such-course"],
        library_items=[_library_item()], claims=[_claim()], progress=progress,
    )
    assert result["ok"] is False
    assert len(result["results"]) == 2
    assert result["results"][0]["ok"] is True
    assert result["results"][1]["ok"] is False
    assert result["deleted_count"] == 2


def test_storage_overview(env):
    progress, _md, _key = _make_course(env)
    overview = course_catalog.storage_overview([_library_item()], [_claim()], progress)
    assert overview["total_downloaded_bytes"] == 2 * BIG
    assert overview["free_bytes"] > 0
    assert overview["downloads_root"] == str(env["downloads"])
    assert overview["ranking"][0]["course_key"] == "cpp-qt-124"
    assert overview["trash"] == []
