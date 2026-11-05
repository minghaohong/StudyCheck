"""云端模型（爱马仕/OpenAI 兼容）排期建议：接入、校验、失败回退。

这里不连真模型：用假 HTTP 层喂各种输出，验证「模型说什么都不会被直接信任」。
"""

from __future__ import annotations

import json
import sys
import urllib.error
from pathlib import Path

import pytest

from tests._layout import client_root


CLIENT_ROOT = client_root()
WORK_ROOT = CLIENT_ROOT.parent
for root in (CLIENT_ROOT, WORK_ROOT / "02_后端" / "homework_web"):
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

from dashboard import schedule_ai  # noqa: E402


SCHEDULE = {
    "schema_version": "1.0",
    "semester": {"name": "2026 秋", "start_date": "2026-11-02", "weeks": 18},
    "entries": [{"course": "高等数学", "weekday": 1, "start": "08:00", "end": "09:40",
                 "weeks": {"from": 1, "to": 16, "parity": "all"}}],
    "unavailable": [],
}

STUDENTS = [{"school_name": "示例学校", "student_name": "张三", "revision": 1, "schedule": SCHEDULE}]
TASKS = [{"task_id": "t1", "title": "视频一", "minutes": 60, "deadline": "", "priority": 50}]
WINDOW = {"start_date": "2026-11-02", "days": 3, "week": 1,
          "daily_max_minutes": 90, "max_chunk": 60}


class FakeResponse:
    def __init__(self, body: bytes):
        self._body = body

    def read(self, *_args):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def fake_model(monkeypatch, content: str | dict, *, status: int = 200):
    payload = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
    body = json.dumps({"choices": [{"message": {"content": payload}}]}, ensure_ascii=False).encode()

    def _urlopen(request, timeout=0):
        if status != 200:
            raise urllib.error.HTTPError(request.full_url, status, "boom", {}, None)
        return FakeResponse(body)

    monkeypatch.setattr(schedule_ai.urllib.request, "urlopen", _urlopen)


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setenv(schedule_ai.ENV_BASE_URL, "http://model.local/v1")
    monkeypatch.setenv(schedule_ai.ENV_API_KEY, "test-key")
    monkeypatch.setenv(schedule_ai.ENV_MODEL, "hermes-test")


def valid_proposal() -> dict:
    return {"students": [{
        "student_name": "张三", "school_name": "示例学校",
        "days": [{"date": "2026-11-02", "tasks": [{"task_id": "t1", "minutes": 60}]}],
        "unscheduled": [],
    }]}


def test_request_includes_token_budget(monkeypatch) -> None:
    """推理模型会先思考，必须显式给足 max_tokens，否则正文可能为空。"""
    captured: dict = {}

    def _urlopen(request, timeout=0):
        captured["body"] = json.loads(request.data.decode("utf-8"))
        payload = json.dumps({"choices": [{"message": {"content": json.dumps(valid_proposal(), ensure_ascii=False)}}]})
        return FakeResponse(payload.encode())

    monkeypatch.setattr(schedule_ai.urllib.request, "urlopen", _urlopen)
    schedule_ai.propose(students=STUDENTS, tasks=TASKS, window=WINDOW)
    assert captured["body"]["max_tokens"] >= 1000
    assert captured["body"]["response_format"]["type"] == "json_object"


def test_config_requires_url_and_key(monkeypatch) -> None:
    monkeypatch.delenv(schedule_ai.ENV_API_KEY, raising=False)
    assert schedule_ai.is_configured() is False
    with pytest.raises(schedule_ai.AiUnavailable) as excinfo:
        schedule_ai.propose(students=STUDENTS, tasks=TASKS, window=WINDOW)
    assert excinfo.value.code == "AI_NOT_CONFIGURED"


def test_valid_proposal_becomes_real_slots(monkeypatch) -> None:
    fake_model(monkeypatch, json.dumps(valid_proposal(), ensure_ascii=False))
    result = schedule_ai.propose(students=STUDENTS, tasks=TASKS, window=WINDOW)
    assert result["engine"] == "ai"
    plan = result["plans"][0]["plan"]
    assert plan["items"], "模型给了可行分配，却排不出时段"
    item = plan["items"][0]
    assert item["date"] == "2026-11-02"
    assert item["minutes"] == 60
    # 周一早上有课，不能排到 08:00-09:40
    assert item["start"] >= "09:40"


@pytest.mark.parametrize("mutate,code", [
    (lambda p: p["students"][0]["days"][0]["tasks"][0].update(task_id="ghost"), "AI_UNKNOWN_TASK"),
    (lambda p: p["students"][0].update(student_name="李四"), "AI_UNKNOWN_STUDENT"),
    (lambda p: p["students"][0]["days"][0]["tasks"][0].update(minutes=30), "AI_MINUTES_MISMATCH"),
    (lambda p: p["students"][0]["days"][0].update(date="2026-12-01"), "AI_DATE_OUT_OF_WINDOW"),
    (lambda p: p["students"][0]["days"][0].update(tasks=[{"task_id": "t1", "minutes": 300}]), "AI_OVER_DAILY_CAP"),
    (lambda p: p.update(students=[]), "AI_MISSING_STUDENT"),
])
def test_bad_proposals_are_refused(monkeypatch, mutate, code: str) -> None:
    proposal = valid_proposal()
    mutate(proposal)
    fake_model(monkeypatch, json.dumps(proposal, ensure_ascii=False))
    with pytest.raises(schedule_ai.AiUnavailable) as excinfo:
        schedule_ai.propose(students=STUDENTS, tasks=TASKS, window=WINDOW)
    assert excinfo.value.code == code


def test_http_error_and_garbage_are_refused(monkeypatch) -> None:
    fake_model(monkeypatch, "", status=502)
    with pytest.raises(schedule_ai.AiUnavailable) as excinfo:
        schedule_ai.propose(students=STUDENTS, tasks=TASKS, window=WINDOW)
    assert excinfo.value.code == "AI_HTTP_ERROR"

    fake_model(monkeypatch, "今天天气不错")
    with pytest.raises(schedule_ai.AiUnavailable) as excinfo:
        schedule_ai.propose(students=STUDENTS, tasks=TASKS, window=WINDOW)
    assert excinfo.value.code == "AI_BAD_JSON"


def test_fenced_json_is_accepted(monkeypatch) -> None:
    fenced = "```json\n" + json.dumps(valid_proposal(), ensure_ascii=False) + "\n```"
    fake_model(monkeypatch, fenced)
    result = schedule_ai.propose(students=STUDENTS, tasks=TASKS, window=WINDOW)
    assert result["plans"][0]["plan"]["items"]


def test_missing_task_becomes_unscheduled_not_lost(monkeypatch) -> None:
    proposal = valid_proposal()
    proposal["students"][0]["days"] = []
    fake_model(monkeypatch, json.dumps(proposal, ensure_ascii=False))
    result = schedule_ai.propose(students=STUDENTS, tasks=TASKS, window=WINDOW)
    plan = result["plans"][0]["plan"]
    assert plan["items"] == []
    assert [item["task_id"] for item in plan["unscheduled"]] == ["t1"]


def test_day_without_capacity_does_not_slip_to_another_day(monkeypatch) -> None:
    busy = json.loads(json.dumps(SCHEDULE))
    busy["entries"] = [{"course": "占满", "weekday": 1, "start": "00:00", "end": "23:59",
                        "weeks": {"from": 1, "to": 18, "parity": "all"}}]
    students = [{**STUDENTS[0], "schedule": busy}]
    fake_model(monkeypatch, json.dumps(valid_proposal(), ensure_ascii=False))
    result = schedule_ai.propose(students=students, tasks=TASKS, window=WINDOW)
    plan = result["plans"][0]["plan"]
    assert plan["items"] == [], "当天没空却把任务挪到别的日子了"
    assert plan["unscheduled"]


# --------------------------------------------------------------------------- #
# 学生偏好进入提示词
# --------------------------------------------------------------------------- #

def _prompt_text(students: list[dict]) -> str:
    messages = schedule_ai.build_prompt(students=students, tasks=TASKS, window=WINDOW)
    return "\n".join(item["content"] for item in messages)


def test_preference_weights_are_translated_to_words() -> None:
    """0–5 的数字丢给模型没有量纲，必须翻成「晚上优先」这类可执行的话。"""
    schedule = dict(SCHEDULE)
    schedule["preferences"] = {
        "weights": {"morning": 1, "afternoon": 3, "evening": 5, "weekend": 0, "spread": 5},
    }
    text = _prompt_text([{**STUDENTS[0], "schedule": schedule}])
    assert "晚上优先" in text
    assert "尽量不排上午" in text
    assert "尽量不占周末" in text
    assert "铺开" in text


def test_student_note_is_passed_verbatim() -> None:
    """「周三下午有社团」这种约束只在自由文本里，模型必须看得到。"""
    schedule = dict(SCHEDULE)
    schedule["preferences"] = {"notes": "周三下午有社团，尽量别排", "weights": {}}
    text = _prompt_text([{**STUDENTS[0], "schedule": schedule}])
    assert "周三下午有社团" in text


def test_neutral_preferences_do_not_add_noise() -> None:
    """全中立时不要在提示词里堆「无偏好」占位，免得模型误以为有约束。"""
    schedule = dict(SCHEDULE)
    schedule["preferences"] = {"weights": {"morning": 3, "afternoon": 3, "evening": 3,
                                           "weekend": 3, "spread": 3}, "notes": ""}
    text = _prompt_text([{**STUDENTS[0], "schedule": schedule}])
    assert "｜偏好：" not in text, "中立偏好不该占提示词"


def test_prompt_tells_model_preferences_are_soft() -> None:
    """必须明确「偏好不能破规则」，否则模型可能为照顾偏好把任务排进课里。"""
    text = _prompt_text(STUDENTS)
    assert "倾向" in text and "不能" in text.replace("绝不要", "不能")


def test_preference_hint_handles_garbage() -> None:
    assert schedule_ai.preference_hint(None) == ""
    assert schedule_ai.preference_hint({}) == ""
    assert schedule_ai.preference_hint({"weights": "bad", "notes": "  "}) == ""
    assert "晚上优先" in schedule_ai.preference_hint({"weights": {"evening": 9}})
