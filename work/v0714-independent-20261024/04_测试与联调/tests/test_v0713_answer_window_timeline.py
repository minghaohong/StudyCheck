"""v0.7.13 作答窗口：真实时间线演示（可复跑，`-s` 可见时间戳）。

跑法：
  pytest tests/test_v0713_answer_window_timeline.py -q -s

它不 mock 时钟：每一步都打印真实墙钟时间，窗口 started_at/expires_at 直接取自
`playback_sessions.json`（生产路径同一份数据），用它证明：
  * 多视频：前 N-1 个达标不开窗，最后一个达标才开；
  * 重播最后一条 / 重启软件 / 自查失败：expires_at 完全不变（不会被刷新）；
  * 不同学习日：各自独立计时；
  * 窗口过期：答案、附件、自查、提交入口全部冻结。
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from tests.test_v0713_answer_window_rules import (  # noqa: E402,F401
    _controller,
    _open_video,
    _watch_fully,
    _window,
    env,
    env_md40,
)


def _now() -> str:
    return datetime.now().strftime("%H:%M:%S.%f")[:-3]


def _ts(epoch: float) -> str:
    return datetime.fromtimestamp(epoch).strftime("%H:%M:%S") if epoch else "-"


def _print_window(label: str, window: dict) -> None:
    print(
        f"[{_now()}] {label}: enabled={window.get('enabled')} frozen={window.get('frozen')} "
        f"started={_ts(window.get('started_at', 0))} expires={_ts(window.get('expires_at', 0))} "
        f"remaining={window.get('remaining_seconds')}s duration={window.get('duration_seconds')}s"
    )


def test_wall_clock_timeline_of_answer_window(env: dict) -> None:
    markdown = env["markdown_path"]
    sessions_path = env["sessions_path"]
    print(f"\n[{_now()}] === 时间线开始：md={markdown.name} sessions={sessions_path} ===")

    day01 = env["by_day"]["day01"]
    day02 = env["by_day"]["day02"]
    assert len(day01) == 2 and len(day02) == 1
    controller = _controller(env)
    v1, v2 = str(day01[0]["id"]), str(day01[1]["id"])

    # --- B1：第 1 集（观看 3600s，远超 20 分钟作答窗口）核验完成 → 只开第 1 集自己的窗口 ---
    record = _open_video(controller, env, day01[0])
    print(f"[{_now()}] 打开第 1 集 v1={v1}，模拟观看 3600s")
    first_result = _watch_fully(controller, record, seconds=3600.0)
    after_first = _window(env, "day01", v1)
    _print_window("B1 完成第 1 集后（应 enabled=True，剩余≈1200s）", after_first)
    assert after_first["enabled"] is True
    assert after_first["duration_seconds"] == 1200
    assert after_first["remaining_seconds"] > 1100, "3600s 观看时间不能吃掉 20 分钟作答窗口"
    assert first_result["answer_window"]["expires_at"] == pytest.approx(after_first["expires_at"], rel=0, abs=0.001)
    assert _window(env, "day01", v2)["enabled"] is False, "第 2 集没核验就没有自己的窗口"
    raw = json.loads(sessions_path.read_text(encoding="utf-8"))["sessions"]
    windowed_ids = {str(entry.get("video_id")) for entry in raw.values() if entry.get("learning_session_expires_at")}
    assert windowed_ids == {v1}, "此时只应该有第 1 集的作答窗口记录"

    # --- B2：第 2 集核验完成 → 它自己的窗口（不共用第 1 集的时间） ---
    record = _open_video(controller, env, day01[1])
    print(f"[{_now()}] 打开第 2 集 v2={v2}，模拟观看 100s")
    result = _watch_fully(controller, record, seconds=100.0)
    opened = _window(env, "day01", v2)
    _print_window("B2 完成第 2 集后（它自己的 20 分钟窗口）", opened)
    assert opened["enabled"] is True and opened["duration_seconds"] == 1200
    assert result["answer_window"]["expires_at"] == pytest.approx(opened["expires_at"], rel=0, abs=0.001)
    assert opened["started_at"] >= after_first["started_at"]
    baseline_expires = opened["expires_at"]
    baseline_started = opened["started_at"]

    # --- B3：重播第 2 集，不延长 ---
    time.sleep(1.2)
    replay = _open_video(controller, env, day01[1])
    _watch_fully(controller, replay, seconds=100.0)
    after_replay = _window(env, "day01", v2)
    _print_window("B3 重播第 2 集后（expires 必须不变）", after_replay)
    assert after_replay["expires_at"] == pytest.approx(baseline_expires, rel=0, abs=0.001)
    assert after_replay["started_at"] == pytest.approx(baseline_started, rel=0, abs=0.001)

    # --- B4：重启软件（新 controller + 同一 sessions.json），不延长 ---
    time.sleep(1.2)
    restarted = _controller(env)
    after_restart = restarted.answer_window(
        {"markdown_path": str(markdown), "day_key": "day01", "video_id": v2}
    )
    _print_window("B4 模拟重启后（expires 必须不变）", after_restart)
    assert after_restart["expires_at"] == pytest.approx(baseline_expires, rel=0, abs=0.001)

    # --- B5：自查失败（Codex 不可用）不延长 ---
    time.sleep(1.2)
    from web_desktop import actions
    from workflows import submit_review

    submit_review.ensure_learning_window_open(
        {"learning_md_path": str(markdown), "learning_day_key": "day01", "learning_video_id": v2}
    )
    try:
        actions.run_self_check("day01")
    except (ValueError, RuntimeError) as exc:
        # v0.9.0 起，没有保存任何视频作业时自查会先被拦下（RuntimeError），
        # 与「Codex 不可用」一样属于自查失败，都不应影响作答窗口计时。
        print(f"[{_now()}] B5 自查失败（预期）：{exc}")
    after_fail = _window(env, "day01", v2)
    _print_window("B5 自查失败后（expires 必须不变）", after_fail)
    assert after_fail["expires_at"] == pytest.approx(baseline_expires, rel=0, abs=0.001)

    # --- B6：不同学习日 / 不同视频各自独立计时 ---
    record2 = _open_video(controller, env, day02[0])
    print(f"[{_now()}] 打开第 2 天唯一视频 {day02[0]['id']}")
    _watch_fully(controller, record2, seconds=200.0)
    day02_window = _window(env, "day02", str(day02[0]["id"]))
    _print_window("B6 第 2 天窗口（独立）", day02_window)
    assert day02_window["enabled"] is True
    assert _window(env, "day01", v2)["expires_at"] == pytest.approx(baseline_expires, rel=0, abs=0.001)

    # --- B8：过期只冻结该视频的答案 / 附件 / 自查入口 ---
    windowed = [
        rec for rec in controller.sessions.tokens.values()
        if str(rec.get("day_key")) == "day01" and rec.get("learning_session_expires_at")
    ]
    assert windowed, "第 1 天应已开启作答窗口"
    for rec in windowed:  # 同一视频多处记录（重播 token）都要一起推到过期
        rec["learning_session_expires_at"] = time.time() - 1
    controller.sessions.write_sessions()
    print(f"[{_now()}] 手工把第 1 天的视频窗口推到过期")
    expired = _window(env, "day01", v2)
    _print_window("B8 过期后（应 frozen=True）", expired)
    assert expired["frozen"] is True
    frozen_checks = []
    for label, call in (
        ("保存答案", lambda: actions.save_homework(v2, {"question_1": "过期后"})),
        # v0.8.7：自查/提交入口不再因 20 分钟用尽被拒，仍要断言它不抛错
        ("自查入口（不应再被拒）", lambda: submit_review.ensure_learning_window_open(
            {"learning_md_path": str(markdown), "learning_day_key": "day01", "learning_video_id": v2})),
    ):
        try:
            call()
        except ValueError as exc:
            frozen_checks.append(label)
            print(f"[{_now()}] B8 {label} 被拒绝：{exc}")
        else:
            print(f"[{_now()}] B8 {label} 放行")
    assert frozen_checks == ["保存答案"]
    # 但按天自查/提交不被单个视频的过期窗口判死（已保存答案仍可提交）
    readiness = actions.submit_readiness("day01")
    assert not any(
        str(check.get("code") or "").startswith("answer_window") and check.get("passed") is False
        for check in readiness["checks"]
    )

    # --- MD 40 分钟分支（独立文件，避免与主 env 的文件冲突） ---
    import tempfile

    md40 = Path(tempfile.mkdtemp(prefix="sc-md40-")) / "task.md"
    md40.write_text("# 作业\n作答时限：40分钟\n", encoding="utf-8")
    from services import playback_service

    print(f"[{_now()}] MD40：answer_window_seconds={playback_service.answer_window_seconds(md40)}s"
          f"（默认 {playback_service.answer_window_seconds(markdown)}s）")
    assert playback_service.answer_window_seconds(md40) == 2400
    assert playback_service.answer_window_seconds(markdown) == 1200
    print(f"[{_now()}] === 时间线结束 ===")
