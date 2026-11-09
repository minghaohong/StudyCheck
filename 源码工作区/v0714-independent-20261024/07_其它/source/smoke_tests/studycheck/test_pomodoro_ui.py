from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
UI = ROOT / "debug" / "web_ui_probe"


def test_focus_studio_is_loaded_without_external_runtime_dependency():
    html = (UI / "index.html").read_text(encoding="utf-8")
    assert 'id="focusStudioTitle"' in html
    assert 'src="pomodoro.js"' in html
    assert html.index('src="pomodoro.js"') < html.index('src="app.js')
    assert "cdn" not in html.lower()


def test_timer_uses_absolute_deadline_and_persists_locally():
    script = (UI / "pomodoro.js").read_text(encoding="utf-8")
    assert "endsAt" in script
    assert "Date.now()" in script
    assert "localStorage" in script
    assert "studycheck-pomodoro-state-v1" in script
    assert "studycheck-pomodoro-history-v1" in script


def test_timer_is_not_a_homework_submission_gate():
    script = (UI / "pomodoro.js").read_text(encoding="utf-8")
    assert "/api/self-check" not in script
    assert "/api/homework" not in script
    assert "/api/submit" not in script


def test_enhanced_features_and_appearance_controls_exist():
    html = (UI / "index.html").read_text(encoding="utf-8")
    script = (UI / "pomodoro.js").read_text(encoding="utf-8")
    styles = (UI / "styles.css").read_text(encoding="utf-8")
    for marker in ("focusAutoStart", "focusSound", "focusNotify", "focusHistory", "focusCycleDots"):
        assert f'id="{marker}"' in html
    for marker in ("uiFontSize", "data-density", "data-layout", "Notification", "AudioContext"):
        assert marker in script
    assert ".focus-studio" in styles
    assert 'data-density="compact"' in styles
    assert 'data-layout="focus"' in styles
