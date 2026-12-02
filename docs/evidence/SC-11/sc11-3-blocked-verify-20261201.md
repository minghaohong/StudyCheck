# SC-11-3 改判核实：FAIL → 建议 BLOCKED（2026-12-01）

> 核实人：C 组改判 worker（Muse 子代理）｜分支 release/0.13.0，HEAD b423cca｜只读核实，未改业务代码
> 验收项：真实链路（导入 → 观看 → 作答 → 自查 → 提交 → 回执）跑通一次，并验证论文板块的 13 项功能（逐项截图或日志）（`plans/SC-11-verify.md` #3，原结论 FAIL）
> 结论先行：**建议 BLOCKED**——提交→回执的代码三路均已实现并由我实跑通过（含三路路由 LANDED），只剩真实链路跑通一次 + 13 项功能逐项截图，这两件都要真人真机，SSH 做不了。
>
> 另注：plan 表内 #3 行现已写 BLOCKED，但 plan 末尾"核定小结"仍写"FAIL 4（#1~#3、#5）"，表与小结不一致。本核实支持 BLOCKED，请总管同步小结。

## 1. 核实结果（代码侧已闭合，我实跑）

- 三路路由已落盘（工作区，未提交）：`web_desktop_app.py:1156-1161`
  - `elif action == "submit"` → `thesis_service.submit_progress(...)`
  - `elif action == "receipt"` → `thesis_service.get_receipt(...)`
  - `elif action == "receipts"` → `thesis_service.list_receipts(...)`
  （此前证据 `sc11-thesis-submit-receipt-20261201.md` 写的是"NOT LANDED，等主控落盘"——主控其后已落盘，本核实以当前工作区为准。）
- 我实跑 `python -m pytest tests/test_thesis_submit_receipt.py -v -s`（03_前端，MING .venv，2026-12-01）：
  - `1 passed in 0.11s`，exit 0；
  - A 节业务层 17 项全 PASS、B 节前端源码 5 项全 PASS、C 节路由三路全 `LANDED`（submit / receipt / receipts）。
- 前端全量 356 通过（`sc11-thesis-submit-receipt-20261201.md`，`python -m pytest tests -q` → `356 passed in 10.64s`，exit 0）——引用，我未重跑全量。

## 2. 仍缺的真机条件（已核实为零）

- `dir /S /B docs\evidence\SC-11` 实查：该目录现只有 4 个文件（`sc11-thesis-submit-receipt-20261201.md`、`sc11-ui-id-strict-20261201.md`、`ui-id-check-allow-new-20261201.txt`、`ui-id-check-default-20261201.txt`），**截图 0 张**，无任何链路跑通记录。
- 13 项功能清单：plan 称"13 项功能文档在"，但未给路径；我在仓库内未定位到独立的 13 项逐项清单文件（请总管指明出处，否则逐项截图无从逐项打勾）。

## 3. 阻塞条件原文

> 真实链路跑通一次 + 13 项功能逐项截图/日志无法在 SSH 环境完成：需真人真机在学生端走完整链路（导入 → 观看 → 作答 → 自查 → 提交 → 回执），并对 13 项功能逐项留证。
> 解锁路径：安排真机与真人操作者（学生端真机）→ 走完整链路一次 → 13 项功能逐项截图/日志归档到 `docs/evidence/SC-11/`。解锁责任人：铭浩/廖一涵（安排真机验证）。

## 4. 核实命令与退出码（均 2026-12-01 在 MING 实跑，ssh exit 0）

| 命令 | 结果 |
|---|---|
| `findstr /N submit/receipt web_desktop_app.py` | `:1156-1161` 三路路由 |
| `pytest tests/test_thesis_submit_receipt.py -v -s` | `1 passed in 0.11s`（单测试函数内 22 个检查，pytest 实报 1 passed），三路 LANDED，exit 0 |
| `pytest tests/test_thesis_submit_receipt.py -q` | `1 passed in 0.09s`，exit 0 |
| `dir /S /B docs\evidence\SC-11` | 4 个文件，0 张截图 |
