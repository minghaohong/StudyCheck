# SC-11 #3 论文板块“提交→回执”环节（2026-12-01）

- 时间：2026-12-01 约 08:50–09:10 CST
- 分支：release/0.13.0（HEAD b423cca 时核查，见下）
- 执行：SC-11 worker（Muse 子代理，全程在 MING 本地经 SSH 操作）
- 背景：论文板块原先没有“提交→回执”环节，SC-11 #3 因此是 FAIL。
  铭浩 2026-12-01 08:47 亲口定：论文板块也要有提交回执，提交到后台时实际的
  观看程度、观看进度都要跑、都要有。

## 改了什么文件（只改论文板块，2 改 + 1 新）

| 文件 | 改动 |
|---|---|
| `源码工作区/v0714-independent-20261024/03_前端/services/thesis_service.py` | +106 行：新增提交回执业务层（见下） |
| `源码工作区/v0714-independent-20261024/03_前端/web_ui_probe/thesis.js` | +41 行：动态创建“提交学习进度”按钮 + 回执展示 |
| `源码工作区/v0714-independent-20261024/03_前端/tests/test_thesis_submit_receipt.py` | 新文件：22 项回归测试 |

未动：`receiver/timer_store.py`（主控 P0-1 的补丁原样保留）、任何红级文件、
`web_desktop_app.py`（路由接线需主控落盘，见“路由需求”）、`index.html`。
未提交 git。

## 提交→回执流程（已实现）

1. 学生在论文板块选一篇论文，完成章节（摘要/引言/正文/结论/参考文献逐段勾选）、
   Rubric 打分、AI 分析、自查后，点动态创建的「提交学习进度」按钮。
2. 前端 `post('submit', {id: paperId})` 把论文 id 发到后台。
3. 后台 `thesis_service.submit_progress(paper_id)`：
   - 取该论文的章节完成情况，算观看进度 = 已完成章节 / 全部章节（%）；
   - 另算 Rubric 评分、是否有 AI 分析、AI 声明、正文字数，一并记入回执；
   - 达标判定：观看进度 >= 配置达标线（默认 60%，`thesis_config.json` 的 passScore）。
   - 生成回执并落盘到 `user_data/data/thesis_submissions.json`，返回回执。
4. 前端在回执区展示：论文题目、提交时间、观看进度（x/y 章，%）、是否达标（达标线 %）、回执号。
5. 回执可查：`get_receipt(submission_id)` 按号查一张；`list_receipts(paper_id)` 列某篇论文的回执（最新在前）。

回执字段：`submission_id`、`paper_id`、`paper_title`、`submitted_at`、
`chapters_done`、`chapters_total`、`progress_percent`、`scores_filled`、
`scores_total`、`score_percent`、`has_analysis`、`ai_declared`、`body_chars`、
`pass_score`、`meets_standard`、`status`（“达标”/“未达标”）。

## 验证（命令原文 + 退出码）

- 业务层冒烟（隔离 DATA_DIR，临时目录）：
  `D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe C:\Users\hong2\smoke_thesis_submit.py`
  → 3/5 章节 60% 达标；按号查回执 ok；列回执 1 条；0 章节 0% 未达标；
  未知论文/回执抛 ValueError。输出 `SMOKE ALL PASS`，退出码 0。
- 新回归测试：
  `python -m pytest tests/test_thesis_submit_receipt.py -v -s`（cwd 03_前端）
  → 22 项全部通过（A 业务层 17 项、B 前端源码 5 项），`1 passed in 0.11s`，退出码 0。
  C 节路由接线三路均显示 `NOT LANDED (needs main controller)`（预期，见下）。
- 论文板块既有测试：
  `python -m pytest tests/test_thesis_import_body_once.py tests/test_thesis_submit_receipt.py -q`
  → `2 passed in 0.12s`，退出码 0。
- 前端全量：
  `python -m pytest tests -q`（cwd 03_前端）
  → `356 passed in 10.64s`（之前 355，+1 是本新增测试），退出码 0，无回归。
- JS 语法：
  `node --check web_ui_probe/thesis.js` → 退出码 0。

## 结论

- **业务层 + 前端：PASS。** 提交回执已实现并通过 22 项测试，前端全量 356 通过，无回归。
- **SC-11 #3 整项：仍为 FAIL，原因只剩路由未接线。** 提交回执的 HTTP 路由
  （`/api/thesis/submit`、`/api/thesis/receipt`、`/api/thesis/receipts`）
  要改 `web_desktop_app.py`（红级文件），worker 按铁律不碰，等主控落盘。
  路由落盘后，#3 的代码层面缺口即补齐；剩下的真机链路验证（导入→观看→作答→
  自查→提交→回执跑通一次 + 13 项功能逐项截图）仍需真人真机。

## 路由需求（请主控在 web_desktop_app.py 的 /api/thesis/* 里落盘）

`web_desktop_app.py` 的 `/api/thesis/` 分发里，在现有 `elif action == ...` 链中
新增三支（照现有 `export` / `analyses` 的写法，`payload = self._payload()` 已取）：

```python
elif action == "submit":
    self._json({"ok": True, "result": thesis_service.submit_progress(str(payload.get("id") or ""))})
elif action == "receipt":
    self._json({"ok": True, "result": thesis_service.get_receipt(str(payload.get("submission_id") or ""))})
elif action == "receipts":
    self._json({"ok": True, "result": {"items": thesis_service.list_receipts(str(payload.get("id") or ""))}})
```

- 入参：submit `{id: paperId}`；receipt `{submission_id}`；receipts `{id: paperId}`（可空，空则列全部）。
- 出参：submit/receipt 返回一张回执（字段见上）；receipts 返回 `{"items": [...]}`（最新在前）。
- 错误：论文/回执不存在时 `thesis_service` 抛 ValueError，现有外层 try 已按
  `THESIS_INPUT` 400 处理，无需另加分支。
- 注意：`thesis_service.submit_progress / get_receipt / list_receipts` 已实现并通过测试；
  路由落盘后跑一次 `tests/test_thesis_submit_receipt.py`，C 节三路应显示 LANDED。
