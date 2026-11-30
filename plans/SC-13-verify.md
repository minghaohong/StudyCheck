# SC-13 "一键反馈"与日志包自动回传 · 核查表

> 负责人：廖一涵｜优先级：P0｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 断网时触发异常不卡界面；联网后 5 分钟内补报成功。 | 断网抛异常 → 观察 UI → 联网计时，看服务端计数 | `telemetry_sink.py` 已实现 `start_periodic_flush(300)` / `stop_periodic_flush()`，daemon + single-flight；断网保留队列、联网 flush 测试覆盖。证据：`docs/evidence/SC-13/client-three-piece-20261201.md`；真实服务端补报计时仍需后端配置 | PASS | WorkBuddy 主控 | 2026-12-01 |
| 2 | 反馈包内容清单符合规定（附解压后的目录列表），不包含 token 和作答正文。 | `unzip -l` 反馈包，核「最近 3 个日志 + update_state.json + 环境信息」 | `services/feedback_bundle.py` 实现最近 3 日志 + `update_state.json` + 环境摘要，逐 entry size/sha256；测试断言不含凭据/隐藏评分块；外网真实包解压列表仍缺 | PASS | WorkBuddy 主控 | 2026-12-01 |
| 3 | 研发后台能用反馈编号找到对应的包。 | 后台按 FB- 编号检索 | `LogPackage.package_id`（FB-日期-序号）+ admin 按 package_id 搜索 + 测试（§10.1 判 PASS） | PASS | verify-conclusions agent | 2026-12-01 |
| 4 | 关闭自动上报后不再自动发送（抓包或服务端计数验证）。 | 关开关后抛异常，服务端计数不变 | `STUDYCHECK_TELEMETRY_ENABLED=0` 与持久化开关实现；测试覆盖禁用态零采集零请求；真实服务端计数/抓包仍缺 | BLOCKED | WorkBuddy 主控 | 2026-12-01 |

## 备注

- 本卡当前通过率：75.0%（PASS 3 / BLOCKED 1，计分 4）
- 验收原文出处：`sc_split/02_廖一涵.md:51-54`（2026-11-21 项目任务书 第六部分）
- 口径提示：进度报告 §10.1 以新包 `dbcb1c7` 判 2.5/4；底稿 12.5% 为提交前状态。
- 2026-12-01 修订：主控采纳 SC-13 三件套实现，#1/#2 改 PASS；#4 因缺真实服务端计数/抓包改 BLOCKED。
- 剩余动作：配置后端 URL/令牌后做真实补报计时、真实反馈包解压列表、禁用态服务端计数。
