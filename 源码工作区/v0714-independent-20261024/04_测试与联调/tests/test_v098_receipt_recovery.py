"""v0.9.8 提交失败后的回执反查：确认已入库的不许报失败。

「HTTP 200 才算交上」这条线以前只覆盖了一半：服务器收了、但响应在路上丢了时，
客户端会判失败、让学生重交，老师那边就出现同一份作业两条记录。这里守住三条：

1. 结果不确定 → 用本地提交号反查，查到就按成功落库；
2. 服务器明确拒绝（409/401/400 …）→ 不反查，直接失败；
3. 反查也查不到 → 仍然失败，绝不把没交上包装成成功。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tests._layout import client_root

CLIENT_ROOT = client_root()
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from workflows import cloud_submit, submission_bus, submit_review  # noqa: E402


@pytest.fixture()
def sandbox(tmp_path: Path, monkeypatch):
    """把提交总线的外部依赖全部换成可控桩，只测判定逻辑。"""
    import workflows.submission_bus as bus

    monkeypatch.setattr(bus.runtime_context, "DB_PATH", tmp_path / "homework.db")
    monkeypatch.setattr(bus.submission_outbox, "enqueue", lambda *a, **k: None)
    monkeypatch.setattr(bus.submission_store, "get_submission", lambda *a, **k: {"status": "submitted"})
    monkeypatch.setattr(submit_review, "update_local_submission_with_receipt", lambda *a, **k: None)
    monkeypatch.setattr(submit_review, "update_local_submission_status", lambda *a, **k: None)
    monkeypatch.setattr(bus.submission_outbox, "mark_sent", lambda *a, **k: None)
    monkeypatch.setattr(bus.submission_outbox, "mark_failed", lambda *a, **k: None)
    return monkeypatch


def _submission() -> dict:
    return {"id": "local-abc123", "student_name": "梁培杰", "assignment_name": "V11 自由安排"}


def _lookup_found() -> dict:
    return {
        "ok": True,
        "found": True,
        "strict": True,
        "latest": {
            "submission_id": "local-abc123",
            "receipt_no": "SC-20261028-ABC123",
            "submission_status": "received",
            "version": 1,
            "content_sha256": "b" * 64,
            "received_at": "2026-10-28 22:03:11",
            "match": {"submission_id": "exact", "assignment_name": "none", "content_sha256": "none"},
        },
    }


def _lookup_relaxed() -> dict:
    """宽查询命中：作业名前缀互含 / 学校放宽，能查到但不是这次提交。"""
    return {
        "ok": True,
        "found": True,
        "strict": False,
        "school_relaxed": True,
        "latest": {
            "submission_id": "someone-else-0001",
            "receipt_no": "SC-20261028-OLD999",
            "submission_status": "received",
            "version": 3,
            "received_at": "2026-10-20 09:00:00",
            "match": {"submission_id": "by_student", "assignment_name": "prefix", "content_sha256": "none"},
        },
    }


def test_ambiguous_failure_is_recovered_by_receipt_lookup(sandbox) -> None:
    sandbox.setattr(
        cloud_submit, "submit_review_result",
        lambda submission: {"ok": False, "retryable": True, "error": "连接云端超时"},
    )
    sandbox.setattr(cloud_submit, "fetch_submission_receipt", lambda sid, timeout=8.0: _lookup_found())

    outcome = submission_bus.deliver(_submission())
    assert outcome["ok"] is True
    assert outcome["recovered_by_lookup"] is True
    assert outcome["receipt_no"] == "SC-20261028-ABC123"
    assert outcome["local_status"] == "submitted"
    assert outcome["receipts"][0]["received_at"] == "2026-10-28 22:03:11"


def test_definitive_rejection_is_not_recovered(sandbox) -> None:
    sandbox.setattr(
        cloud_submit, "submit_review_result",
        lambda submission: {
            "ok": False, "status_code": 409,
            "error": "云端保存冲突：作业已关闭", "retryable": False,
        },
    )
    called = {"count": 0}

    def _lookup(sid, timeout=8.0):
        called["count"] += 1
        return _lookup_found()

    sandbox.setattr(cloud_submit, "fetch_submission_receipt", _lookup)
    outcome = submission_bus.deliver(_submission())
    assert outcome["ok"] is False
    assert outcome.get("recovered_by_lookup") is not True
    assert called["count"] == 0, "服务器已经明确拒绝，不该再去反查"


def test_missing_receipt_still_fails(sandbox) -> None:
    sandbox.setattr(
        cloud_submit, "submit_review_result",
        lambda submission: {"ok": False, "retryable": True, "error": "连接云端超时"},
    )
    sandbox.setattr(
        cloud_submit, "fetch_submission_receipt",
        lambda sid, timeout=8.0: {"ok": True, "found": False, "items": []},
    )
    outcome = submission_bus.deliver(_submission())
    assert outcome["ok"] is False
    assert outcome["error_code"] == "NO_RECEIPT"


def test_lookup_error_is_swallowed(sandbox) -> None:
    sandbox.setattr(
        cloud_submit, "submit_review_result",
        lambda submission: {"ok": False, "retryable": True, "error": "连接被重置"},
    )

    def _boom(sid, timeout=8.0):
        raise RuntimeError("lookup exploded")

    sandbox.setattr(cloud_submit, "fetch_submission_receipt", _boom)
    outcome = submission_bus.deliver(_submission())
    assert outcome["ok"] is False, "反查自己出错不能让提交流程崩溃，也不能变成成功"


def test_relaxed_lookup_never_confirms_success(sandbox) -> None:
    """v0.9.9：作业名前缀/学校放宽查到的旧记录，不能变成本次提交成功。"""
    sandbox.setattr(
        cloud_submit, "submit_review_result",
        lambda submission: {"ok": False, "retryable": True, "error": "连接云端超时"},
    )
    sandbox.setattr(cloud_submit, "fetch_submission_receipt", lambda sid, timeout=8.0: _lookup_relaxed())

    outcome = submission_bus.deliver(_submission())
    assert outcome["ok"] is False, "宽查询命中不等于这次交上了"
    assert outcome["error_code"] == "NO_RECEIPT"
    assert outcome.get("recovered_by_lookup") is not True


def test_strict_lookup_with_other_submission_id_is_rejected(sandbox) -> None:
    """标了 strict 但提交号不是本次的，同样不能确认。"""
    lookup = _lookup_found()
    lookup["latest"]["submission_id"] = "local-other-999"
    sandbox.setattr(
        cloud_submit, "submit_review_result",
        lambda submission: {"ok": False, "retryable": True, "error": "连接云端超时"},
    )
    sandbox.setattr(cloud_submit, "fetch_submission_receipt", lambda sid, timeout=8.0: lookup)

    outcome = submission_bus.deliver(_submission())
    assert outcome["ok"] is False
