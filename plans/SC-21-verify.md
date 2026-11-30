# SC-21 发版门禁清单与冒烟清单 · 核查表

> 负责人：冯思语｜优先级：P1｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 由另一名成员按清单独立执行一次 | 非本人执行 `docs/smoke_checklist.md`，全程不提问 | `docs/evidence/SC-WITNESS/H1_smoke.md`（2026-12-01：11/11 BLOCKED、0 PASS——当时清单未入库 + 无 GUI）；清单本体现已入库（`docs/smoke_checklist.md`，提交 `23ddfdd`，6900B）且无 GUI 预检 PASS（`docs/evidence/SC-21/smoke-precheck-20261201.md`）；但独立成员真机执行仍未发生 | BLOCKED | verify-conclusions agent | 2026-12-01 |
| 2 | 不需要询问任何人就能完成 | 执行过程零提问，记录中断点（若有） | 同上——执行未发生，"零提问"无从记录（H1 见证全程不提问但属静态探针，不构成冒烟执行） | BLOCKED | verify-conclusions agent | 2026-12-01 |
| 3 | 单次执行时间 ≤ 15 分钟 | 开始/结束时间戳 | 仅预算 570 秒（`smoke_checklist.md:27`）；无实测开始/结束时间戳 | BLOCKED | verify-conclusions agent | 2026-12-01 |

## 备注

- 本卡当前通过率：100%（严格 33.3%）（进度报告 §二 总表）
- 验收原文出处：`sc_split/03_冯思语.md:6`（2026-11-21 项目任务书 第六部分）
- 拆分说明：原文「验收：…；…」一句两段，按分号拆为 3 行。口径提示：§6.2 记 2/3 条 N/A，严格口径 33.3%。
- 2026-12-01 核定小结：BLOCKED 3（三行全部卡在"真人执行未发生"）。
- 可 PASS 部分（正文要求，未计入上表验收条）：清单文件与门禁文件本体已入库（`23ddfdd`）——11 步 S01–S11 三要素齐（`smoke_checklist.md:13-25`）、G01–G12 P0 清单（`docs/release_gate.md`），且无 GUI 前置预检 12 项中 11 项 PASS、仅版本一致性 BLOCKED（`smoke-precheck-20261201.md`，2026-12-01 04:46 重跑：清单/门禁/bootstrap/依赖锁/11 步完整/字段完整/P0 结构/端口探活/依赖导入/pytest/入口语法均 PASS；三处版本未打戳 0.13.0 vs 0.12.1）。PDF 审计口径将 #2/#3 记 N/A（需他人执行），本表按"真人执行未发生"判 BLOCKED，两口径并列、不互相替代。
- 剩余动作：独立成员按当前 `docs/smoke_checklist.md` 真机执行一次并签字，记录实测用时。
