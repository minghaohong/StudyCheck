"""升级平滑性 + 开机全量体检/修复的回归护栏（2026-11-13）。

两条都是学生当场提的要求：

1. 「更新软件时不能有差错，要平移替换」——装完新版却还跑旧版本，
   因为 `current.json` 指针停在旧热更新版本，启动器把控制权交了回去。
2. 「前端有一个更新后打开软件的修复，要全量扫，有问题就调用他本地的 codex 修复」
   —— 见 `learning/self_repair.py`。

本文件锁住：接管只向新、体检只读、修复只补不覆盖、单项失败不拖垮整体。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from learning import self_repair
from workflows import runtime_context
from learning import progress_store


# --------------------------------------------------------------------------- #
# 1. 版本指针接管
# --------------------------------------------------------------------------- #


def _make_layout(tmp_path: Path, pointer_version: str) -> tuple[Path, Path]:
    """造一个「安装目录 + 热更新层」的最小布局，返回 (base, installed_exe)。"""
    from update import version_manager

    base = tmp_path / "app"
    base.mkdir()
    installed_dir = base / "system"
    installed_dir.mkdir()
    installed_exe = installed_dir / "StudyCheck.exe"
    installed_exe.write_bytes(b"MZ")  # 只要是个文件即可，接管不校验内容

    old_dir = version_manager.version_dir(base, pointer_version)
    old_dir.mkdir(parents=True)
    old_exe = old_dir / "StudyCheck.exe"
    old_exe.write_bytes(b"MZ")

    (base / "current.json").write_text(
        json.dumps(
            {
                "version": pointer_version,
                "path": str(old_dir),
                "exe": str(old_exe),
                "activated_at": "2026-11-04T10:28:13+0800",
                "previous": {},
                "fail_count": 0,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return base, installed_exe


def test_fresh_install_takes_over_stale_pointer(tmp_path: Path) -> None:
    """装完新版，指针还停在旧热更新版本 → 新版必须接管，而不是被交接回旧版。"""
    from update import version_manager

    base, installed_exe = _make_layout(tmp_path, "0.9.11.2")
    plan = version_manager.startup_plan(base, installed_exe, running_version="0.10.1")
    assert plan["action"] == "continue", "不能把自己的启动权交回旧版本"
    assert plan["reason"] == "fresh_install_takes_over"
    current = version_manager.read_current(base)
    assert current["version"] == "0.10.1"
    assert Path(current["exe"]) == installed_exe
    # 旧版本记进 previous，新版本万一打不开还能回滚
    assert current["previous"]["version"] == "0.9.11.2"
    assert current["fail_count"] == 0


def test_pointer_never_downgraded(tmp_path: Path) -> None:
    """指针比当前程序新 → 不接管，照旧交接（绝不把学生退回旧版）。"""
    from update import version_manager

    base, installed_exe = _make_layout(tmp_path, "0.11.0")
    plan = version_manager.startup_plan(base, installed_exe, running_version="0.10.1")
    assert plan["action"] == "handoff"
    assert plan["reason"] == "pointer_points_elsewhere"
    assert version_manager.read_current(base)["version"] == "0.11.0"


def test_exe_inside_versions_dir_does_not_take_over(tmp_path: Path) -> None:
    """热更新层里的 exe 不参与接管，否则会自己指自己。"""
    from update import version_manager

    base, _installed = _make_layout(tmp_path, "0.9.11.2")
    other_dir = version_manager.version_dir(base, "0.9.20")
    other_dir.mkdir(parents=True)
    other_exe = other_dir / "StudyCheck.exe"
    other_exe.write_bytes(b"MZ")
    plan = version_manager.startup_plan(base, other_exe, running_version="0.10.1")
    assert plan["reason"] != "fresh_install_takes_over"
    assert version_manager.read_current(base)["version"] == "0.9.11.2"


def test_no_running_version_keeps_old_behaviour(tmp_path: Path) -> None:
    """没传 running_version 时行为完全不变（老调用点不受影响）。"""
    from update import version_manager

    base, installed_exe = _make_layout(tmp_path, "0.9.11.2")
    plan = version_manager.startup_plan(base, installed_exe)
    assert plan["action"] == "handoff"


# --------------------------------------------------------------------------- #
# 2. 体检：只读
# --------------------------------------------------------------------------- #


def _write_progress(tmp_path: Path, courses: dict[str, Any]) -> Path:
    path = tmp_path / "learning_progress.json"
    path.write_text(
        json.dumps({"version": 2, "courses": courses}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


@pytest.fixture()
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    data = tmp_path / "data"
    data.mkdir()
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    db = data / "homework.db"
    progress = data / "learning_progress.json"
    progress.write_text(json.dumps({"version": 2, "courses": {}}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(progress_store, "LEARNING_PROGRESS_PATH", progress)
    monkeypatch.setattr(runtime_context, "DB_PATH", db)
    monkeypatch.setattr(runtime_context, "DOWNLOADS_DIR", downloads)
    monkeypatch.setattr(runtime_context, "DATA_DIR", data)
    return {"data": data, "progress": progress, "db": db, "downloads": downloads}


def test_scan_is_read_only(isolated: dict[str, Path], tmp_path: Path) -> None:
    """体检不许改任何数据 —— 学生点「体检」不该有副作用。"""
    md = tmp_path / "c.md"
    md.write_text("# 课", encoding="utf-8")
    courses = {"k1": {"title": "课一", "markdown_path": str(md), "content_key": "c.md_abcdef123456",
                      "items": {"v1": {"index": 1, "title": "第一集", "video_duration_seconds": 0}}}}
    _write_progress(tmp_path, courses)
    isolated["progress"].write_text(
        json.dumps({"version": 2, "courses": courses}, ensure_ascii=False), encoding="utf-8"
    )
    before = isolated["progress"].read_bytes()
    result = self_repair.scan()
    assert isolated["progress"].read_bytes() == before, "体检不能写盘"
    assert result["summary"]["total"] == 9
    assert any(item["id"] == "duration_gap" for item in result["items"])


def test_scan_flags_duplicate_courses(isolated: dict[str, Path], tmp_path: Path) -> None:
    md = tmp_path / "c.md"
    md.write_text("# 课", encoding="utf-8")
    courses = {
        "k1": {"title": "课一", "markdown_path": str(md), "content_key": "c.md_abcdef123456", "items": {}},
        "k2": {"title": "课一（副本）", "markdown_path": str(md), "content_key": "c.md_abcdef123456", "items": {}},
    }
    isolated["progress"].write_text(
        json.dumps({"version": 2, "courses": courses}, ensure_ascii=False), encoding="utf-8"
    )
    result = self_repair.scan()
    dup = next(item for item in result["items"] if item["id"] == "duplicate_courses")
    assert dup["count"] == 1, "两门同内容课程，应报 1 门多余"
    assert dup["kind"] == "auto"


def test_repair_archives_duplicates(isolated: dict[str, Path], tmp_path: Path) -> None:
    """修复后重复课程被归档（打标记，不删数据）。"""
    md = tmp_path / "c.md"
    md.write_text("# 课", encoding="utf-8")
    courses = {
        "k1": {"title": "课一", "markdown_path": str(md), "content_key": "c.md_abcdef123456",
               "items": {"v1": {"index": 1, "title": "a", "video_duration_seconds": 41}}},
        "k2": {"title": "课一（副本）", "markdown_path": str(md), "content_key": "c.md_abcdef123456",
               "items": {}},
    }
    isolated["progress"].write_text(
        json.dumps({"version": 2, "courses": courses}, ensure_ascii=False), encoding="utf-8"
    )
    result = self_repair.repair(only=["duplicate_courses"], use_codex=False)
    steps = {step["id"]: step for step in result["steps"]}
    assert steps["duplicate_courses"]["status"] == "done"
    assert steps["duplicate_courses"]["fixed"] == 1
    saved = json.loads(isolated["progress"].read_text(encoding="utf-8"))
    assert saved["courses"]["k2"].get("archived_at"), "副本应被归档"
    assert not saved["courses"]["k1"].get("archived_at"), "保留项不能被归档"
    assert saved["courses"]["k2"].get("archived_duplicate_of") == "k1"


def test_repair_only_limits_scope(isolated: dict[str, Path], tmp_path: Path) -> None:
    """``only`` 只跑指定项，不会顺手把 94 门课程全重解析。"""
    result = self_repair.repair(only=["duplicate_courses"], use_codex=False)
    ids = [step["id"] for step in result["steps"]]
    assert "task_config_gap" not in ids


def test_scan_flags_dirty_watch_1200(isolated: dict[str, Path], tmp_path: Path) -> None:
    """1200 秒是旧版作答窗口的兜底值，冒充了片长 → 必须当成**错误值**报出来。

    现场实测的那张卡：真实片长 41 秒，落库 ``duration_seconds=1200``、
    ``max_position_seconds=31.07`` → 31.07/1200 ≈ 2.6%，永远够不到 85% 的完成线。
    """
    md = tmp_path / "c.md"
    md.write_text("# 课", encoding="utf-8")
    courses = {
        "k1": {
            "title": "课一",
            "markdown_path": str(md),
            "content_key": "c.md_abcdef123456",
            "items": {
                "v1": {
                    "index": 1,
                    "title": "第一集",
                    "url": "https://www.bilibili.com/video/BV1aa",
                    "video_duration_seconds": 41,
                    "watch_summary": {
                        "duration_seconds": 1200,
                        "max_position_seconds": 31.07,
                        "watched_seconds": 31.07,
                        "effective_watch_ratio": 0.0259,
                        "max_position_ratio": 0.0259,
                    },
                }
            },
        }
    }
    isolated["progress"].write_text(
        json.dumps({"version": 2, "courses": courses}, ensure_ascii=False), encoding="utf-8"
    )
    result = self_repair.scan()
    dirty = next(item for item in result["items"] if item["id"] == "dirty_watch")
    assert dirty["count"] == 1, "1200 秒脏分母要被算成 1 张错误卡"
    assert dirty["kind"] == "auto", "这种错误程序自己算得出来，不该丢给 Codex"
    assert dirty["needs_repair"] is True


def test_repair_corrects_dirty_watch(isolated: dict[str, Path], tmp_path: Path) -> None:
    """修复要把错误值**写回正确值**，不是只在读的时候校正一遍。"""
    md = tmp_path / "c.md"
    md.write_text("# 课", encoding="utf-8")
    courses = {
        "k1": {
            "title": "课一",
            "markdown_path": str(md),
            "content_key": "c.md_abcdef123456",
            "items": {
                "v1": {
                    "index": 1,
                    "title": "第一集",
                    "url": "https://www.bilibili.com/video/BV1aa",
                    "video_duration_seconds": 41,
                    "watch_summary": {
                        "duration_seconds": 1200,
                        "max_position_seconds": 701.5,
                        "watched_seconds": 41,
                        "effective_watch_ratio": 0.0342,
                        "max_position_ratio": 0.5846,
                    },
                }
            },
        }
    }
    isolated["progress"].write_text(
        json.dumps({"version": 2, "courses": courses}, ensure_ascii=False), encoding="utf-8"
    )
    result = self_repair.repair(only=["dirty_watch"], use_codex=False)
    step = next(step for step in result["steps"] if step["id"] == "dirty_watch")
    assert step["status"] == "done"
    assert step["fixed"] == 2, "分母改正 1 张 + 越界位置钳制 1 张"

    saved = json.loads(isolated["progress"].read_text(encoding="utf-8"))
    summary = saved["courses"]["k1"]["items"]["v1"]["watch_summary"]
    assert summary["duration_seconds"] == pytest.approx(41, abs=0.01), "1200 要换成真实片长"
    assert summary["max_position_seconds"] == pytest.approx(41, abs=0.01), "位置不能超过片长"
    assert summary["max_position_ratio"] == pytest.approx(1.0, abs=0.01)
    assert summary["effective_watch_ratio"] == pytest.approx(1.0, abs=0.01), "41/41 应判为看完"


def test_repair_archives_placeholder_course(isolated: dict[str, Path], tmp_path: Path) -> None:
    """整门课无标题无链接（现场 2200 条那种）→ 移出列表，但数据一条都不删。"""
    md = tmp_path / "c.md"
    md.write_text("# 课", encoding="utf-8")
    hollow = {
        f"v{i}": {"completed": False, "files": [], "note": ""}
        for i in range(25)
    }
    courses = {
        "k1": {
            "title": "空壳课",
            "markdown_path": str(md),
            "content_key": "c.md_abcdef123456",
            "items": hollow,
        }
    }
    isolated["progress"].write_text(
        json.dumps({"version": 2, "courses": courses}, ensure_ascii=False), encoding="utf-8"
    )
    result = self_repair.repair(only=["placeholder_course"], use_codex=False)
    step = next(step for step in result["steps"] if step["id"] == "placeholder_course")
    assert step["status"] == "done"
    assert step["fixed"] == 1

    saved = json.loads(isolated["progress"].read_text(encoding="utf-8"))
    course = saved["courses"]["k1"]
    assert course["archived_at"], "应带归档标记"
    assert course["archived_reason"] == "placeholder_cards"
    assert len(course["items"]) == 25, "只打标记，卡数据一条都不能少"


def test_repair_marks_markdown_missing_as_manual(isolated: dict[str, Path], tmp_path: Path) -> None:
    """md 真丢了只能人工 —— 不许假装修好。"""
    courses = {
        "k1": {"title": "课一", "markdown_path": str(tmp_path / "不存在.md"),
               "content_key": "x.md_abcdef123456", "items": {}},
    }
    isolated["progress"].write_text(
        json.dumps({"version": 2, "courses": courses}, ensure_ascii=False), encoding="utf-8"
    )
    result = self_repair.repair(only=["markdown_missing"], use_codex=False)
    step = next(step for step in result["steps"] if step["id"] == "markdown_missing")
    assert step["status"] == "manual"
    assert "重新导入" in step["message"]


def test_repair_single_failure_does_not_stop_others(
    isolated: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """某一项抛异常，后面的项照常执行。"""

    def boom(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("模拟失败")

    monkeypatch.setattr(self_repair, "_check_self_check_orphans", boom)
    result = self_repair.scan()
    assert result["summary"]["total"] == 9, "单项失败也要有占位结论"
    assert any("执行失败" in item["title"] for item in result["items"])


def test_codex_repair_returns_false_without_codex(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """没装 Codex 时如实返回 False，不抛异常、不写盘。"""
    monkeypatch.setattr(
        "services.codex_service.find_codex_command", lambda *a, **k: None
    )
    md = tmp_path / "c.md"
    md.write_text("https://www.bilibili.com/video/BV1xx", encoding="utf-8")
    assert self_repair.codex_repair_course(md) is False
