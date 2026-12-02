"""v0.9.8 提交回执反查：服务端到底有没有收到这份提交。

学生端「我交了、老师看不到」的最后一块拼图不是「再发一次」，而是「能不能确认
这一条在不在」。这里覆盖 ``/api/submission-receipt`` 的三种查法（本地提交号、
学生+作业、时间窗）以及学校写法不一致时的放宽与标记。
"""

from __future__ import annotations

import json
import sqlite3
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

from tests._layout import client_root


ROOT = client_root().parent
RECEIVER = ROOT / "02_后端" / "receiver"
if str(RECEIVER) not in sys.path:
    sys.path.insert(0, str(RECEIVER))

from receiver_server import (  # noqa: E402
    PUBLIC_CLIENT_KEY,
    ReceiverConfig,
    ReceiverHandler,
    ReceiverHTTPServer,
    init_db,
    list_submission_receipts,
    submission_receipt_no,
)


def _payload(*, submission_id: str = "recv-test-0001", checked_at: str = "2026-10-28T22:03:00+08:00") -> dict:
    return {
        "upload_id": f"upload-{submission_id}",
        "source": "local-codex-reviewer",
        "schema_version": "1.0",
        "batch": {
            "batch_id": "batch-receipt",
            "school_name": "广州新华学院",
            "assignment_name": "V11 自由安排",
            "assignment_id": "A-V11",
            "learning_day_key": "day07",
            "checked_at": checked_at,
        },
        "results": [
            {
                "student_id": "梁培杰",
                "student_name": "梁培杰",
                "score": 88,
                "max_score": 100,
                "status": "passed",
                "issues": [],
                "extra": {
                    "submission_id": submission_id,
                    "submission_version": 1,
                    "school_name": "广州新华学院",
                    "content_sha256": "a" * 64,
                },
            }
        ],
    }


@pytest.fixture()
def receiver(tmp_path: Path):
    database = tmp_path / "review.sqlite3"
    init_db(database)
    server = ReceiverHTTPServer(("127.0.0.1", 0), ReceiverHandler)
    server.config = ReceiverConfig(
        host="127.0.0.1",
        port=0,
        database_path=database,
        api_token="private-test-token",
        admin_token="admin-test-token",
        auto_close_after_final=False,
        auto_close_time="00:00",
        auto_close_check_interval_seconds=60,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield database, base
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def _submit(base: str, payload: dict) -> dict:
    request = urllib.request.Request(
        base + "/api/review-results",
        data=json.dumps(payload).encode(),
        method="POST",
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + PUBLIC_CLIENT_KEY},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.load(response)


def _receipt(base: str, **params: str) -> dict:
    query = urllib.parse.urlencode({k: v for k, v in params.items() if v})
    request = urllib.request.Request(
        base + "/api/submission-receipt?" + query,
        headers={"Authorization": "Bearer " + PUBLIC_CLIENT_KEY},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.load(response)


def test_receipt_no_matches_the_one_handed_out_on_submit(receiver) -> None:
    database, base = receiver
    posted = _submit(base, _payload())
    assert posted["receipt_no"]

    found = _receipt(base, submission_id="recv-test-0001")
    assert found["ok"] is True
    assert found["found"] is True
    assert found["count"] == 1
    assert found["latest"]["receipt_no"] == posted["receipt_no"]
    assert found["latest"]["assignment_name"] == "V11 自由安排"
    assert found["latest"]["score"] == 88

    with sqlite3.connect(database) as connection:
        received_at = connection.execute(
            "SELECT received_at FROM submissions WHERE submission_id = 'recv-test-0001'"
        ).fetchone()[0]
    # 编号是确定性派生的：同一个提交号任何时候查回来都一样。
    assert found["latest"]["receipt_no"] == submission_receipt_no("recv-test-0001", received_at)


def test_receipt_by_student_and_assignment(receiver) -> None:
    _, base = receiver
    _submit(base, _payload(submission_id="recv-test-0002"))
    found = _receipt(base, student_name="梁培杰", assignment_name="V11 自由安排")
    assert found["found"] is True
    assert found["latest"]["student_name"] == "梁培杰"
    assert found["latest"]["review_status"], "评审状态要一起返回，否则查不出「评分去哪了」"


def test_unknown_student_is_reported_as_not_found(receiver) -> None:
    _, base = receiver
    _submit(base, _payload(submission_id="recv-test-0003"))
    missing = _receipt(base, student_name="查无此人")
    assert missing["ok"] is True
    assert missing["found"] is False
    assert missing["items"] == []


def test_school_spelling_difference_is_relaxed_but_flagged(receiver) -> None:
    _, base = receiver
    _submit(base, _payload(submission_id="recv-test-0004"))
    # 学生档案里写的是「广州新华学院」，客户端上报可能带校区后缀。
    found = _receipt(base, student_name="梁培杰", school_name="广州新华学院东莞校区")
    assert found["found"] is True
    assert found["school_relaxed"] is True


def test_since_window_excludes_older_submissions(receiver) -> None:
    _, base = receiver
    _submit(base, _payload(submission_id="recv-test-0005", checked_at="2026-10-01T09:00:00+08:00"))
    # 服务端 received_at 是「现在」，所以用远未来做窗口必须查不到。
    later = _receipt(base, student_name="梁培杰", since="2099-01-01")
    assert later["found"] is False


def test_receipt_requires_identity_and_token(receiver) -> None:
    database, base = receiver
    with pytest.raises(urllib.error.HTTPError) as denied:
        urllib.request.urlopen(
            urllib.request.Request(base + "/api/submission-receipt?student_name=x"), timeout=5
        )
    assert denied.value.code == 401

    empty = list_submission_receipts(database)
    assert empty["ok"] is False
    assert empty["error_code"] == "MISSING_QUERY"


def test_receipt_strict_flag_separates_confirmation_from_ops_lookup(receiver) -> None:
    """v0.9.9：能查到 ≠ 这次交上了。客户端确认只认 strict。"""
    _, base = receiver
    _submit(base, _payload(submission_id="recv-test-0006"))

    exact = _receipt(base, submission_id="recv-test-0006")
    assert exact["found"] is True
    assert exact["strict"] is True
    assert exact["latest"]["match"]["submission_id"] == "exact"

    # 作业名前缀互含是运维排查用的宽匹配，不得被当成提交成功。
    relaxed = _receipt(base, student_name="梁培杰", assignment_name="V11 自由")
    assert relaxed["found"] is True
    assert relaxed["strict"] is False
    assert relaxed["latest"]["match"]["assignment_name"] == "prefix"


def test_receipt_school_relaxed_is_never_strict(receiver) -> None:
    _, base = receiver
    _submit(base, _payload(submission_id="recv-test-0007"))

    relaxed = _receipt(base, student_name="梁培杰", school_name="广州新华学院东莞校区")
    assert relaxed["found"] is True
    assert relaxed["school_relaxed"] is True
    assert relaxed["strict"] is False
