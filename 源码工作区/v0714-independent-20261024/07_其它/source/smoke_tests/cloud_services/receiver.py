from __future__ import annotations

import base64
import copy
import hashlib
import json
import sqlite3
from pathlib import Path
from types import ModuleType

import pytest


def _assignment_policy_database(path: Path, *, status="published", opens_at=None, deadline_at=None, key="smoke-assignment-001") -> Path:
    with sqlite3.connect(path) as connection:
        connection.execute(
            """CREATE TABLE dashboard_assignment (
                id INTEGER PRIMARY KEY, assignment_id TEXT NOT NULL, title TEXT NOT NULL,
                school_name TEXT NOT NULL, status TEXT NOT NULL,
                opens_at TEXT, deadline_at TEXT
            )"""
        )
        connection.execute(
            "INSERT INTO dashboard_assignment VALUES (1, ?, '隔离冒烟作业', '测试学校', ?, ?, ?)",
            (key, status, opens_at, deadline_at),
        )
        connection.commit()
    return path


def _png_attachment(content: bytes, *, file_name: str = "answer.png") -> dict[str, object]:
    return {
        "result_student_id": "SMOKE-001",
        "file_name": file_name,
        "content_type": "image/png",
        "size": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
        "content_base64": base64.b64encode(content).decode("ascii"),
    }


def test_receiver_validates_and_saves_only_to_temp(
    tmp_path: Path,
    receiver_module: ModuleType,
    review_payload: dict[str, object],
) -> None:
    database = tmp_path / "receiver" / "review_results.db"
    receiver_module.init_db(database)

    validated = receiver_module.validate_payload(review_payload)
    assert validated["upload_id"] == "smoke-upload-001"
    assert validated["results"][0]["student_name"] == "测试学生"

    first = receiver_module.save_payload(database, review_payload, "127.0.0.1")
    assert first["accepted_count"] == 1
    assert first["duplicate_count"] == 0

    duplicate = receiver_module.save_payload(database, review_payload, "127.0.0.1")
    assert duplicate["accepted_count"] == 0
    assert duplicate["duplicate_count"] == 1

    status = receiver_module.list_student_status(database, "SMOKE-001")
    assert status["ok"] is True
    assert status["count"] == 1
    assert status["items"][0]["assignment_name"] == "隔离冒烟作业"


@pytest.mark.parametrize(
    ("status", "opens_at", "deadline_at", "error_code"),
    [
        ("draft", None, None, "ASSIGNMENT_NOT_PUBLISHED"),
        ("closed", None, None, "ASSIGNMENT_CLOSED"),
        ("published", "2999-01-01T00:00:00+00:00", None, "ASSIGNMENT_NOT_OPEN"),
        ("published", None, "2000-01-01T00:00:00+00:00", "ASSIGNMENT_DEADLINE_PASSED"),
    ],
)
def test_receiver_hard_rejects_managed_assignment_policy(
    tmp_path, receiver_module, review_payload, status, opens_at, deadline_at, error_code
):
    review_db = tmp_path / "review.db"
    policy_db = _assignment_policy_database(
        tmp_path / "accounts.sqlite3", status=status, opens_at=opens_at, deadline_at=deadline_at
    )
    receiver_module.init_db(review_db)
    with pytest.raises(receiver_module.AssignmentPolicyError) as caught:
        receiver_module.save_payload(review_db, review_payload, "127.0.0.1", None, policy_db)
    assert caught.value.error_code == error_code
    with sqlite3.connect(review_db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM review_results").fetchone()[0] == 0


def test_receiver_keeps_unmatched_legacy_assignment_compatible(tmp_path, receiver_module, review_payload):
    review_db = tmp_path / "review.db"
    policy_db = _assignment_policy_database(tmp_path / "accounts.sqlite3", status="closed", key="another-task")
    receiver_module.init_db(review_db)
    stats = receiver_module.save_payload(review_db, review_payload, "127.0.0.1", None, policy_db)
    assert stats["accepted_count"] == 1


def test_receiver_saves_attachment_metadata_and_replaces_old_file(
    tmp_path: Path,
    receiver_module: ModuleType,
    review_payload: dict[str, object],
) -> None:
    database = tmp_path / "receiver" / "review_results.db"
    files_dir = tmp_path / "receiver" / "submission_files"
    receiver_module.init_db(database)

    first_content = b"\x89PNG\r\n\x1a\nfirst-synthetic-image"
    first_payload = copy.deepcopy(review_payload)
    first_payload["attachments"] = [_png_attachment(first_content)]
    first_stats = receiver_module.save_payload(database, first_payload, "127.0.0.1", files_dir)

    assert first_stats["attachment_count"] == 1
    with sqlite3.connect(database) as connection:
        first_row = connection.execute(
            "SELECT original_name, stored_name, content_type, size_bytes, sha256 FROM review_attachments"
        ).fetchone()
        stored_upload = connection.execute(
            "SELECT payload_json FROM review_uploads WHERE upload_id = ?",
            ("smoke-upload-001",),
        ).fetchone()
    assert first_row is not None
    assert first_row[0] == "answer.png"
    assert first_row[2] == "image/png"
    assert first_row[3] == len(first_content)
    assert first_row[4] == hashlib.sha256(first_content).hexdigest()
    first_file = files_dir / first_row[1]
    assert first_file.read_bytes() == first_content
    assert stored_upload is not None
    assert "content_base64" not in json.loads(stored_upload[0])["attachments"][0]

    second_content = b"\x89PNG\r\n\x1a\nsecond-synthetic-image"
    second_payload = copy.deepcopy(review_payload)
    second_payload["upload_id"] = "smoke-upload-002"
    second_payload["attachments"] = [_png_attachment(second_content, file_name="latest.png")]
    second_stats = receiver_module.save_payload(database, second_payload, "127.0.0.1", files_dir)

    assert second_stats["overwritten_count"] == 1
    assert second_stats["attachment_count"] == 1
    with sqlite3.connect(database) as connection:
        rows = connection.execute(
            "SELECT original_name, stored_name FROM review_attachments"
        ).fetchall()
    assert len(rows) == 1
    assert rows[0][0] == "latest.png"
    assert (files_dir / rows[0][1]).read_bytes() == second_content
    assert not first_file.exists()


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("content_base64", "not-base64!", "content_base64 is invalid"),
        ("size", 999, "size does not match"),
        ("content_type", "image/jpeg", "content_type does not match"),
    ],
)
def test_receiver_rejects_invalid_attachment_data(
    tmp_path: Path,
    receiver_module: ModuleType,
    review_payload: dict[str, object],
    field: str,
    value: object,
    message: str,
) -> None:
    database = tmp_path / "receiver" / "review_results.db"
    receiver_module.init_db(database)
    content = b"\x89PNG\r\n\x1a\nsynthetic-image"
    payload = copy.deepcopy(review_payload)
    attachment = _png_attachment(content)
    attachment[field] = value
    payload["attachments"] = [attachment]

    with pytest.raises(receiver_module.PayloadValidationError, match=message):
        receiver_module.save_payload(database, payload, "127.0.0.1", tmp_path / "files")


def _with_submission(payload, submission_id, digest, upload_id=None, parent=""):
    payload = copy.deepcopy(payload)
    if upload_id:
        payload["upload_id"] = upload_id
    extra = dict(payload["results"][0].get("extra") or {})
    extra.update(submission_id=submission_id, content_sha256=digest)
    if parent:
        extra["parent_submission_id"] = parent
    payload["results"][0]["extra"] = extra
    return payload


def test_submission_receipt_is_idempotent_and_queryable(tmp_path, receiver_module, review_payload):
    database = tmp_path / "receiver" / "review_results.db"
    receiver_module.init_db(database)
    payload = _with_submission(review_payload, "submission-001", "a" * 64)

    first = receiver_module.save_payload(database, payload, "127.0.0.1")
    retry = receiver_module.save_payload(database, payload, "127.0.0.1")

    assert first["receipts"][0]["version"] == 1
    assert retry["accepted_count"] == 0
    assert retry["duplicate_count"] == 1
    assert retry["receipts"] == first["receipts"]
    assert receiver_module.get_submission_status(database, "submission-001")["student_name"] == "测试学生"


def test_submission_id_rejects_different_content(tmp_path, receiver_module, review_payload):
    database = tmp_path / "receiver" / "review_results.db"
    receiver_module.init_db(database)
    receiver_module.save_payload(
        database,
        _with_submission(review_payload, "submission-001", "a" * 64, "upload-001"),
        "127.0.0.1",
    )
    with pytest.raises(receiver_module.SubmissionConflictError):
        receiver_module.save_payload(
            database,
            _with_submission(review_payload, "submission-001", "b" * 64, "upload-002"),
            "127.0.0.1",
        )


def test_resubmission_creates_version_chain(tmp_path, receiver_module, review_payload):
    database = tmp_path / "receiver" / "review_results.db"
    receiver_module.init_db(database)
    first = receiver_module.save_payload(
        database,
        _with_submission(review_payload, "submission-001", "a" * 64, "upload-001"),
        "127.0.0.1",
    )
    second = receiver_module.save_payload(
        database,
        _with_submission(review_payload, "submission-002", "b" * 64, "upload-002", "submission-001"),
        "127.0.0.1",
    )
    assert first["receipts"][0]["version"] == 1
    assert second["receipts"][0]["version"] == 2
    assert second["receipts"][0]["parent_submission_id"] == "submission-001"


def test_needs_manual_review_is_a_supported_cloud_status(tmp_path, receiver_module, review_payload):
    database = tmp_path / "receiver" / "review_results.db"
    receiver_module.init_db(database)
    payload = _with_submission(review_payload, "submission-review", "c" * 64)
    payload["results"][0]["status"] = "needs_manual_review"
    stats = receiver_module.save_payload(database, payload, "127.0.0.1")
    assert stats["receipts"][0]["status"] == "needs_manual_review"


def test_teacher_feedback_contract_matches_student_status(tmp_path, receiver_module, review_payload):
    review_database = tmp_path / "receiver" / "review_results.db"
    feedback_database = tmp_path / "web" / "accounts.sqlite3"
    feedback_database.parent.mkdir(parents=True)
    receiver_module.init_db(review_database)
    payload = _with_submission(review_payload, "submission-feedback-001", "d" * 64)
    receiver_module.save_payload(review_database, payload, "127.0.0.1")
    with sqlite3.connect(review_database) as connection:
        record_id = connection.execute(
            "SELECT review_result_id FROM submissions WHERE submission_id = ?",
            ("submission-feedback-001",),
        ).fetchone()[0]
    with sqlite3.connect(feedback_database) as connection:
        connection.executescript(
            """
            CREATE TABLE auth_user (id INTEGER PRIMARY KEY, username TEXT NOT NULL);
            CREATE TABLE accounts_profile (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL,
                student_name TEXT NOT NULL
            );
            CREATE TABLE dashboard_teacherfeedback (
                id INTEGER PRIMARY KEY,
                review_record_id INTEGER NOT NULL,
                submission_id TEXT NOT NULL,
                decision TEXT NOT NULL,
                override_status TEXT NOT NULL,
                comment TEXT NOT NULL,
                created_at TEXT NOT NULL,
                reviewer_id INTEGER
            );
            """
        )
        connection.execute("INSERT INTO auth_user VALUES (7, 'api_teacher')")
        connection.execute("INSERT INTO accounts_profile VALUES (1, 7, '廖一涵')")
        connection.execute(
            """
            INSERT INTO dashboard_teacherfeedback
                (id, review_record_id, submission_id, decision, override_status,
                 comment, created_at, reviewer_id)
            VALUES (1, ?, 'submission-feedback-001', 'returned',
                    'returned_for_revision', '请补充图片证据',
                    '2026-10-10T13:30:00+08:00', 7)
            """,
            (record_id,),
        )
        connection.commit()

    status = receiver_module.list_student_status(
        review_database,
        "SMOKE-001",
        teacher_feedback_db_path=feedback_database,
    )
    item = status["items"][0]
    assert item["submission_id"] == "submission-feedback-001"
    assert item["submission_version"] == 1
    assert item["teacher_status"] == "returned"
    assert item["teacher_note"] == "请补充图片证据"
    assert item["teacher_updated_at"] == "2026-10-10T13:30:00+08:00"
    assert item["teacher_reviewer"] == "廖一涵"
    # AI status remains independent instead of being overwritten by teacher status.
    assert item["status"] == review_payload["results"][0]["status"]
