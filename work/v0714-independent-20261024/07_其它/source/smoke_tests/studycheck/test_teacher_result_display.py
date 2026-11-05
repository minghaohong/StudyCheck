from desktop.student_view import format_teacher_result
from pathlib import Path


def test_final_teacher_score_is_prominent():
    result = format_teacher_result({
        "teacher_status": "approved", "final_score": 88.8,
        "teacher_score": 92, "score": 84, "ai_weight_percent": 40,
        "teacher_reviewer": "廖一涵",
    })
    assert result["status"] == "88.8 分"
    assert "教师评分 92.0 分" in result["detail"]
    assert "AI 初评 84.0 分" in result["detail"]
    assert "评价教师：廖一涵" in result["meta"]


def test_teacher_only_score_explains_ai_is_ignored():
    result = format_teacher_result({
        "teacher_status": "approved", "final_score": 93,
        "teacher_score": 93, "score": 20, "ai_weight_percent": 0,
    })
    assert result["status"] == "93.0 分"
    assert "不参考 AI 初评" in result["detail"]
    assert "教师 100%" in result["meta"]


def test_returned_and_pending_are_not_shown_as_approved():
    assert format_teacher_result({"teacher_status": "returned"})["status"] == "已退回"
    assert format_teacher_result({"teacher_status": "none"})["status"] == "待教师评分"


def test_student_view_silently_refreshes_teacher_score_every_minute():
    source = (Path(__file__).parents[2] / "debug" / "desktop" / "student_view.py").read_text(encoding="utf-8")
    assert "_refresh_remote_status(silent=True)" in source
    assert "app.after(60_000, _schedule_teacher_score_refresh)" in source
