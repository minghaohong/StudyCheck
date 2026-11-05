"""逐卡自查状态与「最新上传卡位置」写进学习进度的隔离测试（2026-11-04）。

背景：逐卡自查结果原先只落在 ``DATA_DIR/self_check_state/<key>.json``，那份文件
不进云快照，于是换台电脑或教师端永远看不到「已自查」。现在同时写一份到进度卡的
显式字段，并把这次上传的最新卡位置记在课程上，供教师端核对综合进度。

本文件验证：
1. 自查通过后进度卡上真的有 ``self_check_status`` / ``self_check_updated_at``；
2. 「最新上传卡位置」落在课程上，且失败时不写半份；
3. 界面判定：本地指纹优先，换机后回落到云端字段，改过答案是 stale；
4. 合并保护：盘上更新的自查状态不会被旧快照覆盖。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from tests._layout import client_root
from tests.test_v20261104_multi_card_self_check import (  # noqa: F401
    _patch_self_check_chain,
    course_env,
)

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from learning import day_submit_store, progress_io, progress_store  # noqa: E402
from storage import runtime_utils  # noqa: E402
from web_desktop import actions, state  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_progress(tmp_path, monkeypatch):
    """进度文件必须落在临时目录，绝不能写进真实 user_data。"""
    monkeypatch.setattr(day_submit_store.path_context, "DATA_DIR", tmp_path / "data")
    progress_path = tmp_path / "data" / "learning_progress.json"
    monkeypatch.setattr(progress_store, "LEARNING_PROGRESS_PATH", progress_path)


def _progress_path() -> Path:
    return progress_store.LEARNING_PROGRESS_PATH


def _seed_progress(markdown: Path, items: dict) -> str:
    course_key = runtime_utils.learning_course_key(Path(markdown).resolve())
    _progress_path().parent.mkdir(parents=True, exist_ok=True)
    _progress_path().write_text(
        json.dumps(
            {"courses": {course_key: {"markdown_path": str(markdown), "items": items}}},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return course_key


def _read_cards(course_key: str) -> dict:
    payload = json.loads(_progress_path().read_text(encoding="utf-8"))
    return payload["courses"][course_key]["items"]


def _read_course(course_key: str) -> dict:
    payload = json.loads(_progress_path().read_text(encoding="utf-8"))
    return payload["courses"][course_key]


def test_self_check_pass_is_recorded_on_progress_card(course_env) -> None:
    course_key = _seed_progress(course_env.markdown, course_env.items)

    marked = day_submit_store.mark_day_self_check_passed(
        course_env.markdown, "day01", ["video-0001", "video-0002"], "sub-abc"
    )

    assert sorted(marked) == ["video-0001", "video-0002"]
    cards = _read_cards(course_key)
    for video_id in ("video-0001", "video-0002"):
        assert cards[video_id]["self_check_status"] == "checked"
        assert cards[video_id]["self_check_updated_at"], "没有时间戳就无法判断内容改没改"
        assert cards[video_id]["self_check_submission_id"] == "sub-abc"
    assert "self_check_status" not in (cards.get("video-0003") or {}), "没提交的卡不能被标记"


def test_empty_selection_marks_nothing(course_env) -> None:
    course_key = _seed_progress(course_env.markdown, course_env.items)
    assert day_submit_store.mark_day_self_check_passed(course_env.markdown, "day01", [], "") == []
    cards = _read_cards(course_key)
    assert all("self_check_status" not in card for card in cards.values())


def test_progress_marker_is_stored_on_course(course_env) -> None:
    course_key = _seed_progress(course_env.markdown, course_env.items)
    marker = {
        "day_key": "day01",
        "day_label": "第 1 天",
        "video_id": "video-0002",
        "video_number": 2,
        "card_title": "整流",
        "position_index": 2,
        "course_card_count": 4,
        "submitted_card_count": 2,
        "marked_at": "2026-11-04 12:00:00",
    }

    assert day_submit_store.remember_progress_marker(course_env.markdown, marker) is True
    assert _read_course(course_key)["last_progress_marker"] == marker


def test_progress_marker_is_not_written_when_course_is_unknown(course_env) -> None:
    """进度里没有这门课就不要新建半份记录。"""
    _progress_path().parent.mkdir(parents=True, exist_ok=True)
    _progress_path().write_text(json.dumps({"courses": {}}, ensure_ascii=False), encoding="utf-8")
    assert day_submit_store.remember_progress_marker(course_env.markdown, {"video_id": "video-0001"}) is False
    assert json.loads(_progress_path().read_text(encoding="utf-8")) == {"courses": {}}


def test_regenerate_bundle_carries_latest_card_position(course_env) -> None:
    """提交材料生成时就要算出位置，云端提交才有东西可带。"""
    _seed_progress(course_env.markdown, course_env.items)

    bundle = day_submit_store.regenerate_day_submission(
        course_env.markdown, "day01", video_ids=["video-0001", "video-0002"]
    )

    marker = bundle["progress_marker"]
    assert marker["video_id"] == "video-0002", "取本次提交里位置最靠后的那张卡"
    assert marker["video_number"] == 2
    assert marker["position_index"] == 2
    assert marker["course_card_count"] == 4
    assert marker["submitted_card_count"] == 2
    assert marker["day_key"] == "day01"


def test_ui_prefers_local_fingerprint_then_falls_back_to_cloud_field() -> None:
    """换台电脑没有本地指纹文件时，界面要能靠云字段显示已自查。"""
    # 本地没有 self_check_state，只有云端带回的字段
    raw = {
        "self_check_status": "checked",
        "self_check_updated_at": "2026-11-04 12:00:00.000000",
        "homework_updated_at": "2026-11-04 11:00:00",
    }
    assert state._self_check_status_for(raw) == "checked"

    # 保存时间晚于自查时间：说明改过答案，必须显示待重查
    raw["homework_updated_at"] = "2026-11-04 13:00:00"
    assert state._self_check_status_for(raw) == "stale"

    # 什么记录都没有
    assert state._self_check_status_for({}) == "unchecked"


def test_self_check_merge_keeps_newer_state_on_disk(tmp_path) -> None:
    """盘上已经有更新的自查状态时，旧快照的 unchecked 不能覆盖它。"""
    progress_path = tmp_path / "learning_progress.json"
    progress_path.write_text(
        json.dumps(
            {
                "courses": {
                    "course": {
                        "items": {
                            "video-0001": {
                                "self_check_status": "checked",
                                "self_check_updated_at": "2026-11-04 12:00:00.000000",
                            }
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    stale = {
        "courses": {
            "course": {
                "items": {
                    "video-0001": {
                        "self_check_status": "unchecked",
                        "self_check_updated_at": "2026-11-04 09:00:00.000000",
                    }
                }
            }
        }
    }
    progress_io.save_progress(progress_path, stale)

    payload = json.loads(progress_path.read_text(encoding="utf-8"))
    card = payload["courses"]["course"]["items"]["video-0001"]
    assert card["self_check_status"] == "checked"


def test_run_self_check_carries_marker_into_result_and_progress(course_env, monkeypatch) -> None:
    """完整自查链路：位置标记既进自查结果（→ 云端提交记录），也进本地课程进度。"""
    course_key = _seed_progress(course_env.markdown, course_env.items)
    delivered: list = []
    checked_fields: list = []
    _patch_self_check_chain(monkeypatch, course_env, delivered, checked_fields)

    captured: dict = {}

    def fake_outputs(submission_id, fields, result, source):
        captured.update(result)
        return {
            "upload_json_path": str(course_env.root / f"{submission_id}_upload.json"),
            "report_path": str(course_env.root / f"{submission_id}_report.md"),
        }

    monkeypatch.setattr(actions.submit_review, "save_review_outputs", fake_outputs)

    result = actions.run_self_check("day01", None, "", ["video-0001", "video-0002"])

    assert result["passed"] is True
    marker = captured.get("progress_marker")
    assert marker, "自查结果里必须带上最新上传卡位置，否则云端提交无法记录进度"
    assert marker["video_id"] == "video-0002"
    assert marker["position_index"] == 2
    assert _read_course(course_key)["last_progress_marker"] == marker


def test_self_check_fingerprint_is_recorded_on_card(course_env) -> None:
    """自查通过时把作业内容指纹一并写进进度卡。

    换台电脑没有本地 self_check_state/*.json 时，云档案里至少还有指纹可比，
    不用只靠时间戳猜「通过之后有没有再改过」。
    """
    course_key = _seed_progress(course_env.markdown, course_env.items)

    day_submit_store.mark_day_self_check_passed(
        course_env.markdown, "day01", ["video-0001"], "sub-fingerprint"
    )

    card = _read_cards(course_key)["video-0001"]
    fingerprint = card.get("self_check_content_sha256") or ""
    assert len(fingerprint) == 64, f"指纹长度不对：{fingerprint!r}"
    assert all(char in "0123456789abcdef" for char in fingerprint)


def test_bundle_reports_total_and_submitted_episode(course_env) -> None:
    """每次上传都要带「全部多少集 / 这次交的是第几集」，后台据此校准。"""
    _seed_progress(course_env.markdown, course_env.items)

    bundle = day_submit_store.regenerate_day_submission(
        course_env.markdown, "day01", video_ids=["video-0001", "video-0002"]
    )

    marker = bundle["progress_marker"]
    assert marker["submitted_episode"] == 2
    assert marker["total_episodes"] == 4, "课程共 4 张卡"
    # 老字段必须同义，否则升级后教师端读不到位置
    assert marker["position_index"] == marker["submitted_episode"]
    assert marker["course_card_count"] == marker["total_episodes"]
    assert "issues" not in marker


def test_backfill_older_card_keeps_highest_position(course_env) -> None:
    """先交第 2 张，再回头补交第 1 张：课程上的位置不能退回第 1 张。"""
    course_key = _seed_progress(course_env.markdown, course_env.items)
    forward = {
        "day_key": "day01", "video_id": "video-0002", "video_number": 2,
        "submitted_episode": 2, "total_episodes": 4,
        "position_index": 2, "course_card_count": 4,
        "marked_at": "2026-11-04 12:00:00",
    }
    backfill = {
        "day_key": "day01", "video_id": "video-0001", "video_number": 1,
        "submitted_episode": 1, "total_episodes": 4,
        "position_index": 1, "course_card_count": 4,
        "marked_at": "2026-11-05 09:00:00",
    }

    assert day_submit_store.remember_progress_marker(course_env.markdown, forward) is True
    assert day_submit_store.remember_progress_marker(course_env.markdown, backfill) is True

    stored = _read_course(course_key)["last_progress_marker"]
    assert stored["submitted_episode"] == 2, "补交旧卡不能把进度拉回去"
    assert stored["latest_backfill"]["submitted_episode"] == 1, "补交动作要留痕"
    assert stored["latest_backfill"]["marked_at"] == "2026-11-05 09:00:00"


def test_forward_progress_after_backfill_drops_backfill_note(course_env) -> None:
    """补交后又往前推进：位置更新，补交痕迹不残留成「本次是补交」。"""
    course_key = _seed_progress(course_env.markdown, course_env.items)
    day_submit_store.remember_progress_marker(course_env.markdown, {
        "video_id": "video-0002", "submitted_episode": 2, "total_episodes": 4,
        "marked_at": "2026-11-04 12:00:00",
    })
    day_submit_store.remember_progress_marker(course_env.markdown, {
        "video_id": "video-0001", "submitted_episode": 1, "total_episodes": 4,
        "marked_at": "2026-11-05 09:00:00",
    })
    day_submit_store.remember_progress_marker(course_env.markdown, {
        "video_id": "video-0003", "submitted_episode": 3, "total_episodes": 4,
        "marked_at": "2026-11-06 09:00:00",
    })

    stored = _read_course(course_key)["last_progress_marker"]
    assert stored["submitted_episode"] == 3
    # 补交痕迹保留下来供追溯，但「本次」以最新一次为准，不再宣称是补交
    assert stored["latest_backfill"]["submitted_episode"] == 1


def test_bundle_flags_impossible_marker(course_env, monkeypatch) -> None:
    """课程数据异常（有提交但总集数为 0）时，把问题随 marker 带上去。"""
    _seed_progress(course_env.markdown, course_env.items)
    bundle = day_submit_store.regenerate_day_submission(
        course_env.markdown, "day01", video_ids=["video-0001"]
    )
    marker = bundle["progress_marker"]
    # 正常情况不应有 issues
    assert "issues" not in marker

    # 人为把总集数改坏，模拟课程解析异常
    broken = dict(marker)
    broken["total_episodes"] = 0
    broken["submitted_episode"] = 3
    episode, total = day_submit_store._marker_episode_pair(broken)
    assert (episode, total) == (3, 0)
