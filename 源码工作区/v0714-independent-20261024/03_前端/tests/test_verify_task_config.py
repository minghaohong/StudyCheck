"""task_config 时长护栏的回归测试（对应 tools/verify/verify_task_config.py）。"""

from __future__ import annotations

import json
from pathlib import Path

from tools.verify import verify_task_config as vt


def _task(**overrides):
    task = {
        "card_id": "L001",
        "url": "https://www.bilibili.com/video/BV1nkpm6bEPJ/",
        "duration": "00:00:41",
        "video_duration_seconds": 41,
        "watch_required_seconds": 41,
        "task_tier": "short",
    }
    task.update(overrides)
    return task


def _codes(problems):
    return [problem["code"] for problem in problems]


def test_healthy_config_has_no_errors() -> None:
    config = {
        "video_tasks": [
            _task(),
            _task(card_id="L002", duration="00:04:06", video_duration_seconds=246, watch_required_seconds=246),
            _task(
                card_id="L121",
                url="https://www.bilibili.com/video/BV1jNgG69EXW/?p=4",
                duration="01:16:49",
                video_duration_seconds=4609,
                watch_required_seconds=4609,
                task_tier="long",
            ),
        ]
    }
    problems = vt.verify_task_config(config)
    assert [problem for problem in problems if problem["level"] == "error"] == []


def test_empty_duration_reports_zero_seconds_as_error() -> None:
    """v11 现场：duration 全空 + video_duration_seconds=0（连带 tier 判 short）。"""
    config = {"video_tasks": [_task(duration="", video_duration_seconds=0, watch_required_seconds=0)]}
    problems = vt.verify_task_config(config)
    assert "video_duration_seconds_zero" in _codes(problems)
    assert "duration_empty" in _codes(problems)
    assert all(problem["level"] != "error" for problem in problems if problem["code"] == "duration_empty")


def test_declared_duration_mismatch_is_error() -> None:
    """76:49 的卡被写成 1200 秒（20 分钟兜底）——ratio 与 required 两条都要报。"""
    config = {"video_tasks": [_task(duration="01:16:49", video_duration_seconds=1200, watch_required_seconds=1200)]}
    codes = _codes(vt.verify_task_config(config))
    assert "seconds_vs_declared_ratio" in codes


def test_multipart_whole_playlist_duration_is_error() -> None:
    """多 P 卡拿到整片累加时长（11569s），播放页分母会变成整片。"""
    config = {
        "video_tasks": [
            _task(
                url="https://www.bilibili.com/video/BV1jNgG69EXW/?p=4",
                duration="03:12:49",
                video_duration_seconds=11569,
                watch_required_seconds=11569,
            )
        ]
    }
    assert "multipart_whole_playlist_duration" in _codes(vt.verify_task_config(config))


def test_missing_video_tasks_is_error() -> None:
    assert "no_video_tasks" in _codes(vt.verify_task_config({"video_tasks": []}))


def test_required_lower_than_duration_is_only_warning() -> None:
    """老师把门槛设得比视频短是合法配置，不能硬判失败。"""
    problems = vt.verify_task_config(
        {"video_tasks": [_task(duration="00:04:06", video_duration_seconds=246, watch_required_seconds=180)]}
    )
    assert [p for p in problems if p["level"] == "error"] == []
    assert "required_lt_duration" in _codes(problems)


def test_required_above_duration_is_warning() -> None:
    """门槛高于片长只是配置不自洽，运行时会 min() 压到片长，所以只告警。"""
    problems = vt.verify_task_config(
        {"video_tasks": [_task(duration="00:00:41", video_duration_seconds=41, watch_required_seconds=1200)]}
    )
    assert "required_gt_duration" in _codes(problems)
    assert [p for p in problems if p["level"] == "error"] == []


def test_required_zero_with_known_duration_is_error() -> None:
    """回归：时长修好了、门槛却还是 0（运行时会回落 1200 秒）。"""
    problems = vt.verify_task_config(
        {"video_tasks": [_task(duration="01:16:49", video_duration_seconds=4609, watch_required_seconds=0)]}
    )
    assert "watch_required_seconds_zero" in _codes(problems)


def test_cli_exit_codes(tmp_path: Path) -> None:
    good = tmp_path / "good_task_config.json"
    good.write_text(json.dumps({"video_tasks": [_task()]}, ensure_ascii=False), encoding="utf-8")
    bad = tmp_path / "bad_task_config.json"
    bad.write_text(
        json.dumps({"video_tasks": [_task(duration="", video_duration_seconds=0, watch_required_seconds=0)]}),
        encoding="utf-8",
    )
    assert vt.main([str(good), "--quiet"]) == 0
    assert vt.main([str(bad), "--quiet"]) == 1


def test_hms_to_seconds_accepts_short_and_hour_forms() -> None:
    assert vt.hms_to_seconds("00:00:41") == 41
    assert vt.hms_to_seconds("30:09") == 1809
    assert vt.hms_to_seconds("1:16:49") == 4609
    assert vt.hms_to_seconds("") == 0
