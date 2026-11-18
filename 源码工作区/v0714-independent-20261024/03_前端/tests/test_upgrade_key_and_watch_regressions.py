"""0.10.1 升级现场的三条硬护栏（2026-11-12 排查结论的回归测试）。

现场症状：升级后「老是读不到相关的作业和本地记录」，自查明明看完了却报
「视频没有完成」，学生要反复重导 md 才能交上去。根因三条：

A. **键口径分叉**：读取侧按 md 正文摘要认领了旧课程，写入侧仍用「文件名 +
   路径哈希」的裸键，于是首页有 121 张卡、一播放就说「找不到当前视频记录」。
B. **1200 秒脏分母**：播放器拿不到真实时长时回退 1200 秒门槛并写进 session，
   汇总层每存一次盘都取 max，41 秒的短片分母永远是 1200，比例 3% 永远不达标。
C. **两条判定口径分叉**：提交前清单采信「播放器 completed」，硬校验只看比例，
   清单说达标、自查说没看完。

本文件固定 A/B/C 三条不被改回去。
"""
from __future__ import annotations

import json
from pathlib import Path

from learning import day_submit_store, progress_io, progress_store
from storage import runtime_utils

URL = "https://www.bilibili.com/video/BV1nkpm6bEPJ/"


def _write_md(path: Path, body: str = "# 课程A\n\n01 设置与界面｜第1周｜L001｜00:00:41\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def _content_key(md: Path) -> str:
    from storage import submission_store

    return runtime_utils.learning_course_content_key(md, submission_store.file_sha256)


def _watch_summary(*, declared: float, recorded: float, watched: float, position: float) -> dict:
    item = {
        "video_duration_seconds": declared,
        "watch_sessions": {
            "s1": {
                "session_id": "s1",
                "duration_seconds": recorded,
                "watched_seconds": watched,
                "max_position_seconds": position,
                "last_position_seconds": position,
                "updated_at": "2026-11-12 10:00:00",
            }
        },
    }
    return progress_io.compute_watch_summary(item)


def test_write_path_resolves_course_after_md_moved(tmp_path: Path, monkeypatch) -> None:
    """根因 A：md 换目录/改名后，写入链路必须认领到旧课程，而不是报「找不到记录」。"""
    old_md = _write_md(tmp_path / "微信临时" / "课程A.md")
    new_md = _write_md(tmp_path / "桌面" / "课程A_副本.md")
    progress_path = tmp_path / "learning_progress.json"
    monkeypatch.setattr(progress_store, "LEARNING_PROGRESS_PATH", progress_path)

    old_key = runtime_utils.learning_course_key(old_md)
    task_dir = tmp_path / "downloads" / "课程A" / "Day01" / "Video001"
    task_dir.mkdir(parents=True)
    progress = {
        "courses": {
            old_key: {
                "markdown_path": str(old_md),
                "content_key": _content_key(old_md),
                "title": "课程A",
                "download_dir": str(task_dir.parent.parent),
                "items": {
                    "vid1": {
                        "url": URL,
                        "index": 1,
                        "video_number": 1,
                        "task_dir": str(task_dir),
                        "completed": False,
                    }
                },
            }
        }
    }
    progress_store.save_progress(progress)

    # 新路径的裸键一定是另一个（含路径哈希），所以修复前这里必然返回 None。
    assert runtime_utils.learning_course_key(new_md) != old_key
    resolved = progress_store._course_item_for_update(new_md, "vid1")
    assert resolved is not None, "写入链路没认领到旧课程 → 学生一播放就报「找不到当前视频记录」"
    _progress, course, item = resolved
    assert course.get("markdown_path") == str(old_md)
    assert item.get("url") == URL


def test_inflated_denominator_is_corrected_to_declared_duration() -> None:
    """根因 B：落库分母是 1200 秒兜底值时，按 md 声明片长还原比例。"""
    summary = _watch_summary(declared=41, recorded=1200, watched=41, position=41)
    assert summary["duration_seconds"] == 41
    assert summary["effective_watch_ratio"] == 1.0
    assert summary["max_position_ratio"] == 1.0

    # 反向不动：声明值比落库值大（声明本身可能是 1200 脏值）时，不能把分母改大。
    other = _watch_summary(declared=1200, recorded=41, watched=41, position=41)
    assert other["duration_seconds"] == 41
    assert other["effective_watch_ratio"] == 1.0


def _gate_fixture(tmp_path: Path) -> tuple[dict, list[dict]]:
    task_dir = tmp_path / "task"
    homework_dir = task_dir / "homework"
    homework_dir.mkdir(parents=True)
    (homework_dir / "student_work.json").write_text(
        json.dumps({"answers": {"q1": "我的作答"}}, ensure_ascii=False), encoding="utf-8"
    )
    task_config = {
        "homework_fields": [{"key": "q1", "label": "问题1"}],
        "video_tasks": [{"url": URL, "video_duration_seconds": 41, "watch_required_seconds": 41}],
        "output_files": {"json": "student_work.json"},
    }
    item = {
        "url": URL,
        "index": 1,
        "video_number": 1,
        "title": "设置与界面",
        "day_key": "2026-11-12",
        "task_dir": str(task_dir),
        "video_duration_seconds": 41,
        "completed": True,
        "watch_summary": _watch_summary(declared=41, recorded=1200, watched=41, position=41),
    }
    return task_config, [item]


def test_hard_gate_trusts_player_completed_like_the_checklist(tmp_path: Path) -> None:
    """根因 C：清单说达标、硬校验也必须达标（不能一边放行一边拦）。"""
    task_config, items = _gate_fixture(tmp_path)
    codes = {issue["code"] for issue in day_submit_store.validate_day_submission(items, task_config.get("homework_fields", []), task_config)}
    assert "watch_incomplete" not in codes
    assert "missing_watch" not in codes

    readiness = day_submit_store.day_readiness(items, task_config["homework_fields"], task_config, "")
    watch_check = next(check for check in readiness["checks"] if check["code"] == "watch")
    assert watch_check["passed"] is True


def test_hard_gate_still_blocks_when_completion_is_fake(tmp_path: Path) -> None:
    """护栏不能放过脏数据造出来的假 completed：落库时长与声明片长对不上就还得拦。"""
    task_config, items = _gate_fixture(tmp_path)
    items[0]["watch_summary"] = {
        "duration_seconds": 1200,
        "effective_watch_ratio": 0.12,
        "max_position_ratio": 0.12,
        "last_event_at": "2026-11-12 10:00:00",
    }
    items[0]["completed"] = True
    codes = {issue["code"] for issue in day_submit_store.validate_day_submission(items, task_config["homework_fields"], task_config)}
    assert "watch_incomplete" in codes


def test_task_config_cache_is_recovered_by_content_after_path_move(tmp_path: Path, monkeypatch) -> None:
    """md 换路径后，按正文摘要找回同一份解析缓存，不再逼学生重导 md / 重跑 Codex。"""
    old_md = _write_md(tmp_path / "微信临时" / "课程A.md")
    new_md = _write_md(tmp_path / "桌面" / "课程A_副本.md")
    config_dir = tmp_path / "learning_task_configs"
    config_dir.mkdir()
    monkeypatch.setattr(progress_store, "LEARNING_TASK_CONFIG_DIR", config_dir)

    payload = {
        "source_policy": progress_store.LEARNING_TASK_CONFIG_SOURCE_POLICY,
        "source_content_key": _content_key(old_md),
        "homework_fields": [{"key": "q1", "label": "问题1"}],
        "video_tasks": [{"url": URL, "video_duration_seconds": 41}],
    }
    old_name = f"{runtime_utils.learning_course_key(old_md)}_{progress_store.LEARNING_TASK_CONFIG_NAME}"
    (config_dir / old_name).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    loaded = progress_store._load_task_config(new_md)
    assert loaded["video_tasks"][0]["url"] == URL

    # 复制成当前路径的规范文件名，下次直接命中，不再扫目录。
    new_name = f"{runtime_utils.learning_course_key(new_md)}_{progress_store.LEARNING_TASK_CONFIG_NAME}"
    assert (config_dir / new_name).exists()


# ==== 「改答案重查后依旧显示答案已修改，请重查」====
# 现场：改完答案重新自查，状态一直停在 stale，关掉软件重开也一样。
# 两个原因叠在一起：
#   1) 自查通过只写了 self_check_state/<task_dir哈希>.json，进度卡上的
#      self_check_status / self_check_updated_at 从来没人写；task_dir 一旦
#      换机器/换目录，那份状态文件就再也找不到，界面只能永久吃旧值。
#   2) 状态判定用字符串比时间，本地 "2026-11-12 23:30:00" 和云端
#      "2026-11-12T23:30:00+08:00" 混在一起时，空格 < 'T'，本地永远算「更早」。


def test_self_check_status_tolerates_mixed_timestamp_formats() -> None:
    from web_desktop import state

    raw = {
        "self_check_status": "checked",
        "self_check_updated_at": "2026-11-12T23:30:05+08:00",
        "homework_updated_at": "2026-11-12 23:30:00",
        "task_dir": "",
    }
    assert state._self_check_status_for(raw) == "checked"

    # 反过来：作业确实是在自查之后又改的（晚 1 分钟），必须判成待重查。
    raw["homework_updated_at"] = "2026-11-12 23:31:00"
    assert state._self_check_status_for(raw) == "stale"


def test_self_check_pass_is_recorded_even_without_homework_fingerprint(tmp_path: Path) -> None:
    """作业文件读不出来时也必须记下「这次通过了」，否则那张卡永远卡在待重查。"""
    task_dir = tmp_path / "task"
    task_dir.mkdir()
    item = {"url": URL, "task_dir": str(task_dir), "index": 1}
    task_config = {"homework_fields": [], "output_files": {"json": "student_work.json"}}

    assert day_submit_store.mark_self_check_passed(item, task_config) is True
    recorded = day_submit_store._read_self_check_state(item, task_config)
    assert recorded.get("passed") is True
    assert recorded.get("checked_at")


def test_self_check_state_written_to_progress_card(tmp_path: Path, monkeypatch) -> None:
    """通过自查后，进度卡上必须有 status/updated_at；这是跨目录、跨机器唯一留得住的证据。"""
    progress_path = tmp_path / "learning_progress.json"
    monkeypatch.setattr(progress_store, "LEARNING_PROGRESS_PATH", progress_path)
    progress = {"courses": {"k1": {"items": {"v1": {"index": 1, "task_dir": ""}}}}}
    progress_store.save_progress(progress)

    written = progress_io.mark_items_self_check_state(
        progress_path, "k1", ["v1"], status="checked", submission_id="sub-1",
    )
    assert written == ["v1"]
    item = progress_store.load_progress()["courses"]["k1"]["items"]["v1"]
    assert item["self_check_status"] == "checked"
    assert item["self_check_updated_at"]
    assert item["self_check_submission_id"] == "sub-1"
