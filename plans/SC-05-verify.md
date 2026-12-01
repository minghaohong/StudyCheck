# SC-05 学生身份与设备令牌改造 · 核查表

> 负责人：洪铭浩｜优先级：P1｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 用学生 A 的令牌提交并在请求体里写学生 B 的姓名，记录仍归属 A（或被拒绝）。 | 用例：A 令牌 + body 写 B，查库归属 | `receiver/test_device_auth.py` 12 项 E2E（`hmh_1130/08.md:74-78`） | PASS | verify-conclusions agent | 2026-12-01 |
| 2 | 教师在后台撤销某设备后，该设备在核验缓存过期后的请求返回 401，客户端提示重新激活。（口径已改，见备注：原任务书“下一次请求返回 401”按 2026-12-02 铭浩裁定改为本口径。） | 撤销后 `curl -i` 该设备令牌 | 2026-12-01 本地实跑：签发 200→提交 200（回执 SC-20261201-805D27）→教师撤销 200→65 秒后提交 `DEVICE_TOKEN_INVALID` + `needs_reactivation=True`→重新激活→再提交 200（回执 SC-20261201-BC10D9）；Django 日志 17:06:12 `POST /api/auth/device-tokens/verify/ 401`。撤销后立即提交仍 200（回执 SC-20261201-4B7BB1）是设计行为：接收端 `receiver/device_auth.py:15` 注释写明“通过缓存 60 秒（撤销最多 60 秒后生效）”，`VERIFY_CACHE_POSITIVE_TTL_SECONDS = 60.0`（:35），2026-12-02 在 MING 源码当场复核未变。客户端提示的判定输入已验到（`build_submission_center()` 返回 `needs_reactivation=True` + `reactivation` 块，与 `v06.js:383/491` 读取条件一致）；前端接线总管验收通过（前端 358 passed、node 行为 32/32）。残留：横幅像素级显示未目视（只验到判定输入 payload），待真机/live-browser 看一眼，不阻塞本项（见备注）。（docs/evidence/SC-05/local-backend-eval-20261201.md；驱动 sc05-chain.py EXIT=0；裁定证据 docs/evidence/SC-05/sc05-2-acceptance-20261202.md） | PASS | 总协调 | 2026-12-02 |
| 3 | 过渡期内老版本客户端仍能查看作业，但不能提交（返回明确提示），并有统计页显示还在用旧令牌的设备数。 | 老令牌 GET 作业 200 / POST 提交 4xx；统计页截图 | `token_stats` 已增加按 `device_id` 去重的 `devices_active` / `devices_revoked` 与学生覆盖口径；旧令牌无设备维度如实 `null` + 原因。测试 19 passed | PASS | WorkBuddy 主控 | 2026-12-01 |
| 4 | 先交设计文档并经评审，再写代码。 | `git log --diff-filter=A -- '*设计*'`；评审记录 | `docs/design/sc05-device-token-design-20261201.md` 已补模型/路径/差异/评审表；但评审人未签字，结论 BLOCKED；代码已先写，流程欠账无法事后消解 | BLOCKED | WorkBuddy 主控 | 2026-12-01 |

## 备注

- 本卡当前通过率：75.0%（PASS 3 / BLOCKED 1，计分 4）
- 验收原文出处：`sc_split/01_洪铭浩.md:91-94`（2026-11-21 项目任务书 第六部分）
- 2026-12-01 修订：#2/#3 已补实现与测试改 PASS；#4 只补设计文档，真人评审未签字，仍 FAIL。
- 2026-12-02 改判（A 组执行轮，铭浩“按照建议来”）：#2 按建议 A 接受≤60s 延迟改判 PASS——原验收“下一次请求返回 401”改为“核验缓存过期后的请求返回 401（通过缓存 TTL 60 秒，撤销最多 60 秒后生效）”，依据是接收端代码注释写明此为设计行为（`receiver/device_auth.py:15`、`VERIFY_CACHE_POSITIVE_TTL_SECONDS = 60.0`），且 2026-12-01 本地实跑链路在新口径下全通；横幅像素级显示仍未目视，列为残留（待真机/live-browser 看一眼），不阻塞本项——触发判定输入已验到，前端接线已过（358 passed、node 32/32）。#4 仍 BLOCKED，等真人评审签字。
- 剩余动作：红级 UI 激活入口已落盘（前端按钮待接）；真人评审签字；后续统一回执 401 文案。
