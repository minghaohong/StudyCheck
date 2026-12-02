"""前端 /api 路由与后端 HTTP method 的契约回归护栏。

背景（2026-11-11）：``web_ui_probe/app.js`` 曾从 exe 恢复成残缺版，之后又出现
「前端用 POST 调用、后端把实现只写在 ``do_GET``」的 method 错配——POST 请求落到
``do_POST`` 末尾的兜底 404「不支持的操作」。本用例不启动服务、不执行 JS，直接对
**当前工作区的真实源码**做静态契约检查：

1. 从 app.js 正则提取前端调用的所有 /api 路由，按 method 分成 POST / GET；
2. 用 ast 切出 ``StudyCheckHandler.do_GET`` / ``do_POST`` 的方法体源码段，再正则
   提取其中出现的 /api 字面量，作为「该 method 下已注册的路由」；
3. 断言前端每个路由都能在对应 method 下被精确或前缀覆盖；
4. 钉死本次 P0 的 3 条路由必须 ``do_GET`` / ``do_POST`` 都注册；
5. 钉死这 3 条路由的 ``if`` 必须排在 ``do_POST`` 兜底 404 之前。

以后 app.js 再被替换/恢复，或有人把新路由误加到兜底之后，测试会立刻变红，
并在失败信息里直接列出「前端用了但后端该 method 下没有」的具体路由。
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

# 本文件固定在 <项目根>/tests/ 下，parent.parent 即项目根，不依赖运行时 cwd。
ROOT = Path(__file__).resolve().parent.parent
APP_JS = ROOT / "web_ui_probe" / "app.js"
WEB_APP = ROOT / "web_desktop_app.py"

# 前端发起 /api 请求的包装函数：
#   api() / fetch() / fetchWithTimeout() —— method 取自第二个参数 options，没写即 GET；
#   startJob() —— 内部固定 api(path, {method:'POST'}) + pollJob，一律 POST。
# 引号支持 ' " `；模板串里的 ${...} 与查询串 ?... 由 _normalize 裁掉。
# 长函数名放在 fetch 之前，避免交替分支先命中短的 fetch 再回溯。
_CALL_RE = re.compile(
    r"\b(api|fetchWithTimeout|fetch|startJob)\s*\(\s*(['\"`])(/api/[^'\"`]*)\2"
)
_METHOD_POST_RE = re.compile(r"method\s*:\s*['\"]POST['\"]", re.IGNORECASE)
_ROUTE_STR_RE = re.compile(r"['\"](/api/[^'\"]*)['\"]")

# 本次 P0：前端用 POST 调、后端曾只写在 do_GET 的三条路由。
P0_ROUTES = (
    "/api/v06/profile/export",
    "/api/homework/attachment",
    "/api/homework/attachment/delete",
)

# 少数无法静态精确匹配的前端路由可登记在此，value 必须写明理由。
# 当前为空：``/api/jobs/`` 这类拼接路径（pollJob 的 ``/api/jobs/${jobId}``，jobId
# 运行时才有）已被后端 do_GET 的 ``route.startswith('/api/jobs/')`` 前缀覆盖，
# ``/api/plan/``、``/api/schedule/`` 同理，因此无需任何豁免。若以后出现真正无法
# 静态表达的路由，必须在此写明理由，否则覆盖断言会直接把它报成「缺失」。
ROUTE_WHITELIST: dict[str, str] = {}


def _normalize(raw: str) -> str:
    """把前端路径字面量裁成可比较的静态前缀：去掉模板插值与查询串。

    ``/api/jobs/${jobId}``        -> ``/api/jobs/``
    ``/api/homework?item_id=${x}`` -> ``/api/homework``
    """
    return raw.split("${", 1)[0].split("?", 1)[0]


def _frontend_routes() -> tuple[set[str], set[str]]:
    js = APP_JS.read_text(encoding="utf-8")
    matches = list(_CALL_RE.finditer(js))
    post: set[str] = set()
    get: set[str] = set()
    for index, match in enumerate(matches):
        fn, path = match.group(1), _normalize(match.group(3))
        next_start = matches[index + 1].start() if index + 1 < len(matches) else len(js)
        # 只看当前调用自己这一小段（最多 400 字符，且到下一个 /api 调用为止），
        # 避免把后面其它调用的 method 误算进来；method 都紧跟在路径后的 options 开头。
        segment = js[match.start():min(match.start() + 400, next_start)]
        if fn == "startJob" or _METHOD_POST_RE.search(segment):
            post.add(path)
        else:
            get.add(path)
    return post, get


def _handler_methods() -> dict[str, str]:
    """用 ast 精确切出 do_GET / do_POST 的方法体源码段，比整文件 grep 更准。"""
    src = WEB_APP.read_text(encoding="utf-8")
    tree = ast.parse(src)
    handler = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "StudyCheckHandler"
    )
    lines = src.splitlines(keepends=True)
    return {
        node.name: "".join(lines[node.lineno - 1:node.end_lineno])
        for node in handler.body
        if isinstance(node, ast.FunctionDef) and node.name in {"do_GET", "do_POST"}
    }


def _backend_routes(method_src: str) -> set[str]:
    """方法体里出现的 /api 字面量即视为该 method 下已注册。

    覆盖 ``if route == "..."``、``route.startswith("...")``、``if route in {...}``
    集合字面量、以及兜底 ``if route != "..."`` 四种写法。已核对过这两个方法体内
    没有注释/日志等与路由无关的 /api 杂串。
    """
    return set(_ROUTE_STR_RE.findall(method_src))


def _covered(path: str, routes: set[str]) -> bool:
    if path in routes:
        return True
    # 后端用 route.startswith('/api/xxx/') 注册的前缀路由
    return any(route.endswith("/") and path.startswith(route) for route in routes)


def _missing(frontend: set[str], routes: set[str]) -> list[str]:
    return sorted(
        path
        for path in frontend
        if path not in ROUTE_WHITELIST and not _covered(path, routes)
    )


@pytest.fixture(scope="module")
def contract():
    frontend_post, frontend_get = _frontend_routes()
    methods = _handler_methods()
    assert "do_GET" in methods and "do_POST" in methods, (
        "web_desktop_app.py 里找不到 StudyCheckHandler.do_GET / do_POST 方法体"
    )
    get_src, post_src = methods["do_GET"], methods["do_POST"]
    return {
        "frontend_post": frontend_post,
        "frontend_get": frontend_get,
        "get_routes": _backend_routes(get_src),
        "post_routes": _backend_routes(post_src),
        "post_src": post_src,
    }


def test_extraction_sanity(contract):
    """防止 app.js 被清空 / 正则失效导致所有断言「空集恒真」——护栏自身的可信度。"""
    fp, fg = contract["frontend_post"], contract["frontend_get"]
    pr, gr = contract["post_routes"], contract["get_routes"]
    assert len(fp) >= 15, f"前端 POST 路由只提取到 {len(fp)} 条，提取逻辑可能失效"
    assert len(fg) >= 5, f"前端 GET 路由只提取到 {len(fg)} 条，提取逻辑可能失效"
    assert len(pr) >= 20 and len(gr) >= 10, "后端路由集合异常偏少，ast/正则可能失效"
    # 几个必然存在的锚点：app.js 若被换成残缺版，这里先红
    assert "/api/state" in fg, "连 /api/state 都没提取到，app.js 可能被换成残缺版"
    assert "/api/task/import" in fp
    assert "/api/v06/profile/export" in fp


def test_every_frontend_post_route_is_registered_in_do_POST(contract):
    fp, pr = contract["frontend_post"], contract["post_routes"]
    missing = _missing(fp, pr)
    assert not missing, (
        "以下路由前端用 POST 调用，但 do_POST 里没有注册（method 错配 / 只写在 do_GET）：\n  - "
        + "\n  - ".join(missing)
        + "\n\n后端 do_POST 已注册路由：\n  " + "\n  ".join(sorted(pr))
    )


def test_every_frontend_get_route_is_registered_in_do_GET(contract):
    fg, gr = contract["frontend_get"], contract["get_routes"]
    missing = _missing(fg, gr)
    assert not missing, (
        "以下路由前端用 GET 调用，但 do_GET 里没有注册：\n  - "
        + "\n  - ".join(missing)
        + "\n\n后端 do_GET 已注册路由：\n  " + "\n  ".join(sorted(gr))
    )


def test_p0_routes_registered_in_both_methods(contract):
    """本次 P0：这 3 条前端 POST 调用的路由，必须 do_GET 和 do_POST 都注册。"""
    gr, pr = contract["get_routes"], contract["post_routes"]
    for route in P0_ROUTES:
        assert route in gr, f"P0 路由 {route} 不在 do_GET 注册集合里"
        assert route in pr, (
            f"P0 路由 {route} 不在 do_POST 注册集合里（又会 404「不支持的操作」）"
        )


def test_p0_post_routes_are_before_fallback_404(contract):
    """新路由必须排在 do_POST 兜底 404 之前，否则永远不可达。"""
    post_src = contract["post_src"]
    fallback = post_src.find('if route != "/api/task/import"')
    assert fallback >= 0, 'do_POST 里找不到兜底 404 行 if route != "/api/task/import"'
    for route in P0_ROUTES:
        pos = post_src.find(f'if route == "{route}"')
        assert pos >= 0, f"do_POST 里找不到 {route} 的 if 分支"
        assert pos < fallback, (
            f"{route} 的 if 位于兜底 404 之后（pos={pos} >= fallback={fallback}），"
            "请求会被兜底拦截，永远返回「不支持的操作」"
        )


# ==== 内联脚本里的路由（2026-11-20） ====
# 「问题备注表」的调用写在 index.html 末尾的内联脚本里（不开新 js 文件是为了不碰
# app.js 的状态机），因此上面的 app.js 静态提取覆盖不到它。这里单独钉三条：
# 后端 do_POST 注册了、排在兜底 404 之前、前端 href 与后端常量是同一个地址。
CONTACT_ROUTE = "/api/open/contact-form"
INDEX_HTML = ROOT / "web_ui_probe" / "index.html"
ACTIONS_PY = ROOT / "web_desktop" / "actions.py"


def test_contact_form_route_registered_in_do_POST():
    post_src = _handler_methods()["do_POST"]
    fallback = post_src.find('if route != "/api/task/import"')
    pos = post_src.find(f'if route == "{CONTACT_ROUTE}"')
    assert pos >= 0, f"do_POST 里找不到 {CONTACT_ROUTE} 的 if 分支"
    assert fallback >= 0, 'do_POST 里找不到兜底 404 行 if route != "/api/task/import"'
    assert pos < fallback, f"{CONTACT_ROUTE} 排在兜底 404 之后，请求会被拦截"


def test_contact_form_called_from_inline_script():
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert f"'{CONTACT_ROUTE}'" in html, "index.html 内联脚本没有调用该接口"


def test_contact_form_url_is_single_sourced():
    html = INDEX_HTML.read_text(encoding="utf-8")
    actions = ACTIONS_PY.read_text(encoding="utf-8")
    match = re.search(r'CONTACT_FORM_URL\s*=\s*"([^"]+)"', actions)
    assert match, "actions.py 里找不到 CONTACT_FORM_URL 常量"
    assert match.group(1) in html, (
        f"后端常量 {match.group(1)} 没出现在 index.html 的 href 里——"
        "两处必须写同一个地址，否则学生点开的是旧表"
    )
