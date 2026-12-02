# SC-24 可交互难度选择器实现证据（2026-12-01）

## 结论

**选择器已实现并通过测试。** 前端 A/B/C 按钮组已渲染进 `#difficultyBadgeHost`，点选后写 `data-difficulty`、调 `window.renderDifficultyBadge()`、localStorage 持久化，徽标与说明同步更新。三宽截图目视无错位，前端全量 357 通过、ui_id_check 0 问题。

## 需求依据

- 铭浩 2026-12-01 09:44 亲口定：口径按照知识库，即 **PDF 最严口径**，SC-24-5 记 FAIL，需实现可交互选择器。
- `ui-req.md` §5 第 4 条：由前端/数据层把档位写入 `#difficultyBadgeHost` 的 `data-difficulty`（A/B/C），动态更新后调用 `window.renderDifficultyBadge()`。
- PDF SC-24-5 原 FAIL 理由：只有展示占位、没有可交互的难度选择器。

## 实现

### app.js（`03_前端/web_ui_probe/app.js`，末尾追加，+61 行）

- `DIFFICULTY_STORAGE_KEY = 'studycheck.difficultyLevel'`。
- `initDifficultySelector()`：读 localStorage 恢复上次档位（默认 A）；在 host 内建一个 `.difficulty-selector` 按钮组（`role="group"`，`aria-label="难度档位"`），三个 `.difficulty-option` 按钮（`data-level=A/B/C`，`aria-pressed`）；只建一次；建完调 `window.renderDifficultyBadge()` 并同步选中态。
- `setDifficultyLevel(level)`（挂 `window.setDifficultyLevel` 供测试/调试）：写 `host.dataset.difficulty`、写 localStorage、调 `window.renderDifficultyBadge()`、同步 `aria-pressed`/`is-active`；非法档位返回 false、不改状态；小写自动转大写。
- `syncDifficultySelector(active)`：同步三个按钮的 `aria-pressed` 与 `is-active`。
- `renderDifficultyBadge()` 本体未动；选择器按钮与 `.difficulty-badge`/`.difficulty-desc` 是 host 内不同 class 的直接子节点，互不干扰。

### styles.css（`03_前端/web_ui_probe/styles.css` §7 R3 区追加，+3 条规则）

- `.difficulty-selector{display:flex;gap:6px;margin-top:8px;flex-wrap:wrap}`
- `.difficulty-option{padding:5px 12px;border-radius:999px;border:1px solid var(--line);background:var(--surface);color:var(--text);font-size:12px;font-weight:700;cursor:pointer}`
- `.difficulty-option.is-active{background:rgba(var(--accent-rgb),.12);color:var(--accent);border-color:rgba(var(--accent-rgb),.35)}`
- 全部用 `:root` 已有变量（--accent/--accent-rgb/--surface/--text/--line），未引入新变量；布局/尺寸未动。

### 后端说明

- **后端目前无 difficulty 接口。** `web_desktop_app.py` 全文搜 `difficulty` 为 0 处，无 settings/preferences 通用接口；且该文件为红级文件，本次未加路由。
- 档位持久化走 **localStorage**，与 app.js 其他用户偏好（UPDATE_SNOOZE_KEY、SYNC_PILL_KEY 等）同一模式。
- 如需后端存档档位，需主控另立 REQ 落盘路由（红级文件改动）。

## 测试（命令原文与退出码）

```text
node --check web_ui_probe/app.js
→ 退出码 0（NODE-CHECK-OK）

python -m pytest tests/test_difficulty_selector.py -q -s   （cwd 03_前端）
→ 1 passed in 0.11s
  A. JS 源码 10 项：选择器组、选项按钮、写 data-difficulty、调 renderDifficultyBadge、
     localStorage 键、读已存档位、window.setDifficultyLevel、A/B/C 三档、建一次守卫、aria-pressed
  B. CSS 4 项：.difficulty-selector/.difficulty-option/.difficulty-option.is-active 规则、--accent 变量
  C. node 行为 24 项（最小 DOM stub 跑 app.js 真实代码）：
     初始 A（徽标 A 档、说明基础巩固、3 个按钮、A 按下）；点 B→data-difficulty=B、徽标 B 档、
     说明进阶提升、localStorage=B、B 按下/A 松开、is-active；点 C 同理；非法档位 X 返回 false
     且档位不变；小写 b 归一化为 B；重载恢复已存 C（徽标 C 档、C 按钮按下）
     → SUMMARY 24/24 passed，退出码 0

python -m pytest tests -q   （cwd 03_前端）
→ 357 passed in 10.33s（之前 356，+1 是本新增测试），退出码 0，无回归

python ui_id_check.py   （cwd 03_前端/web_ui_probe/tools）
→ PASS，0 问题，退出码 0
```

## 三宽截图（Chrome headless + 本地 http.server 实拍）

```text
python shot_selector.py（http.server 127.0.0.1:8901 供 web_ui_probe，Chrome --headless=new --virtual-time-budget=8000）
→ width 1440: exit=0 size=857337；width 900: exit=0 size=501331；width 600: exit=0 size=327244
```

| 文件 | 尺寸 | 目视结果 |
|---|---|---|
| `docs/evidence/SC-24/difficulty_selector_1440.png` | 1440×900 | 双栏；徽标 A 档、说明基础巩固清晰可读；选择器 A/B/C 三钮一排，A 高亮选中，无重叠、无溢出 |
| `docs/evidence/SC-24/difficulty_selector_900.png` | 900×900 | 单栏（侧栏收成图标）；徽标、说明、选择器三钮均清晰，无重叠、无溢出 |
| `docs/evidence/SC-24/difficulty_selector_600.png` | 600×900 | 汉堡菜单；徽标、说明、选择器三钮均清晰，无重叠、无溢出 |

- 三张图顶部「Codex 状态读取失败」「同步失败」是无后端环境的 API 404/501，不是布局问题。
- 顶栏问候语首字轻微裁切（1440/900）是既有老问题（SC-24 验收已记），本次未动顶栏 CSS。
- **注意：`.gitignore` 有 `*.png`，三张截图只存工作区、不进 git。** 长期留存需给 `docs/evidence/SC-24/*.png` 加例外或另存。

## 改动文件（只在 SC-24 工作区内，未提交）

- 改：`03_前端/web_ui_probe/app.js`（+61 行，选择器代码）
- 改：`03_前端/web_ui_probe/styles.css`（+3 条规则，选择器样式；另含早先 SC-24 worker 的徽标对比度两处颜色值）
- 增：`03_前端/tests/test_difficulty_selector.py`（新测试，1 passed）
- 增：`docs/evidence/SC-24/difficulty_selector_1440.png`、`difficulty_selector_900.png`、`difficulty_selector_600.png`
- 增：本证据文件
- 改：`plans/SC-24-verify.md`（#2 证据补新截图与选择器已实现；备注记口径决定）

没碰的：红级文件（index.html、web_desktop_app.py、dashboard/urls.py 等）、receiver/timer_store.py（P0-1 补丁原样）、其他 SC 卡的文件、生产服务与数据库。未提交 git。

## 还差什么

- **#3/#4 学生试用仍 BLOCKED**：需真实 2 名学生，方案在 `sc24-difficulty-screenshots-20261201.md` §六，等主控/铭浩约人。
- **SC-24-5 改判由主控/总管定**：代码缺口已闭合（选择器可交互、写 data-difficulty、徽标说明同步更新、三宽可用），但 PDF 项改判需总管验收后由主控落盘；本 worker 未改 PDF 审计结论。
