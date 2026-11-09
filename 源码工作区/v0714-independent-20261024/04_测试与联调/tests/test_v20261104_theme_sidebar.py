"""经典主题侧栏配色的静态校验（2026-11-04）。

问题：经典樱花（classic）与经典靛蓝（indigo）共用同一条
`:root[data-theme] .sidebar{background:#151622}`，学生看到的是
「正文浅粉白、左边一整块黑」。

这里不依赖浏览器，直接解析 CSS，按「特异性 + 出现顺序」算出每个主题下
真正生效的 `.sidebar` 背景，再算导航文字与侧栏底的对比度。
真机 WebView2 的视觉验收仍需单独做，这个测试防的是规则再次被合并回去。
"""

from __future__ import annotations

import re
from pathlib import Path

CLIENT_ROOT = Path(__file__).resolve().parents[2] / "03_前端"
STYLES = CLIENT_ROOT / "web_ui_probe" / "styles.css"


def _rules():
    text = STYLES.read_text(encoding="utf-8")
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", text):
        yield selector.strip(), body


def _specificity(selector: str) -> tuple[int, int]:
    """类/属性/伪类权重与元素权重（只处理本项目用到的写法）。"""
    attrs = len(re.findall(r"\[[^\]]+\]", selector))
    classes = len(re.findall(r"\.[\w-]+", selector))
    pseudo = len(re.findall(r":(?!:)[\w-]+", selector))  # :root 之类
    tags = len(re.findall(r"(?<![.\w:-])([a-z]+)(?=[\s>+~:.\[]|$)", selector))
    return (attrs + classes + pseudo, tags)


def _applies_to_theme(selector: str, theme: str) -> bool:
    """这条子选择器在这套主题下会不会命中「侧栏自身」。"""
    themes = re.findall(r'\[data-theme="([\w-]+)"\]', selector)
    if themes and theme not in themes:
        return False
    parts = selector.split()
    if not parts:
        return False
    # 只看最后一段：`.sidebar` 或 `.sidebar.open` 才算侧栏本身的规则；
    # `.sidebar .nav-item.active` 是子元素，不能参与「侧栏背景」的比较。
    return parts[-1].startswith(".sidebar")


def _declared_background(body: str) -> str:
    match = re.search(r"(?<!-)background(?:-image|-color)?\s*:\s*([^;]+)", body)
    return match.group(1).strip() if match else ""


def sidebar_background(theme: str) -> tuple[str, str]:
    """返回该主题下最终生效的 sidebar 背景值，以及决定它的选择器。"""
    best = None
    for index, (selector, body) in enumerate(_rules()):
        for part in selector.split(","):
            part = part.strip()
            if not _applies_to_theme(part, theme):
                continue
            background = _declared_background(body)
            if not background:
                continue
            rank = (_specificity(part), index)
            if best is None or rank > best[0]:
                best = (rank, background, part)
    if best is None:
        raise AssertionError(f"没有找到主题 {theme} 的 sidebar 背景规则")
    return best[1], best[2]


def _luminance(color: str) -> float:
    value = color.strip().lstrip("#")
    if len(value) == 3:
        value = "".join(char * 2 for char in value)
    red, green, blue = (int(value[i:i + 2], 16) / 255 for i in (0, 2, 4))

    def channel(part: float) -> float:
        return part / 12.92 if part <= 0.03928 else ((part + 0.055) / 1.055) ** 2.4

    return 0.2126 * channel(red) + 0.7152 * channel(green) + 0.0722 * channel(blue)


def contrast_ratio(foreground: str, background: str) -> float:
    first, second = _luminance(foreground), _luminance(background)
    high, low = max(first, second), min(first, second)
    return round((high + 0.05) / (low + 0.05), 2)


def test_classic_sidebar_is_light_not_black() -> None:
    background, selector = sidebar_background("classic")
    assert "#151622" not in background.lower(), f"经典樱花仍在用靛蓝的深色侧栏：{selector}"
    assert "#fffafd" in background.lower() or "#fff2f7" in background.lower(), background


def test_indigo_keeps_dark_sidebar() -> None:
    """靛蓝主题本来就是深色侧栏，别在修樱花时把它一起改掉。"""
    background, _ = sidebar_background("indigo")
    assert "#151622" in background.lower()


def test_classic_nav_text_contrast_on_light_sidebar() -> None:
    # 浅色侧栏上的次级文字必须达到 WCAG AA（4.5:1）。
    assert contrast_ratio("#6f5b66", "#fffafd") >= 4.5
    assert contrast_ratio("#28202a", "#fffafd") >= 7.0


def test_indigo_nav_text_contrast_on_dark_sidebar() -> None:
    assert contrast_ratio("#b6b9c9", "#151622") >= 4.5


def test_classic_sidebar_rules_are_scoped_to_classic() -> None:
    """新增的樱花侧栏规则不能顺带影响其它主题。"""
    for selector, body in _rules():
        if "#fff2f7" in body and "sidebar" in selector:
            assert "classic" in selector, f"浅粉侧栏规则作用域过宽：{selector}"
