# SC-24 界面：错误提示、反馈入口、难度选择 · 核查表

> 负责人：冯思语｜优先级：P1｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | ID 检查通过 | 跑界面 ID 检查工具 | `ui_id_check.py` PASS 问题数 0（缺失 0）；R3-D2D3 `ui_markers=4`（`R1_R2_verify_matrix.md`） | PASS | verify-conclusions agent | 2026-12-01 |
| 2 | 三种窗口宽度下截图无错位 | 三档宽度各截图 | 难度档位 1440/900/600 三张齐（`docs/evidence/SC-24/difficulty_1440.png`、`difficulty_900.png`、`difficulty_600.png`，Chrome headless 实拍，目视三宽均无错位；另修徽标对比度白字改主题色，见 `sc24-difficulty-screenshots-20261201.md`）；错误/反馈 10 张截图齐；2026-12-01 可交互难度选择器已实现（A/B/C 按钮组，点选写 data-difficulty 并调 renderDifficultyBadge，localStorage 持久化；新测试 24/24 行为检查全过，前端 357 通过）：新三宽截图 difficulty_selector_1440/900/600.png（Chrome headless 实拍，目视三宽选择器均可用、无错位），见 docs/evidence/SC-24/sc24-difficulty-selector-20261201.md | PASS | SC-24 worker | 2026-12-01 |
| 3 | 文字说明让学生不看文档就能懂 | 文案通读判定 | 无独立文案通读判定记录；文案易懂性依赖学生试用闭环（`student_usability.md` 全"未验证"） | BLOCKED | verify-conclusions agent | 2026-12-01 |
| 4 | 找 2 名学生试用并记录 | 2 名学生试用，留记录 | `student_usability.md:9-10` 全"未验证"；需真实 2 名学生 | BLOCKED | verify-conclusions agent | 2026-12-01 |

## 备注

- 本卡当前通过率：62.5%（进度报告 §二 总表）
- 验收原文出处：`sc_split/03_冯思语.md:25-26`（2026-11-21 项目任务书 第六部分）
- 拆分说明：原文验收为一句三段。总表记 5 条、本表拆出 4 条（第 4 条为「找 2 名学生试用」+「记录」合并），差 1 条待主控核定，未自造条目。
- 2026-12-01 核定小结：PASS 1（#1）、FAIL 1（#2）、BLOCKED 2（#3、#4）；2026-12-01 SC-24 worker 补三宽截图后 #2 改判 PASS，本卡现为 PASS 2（#1、#2）、FAIL 0、BLOCKED 2（#3、#4）。
- PDF 五条口径对照（`docs/evidence/PDF_COVERAGE_20261201.md` 表 B）：#1 ID 检查 PASS；错误提示/反馈表单/编号展示 UI PASS（`support_ui_contract` + `support.js/css` + 47 测试实跑；R3-D2D3 `categories=8`）；难度档位选择与说明 UI 按 PDF 判 FAIL（仅禁用占位，MD 缩范围口径 N/A 备选，待主控裁定）；学生试用 N/A。本表按"学生试用未发生"判 BLOCKED，两口径并列。
- 剩余动作：约 2 名学生试用并记录；难度档位口径已定：铭浩 2026-12-01 09:44 亲口定按 PDF 最严口径，SC-24-5 记 FAIL，需实现可交互选择器——选择器已实现（见 sc24-difficulty-selector-20261201.md），SC-24-5 改判由主控/总管定。
