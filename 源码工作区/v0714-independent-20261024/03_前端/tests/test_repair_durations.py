"""学习记录时长自愈的回归测试（learning/repair_durations.py）。"""

from __future__ import annotations

import json
from pathlib import Path

from learning import progress_io
from learning import repair_durations as rd

URL_SHORT = "https://www.bilibili.com/video/BV1nkpm6bEPJ/"          # 41 秒
URL_CLEAN = "https://www.bilibili.com/video/BV1nkpm6bEBR/"          # 246 秒
URL_UNKNOWN = "https://www.bilibili.com/video/BV1unknown0000/"
BY_URL = {URL_SHORT: 41, URL_CLEAN: 246}


def _session(duration, position, watched=0.0):
    return {
        "session_id": "s1",
        "started_at": "2026-11-09 20:00:00",
        "updated_at": "2026-11-09 20:56:00",
        "last_event": "progress",
        "duration_seconds": duration,
        "watched_seconds": watched,
        "max_position_seconds": position,
        "last_position_seconds": position,
    }


def _item(url, session, *, title="卡"):
    item = {
        "url": url,
        "title": title,
        "active": True,
        "completed": False,
        "completed_at": "",
        "watch_sessions": {"s1": session},
        "answers": {"learning_summary": "学生原话"},
        "attachments": {"practice_result": [{"name": "shot.png"}]},
        "self_check_status": "passed",
        "self_check_updated_at": "2026-11-09 21:00:00",
        "submission_status": "submitted",
        "homework_status": "completed",
        "homework_files": {"json": "D:/demo/student_work.json"},
    }
    item["watch_summary"] = progress_io.compute_watch_summary(item)
    return item


def _course(items):
    return {"content_key": "demo", "title": "demo", "items": items}


def test_polluted_short_card_is_repaired_without_touching_answers() -> None:
    polluted = _item(URL_SHORT, _session(1200, 701.29, 1200.0))
    clean = _item(URL_CLEAN, _session(246.0, 245.9, 246.0))
    unknown = _item(URL_UNKNOWN, _session(900, 880, 900))
    answers_before = json.dumps(polluted["answers"], ensure_ascii=False, sort_keys=True)

    report = rd.repair_progress({"courses": {"demo": _course({"a": polluted, "b": clean, "c": unknown})}}, BY_URL)

    assert report["items_changed"] == 1
    assert polluted["watch_sessions"]["s1"]["duration_seconds"] == 41.0
    assert polluted["watch_sessions"]["s1"]["max_position_seconds"] == 41.0
    assert polluted["watch_summary"]["max_position_ratio"] == 1.0
    assert polluted["watch_summary"]["effective_watch_ratio"] == 1.0
    # 答案/附件/自查/提交/完成状态一字不动
    assert json.dumps(polluted["answers"], ensure_ascii=False, sort_keys=True) == answers_before
    assert polluted["attachments"] == {"practice_result": [{"name": "shot.png"}]}
    assert polluted["self_check_status"] == "passed"
    assert polluted["submission_status"] == "submitted"
    assert polluted["completed"] is False
    # 干净记录与配置里没有的卡都不动
    assert clean["watch_sessions"]["s1"]["duration_seconds"] == 246.0
    assert clean["watch_summary"]["max_position_ratio"] == round(245.9 / 246.0, 4)
    assert unknown["watch_sessions"]["s1"]["duration_seconds"] == 900


def test_dry_run_does_not_mutate() -> None:
    polluted = _item(URL_SHORT, _session(1200, 701.29, 1200.0))
    report = rd.repair_progress({"courses": {"demo": _course({"a": polluted})}}, BY_URL, dry_run=True)
    assert report["items_changed"] == 1
    assert polluted["watch_sessions"]["s1"]["duration_seconds"] == 1200


def test_long_video_denominator_is_raised_so_ratio_drops() -> None:
    """76 分钟的卡被写成 1200 秒：修完 ratio 应该变小，而不是被抬成完成。"""
    item = _item(URL_SHORT, _session(1200, 1150.0, 1200.0))
    rd.repair_progress({"courses": {"demo": _course({"a": item})}}, {URL_SHORT: 4609})
    assert item["watch_summary"]["duration_seconds"] == 4609.0
    assert item["watch_summary"]["max_position_ratio"] == round(1150 / 4609, 4)
    assert item["completed"] is False


def test_gate_is_recorded_per_course(tmp_path: Path) -> None:
    state_path = tmp_path / "data_repair_state.json"
    progress_path = tmp_path / "learning_progress.json"
    course_a = _course({"a": _item(URL_SHORT, _session(1200, 701.29, 1200.0))})
    course_b = _course({"b": _item(URL_SHORT, _session(1200, 701.29, 1200.0))})
    progress_path.write_text(json.dumps({"courses": {"A": course_a, "B": course_b}}), encoding="utf-8")

    first = rd.repair_course_watch_durations(
        course_a, {"video_tasks": [{"url": URL_SHORT, "duration": "00:00:41"}]},
        course_key="A", progress_path=progress_path, state_path=state_path,
    )
    assert first["changed"] is True
    second = rd.repair_course_watch_durations(
        course_b, {"video_tasks": [{"url": URL_SHORT, "duration": "00:00:41"}]},
        course_key="B", progress_path=progress_path, state_path=state_path,
    )
    assert second["changed"] is True  # B 没被 A 的闸门挡住
    assert json.loads(state_path.read_text(encoding="utf-8"))["courses"].keys() == {"A", "B"}
    third = rd.repair_course_watch_durations(
        course_b, {"video_tasks": [{"url": URL_SHORT, "duration": "00:00:41"}]},
        course_key="B", progress_path=progress_path, state_path=state_path,
    )
    assert third["changed"] is False
    assert third["report"]["reason"] == "already_repaired"


def test_config_without_declared_duration_is_noop(tmp_path: Path) -> None:
    """旧配置（duration 全空）不能把闸门记成已修，否则配置重生后再也不会修。"""
    state_path = tmp_path / "state.json"
    course = _course({"a": _item(URL_SHORT, _session(1200, 701.29, 1200.0))})
    result = rd.repair_course_watch_durations(
        course, {"video_tasks": [{"url": URL_SHORT, "duration": "", "video_duration_seconds": 0}]},
        course_key="A", state_path=state_path,
    )
    assert result["changed"] is False
    assert result["report"]["reason"] == "config_without_declared_duration"
    assert not state_path.exists()
    assert course["items"]["a"]["watch_sessions"]["s1"]["duration_seconds"] == 1200


def test_save_progress_would_resurrect_polluted_value_without_patch(tmp_path: Path) -> None:
    """复现「修了也白修」：内存修好、磁盘没改，save_progress 的 max 合并把 1200 抬回来。"""
    for name, patch in (("plain", False), ("patched", True)):
        path = tmp_path / f"{name}.json"
        payload = {"courses": {"demo": _course({"a": _item(URL_SHORT, _session(1200, 701.29, 1200.0))})}}
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        progress = json.loads(path.read_text(encoding="utf-8"))
        report = rd.repair_progress(progress, BY_URL)
        assert report["items_changed"] == 1
        if patch:
            rd.patch_progress_file(path, {"courses": [dict(report["courses"][0], course_key="demo")]})
        progress_io.save_progress(path, progress)
        saved = json.loads(path.read_text(encoding="utf-8"))
        duration = saved["courses"]["demo"]["items"]["a"]["watch_sessions"]["s1"]["duration_seconds"]
        assert duration == (41.0 if patch else 1200), name

def test_low_supervision_session_position_is_not_fabricated() -> None:
    """低监管会话的 position 是服务端墙钟，钳进片长会凭空造出「看到 100%」。"""
    session = _session(1200, 701.29, 701.29)
    session["supervision_mode"] = "official_page_low"
    session["authoritative_timer"] = True
    session["low_supervision_seconds"] = 701.29
    session["low_supervision_required_seconds"] = 1200
    session["low_supervision_eligible"] = False
    item = _item(URL_SHORT, session)

    rd.repair_progress({"courses": {"demo": _course({"a": item})}}, BY_URL)

    fixed = item["watch_sessions"]["s1"]
    assert fixed["duration_seconds"] == 41.0
    assert fixed["max_position_seconds"] == 0.0
    assert fixed["last_position_seconds"] == 0.0
    # 墙钟证据原样保留：修完不能把「没看够」变成「看够了」
    assert fixed["watched_seconds"] == 701.29
    assert fixed["low_supervision_eligible"] is False
    assert item["watch_summary"]["max_position_ratio"] == 0.0
    assert item["completed"] is False


def test_clean_low_supervision_session_position_is_also_cleared() -> None:
    """全队口径：低监管的 position 一律不成立，即使时长已经对得上也要清掉。"""
    session = _session(41.0, 41.0, 41.0)
    session["supervision_mode"] = "official_page_low"
    session["authoritative_timer"] = True
    session["low_supervision_seconds"] = 41.0
    session["low_supervision_required_seconds"] = 41.0
    session["low_supervision_eligible"] = True
    item = _item(URL_SHORT, session)
    assert item["watch_summary"]["max_position_ratio"] == 1.0

    rd.repair_progress({"courses": {"demo": _course({"a": item})}}, BY_URL)

    fixed = item["watch_sessions"]["s1"]
    assert fixed["duration_seconds"] == 41.0
    assert fixed["max_position_seconds"] == 0.0
    assert item["watch_summary"]["max_position_ratio"] == 0.0
    # 低监管达标走自己那条分支，不靠 position
    assert fixed["low_supervision_eligible"] is True


def test_summary_effective_seconds_is_capped_at_duration() -> None:
    """41 秒的卡累计播 701 秒：session 里保留原值，summary 里按覆盖度封顶。"""
    item = _item(URL_SHORT, _session(41.0, 41.0, 701.29))
    assert item["watch_sessions"]["s1"]["watched_seconds"] == 701.29
    assert item["watch_summary"]["effective_watch_seconds"] == 41.0
    assert item["watch_summary"]["effective_watch_ratio"] == 1.0


def test_item_entry_and_batch_entry_agree(tmp_path: Path) -> None:
    """逐卡入口（course_view 用）与批量入口必须给同一结果。"""
    batch_item = _item(URL_SHORT, _session(1200, 701.29, 1200.0))
    item_item = _item(URL_SHORT, _session(1200, 701.29, 1200.0))
    rd.repair_progress({"courses": {"demo": _course({"a": batch_item})}}, BY_URL)
    changes = rd.repair_item_watch_durations(item_item, 41, video_id="a")
    assert len(changes) == 1
    path = tmp_path / "learning_progress.json"
    path.write_text(json.dumps({"courses": {"demo": _course({"a": _item(URL_SHORT, _session(1200, 701.29, 1200.0))})}}, ensure_ascii=False), encoding="utf-8")
    assert rd.patch_course_changes(path, "demo", changes)["patched_items"] == 1
    saved = json.loads(path.read_text(encoding="utf-8"))["courses"]["demo"]["items"]["a"]
    assert saved["watch_sessions"]["s1"]["duration_seconds"] == 41.0
    assert saved["watch_summary"] == batch_item["watch_summary"]


def test_gate_helpers(tmp_path: Path) -> None:
    """course_needs_repair / mark_course_repaired 是给 course_view 挂闸门用的薄封装。"""
    state = tmp_path / "state.json"
    assert rd.course_needs_repair("A", state_path=state) is True
    rd.mark_course_repaired("A", items_changed=2, state_path=state)
    assert rd.course_needs_repair("A", state_path=state) is False
    assert rd.course_needs_repair("B", state_path=state) is True


def test_polluted_1200_repair_restores_completion_threshold() -> None:
    """台账现场：41 秒短卡被记成 1200 秒 / position 701，永远够不到 90%。

    自愈后分母回到 41、有效观看与位置比例都到 1.0，双阈值完成判定必须恢复 True。
    这是「看完了显示没达标 / 进度 100% 却显示未看完 / 学完又显示没做完」的根治验证。
    """
    from learning import progress_store as ps

    session = _session(1200.0, 701.29, 701.29)
    item = _item(URL_SHORT, session)
    item["completed"] = True
    item["watch_summary"] = ps.watch_summary(item)
    before = item["watch_summary"]
    assert before["effective_watch_ratio"] < 0.85 and before["max_position_ratio"] < 0.90

    rd.repair_progress({"courses": {"demo": _course({"a": item})}}, BY_URL)
    item["watch_summary"] = ps.watch_summary(item)
    after = item["watch_summary"]
    assert after["duration_seconds"] == 41.0
    assert after["effective_watch_ratio"] >= 0.85
    assert after["max_position_ratio"] >= 0.90
    assert ps._watch_summary_meets_completion_threshold(after) is True


def test_cloud_sync_does_not_roll_back_local_completion(tmp_path: Path) -> None:
    """逛一会儿 / 去自查又显示没做完：云端旧快照不能把本地已完成的卡打回未完成。

    bind_and_sync 用 save_progress(remote) 合并，preserve_completed=True 必须让
    本地带时间戳的 completed=True 压过云端裁剪快照里的 completed=False。
    """
    path = tmp_path / "progress.json"
    local_item = {
        "url": URL_SHORT,
        "completed": True,
        "completed_at": "2026-11-10 22:00:00",
        "completion_state_updated_at": "2026-11-10 22:00:00",
        "watch_sessions": {},
        "watch_summary": {"duration_seconds": 41, "effective_watch_ratio": 1.0, "max_position_ratio": 1.0},
    }
    path.write_text(json.dumps({"courses": {"demo": {"content_key": "X", "items": {"a": local_item}}}}, ensure_ascii=False), encoding="utf-8")
    remote = {"courses": {"demo": {"content_key": "X", "items": {"a": {
        "url": URL_SHORT, "completed": False, "completed_at": "",
        "watch_sessions": {}, "watch_summary": {"duration_seconds": 41},
    }}}}}
    progress_io.save_progress(path, remote)
    saved = json.loads(path.read_text(encoding="utf-8"))["courses"]["demo"]["items"]["a"]
    assert saved.get("completed") is True
