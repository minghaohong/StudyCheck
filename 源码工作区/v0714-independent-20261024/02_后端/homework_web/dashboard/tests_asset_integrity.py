# -*- coding: utf-8 -*-
"""交付完整性：模板/静态/路由的引用必须都指到真实存在的东西。

历史教训（`23_踩坑.md` 的「缺文件」这一类，反复出现过四次）：

* 11-09 14:55 源码树缺 `web_ui_probe/app.js` → 作业弹窗/导入/自查/提交**全失效**；
* 11-09 14:20 源码树缺 `day_submit_store.py` / `file_locator.py` → 一 import 就
  ImportError；
* 11-09 14:20 receiver 缺 `student_profile_store.py`；
* 11-09 22:30 目录中文化改名后 Git 跟踪错位（2305 删除 + 2268 未跟踪）。

这几次的共同点是：**代码本身没错，是"引用的东西不在了"**，而 Python 与 Django
模板都不会在启动时报这个错——模板缺 extends 目标只会在学生点开页面时才炸，
静态文件缺了页面只是"变丑"，`{% url %}` 写错名只在那个链接被点时 500。

所以这里把三类引用一次性钉死，跑在一次 `manage.py test` 里：
1. 每个模板都能被 Django 模板引擎编译（未知 tag/filter、语法错立刻暴露）；
2. `{% extends %}` / `{% include %}` 的目标模板真实存在；
3. `{% static %}` 的静态文件能被 staticfiles finders 找到；
4. `{% url 'x' %}` 的路由名在 URLconf 里注册过。
"""

from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles import finders
from django.template import TemplateSyntaxError
from django.template.loader import get_template
from django.test import SimpleTestCase
from django.urls import get_resolver

BASE_DIR = Path(settings.BASE_DIR)
# 只查本仓库的模板。Django 自带的 admin/forms 模板住在 site-packages 里，
# 它们的 `{% include django/forms/widgets/attrs.html %}` 走的是框架自己的
# 加载器，不属于"我们的交付是否完整"这条命题。
TEMPLATE_DIRS = [
    Path(app.path) / "templates"
    for app in __import__("django.apps", fromlist=["apps"]).apps.get_app_configs()
    if Path(app.path).resolve().is_relative_to(BASE_DIR.resolve())
]
TEMPLATE_DIRS.insert(0, BASE_DIR / "templates")

_EXTENDS_INCLUDE_RE = re.compile(r"""\{%\s*(extends|include)\s+["']([^"']+)["']""")
_STATIC_RE = re.compile(r"""\{%\s*static\s+["']([^"']+)["']""")
_URL_RE = re.compile(r"""\{%\s*url\s+["']([^"']+)["']""")


def _iter_templates():
    for root in TEMPLATE_DIRS:
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*.html")):
            yield path


def _registered_url_names() -> set[str]:
    """URLconf 里注册过的名字（递归进 include，兼容命名空间写法 `ns:name`）。"""
    names: set[str] = set()

    def walk(patterns, namespace: str = "") -> None:
        for pattern in patterns:
            name = getattr(pattern, "name", None)
            if name:
                names.add(name)
                names.add(f"{namespace}:{name}" if namespace else name)
            sub = getattr(pattern, "url_patterns", None)
            if sub is not None:
                child_ns = getattr(pattern, "namespace", "") or namespace
                walk(sub, child_ns)

    resolver = get_resolver()
    walk(resolver.url_patterns)
    return names


class TemplateReferenceIntegrityTests(SimpleTestCase):
    """一条用例覆盖 47 个模板，失败信息带文件与行号，能直接定位。"""

    def test_every_template_compiles(self):
        problems = []
        for path in _iter_templates():
            relative = path.relative_to(BASE_DIR / "templates") if str(path).startswith(str(BASE_DIR / "templates")) else path.name
            if "app:" in str(relative):  # pragma: no cover - 占位，避免误解析
                continue
            template_name = self._template_name(path)
            try:
                get_template(template_name)
            except TemplateSyntaxError as exc:
                problems.append(f"{template_name}: 语法错误 {exc}")
            except Exception as exc:  # noqa: BLE001 - 缺文件也走这里
                problems.append(f"{template_name}: {type(exc).__name__} {exc}")
        self.assertEqual(problems, [], "以下模板无法编译：\n" + "\n".join(problems))

    def test_extends_and_include_targets_exist(self):
        problems = []
        for path in _iter_templates():
            text = path.read_text(encoding="utf-8", errors="replace")
            for match in _EXTENDS_INCLUDE_RE.finditer(text):
                kind, target = match.group(1), match.group(2)
                try:
                    get_template(target)
                except Exception as exc:  # noqa: BLE001
                    line = text[: match.start()].count("\n") + 1
                    snippet = "{% " + kind + " " + target + " %}"
                    problems.append(f"{path.name}:{line}  {snippet} -> {type(exc).__name__}")
        self.assertEqual(problems, [], "以下模板引用不存在：\n" + "\n".join(problems))

    def test_static_references_resolve(self):
        problems = []
        for path in _iter_templates():
            text = path.read_text(encoding="utf-8", errors="replace")
            for match in _STATIC_RE.finditer(text):
                asset = match.group(1)
                if finders.find(asset) is None:
                    line = text[: match.start()].count("\n") + 1
                    problems.append(f"{path.name}:{line}  static '{asset}' 找不到")
        self.assertEqual(problems, [], "以下静态资源不存在：\n" + "\n".join(problems))

    def test_url_names_are_registered(self):
        registered = _registered_url_names()
        problems = []
        for path in _iter_templates():
            text = path.read_text(encoding="utf-8", errors="replace")
            for match in _URL_RE.finditer(text):
                name = match.group(1)
                if name not in registered:
                    line = text[: match.start()].count("\n") + 1
                    problems.append(f"{path.name}:{line}  url '{name}' 未在 URLconf 注册")
        self.assertEqual(problems, [], "以下路由名不存在：\n" + "\n".join(problems))

    @staticmethod
    def _template_name(path: Path) -> str:
        for root in TEMPLATE_DIRS:
            if root.is_dir() and str(path).startswith(str(root)):
                return path.relative_to(root).as_posix()
        return path.name
