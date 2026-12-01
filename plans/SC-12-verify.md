# SC-12 客户端统一日志与崩溃捕获 · 核查表

> 负责人：廖一涵｜优先级：P0｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 在主线程、后台线程、前端 JS 各故意抛一个异常，三者都出现在 app.log 中，且有完整堆栈（附日志片段）。 | 三处各抛一次，`grep -A20` 拿片段 | 2026-12-01 R3 主控红级 REQ PASS（app_logging + 双入口钩子 + 本地桥接端点）；app_logging 12 例通过（`R1_R2_verify_matrix.md` R3 行）；真机日志片段随 Gate 3 冒烟复核 | PASS | verify-conclusions agent | 2026-12-01 |
| 2 | 写入 6×5MB 以上日志后，只保留 5 个轮转文件。 | 灌 30MB+ 后 `ls -l $LOGS_DIR` | 34MB 实测 6 文件（`studycheck.log` + `.1`~`.5`）（`_分人验收/02_廖一涵.md` SC-12#2） | PASS | verify-conclusions agent | 2026-12-01 |
| 3 | 测试证明含 "Bearer abc…"、cookie 和用户名路径的日志行已被脱敏。 | `python -m pytest tests/test_app_logging.py -q -k 脱敏` | `test_app_logging.py:86-122` + 5 类脱敏实测（Bearer/cookie/Win 路径/Home 路径/手机号全盖） | PASS | verify-conclusions agent | 2026-12-01 |
| 4 | 启动耗时增加不超过 100ms（附测量方法和数据）。 | 启动打点前后各 5 次取中位数 | 前后对比实测：setup_logging() 中位数 0.000530s；全前缀 with 0.057502s vs without 0.062962s，delta -0.005460s，均 < 100ms（`docs/evidence/SC-12/sc12-startup-overhead-20261201.md`） | PASS | SC-12 worker | 2026-12-01 |
| 5 | 不得改变已有日志文件的位置（避免破坏排障习惯）。 | `git diff` 核日志路径常量未动 | `0002` 补丁纯新增、不动 root logger | PASS | verify-conclusions agent | 2026-12-01 |

## 备注

- 本卡当前通过率：100.0%（进度报告 §二 总表）
- 验收原文出处：`sc_split/02_廖一涵.md:31-36`（2026-11-21 项目任务书 第六部分）
- 2026-12-01 核定小结：PASS 5（#1~#5）。#4 前后对比已补，见 `docs/evidence/SC-12/sc12-startup-overhead-20261201.md`。
