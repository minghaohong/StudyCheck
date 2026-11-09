from __future__ import annotations

import json
from pathlib import Path

from services import codex_service
from services import codex_result_parser as rp


def main() -> int:
    normalized_schema = Path(codex_service.path_context.SCHEMAS_DIR) / "codex_review_normalized.schema.json"
    schema = json.loads(normalized_schema.read_text(encoding="utf-8"))
    assert "status" in schema["properties"]
    assert "technical_error" in schema["properties"]
    assert "input_snapshot_id" in schema["required"]
    # ---- v2: 字段缺失安全降级 ----
    n = rp.normalize_review_result_v2({})
    assert n["schema_version"] == "1.0"
    assert n["status"] == "failed"
    assert n["score"] == 0.0
    assert n["max_score"] == 100.0
    assert n["technical_error"] is None
    assert n["retryable"] is False
    assert n["rule_version"] == ""
    assert n["input_snapshot_id"] == ""

    # ---- v2: status 推导 ----
    n = rp.normalize_review_result_v2({"passed": True, "summary": "ok"})
    assert n["status"] == "passed"
    assert n["score"] == 100.0
    n = rp.normalize_review_result_v2({"passed": True, "warnings": ["注意"]})
    assert n["status"] == "warning"
    n = rp.normalize_review_result_v2({"passed": False, "issues": ["缺文件"]})
    assert n["status"] == "failed"
    n = rp.normalize_review_result_v2({"passed": False, "needs_human_review": True})
    assert n["status"] == "needs_manual_review"
    te = {"code": "network_timeout", "message": "m", "retryable": True}
    n = rp.normalize_review_result_v2({"passed": True, "score": 99}, technical_error=te, retryable=True)
    assert n["status"] == "error"
    assert n["technical_error"] == te
    assert n["retryable"] is True

    # ---- v2: 分数钳制 0 <= score <= max_score ----
    assert rp.normalize_review_result_v2({"passed": True, "score": 999, "max_score": 100})["score"] == 100.0
    assert rp.normalize_review_result_v2({"passed": False, "score": -5})["score"] == 0.0
    n = rp.normalize_review_result_v2({"passed": True, "score": 50, "max_score": 60})
    assert n["score"] == 50.0 and n["max_score"] == 60.0
    assert rp.normalize_review_result_v2({"passed": True, "score": "abc"})["score"] == 100.0
    assert rp.normalize_review_result_v2({"passed": True, "score": 60, "max_score": -1})["max_score"] == 100.0

    # ---- v2: 旧字段保留 + 自由文本不能直接成为正式评分 ----
    n = rp.normalize_review_result_v2(
        {"passed": True, "grade": "B", "score": "86", "grade_reason": "证据基本完整", "issues": "x", "suggestions": None}
    )
    assert n["grade"] == "B"
    assert n["score"] == 86.0
    assert n["issues"] == ["x"]
    assert n["suggestions"] == []
    n = rp.normalize_review_result_v2({"passed": False, "grade": "A", "score": 100})
    assert n["status"] == "failed"  # 自由文本等级不覆盖技术判定

    # ---- 旧 normalize 输出被 v2 兼容（同一输入旧字段一致）----
    old = rp.normalize_review_result({"passed": True, "score": 88})
    v2 = rp.normalize_review_result_v2({"passed": True, "score": 88})
    assert old["score"] == v2["score"]
    assert old["passed"] == v2["passed"]
    assert old["grade"] == v2["grade"]

    # ---- rule_version / input_snapshot_id 透传 ----
    n = rp.normalize_review_result_v2(
        {"passed": True}, rule_version="course-rule-v1", input_snapshot_id="submission-001"
    )
    assert n["rule_version"] == "course-rule-v1"
    assert n["input_snapshot_id"] == "submission-001"

    print(json.dumps({"ok": True, "parser": "codex_result_v2"}, ensure_ascii=False))
    return 0


def test_codex_result_v2() -> None:
    assert main() == 0
