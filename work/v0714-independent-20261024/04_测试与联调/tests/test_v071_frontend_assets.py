# -*- coding: utf-8 -*-
"""前端资源结构检查（v0.7.1 学习复盘面板）。

和 v0.6.0 那份一致：只做「接线检查」，不做像素级回归。
保证复盘面板的脚本、样式、接口路径、会话头都真的接上了：

- index.html 引入了 core/review.js 与 p2.js，且加载顺序不会让 app.js 找不到模型
- styles.css 有 v0.7.1 学习复盘面板的起止区块，并且有成套 .p2- 选择器
- p2.js 打的是四个复盘接口，且带会话头（否则真实环境 401）
- core/review.js 能被 node --test 直接 require
"""

import re
from pathlib import Path
from tests._layout import client_root

ROOT = client_root() / "web_ui_probe"

REVIEW_ENDPOINTS = (
    "/api/v06/review/wrong-book",
    "/api/v06/review/weak-points",
    "/api/v06/review/calendar",
    "/api/v06/review/score-trend",
)


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def test_review_scripts_are_loaded_in_right_order():
    html = read("index.html")
    for name in ("core/review.js", "p2.js", "p1.js", "app.js"):
        assert name in html, name + " 未引入"
    # 模型必须先于 app.js 可用；p2.js 是 p1.js 之后的增量面板
    assert html.index("core/review.js") < html.index("app.js"), "core/review.js 必须在 app.js 之前"
    assert html.index("p1.js") < html.index("p2.js"), "p2.js 必须在 p1.js 之后"


def test_review_panel_block_is_delimited_in_css():
    css = read("styles.css")
    begin = re.search(r"v0\.7\.1\s*学习复盘面板\s*begin", css)
    end = re.search(r"v0\.7\.1\s*学习复盘面板\s*end", css)
    assert begin, "styles.css 缺少 v0.7.1 学习复盘面板 begin 注释"
    assert end, "styles.css 缺少 v0.7.1 学习复盘面板 end 注释"
    assert begin.start() < end.start(), "begin 注释必须在 end 注释之前"


def test_review_panel_has_enough_p2_selectors():
    css = read("styles.css")
    selectors = set(re.findall(r"\.p2-[A-Za-z0-9_-]+", css))
    assert len(selectors) >= 8, "复盘面板样式过少（%d 条）: %s" % (len(selectors), sorted(selectors))
    # 四块面板各自的主容器至少要在，避免只写了几个 pill 就交差
    for anchor in (".p2-panel", ".p2-tabs", ".p2-list"):
        assert anchor in css, anchor + " 缺少样式"


def test_p2_calls_all_four_review_endpoints():
    js = read("p2.js")
    for route in REVIEW_ENDPOINTS:
        assert route in js, route + " 未接入"


def test_p2_sends_session_header():
    js = read("p2.js")
    assert "X-StudyCheck-Session" in js, "缺少会话头，真实环境会 401"


def test_review_core_is_requireable():
    js = (ROOT / "core" / "review.js").read_text(encoding="utf-8")
    assert "module.exports" in js, "core/review.js 必须能被 node 直接 require"
    for name in ("wrongBookModel", "weakPointModel", "calendarModel", "scoreTrendModel", "formatMinutes"):
        assert name in js, name + " 未实现"


def test_old_scripts_are_not_removed():
    """加新脚本时不能顺手把旧脚本删掉，否则老面板直接白屏。"""
    html = read("index.html")
    for name in ("p1.js", "v06.js", "core/theme.js", "core/grade.js", "core/profile.js"):
        assert name in html, name + " 被误删"
