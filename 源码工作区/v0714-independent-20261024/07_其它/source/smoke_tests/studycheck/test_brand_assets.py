from pathlib import Path

from PIL import Image, ImageChops


ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "debug" / "system" / "assets"


def test_all_active_brand_assets_use_the_20261012_logo() -> None:
    master = Image.open(ASSETS / "app_icon_source.png").convert("RGB")
    assert master.size == (1024, 1024)
    assert Image.open(ASSETS / "app_icon_24.png").size == (24, 24)
    assert Image.open(ASSETS / "app_icon.ico").size == (256, 256)
    assert Image.open(ROOT / "debug" / "installer" / "wizard_small.bmp").size == (55, 55)
    assert Image.open(ROOT / "debug" / "installer" / "wizard_large.bmp").size == (164, 314)

    desktop_web = Image.open(ROOT / "debug" / "web_ui_probe" / "assets" / "studycheck-logo.png").convert("RGB")
    assert ImageChops.difference(master, desktop_web).getbbox() is None

    server_logo = Image.open(ROOT / "cloud_services" / "homework_web" / "static" / "img" / "studycheck-logo.png").convert("RGB")
    expected_server_logo = master.resize((256, 256), Image.Resampling.LANCZOS)
    assert ImageChops.difference(expected_server_logo, server_logo).getbbox() is None

    source_note = (ASSETS / "ICON_SOURCE.md").read_text(encoding="utf-8")
    assert "E7091EEE407D59CF19427ACA3A464357359346E192EB8C305D7BA62AA478E251" in source_note


def test_student_teacher_and_test_backends_reference_the_shared_logo() -> None:
    student = (ROOT / "debug" / "web_ui_probe" / "index.html").read_text(encoding="utf-8")
    teacher = (ROOT / "cloud_services" / "homework_web" / "templates" / "base.html").read_text(encoding="utf-8")
    ops = (ROOT / "cloud_services" / "homework_web" / "templates" / "collab_console" / "base.html").read_text(encoding="utf-8")
    assert student.count("assets/studycheck-logo.png") == 2
    assert teacher.count("img/studycheck-logo.png") == 3
    assert "img/favicon.ico" in teacher
    assert "img/studycheck-logo.png" in ops
    assert "img/favicon.ico" in ops
    assert '<span class="app-brand__mark">S</span>' not in teacher
