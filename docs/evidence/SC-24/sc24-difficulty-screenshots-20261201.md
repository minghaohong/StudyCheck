# SC-24 难度档位三宽截图 + 对比度修复 · 证据（2026-12-01）

> 执行人：SC-24 worker｜分支：`release/0.13.0`｜日期：2026-12-01
> 结论先行：**#2 由 FAIL 改为 PASS**（难度档位 1440/900/600 三张截图齐，三宽均无错位）。
> 另修了一个截图中发现的真问题：难度徽标白字配浅底、几乎看不见，已改成主题色、可读。

## 一、改了什么文件（只在 SC-24 工作区内）

| 文件 | 改动 |
|---|---|
| `03_前端/web_ui_probe/styles.css`（第 1387–1388 行） | 难度徽标与说明的对比度修复（见下）。`styles.css` 不在红级文件清单内，改动合规。 |
| `docs/evidence/SC-24/difficulty_1440.png`（854427 字节） | 新增：1440 宽截图。 |
| `docs/evidence/SC-24/difficulty_900.png`（505865 字节） | 新增：900 宽截图。 |
| `docs/evidence/SC-24/difficulty_600.png`（331019 字节） | 新增：600 宽截图（全新一套，与 1440/900 同批同法）。 |
| `docs/evidence/SC-24/sc24-difficulty-screenshots-20261201.md` | 本文件。 |

**没有碰的**：红级文件（`index.html`、`web_desktop_app.py`、`dashboard/urls.py` 等）一个没动；
`receiver/timer_store.py`（主控 P0-1 的）没动；其他 SC 卡的文件没动；没提交 git，只改工作区。

## 二、#2 三宽截图是怎么补的（命令原文 + 退出码）

方法：本地 `http.server`  serving `web_ui_probe`，Chrome headless 截三档宽度。
此法与旧截图（`难度档位占位_600.jpg`，584×4040）不同：旧图在仓库里找不到文件（全仓搜 `*600.jpg` 无结果，连 `docs/student_usability.md` 也不在仓里），
所以这次直接重拍一套完整三宽，口径一致、可复现。

```
# 起服务（python http.server，端口 8905，目录 web_ui_probe）
SERVER_HTTP=200
# Chrome headless（--headless=new，--user-data-dir 隔离，--virtual-time-budget=5000）
WIDTH=1440 EXIT=0 FILE=854427 bytes
WIDTH=900  EXIT=0 FILE=505865 bytes
WIDTH=600  EXIT=0 FILE=331019 bytes
```

截图已逐张目视核对：

| 宽度 | 难度徽标（A 级 + 说明） | 布局 |
|---|---|---|
| 1440 | 清晰可读（见三） | 双栏 hero，右侧统计卡片，无重叠、无溢出 |
| 900 | 清晰可读 | 单栏，侧栏收成图标，统计卡片纵向排布，无重叠、无溢出 |
| 600 | 清晰可读 | 汉堡菜单，按钮纵向排布，无重叠、无溢出 |

三宽均无错位。**#2：FAIL → PASS。**

注：截图里顶部有「Codex 状态读取失败」「同步失败」字样，那是无后端环境的 API 404/501（`/api/state`、`/api/profile/sync` 等），
不是布局问题；有后端时不会出现。

## 三、截图中发现的真问题：难度徽标对比度（已修）

第一版截图里徽标几乎看不见：`A 级`徽标和说明文字是白字，hero 背景是浅粉，
原因是 CSS 按深色 hero 写的，与实际浅色 hero 不符。

```
# 修前（styles.css:1387-1388）
.difficulty-badge{...background:rgba(255,255,255,.18);color:#fff;border:1px solid rgba(255,255,255,.28);...}
.difficulty-desc{display:block;...color:rgba(255,255,255,.82)}
# 修后（同一处，只改颜色值，布局/尺寸不动）
.difficulty-badge{...background:rgba(var(--accent-rgb),.12);color:var(--accent);border:1px solid rgba(var(--accent-rgb),.35);...}
.difficulty-desc{display:block;...color:var(--muted)}
```

修后重拍三张，徽标「A 级」（紫字浅紫底）与说明「基础巩固：按任务顺序完成即可，适合打好基础。」（灰字）均清晰可读。
`--accent`、`--muted`、`--accent-rgb` 均为 styles.css `:root` 已有变量（`--accent:#7259e8`、`--muted:#777b8c`），与页面主题一致。

## 四、回归验证（命令原文 + 退出码）

```
# 前端全量（cwd=03_前端，python -m pytest tests -q）
356 passed in 10.27s，退出码 0
# ID 检查（cwd=03_前端/web_ui_probe，python tools/ui_id_check.py）
==== 结论: PASS（问题数 0）====，退出码 0
```

CSS 改动未破坏任何测试；#1（ID 检查）仍为 PASS。

## 五、各条目改前 / 改后

| # | 验收标准 | 改前 | 改后 |
|---|---|---|---|
| 1 | ID 检查通过 | PASS | PASS（复跑确认，0 问题，退出码 0） |
| 2 | 三种窗口宽度下截图无错位 | FAIL（难度档位仅 600 一张，缺 1440/900） | **PASS**（三张齐，三宽目视均无错位；另修对比度） |
| 3 | 文字说明让学生不看文档就能懂 | BLOCKED | BLOCKED（需学生试用闭环，见六） |
| 4 | 找 2 名学生试用并记录 | BLOCKED | BLOCKED（需真实学生，见六） |

本卡：1 PASS / 1 FAIL / 2 BLOCKED → **2 PASS / 0 FAIL / 2 BLOCKED**。

## 六、#3 / #4 学生试用方案（BLOCKED，等真人）

这两项我做不了（要真实学生），方案写清、等主控/铭浩约人：

- **试谁**：2 名真实学生（与 `student_usability.md` 计划里的 A、B 对应；该文件目前不在仓里，需新建或找回）。
  建议 1 名没用过 StudyCheck 的新生（测“不看文档能不能懂”）、1 名用过旧版的（测改动后有无困惑）。
- **试什么**：① 只看界面文字说明，不看文档，能不能说出难度档位 A/B/C 各是什么意思、该怎么选；
  ② 走一遍“错误提示 → 提交反馈 → 收到编号”全程，看哪里卡住；
  ③ 对三档宽度（1440/900/600）各看一遍，有没有看不懂或点错的地方。
- **怎么判**：每人 3 个任务全过、且能用自己的话复述档位含义，算通过；卡住的地方记下来（原话 + 截图），回填到文案/布局改进。
- **记录**：试用记录写进 `docs/student_usability.md`（第 9–10 行 A、B 两栏填实测结果，不再写“未验证”）。
- **前置**：需铭浩或冯思语约到 2 名学生并定时间；试用前把候选包/可访问的界面准备好（本卡不依赖候选包，但试用要能打开界面）。

## 七、口径差异：PDF 严口径 vs MD 缩范围口径（待主控裁定，我不裁定）

这是 SC-24 目前最大的口径分歧，列出来等主控/铭浩定：

| 维度 | PDF 严口径（`PDF_COVERAGE_20261201.md` 表 B，SC-24-5） | MD 缩范围口径（核查卡备注） |
|---|---|---|
| 难度档位选择与说明 UI | **FAIL**。理由：仅禁用占位（`support_ui_contract.md:14` 备注中写难度禁用）；没有可交互的难度选择器，只有展示徽标。 | **N/A 备选**。理由：本期只做展示徽标（A/B/C 档位文字 + 说明），选择功能不在本期范围。 |
| 学生试用（SC-24-3） | **N/A**。理由：`student_usability.md:9-10` 全“未验证”，需真实学生；按 PDF 规则“外部条件阻塞”本应是 BLOCKED，但 PDF 表记为 N/A（本期不做）。 | **BLOCKED**（核查卡 #3、#4）。理由：学生试用未发生，按“学生试用未发生”记 BLOCKED。 |
| 条目数 | 5 条（SC-24-1～5） | 4 条（#1～#4；PDF 的 SC-24-4 错误提示/反馈 UI 已 PASS，未在 MD 卡单列） |

**现状**：难度档位 UI 现在只有展示徽标（`renderDifficultyBadge()` 读 `data-difficulty` 渲染 A/B/C 徽标 + 说明，
`index.html:93` 已有 `#difficultyBadgeHost`，`app.js:3237` 已定义并自调用），**没有可交互的选择器**（如下拉选 A/B/C）。
- 若按 PDF 口径判：SC-24-5 仍是 FAIL，要翻盘需实现可交互的难度选择器（前端选择器 + 后端档位写入 `data-difficulty`，见 `ui-req.md` §5 第 4 条），再补三宽截图。
- 若按 MD 缩范围口径判：SC-24-5 记 N/A，展示徽标即达标，本卡只剩学生试用两项 BLOCKED。
- **请主控/铭浩裁定用哪种口径**。我不替你们定。

## 八、剩余动作

1. 主控裁定难度档位口径（PDF FAIL 还是 MD N/A）——见七。
2. 约 2 名学生试用并记录（#3、#4）——见六。
3. 本证据 + 核查卡 #2 改判，等总管复核。
