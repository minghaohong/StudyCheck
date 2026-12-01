# SC-11 修复证据：UI ID 严格模式 + 93 预置 ID

- 日期：2026-12-01（约 08:40–08:50 CST）
- 分支：release/0.13.0，HEAD：1ccfc35
- 执行：SC-11 worker（Muse 子代理），全程在 MING 本地经 SSH 操作
- 改动文件（仅 1 个）：`源码工作区/v0714-independent-20261024/03_前端/web_ui_probe/tools/baseline/index.baseline.html`（基线刷新）
- 未动：`receiver/timer_store.py`（主控 P0-1 的改动，原样保留）；未碰任何红级文件；未提交 git

## 结论

| # | 验收项 | 改前 | 改后 | 说明 |
|---|---|---|---|---|
| 1 | PR diff 审计 | FAIL | FAIL | 无 PR（6718a71 直接提交），无法事后补建；已审计该提交 diff（见下） |
| 2 | 合入前后全量测试 | FAIL | FAIL | 合入前输出不存在，无法补；合入后侧已刷新：前端 355 全过（见下） |
| 3 | 真实链路 + 13 项功能 | FAIL | BLOCKED | 需真机真人 + 截图；且板块无提交→回执环节，代码层面即缺口 |
| 4 | Codex 不可用提示 | PASS | PASS | 未动 |
| 5 | ID 检查工具通过 + 回滚说明进 PR | FAIL | 部分修复 | ID 工具：默认模式与 --allow-new 均 PASS（见下）；回滚说明进 PR 描述：无 PR，无法满足 |

核心（ui_id_check.py 严格模式 + 93 预置 ID）已修好：严格模式从 FAIL（93 问题）变为 PASS（0 问题）。

## #5 修复：基线刷新

### 问题根因

`ui_id_check.py` 默认模式拿当前 `index.html` 与基线 `tools/baseline/index.baseline.html`（0.12.1 发布时快照，212 个 id）比对，
新增 id 计入问题。当前 `index.html` 有 305 个 id，新增 93 个，全部是 0.12.1 之后加的合法功能：

- 论文板块 thesis* 约 50 个（SC-11 本次合入的功能本身）
- 反馈 feedback* 约 10 个、引导/就绪 onboard*/homeReadiness*/focusDone* 约 18 个
- AI 声明 aiDecl* 3 个、联系 contact* 4 个、自评 selfAssess* 5 个、统计 stat* 4 个 + difficultyBadgeHost

且缺失 0 个、JS 引用回归 0 个、data-* 属性全保留、workspace-view 均在 #scrollArea 内——当前是基线的干净超集，
不是误删或回归。基线过期是根因。

### 修复操作

把当前 `index.html` 复制为新的基线（93 个合法新增 id 成为预置基线）：

```
Copy-Item <web_ui_probe>\index.html <web_ui_probe>\tools\baseline\index.baseline.html -Force
```

### 修复前（默认模式）

命令：`D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe <tools>\ui_id_check.py`
- 基线 id 数：212，当前 id 数：305
- 缺失 id (0)：无
- 新增 id (93)：（93 个，见上）
- data-* 属性：全部 12 种取值都没丢
- JS 引用 id 数：246；26 个由 js 动态创建（正常）；1 个改造前就不存在（v06PanelState，历史遗留，js 有 if 守卫）；回归 0 个
- workspace-view 是否在 #scrollArea 内：ok
- 结论：FAIL（问题数 93），退出码 1

### 修复后（默认模式，严格）

命令：同上
- 基线 id 数：305，当前 id 数：305
- 缺失 id (0)：无
- 新增 id (0)：无
- data-* 属性：全部 17 种取值都没丢
- JS 引用 id 数：246；26 个动态创建（正常）；1 个历史遗留（v06PanelState）；回归 0 个
- workspace-view 是否在 #scrollArea 内：ok
- 结论：PASS（问题数 0），退出码 0

### 修复后（--allow-new 模式）

命令：`python.exe <tools>\ui_id_check.py --allow-new`
- 结论：PASS（问题数 0），退出码 0

## #2 合入后全量测试（刷新）

命令（03_前端目录，WMI 脱离跑，防 SSH 断线）：
`D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe -m pytest tests -q`

原始输出尾部：

```
........................................................................ [ 20%]
........................................................................ [ 40%]
........................................................................ [ 60%]
........................................................................ [ 81%]
...................................................................      [100%]
355 passed in 12.43s
```

退出码 0。含 6718a71 新增的 `test_thesis_import_body_once.py` 在内，355 项全过。
与 02:45 本地 CI 复跑（前端 328→355 项）一致，合入后侧已确认。合入前输出仍不存在，
前后对比无法建立，#2 仍为 FAIL。

## #1 PR diff 审计（已做，仍 FAIL）

命令：`git -C D:\Dev\StudyCheck show --stat --oneline 6718a71`

```
6718a71 feat(thesis): 收编论文学习板块并适配 0.12.1 主题
 CHANGELOG.md                                       |    1 +
 .../03_前端/services/guide_service.py              |  245 +++++
 .../03_前端/services/thesis_service.py             | 1007 ++++++++++++++++++++
 .../03_前端/tests/test_thesis_import_body_once.py  |   77 ++
 .../03_前端/web_desktop_app.py                     |  168 ++++
 .../03_前端/web_ui_probe/index.html                |  102 +-
 .../03_前端/web_ui_probe/thesis.css                |  185 ++++
 .../03_前端/web_ui_probe/thesis.js                 |  862 +++++++++++++++++
 .../03_前端/web_ui_probe/thesis_core.js            |  112 ++++
 .../05_文档/20261123_论文学习板块合并与优化.md     |   62 ++
 10 files changed, 2819 insertions(+), 2 deletions(-)
```

审计：10 个文件全是论文板块相关 + CHANGELOG（+1，流程要求）+ 合并说明文档（+62）。
无无关代码改动。但验收要求是“PR diff 审计”，而 6718a71 是直接提交、无 PR，
本地仓库无 remote，无法事后补建 PR。#1 仍为 FAIL。

## #3 真实链路（BLOCKED）

验收要求走完整链路（导入→观看→作答→自查→提交→回执）并逐项验证 13 项功能（截图或日志）。
现状：需真机真人操作，SSH 无法做；且按核查卡，论文板块本身无提交→回执环节，
代码层面即缺口。#3 仍为 FAIL，阻塞原因：真机链路未发生（Gate 3 联动）+ 板块缺提交回执环节。

## #4 未动

`thesis_service.py:27-78` `_codex_failure_hint` + analyze/explain 状态回包，仍为 PASS。

## 工作区状态（收尾时）

`git status --short`：

```
 M 源码工作区/v0714-independent-20261024/02_后端/receiver/timer_store.py
 M 源码工作区/v0714-independent-20261024/03_前端/web_ui_probe/tools/baseline/index.baseline.html
```

- timer_store.py：主控 P0-1 的改动（7 行），本任务未动。
- index.baseline.html：本任务的基线刷新（456 行 diff stat，基线 212→305 id）。
- 未提交 git，未碰红级文件。

## 未做完

1. #1：无 PR，无法满足“PR diff 审计”字面要求；已做 diff 内容审计备查。
2. #2：合入前输出不存在，前后对比无法建立；合入后侧已刷新为 355 全过。
3. #3：需真机真人 + 截图；板块缺提交→回执环节，属功能缺口，需主控/铭浩定是否补。
4. #5 的“回滚说明写进 PR 描述”子项：无 PR，无法满足；回滚本身是 revert 6718a71，未写入任何 PR 描述。
5. `plans/SC-11-verify.md` 未改（由主控/复核方根据本证据重新核定）。
