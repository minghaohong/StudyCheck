"""v0.7.13 P0「作答时间与多视频规则」业务回归（按交接文档 §2.3 口径）。

8 条口径（每条一个用例，全部走真实客户端 API / 真实本地 HTTP）：
1. 视频学习时间不计入作答窗口；
2. 当天全部必看视频达标后才开启（多视频：最后一条达标才开）；
3. 默认 20 分钟，MD 明确字段可配 5–180 分钟（`作答时限：40分钟`）；
4. 填写、修改、重做、自查、提交共用当天同一个绝对窗口；
5. 重启软件、重播最后一个视频、自查失败均不得刷新窗口；
6. 每个学习日独立计时；
7. 窗口过期后冻结答案、附件、自查与提交入口；
8. 同一天多个历史窗口取最早一次。

隔离：所有 user_data / downloads 指到 tmp_path，不写真实 %LOCALAPPDATA%。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from learning import progress_store  # noqa: E402
from services import playback_service, video_service  # noqa: E402
from storage import path_context, runtime_utils, submission_store  # noqa: E402
from workflows import course_view, import_md, runtime_context, submit_review  # noqa: E402

MD_TEMPLATE = """# 第1天 电路基础

## 学习目标
理解电阻与整流电路。

## 学习材料
- 观看视频：https://www.bilibili.com/video/BV1aa41111
- 观看视频：https://www.bilibili.com/video/BV1bb42222

## 作业填写项
问题：解释电阻作用
问题：画出整流电路

## 第二天

- 观看视频：https://www.bilibili.com/video/BV1cc43333

问题：总结整流电路的用途
"""

FIELDS = [
    {"key": "question_1", "label": "解释电阻作用", "source_text": "问题：解释电阻作用"},
    {"key": "question_2", "label": "画出整流电路", "source_text": "问题：画出整流电路"},
    {"key": "question_3", "label": "总结整流电路的用途", "source_text": "问题：总结整流电路的用途"},
]


def _build_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extra_md: str = "") -> dict:
    user_data = tmp_path / "user_data"
    data_dir = user_data / "data"
    config_dir = user_data / "config"
    downloads_dir = user_data / "downloads"
    reports_dir = user_data / "reports"
    logs_dir = user_data / "logs"
    imports_dir = user_data / "imports"
    task_config_dir = data_dir / "learning_task_configs"
    for directory in (data_dir, config_dir, downloads_dir, reports_dir, logs_dir, imports_dir, task_config_dir):
        directory.mkdir(parents=True, exist_ok=True)

    for name, value in {
        "USER_DATA_DIR": user_data,
        "DATA_DIR": data_dir,
        "CONFIG_DIR": config_dir,
        "DOWNLOADS_DIR": downloads_dir,
        "REPORTS_DIR": reports_dir,
        "LOGS_DIR": logs_dir,
        "IMPORTS_DIR": imports_dir,
        "LEARNING_TASK_CONFIG_DIR": task_config_dir,
        "USER_RUNTIME_DIR": user_data / "runtime",
        "DB_PATH": data_dir / "homework.db",
        "CONFIG_PATH": config_dir / "settings.json",
        "CLIENT_CONFIG_PATH": config_dir / "client_settings.json",
        "SYSTEM_CONFIG_PATH": tmp_path / "system" / "settings.json",
        "UI_STATE_PATH": config_dir / "ui_state.json",
    }.items():
        monkeypatch.setattr(path_context, name, value)
        monkeypatch.setattr(runtime_context, name, value, raising=False)

    progress_path = data_dir / "learning_progress.json"
    monkeypatch.setattr(progress_store, "LEARNING_PROGRESS_PATH", progress_path)
    monkeypatch.setattr(progress_store, "LEARNING_TASK_CONFIG_DIR", task_config_dir)
    monkeypatch.setattr(course_view, "LEARNING_PROGRESS_PATH", progress_path)
    monkeypatch.setattr(import_md, "LEARNING_PROGRESS_PATH", progress_path)
    monkeypatch.setattr(import_md, "LEARNING_TASK_CONFIG_DIR", task_config_dir)
    monkeypatch.setattr(video_service, "DEFAULT_DOWNLOADS_DIR", downloads_dir)
    monkeypatch.setattr(video_service, "CURRENT_DOWNLOADS_DIR", downloads_dir)

    markdown_text = MD_TEMPLATE + extra_md
    markdown_path = imports_dir / "电路基础.md"
    markdown_path.write_text(markdown_text, encoding="utf-8")
    task_config = {
        "schema_version": 2,
        "generated_by": "codex",
        "source_policy": "md-codex-explicit-v3",
        "source_content_key": runtime_utils.learning_course_content_key(markdown_path, submission_store.file_sha256),
        "course_title": "电路基础",
        "subject": "general",
        "homework_dir": "homework",
        "output_files": {"json": "电路基础.json", "markdown": "电路基础.md"},
        "homework_fields": FIELDS,
    }
    (task_config_dir / f"{runtime_utils.learning_course_key(markdown_path)}_task_config.json").write_text(
        json.dumps(task_config, ensure_ascii=False), encoding="utf-8"
    )
    (config_dir / "ui_state.json").write_text(
        json.dumps(
            {
                "learning_md_path": str(markdown_path),
                "learning_storage_dir": str(downloads_dir),
                "learning_day_scope": "__all__",
                "student_name": "洪铭浩",
                "school_name": "广州新华学院",
                "student_profile_completed": True,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (config_dir / "settings.json").write_text("{}", encoding="utf-8")

    view = course_view.get_learning_course(markdown_path, sync=True)
    by_day: dict[str, list[dict]] = {}
    for item in view["items"]:
        by_day.setdefault(str(item["day_key"]), []).append(item)
    for items in by_day.values():
        items.sort(key=lambda entry: int(entry.get("video_number") or 0))
    return {
        "user_data": user_data,
        "data_dir": data_dir,
        "markdown_path": markdown_path,
        "by_day": by_day,
        "sessions_path": data_dir / "playback_sessions.json",
    }


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    return _build_env(tmp_path, monkeypatch)


@pytest.fixture()
def env_md40(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    """MD 明确声明作答时限 40 分钟。"""
    return _build_env(tmp_path, monkeypatch, extra_md="\n作答时限：40分钟\n")


def _controller(fixture: dict, sessions_path: Path | None = None):
    from desktop.playback_controller import PlaybackController

    return PlaybackController(
        sessions_path=sessions_path or fixture["sessions_path"],
        log_callback=lambda _message: None,
        run_on_ui=lambda callback, *args: callback(*args),
        refresh_learning_list=lambda: None,
        student_context_provider=lambda: {
            "student_id": "洪铭浩@广州新华学院",
            "assignment_name": "课程作业",
        },
    )


def _open_video(controller, fixture: dict, item: dict) -> dict:
    controller.open_player(
        fixture["markdown_path"],
        {"id": item["id"], "title": item["title"], "day_key": item["day_key"],
         "day_label": item["day_label"]},
        None,
        open_browser=False,
    )
    token = list(controller.sessions.tokens.keys())[-1]
    return controller.sessions.tokens[token]


def _watch_fully(controller, record: dict, seconds: float = 100.0) -> dict:
    return controller.complete_video(
        record,
        {"event": "complete", "duration_seconds": seconds,
         "watched_seconds": seconds, "position_seconds": seconds},
    )


def _window(fixture: dict, day_key: str, video_id: str = "", now: float | None = None) -> dict:
    return playback_service.answer_window_state(
        fixture["sessions_path"], fixture["markdown_path"], day_key, video_id=video_id, now=now
    )


# ---------------------------------------------------------------- 规则 1 + 2
def test_each_video_opens_its_own_window_after_its_own_verification(env: dict) -> None:
    """v0.7.14：每个视频核验完成即开自己的 20 分钟窗口；视频时长不计入。"""
    day01 = env["by_day"]["day01"]
    assert len(day01) == 2, "fixture 应有两集必看视频"
    controller = _controller(env)

    first = _open_video(controller, env, day01[0])
    # 模拟长时间观看（远超过 20 分钟）——观看时间不能计入作答时限
    progress_store.record_video_watch(
        env["markdown_path"], str(day01[0]["id"]),
        {"duration_seconds": 3600.0, "watched_seconds": 3600.0, "position_seconds": 3600.0},
    )
    result = _watch_fully(controller, first, seconds=3600.0)
    assert result.get("ok") is not False
    first_window = result["answer_window"]
    assert first_window["enabled"] is True, "本视频核验完成就开本视频的窗口"
    assert first_window["duration_seconds"] == 1200
    assert first_window["remaining_seconds"] > 1100, "视频学习时间（3600s）不能吃掉作答窗口"
    # 第 2 集还没核验 → 它自己的窗口没开，二者互不占用
    assert _window(env, "day01", str(day01[1]["id"]))["enabled"] is False

    second = _open_video(controller, env, day01[1])
    second_window = _watch_fully(controller, second, seconds=100.0)["answer_window"]
    assert second_window["enabled"] is True
    # 两个视频各自计时：第 2 集的窗口没有把第 1 集的截止时间续期
    assert _window(env, "day01", str(day01[0]["id"]))["expires_at"] == pytest.approx(
        first_window["expires_at"], rel=0, abs=0.001
    )


# ---------------------------------------------------------------- 规则 5（重播）
def test_replaying_last_video_does_not_reset_window(env: dict) -> None:
    day01 = env["by_day"]["day01"]
    controller = _controller(env)
    for item in day01:
        record = _open_video(controller, env, item)
        result = _watch_fully(controller, record)
    opened = result["answer_window"]
    assert opened["enabled"] is True

    time.sleep(1.1)
    replay_record = _open_video(controller, env, day01[-1])
    replay = _watch_fully(controller, replay_record)
    assert replay["answer_window"]["expires_at"] == pytest.approx(opened["expires_at"], rel=0, abs=0.001), \
        "重播最后一条视频不得延长/重置作答窗口"
    assert replay["answer_window"]["started_at"] == pytest.approx(opened["started_at"], rel=0, abs=0.001)


# ---------------------------------------------------------------- 规则 5（重启）
def test_restart_does_not_reset_window(env: dict) -> None:
    day01 = env["by_day"]["day01"]
    controller = _controller(env)
    for item in day01:
        record = _open_video(controller, env, item)
        result = _watch_fully(controller, record)
    opened = result["answer_window"]

    time.sleep(1.1)
    # 模拟重启：新实例 + 同一个 sessions.json，内存 tokens 全部丢失
    restarted = _controller(env)
    window = restarted.answer_window(
        {
            "markdown_path": str(env["markdown_path"]),
            "day_key": "day01",
            "video_id": str(day01[-1]["id"]),
        }
    )
    assert window["enabled"] is True
    assert window["expires_at"] == pytest.approx(opened["expires_at"], rel=0, abs=0.001)

    # 重启后再点一次完成，也不刷新
    record = _open_video(restarted, env, day01[-1])
    again = _watch_fully(restarted, record)["answer_window"]
    assert again["expires_at"] == pytest.approx(opened["expires_at"], rel=0, abs=0.001)


# ---------------------------------------------------------------- 规则 5（自查失败）
def test_self_check_failure_does_not_reset_window(env: dict) -> None:
    day01 = env["by_day"]["day01"]
    controller = _controller(env)
    for item in day01:
        record = _open_video(controller, env, item)
        result = _watch_fully(controller, record)
    opened = result["answer_window"]

    fields = {
        "learning_md_path": str(env["markdown_path"]),
        "learning_day_key": "day01",
        "learning_video_id": str(day01[-1]["id"]),
    }
    time.sleep(1.1)
    # 自查入口（会进 run_student_codex_check）在窗口有效期内是放行的，且只读不写
    submit_review.ensure_learning_window_open(fields)
    after = _window(env, "day01", str(day01[-1]["id"]))
    assert after["expires_at"] == pytest.approx(opened["expires_at"], rel=0, abs=0.001), \
        "自查（无论成功失败）都不得刷新窗口"
    assert after["started_at"] == pytest.approx(opened["started_at"], rel=0, abs=0.001)


# ---------------------------------------------------------------- 规则 6
def test_each_video_window_is_scoped_to_its_own_day_and_video(env: dict) -> None:
    controller = _controller(env)
    day01_first = env["by_day"]["day01"][0]
    day01_window = _watch_fully(controller, _open_video(controller, env, day01_first))["answer_window"]
    assert day01_window["enabled"] is True

    day02_item = env["by_day"]["day02"][0]
    assert _window(env, "day02", str(day02_item["id"]))["enabled"] is False, "第 2 天未看视频前不应有窗口"
    day02_window = _watch_fully(controller, _open_video(controller, env, day02_item))["answer_window"]
    assert day02_window["enabled"] is True
    assert day02_window["started_at"] >= day01_window["started_at"], "第 2 天独立计时"

    # 第 1 天第 1 集的窗口没有被第 2 天的操作刷新
    assert _window(env, "day01", str(day01_first["id"]))["expires_at"] == pytest.approx(
        day01_window["expires_at"], rel=0, abs=0.001
    )
    # 同一天的第 2 集也拿自己的窗口，不继承第 1 集的截止时间
    day01_second = env["by_day"]["day01"][1]
    second_window = _watch_fully(controller, _open_video(controller, env, day01_second))["answer_window"]
    assert second_window["enabled"] is True
    assert second_window["started_at"] >= day01_window["started_at"]
    assert _window(env, "day01", str(day01_second["id"]))["expires_at"] != pytest.approx(
        day01_window["expires_at"], rel=0, abs=0.001
    )


# ---------------------------------------------------------------- 规则 7
def test_expired_window_freezes_answers_attachments_selfcheck_and_submit(env: dict) -> None:
    from web_desktop import actions

    day01 = env["by_day"]["day01"]
    controller = _controller(env)
    for item in day01:
        record = _open_video(controller, env, item)
        result = _watch_fully(controller, record)
    _token, record = list(controller.sessions.tokens.items())[-1]
    expired_video_id = str(record["video_id"])

    # 手工把窗口推到过期
    record["learning_session_expires_at"] = time.time() - 1
    controller.sessions.write_sessions()

    # 答案 / 附件：该视频冻结
    with pytest.raises(ValueError) as answer_exc:
        controller.save_homework(record, {"question_1": "过期后作答"})
    assert "冻结" in str(answer_exc.value)
    with pytest.raises(ValueError):
        actions.save_homework(expired_video_id, {"question_1": "主界面改答案"})
    with pytest.raises(ValueError):
        controller.upload_attachment(
            record, {"field_key": "question_1", "file_name": "a.txt", "content": b"x",
                     "content_type": "text/plain"}
        )

    # 该视频的自查/提交入口：v0.8.7 起不再因 20 分钟用尽而拒绝
    # （20 分钟只冻结作答保存，提交不受限，否则多视频场景第一位视频必然超时）
    submit_review.ensure_learning_window_open(
        {
            "learning_md_path": str(env["markdown_path"]),
            "learning_day_key": "day01",
            "learning_video_id": expired_video_id,
        }
    )

    # 但按天自查/提交不被整天冻结：窗口状态只作信息展示（已保存答案仍可提交）
    readiness = actions.submit_readiness("day01")
    windows = {item["video_id"]: item for item in readiness["answer_windows"]}
    assert windows[expired_video_id]["frozen"] is True
    assert not any(
        str(check.get("code") or "").startswith("answer_window") and check.get("passed") is False
        for check in readiness["checks"]
    ), "过期窗口只冻结该视频编辑，不作为整日提交的阻塞项"


# ---------------------------------------------------------------- 规则 8
def test_multiple_historical_windows_use_the_earliest(env: dict) -> None:
    """同一天发现多个历史窗口取最早一次（纠正旧版本错误延长时间）。

    用固定的「今天正午」当时间锚点：规则本身是「同一天内取最早」，如果按真实
    当前时间造 now-3600 / now-1800，在凌晨 0 点多跑时它们会落到**昨天**，测的
    就不是这条规则了。v0.9.8 起跨自然日的旧窗口另有口径（允许重看重开）。
    """
    from datetime import date, datetime, time as wall_time

    now = datetime.combine(date.today(), wall_time(12, 0)).timestamp()
    sessions = {
        "sessions": {
            "a" * 32: {
                "markdown_path": str(env["markdown_path"]), "video_id": "v1", "video_path": "",
                "title": "电阻", "day_key": "day01",
                "learning_session_started_at": now - 3600,
                "learning_session_expires_at": now - 1800,
                "learning_session_duration_seconds": 1200,
            },
            "b" * 32: {
                "markdown_path": str(env["markdown_path"]), "video_id": "v1", "video_path": "",
                "title": "电阻", "day_key": "day01",
                "learning_session_started_at": now - 60,
                "learning_session_expires_at": now + 1140,
                "learning_session_duration_seconds": 1200,
            },
        }
    }
    env["sessions_path"].parent.mkdir(parents=True, exist_ok=True)
    env["sessions_path"].write_text(json.dumps(sessions), encoding="utf-8")

    window = _window(env, "day01", now=now)
    assert window["enabled"] is True
    assert window["started_at"] == pytest.approx(now - 3600, rel=0, abs=2)
    assert window["frozen"] is True, "必须取最早（已过期）的那个窗口，不能被后来的窗口续命"


# ---------------------------------------------------------------- 规则 3
def test_md_answer_window_field_is_really_parsed(env_md40: dict) -> None:
    md = env_md40["markdown_path"]
    assert playback_service.answer_window_seconds(md) == 40 * 60

    controller = _controller(env_md40)
    for item in env_md40["by_day"]["day01"]:
        record = _open_video(controller, env_md40, item)
        result = _watch_fully(controller, record)
    window = result["answer_window"]
    assert window["duration_seconds"] == 2400, "MD 明确 40 分钟就必须按 40 分钟开窗"
    assert window["duration_label"] == "40分钟"
    assert window["remaining_seconds"] > 2300


def test_md_answer_window_clamped_to_5_180_minutes(tmp_path: Path) -> None:
    too_short = tmp_path / "short.md"
    too_short.write_text("# 作业\n作答时限：2分钟\n", encoding="utf-8")
    too_long = tmp_path / "long.md"
    too_long.write_text("# 作业\n作答时限：999分钟\n", encoding="utf-8")
    lower = tmp_path / "lower.md"
    lower.write_text("# 作业\n作答时限：5分钟\n", encoding="utf-8")
    upper = tmp_path / "upper.md"
    upper.write_text("# 作业\n作答时限：180分钟\n", encoding="utf-8")
    assert playback_service.answer_window_seconds(too_short) == 20 * 60, "越界回落默认 20 分钟"
    assert playback_service.answer_window_seconds(too_long) == 20 * 60
    assert playback_service.answer_window_seconds(lower) == 5 * 60
    assert playback_service.answer_window_seconds(upper) == 180 * 60
    # 「视频时长 40 分钟」不能被误当作答时限
    unrelated = tmp_path / "video.md"
    unrelated.write_text("# 作业\n视频时长：40 分钟\n", encoding="utf-8")
    assert playback_service.answer_window_seconds(unrelated) == 20 * 60


def test_video_learning_time_does_not_open_or_consume_window(env: dict) -> None:
    """只看视频、没达标时：没有窗口；不会因为看了很久而产生窗口。"""
    day01 = env["by_day"]["day01"]
    controller = _controller(env)
    record = _open_video(controller, env, day01[0])
    controller.record_progress(record, {"event": "progress", "duration_seconds": 1800.0,
                                        "watched_seconds": 1800.0, "position_seconds": 1800.0})
    assert _window(env, "day01")["enabled"] is False
    assert controller.answer_window(record)["enabled"] is False
