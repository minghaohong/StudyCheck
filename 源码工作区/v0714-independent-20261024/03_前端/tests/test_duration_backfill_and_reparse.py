"""「片长缺失」可见性与补回链路的回归测试（2026-11-12 排查结论）。

现场证据：真实 ``user_data`` 里 12618 张在用的卡 ``video_duration_seconds``
**一个都不是正数**，``task_config.video_tasks`` 的声明片长也全是 0。

没有片长时整条判定链一起失效：

* 播放门槛回退 1200 秒兜底 → 41 秒的卡要看满 20 分钟；
* 自查的「播放器已完成」要求落库时长 ≈ 声明片长，声明 0 → 永远不成立；
* 汇总分母被 1200 撑坏 → 学生卡在 58% 到不了阈值。

本文件固定补回链路的四条口径：

1. 只补「真的没有」的卡，已有声明值一律不动；
2. ``no_video`` / 停用的卡不参与，也不该被算成「缺片长」；
3. 探不出来就留 0，**不许**拿兜底值或 ``watch_required_seconds`` 冒充片长；
4. 写回 ``task_config.json`` 时不覆盖任何已有声明。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from learning import duration_backfill, file_locator


def _touch(path: Path, size: int = 1024) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0" * size)
    return path


def _patch_media(monkeypatch, mapping: dict[str, Path], *, probe=None) -> None:
    """让 ``first_existing_video_file`` 按标题返回预置文件，并按需伪造探针。"""

    def _first_existing(item: dict[str, Any]) -> Path | None:
        return mapping.get(str(item.get("title") or ""))

    monkeypatch.setattr(file_locator, "first_existing_video_file", _first_existing)

    if probe is not None:
        from services import douyin_browser_download

        monkeypatch.setattr(douyin_browser_download, "probe_video", probe)


def test_backfill_fills_only_missing_durations(tmp_path: Path, monkeypatch) -> None:
    """已有声明片长的卡不许被覆盖：老师给的值优先于 ffprobe。"""
    known = _touch(tmp_path / "known.mp4")
    unknown = _touch(tmp_path / "unknown.mp4")
    _patch_media(
        monkeypatch,
        {"已有时长": known, "缺时长": unknown},
        probe=lambda path: {"duration": 41.0, "probe_engine": "fake"},
    )
    course = {
        "items": {
            "a": {"title": "已有时长", "url": "u1", "video_duration_seconds": 600},
            "b": {"title": "缺时长", "url": "u2", "video_duration_seconds": 0},
        }
    }
    stats = duration_backfill.backfill_course_from_media(course)
    assert stats["filled"] == 1
    assert course["items"]["a"]["video_duration_seconds"] == 600
    assert course["items"]["b"]["video_duration_seconds"] == 41
    assert stats["filled_by_url"] == {"u2": 41}


def test_backfill_ignores_no_video_and_inactive_items(tmp_path: Path, monkeypatch) -> None:
    """无视频的作业卡、已停用的卡都不该被算成「缺片长」，否则界面会一直报警。"""
    media = _touch(tmp_path / "v.mp4")
    _patch_media(
        monkeypatch,
        {"作业卡": media, "停用卡": media},
        probe=lambda path: {"duration": 30.0},
    )
    course = {
        "items": {
            "no_video": {"title": "作业卡", "url": "u1", "no_video": True},
            "inactive": {"title": "停用卡", "url": "u2", "active": False},
        }
    }
    stats = duration_backfill.backfill_course_from_media(course)
    assert stats["filled"] == 0
    assert stats["candidates"] == 0


def test_backfill_keeps_zero_when_probe_fails(tmp_path: Path, monkeypatch) -> None:
    """探不出来必须留 0（「未知」），绝不能填兜底 1200——那正是把分母写坏的路径。"""

    def _boom(path: Path):
        raise RuntimeError("no ffmpeg")

    media = _touch(tmp_path / "v.mp4")
    _patch_media(monkeypatch, {"卡": media}, probe=_boom)
    course = {"items": {"a": {"title": "卡", "url": "u1", "video_duration_seconds": 0}}}
    stats = duration_backfill.backfill_course_from_media(course)
    assert stats["filled"] == 0
    assert stats["unknown"] == 1
    assert course["items"]["a"]["video_duration_seconds"] == 0


def test_backfill_respects_probe_budget(tmp_path: Path, monkeypatch) -> None:
    """一次最多探 N 个：课程册动辄上百卡，不能让按钮点一下就卡住几分钟。"""
    media = _touch(tmp_path / "v.mp4")
    calls: list[str] = []

    def _probe(path: Path):
        calls.append(str(path))
        return {"duration": 10.0}

    titles = {f"卡{i}": media for i in range(5)}
    _patch_media(monkeypatch, titles, probe=_probe)
    course = {
        "items": {
            f"id{i}": {"title": f"卡{i}", "url": f"u{i}", "video_duration_seconds": 0}
            for i in range(5)
        }
    }
    stats = duration_backfill.backfill_course_from_media(course, max_probes=2)
    assert stats["probed"] == 2
    assert stats["filled"] == 2
    assert len(calls) == 2


def test_patch_task_config_does_not_overwrite_declared(tmp_path: Path) -> None:
    """写回 task_config 时只补 0，不动已有声明。"""
    config_path = tmp_path / "course_task_config.json"
    config_path.write_text(
        json.dumps(
            {
                "video_tasks": [
                    {"url": "u1", "video_duration_seconds": 0},
                    {"url": "u2", "video_duration_seconds": 600},
                    {"url": "u3"},
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    changed = duration_backfill.patch_task_config_durations(
        config_path, {"u1": 41, "u2": 999, "u3": 88}
    )
    assert changed == 2
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    by_url = {task["url"]: int(task.get("video_duration_seconds") or 0) for task in payload["video_tasks"]}
    assert by_url == {"u1": 41, "u2": 600, "u3": 88}


def test_declared_duration_gaps_reports_both_kinds() -> None:
    """缺配置与缺片长是两种病，界面要能分开提示。"""
    course = {
        "items": {
            "a": {"url": "u1", "video_duration_seconds": 41},
            "b": {"url": "u2"},
            "c": {"url": "u3", "no_video": True},
        }
    }
    gaps = duration_backfill.declared_duration_gaps(course, {"video_tasks": [{"url": "u1", "video_duration_seconds": 41}]})
    assert gaps["video_task_count"] == 2
    assert gaps["missing_duration_count"] == 1
    assert gaps["missing_duration_item_ids"] == ["b"]
    assert gaps["missing_task_config"] is False

    empty = duration_backfill.declared_duration_gaps(course, {})
    assert empty["missing_task_config"] is True


def test_course_view_items_expose_duration_missing(tmp_path: Path, monkeypatch) -> None:
    """课程视图必须给出每卡的 ``declared_seconds`` 与 ``duration_missing``。

    这是界面标「片长未知」的唯一数据来源；字段没了，学生就又会看到
    「明明看完了进度不动」却没有任何解释。
    """
    from workflows import course_view

    md = tmp_path / "课程A.md"
    md.write_text("# 课程A\n\n01 设置与界面｜第1周｜L001｜00:00:41\n", encoding="utf-8")
    course = {
        "title": "课程A",
        "items": {
            "v1": {
                "index": 1,
                "title": "第一集",
                "url": "u1",
                "video_duration_seconds": 41,
                "completed": False,
                "day_key": "day1",
            },
            "v2": {
                "index": 2,
                "title": "第二集",
                "url": "u2",
                "video_duration_seconds": 0,
                "completed": False,
                "day_key": "day1",
            },
        },
    }
    task_config = {"video_tasks": [{"url": "u1", "video_duration_seconds": 41}]}
    monkeypatch.setattr(
        course_view, "_download_dir_for_course", lambda markdown, course, course_key="": tmp_path / "dl"
    )
    monkeypatch.setattr(course_view, "_existing_media_files", lambda item, task_dir: [])
    monkeypatch.setattr(course_view, "_collect_asset_files_under", lambda task_dir: [])
    monkeypatch.setattr(course_view, "_task_dir_from_item", lambda item: None)
    monkeypatch.setattr(course_view.progress_store, "recover_watch_state_from_log", lambda item, task_dir: False)

    view, _changed = course_view._build_course_view(md, course, "key-a", task_config)

    by_id = {item["id"]: item for item in view["items"]}
    assert by_id["v1"]["declared_seconds"] == 41
    assert by_id["v1"]["duration_missing"] is False
    assert by_id["v2"]["duration_missing"] is True
    assert view["duration_missing_count"] == 1
    assert view["duration_missing_item_ids"] == ["v2"]
    assert view["task_config_missing"] is False
    assert view["markdown_missing"] is False


def test_course_view_flags_missing_markdown(tmp_path: Path, monkeypatch) -> None:
    """源文件丢了要能报出来，而不是静默打不开。"""
    from workflows import course_view

    missing_md = tmp_path / "已删除.md"
    course = {"title": "已删除", "items": {}}
    monkeypatch.setattr(
        course_view, "_download_dir_for_course", lambda markdown, course, course_key="": tmp_path / "dl"
    )
    view, _changed = course_view._build_course_view(missing_md, course, "key-b", {})
    assert view["markdown_missing"] is True
    assert view["task_config_missing"] is True


# --------------------------------------------------------------------------- #
# ensure_item_duration：打开视频时读「下载下来的那个文件」的真实片长并反补
# （学生 2026-11-20：「无论什么时候都不要二十分钟去兜底」）
# --------------------------------------------------------------------------- #


def _prepare_course(tmp_path: Path, monkeypatch, *, duration: int = 0) -> tuple[Path, Path, str]:
    from learning import progress_io, progress_store
    from storage import runtime_utils

    progress_path = tmp_path / "learning_progress.json"
    monkeypatch.setattr(progress_store, "LEARNING_PROGRESS_PATH", progress_path)
    md = tmp_path / "c.md"
    md.write_text("# 课", encoding="utf-8")
    video = _touch(tmp_path / "video.mp4")
    course = {
        "markdown_path": str(md),
        "download_dir": str(tmp_path),
        "items": {
            "v1": {
                "url": "u1",
                "title": "第一集",
                "video_duration_seconds": duration,
                "task_dir": str(tmp_path),
                "files": [str(video)],
            }
        },
    }
    key = runtime_utils.learning_course_key(md)
    progress_io.save_progress(progress_path, {"courses": {key: course}})
    return progress_path, md, key


def test_ensure_item_duration_reads_file_and_backfills(
    tmp_path: Path, monkeypatch
) -> None:
    """卡上没片长 → 现场读视频文件 → 写回进度卡，下次打开不必再探。"""
    from services import douyin_browser_download
    from workflows import runtime_context

    monkeypatch.setattr(runtime_context, "LEARNING_TASK_CONFIG_DIR", tmp_path / "cfgs")
    progress_path, md, key = _prepare_course(tmp_path, monkeypatch)
    monkeypatch.setattr(
        douyin_browser_download, "probe_video", lambda path: {"duration": 41.0, "probe_engine": "fake"}
    )
    assert duration_backfill.ensure_item_duration(md, "v1") == 41
    saved = json.loads(progress_path.read_text(encoding="utf-8"))
    assert saved["courses"][key]["items"]["v1"]["video_duration_seconds"] == 41
    # 第二次不必再探（已落盘）
    assert duration_backfill.ensure_item_duration(md, "v1") == 41


def test_ensure_item_duration_never_falls_back_to_answer_window(
    tmp_path: Path, monkeypatch
) -> None:
    """读不出来就是 0，绝不返回 1200 —— 学生要的是真片长，不是编一个分母。"""
    from services import douyin_browser_download
    from workflows import runtime_context

    monkeypatch.setattr(runtime_context, "LEARNING_TASK_CONFIG_DIR", tmp_path / "cfgs")
    progress_path, md, key = _prepare_course(tmp_path, monkeypatch)
    monkeypatch.setattr(douyin_browser_download, "probe_video", lambda path: {"duration": 0})
    assert duration_backfill.ensure_item_duration(md, "v1") == 0
    saved = json.loads(progress_path.read_text(encoding="utf-8"))
    assert saved["courses"][key]["items"]["v1"]["video_duration_seconds"] == 0


def test_ensure_item_duration_keeps_existing_declaration(
    tmp_path: Path, monkeypatch
) -> None:
    """老师/解析器声明过的片长不动，也不再去探盘。"""
    from services import douyin_browser_download
    from workflows import runtime_context

    monkeypatch.setattr(runtime_context, "LEARNING_TASK_CONFIG_DIR", tmp_path / "cfgs")
    _prepare_course(tmp_path, monkeypatch, duration=600)
    calls: list[Any] = []
    monkeypatch.setattr(
        douyin_browser_download, "probe_video", lambda path: calls.append(path) or {"duration": 41.0}
    )
    assert duration_backfill.ensure_item_duration(tmp_path / "c.md", "v1") == 600
    assert calls == [], "已有声明不该再探盘"
