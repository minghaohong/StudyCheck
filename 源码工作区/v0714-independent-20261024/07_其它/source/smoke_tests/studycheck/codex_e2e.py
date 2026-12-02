from __future__ import annotations

import json
from pathlib import Path

from storage import submission_store
from desktop.result_controller import ResultController
from workflows import submit_review


def _fields(student_id: str) -> dict[str, str]:
    return {
        "student_name": "测试学生",
        "student_id": student_id,
        "class_name": "测试班",
        "school_name": "测试学校",
        "assignment_name": "隔离冒烟作业",
        "learning_day_label": "第1天",
        "learning_day_key": "day01",
    }


def main(isolated_runtime: Path) -> int:
    # 初始化隔离 DB schema（isolated_runtime 已把 runtime_context.DB_PATH 指向隔离路径，但未建表）
    from workflows import runtime_context

    submission_store.init_db(
        runtime_context.DB_PATH,
        lambda: runtime_context.DB_PATH.parent.mkdir(parents=True, exist_ok=True),
    )

    review = isolated_runtime / "hw"
    review.mkdir()
    (review / "answers.md").write_text("1+1=2\n", encoding="utf-8")

    cases = [
        (
            "sub-passed",
            {
                "passed": True,
                "status": "passed",
                "grade": "A",
                "score": 95,
                "max_score": 100,
                "summary": "作业基本符合要求",
                "issues": [],
                "warnings": [],
                "suggestions": [],
                "evidence": [],
                "engine": "codex",
                "duration_seconds": 3.0,
                "return_code": 0,
                "rule_version": "abc12345",
                "input_snapshot_id": "snap-passed-001",
            },
            "passed",
            "self_check_passed",
        ),
        (
            "sub-failed",
            {
                "passed": False,
                "status": "failed",
                "grade": "D",
                "score": 60,
                "max_score": 100,
                "summary": "缺少必交文件",
                "issues": ["缺少 05_submit/正式提交文件"],
                "warnings": [],
                "suggestions": ["补齐文件后重试"],
                "evidence": ["文件清单不含 docx"],
                "engine": "codex",
                "duration_seconds": 3.0,
                "return_code": 0,
                "rule_version": "abc12345",
                "input_snapshot_id": "snap-failed-001",
            },
            "failed",
            "self_check_failed",
        ),
        (
            "sub-manual",
            {
                "passed": False,
                "status": "needs_manual_review",
                "grade": "",
                "score": 0,
                "max_score": 100,
                "summary": "自动审核连续失败，请老师人工复核",
                "issues": ["自动审核工具连续 3 次未能返回有效结果，已转人工复核。"],
                "warnings": [],
                "suggestions": ["提交截图和源文件，等待老师确认"],
                "evidence": [],
                "engine": "codex",
                "duration_seconds": 9.0,
                "return_code": 1,
                "rule_version": "abc12345",
                "input_snapshot_id": "snap-manual-001",
            },
            "warning",
            "self_check_review_needed",
        ),
        (
            "sub-error",
            {
                "passed": False,
                "status": "error",
                "grade": "",
                "score": 0,
                "max_score": 100,
                "summary": "Codex 审核超时",
                "issues": ["审核超过 10 分钟仍未完成。"],
                "warnings": [],
                "suggestions": ["缩小作业目录后重试"],
                "evidence": [],
                "engine": "codex",
                "duration_seconds": 600.0,
                "return_code": None,
                "technical_error": {"code": "network_timeout", "message": "超时", "retryable": True},
                "retryable": True,
                "rule_version": "abc12345",
                "input_snapshot_id": "snap-error-001",
            },
            "error",
            "self_check_error",
        ),
    ]

    for submission_id, result, expected_upload_status, expected_submission_status in cases:
        outputs = submit_review.save_review_outputs(submission_id, _fields(submission_id), result, review)
        assert outputs["report_path"].exists(), submission_id
        payload = json.loads(Path(outputs["upload_json_path"]).read_text(encoding="utf-8"))
        assert payload["schema_version"] == "1.0", submission_id
        entry = payload["results"][0]
        assert entry["status"] == expected_upload_status, (submission_id, entry["status"])
        assert entry["student_id"] == submission_id, submission_id
        assert 0.0 <= entry["score"] <= entry["max_score"], submission_id
        if expected_upload_status == "warning" and result["status"] == "needs_manual_review":
            assert any("人工复核" in issue["message"] for issue in entry["issues"]), submission_id
        self_check = entry["extra"]["self_check"]
        assert self_check["rule_version"] == "abc12345", submission_id
        assert self_check["input_snapshot_id"] == f"snap-{submission_id.split('-')[1]}-001", (
            submission_id,
            self_check["input_snapshot_id"],
        )
        # 脱敏：上传 payload 不允许携带原始输出 / 命令 / 绝对路径 / token
        text = json.dumps(payload, ensure_ascii=False)
        for sensitive in ("raw_output", "codex_command", "api_key", "C:\\", "D:\\"):
            assert sensitive not in text, (submission_id, sensitive)

        row, _ = submit_review.save_local_submission(
            submission_id, _fields(submission_id), result, review, review, outputs["upload_json_path"]
        )
        assert row["status"] == expected_submission_status, (submission_id, row["status"])
        display_lines = ResultController.format_local_result_row(object(), 1, row)
        display_text = "\n".join(display_lines)
        if result["status"] == "error":
            assert "Codex 自查：未形成结论" in display_text
            assert "作业没有被判定为不合格" in display_text
        elif result["status"] == "needs_manual_review":
            assert "Codex 自查：待人工复核" in display_text
            assert "不自动判定通过或不通过" in display_text
        elif result["status"] == "passed":
            assert "Codex 自查：通过" in display_text
        elif result["status"] == "failed":
            assert "Codex 自查：未通过" in display_text

    print(json.dumps({"ok": True, "e2e_cases": len(cases)}, ensure_ascii=False))
    return 0


def test_codex_e2e(isolated_runtime: Path) -> None:
    assert main(isolated_runtime) == 0
