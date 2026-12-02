"""One controlled production receiver smoke record using the real V10 day-05 card.

This is a QA transport test, NOT a claim that a student watched the video or passed
Codex self-check. With --verify-quarantine it deliberately claims passed/88 and
asserts the server downgrades it to teacher review.
"""

from __future__ import annotations

import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path


CLIENT = Path(__file__).resolve().parents[1] / "03_前端"
sys.path.insert(0, str(CLIENT))

from learning import md_parser  # noqa: E402
from workflows import cloud_submit, runtime_context  # noqa: E402


SOURCE = Path(
    r"D:\微信\xwechat_files\wxid_goxd63pe66mv32_3c00\msg\file\2026-10"
    r"\Codex课程完整实施手册_V10_4周64小时_2026-10-23(4).md"
)


def main() -> None:
    verify_quarantine = "--verify-quarantine" in sys.argv
    card = next(
        item for item in md_parser.analyze_markdown_structure(SOURCE)["archive_cards"]
        if item.get("day_key") == "day05" and item.get("card_id") == "L083"
    )
    config = runtime_context.load_config()
    if not config.backend_base_url or not config.backend_api_token:
        raise RuntimeError("正式接收器地址或凭证未配置")
    unique = uuid.uuid4().hex[:12]
    submission_id = f"qa-day05-{unique}"
    payload = {
        "upload_id": submission_id,
        "source": "studycheck-qa-transport-smoke",
        "schema_version": "1.0",
        "batch": {
            "batch_id": "QA-V10-day05",
            "class_name": "仅限联测",
            "school_name": "StudyCheck联测学校",
            "assignment_name": f"V10 第5天 L083 联测：{card.get('title') or '课程卡'}"[:120],
            "assignment_id": "QA-V10-DAY05-L083",
            "learning_day_key": "day05",
            "learning_day_label": "第 5 天",
            "learning_day_index": 5,
            "learning_total_days": 24,
            "is_final_learning_day": False,
            "checked_at": datetime.now(timezone.utc).isoformat(),
        },
        "results": [{
            "student_id": "QA-PUBLIC-DAY05-20261024" if verify_quarantine else "QA-DAY05-20261024",
            "student_name": "StudyCheck联测机器人",
            "score": 88 if verify_quarantine else 0,
            "max_score": 100,
            "status": "passed" if verify_quarantine else "needs_manual_review",
            "summary": "仅测试服务器强制教师确认；未观看、未作答、未运行自查，88分是故意伪造的测试值。" if verify_quarantine else "仅测试正式接收器与教师端收件；未观看、未作答、未运行自查，请勿作为学生成绩。",
            "issues": [],
            "extra": {
                "submission_id": submission_id,
                "submission_version": 1,
                "school_name": "StudyCheck联测学校",
                "video_url": card["urls"][0],
                "learning_day_key": "day05",
                "qa_only": True,
                "qa_notice": "传输冒烟，不代表实际学习完成",
            },
        }],
    }
    result = cloud_submit.post_review_results_json(
        config.backend_base_url.rstrip("/") + "/api/review-results",
        payload,
        "studycheck-public-v086" if verify_quarantine else config.backend_api_token,
    )
    print({"upload_id": submission_id, "ok": result.get("ok"), "result": result})
    if not result.get("ok"):
        raise SystemExit(1)
    if verify_quarantine:
        import urllib.request
        with urllib.request.urlopen(urllib.request.Request(
            config.backend_base_url.rstrip("/") + "/api/submissions/" + submission_id,
            headers={"Authorization": "Bearer studycheck-public-v086"},
        ), timeout=15) as response:
            status = json.load(response)["submission"]["status"]
        print({"server_status": status, "ai_claim": "passed/88", "teacher_confirmation_required": status == "needs_manual_review"})
        if status != "needs_manual_review":
            raise SystemExit(2)


if __name__ == "__main__":
    main()
