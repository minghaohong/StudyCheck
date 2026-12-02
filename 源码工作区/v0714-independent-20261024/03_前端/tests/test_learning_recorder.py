# -*- coding: utf-8 -*-
"""SC-14 学习记录器前端测试。

覆盖 SC-14-1（改任意一行报对应行号）、SC-14-4（5 秒合并 + 单日 2MB 封顶）、
SC-14-5（隐私字段过滤、paste 只记发生）。
"""
from __future__ import annotations

import importlib
import json
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services import learning_recorder as lr  # noqa: E402
from services.learning_recorder_verify import verify_file  # noqa: E402

T0 = datetime(2026, 11, 30, 9, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def recorder(tmp_path):
    return lr.LearningRecorder("stu-001", base_dir=tmp_path / "records", machine_id="M-1")


def _fixed_chain(recorder, n=10):
    for i in range(n):
        recorder.write(
            "page_stay",
            {"page": "home", "stay_seconds": 5},
            at=T0 + timedelta(seconds=i * 60),
        )
    return recorder.file_path("2026-11-30")


def test_chain_intact_verifies_ok(recorder):
    path = _fixed_chain(recorder)
    result = verify_file(path)
    assert result.ok is True
    assert result.total == 10
    assert "链完整" in result.message


@pytest.mark.parametrize("line_no", [3, 7, 10])
def test_tamper_any_line_reports_that_line(recorder, line_no):
    path = _fixed_chain(recorder)
    lines = path.read_text(encoding="utf-8").splitlines()
    record = json.loads(lines[line_no - 1])
    record["payload"]["stay_seconds"] = 999
    lines[line_no - 1] = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    result = verify_file(path)
    assert result.ok is False
    assert result.broken_line == line_no
    assert result.message == f"第 {line_no} 行链断裂"


def test_verify_cli_reports_broken_line(recorder, tmp_path):
    path = _fixed_chain(recorder)
    lines = path.read_text(encoding="utf-8").splitlines()
    record = json.loads(lines[2])
    record["payload"]["stay_seconds"] = 999
    lines[2] = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(ROOT / "services" / "learning_recorder_verify.py"), str(path)],
        capture_output=True, text=True, cwd=str(ROOT),
    )
    assert proc.returncode == 1
    assert "第 3 行链断裂" in proc.stdout
    proc_ok = subprocess.run(
        [sys.executable, str(ROOT / "services" / "learning_recorder_verify.py"), str(tmp_path / "nope.jsonl")],
        capture_output=True, text=True, cwd=str(ROOT),
    )
    assert proc_ok.returncode == 2


def test_verify_empty_and_single_line(recorder, tmp_path):
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    assert verify_file(empty).ok is True
    assert verify_file(empty).total == 0
    recorder.write("video_start", {"video_key": "v1"}, at=T0)
    result = verify_file(recorder.file_path("2026-11-30"))
    assert result.ok is True and result.total == 1


def test_high_frequency_merge_within_5s(recorder):
    first = recorder.write(
        "learning_heartbeat", {"video_key": "v1", "interval_seconds": 10}, at=T0
    )
    assert first["status"] == "written"
    merged = recorder.write(
        "learning_heartbeat", {"video_key": "v1", "interval_seconds": 10},
        at=T0 + timedelta(seconds=4),
    )
    assert merged["status"] == "merged"
    assert merged["payload"]["merged_count"] == 2
    assert merged["payload"]["interval_seconds"] == 20
    third = recorder.write(
        "learning_heartbeat", {"video_key": "v1", "interval_seconds": 10},
        at=T0 + timedelta(seconds=12),
    )
    assert third["status"] == "written"
    rows = recorder._read_lines(recorder.file_path("2026-11-30"))
    assert len(rows) == 2  # 3 次心跳合并成 2 行
    assert verify_file(recorder.file_path("2026-11-30")).ok is True


def test_merge_does_not_cross_videos(recorder):
    recorder.write("learning_heartbeat", {"video_key": "v1", "interval_seconds": 10}, at=T0)
    other = recorder.write(
        "learning_heartbeat", {"video_key": "v2", "interval_seconds": 10},
        at=T0 + timedelta(seconds=2),
    )
    assert other["status"] == "written"
    assert len(recorder._read_lines(recorder.file_path("2026-11-30"))) == 2


def test_daily_file_size_cap(recorder, monkeypatch):
    monkeypatch.setattr(lr, "DAILY_MAX_BYTES", 800)
    big = "x" * 120
    first = recorder.write("page_stay", {"page": big}, at=T0)
    assert first["status"] == "written"
    capped = recorder.write("page_stay", {"page": big}, at=T0 + timedelta(seconds=60))
    assert capped["status"] == "capped"
    path = recorder.file_path("2026-11-30")
    assert path.stat().st_size <= 800
    assert recorder.capped_marker_path("2026-11-30").exists()
    again = recorder.write("page_stay", {"page": "home"}, at=T0 + timedelta(seconds=120))
    assert again["status"] == "capped"
    assert verify_file(path).ok is True


def test_privacy_fields_stripped(recorder):
    record = recorder.write(
        "submit",
        {
            "assignment_id": "a1",
            "answer_body": "作答正文绝不能落盘",
            "screenshot_base64": "iVBORw0KGgoAAAANSUhEUg==",
            "keystrokes": "qwerty",
            "token": "secret-token-123",
        },
        at=T0,
    )
    assert record["status"] == "written"
    raw = recorder.file_path("2026-11-30").read_text(encoding="utf-8")
    for needle in ("作答正文绝不能落盘", "iVBORw0KGgo", "qwerty", "secret-token-123"):
        assert needle not in raw
    assert record["payload"]["assignment_id"] == "a1"


def test_paste_records_occurrence_only(recorder):
    record = recorder.write(
        "paste", {"text": "粘贴的答案内容", "answer_body": "xxx"}, at=T0
    )
    assert record["payload"] == {"occurred": True}
    raw = recorder.file_path("2026-11-30").read_text(encoding="utf-8")
    assert "粘贴的答案内容" not in raw


def test_invalid_event_type_rejected(recorder):
    with pytest.raises(ValueError):
        recorder.write("log", {"message": "x"}, at=T0)


def test_next_day_chain_restarts(recorder):
    recorder.write("page_stay", {"page": "home"}, at=T0)
    recorder.write("page_stay", {"page": "home"}, at=T0 + timedelta(days=1))
    day2 = recorder.file_path("2026-12-01")
    rows = recorder._read_lines(day2)
    assert rows[0]["prev_hash"] == lr.GENESIS_PREV_HASH
    assert rows[0]["seq"] == 1
    assert verify_file(day2).ok is True


def test_report_learning_event_writes_jsonl_and_enqueues(monkeypatch, tmp_path):
    """sink 联动：report_learning_event 写 jsonl（脱敏）+ 进 pending 待补传。"""
    monkeypatch.setenv("STUDYCHECK_USER_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("STUDYCHECK_TELEMETRY_ENABLED", raising=False)
    import storage.path_context as pc

    importlib.reload(pc)
    import services.telemetry_sink as ts

    importlib.reload(ts)
    ts.path_context = pc
    import services.learning_recorder as lr2

    importlib.reload(lr2)
    lr2.path_context = pc
    lr2._DEFAULT_RECORDERS.clear()
    ts.set_enabled(True)
    try:
        event = ts.report_learning_event("paste", {"text": "秘密内容"}, student_id="stu-001")
        assert event is not None
        assert event["event_type"] == "paste"
        assert event["payload"] == {"occurred": True}
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        jsonl = tmp_path / "data" / "records" / "stu-001" / f"{day}.jsonl"
        assert jsonl.exists()
        assert "秘密内容" not in jsonl.read_text(encoding="utf-8")
        assert verify_file(jsonl).ok is True
        assert len(ts._load_pending()) == 1
    finally:
        try:
            ts.stop_periodic_flush()
        except Exception:
            pass
        ts.set_enabled(True)
