# R1/R2 机器判矩阵

| 卡 | 结论 | 说明 |
|---|---|---|
| R1-F1 gitleaks 归零 | PASS | EXIT=0, baseline=215 |
| R1-F2 CHANGELOG | PASS | 0.12.1/0.13.0 均存在 |
| R1-F3 契约三份 | PASS | repair_queue fields=15 |
| R1-F4 verify 骨架 | PASS | count=24 |
| R1-E1 依赖锁定/bootstrap | PASS | hardcoded=0 |
| R1-B1 H2 清单导出 | PASS | 24 passed in 0.62s |
| R2-B2 SC-23 分母统一 | PASS | 两处私有过滤清零 |
| R2-B4 SC-31 指标 | PASS | 6 指标 / 30 字段 |
| R2-A1A2 telemetry 合并 | PASS | 静态=PASS, 迁移=PASS |
| R2-B3 SC-33 接线 | PASS | 需三行对照与幂等测试另行复核 |
| R2-E2E3E4 CI 真跑 | PASS | CI 文本判据 |
| R3-C1C2C3 客户端 telemetry | PASS | sink + JS 错误转发 + 证据 |
| R3-D2D3 反馈/难度 UI | PASS | categories=8, ui_markers=4 |
| R3 主控红级 REQ | PASS | app_logging + 双入口钩子 + 本地桥接端点 |
| R3-H1H2 隔离见证 | PASS | H1 11 步 BLOCKED 可见；H2 15/27/7 独立复算 |

生成命令：`python scripts/verify_r1r2.py`
