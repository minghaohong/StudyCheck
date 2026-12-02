"""回归：论文导入一次即显示正文。

现场 bug：前端导入流程里 add → update 写正文，但渲染时用了 add 的旧快照
（正文为空），导致正文框空白、需要刷新或二次导入才显示。

修复：前端改为接住 update 返回的 papers（含正文）。本测试锁两件事：
  1) 后端契约：update 写正文后再次 list，正文确实在；HTTP 层返回 papers；
  2) 前端源码：导入分支从 update 的返回值取 papers，而不是 add 的旧快照。

只碰论文板块自己的隔离数据，不影响其他板块测试。
"""
from __future__ import annotations

import base64
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def test_thesis_import_body_visible_after_one_import() -> None:
    checks = []
    def check(name: str, cond: bool) -> None:
        checks.append((name, cond))
        print(f"  {'PASS' if cond else 'FAIL'}  {name}")

    # ---- 隔离数据目录，避免污染真实 user_data ----
    tmp = tempfile.mkdtemp(prefix="sc-thesis-import-")
    os.environ["STUDYCHECK_USER_DATA_DIR"] = tmp

    from services import thesis_service as ts

    print("=== A. import-file 解析文本内容 ===")
    sample = (
        "# 运算放大器的负反馈\n"
        "摘要：本文讨论运算放大器负反馈电路的基本原理。\n"
        "引言：负反馈能稳定放大倍数、减小非线性失真。\n"
        "正文：深度负反馈条件下，闭环增益主要由反馈网络决定。\n"
        "结论：合理引入负反馈可显著改善放大器性能。\n"
    )
    b64 = base64.b64encode(sample.encode("utf-8")).decode("ascii")
    parsed = ts.import_from_file("测试论文.md", b64)
    check("解析出标题", parsed.get("title") == "运算放大器的负反馈")
    check("解析出正文", "负反馈" in parsed.get("body", ""))
    check("字数统计正确", parsed.get("char_count") == len(sample.strip()))

    print("=== B. add → update(写正文) → 数据层与 HTTP 契约都含正文 ===")
    paper = ts.add_paper(parsed["title"], "模拟电子技术", "")
    new_id = paper["id"]
    before = next(p for p in ts.list_papers() if p["id"] == new_id)
    check("add 之后正文为空（复现旧快照状态）", before["body"] == "")

    updated = ts.update_paper(new_id, {"body": parsed["body"]})
    check("update 返回的 paper 正文已写入", updated["body"] == parsed["body"])
    listed = next(p for p in ts.list_papers() if p["id"] == new_id)
    check("再次 list 正文仍在（一次导入即可读到）", listed["body"] == parsed["body"])

    # HTTP 层把业务层结果包成 {"paper":..., "papers": list_papers()}，
    # 这正是前端 post('update') 拿到的 result，也是本次修复要接住的数据。
    app_py = (Path(__file__).resolve().parents[1] / "web_desktop_app.py").read_text(encoding="utf-8")
    check(
        "HTTP update 分支返回 papers（含正文的最新快照）",
        '"paper": paper, "papers": thesis_service.list_papers()' in app_py,
    )

    print("=== C. 前端源码：导入分支取 update 的返回值，不再用 add 旧快照 ===")
    js_path = Path(__file__).resolve().parents[1] / "web_ui_probe" / "thesis.js"
    js = js_path.read_text(encoding="utf-8")
    check("存在 var updated = await post('update'...", "var updated = await post('update'" in js)
    check("papers 取自 updated.papers", "updated && updated.papers" in js)
    check("不再直接 papers = added.papers", "papers = added.papers || papers;" not in js)

    failed = [n for n, ok in checks if not ok]
    assert not failed, f"失败项：{failed}"
    print(f"\n总计: {len(checks)} 项全部通过")
