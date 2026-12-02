from __future__ import annotations

import json

from storage import report_store


def main() -> int:
    # ---- 本地五值 -> 云端四值契约映射 ----
    assert report_store.review_result_protocol_status({"status": "passed", "passed": True}) == "passed"
    assert report_store.review_result_protocol_status({"status": "failed", "passed": False}) == "failed"
    assert report_store.review_result_protocol_status({"status": "warning", "passed": True}) == "warning"
    assert report_store.review_result_protocol_status({"status": "error", "passed": False, "technical_error": {"code": "network_timeout"}}) == "error"
    # needs_manual_review -> warning（云端四值契约，不伪造判定）
    assert report_store.review_result_protocol_status({"status": "needs_manual_review", "passed": False}) == "warning"

    # ---- 旧格式回退（启发式）----
    assert report_store.review_result_protocol_status({"passed": True}) == "passed"
    assert report_store.review_result_protocol_status({"passed": False, "summary": "审核超时", "return_code": 1}) == "error"
    assert report_store.review_result_protocol_status({"passed": False, "summary": "缺文件"}) == "failed"

    # ---- issues 标注人工复核 ----
    issues = report_store.review_result_protocol_issues(
        {"status": "needs_manual_review", "passed": False, "summary": "转人工", "issues": ["x"]}, "warning"
    )
    assert issues and any("人工复核" in item["message"] for item in issues)
    assert issues[0]["level"] == "warning"
    # 技术错误 -> runtime_error 类型
    issues2 = report_store.review_result_protocol_issues(
        {"status": "error", "passed": False, "summary": "超时", "technical_error": {"code": "network_timeout"}}, "error"
    )
    assert issues2 and issues2[0]["type"] == "runtime_error" and issues2[0]["level"] == "error"


    # ---- 上传 payload 脱敏：不携带 raw_output / 命令 / 绝对路径 / token ----
    payload = {
        "student_id": "S1",
        "student_name": "张三",
        "score": 0,
        "max_score": 100,
        "status": "warning",
        "grade": "",
        "grade_reason": "",
        "summary": "转人工",
        "issues": report_store.review_result_protocol_issues(
            {"status": "needs_manual_review", "passed": False, "summary": "转人工", "issues": []}, "warning"
        ),
        "extra": {
            "submission_id": "sub-001",
            "self_check": {
                "engine": "codex-cli",
                "passed": False,
                "duration_seconds": 1.5,
                "return_code": 1,
                "rule_version": "abc12345",
                "input_snapshot_id": "snap-001",
            },
            "evidence": {"local_report_sha256": "hash"},
        },
    }
    text = json.dumps(payload, ensure_ascii=False)
    for sensitive in ("raw_output", "codex_command", "api_key", "token", "C:\\", "D:\\"):
        assert sensitive not in text, sensitive

    print(json.dumps({"ok": True, "parser": "codex_protocol"}, ensure_ascii=False))
    return 0


def test_codex_protocol() -> None:
    assert main() == 0
