"""Production QA probe for expired window -> teacher approval -> 20-minute grant.

Uses a dedicated QA identity and synthetic expired first window. It does not claim
real video watching or self-check completion.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path


CLIENT = Path(__file__).resolve().parents[1] / "03_前端"
sys.path.insert(0, str(CLIENT))

from storage import runtime_utils  # noqa: E402
from workflows import runtime_context  # noqa: E402


SOURCE = Path(
    r"D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\msg\file\2026-10"
    r"\Codex课程完整实施手册_V10_4周64小时_2026-10-23(4).md"
)
VIDEO_URL = "https://www.bilibili.com/video/BV1jNgG69EXW/?p=3"


def main() -> None:
    config = runtime_context.load_config()
    base = config.backend_base_url.rstrip("/")
    token = config.backend_api_token
    if not base or not token:
        raise RuntimeError("Missing receiver configuration")

    def post(path: str, data: dict) -> dict:
        request = urllib.request.Request(
            base + path,
            data=json.dumps(data, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + token},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.load(response)

    name = "StudyCheck补交联测-" + uuid.uuid4().hex[:8]
    school = "StudyCheck联测学校"
    bound = post("/api/student-profile", {"student_name": name, "school_name": school})
    code = str(bound.get("recovery_code") or bound.get("profile", {}).get("recovery_code") or "")
    if not code:
        raise RuntimeError("QA profile did not return recovery code")
    md_sha = hashlib.sha256(SOURCE.read_bytes()).hexdigest()
    video_id = runtime_utils.learning_video_id(VIDEO_URL)
    now = time.time()
    synced = post("/api/student-profile", {
        "action": "sync", "student_name": name, "school_name": school, "recovery_code": code,
        "snapshot": {"qa_only": True, "answer_windows": [{
            "markdown_sha256": md_sha, "video_id": video_id,
            "started_at": now - 1500, "expires_at": now - 300,
        }]},
    })
    if not synced.get("ok"):
        raise RuntimeError("QA answer window sync failed")
    request = post("/api/resubmit-request", {
        "action": "create", "student_name": name, "school_name": school,
        "recovery_code": code, "markdown_sha256": md_sha, "video_id": video_id,
        "day_key": "day05", "assignment_key": "QA-V10-DAY05-L083",
        "reason": "联测：原窗口超时，验证教师审批", "client_request_id": "qa-" + uuid.uuid4().hex,
    })["request"]
    if request["status"] != "pending":
        raise RuntimeError("QA request not pending")
    request_id = request["request_id"]
    remote = (
        "sudo -n bash -lc 'set -a; . /srv/studycheck/secrets/staging.env; set +a; "
        "cd /srv/studycheck/current/cloud_services/homework_web; "
        "/srv/studycheck/runtime/venv/bin/python "
        "/home/ubuntu/sc-resubmit-stage-20261024/live_resubmit_teacher_approve.py " + request_id + "'"
    )
    approved = subprocess.run(["ssh", "-o", "BatchMode=yes", "cloud-prod", remote],
                              capture_output=True, text=True, timeout=30)
    if approved.returncode:
        raise RuntimeError("teacher approval failed: " + approved.stderr[-500:])
    status = post("/api/resubmit-request", {
        "action": "status", "student_name": name, "school_name": school,
        "recovery_code": code, "markdown_sha256": md_sha, "video_id": video_id,
        "day_key": "day05", "request_id": request_id,
    })["request"]
    duration = float(status["grant_expires_at"]) - float(status["grant_started_at"])
    if status["status"] != "approved" or status["window_index"] != 2 or not 1199 <= duration <= 1201:
        raise RuntimeError("20-minute approval grant invalid")
    print({"request_id": request_id, "status": status["status"],
           "window_index": status["window_index"], "duration_seconds": round(duration),
           "teacher_view": approved.stdout.strip()})


if __name__ == "__main__":
    main()
