# -*- coding: utf-8 -*-
"""知识库「历代问题 + 反思」驱动回访测试（2026-11-20）。

来源：`D:\\Dev\\AI-KB\\20_项目\\StudyCheck\\`
  - `23_踩坑.md` PIT-001~039
  - `29_全量问题集.md` A~G 组
  - `31_测试资产地图.md` 三、已知「假绿」陷阱

和已有 `test_historical_pitfalls.py`（守 PIT-001~018 的运行期行为）不同，
本文件守的是**反思类的结构防线**——那些"不报错但悄悄错"的坑：

  * PIT-032 CSS 变量未定义 → 圆角归零
  * PIT-033 资源戳只改一半 → 新旧脚本混版
  * PIT-037 单个资源漏戳 → 学生端永久用旧缓存
  * PIT-038 给被 mock 的函数加参数 → 位置传参炸替身 / 自评半路丢失
  * PIT-039 grid 空态无子节点 → 文字挤成窄柱
  * 反思「假绿」：测试名说走降级，实际粘在开发机状态
  * 反思「契约单边」：白名单有字段，客户端不写
  * 反思「写死日期/ID」：断言 DOM id 只扫 HTML 不扫 JS

原则：只读文件 + 轻量运行，不依赖 Codex / 网络 / GUI，秒级完成。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "03_前端" / "web_ui_probe"
TESTS = ROOT / "04_测试与联调" / "tests"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# PIT-032 / 反思「用变量不等于变量存在」
# ---------------------------------------------------------------------------
def test_pit032_every_css_var_used_in_layout_has_a_definition():
    """布局段里 var(--x) 的 x 必须在样式表里有定义。

    CSS 自定义属性未定义时 var() 是计算期失效，属性回落初始值
    （border-radius→0），不报错、不进控制台，只能静态扫描。
    """
    css = _read(WEB / "styles.css")
    start = css.find(".layout-v13")
    assert start >= 0, "找不到 .layout-v13 作用域"
    end_marker = "/* ---- 9."
    end = css.find(end_marker, start)
    segment = css[start:end if end > 0 else len(css)]
    used = set(re.findall(r"var\((--[\w-]+)", segment))
    defined = set(re.findall(r"(--[\w-]+)\s*:", css))
    missing = sorted(used - defined)
    assert not missing, f"布局段用了未定义的 CSS 变量：{missing}"


def test_pit032_original_radius_values_are_preserved():
    """圆角必须保持原值 18/20px，不能用"差不多"的新值等于改设计。"""
    css = _read(WEB / "styles.css")
    assert re.search(r"--card-radius\s*:\s*18px", css), "卡片圆角不再是 18px"
    assert re.search(r"--panel-radius\s*:\s*20px", css), "面板圆角不再是 20px"


# ---------------------------------------------------------------------------
# PIT-033 / PIT-037 / 反思「静态资源清单要覆盖全部」
# ---------------------------------------------------------------------------
def _asset_refs(html: str) -> dict[str, str]:
    """返回 {资源名: 版本戳}，无戳的资源值为空串。"""
    refs: dict[str, str] = {}
    for name, stamp in re.findall(r'(?:src|href)="([^"?]+)\?v=([^"]+)"', html):
        refs[name] = stamp
    for match in re.findall(r'(?:src|href)="([^"]+)"', html):
        if match.startswith(("http", "#", "data:")) or "?" in match:
            continue
        if match.endswith((".js", ".css")):
            refs.setdefault(match, "")  # 没带 ?v= 的记为空串
    return refs


def test_pit037_no_local_js_or_css_is_missing_a_version_stamp():
    """本轮 pomodoro.js 漏戳（PIT-037）：所有本地 JS/CSS 都必须带 ?v=。

    漏戳的那一个会永久命中浏览器缓存，功能改了却不生效，且无报错。
    """
    html = _read(WEB / "index.html")
    refs = _asset_refs(html)
    missing = [name for name, stamp in refs.items() if not stamp]
    assert not missing, f"这些本地资源没有版本戳：{missing}"


def test_pit033_all_asset_stamps_share_one_release_value():
    """整组换戳：不能出现"新 CSS 配旧 JS"的混版。"""
    html = _read(WEB / "index.html")
    refs = {k: v for k, v in _asset_refs(html).items() if v}
    values = set(refs.values())
    assert len(values) == 1, f"版本戳不统一：{sorted(values)}"
    assert re.fullmatch(r"\d{8}-v\d{3}", values.pop()), "版本戳格式不是 YYYYMMDD-vNNN"


def test_release_stamp_constant_matches_html():
    """测试常量与 index.html 必须同一次改完，否则测试守的是旧版本。"""
    html = _read(WEB / "index.html")
    test_file = _read(ROOT / "04_测试与联调" / "tests" / "test_v072_frontend_assets.py")
    m = re.search(r'RELEASE_STAMP\s*=\s*"([^"]+)"', test_file)
    assert m, "找不到 RELEASE_STAMP 常量"
    refs = {v for v in _asset_refs(html).values() if v}
    assert refs == {m.group(1)}, f"HTML 戳 {refs} 与测试常量 {m.group(1)} 不一致"


def test_pit037_changed_pomodoro_is_in_the_protected_stamp_list():
    """改过的 pomodoro.js 必须进 EXPECTED_STAMPS，否则下次漏戳测试照样绿。"""
    test_file = _read(ROOT / "04_测试与联调" / "tests" / "test_v072_frontend_assets.py")
    assert '"pomodoro.js"' in test_file, "pomodoro.js 不在换戳保护清单里"


# ---------------------------------------------------------------------------
# PIT-038 / 反思「给会被 mock 的函数加参数」
# ---------------------------------------------------------------------------
def test_pit038_self_check_job_passes_arguments_by_keyword():
    """自查任务入口必须用关键字传参，新增参数才不会炸掉外部替身。"""
    src = _read(ROOT / "03_前端" / "web_desktop_app.py")
    m = re.search(r"result\s*=\s*actions\.run_self_check\(([^)]*)\)", src, re.S)
    assert m, "找不到 run_self_check 调用点"
    call = m.group(1)
    for kw in ("progress_callback=", "video_id=", "video_ids=", "self_assessment="):
        assert kw in call, f"run_self_check 未用关键字传 {kw}（位置传参会炸 monkeypatch 替身）"


def test_pit038_self_assessment_is_persisted_into_result():
    """学生写的自评必须进入 result，不能收了参数却丢在半路。"""
    src = _read(ROOT / "03_前端" / "web_desktop" / "actions.py")
    assert "student_self_assessment" in src, "自评没有写进自查结果"
    # 后端上传载荷必须带这个字段，否则老师端读不到
    store = _read(ROOT / "03_前端" / "storage" / "report_store.py")
    assert "student_self_assessment" in store, "上传载荷不带自评字段"


# ---------------------------------------------------------------------------
# PIT-039 / 反思「grid 空态没有那些子节点」
# ---------------------------------------------------------------------------
def test_pit039_empty_history_row_overrides_grid_columns():
    """今日记录的空态 li 没有 <time>，必须单列，否则挤成 55px 窄柱。"""
    css = _read(WEB / "styles.css")
    assert re.search(
        r"\.focus-history\s+li\.muted\s*\{[^}]*grid-template-columns\s*:\s*1fr",
        css,
        re.S,
    ), "空态历史行没有覆盖三列网格模板"


# ---------------------------------------------------------------------------
# 反思「假绿」：测试不能粘在开发机状态
# ---------------------------------------------------------------------------
def test_reflection_codex_is_masked_in_integration_conftest():
    """04 套件的 conftest 必须屏蔽两层 Codex 探测（PIT-024）。"""
    conftest = TESTS / "conftest.py"
    assert conftest.exists(), "04 套件缺 conftest，真 MD 导入会等 300s 超时"
    src = _read(conftest)
    assert src.count("find_codex_command") >= 2, "只屏蔽了一层 Codex 探测"


def test_reflection_dependency_guard_exists():
    """依赖缺失要红在"环境"而不是被吞成 skip（反思"假绿"）。"""
    src = _read(ROOT / "03_前端" / "tests" / "test_historical_pitfalls.py")
    assert "test_client_runtime_dependencies_are_importable" in src


# ---------------------------------------------------------------------------
# 反思「断言与代码自相矛盾 / 写死日期」：静态哨兵
# ---------------------------------------------------------------------------
def test_reflection_plan_window_is_dynamic_not_hardcoded():
    """G11/G16 的正向哨兵：计划窗口起点必须动态算，不能写死某一天。

    这两个坑当年都是"周四跑必红"——测试写死 `2026-11-08` 或 `today+1 天 +
    weekend_ok=False`，过了那天（或换个工作日）用例就挂。修复方式是动态取
    窗口之后的第一个周日。本测试守的是**别把修复改回去**：
      - PLAN_START 必须由 today 推导（不能是固定日期字符串）；
      - fill_sunday 的目标日必须是 >= 窗口末尾的周日（不能用固定日期）。
    """
    src = _read(TESTS / "test_v0913_plan_client.py")
    # 计划起点：动态推导，不能写死
    m = re.search(r"PLAN_START\s*=\s*([^\n]+)", src)
    assert m, "找不到 PLAN_START 定义"
    assert "today" in m.group(1), f"PLAN_START 被写死了：{m.group(1)}"
    # 周日求解：必须是函数动态算，代码里不能出现写死的旧日期字面量
    assert "_sunday_after_plan_window" in src, "fill_sunday 的目标日不再是动态求解"
    code = re.sub(r'"""[\s\S]*?"""', "", src)  # 去掉 docstring（历史坑说明写在里面）
    code = "\n".join(line.split("#", 1)[0] for line in code.splitlines())
    assert '"2026-11-08"' not in code, "写死的旧周日又回到代码里了（G16 复活）"


def test_reflection_dom_id_assertions_scan_js_too():
    """前端契约的 id 断言必须同时扫 app.js（G8），否则运行时 id 被误判缺失。"""
    src = _read(TESTS / "test_v072_frontend_assets.py")
    combined = src + _read(ROOT / "03_前端" / "tests" / "test_http_route_contract.py")
    assert re.search(r"app\.js", combined), "契约测试没有扫描 app.js 里的运行时 id"


# ---------------------------------------------------------------------------
# 反思「契约单边实现」：白名单字段两端都要有
# ---------------------------------------------------------------------------
def test_reflection_progress_marker_contract_is_bilateral():
    """marker 的 day_key/card_title/marked_at 两端都要实现（PIT-022）。"""
    client = _read(ROOT / "03_前端" / "storage" / "report_store.py")
    assert "card_title" in client, "客户端 marker 缺 card_title"
    backend = _read(ROOT / "02_后端" / "homework_web" / "dashboard" / "progress.py")
    for field in ("day_key", "card_title", "marked_at"):
        assert field in backend, f"后端进度契约缺 {field}"


def test_reflection_submission_columns_include_withdrawal_fields():
    """撤销三列必须在客户端表结构里（PIT-023）。

    这三列是客户端 `submission_store.SUBMISSION_COLUMNS` 的一部分——
    整行 INSERT OR REPLACE 时缺键就写 NULL，撤销留痕会消失。
    """
    src = _read(ROOT / "03_前端" / "storage" / "submission_store.py")
    for col in ("withdrawn_at", "withdrawn_reason", "previous_cloud_status"):
        assert col in src, f"撤销列 {col} 不在 SUBMISSION_COLUMNS 里"
