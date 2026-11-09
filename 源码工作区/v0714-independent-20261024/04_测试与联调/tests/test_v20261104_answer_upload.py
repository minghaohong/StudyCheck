"""作业答案随提交上云（2026-11-04）。

教师端后台要能回答「这个学生这张卡答了什么、得了几分」。评分本来就在提交结果顶层
（score / status / grade），答案正文与附件清单需要额外带上去，否则后台只能看到
「已填写」，无法判断质量、也没法在批改前掌握进度。

这里验证三段：
1. 生成提交材料时抽出逐卡答案（只含本次选中的卡）；
2. 上传前做白名单 + 截断 + 总量限制（不把整本笔记塞进去）；
3. 超长答案被截断而不是被整条丢掉。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from tests._layout import client_root
from tests.test_v20261104_multi_card_self_check import V1_ANSWER, V2_ANSWER, course_env  # noqa: F401

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from learning import day_submit_store, progress_io, progress_store  # noqa: E402
from storage import report_store  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_progress(tmp_path, monkeypatch):
    monkeypatch.setattr(day_submit_store.path_context, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(progress_store, "LEARNING_PROGRESS_PATH", tmp_path / "data" / "learning_progress.json")


def _seed(course_env) -> None:
    path = progress_store.LEARNING_PROGRESS_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    from storage import runtime_utils

    key = runtime_utils.learning_course_key(Path(course_env.markdown).resolve())
    path.write_text(json.dumps({
        "courses": {key: {"markdown_path": str(course_env.markdown), "items": course_env.items}}
    }, ensure_ascii=False), encoding="utf-8")


def test_bundle_carries_answers_for_selected_cards_only(course_env) -> None:
    _seed(course_env)

    bundle = day_submit_store.regenerate_day_submission(
        course_env.markdown, "day01", video_ids=["video-0001"]
    )

    answers = bundle["submitted_answers"]
    assert set(answers) == {"video-0001"}, "未选中的卡不能出现在提交答案里"
    assert answers["video-0001"]["answers"]["question_1"] == V1_ANSWER
    assert answers["video-0001"]["video_number"] == 1


def test_bundle_keeps_both_cards_when_both_selected(course_env) -> None:
    _seed(course_env)

    bundle = day_submit_store.regenerate_day_submission(
        course_env.markdown, "day01", video_ids=["video-0001", "video-0002"]
    )

    answers = bundle["submitted_answers"]
    assert answers["video-0001"]["answers"]["question_1"] == V1_ANSWER
    assert answers["video-0002"]["answers"]["question_1"] == V2_ANSWER


def test_payload_whitelists_and_truncates(course_env) -> None:
    raw = {
        "video-0001": {
            "video_number": 1,
            "title": "电阻",
            "answers": {"question_1": "x" * 5000, "internal": "不该出现", "empty": "  "},
            "attachments": [{"field": "question_1", "name": "a.png", "size": 12, "path": "C:/secret"}],
            "debug": "不该出现",
        }
    }

    payload = report_store._answers_payload(raw)

    entry = payload["video-0001"]
    assert len(entry["answers"]["question_1"]) == report_store.MAX_ANSWER_FIELD_CHARS
    assert set(entry["answers"]) == {"question_1", "internal"}, "空答案要被过滤掉（未知字段由上游字段表过滤）"
    assert entry["attachments"] == [{"field": "question_1", "name": "a.png", "size": 12}]
    assert "debug" not in entry
    assert "path" not in entry["attachments"][0], "附件只带文件名与大小，不带本机路径"


def test_payload_stops_at_total_size_limit() -> None:
    raw = {}
    for index in range(400):
        raw[f"video-{index:04d}"] = {
            "video_number": index,
            "title": "卡",
            "answers": {"q1": "y" * report_store.MAX_ANSWER_FIELD_CHARS},
            "attachments": [],
        }

    payload = report_store._answers_payload(raw)

    total = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    assert total <= report_store.MAX_ANSWERS_TOTAL_BYTES + 4096
    assert 0 < len(payload) < 400, "超限时要截断，而不是原样传上去"


def test_payload_ignores_garbage() -> None:
    assert report_store._answers_payload(None) == {}
    assert report_store._answers_payload("text") == {}
    assert report_store._answers_payload({"v1": "not-a-dict"}) == {}
    assert report_store._answers_payload({"v1": {"answers": {}, "attachments": []}}) == {}
