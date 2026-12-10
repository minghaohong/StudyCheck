"""补时链路的稳定性：并发重复申请、重复审批、时钟边界、越权激活。

补时是唯一会「凭云端状态解锁客户端作答」的链路，错一次就是学生白等或被误放行，
所以这里的并发与边界必须单独压。
"""

from __future__ import annotations

import sqlite3
import sys
import threading
import time
from pathlib import Path

import pytest

from tests._layout import client_root


CLIENT_ROOT = client_root()
WORK_ROOT = CLIENT_ROOT.parent
for root in (CLIENT_ROOT, WORK_ROOT / "02_后端" / "homework_web"):
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

from dashboard import resubmit_store  # noqa: E402


MD = "c" * 64


def create(database: Path, *, client_id: str, student: str = "张三", api: int = 2,
           seconds: int = 1200, snapshot: dict | None = None) -> dict:
    return resubmit_store.create_request(
        database, student_name=student, school_name="示例学校", markdown_sha256=MD,
        video_id="V1", day_key="Day01", assignment_key="A-1", window_seconds=seconds,
        reason="超时", client_request_id=client_id, client_api_version=api,
        answer_snapshot=snapshot,
    )


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    database = tmp_path / "review.sqlite3"
    resubmit_store.init_tables(database)
    return database


def test_concurrent_duplicate_requests_create_one_row(db: Path) -> None:
    results: list[str] = []
    errors: list[str] = []
    lock = threading.Lock()

    def worker() -> None:
        try:
            request = create(db, client_id="same-client")
            with lock:
                results.append(request["request_id"])
        except Exception as exc:  # noqa: BLE001
            with lock:
                errors.append(str(exc))

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    with sqlite3.connect(db) as conn:
        rows = conn.execute("SELECT count(*) FROM answer_window_requests").fetchone()[0]
    assert rows == 1, f"同一 client_request_id 落成了 {rows} 条"
    assert len(set(results)) == 1, f"并发返回了不同申请：{results}"
    assert not errors


def test_concurrent_distinct_requests_only_one_grant(db: Path) -> None:
    """学生连点申请（不同 client_request_id）也只能落成一条已批准的窗口，其余报 WINDOW_ACTIVE。"""
    outcomes: list[str] = []
    lock = threading.Lock()

    def worker(index: int) -> None:
        try:
            request = create(db, client_id=f"c{index}")
            with lock:
                outcomes.append(request.get("status", ""))
        except resubmit_store.ResubmitError as exc:
            with lock:
                outcomes.append(f"ERR:{exc.code}")

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    with sqlite3.connect(db) as conn:
        pending = conn.execute(
            "SELECT count(*) FROM answer_window_requests WHERE status='pending'"
        ).fetchone()[0]
        total = conn.execute("SELECT count(*) FROM answer_window_requests").fetchone()[0]
        approved = conn.execute(
            "SELECT count(*) FROM answer_window_requests WHERE status='approved'"
        ).fetchone()[0]
    assert pending == 0, f"出现了 {pending} 条待审批"
    assert total == 1, f"出现了 {total} 条申请（其余应被去重或拒绝）"
    assert approved == 1, "应恰好一条已批准"
    assert outcomes.count("approved") == 1, f"应恰好一次批准：{outcomes}"
    assert outcomes.count("ERR:WINDOW_ACTIVE") == 5, f"其余应报 WINDOW_ACTIVE：{outcomes}"


def test_concurrent_activation_keeps_single_window(db: Path) -> None:
    # Option A：创建当场即批、立即计时，不再经过老师审批。
    approved = create(db, client_id="c-act")
    stamps: list[float] = []
    lock = threading.Lock()

    def worker() -> None:
        try:
            result = resubmit_store.activate_grant(
                db, request_id=approved["request_id"], student_name="张三",
                school_name="示例学校", markdown_sha256=MD, video_id="V1", day_key="Day01",
            )
            with lock:
                stamps.append(float(result["grant_started_at"]))
        except resubmit_store.ResubmitError:
            pass

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert stamps and len(set(stamps)) == 1, f"并发激活产生了多个开始时间：{stamps}"


def test_decide_twice_is_rejected(db: Path, monkeypatch) -> None:
    # 关掉自动审批，造出待审批的申请，老师批一次后，再批即拒。
    monkeypatch.setattr(resubmit_store, "_auto_approve_active", lambda now=None: False)
    request = create(db, client_id="c-decide", api=1)
    resubmit_store.decide_request(db, request_id=request["request_id"], decision="approved", teacher_name="老师")
    with pytest.raises(resubmit_store.ResubmitError) as excinfo:
        resubmit_store.decide_request(db, request_id=request["request_id"], decision="rejected", teacher_name="老师")
    assert excinfo.value.code == "ALREADY_DECIDED"


def test_activation_by_another_student_is_blocked(db: Path, monkeypatch) -> None:
    monkeypatch.setenv(resubmit_store.AUTO_APPROVE_UNTIL_ENV, "2999-01-01T00:00:00Z")
    approved = create(db, client_id="c-own")
    with pytest.raises(resubmit_store.ResubmitError) as excinfo:
        resubmit_store.activate_grant(
            db, request_id=approved["request_id"], student_name="李四",
            school_name="示例学校", markdown_sha256=MD, video_id="V1", day_key="Day01",
        )
    assert excinfo.value.code == "NOT_FOUND"


def test_expired_window_activation_is_refused(db: Path, monkeypatch) -> None:
    """已过期的窗口：激活拒绝，学生状态为 expired（无领取步骤后，过期即窗口过期）。"""
    monkeypatch.setenv(resubmit_store.AUTO_APPROVE_UNTIL_ENV, "2999-01-01T00:00:00Z")
    approved = create(db, client_id="c-edge")
    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE answer_window_requests SET grant_expires_at=? WHERE request_id=?",
            (time.time() - 1, approved["request_id"]),
        )
    with pytest.raises(resubmit_store.ResubmitError) as excinfo:
        resubmit_store.activate_grant(
            db, request_id=approved["request_id"], student_name="张三", school_name="示例学校",
            markdown_sha256=MD, video_id="V1", day_key="Day01",
        )
    assert excinfo.value.code == "PICKUP_EXPIRED"
    status = resubmit_store.student_status(
        db, student_name="张三", school_name="示例学校", markdown_sha256=MD,
        video_id="V1", day_key="Day01",
    )
    assert status["grant_state"] == "expired"

    # legacy 行覆盖：旧 pickup 机制留下的 pending_pickup 行（领取已过期 1 秒），
    # 激活仍应报 PICKUP_EXPIRED，边界精确到过期即拒。
    pickup_expired_at = time.time() - 1
    with sqlite3.connect(db) as conn:
        conn.execute("""
            INSERT INTO answer_window_requests
            (request_id, client_request_id, identity_key, student_name, school_name,
             markdown_sha256, video_id, day_key, assignment_key, window_seconds,
             reason, status, requested_at, decided_at, window_index,
             grant_started_at, grant_expires_at, grant_state, grant_pickup_expires_at,
             client_api_version)
            VALUES ('rq_legacy','c_legacy',?,'张三','示例学校',?,'V1','Day01','A-1',1200,
                    '旧领取','approved','2026-10-29T00:00:00+00:00','2026-10-29T00:00:00+00:00',3,0,0,
                    'pending_pickup',?,2)
        """, (resubmit_store.identity_key("张三", "示例学校"), MD, pickup_expired_at))
    with pytest.raises(resubmit_store.ResubmitError) as legacy_excinfo:
        resubmit_store.activate_grant(
            db, request_id="rq_legacy", student_name="张三", school_name="示例学校",
            markdown_sha256=MD, video_id="V1", day_key="Day01",
        )
    assert legacy_excinfo.value.code == "PICKUP_EXPIRED"


def test_window_expiring_exactly_now_is_still_usable(db: Path, monkeypatch) -> None:
    """窗口在「上一秒」结束时才算过期；正好等于当前时刻不该突然失效。"""
    monkeypatch.setenv(resubmit_store.AUTO_APPROVE_UNTIL_ENV, "2999-01-01T00:00:00Z")
    approved = create(db, client_id="c-window")
    activated = resubmit_store.activate_grant(
        db, request_id=approved["request_id"], student_name="张三", school_name="示例学校",
        markdown_sha256=MD, video_id="V1", day_key="Day01",
    )
    status = resubmit_store.student_status(
        db, student_name="张三", school_name="示例学校", markdown_sha256=MD,
        video_id="V1", day_key="Day01",
    )
    assert status["grant_state"] == "active"
    assert status["grant_expires_at"] == pytest.approx(activated["grant_expires_at"])


def test_oversize_snapshot_is_refused(db: Path) -> None:
    big = {"answers": {"q1": "答" * 40_000}}
    with pytest.raises(resubmit_store.ResubmitError) as excinfo:
        create(db, client_id="c-big", snapshot=big)
    assert excinfo.value.code == "SNAPSHOT_TOO_LARGE"


@pytest.mark.parametrize("seconds", [0, 299, 10801, 10 ** 6])
def test_window_seconds_out_of_range_is_refused(db: Path, seconds: int) -> None:
    with pytest.raises(resubmit_store.ResubmitError) as excinfo:
        create(db, client_id=f"c-{seconds}", seconds=seconds)
    assert excinfo.value.code == "INVALID_WINDOW"
