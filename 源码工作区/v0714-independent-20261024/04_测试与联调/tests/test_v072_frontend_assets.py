# -*- coding: utf-8 -*-
"""前端资源结构检查（v0.7.2 分数口径归一）。

只做「接线检查」，不做像素级回归：
- index.html 引入了 core/score.js，且排在 app.js 之前（否则 scoreMetaSection
  拿不到模型，成绩行会直接不显示）
- core/score.js 能被 node --test 直接 require，且导出两个纯函数
- app.js 的「AI初评」走 score_percent 优先的模型，不再直接打印原始分
"""

from pathlib import Path
from tests._layout import client_root

ROOT = client_root() / "web_ui_probe"


def test_score_core_is_loaded_before_app():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    assert "core/score.js" in html, "core/score.js 未引入"
    assert html.index("core/score.js") < html.index("app.js"), "core/score.js 必须在 app.js 之前"


def test_score_core_is_requireable_and_exports_models():
    js = (ROOT / "core" / "score.js").read_text(encoding="utf-8")
    assert "module.exports" in js, "core/score.js 必须能被 node 直接 require"
    for name in ("aiScoreModel", "displayScoreModel", "scoreMetaModel", "score_percent"):
        assert name in js, name + " 缺失"


def test_app_uses_shared_score_model():
    app_js = (ROOT / "app.js").read_text(encoding="utf-8")
    # 结果列表的成绩行
    assert "scoreMetaSection" in app_js, "app.js 未接入统一分数展示模型"
    # 反馈岛的单个分数
    assert "displayScoreOf" in app_js, "反馈岛未接入统一单值模型"
    assert "StudyCheckCore.score" in app_js, "app.js 未使用 core/score.js"
    # 旧的"直接打印原始分"写法必须已经消失
    assert "AI初评：${escapeHtml(row.score" not in app_js, "app.js 仍在用原始分当 AI 初评"
    # 旧的混量纲回落链必须已经消失
    assert "final_score ?? latest.teacher_score" not in app_js, "反馈岛仍在用混量纲回落链"
    assert "final_score ?? row.teacher_score" not in app_js, "反馈消息仍在用混量纲回落链"


# ---------------------------------------------------------------------------
# 缓存刷新参数（防止「改了文件但忘了 bump 版本号」）
# ---------------------------------------------------------------------------

import re  # noqa: E402

RELEASE_STAMP = "20261120-v016"
# 2026-10-23 缓存戳统一（Lead 决策）：index.html 中所有本地资源（CSS/JS）的
# ?v= 统一为 RELEASE_STAMP，避免主题修复轮留下的 `20261023-theme-fix`
# 与旧版 `YYYYMMDD-vNNN` 混用。
# 2026-11-04 升版：本轮改动 app.js / styles.css / index.html（主题侧栏拆分、
# 逐卡自查复选框、syncPill、失败诊断弹框），不升戳学生浏览器会继续用旧缓存
# 的 JS/CSS 混版运行；此前 10-30 只 bump 了 app.js 系未同步本测试，一并统一。
# 2026-11-20 升版 0.12.0：本轮改了 styles.css（首页/顶栏布局重排）与 app.js
# （Codex 状态条、更新弹窗），index.html 结构也动了。必须整组一起换戳，否则
# 只换 CSS 不换 JS 会出现「新布局配旧脚本」，页签切换直接错位。
# 2026-11-20 v014：页脚版本行新增「联系管理员」入口（内嵌微信二维码），
# 顶栏「更多」同步加同名入口，styles.css 追加 .contact-* 规则。CSS 变了就必须
# 换戳，否则运行中的客户端会继续用缓存里的旧样式（新弹窗没有版式）。
# 2026-11-20 v016：本轮把老版本 0.3.2 的番茄完成提醒搬进 pomodoro.js，
# 之前它没带 ?v=，浏览器缓存里的旧文件不会更新，新提醒卡就不出现。
# 这里把它纳入换戳保护，避免下次再漏。
EXPECTED_STAMPS = {
    "app.js": RELEASE_STAMP,
    "styles.css": RELEASE_STAMP,
    "v06.js": RELEASE_STAMP,
    "p2.js": RELEASE_STAMP,
    "core/score.js": RELEASE_STAMP,
    "pomodoro.js": RELEASE_STAMP,
}


def _stamps(html: str) -> dict[str, str]:
    """抽出 index.html 里每个本地资源的 ?v= 参数。"""
    found: dict[str, str] = {}
    for name, stamp in re.findall(r'(?:src|href)="([^"?]+)\?v=([^"]+)"', html):
        found[name] = stamp
    return found


def test_changed_assets_carry_current_release_stamp():
    """本轮真正改过的文件必须带当前版本号。

    这是防「半更新客户端」的第二道闸：浏览器把旧 app.js / v06.js / p2.js
    留在缓存里，会出现旧 v06 把「补做次数已用完」渲染成「已过期」、
    旧 p2 不同步「已掌握」、旧 app 按原始分算成绩——混版运行极难排查。
    """
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    stamps = _stamps(html)
    for asset, expected in EXPECTED_STAMPS.items():
        assert asset in stamps, f"{asset} 没有带缓存刷新参数"
        assert stamps[asset] == expected, (
            f"{asset} 的版本参数是 {stamps[asset]}，应为 {expected}"
        )


def test_all_asset_stamps_are_well_formed():
    """统一格式 `YYYYMMDD-vNNN`（如 ``20261023-v013``），避免手写出 `v72` / `072`
    这类拼写漂移；主题修复轮曾用语义标签 ``20261023-theme-fix``，已按约定改回编号式。
    """
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    stamps = _stamps(html)
    assert stamps, "index.html 里没有抽到任何版本参数"
    for asset, stamp in stamps.items():
        assert re.fullmatch(r"\d{8}-v\d{3}", stamp), f"{asset} 的版本参数格式不对：{stamp}"
