# SC-04 错误回传服务端（接收、聚合、查看） · 核查表

> 负责人：洪铭浩｜优先级：P0｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 同一异常上报 10 次，只显示 1 个指纹，计数为 10。 | 循环 10 次 POST `/api/client-errors/` 后查库/页面 | "显示"属聚合视图（黄恩琪 H2/H3 分工）；存储侧 `test_same_crash_10_times_one_fingerprint_count_10` 在（`telemetry/tests.py:120`）；PDF 审计口径记 N/A（聚合侧随 H2/看板验收） | N/A | verify-conclusions agent | 2026-12-01 |
| 2 | 超过频率限制返回 429；未带令牌返回 401；上传超过 5MB 返回 413。 | `curl -i` 三个负例：超 30 条/小时、无令牌、>5MB zip | 429/413 已实现有测（`telemetry/views.py:145-154`、`:216-220`）；401 属 L3 接口边界，未取得验收级原始输出 | FAIL | verify-conclusions agent | 2026-12-01 |
| 3 | 日志包下载需要研发权限，普通教师账号访问返回 403。 | 教师账号 `curl -i` 下载同一包 | `telemetry/views.py:259-261` + `test_download_teacher_403_admin_200_anonymous_401`（`tests.py:209`），随本地 CI 后端 518 passed 全绿 | PASS | verify-conclusions agent | 2026-12-01 |
| 4 | 测试覆盖以上各项（至少 8 个测试）。 | `python manage.py test client_errors -v 2` | `telemetry/tests.py` 18 例（≥8）；本地 CI 后端 518 passed（`docs/evidence/SC-03/local-ci-rerun-20261201.md`） | PASS | verify-conclusions agent | 2026-12-01 |
| 5 | 数据保留 90 天，有自动清理命令 manage.py purge_client_errors。 | `python manage.py help purge_client_errors` | `telemetry/management/commands/purge_client_errors.py` 默认 90 天 + 专测（`tests.py:229`） | PASS | verify-conclusions agent | 2026-12-01 |

## 备注

- 本卡当前通过率：87.5%（进度报告 §二 总表）
- 验收原文出处：`sc_split/01_洪铭浩.md:71-75`（2026-11-21 项目任务书 第六部分）
- 口径提示：进度报告只计洪铭浩负责的存储/限流/保留/权限半边，聚合归黄恩琪、接口归廖一涵。
- 2026-12-01 核定小结：PASS 3（#3~#5）/ FAIL 1（#2，401 负例）/ N/A 1（#1）。剩余动作：L3 合入后补 401 负例原始输出；排定 purge 定时任务。
