from pathlib import Path


def test_web_reminder_is_human_readable_not_raw_json():
    app_js = Path(__file__).parents[2] / "debug" / "web_ui_probe" / "app.js"
    source = app_js.read_text(encoding="utf-8")
    assert "formatReminderResult(result)" in source
    assert "showInfo('今日提交提醒',JSON.stringify" not in source
    assert "当前没有缺交项" in source


def test_all_student_web_requests_have_a_timeout_guard():
    app_js = Path(__file__).parents[2] / "debug" / "web_ui_probe" / "app.js"
    source = app_js.read_text(encoding="utf-8")
    assert "async function fetchWithTimeout" in source
    assert "controller.abort()" in source
    assert "操作等待超时" in source
    assert source.count("fetch(") == 1  # only window.fetch inside fetchWithTimeout
