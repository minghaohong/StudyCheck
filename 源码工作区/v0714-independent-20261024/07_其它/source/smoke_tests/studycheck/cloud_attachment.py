from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from workflows.cloud_submit import (
    AttachmentCollectionError,
    MAX_ATTACHMENT_SIZE_BYTES,
    collect_submission_attachments,
    submit_review_result,
)


def test_collects_only_supported_images_below_homework_attachments(tmp_path: Path) -> None:
    source = tmp_path / "submission"
    attachment_dir = source / "course" / "homework" / "attachments" / "question_01"
    attachment_dir.mkdir(parents=True)
    image_content = b"\x89PNG\r\n\x1a\nsynthetic-image"
    (attachment_dir / "answer.png").write_bytes(image_content)
    (attachment_dir / "unreferenced.png").write_bytes(image_content)
    (attachment_dir / "notes.txt").write_text("not an image", encoding="utf-8")
    outside_image = source / "course" / "reference.png"
    outside_image.write_bytes(image_content)
    (source / "course" / "homework" / "student_work.json").write_text(
        json.dumps(
            {
                "attachments": {
                    "proof": [
                        {
                            "file_name": "answer.png",
                            "saved_path": "attachments/question_01/answer.png",
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )

    attachments = collect_submission_attachments(source, "STUDENT-001")

    assert len(attachments) == 1
    assert attachments[0]["result_student_id"] == "STUDENT-001"
    assert attachments[0]["file_name"] == "answer.png"
    assert attachments[0]["content_type"] == "image/png"
    assert attachments[0]["size"] == len(image_content)
    assert attachments[0]["sha256"] == hashlib.sha256(image_content).hexdigest()
    assert base64.b64decode(attachments[0]["content_base64"]) == image_content


def test_rejects_an_individual_image_larger_than_20_mb(tmp_path: Path) -> None:
    attachment_dir = tmp_path / "homework" / "attachments"
    attachment_dir.mkdir(parents=True)
    oversized = attachment_dir / "oversized.jpg"
    with oversized.open("wb") as handle:
        handle.seek(MAX_ATTACHMENT_SIZE_BYTES)
        handle.write(b"x")
    (tmp_path / "homework" / "student_work.json").write_text(
        json.dumps(
            {
                "attachments": {
                    "proof": [
                        {
                            "file_name": oversized.name,
                            "saved_path": "attachments/oversized.jpg",
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(AttachmentCollectionError, match="超过 20MB"):
        collect_submission_attachments(tmp_path, "STUDENT-001")


def test_submit_adds_images_in_memory_without_rewriting_local_upload_json(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "submission"
    attachment_dir = source / "video" / "homework" / "attachments"
    attachment_dir.mkdir(parents=True)
    image_content = b"\x89PNG\r\n\x1a\nsynthetic-image"
    (attachment_dir / "answer.png").write_bytes(image_content)
    (source / "video" / "homework" / "student_work.json").write_text(
        json.dumps(
            {
                "attachments": {
                    "proof": [
                        {
                            "file_name": "answer.png",
                            "saved_path": "attachments/answer.png",
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    upload_path = tmp_path / "review-upload.json"
    original_payload = {
        "upload_id": "test-upload",
        "results": [{"student_id": "STUDENT-001"}],
    }
    upload_path.write_text(json.dumps(original_payload), encoding="utf-8")
    captured: dict[str, object] = {}

    monkeypatch.setattr(
        "workflows.cloud_submit.runtime_context.load_config",
        lambda: SimpleNamespace(backend_base_url="http://127.0.0.1:9", backend_api_token="test-token"),
    )

    def capture_post(url: str, payload: dict[str, object], token: str) -> dict[str, object]:
        captured.update({"url": url, "payload": payload, "token": token})
        return {"ok": True}

    monkeypatch.setattr("workflows.cloud_submit.post_review_results_json", capture_post)

    result = submit_review_result(
        {
            "student_id": "STUDENT-001",
            "source_path": str(source),
            "review_upload_json_path": str(upload_path),
        }
    )

    assert result == {"ok": True}
    assert len(captured["payload"]["attachments"]) == 1
    assert json.loads(upload_path.read_text(encoding="utf-8")) == original_payload
