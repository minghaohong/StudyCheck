# -*- coding: utf-8 -*-
"""真实前后端联动：学生端产出 → 真实 HTTP 上传 → 后端落库 → 教师端校准。

与其他测试的区别：这里跑的是**真实 receiver 进程**（临时数据库、随机端口），
学生端用**生产代码**构造上传 payload（``save_review_outputs``），中间走真实
HTTP 与真实鉴权，最后直接查后端数据库确认落库字段。

覆盖本轮新增的两条链路：

1. 每次上传都带「第几集 / 共几集」——后端要原样收下；
2. 逐卡答案与附件清单要能到后端，教师才能看到「答了什么」。
"""

from __future__ import annotations

import json
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from contextlib import closing
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

RECEIVER_DIR = Path(__file__).resolve().parents[2] / "02_后端" / "receiver"

from storage import report_store  # noqa: E402
from workflows import cloud_submit, submit_review  # noqa: E402

TOKEN = "live-test-token"
SCHOOL = "联动测试学校"
STUDENT = "联动测试学生"
ASSIGNMENT = "电路基础.md"


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _wait_healthy(port: int, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    last_error = ""
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as response:
                if response.status == 200:
                    return
        except Exception as exc:  # noqa: BLE001 - 启动期连接失败是正常的
            last_error = str(exc)
        time.sleep(0.15)
    raise AssertionError(f"后端未在 {timeout}s 内就绪：{last_error}")


@pytest.fixture()
def live_receiver(tmp_path):
    port = _free_port()
    database = tmp_path / "review_results.db"
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "host": "127.0.0.1",
        "port": port,
        "database_path": str(database),
        "api_token": TOKEN,
        "admin_token": TOKEN,
        "submission_files_dir": str(tmp_path / "submission_files"),
    }, ensure_ascii=False), encoding="utf-8")

    process = subprocess.Popen(
        [sys.executable, "receiver_server.py", "--config", str(config)],
        cwd=str(RECEIVER_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        _wait_healthy(port)
        yield {"port": port, "database": database, "base": f"http://127.0.0.1:{port}"}
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


def _student_result() -> dict:
    """模拟一次真实自查产出的结果（含位置标记与逐卡答案）。"""
    return {
        "passed": True,
        "status": "passed",
        "summary": "作业完成，答案覆盖要点。",
        "grade": "A",
        "score": 88,
        "max_score": 100,
        "issues": [],
        "suggestions": [],
        "learning_day_key": "day03",
        "learning_day_label": "第 3 天",
        "progress_marker": {
            "marker_version": 2,
            "day_key": "day03",
            "day_label": "第 3 天",
            "video_id": "video-0009",
            "video_number": 9,
            "card_title": "稳压电路",
            "submitted_episode": 9,
            "total_episodes": 121,
            "position_index": 9,
            "course_card_count": 121,
            "submitted_card_count": 1,
            "marked_at": "2026-11-04 12:00:00",
        },
        "answers": {
            "video-0009": {
                "video_number": 9,
                "title": "稳压电路",
                "answers": {"question_1": "稳压管把电压钳在 5V 左右"},
                "attachments": [{"field": "question_1", "name": "draft.png", "size": 1024}],
            }
        },
        "answer_window_evidence": [],
    }


def _build_payload(source: Path, submission_id: str, result: dict | None = None) -> dict:
    """用生产代码的上下文构造上传 payload，但把报告目录换到临时目录。

    不换的话 ``ensure_dirs`` 会在真实 user_data 下建目录，测试就污染学生数据了。
    """
    from dataclasses import replace

    from workflows import runtime_context

    temp_reports = source.parent / "reports"
    temp_reports.mkdir(parents=True, exist_ok=True)
    ctx = replace(
        runtime_context.report_context(),
        reports_dir=temp_reports,
        ensure_dirs=lambda: None,
    )
    payload = report_store.build_review_result_upload_payload(
        ctx,
        submission_id,
        {
            "student_name": STUDENT,
            "student_id": STUDENT,
            "school_name": SCHOOL,
            "assignment_name": ASSIGNMENT,
        },
        _student_result() if result is None else result,
        source,
    )
    return payload


def test_real_upload_carries_episode_and_answers(live_receiver, tmp_path):
    """真实 HTTP 上传：位置标记与答案都要落到后端数据库。"""
    source = tmp_path / "source"
    source.mkdir()
    (source / "task.md").write_text("# 稳压电路\n", encoding="utf-8")

    payload = _build_payload(source, "live-sub-001")
    response = cloud_submit.post_review_results_json(
        f"{live_receiver['base']}/api/review-results", payload, TOKEN
    )

    assert response.get("ok") is True, response
    assert response.get("accepted_count") == 1, response
    assert response.get("duplicate_count") == 0, response

    with closing(sqlite3.connect(live_receiver["database"])) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            "SELECT student_name, school_name, assignment_name, score, extra_json FROM review_results"
        ).fetchall()
    assert len(rows) == 1, f"应只有一条提交记录，实际 {len(rows)}"
    row = rows[0]
    assert row["student_name"] == STUDENT
    assert row["school_name"] == SCHOOL

    extra = json.loads(row["extra_json"] or "{}")
    marker = extra.get("progress_marker") or {}
    assert marker.get("submitted_episode") == 9, extra
    assert marker.get("total_episodes") == 121
    assert marker.get("video_id") == "video-0009"

    answers = extra.get("answers") or {}
    assert answers["video-0009"]["answers"]["question_1"] == "稳压管把电压钳在 5V 左右"
    assert answers["video-0009"]["attachments"][0]["name"] == "draft.png"


def test_student_self_assessment_reaches_backend(live_receiver, tmp_path):
    """学生自评要随真实 HTTP 上传落到 extra_json（2026-11-20）。

    学生在提交前写的一句话，是教师判断「学生自己怎么想」的唯一来源；
    这条链路断了，教师端就只能看到模型结论，看不出学生的自我判断。
    """
    source = tmp_path / "source_self"
    source.mkdir()
    (source / "task.md").write_text("# 稳压电路\n", encoding="utf-8")

    result = _student_result()
    result["student_self_assessment"] = "第二题的例子太笼统，下次先写结论再补证据。"
    payload = _build_payload(source, "live-sub-self-001", result=result)

    response = cloud_submit.post_review_results_json(
        f"{live_receiver['base']}/api/review-results", payload, TOKEN
    )
    assert response.get("ok") is True, response
    assert response.get("accepted_count") == 1, response

    with closing(sqlite3.connect(live_receiver["database"])) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT extra_json FROM review_results WHERE student_name = ?", (STUDENT,)
        ).fetchone()
    assert row is not None
    extra = json.loads(row["extra_json"] or "{}")
    assert extra.get("student_self_assessment") == result["student_self_assessment"], extra


def test_backend_rejects_bad_token(live_receiver, tmp_path):
    """错误 token 必须被拒绝，且不能留下半条记录。"""
    source = tmp_path / "source2"
    source.mkdir()
    payload = _build_payload(source, "live-sub-002")

    response = cloud_submit.post_review_results_json(
        f"{live_receiver['base']}/api/review-results", payload, "wrong-token"
    )

    assert response.get("ok") is False
    assert response.get("status_code") == 401, response
    with closing(sqlite3.connect(live_receiver["database"])) as connection:
        count = connection.execute("SELECT COUNT(*) FROM review_results").fetchone()[0]
    assert count == 0


def test_duplicate_submission_id_is_idempotent(live_receiver, tmp_path):
    """同一个 submission_id 重传同一内容：不能变成两条记录。"""
    source = tmp_path / "source3"
    source.mkdir()
    payload = _build_payload(source, "live-sub-003")

    first = cloud_submit.post_review_results_json(
        f"{live_receiver['base']}/api/review-results", payload, TOKEN
    )
    second = cloud_submit.post_review_results_json(
        f"{live_receiver['base']}/api/review-results", payload, TOKEN
    )

    assert first.get("ok") is True, first
    assert second.get("ok") is True, second
    with closing(sqlite3.connect(live_receiver["database"])) as connection:
        count = connection.execute("SELECT COUNT(*) FROM review_results").fetchone()[0]
    assert count == 1, "重复上传同一份提交不应产生第二条记录"
