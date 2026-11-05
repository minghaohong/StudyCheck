from __future__ import annotations

import base64
import hashlib
import json
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(r"C:\Users\hong2\Documents\ChatGPT\学习实验平台开发")
CONFIGS = [
    ROOT / r"work\ui-integration-v020-20261008\StudyCheck-source\debug\user_data\config\settings.json",
    ROOT / r"work\ui-integration-v020-20261008\StudyCheck-source\debug\user_data.pre-realtest-20261010-021613\config\settings.json",
]
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
STAMP = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")


def call(url: str, token: str, *, payload: dict | None = None) -> tuple[int, dict]:
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        method="GET" if data is None else "POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Content-Type": "application/json; charset=utf-8",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


for index, config_path in enumerate(CONFIGS, 1):
    config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    base = str(config["backend_base_url"]).rstrip("/")
    token = str(config["backend_api_token"])
    student_id = f"HEADLESS-{STAMP}-{index}"
    upload_id = f"headless-upload-{STAMP}-{index}"
    submission_id = f"headless-submission-{STAMP}-{index}"
    payload = {
        "upload_id": upload_id,
        "source": "headless-real-integration",
        "schema_version": "1.0",
        "batch": {
            "batch_id": f"headless-batch-{STAMP}-{index}",
            "class_name": "自动化测试班",
            "school_name": "StudyCheck联调测试学校",
            "assignment_name": "v0.3.9真实无头联调",
            "assignment_id": f"headless-assignment-{STAMP}",
            "learning_day_key": "day01",
            "learning_day_label": "第1天",
            "learning_day_index": 1,
            "learning_total_days": 1,
            "is_final_learning_day": False,
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "task_start_date": "2026-10-10",
            "task_end_date": "2026-10-11",
        },
        "results": [
            {
                "student_id": student_id,
                "student_name": f"无头联调学生{index}",
                "score": 80,
                "max_score": 100,
                "status": "passed",
                "summary": "用于验证旧版和当前版客户端均可完成真实云端提交。",
                "issues": [],
                "extra": {
                    "submission_id": submission_id,
                    "submission_version": 1,
                    "synthetic": True,
                    "self_check": {"engine": "headless-codex-simulation", "passed": True},
                    "evidence": {"completed_questions": ["question_1", "question_2", "question_3"]},
                },
            }
        ],
        "attachments": [
            {
                "result_student_id": student_id,
                "file_name": f"headless-evidence-{index}.png",
                "content_type": "image/png",
                "size": len(PNG),
                "sha256": hashlib.sha256(PNG).hexdigest(),
                "content_base64": base64.b64encode(PNG).decode("ascii"),
            }
        ],
    }
    submit_status, submit_result = call(base + "/api/review-results", token, payload=payload)
    query_status, query_result = call(base + f"/api/status?student_id={student_id}", token)
    print(
        json.dumps(
            {
                "client_generation": index,
                "student_id": student_id,
                "upload_id": upload_id,
                "submission_id": submission_id,
                "submit_http": submit_status,
                "submit_success": submit_result.get("success"),
                "accepted_count": submit_result.get("accepted_count"),
                "query_http": query_status,
                "query_success": query_result.get("success", query_result.get("ok")),
                "query_item_count": len(query_result.get("items") or []),
            },
            ensure_ascii=False,
        )
    )
