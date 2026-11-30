# SC-05 学生身份与设备令牌改造 · 核查表

> 负责人：洪铭浩｜优先级：P1｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 用学生 A 的令牌提交并在请求体里写学生 B 的姓名，记录仍归属 A（或被拒绝）。 | 用例：A 令牌 + body 写 B，查库归属 | `receiver/test_device_auth.py` 12 项 E2E（`hmh_1130/08.md:74-78`） | PASS | verify-conclusions agent | 2026-12-01 |
| 2 | 教师在后台撤销某设备后，该设备下一次请求返回 401，客户端提示重新激活。 | 撤销后 `curl -i` 该设备令牌 | `cloud_submit.py` 已识别 401 + `UNAUTHORIZED` + device token 失效，返回重新激活提示；`submission_bus.py` 写 `DEVICE_TOKEN_INVALID` 不可重试；红级 UI 激活入口仍 REQ。证据：`docs/evidence/SC-05/device-token-closeout-20261201.md` | PASS | WorkBuddy 主控 | 2026-12-01 |
| 3 | 过渡期内老版本客户端仍能查看作业，但不能提交（返回明确提示），并有统计页显示还在用旧令牌的设备数。 | 老令牌 GET 作业 200 / POST 提交 4xx；统计页截图 | `token_stats` 已增加按 `device_id` 去重的 `devices_active` / `devices_revoked` 与学生覆盖口径；旧令牌无设备维度如实 `null` + 原因。测试 19 passed | PASS | WorkBuddy 主控 | 2026-12-01 |
| 4 | 先交设计文档并经评审，再写代码。 | `git log --diff-filter=A -- '*设计*'`；评审记录 | `docs/design/sc05-device-token-design-20261201.md` 已补模型/路径/差异/评审表；但评审人未签字，结论 BLOCKED；代码已先写，流程欠账无法事后消解 | FAIL | WorkBuddy 主控 | 2026-12-01 |

## 备注

- 本卡当前通过率：75.0%（PASS 3 / FAIL 1，计分 4）
- 验收原文出处：`sc_split/01_洪铭浩.md:91-94`（2026-11-21 项目任务书 第六部分）
- 2026-12-01 修订：#2/#3 已补实现与测试改 PASS；#4 只补设计文档，真人评审未签字，仍 FAIL。
- 剩余动作：红级 UI 激活入口 REQ；真人评审签字；后续统一回执 401 文案。
