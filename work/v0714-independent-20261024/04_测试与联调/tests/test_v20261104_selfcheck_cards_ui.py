"""自查范围从「原生多选」改成「逐卡复选框」（2026-11-04）。

原实现是 `<select multiple>`：学生必须按住 Ctrl 才能多选，实际使用里几乎没人知道，
反馈里也提到「不知道可以选多张」。现在改成逐卡复选框，每张卡显示
卡号、标题、作业与自查状态，并显示「已选 N / 共 M 张」。

select 保留为数据源（所有提交条件与自查逻辑都读 selectedOptions），
这里用源码契约测试钉住「控件换了、数据链路没换」。
"""

from __future__ import annotations

from pathlib import Path

CLIENT_ROOT = Path(__file__).resolve().parents[2] / "03_前端"
INDEX = CLIENT_ROOT / "web_ui_probe" / "index.html"
APP_JS = CLIENT_ROOT / "web_ui_probe" / "app.js"
STYLES = CLIENT_ROOT / "web_ui_probe" / "styles.css"


def test_card_container_and_counter_exist_in_markup() -> None:
    html = INDEX.read_text(encoding="utf-8")

    assert 'id="selfCheckCards"' in html
    assert 'id="selfCheckCardsCount"' in html
    assert 'id="selfCheckSelectAll"' in html
    assert 'id="selfCheckClearAll"' in html
    # select 仍是数据源，且默认隐藏（不能再让学生去按 Ctrl）
    assert 'id="selfCheckVideoSelect"' in html
    assert "hidden" in html[html.index('id="selfCheckVideoSelect"') - 60:html.index('id="selfCheckVideoSelect"') + 60]


def test_cards_are_rendered_from_course_items_with_status() -> None:
    script = APP_JS.read_text(encoding="utf-8")

    assert "function renderSelfCheckVideos" in script
    assert 'input type="checkbox"' in script
    assert "selfCheckCardStatusText" in script
    assert "尚未保存作业" in script
    assert "答案已修改，需重查" in script
    assert "已选 ${picked} / ${total} 张" in script


def test_checkbox_changes_write_back_to_the_select() -> None:
    script = APP_JS.read_text(encoding="utf-8")

    # 勾选必须同步回 option.selected，否则提交条件与自查读到的还是空
    assert "option.selected = input.checked" in script
    assert "selectedOptions" in script
    # 全选 / 清空也要走同一条同步路径
    assert "function syncSelfCheckSelectionFromSelect" in script
    assert "#selfCheckSelectAll" in script
    assert "#selfCheckClearAll" in script


def test_cards_have_visible_styling() -> None:
    styles = STYLES.read_text(encoding="utf-8")
    for selector in (".selfcheck-cards", ".selfcheck-card", ".selfcheck-card-state[data-state=\"checked\"]"):
        assert selector in styles, f"缺少样式：{selector}"
