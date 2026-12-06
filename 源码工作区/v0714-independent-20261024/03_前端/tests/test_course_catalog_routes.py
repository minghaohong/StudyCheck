"""课程册一期路由契约测试（静态，不启动服务、不 import web_desktop_app）。

钉死 9 条新路由 + 1 条收藏切换路由：do_GET / do_POST 里必须注册、POST
路由必须排在兜底 404 之前；app.js 必须真的调用它们；index.html 必须有
课程册与存储管理两个 article；main() 启动时必须顺带清过期回收站。
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB_APP = ROOT / "web_desktop_app.py"
APP_JS = ROOT / "web_ui_probe" / "app.js"
INDEX_HTML = ROOT / "web_ui_probe" / "index.html"
STYLES_CSS = ROOT / "web_ui_probe" / "styles.css"
SERVICE = ROOT / "services" / "course_catalog.py"

GET_ROUTES = (
    "/api/catalog/",
    "/api/catalog/storage/",
)
# 前缀路由：GET /api/catalog/<course_key>/（详情）。
GET_PREFIX = "/api/catalog/"
POST_ROUTES = (
    "/api/catalog/delete-batch",
    "/api/catalog/cleanup-residue",
    "/api/catalog/trash/empty",
    "/api/catalog/trash/restore",
)
# 前缀路由：POST /api/catalog/<course_key>/delete-videos、
# /delete-videos/dry-run、/favorite。
POST_SUFFIXES = ("/delete-videos", "/delete-videos/dry-run", "/favorite")


def _handler_methods() -> dict[str, str]:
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


def test_service_module_exists_with_public_api():
    assert SERVICE.is_file(), "services/course_catalog.py 不存在"
    src = SERVICE.read_text(encoding="utf-8")
    for name in (
        "build_catalog",
        "SELECT_LIMIT",
        "split_shelves",
        "course_detail",
        "delete_course_videos",
        "delete_batch",
        "cleanup_residue",
        "storage_overview",
        "trash_list",
        "empty_trash",
        "restore_trash",
        "prune_expired_trash",
        "TRASH_RETENTION_DAYS",
    ):
        assert name in src, f"course_catalog.py 里找不到 {name}"
    assert "TRASH_RETENTION_DAYS = 7" in src, "回收站保留期必须是 7 天"


def test_catalog_get_routes_registered():
    methods = _handler_methods()
    get_src = methods["do_GET"]
    for route in GET_ROUTES:
        assert f'"{route}"' in get_src, f"do_GET 里没有注册 {route}"
    assert f'startswith("{GET_PREFIX}")' in get_src, "do_GET 里没有 /api/catalog/<key>/ 前缀分支"


def test_catalog_post_routes_registered_before_fallback():
    methods = _handler_methods()
    post_src = methods["do_POST"]
    fallback = post_src.find('if route != "/api/task/import"')
    assert fallback >= 0, 'do_POST 里找不到兜底 404 行 if route != "/api/task/import"'
    for route in POST_ROUTES:
        pos = post_src.find(f'if route == "{route}"')
        assert pos >= 0, f"do_POST 里找不到 {route} 的 if 分支"
        assert pos < fallback, f"{route} 的 if 位于兜底 404 之后，请求会被拦截"
    for suffix in POST_SUFFIXES:
        assert f'"{suffix}"' in post_src, f"do_POST 里没有处理 {suffix} 后缀的分支"
        pos = post_src.find(f'"{suffix}"')
        assert pos < fallback, f"{suffix} 的分支位于兜底 404 之后"


def test_frontend_calls_catalog_routes():
    js = APP_JS.read_text(encoding="utf-8")
    for route in ("/api/catalog/", "/api/catalog/storage/"):
        assert route in js, f"app.js 没有调用 {route}"
    for snippet in ("/delete-videos", "/delete-videos/dry-run", "/delete-batch",
                    "/cleanup-residue", "/trash/empty", "/trash/restore", "/favorite"):
        assert snippet in js, f"app.js 没有调用含 {snippet} 的课程册接口"
    for name in ("catalogBookCover", "catalogSelectBook", "catalogDeselectBook",
                 "catalogOpenNotes", "catalogStartHomework"):
        assert name in js, f"app.js 里没有书本式课程册函数 {name}"


def test_index_has_catalog_and_storage_panels():
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert 'id="catalogPanel"' in html, "index.html 里没有课程册 article（catalogPanel）"
    assert 'id="storagePanel"' in html, "index.html 里没有存储管理 article（storagePanel）"
    assert "课程册" in html, "课程册页标题缺失"
    assert 'id="catalogList"' in html, "课程册列表容器缺失"
    assert 'id="myShelf"' in html, "书架容器缺失（我的书架）"
    assert 'id="libraryShelf"' in html, "书库容器缺失"
    assert 'id="storageRanking"' in html, "存储排行容器缺失"


def test_styles_has_catalog_rules():
    css = STYLES_CSS.read_text(encoding="utf-8")
    assert ".book-shelf" in css, "styles.css 里没有书架样式"
    assert ".book-cover" in css, "styles.css 里没有书封面样式"
    assert ".book-open" in css, "styles.css 里没有打开的书（两页）样式"


def test_startup_prunes_expired_trash():
    src = WEB_APP.read_text(encoding="utf-8")
    assert "prune_expired_trash" in src, "main() 启动时没有顺带清理过期回收站"
    main_match = re.search(r"def main\(\) -> None:.*", src, re.S)
    assert main_match, "找不到 web_desktop_app.main()"
    assert "prune_expired_trash" in main_match.group(0), "prune_expired_trash 不在 main() 里"


def test_catalog_list_payload_carries_selection_counts():
    src = WEB_APP.read_text(encoding="utf-8")
    for key in ('"selected_count": catalog["selected_count"]',
                '"select_limit": catalog["select_limit"]'):
        assert key in src, f"_catalog_list_payload 里没有透传 {key}"
