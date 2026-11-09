from __future__ import annotations

import json

from services import codex_service


def main() -> int:
    fenced = '```json\n{"passed": true, "summary": "OK", "issues": []}\n```'
    parsed = codex_service.parse_json_result(fenced)
    assert parsed["passed"] is True
    assert parsed["summary"] == "OK"

    noisy = '模型输出如下：\n{"passed": false, "issues": "缺少文件", "warnings": "文件名为统一格式", "suggestions": null, "evidence": ["日志"]}\n结束'
    parsed = codex_service.parse_json_result(noisy)
    normalized = codex_service.normalize_review_result(parsed)
    assert normalized["passed"] is False
    assert normalized["issues"] == ["缺少文件"]
    assert normalized["warnings"] == ["文件名为统一格式"]
    graded = codex_service.normalize_review_result(
        {
            "passed": True,
            "grade": "B",
            "score": "86",
            "grade_reason": "证据基本完整，但总结深度不足。",
            "summary": "通过",
        }
    )
    assert graded["grade"] == "B"
    assert graded["score"] == 86.0
    assert "总结" in graded["grade_reason"]
    assert normalized["suggestions"] == []
    assert normalized["evidence"] == ["日志"]

    multi = '第一段 {"passed": true, "summary": "first"} 第二段 {"passed": false, "summary": "second"}'
    parsed = codex_service.parse_json_result(multi)
    assert parsed["summary"] == "first"

    try:
        codex_service.parse_json_result("[1, 2, 3]")
    except json.JSONDecodeError:
        pass
    else:
        raise AssertionError("非 object JSON 应该抛出 JSONDecodeError")

    failed = codex_service.failure_result(
        "401 unauthorized",
        1,
        1.25,
        ["codex", "exec", "--output-last-message", "out.json", "-"],
    )
    assert failed["passed"] is False
    assert "API" in failed["summary"] or "身份验证" in failed["summary"]
    assert failed["duration_seconds"] == 1.25

    print(json.dumps({"ok": True, "parser": "codex_result_parser"}, ensure_ascii=False))
    return 0


def test_codex_parser() -> None:
    assert main() == 0


if __name__ == "__main__":
    raise SystemExit(main())
