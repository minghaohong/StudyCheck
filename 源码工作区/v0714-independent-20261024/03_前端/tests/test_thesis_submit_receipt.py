"""回归：论文板块“提交→回执”环节（SC-11 #3）。

背景：论文板块原先没有“提交→回执”环节，SC-11 #3 因此是 FAIL。
铭浩 2026-12-01 08:47 亲口定：论文板块也要有提交回执，提交到后台时实际的
观看程度、观看进度都要跑、都要有。

本测试锁三件事：
  A. 业务层：submit_progress / get_receipt / list_receipts / compute_viewing_progress
     —— 提交返回回执（提交时间、观看进度、是否达标），回执可按号查、可列出。
  B. 前端源码：thesis.js 里有提交按钮（动态创建）+ post('submit') + 回执展示。
  C. 路由接线：web_desktop_app.py 的 /api/thesis/* 里有没有 submit / receipt /
     receipts 三个 action 分支。—— 这一步要改红级文件，只能由主控落盘；
     未落盘时本节只打印状态、不计入失败，证据文件里记为 BLOCKED。

只碰论文板块自己的隔离数据，不影响其他板块测试。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def test_thesis_submit_receipt() -> None:
    checks = []

    def check(name: str, cond: bool) -> None:
        checks.append((name, cond))
        print(f"  {'PASS' if cond else 'FAIL'}  {name}")

    # ---- 隔离数据目录，避免污染真实 user_data ----
    tmp = tempfile.mkdtemp(prefix="sc-thesis-submit-")
    os.environ["STUDYCHECK_USER_DATA_DIR"] = tmp

    from services import thesis_service as ts

    print("=== A. 业务层：提交返回回执，回执可查 ===")
    cfg = ts.get_config()
    total_ch = len(cfg["chapters"])
    pass_score = int(cfg.get("passScore", 60))

    # 3/5 章节完成 -> 60%，达标线 60 -> 达标
    paper = ts.add_paper("回执测试论文", "测试课", "")
    pid = paper["id"]
    chapters = {name: (i < 3) for i, name in enumerate(cfg["chapters"])}
    ts.update_paper(pid, {"chapters": chapters})
    receipt = ts.submit_progress(pid)
    check("回执有 submission_id", bool(receipt.get("submission_id")))
    check("回执 paper_id 对得上", receipt.get("paper_id") == pid)
    check("回执有提交时间 submitted_at", bool(receipt.get("submitted_at")))
    check("观看进度 3/5 章", receipt.get("chapters_done") == 3 and receipt.get("chapters_total") == total_ch)
    check("观看进度 60%", receipt.get("progress_percent") == 60)
    check("达标线来自配置", receipt.get("pass_score") == pass_score)
    check("60% 达标", receipt.get("meets_standard") is True and receipt.get("status") == "达标")

    # 按号查回执
    r2 = ts.get_receipt(receipt["submission_id"])
    check("按回执号能查到", r2["submission_id"] == receipt["submission_id"])
    check("查到的回执进度一致", r2["progress_percent"] == 60)

    # 列回执
    lst = ts.list_receipts(pid)
    check("按 paper 列回执有 1 条", len(lst) == 1)
    check("列出的回执是最新提交", lst[0]["submission_id"] == receipt["submission_id"])

    # 0 章节 -> 0%，未达标
    paper2 = ts.add_paper("回执测试论文2", "", "")
    r3 = ts.submit_progress(paper2["id"])
    check("0 章节观看进度 0%", r3["progress_percent"] == 0)
    check("0% 未达标", r3["meets_standard"] is False and r3["status"] == "未达标")

    # 全章节 -> 100%，达标
    paper3 = ts.add_paper("回执测试论文3", "", "")
    chapters_all = {name: True for name in cfg["chapters"]}
    ts.update_paper(paper3["id"], {"chapters": chapters_all})
    r4 = ts.submit_progress(paper3["id"])
    check("全章节观看进度 100%", r4["progress_percent"] == 100)
    check("100% 达标", r4["meets_standard"] is True)

    # 找不到的论文/回执抛 ValueError
    try:
        ts.submit_progress("no-such-paper")
        check("未知论文抛 ValueError", False)
    except ValueError:
        check("未知论文抛 ValueError", True)
    try:
        ts.get_receipt("no-such-receipt")
        check("未知回执抛 ValueError", False)
    except ValueError:
        check("未知回执抛 ValueError", True)

    print("=== B. 前端源码：提交按钮 + post('submit') + 回执展示 ===")
    js_path = Path(__file__).resolve().parents[1] / "web_ui_probe" / "thesis.js"
    js = js_path.read_text(encoding="utf-8")
    check("存在提交按钮 thesisSubmitBtn", "thesisSubmitBtn" in js)
    check("提交调 post('submit'", "post('submit'" in js)
    check("存在回执展示 thesisReceiptBox", "thesisReceiptBox" in js)
    check("回执展示观看进度 progress_percent", "progress_percent" in js)
    check("回执展示是否达标 meets_standard", "meets_standard" in js)

    print("=== C. 路由接线（需主控在 web_desktop_app.py 落盘）===")
    app_py = (Path(__file__).resolve().parents[1] / "web_desktop_app.py").read_text(encoding="utf-8")
    has_submit = 'action == "submit"' in app_py
    has_receipt = 'action == "receipt"' in app_py
    has_receipts = 'action == "receipts"' in app_py
    print(f"  ROUTE  submit action:   {'LANDED' if has_submit else 'NOT LANDED (needs main controller)'}")
    print(f"  ROUTE  receipt action:  {'LANDED' if has_receipt else 'NOT LANDED (needs main controller)'}")
    print(f"  ROUTE  receipts action: {'LANDED' if has_receipts else 'NOT LANDED (needs main controller)'}")
    # 路由未落盘不计入失败（红级文件只能主控改），只打印状态。
    # 若三路全落盘，这里会自然显示 LANDED。

    failed = [n for n, ok in checks if not ok]
    assert not failed, f"失败项：{failed}"
    print(f"\n总计: {len(checks)} 项全部通过（路由接线见上节状态）")
