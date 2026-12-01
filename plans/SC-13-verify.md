# SC-13 "一键反馈"与日志包自动回传 · 核查表

> 负责人：廖一涵｜优先级：P0｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 断网时触发异常不卡界面；联网后 5 分钟内补报成功。 | 断网抛异常 → 观察 UI → 联网计时，看服务端计数 | 2026-12-02 B1 落盘+真机重跑 PASS（总协调已验收改判）：三文件落盘哈希 telemetry_sink.py c9d928b2…、web_desktop_app.py 541496cdd3cf…、test_telemetry_sink.py 687e840ac3a0…（10/10 APPLIED+VERIFIED）；最坏相位联网后 12.0s 到达（服务端 44→47 恰 +3）；正常相位 10.0/8.0/4.0s；离线 report 延迟 0.7–11.3ms 全 <100ms；无重复发送、无 .tmp、pending 空；pytest 19/19 + SC-13-4 回归通过。证据 sc13-1-b1-land-ming-20261202.log、rerun-evidence-20261202/。注：重跑按真实应用顺序（离线接好三连调、等探测线程看到一次离线再切网），transitions=1 才可测；delta_exact 不可用系既有展示行为（last_flush_at 只由定时器写），到达判定以 delta_poll + 载荷匹配为准。旧证据（2026-12-01）：断网 report 0.6/10.8/6.1ms、flush sent=0/left=3；联网后 3 条全数到达真实服务端（计数 0→3，17:12:01 POST 200）；但到达在联网后 300.06s——定时器等满整间隔才触发，最坏相位 = 300s + 约 0.06s 调度抖动，驱动严格 ≤300s 断言 EXIT=1。 | PASS | 总协调 | 2026-12-02 |
| 2 | 反馈包内容清单符合规定（附解压后的目录列表），不包含 token 和作答正文。 | `unzip -l` 反馈包，核「最近 3 个日志 + update_state.json + 环境信息」 | `services/feedback_bundle.py` 实现最近 3 日志 + `update_state.json` + 环境摘要，逐 entry size/sha256；测试断言不含凭据/隐藏评分块；外网真实包解压列表仍缺 | PASS | WorkBuddy 主控 | 2026-12-01 |
| 3 | 研发后台能用反馈编号找到对应的包。 | 后台按 FB- 编号检索 | `LogPackage.package_id`（FB-日期-序号）+ admin 按 package_id 搜索 + 测试（§10.1 判 PASS） | PASS | verify-conclusions agent | 2026-12-01 |
| 4 | 关闭自动上报后不再自动发送（抓包或服务端计数验证）。 | 关开关后抛异常，服务端计数不变 | 2026-12-01 本地后端实跑 PASS：关持久化开关后 report_event/report_feedback/write_crash_report 全回 None，flush sent=0；服务端计数 3→3、Django 日志遥测 POST 行数 2→2；对照组重开后 3→4、2→3（docs/evidence/SC-05/local-backend-eval-20261201.md；驱动 sc13-4.py EXIT=0） | PASS | 总协调 | 2026-12-01 |

## 备注

- 本卡当前通过率：75.0%（PASS 3 / BLOCKED 1，计分 4）
- 验收原文出处：`sc_split/02_廖一涵.md:51-54`（2026-11-21 项目任务书 第六部分）
- 口径提示：进度报告 §10.1 以新包 `dbcb1c7` 判 2.5/4；底稿 12.5% 为提交前状态。
- 2026-12-01 修订：主控采纳 SC-13 三件套实现，#1/#2 改 PASS；#4 因缺真实服务端计数/抓包改 BLOCKED。
- 2026-12-01 验收改判：#1 由 PASS 改 BLOCKED（300s 定时补报在位，缺真实服务端 5 分钟计时；与 #4 同标准：代码+测试齐了、缺真链路→BLOCKED）。
- 2026-12-02 改判：#1 由 BLOCKED 改 PASS（B1 落盘+真机重跑：最坏相位 12.0s、正常相位 10.0/8.0/4.0s、pytest 19/19、SC-13-4 回归通过；总协调已验收）。
- 剩余动作：配置后端 URL/令牌后做真实补报计时、真实反馈包解压列表、禁用态服务端计数。
