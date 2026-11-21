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

# 体检项总数。新增/删除一项体检时只改这一处，不用满文件找数字。
# 体检项数：12 项原有检查 + duration_mismatch（卡片与配置片长不一致）。
SCAN_CHECK_COUNT = 13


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
    assert result["summary"]["total"] == SCAN_CHECK_COUNT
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
    assert result["summary"]["total"] == SCAN_CHECK_COUNT, "单项失败也要有占位结论"
    assert any("执行失败" in item["title"] for item in result["items"])


def test_codex_repair_returns_false_without_codex(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """没装 Codex 时如实返回 False，不抛异常、不写盘。"""
    monkeypatch.setattr(
        "services.codex_service.find_codex_command", lambda *a, **k: None
    )
    md = tmp_path / "c.md"
    md.write_text("https://www.bilibili.com/video/BV1xx", encoding="utf-8")
    assert self_repair.codex_repair_course(md) is False


# --------------------------------------------------------------------------- #
# 3. 片长口径：与卡片一致，且「修了要真的降下来」（2026-11-20 现场 281 条假异常）
# --------------------------------------------------------------------------- #

BILI_A = "https://www.bilibili.com/video/BV1nkpm6bEPJ/"
BILI_B = "https://www.bilibili.com/video/BV1nkpm6bEPK/"


def _write_task_config(
    tmp_path: Path, md: Path, tasks: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> Path:
    """写一份**有效**的 task_config（校验规则与运行期同源），返回路径。"""
    from storage import runtime_utils, submission_store
    from workflows import runtime_context

    config_dir = tmp_path / "learning_task_configs"
    config_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(runtime_context, "LEARNING_TASK_CONFIG_DIR", config_dir)
    path = config_dir / f"{runtime_utils.learning_course_key(md)}_{runtime_context.LEARNING_TASK_CONFIG_NAME}"
    path.write_text(
        json.dumps(
            {
                "source_policy": runtime_context.LEARNING_TASK_CONFIG_SOURCE_POLICY,
                "generated_by": "codex",
                "source_content_key": runtime_utils.learning_course_content_key(
                    md, submission_store.file_sha256
                ),
                "video_tasks": tasks,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


def _duration_item(result: dict[str, Any]) -> dict[str, Any]:
    return next(item for item in result["items"] if item["id"] == "duration_gap")


def test_duration_check_reads_declaration_from_task_config(
    isolated: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """片长只在课程配置里、卡上是 0 —— 这不算缺失。

    0.11.x 之后 ``task_config.video_tasks`` 才是片长的权威来源，进度卡上那份
    是缓存。只卡车上的字段，整门课都会被判成「一集都没有片长」（现场 281 条）。
    """
    md = tmp_path / "c.md"
    md.write_text("# 课", encoding="utf-8")
    _write_task_config(
        tmp_path,
        md,
        [
            {"url": BILI_A, "video_duration_seconds": 200},
            {"url": BILI_B, "video_duration_seconds": 41},
        ],
        monkeypatch,
    )
    courses = {
        "k1": {
            "title": "课一",
            "markdown_path": str(md),
            "content_key": "c.md_abcdef123456",
            "items": {
                "v1": {"url": BILI_A, "index": 1, "video_duration_seconds": 0},
                "v2": {"url": BILI_B, "index": 2, "video_duration_seconds": 0},
            },
        }
    }
    isolated["progress"].write_text(
        json.dumps({"version": 2, "courses": courses}, ensure_ascii=False), encoding="utf-8"
    )
    result = self_repair.scan()
    assert _duration_item(result)["count"] == 0, "课程配置已声明的片长不能再报缺失"


def test_duration_check_tolerates_trailing_slash(
    isolated: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """配置里 url 不带 ``/``、卡上带 ``/`` —— 同一个视频，不能判成「没有片长」。

    卡上的 url 抄自 md 原文，配置里的 url 出自解析器，两种写法在真实课程里
    同时存在。精确匹配一旦落空，整门课都会被报成「一集片长都没有」。
    """
    md = tmp_path / "c.md"
    md.write_text("# 课", encoding="utf-8")
    _write_task_config(
        tmp_path, md, [{"url": BILI_A.rstrip("/"), "video_duration_seconds": 41}], monkeypatch
    )
    courses = {
        "k1": {
            "title": "课一",
            "markdown_path": str(md),
            "content_key": "c.md_abcdef123456",
            "items": {"v1": {"url": BILI_A, "index": 1, "video_duration_seconds": 0}},
        }
    }
    isolated["progress"].write_text(
        json.dumps({"version": 2, "courses": courses}, ensure_ascii=False), encoding="utf-8"
    )
    assert _duration_item(self_repair.scan())["count"] == 0


def test_duration_check_ignores_cards_without_video(
    isolated: dict[str, Path], tmp_path: Path
) -> None:
    """无视频卡、没链接的卡没有「片长」这个概念，不能计入缺失。"""
    md = tmp_path / "c.md"
    md.write_text("# 课", encoding="utf-8")
    courses = {
        "k1": {
            "title": "课一",
            "markdown_path": str(md),
            "content_key": "c.md_abcdef123456",
            "items": {
                "no-video": {"url": "", "index": 1, "no_video": True},
                "no-url": {"url": "", "index": 2},
                "real": {"url": BILI_A, "index": 3, "video_duration_seconds": 0},
            },
        }
    }
    isolated["progress"].write_text(
        json.dumps({"version": 2, "courses": courses}, ensure_ascii=False), encoding="utf-8"
    )
    duration = _duration_item(self_repair.scan())
    assert duration["count"] == 1, "只有那张真的没片长的视频卡该被算进来"
    assert "1 / 1" in duration["detail"]


def test_repair_fills_duration_from_local_media_and_persists(
    isolated: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """修复补的片长必须真的落盘，再体检要变成 0。

    老实现调 ``backfill_course_progress`` 存了盘，``repair`` 收尾又拿旧快照整份
    覆盖回去 —— 学生看到的就是「点了修复，数字一点没变」。
    """
    from learning import duration_backfill, file_locator

    md = tmp_path / "c.md"
    md.write_text("# 课", encoding="utf-8")
    download_dir = isolated["downloads"] / "k1"
    task_dir = download_dir / "Day01" / "Video001"
    task_dir.mkdir(parents=True)
    video = task_dir / "video.mp4"
    video.write_bytes(b"x" * 128)
    courses = {
        "k1": {
            "title": "课一",
            "markdown_path": str(md),
            "content_key": "c.md_abcdef123456",
            "download_dir": str(download_dir),
            "items": {
                "v1": {
                    "url": BILI_A,
                    "index": 1,
                    "title": "第一集",
                    "video_number": 1,
                    "day_key": "2026-11-04",
                    "task_dir": str(task_dir),
                    "files": [],
                    "video_duration_seconds": 0,
                }
            },
        }
    }
    isolated["progress"].write_text(
        json.dumps({"version": 2, "courses": courses}, ensure_ascii=False), encoding="utf-8"
    )
    assert file_locator.first_existing_video_file(courses["k1"]["items"]["v1"]) == video
    monkeypatch.setattr(duration_backfill, "_probe_duration", lambda item, path: 41)

    result = self_repair.repair(only=["duration_gap"], use_codex=False)
    step = next(step for step in result["steps"] if step["id"] == "duration_gap")
    assert step["status"] == "done"
    assert step["fixed"] == 1

    saved = json.loads(isolated["progress"].read_text(encoding="utf-8"))
    assert saved["courses"]["k1"]["items"]["v1"]["video_duration_seconds"] == 41, "补好的片长必须留在盘上"
    assert _duration_item(self_repair.scan())["count"] == 0, "修完再体检必须是 0"
    # 界面要能显示「降了多少」：只报“处理 N 项”时，学生分不清是真修好了还是原地打转。
    assert result["summary"]["before"].get("duration_gap") == 1
    assert result["summary"]["after"].get("duration_gap", 0) == 0
    assert "视频片长 1 → 0" in result["message"]


def test_repair_duration_reports_why_nothing_can_be_filled(
    isolated: dict[str, Path], tmp_path: Path
) -> None:
    """没下载、也没有声明 —— 明确说「补不上、先去下载」，不许假装成功。"""
    md = tmp_path / "c.md"
    md.write_text("# 课", encoding="utf-8")
    courses = {
        "k1": {
            "title": "课一",
            "markdown_path": str(md),
            "content_key": "c.md_abcdef123456",
            "items": {"v1": {"url": BILI_A, "index": 1, "video_duration_seconds": 0}},
        }
    }
    isolated["progress"].write_text(
        json.dumps({"version": 2, "courses": courses}, ensure_ascii=False), encoding="utf-8"
    )
    result = self_repair.repair(only=["duration_gap"], use_codex=False)
    step = next(step for step in result["steps"] if step["id"] == "duration_gap")
    assert step["fixed"] == 0
    assert "先下载视频" in step["message"]


# --------------------------------------------------------------------------- #
# 4. 「下载完了但卡片还是在线学习」
# --------------------------------------------------------------------------- #


def test_scan_and_repair_register_downloaded_video(
    isolated: dict[str, Path], tmp_path: Path
) -> None:
    """文件在本地、卡上的路径是旧机器的 —— 界面会一直显示「在线学习」。

    修复要把真实文件登记回卡片（``files`` + ``task_dir``），否则学生每点一次
    就重新下载一遍，看起来就是「下载完卡住、播放器不出来」。
    """
    from services import video_service

    md = tmp_path / "c.md"
    md.write_text("# 课", encoding="utf-8")
    download_dir = isolated["downloads"] / "k1"
    card = {
        "url": BILI_A,
        "index": 1,
        "title": "第一集",
        "video_number": 1,
        "day_key": "2026-11-04",
        "task_dir": "D:/旧电脑/StudyCheck/downloads/k1/Day01/Video001",
        "files": [],
        "video_duration_seconds": 0,
    }
    real_dir = video_service.learning_task_dir(download_dir, card, card, 1)
    real_dir.mkdir(parents=True)
    video = real_dir / "video.mp4"
    video.write_bytes(b"x" * 128)
    courses = {
        "k1": {
            "title": "课一",
            "markdown_path": str(md),
            "content_key": "c.md_abcdef123456",
            "download_dir": str(download_dir),
            "items": {"v1": card},
        }
    }
    isolated["progress"].write_text(
        json.dumps({"version": 2, "courses": courses}, ensure_ascii=False), encoding="utf-8"
    )

    scanned = next(
        item for item in self_repair.scan()["items"] if item["id"] == "download_unrecognized"
    )
    assert scanned["count"] == 1

    result = self_repair.repair(only=["download_unrecognized"], use_codex=False)
    step = next(step for step in result["steps"] if step["id"] == "download_unrecognized")
    assert step["fixed"] == 1

    saved = json.loads(isolated["progress"].read_text(encoding="utf-8"))
    saved_card = saved["courses"]["k1"]["items"]["v1"]
    assert saved_card["files"] == [str(video)]
    assert saved_card["task_dir"] == str(real_dir)

    again = next(
        item for item in self_repair.scan()["items"] if item["id"] == "download_unrecognized"
    )
    assert again["count"] == 0


# --------------------------------------------------------------------------- #
# 5. 反复失败的那一条不能把整批拖成「一直在下」（2026-11-20 第 63 条现场）
# --------------------------------------------------------------------------- #


def test_is_exhausted_download_attempt_needs_limit_and_reason() -> None:
    """到了上限、并且确实有失败原因，才算「再自动重试也没用」。"""
    from services import video_service

    limit = video_service.MAX_AUTO_DOWNLOAD_ATTEMPTS
    assert limit >= 1
    assert video_service.is_exhausted_download_attempt({}) is False
    assert (
        video_service.is_exhausted_download_attempt(
            {"download_failed_attempts": limit - 1, "download_last_error": "HTTP 403"}
        )
        is False
    ), "没到上限还得继续自动重试"
    assert (
        video_service.is_exhausted_download_attempt(
            {"download_failed_attempts": limit, "download_last_error": "HTTP 403"}
        )
        is True
    )
    assert (
        video_service.is_exhausted_download_attempt({"download_failed_attempts": limit}) is False
    ), "没有失败原因说明计数是脏的，不能凭它停掉下载"
    assert (
        video_service.is_exhausted_download_attempt(
            {"download_failed_attempts": "坏数据", "download_last_error": "HTTP 403"}
        )
        is False
    )


def test_pending_download_skips_exhausted_item_but_keeps_others(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """「第 63 条」不能被每一批重新挑中；其余正常的照旧排队。"""
    from services import video_service

    md = tmp_path / "c.md"
    md.write_text("# 课", encoding="utf-8")
    monkeypatch.setattr(video_service, "_filter_learning_items_by_day", lambda items, _key: items)
    monkeypatch.setattr(
        video_service, "filter_cleanup_protected_video_items", lambda _course, items: items
    )
    monkeypatch.setattr(
        video_service, "course_download_dir", lambda *_a, **_k: tmp_path / "downloads"
    )
    monkeypatch.setattr(video_service, "existing_local_files_for_item", lambda *_a, **_k: [])

    def card(url: str, attempts: int) -> dict[str, Any]:
        return {
            "url": url,
            "download_failed_attempts": attempts,
            "download_last_error": "HTTP Error 403: Forbidden",
        }

    # 批处理拿到的是课程**视图**，它的 items 是列表（不是进度里的 dict）
    course = {
        "items": [
            card(BILI_A, video_service.MAX_AUTO_DOWNLOAD_ATTEMPTS),
            card(BILI_B, 1),
        ]
    }
    selected = [
        {"url": BILI_A, "index": 63, "title": "第63条"},
        {"url": BILI_B, "index": 64, "title": "第64条"},
    ]
    urls = [
        str(item["url"])
        for item in video_service.pending_download_items(md, course, selected, "2026-11-20")
    ]
    assert urls == [BILI_B], "已经连续失败的不能再被自动重挑"

    forced = [
        str(item["url"])
        for item in video_service.pending_download_items(
            md, course, selected, "2026-11-20", force_redownload=True
        )
    ]
    assert forced == [BILI_A, BILI_B], "学生手动点「重下这一条」时不受上限限制"


def test_repeated_download_failures_are_persisted_and_cleared(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """失败次数必须真的落盘 —— 不计数，批处理每批都重新挑中同一条。"""
    from services import video_service
    from storage import runtime_utils
    from workflows import download_video

    md = tmp_path / "c.md"
    md.write_text("# 课", encoding="utf-8")
    video_id = runtime_utils.learning_video_id(BILI_A)
    progress: dict[str, Any] = {"version": 2, "courses": {"k1": {"title": "课一", "items": {}}}}
    saves: list[dict[str, Any]] = []
    monkeypatch.setattr(download_video.course_view, "get_learning_course", lambda *_a, **_k: {})
    monkeypatch.setattr(download_video.progress_io, "load_progress", lambda *_a, **_k: progress)
    monkeypatch.setattr(
        download_video.progress_io, "save_progress", lambda _path, data: saves.append(data)
    )
    monkeypatch.setattr(download_video.course_adoption, "resolve_course_key", lambda *_a, **_k: "k1")

    failure = {"url": BILI_A, "ok": False, "error": "HTTP Error 403: Forbidden"}
    for expected in range(1, video_service.MAX_AUTO_DOWNLOAD_ATTEMPTS + 1):
        download_video.record_learning_download_results(md, {"results": [dict(failure)]})
        card = progress["courses"]["k1"]["items"][video_id]
        assert card["download_failed_attempts"] == expected
        assert card["download_last_error"].startswith("HTTP Error 403")
        assert card["download_last_failed_at"]
        assert saves, "每一步都要真的存盘"
        assert video_service.is_exhausted_download_attempt(card) is (
            expected >= video_service.MAX_AUTO_DOWNLOAD_ATTEMPTS
        )

    download_video.record_learning_download_results(
        md, {"results": [{"url": BILI_A, "ok": True, "files": [str(tmp_path / "video.mp4")]}]}
    )
    card = progress["courses"]["k1"]["items"][video_id]
    assert card["download_failed_attempts"] == 0, "偶发网络失败成功后要清零"
    assert "download_last_error" not in card


def test_download_failure_summary_points_at_hopeless_rows() -> None:
    """界面要能说清「哪几条再点也没用」，同时不能把 skip 行算成失败。"""
    from services import video_service

    rows = [
        {"url": "https://a", "error": "timeout", "retryable": True},
        {"url": "https://b", "title": "第63条", "error": "403", "retryable": False},
        {"url": "https://c", "files": ["/x/video.mp4"]},
        {
            "url": "https://d",
            "ok": False,
            "skipped": True,
            "skip_reason": "online_stream",
            "files": [],
        },
    ]
    summary = video_service.download_failure_summary(rows)
    assert summary["failed_count"] == 2
    assert summary["retryable_count"] == 1
    assert summary["exhausted_count"] == 1
    assert summary["exhausted_urls"] == ["https://b"]
    assert summary["exhausted_titles"] == ["第63条"]


def test_scan_flags_repeated_download_failure(
    isolated: dict[str, Path], tmp_path: Path
) -> None:
    """体检要点名「哪一条一直在失败」，否则学生只知道「一直在下」。"""
    md = tmp_path / "c.md"
    md.write_text("# 课", encoding="utf-8")
    courses = {
        "k1": {
            "title": "课一",
            "markdown_path": str(md),
            "content_key": "c.md_abcdef123456",
            "items": {
                "v63": {
                    "url": BILI_A, "index": 63, "title": "第63集", "active": True,
                    "download_failed_attempts": 3,
                    "download_last_error": "HTTP Error 403: Forbidden",
                },
                "v64": {
                    "url": BILI_B, "index": 64, "title": "第64集", "active": True,
                    "download_failed_attempts": 1,
                    "download_last_error": "timeout",
                },
                "off": {
                    "url": "", "index": 65, "no_video": True,
                    "download_failed_attempts": 9, "download_last_error": "x",
                },
            },
        }
    }
    isolated["progress"].write_text(
        json.dumps({"version": 2, "courses": courses}, ensure_ascii=False), encoding="utf-8"
    )
    item = next(
        item for item in self_repair.scan()["items"] if item["id"] == "download_repeated_failure"
    )
    assert item["count"] == 1, "只点名真的试到上限的那一条"
    assert item["kind"] == self_repair.KIND_MANUAL, "换链接/换网络，机器修不了"
    assert "停止自动重试" in item["detail"]
    assert "第63集" in item["samples"][0]


# --------------------------------------------------------------------------- #
# 6. 0 字节的空壳视频：卡片说已下载，点开播不出来（2026-11-20 刘家志现场）
# --------------------------------------------------------------------------- #


def test_zero_byte_video_is_not_treated_as_downloaded(
    tmp_path: Path,
) -> None:
    """空壳文件不能算「已下载」—— 否则这条视频永远跳过下载、永远播不出来。"""
    from services import video_service

    task_dir = tmp_path / "Day01" / "Video001"
    task_dir.mkdir(parents=True)
    empty = task_dir / "video.mp4"
    empty.write_bytes(b"")
    card = {"url": BILI_A, "files": [str(empty)]}
    assert video_service.is_non_empty_media_file(empty) is False
    assert video_service.existing_local_files_for_item(card, task_dir, True) == []
    assert video_service.existing_local_files_for_item({"url": BILI_A}, task_dir, True) == []


def test_scan_and_repair_clear_zero_byte_video(
    isolated: dict[str, Path], tmp_path: Path
) -> None:
    """体检要点名「打不开的视频」，修复后卡片回到待下载状态。"""
    md = tmp_path / "c.md"
    md.write_text("# 课", encoding="utf-8")
    download_dir = isolated["downloads"] / "k1"
    task_dir = download_dir / "Day01" / "Video001"
    task_dir.mkdir(parents=True)
    empty = task_dir / "video.mp4"
    empty.write_bytes(b"")
    courses = {
        "k1": {
            "title": "课一",
            "markdown_path": str(md),
            "content_key": "c.md_abcdef123456",
            "download_dir": str(download_dir),
            "items": {
                "v1": {
                    "url": BILI_A,
                    "index": 1,
                    "title": "第一集",
                    "day_key": "2026-11-04",
                    "task_dir": str(task_dir),
                    "files": [str(empty)],
                }
            },
        }
    }
    isolated["progress"].write_text(
        json.dumps({"version": 2, "courses": courses}, ensure_ascii=False), encoding="utf-8"
    )

    scanned = next(
        item for item in self_repair.scan()["items"] if item["id"] == "unplayable_media"
    )
    assert scanned["count"] == 1
    # 详情说「空的或只有几 KB」，具体坏成什么样点名在 samples 里
    assert "几个 KB" in scanned["detail"] or "几 KB" in scanned["detail"]
    assert "0 字节" in scanned["samples"][0]

    result = self_repair.repair(only=["unplayable_media"], use_codex=False)
    step = next(step for step in result["steps"] if step["id"] == "unplayable_media")
    assert step["fixed"] == 1

    saved = json.loads(isolated["progress"].read_text(encoding="utf-8"))
    assert saved["courses"]["k1"]["items"]["v1"]["files"] == [], "坏登记必须清掉"
    assert empty.exists(), "不清学生磁盘上的文件，只清记录"

    again = next(
        item for item in self_repair.scan()["items"] if item["id"] == "unplayable_media"
    )
    assert again["count"] == 0, "清掉登记后就不再算「已下载但打不开」"

# --------------------------------------------------------------------------- #
# 7. Codex 自查状态：四分类，不许用「检测到」糊过去
# --------------------------------------------------------------------------- #


@pytest.fixture()
def fresh_codex_cache():
    """每个用例前清掉 60 秒缓存，否则前一条的结论会盖住这一条。"""
    self_repair._CODEX_STATUS_CACHE.clear()
    yield
    self_repair._CODEX_STATUS_CACHE.clear()


def _fake_check_cli(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": True,
        "status_code": "codex_command_ok",
        "user_message": "Codex 命令行工具可用。",
        "command_status": {
            "ok": True,
            "command": "codex",
            "version": "codex-cli 0.55.0",
        },
    }
    payload.update(overrides)
    return payload


def test_codex_status_reports_ready(
    monkeypatch: pytest.MonkeyPatch, fresh_codex_cache: None
) -> None:
    """命令可用 → ready，且要带出「需要模型兜底的项会被自动处理」这句影响。"""
    from workflows import codex_setup

    monkeypatch.setattr(codex_setup, "check_cli", lambda: _fake_check_cli())
    status = self_repair.codex_status()
    assert status["state"] == "ready"
    assert status["available"] is True
    assert status["label"] == "Codex 可用"
    assert "自动处理" in status["detail"]
    assert status["version"].startswith("codex-cli")


def test_codex_status_reports_missing(
    monkeypatch: pytest.MonkeyPatch, fresh_codex_cache: None
) -> None:
    """没装 → missing，话里必须说清「只能重新导入任务文件」。"""
    from workflows import codex_setup

    monkeypatch.setattr(
        codex_setup,
        "check_cli",
        lambda: {
            "ok": False,
            "status_code": "codex_missing",
            "user_message": "未安装 Codex 命令行工具。",
            "command_status": {"ok": False, "command": ""},
        },
    )
    status = self_repair.codex_status()
    assert status["state"] == "missing"
    assert status["available"] is False
    assert "重新导入" in status["detail"]


def test_codex_status_distinguishes_launch_failure_from_missing(
    monkeypatch: pytest.MonkeyPatch, fresh_codex_cache: None
) -> None:
    """装了但起不来 ≠ 没装。

    旧实现只看「命令路径在不在」，这两种处境都被说成「已检测到本地 Codex」，
    学生按「没装」的思路反复重装，或者按「能用」的思路等一个永远失败的兜底。
    """
    from workflows import codex_setup

    monkeypatch.setattr(
        codex_setup,
        "check_cli",
        lambda: {
            "ok": False,
            "status_code": "codex_launch_failed",
            "user_message": "Codex 命令入口存在，但无法正常启动。",
            "command_status": {"ok": False, "command": "codex", "error": "WinError 5"},
        },
    )
    status = self_repair.codex_status()
    assert status["state"] == "launch_failed"
    assert status["label"] == "Codex 起不来"
    assert "WinError 5" in status["note"]
    assert "重装" in status["detail"]


def test_codex_status_probe_error_is_not_reported_as_missing(
    monkeypatch: pytest.MonkeyPatch, fresh_codex_cache: None
) -> None:
    """检测本身出错 → probe_error。把它说成「没装」等于让人去做无用功。"""
    from workflows import codex_setup

    def boom() -> dict[str, Any]:
        raise PermissionError("拒绝访问 node_modules")

    monkeypatch.setattr(codex_setup, "check_cli", boom)
    status = self_repair.codex_status()
    assert status["state"] == "probe_error"
    assert status["available"] is False
    assert "不代表没装" in status["detail"] or "不等于没装" in status["detail"]
    assert "PermissionError" in status["error"]


def test_scan_summary_carries_codex_state(
    isolated: dict[str, Path], monkeypatch: pytest.MonkeyPatch, fresh_codex_cache: None
) -> None:
    """顶部状态栏直接读 summary，不用为了「能不能用 Codex」再探一次。"""
    from workflows import codex_setup

    monkeypatch.setattr(codex_setup, "check_cli", lambda: _fake_check_cli())
    isolated["progress"].write_text(
        json.dumps({"version": 2, "courses": {}}, ensure_ascii=False), encoding="utf-8"
    )
    summary = self_repair.scan()["summary"]
    assert summary["codex_state"] == "ready"
    assert summary["codex_label"] == "Codex 可用"

def test_scan_flags_truncated_video_file(
    isolated: dict[str, Path], tmp_path: Path
) -> None:
    """下载断在半路留下几 KB 的 mp4，也算「没下载完」。

    廖奕桢原话：「视频一直下载不完全，视频点不进去」。旧判据只看 ```>0``，
    这类半截文件被当成已下载 → 永远不重下 → 点开黑屏。
    """
    task_dir = tmp_path / "downloads" / "课一" / "Day01" / "Video001"
    task_dir.mkdir(parents=True)
    truncated = task_dir / "video.mp4"
    truncated.write_bytes(b"\x00" * 4096)  # 4 KB，远小于 32 KB 下限
    courses = {
        "k1": {
            "title": "课一",
            "markdown_path": str(tmp_path / "c.md"),
            "content_key": "c.md_abcdef123456",
            "items": {
                "v1": {
                    "url": BILI_A,
                    "index": 1,
                    "day_key": "Day01",
                    "task_dir": str(task_dir),
                    "files": [str(truncated)],
                }
            },
        }
    }
    isolated["progress"].write_text(
        json.dumps({"version": 2, "courses": courses}, ensure_ascii=False), encoding="utf-8"
    )
    scanned = next(
        item for item in self_repair.scan()["items"] if item["id"] == "unplayable_media"
    )
    assert scanned["count"] == 1, scanned["detail"]
    assert "KB" in scanned["samples"][0]

    result = self_repair.repair(only=["unplayable_media"], use_codex=False)
    step = next(step for step in result["steps"] if step["id"] == "unplayable_media")
    assert step["fixed"] == 1
    saved = json.loads(isolated["progress"].read_text(encoding="utf-8"))
    assert saved["courses"]["k1"]["items"]["v1"]["files"] == []
    assert truncated.exists(), "学生磁盘上的文件不动，只清登记"
