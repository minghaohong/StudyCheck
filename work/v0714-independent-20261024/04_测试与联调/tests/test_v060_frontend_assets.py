# -*- coding: utf-8 -*-
"""前端资源结构检查（v0.6.0）。

不是像素级回归，而是保证“主题与脚本接得上”：
- index.html 引入了三个核心模块与新 UI 脚本
- 两套 v0.4.8 经典主题在样式表里有完整定义
- 样式表里引用的本地图片都存在
"""

import re
from pathlib import Path
from tests._layout import backend_root, client_root

ROOT = client_root() / "web_ui_probe"


def test_core_scripts_are_loaded_before_app():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    for name in ("core/task-state.js", "core/diagnosis.js", "core/theme.js", "core/grade.js", "app.js", "v06.js"):
        assert name in html, name + " 未引入"
    assert html.index("core/theme.js") < html.index("core/grade.js") < html.index("app.js") < html.index("v06.js")


def test_legacy_themes_are_defined_in_css():
    css = (ROOT / "styles.css").read_text(encoding="utf-8")
    for key in ("classic", "indigo"):
        assert ':root[data-theme="%s"]' % key in css, key + " 主题缺少样式"
    # v0.4.8 的关键色值必须原样保留
    assert "--accent:#e66f9e" in css
    assert "--accent:#7259e8" in css


def test_theme_cards_exist_for_legacy_themes():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    assert 'data-theme="classic"' in html
    assert 'data-theme="indigo"' in html


def test_all_local_assets_referenced_by_css_exist():
    css = (ROOT / "styles.css").read_text(encoding="utf-8")
    referenced = set(re.findall(r'url\("(assets/[^"]+)"\)', css))
    assert referenced, "样式表没有引用任何本地资源，检查是否解析失败"
    missing = [item for item in referenced if not (ROOT / item).is_file()]
    assert not missing, "缺少图片资源: %s" % missing


def test_new_ui_sections_are_wired():
    js = (ROOT / "v06.js").read_text(encoding="utf-8")
    for anchor in ("提交追踪", "为什么不能提交", "待补做", "/api/v06/overview"):
        assert anchor in js, anchor + " 未实现"
    css = (ROOT / "styles.css").read_text(encoding="utf-8")
    assert ".v06-step" in css and ".v06-item" in css


def test_submission_center_and_grade_panels_are_wired():
    """P0：提交可靠性中心与成绩回流必须有前端入口和后端接口。"""
    js = (ROOT / "v06.js").read_text(encoding="utf-8")
    for anchor in ("提交可靠性中心", "成绩回流", "/api/v06/submission-center", "/api/v06/outbox/flush"):
        assert anchor in js, anchor + " 未接入"
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    assert "core/grade.js" in html
    grade_js = (ROOT / "core" / "grade.js").read_text(encoding="utf-8")
    for anchor in ("gradeModel", "queueModel", "receipt_no"):
        assert anchor in grade_js, anchor + " 缺失"
    css = (ROOT / "styles.css").read_text(encoding="utf-8")
    for anchor in (".v06-stats", ".v06-grade-grid", ".v06-receipt"):
        assert anchor in css, anchor + " 缺少样式"


def test_server_exposes_outbox_and_grade_endpoints():
    server = (ROOT.parent / "web_desktop_app.py").read_text(encoding="utf-8")
    for route in ("/api/v06/submission-center", "/api/v06/outbox/flush", "/api/v06/outbox/retry"):
        assert route in server, route + " 未注册"
    assert "start_outbox_worker" in server, "缺少后台自动补传线程"

    receiver = (backend_root() / "receiver" / "receiver_server.py").read_text(encoding="utf-8")
    assert "/api/v1/grade" in receiver
    assert "submission_receipt_no" in receiver
