# SC-05 设备重新激活 + SC-08 快照恢复 · 前端接线证据（2026-12-01）

- 执行：Muse（夏望，前端接线 worker），2026-12-01 10:38–10:52（MING 本机）
- 任务来源：主控派单；后端入口已由主控 10:08 落盘红级文件 `03_前端/web_desktop_app.py`（纯新增 147 行），见 `docs/evidence/SC-05/sc05-sc08-red-ui-entries-20261201.md`。本次只做前端可见按钮接线。
- 范围：改 2 个文件（`03_前端/web_ui_probe/v06.js` +184 行、`03_前端/web_ui_probe/app.js` +106 行，均为纯新增 + 3 行原样改写），新建 1 个测试（`03_前端/tests/test_sc05_sc08_frontend_entries.py`），CHANGELOG 追加 1 行。**未动任何红级文件**（`web_desktop_app.py`、`desktop_app.py`、`web_ui_probe/index.html` 等均未碰；`index.html` 无任何改动，`git diff` 里不出现）；未提交 git；未改版本号；无 REQ（设置页按钮用 JS 动态挂，不需要动 index.html）。

## 1. 落盘内容

### 1.1 v06.js — 可靠性中心「重新激活设备」（SC-05 #2）

- `renderQueue(payload)` 开头调新增 `renderReactivation(payload)`：`payload.needs_reactivation` 为 true 时才挂横幅；为 false 或取不到队列时横幅隐藏。
- 横幅挂在独立容器 `#v06ReactivateHost` 里（`ensureView` 队列面板 HTML 里新增该 div，位于 `#v06QueueStats` 与 `#v06QueueList` 之间；另有兜底：host 不存在时在队列列表前动态创建）。横幅与表单**不在** `#v06QueueList` 里——列表每次刷新都会 `replaceChildren()`，放里面会把学生已填的内容冲掉。
- 横幅内容：标题「设备令牌已失效」+ 后端 `reactivation.message` + 失效条数（`共 N 条提交因此无法重试`）+「重新激活设备」按钮（`#v06ReactivateBtn`）。
- 点按钮展开内联表单（`#v06ReactivateForm`，初次隐藏）：字段为 Django 服务地址（`#v06ReactivateBaseUrl`）、账号、密码、一次性激活码（没有密码时填）、设备备注（选填）；提交按钮 `#v06ReactivateSubmit`，另有「收起」按钮；行内状态行 `#v06ReactivateStatus`。
- 提交逻辑（`submitReactivation()`）：先本地校验——缺地址/缺账号/缺密码与激活码都行内报错、**不发请求**；校验通过后把地址记入 localStorage，再 `POST /api/v06/device/reactivate`（`{base_url, username, password, activation_code, device_label}`，带 `X-StudyCheck-Session` 头）；后端回 `ok` 即提示「设备已重新激活，可以点「立即补传」重试队列。」、收起表单、自动重拉队列（`loadQueue()`，横幅随之消失）；失败显示后端原样错误。
- `window.StudyCheckV06` 新增暴露 `renderQueue`（与已暴露的 refresh/flushQueue/retryOne 同款，供测试与调试用）。

### 1.2 app.js — 提交身份面板「从快照恢复」（SC-08 #3）

- 位置：结果反馈页「提交身份」面板（云端导入/导出按钮旁边）。该页没有独立「设置页」——`index.html` 里根本没有设置页/设置导航，主题弹窗与身份面板就是现有的设置类入口；快照恢复是本地数据的 counterpart，放身份面板最顺。
- 实现：`initSnapshotRestore` IIFE 在脚本加载时执行，`#importCloudProgressButton` 的 `.closest('.panel')` 定位面板，JS 动态追加 `#snapshotRestoreSection`（含标题、说明、Django 地址输入框、「从快照恢复」按钮 `#snapshotRestoreButton`、列表容器 `#snapshotRestoreList`、状态行 `#snapshotRestoreStatus`）。**不动 `index.html`**，因此不需要 REQ。
- 流程：点「从快照恢复」→ `api('/api/v06/snapshots')` 列快照（名、创建时间、文件数），0 个就明说「没有可恢复的本地快照」；每条一行 +「恢复」按钮 → 点恢复先走现有 `showConfirm` 确认框（文案写明「同名文件会被覆盖，未跟踪的文件不会删除。恢复后建议重新打开本页。」）→ 确认后 `POST /api/v06/snapshots/restore`（`{name}`）→ 状态行显示「恢复完成：…，恢复 N 个文件，跳过 M 个。」+ toast，并 `loadLocalState()` 刷新本地状态。`api()` 本身会把后端错误原样抛出来显示，不假成功。

### 1.3 Django 服务地址（base_url）结论

- **没有可复用的现成来源**：全前端 `web_ui_probe/*.js` + `core/*.js` 搜 `django` 为 0 命中；`backend_base_url`（client_settings.json）指向的是**接收端**，不是 Django（`services/device_activation.py` 头注释原话）；`request_device_token` 调的是 Django 的 `/api/auth/device-tokens/`，其公网 origin 至今未定。
- **处理办法（不编地址）**：激活表单里设「Django 服务地址」字段，由学生/老师填一次，记在本地 `localStorage`（key `studycheck.djangoBaseUrl`，与难度选择器 `studycheck.difficultyLevel` 同款做法），下次自动带出来；app.js 快照区里放同一个输入框，两边共用这一个 key。密码字段不 trim（后端对 password 不 strip，前端保持一致）。
- 后端报错「未配置 Django 地址（base_url），请先在设置里填写后再激活」现在有真实落点：设置页（提交身份面板的快照区）里的 Django 地址输入框。
- 遗留：Django 公网 origin 仍未定——等老师/主控定下地址后，学生填一次即可；是否要把地址做到服务端下发（登录界面接线 REQ-2）仍是独立待办，不在本任务内。

## 2. 验证（2026-12-01 实测，MING 本机）

| # | 检查 | 结果 |
|---|---|---|
| 1 | `node --check web_ui_probe/v06.js` | exit 0 |
| 2 | `node --check web_ui_probe/app.js` | exit 0 |
| 3 | 新测 `pytest tests/test_sc05_sc08_frontend_entries.py -q`（`.venv-studycheck`，cwd=03_前端） | **1 passed in 0.44s**，exit 0 |
| 4 | 前端全量 `pytest tests -q`（同环境） | **358 passed in 10.82s**（357 基线 + 1 新），0 失败，exit 0 |
| 5 | `tools/ui_id_check.py` 严格模式（cwd=web_ui_probe） | **PASS（问题数 0）**，exit 0：id 集合基线 305/当前 305、缺失 0、新增 0；data-* 17 类全没丢；JS 引用的 255 个 id 中 33 个由 JS 动态创建（含本次新增的 `snapshotRestoreSection`、`v06ReactivateBtn/Form/Host/Message/Status/Submit`）；`[i]` 提示 2 个：`v06PanelState`（既有遗留）与 `v06ReactivateBaseUrl`（见备注）；workspace-view 检查 ok |
| 6 | `git diff --stat`（本次 3 文件） | v06.js +184（1 行删除：队列面板 HTML 行原样改写）、app.js +167（0 删除）、新测试未跟踪；CHANGELOG.md 相对 HEAD 的 -/+ 成对改动均为今日早些时候 P2 第二人复核已有的修订（旧文案被新文案替换，如「本地 CI 已全绿」「Gate 6 已闭合」），本次只新增 10:49 一行，无误删 |

新测内含 node 行为实测（最小 DOM stub 跑真实代码），**32/32 通过**（本地对同一份文件复跑可见明细，MING 上同脚本 exit 0）：
- v06（19 项）：无失效不挂横幅；有失效横幅出现、文案带条数；点开表单、地址从 localStorage 预填；缺账号/缺地址均不发请求且行内报错；填好提交 POST 体含 base_url/username/password/activation_code、地址写回 localStorage、成功提示出现、重拉队列后横幅消失。
- app.js 快照块（13 项）：区块挂进身份面板、地址预填、改地址写回 localStorage；点按钮调列表接口、2 行快照渲染、状态带条数；点「恢复」先确认（1 次）、POST 体含快照名、状态显示恢复结果、恢复后调 `loadLocalState`（1 次）。

备注：`v06ReactivateBaseUrl` 出现在 ui_id_check 的 `[i]` 提示列表里，是因为表单 5 个输入框的 id 是经 `reactivationField(id, ...)` 参数传入（`input.id = id`），检查器只能识别字面量 `.id = '...'`，认不出参数传入的 id；其余 4 个字段 id 因只在 helper 内引用、未被检查器扫到引用而不列出。这只是提示，不计问题，结论仍是 PASS（问题数 0）。

## 3. 未做、待后续

- **真机联调未做**：按钮只在 MING 上经 node stub + 单测验证，未在真实学生端跑过（需 0.13.0 候选包 + 真人：令牌失效时横幅是否出现、填真实 Django 地址激活是否成功、快照恢复后数据是否对）。SC-05 #2 本来就是 PASS（入口已落盘），结论不变；SC-08 #3 仍 BLOCKED（真机恢复演练未跑），结论不变。
- **Django 公网 origin 未定**：学生首次激活需手动填地址；REQ-2 登录界面接线仍待办。
- **CHANGELOG 09:47 行备注**：核对时发现仓库根 `CHANGELOG.md` 里 09:47 抬版行的验证状态仍写「联调通过」，主控 10:20 说改成「单测通过（仅版本一致性检查）」的那处改动不在这个文件里（全文搜不到该字样）——可能落在别的 CHANGELOG 副本或未落盘，已报主控，不属本次改动范围，未擅自改。
