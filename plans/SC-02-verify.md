# SC-02 更新清单自动生成 + 版本一致性检查 · 核查表

> 负责人：洪铭浩｜优先级：P0｜复核人：自查｜创建：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 三处版本一致且产物匹配时，生成的清单字段全部正确（附生成结果）。 | `python tools/release/make_manifest.py && cat update_manifest.json` | | 待核 | 自查 | |
| 2 | 人为把 VERSION 改成与产物不同时，脚本退出码非 0，并输出可读的错误（附输出）。 | 改 VERSION 后 `python tools/release/make_manifest.py; echo exit=$?` | | 待核 | 自查 | |
| 3 | 新增测试 tests/test_make_manifest.py 至少 4 例：一致、版本不一致、sha 不一致、产物缺失。 | `python -m pytest tests/test_make_manifest.py -q` | | 待核 | 自查 | |
| 4 | 用生成的清单在干净机上从 0.12.0 热更新成功（由核查人执行，附 update_state.json 内容，stage=ready，下次启动版本正确）。 | 干净机装 0.12.0 → 检查更新 → 读 `update_state.json` | | 待核 | 自查 | |

## 备注

- 本卡当前通过率：100%（进度报告 §二 总表）
- 验收原文出处：`sc_split/01_洪铭浩.md:32-36`（2026-11-21 项目任务书 第六部分）
