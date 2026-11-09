"""v0.8.7 验收：20 分钟只限「作答保存」，不限「提交」，前后端口径一致。

真实场景（本次要钉住的就是它）：
    学生按顺序看 25 个视频，看完第 1 个时它的 20 分钟作答窗口就开始倒计时；
    等他把后面的视频都学完、写完答案再统一提交，第 1 个视频的窗口早就过期了。
    旧口径下这个视频既不能再改、也被挡在提交门外，整份作业交不上去。

新口径：
    - 保存 / 传附件：窗口过期仍然拒绝（冻结，防作弊语义不变）
    - 自查与提交  ：窗口过期**放行**（已保存的内容照常提交）
    - 没通过观看核验（窗口从未开启）：提交仍然拒绝（防止不看视频就交）
"""
from __future__ import annotations

import sys
import time
from datetime import datetime, timezone

import pytest

from tests._layout import backend_root, client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from tests.test_v079_learning_flow import _controller, _get, _open, isolated, local_server  # noqa: E402,F401
from tests.test_v060_student_flow import (  # noqa: E402,F401
    ASSIGNMENT_KEY,
    SCHOOL,
    SID,
    STUDENT,
    _insert_review,
    dbs,
)
from web_desktop import actions  # noqa: E402
from learning import progress_store  # noqa: E402
from services import resubmit_gate  # noqa: E402
from workflows import submit_review  # noqa: E402

RECEIVER_DIR = backend_root() / "receiver"
if str(RECEIVER_DIR) not in sys.path:
    sys.path.insert(0, str(RECEIVER_DIR))

import student_flow  # noqa: E402


def _expire(controller, record) -> None:
    record["learning_session_expires_at"] = time.time() - 60
    record["learning_session_duration_seconds"] = 1200
    controller.sessions.write_sessions()


def test_save_allowed_then_frozen_but_still_submittable(isolated: dict) -> None:
    """同一个视频：窗口内能保存 → 超时后不能保存 → 但提交不再被拦。"""
    controller = _controller(isolated)
    _token, record = _open(controller, isolated)
    controller.complete_video(
        record,
        {"event": "complete", "duration_seconds": 100.0, "watched_seconds": 100.0, "position_seconds": 100.0},
    )

    # 1) 窗口内保存成功，并且拿得到倒计时
    first = controller.save_homework(record, {"question_1": "窗口内第一次作答"})
    assert first["answer_window"]["enabled"] is True
    assert first["answer_window"]["pending"] is False

    # 2) 推到过期：保存必须仍然被拒（这是要保留的限制）
    _expire(controller, record)
    with pytest.raises(ValueError) as excinfo:
        controller.save_homework(record, {"question_1": "超时后想再改"})
    assert "冻结" in str(excinfo.value)
    with pytest.raises(ValueError):
        controller.upload_attachment(
            record,
            {"field_key": "question_1", "file_name": "a.txt", "content": b"x", "content_type": "text/plain"},
        )

    # 3) 提交入口：同一个过期视频必须放行（v0.8.7 的核心改动）
    submit_review.ensure_learning_window_open(
        {
            "learning_md_path": str(isolated["markdown_path"]),
            "learning_day_key": "day01",
            "learning_video_id": isolated["video_id"],
        }
    )

    # 4) 主界面「还差什么才能提交」里，窗口项不阻塞
    readiness = actions.submit_readiness("day01")
    window_checks = [c for c in readiness["checks"] if str(c.get("code") or "").startswith("answer_window")]
    assert window_checks, "应能看到该视频的窗口状态"
    assert all(check["passed"] is True for check in window_checks)


def test_unverified_video_still_cannot_submit(isolated: dict) -> None:
    """底线不能丢：没看过（窗口从未开启）的视频不允许提交。"""
    with pytest.raises(ValueError) as excinfo:
        submit_review.ensure_learning_window_open(
            {
                "learning_md_path": str(isolated["markdown_path"]),
                "learning_day_key": "day01",
                "learning_video_id": "never-watched-video",
            }
        )
    assert "观看核验" in str(excinfo.value)


def test_submission_evidence_marks_late_and_compares_application_snapshot(tmp_path, monkeypatch) -> None:
    md = tmp_path / "task.md"
    md.write_text("# 作业", encoding="utf-8")
    monkeypatch.setattr(actions, "answer_window_status", lambda *_: {"frozen": True, "granted": False, "expires_at": 1234})
    monkeypatch.setattr(resubmit_gate, "current_context", lambda: {})
    monkeypatch.setattr(resubmit_gate, "latest_request", lambda *_: {
        "request_id": "rq-test", "answer_snapshot": {"answers": {"q1": "原答案", "q2": ""}},
    })
    monkeypatch.setattr(progress_store, "load_video_homework", lambda *_: {"q1": "修改后", "q2": "新增", "attachments": {}})
    evidence = actions.answer_window_evidence(md, "day01", ["v1"])
    assert evidence[0]["timing_status"] == "expired"
    assert evidence[0]["changed_fields"] == ["q1", "q2"]
    assert evidence[0]["before_field_count"] == 1
    assert evidence[0]["after_field_count"] == 2


def test_backend_diagnose_window_expired_is_warn_only(dbs) -> None:
    """服务端 diagnose：窗口过期只给 warn，can_submit 不受影响（前后端对齐）。"""
    _insert_review(dbs["review"], score=85)
    student_flow.open_answer_window(
        dbs["review"],
        student_id=SID,
        assignment_key=ASSIGNMENT_KEY,
        learning_day_key="day-1",
        limit_minutes=5,
        now=datetime(2026, 10, 21, 1, 0, tzinfo=timezone.utc),
    )
    result = student_flow.diagnose(
        review_db=dbs["review"],
        django_db=dbs["django"],
        learning_db=dbs["learning"],
        student_id=SID,
        school_name=SCHOOL,
        student_name=STUDENT,
        assignment_key=ASSIGNMENT_KEY,
        learning_day_key="day-1",
        now=datetime(2026, 10, 21, 3, 0, tzinfo=timezone.utc),
    )

    expired = next(item for item in result["blockers"] if item["code"] == "ANSWER_WINDOW_EXPIRED")
    assert expired["level"] == student_flow.WARN
    assert "不能提交" not in (expired["detail"] or "")
    blocking = {item["code"] for item in result["blockers"] if item["level"] == student_flow.BLOCK}
    assert "ANSWER_WINDOW_EXPIRED" not in blocking
    assert result["can_submit"] is True, result["blockers"]
