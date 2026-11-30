# R1/R2 机器判矩阵

| 卡 | 结论 | 说明 |
|---|---|---|
| R1-F1 gitleaks 归零 | FAIL | EXIT=1, baseline=58 |
| R1-F2 CHANGELOG | PASS | 0.12.1/0.13.0 均存在 |
| R1-F3 契约三份 | PASS | repair_queue fields=15 |
| R1-F4 verify 骨架 | PASS | count=24 |
| R1-E1 依赖锁定/bootstrap | FAIL | hardcoded=26317 |
| R1-B1 H2 清单导出 | PASS | 24 passed in 0.77s |
| R2-B2 SC-23 分母统一 | PASS | 两处私有过滤清零 |
| R2-B4 SC-31 指标 | PASS | 6 指标 / 30 字段 |
| R2-A1A2 telemetry 合并 | PASS | 静态判据通过；Django迁移/测试未纳入本脚本 |
| R2-B3 SC-33 接线 | PASS | 需三行对照与幂等测试另行复核 |
| R2-E2E3E4 CI 真跑 | PASS | CI 文本判据 |

生成命令：`python scripts/verify_r1r2.py`
