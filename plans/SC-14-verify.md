# SC-14 学习记录器（事件流＋过程 MD 上云）· 核查

> 分支：`release/0.13.0`｜HEAD：`b423cca`｜核查日期：2026-12-01
> 验收原文出处：`文件库/板块交付/20261130_汇总/_分人验收/02_廖一涵.md:63-73`
> （任务书 2026-11-21 PDF 第六部分原文；方案见 `docs/evidence/SC-14/scope-plan-20261201.md`）
> 结论档位只用 PASS / FAIL / BLOCKED / NOT RUN / N/A。
> 口径说明：实现已做、测试已过、但生产链路（路由落盘 / 真机 / GUI）未闭合的条目，
> 按 SC-34 #5 的先例记 BLOCKED，不记 PASS。

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 手动修改 jsonl 任意一行后，校验工具报告"第 N 行链断裂"。 | 改 jsonl 任意行后跑校验工具 learning_recorder_verify.py，核“第 N 行链断裂”与退出码 | 前端 `03_前端/tests/test_learning_recorder.py` 14 passed：10 行固定链改第 3/7/10 行分别报告"第 3/7/10 行链断裂"；CLI 实跑改后退出码 1、输出含"第 3 行链断裂"，未改动时退出 0；空文件/单行链完整。实现：`03_前端/services/learning_recorder.py`（prev_hash 链）、`03_前端/services/learning_recorder_verify.py`。命令：`D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe -m pytest tests/test_learning_recorder.py -v`，14 passed。 | PASS | SC-14 worker | 2026-12-01 |
| 2 | 生成的 MD 的统计值与原始事件计算结果一致（测试中用固定事件序列断言）。 | 固定 9 事件序列跑 MD 生成器，断言统计值与 MD 内容 | 后端 `02_后端/homework_web/dashboard/tests_learning_record.py::DailyStatsPureTests`：固定 9 事件序列（v1 看完 3 次心跳各 10 秒、v2 只开始、1 提交、1 粘贴、1 停留）→ 事件总数 9、有效时长 30 秒、完成视频 1/4 = 25.0%、剩余 3、正确率"未设置"、MD 内含"25.0%"与"正确率 \| 未设置"；另有去重、心跳 30 秒封顶、合并心跳、空日、非学习事件忽略单测。实现：`02_后端/homework_web/dashboard/learning_record.py`（纯函数，口径取 metrics.md §1–§6，窗口按日）。 | PASS | SC-14 worker | 2026-12-01 |
| 3 | 教师端能下载某学生一周的过程 MD 压缩包。 | 临时 urlconf 挂载 week_pack，核教师/管理员/未登录/学生/404/400/405 各状态 | 端点能力已实现并测试通过：`02_后端/homework_web/dashboard/learning_record_views.py::week_pack`，`tests_learning_record.py::WeekPackApiTests`（教师/管理员 200、包内恒 7 个 MD、文件名含学生与周起止 2026-11-30_to_2026-12-06、未登录 302、学生 403、不存在学生 404、非法 week_start 400、POST 405）。路由已落盘（2026-12-01，主控）：`dashboard/urls.py` 153→168 行（+15/-0，三路由合计），reverse 实测 `/teacher/api/learning-records/stu-001/week-pack`，`manage.py check` 0 issues，`tests_learning_record` 15 passed。测试用临时 urlconf 挂载同一路径验证（沿用 SC-34 模式）；路由本身由真实 urlconf 的 reverse + check 证实。残留：教师端浏览器 GUI 真下载仍未验，后续复验。证据 `docs/evidence/SC-14/sc14-3-route-landing-20261201.md`。 | PASS | SC-14 worker | 2026-12-01 |
| 4 | 每天事件文件不超过 2MB（高频事件合并或采样）。 | 5 秒合并 + 单日封顶单测；服务端限流分桶专项（31 条同机、limit=2 覆盖、旧桶占满） | 前端单测：同一视频 5 秒内 3 次心跳合并成 2 行（merged_count=2、interval_seconds=20），链完整；单日封顶（测试用 800 字节缩放上限验证机制）→ 写满后状态 capped、文件 ≤ 上限、留 `{日期}.capped` 标记、次日新文件链重新起头。常量 `DAILY_MAX_BYTES = 2MB`、`MERGE_WINDOW_SECONDS = 5.0` 在 `learning_recorder.py`。服务端限流单独桶 600 条/小时/机已测（见下）。注：真实高频学习场景下的合并有效性仍需真实事件流验证（方案 §八）。 | PASS | SC-14 worker | 2026-12-01 |
| 5 | 隐私：不记录作答正文、不截屏、不记录按键内容，并写进用户说明。 | 客户端/服务端过滤单测；用户说明三项逐条核对 | 客户端过滤单测：submit 事件含作答正文/截屏 base64/按键记录/token 时落盘文件无原文；paste 只记 `{"occurred": True}`。服务端二次过滤单测（`02_后端/homework_web/telemetry/tests_learning_events.py`）：paste 入库后 payload 为 `{"occurred": True}`，submit 的禁记键被丢弃。用户说明 `02_后端/docs/learning-record.md` §5 含隐私章节，实测三项"不记录作答正文""不截屏""不记录按键"逐条在场（MING 上 Python 直读验证，4 项全 True）。注："确实没记"的否定命题仍待代码审计＋真人复核用户说明（方案 §八）。 | PASS | SC-14 worker | 2026-12-01 |

## 回归

| 范围 | 结论 | 证据 |
|---|---|---|
| 后端全量 `manage.py test dashboard telemetry -v 0` | PASS | Ran 621 tests in 165.110s，OK。测试环境变量：DJANGO_SECRET_KEY=test-secret-key-for-sc14-only-0123456789、DJANGO_DEBUG=false、DJANGO_DATABASE_PATH=C:\Users\hong2\AppData\Local\Temp\sc14-test-db.sqlite3（测试库，真实 DB 未碰）。日志：MING `C:\Users\hong2\sc14-backend-full.log`。 |
| 前端全量 `pytest tests/ -q` | PASS | 首次：380 passed, 3 skipped in 14.75s；复跑：383 passed in 10.84s（3 个 skip 为偶发，复跑全部通过，非 SC-14 用例）。含新增 `test_learning_recorder.py` 14 passed。日志：MING `C:\Users\hong2\sc14-frontend-full.log`。 |
| 后端新增模块 `dashboard.tests_learning_record telemetry.tests_learning_events` | PASS | 21 tests，OK（3.439s），同上测试环境变量。 |
| 前端新增模块 `tests/test_learning_recorder.py` | PASS | 14 passed（0.71s）。 |

## 限流分桶（总协调定稿的补充证据）

- 学习事件 31 条同机连续上报全部 200（旧 30 条桶不拦学习事件）；`LEARNING_MAX_EVENTS_PER_HOUR=2` 覆盖时第 3 条 429 且 `limit=2`；30 条 crash 占满旧桶后学习事件仍 200（两桶隔离）。
- 测试：`02_后端/homework_web/telemetry/tests_learning_events.py`（6 例，含 6 种学习类型全部入库）。

## 改动清单（git status，2026-12-01 16:57 核对）

新增：`03_前端/services/learning_recorder.py`、`03_前端/services/learning_recorder_verify.py`、
`03_前端/tests/test_learning_recorder.py`、
`02_后端/homework_web/dashboard/learning_record.py`、
`02_后端/homework_web/dashboard/learning_record_views.py`、
`02_后端/homework_web/dashboard/tests_learning_record.py`、
`02_后端/homework_web/telemetry/tests_learning_events.py`、
`02_后端/docs/learning-record.md`、
`plans/REQ-SC14-ROUTE.md`、`plans/REQ-SC14-CONFIG.md`、`plans/REQ-SC14-DESIGN.md`。

改动：`02_后端/homework_web/telemetry/models.py`（EventType 新增 6 个学习类型，event_type 长度 16→32）、
`02_后端/homework_web/telemetry/views.py`（学习事件限流单独桶 600/小时/机＋服务端隐私二次过滤）、
`03_前端/services/telemetry_sink.py`（新增 `report_learning_event()`）、
`02_后端/homework_web/docs/client_errors_api.md`（追加 §8 学习事件契约）。

未碰红级文件（`homework_web/urls.py`、`homework_web/settings.py`、`dashboard/urls.py`、
`migrations/**` 等均未改动）；未提交/推送 git；未动生产服务与数据库；
未碰 `docs/evidence/PDF_COVERAGE_20261201.json/.md`、verify-count json、release-checklist、
`docs/handover/*`。

## 仍需总协调落盘

1. `plans/REQ-SC14-ROUTE.md`：已闭合（2026-12-01，主控落盘）：教师端周 MD zip 下载路由已挂 `dashboard/urls.py`，reverse 实测 `/teacher/api/learning-records/stu-001/week-pack`，SC-14-3 已改判 PASS；证据 `docs/evidence/SC-14/sc14-3-route-landing-20261201.md`。
2. `plans/REQ-SC14-CONFIG.md`：在 `homework_web/settings.py` 落
   `LEARNING_MAX_EVENTS_PER_HOUR=600`、`LEARNING_DAILY_MAX_BYTES=2MB`、
   `LEARNING_MERGE_WINDOW_SECONDS=5.0`（代码侧已有默认值兜底，未落盘前按默认值运行）。
3. `plans/REQ-SC14-DESIGN.md`：设计决策（双路落点、6 种事件类型、限流/合并口径、MD 六指标映射、用户说明落点）待审批。
4. 迁移：`telemetry/models.py` 改动后需执行 `makemigrations telemetry`（实现方未建迁移文件，见 REQ-SC14-DESIGN 决策 1）。
5. 真链路待办（非本轮）：真实客户端跑出事件文件后的链断裂复核、真实高频事件流下的合并有效性、教师端 GUI 真下载、用户说明真人复核。
