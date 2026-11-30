"""R3 / T-C1C2C3 客户端 telemetry sink 回归测试（≥8 例）。"""
from __future__ import annotations

import importlib
import json
import sys
import tempfile
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture
def sink(monkeypatch):
    """每个用例独立 user_data，隔离落盘；默认开启遥测。"""
    tmp = Path(tempfile.mkdtemp(prefix="telemetry-sink-test-"))
    monkeypatch.setenv("STUDYCHECK_USER_DATA_DIR", str(tmp))
    monkeypatch.delenv("STUDYCHECK_TELEMETRY_ENABLED", raising=False)
    import storage.path_context as pc

    importlib.reload(pc)
    import services.telemetry_sink as ts

    importlib.reload(ts)
    ts.path_context = pc
    ts.set_enabled(True)
    yield ts
    try:
        ts.stop_periodic_flush()
    except Exception:
        pass
    ts.set_enabled(True)


def test_report_event_single(sink, monkeypatch):
    """单条：上报一条事件 → 顶层 correlation_id → 一次请求 → 清空队列。"""
    calls = []

    def fake(path, payload):
        calls.append((path, payload))
        return 200

    monkeypatch.setattr(sink, "_post", fake)
    event = sink.report_event("log", {"level": "ERROR", "message": "boom"}, student_id="s1")
    assert event["event_type"] == "log"
    assert event["correlation_id"] and event["dedup_key"]
    assert len(sink._load_pending()) == 1
    result = sink.flush()
    assert result == {"sent": 1, "left": 0, "batches": 1}
    assert len(calls) == 1
    assert calls[0][0] == "/api/telemetry/events/"
    assert calls[0][1]["events"][0]["correlation_id"] == event["correlation_id"]
    assert sink._load_pending() == []


def test_flush_batches_at_most_50(sink, monkeypatch):
    """批量：60 条拆成 50+10，单批不超过 50。"""
    sizes = []

    def fake(path, payload):
        sizes.append(len(payload["events"]))
        return 200

    monkeypatch.setattr(sink, "_post", fake)
    for index in range(60):
        sink.report_event("log", {"level": "INFO", "message": f"m{index}"}, dedup_key=f"k{index}")
    result = sink.flush()
    assert sizes == [50, 10]
    assert max(sizes) <= sink.BATCH_SIZE <= 50
    assert result == {"sent": 60, "left": 0, "batches": 2}


def test_dedup(sink, monkeypatch):
    """dedup：同一 dedup_key 重复上报只入队一条。"""
    monkeypatch.setattr(sink, "_post", lambda *a, **k: 200)
    first = sink.report_event("log", {"level": "INFO", "message": "a"}, dedup_key="same")
    second = sink.report_event("log", {"level": "INFO", "message": "b"}, dedup_key="same")
    assert first is not None and second is not None
    assert len(sink._load_pending()) == 1
    assert sink.flush()["sent"] == 1
    assert sink._load_pending() == []


def test_429_keeps_pending(sink, monkeypatch):
    """429 保留：限速返回后事件仍在队列，下次补传成功。"""
    states = [429, 200]

    def fake(*args, **kwargs):
        return states.pop(0) if states else 200

    monkeypatch.setattr(sink, "_post", fake)
    sink.report_event("log", {"level": "ERROR", "message": "boom"})
    assert sink.flush() == {"sent": 0, "left": 1, "batches": 1}
    assert len(sink._load_pending()) == 1
    assert sink.flush()["sent"] == 1
    assert sink._load_pending() == []


def test_offline_resend(sink, monkeypatch):
    """断网重发：首次网络异常保留，恢复后重发成功。"""
    calls = []

    def fake(*args, **kwargs):
        calls.append(1)
        return None if len(calls) == 1 else 200

    monkeypatch.setattr(sink, "_post", fake)
    sink.report_event("crash", {"traceback": "boom"})
    assert sink.flush() == {"sent": 0, "left": 1, "batches": 1}
    assert len(sink._load_pending()) == 1
    assert sink.flush()["sent"] == 1
    assert len(calls) == 2
    assert sink._load_pending() == []


def test_feedback_category_validation(sink):
    """反馈 category 校验：非法值拒绝，8 类封闭枚举全部可用。"""
    with pytest.raises(ValueError):
        sink.report_feedback(category="not_a_category", content="x")
    assert sink._load_pending() == []
    for category in sink.FEEDBACK_CATEGORIES:
        feedback = sink.report_feedback(category=category, content="x")
        assert feedback["category"] == category
        assert feedback["correlation_id"]
    assert len(sink.FEEDBACK_CATEGORIES) == 8
    assert len(sink._load_pending()) == 8


def test_disabled_zero_requests(sink, monkeypatch):
    """开关关闭：零采集、零落盘、flush 零请求；重新打开恢复。"""
    monkeypatch.setenv("STUDYCHECK_TELEMETRY_ENABLED", "0")
    calls = []

    def fake(*args, **kwargs):
        calls.append(1)
        return 200

    monkeypatch.setattr(sink, "_post", fake)
    assert sink.report_event("log", {"level": "INFO", "message": "x"}) is None
    assert sink.report_feedback(category="other", content="x") is None
    assert sink._load_pending() == []
    assert sink.flush() == {"sent": 0, "left": 0, "batches": 0}
    assert calls == []

    monkeypatch.setenv("STUDYCHECK_TELEMETRY_ENABLED", "1")
    assert sink.report_event("log", {"level": "INFO", "message": "x"}) is not None
    assert sink.flush()["sent"] == 1
    assert len(calls) == 1


def test_feedback_package_is_desensitized(sink, monkeypatch):
    """反馈包脱敏：不含访问凭据、作答正文、隐藏评分块。"""
    captured = {}

    def fake(path, payload):
        captured["path"] = path
        captured["payload"] = payload
        return 201

    monkeypatch.setattr(sink, "_post", fake)
    feedback = sink.report_feedback(
        category="video_playback",
        content="提交失败 token=abcdef123456，参考答案：Q1=XYZ",
        context={
            "app_version": "0.13.0",
            "current_page": "home",
            "correlation_id": "corr-1",
            "token": "secret-should-not-leak",
            "api_key": "secret-key-should-not-leak",
            "reference_answer": "答案正文不应该出现",
            "answer_body": "作答正文不应该出现",
            "hidden_eval_block": "STUDYCHECK_EVAL_V1 hidden block",
            "recent_logs": ["Authorization: Bearer abcdef123456 调接口"],
        },
        student_id="s1",
    )
    raw = json.dumps(feedback, ensure_ascii=False)
    secrets = (
        "secret-should-not-leak",
        "secret-key-should-not-leak",
        "答案正文不应该出现",
        "作答正文不应该出现",
        "abcdef123456",
        "STUDYCHECK_EVAL_V1",
    )
    for needle in secrets:
        assert needle not in raw, needle
    assert set(feedback["context"]).issubset(set(sink._CONTEXT_WHITELIST))

    sink.flush()
    assert captured["path"] == "/api/feedback/"
    raw_payload = json.dumps(captured["payload"], ensure_ascii=False)
    for needle in secrets:
        assert needle not in raw_payload, needle
    assert "dedup_key" not in captured["payload"]
    assert captured["payload"]["correlation_id"] == "corr-1"


def test_crash_and_video_error_helpers(sink):
    """兼容入口：崩溃包与视频错误仍走事件同一路径，集号键为 p。"""
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        exc = sys.exc_info()
    event = sink.write_crash_report(*exc, recent_actions=["打开首页"])
    assert event["event_type"] == "crash"
    assert "boom" in event["payload"]["traceback"]
    video = sink.report_video_error(
        course="模电", bvid="BV1xxxxxxxxxx", p=5, failure_reason="video_unavailable"
    )
    assert video["payload"]["p"] == 5
    assert "episode" not in video["payload"]
    assert len(sink._load_pending()) == 2


def test_periodic_flush_starts_runs_once_and_stops(sink, monkeypatch):
    """定时 flush：启动→周期跑→重复启动只留一个线程→停止后不再跑。"""
    calls = []

    def fake_flush():
        calls.append(1)
        return {"sent": 0, "left": 0, "batches": 0}

    monkeypatch.setattr(sink, "flush", fake_flush)
    status = sink.start_periodic_flush(interval_seconds=0.1)
    assert status["running"] is True
    assert status["interval_seconds"] == 0.1
    assert status["started_at"] is not None
    first_thread = sink._FLUSH_THREAD
    assert first_thread is not None and first_thread.daemon is True

    again = sink.start_periodic_flush(interval_seconds=0.1)
    assert again["running"] is True
    assert sink._FLUSH_THREAD is first_thread  # 只启动一次，不另起线程

    time.sleep(0.35)
    assert len(calls) >= 2

    stopped = sink.stop_periodic_flush()
    assert stopped["running"] is False
    assert stopped["last_flush_at"] is not None
    assert stopped["last_flush_result"] == {"sent": 0, "left": 0, "batches": 0}
    count = len(calls)
    time.sleep(0.25)
    assert len(calls) == count  # 停了就不再跑


def test_periodic_flush_invalid_interval(sink):
    """定时 flush：非法间隔直接拒绝，不起线程。"""
    with pytest.raises(ValueError):
        sink.start_periodic_flush(interval_seconds=0)
    with pytest.raises(ValueError):
        sink.start_periodic_flush(interval_seconds=-5)
    assert sink.periodic_flush_status()["running"] is False


def test_periodic_flush_failure_is_silent(sink, monkeypatch):
    """定时 flush：flush 抛错也静默，线程不死、失败计数可见、可审计。"""
    monkeypatch.setattr(sink, "flush", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    sink.start_periodic_flush(interval_seconds=0.05)
    time.sleep(0.3)
    status = sink.stop_periodic_flush()
    assert status["running"] is False
    assert status["failures"] >= 1


def test_persisted_switch(sink, monkeypatch):
    """持久化开关：未设置返回 None；关→零采集零落盘；开→恢复。"""
    assert sink.is_enabled_persisted() is None
    assert sink.set_enabled_persisted(False) is True
    assert sink.is_enabled_persisted() is False
    assert sink.is_enabled() is False
    assert sink.report_event("log", {"level": "INFO", "message": "x"}) is None
    assert sink.report_feedback(category="other", content="x") is None
    assert sink._load_pending() == []

    assert sink.set_enabled_persisted(True) is True
    assert sink.is_enabled_persisted() is True
    assert sink.is_enabled() is True
    assert sink.report_event("log", {"level": "INFO", "message": "x"}) is not None


def test_env_overrides_persisted_switch(sink, monkeypatch):
    """优先级：环境变量高于持久化开关，两边各压一次。"""
    sink.set_enabled_persisted(False)
    monkeypatch.setenv("STUDYCHECK_TELEMETRY_ENABLED", "1")
    assert sink.is_enabled() is True

    sink.set_enabled_persisted(True)
    monkeypatch.setenv("STUDYCHECK_TELEMETRY_ENABLED", "0")
    assert sink.is_enabled() is False
