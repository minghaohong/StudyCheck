# SC-44 视频可播放率 · 核查表

> 负责人：黄君御｜优先级：P2｜复核人：SC-44 worker（Muse 子代理）｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 6 类失败分类统计（视频播放失败按 6 类分类并统计） | 跑 `dashboard/playback_rate.py` 分类逻辑 + fixture 回归 | `dashboard/playback_rate.py`（`classify_event` / `classify_counts`，6 类闭合：三值原因码 + 未知原因码 + client_crash + other_error 预留类）；h2 fixture 234 条分类精确值：invalid_video_link 31、video_unavailable 17、non_video_direct_link 16、unknown 0、client_crash 170、other_error 0；证据：`docs/evidence/SC-44/sc44-playback-rate-20261201.md` §2–§3 | PASS | SC-44 worker | 2026-12-01 |
| 2 | 每周修复 Top3（每周输出修复 Top3） | 用 H2 fixture 跑 `weekly_top3` 生成 3 周 Top3 样例输出 | `dashboard/playback_rate.py`（`weekly_top3`，ISO 周一切分、count 降序、并列按 class 键升序）；样例：`docs/evidence/SC-44/sc44-weekly-top3-sample-20261201.json`（3 周：11-16 周 75 条、11-23 周 125 条、11-30 周 34 条；Top1 均为 client_crash）；**样例是造数据，仅演示生成逻辑，不是真实统计值**；证据：`docs/evidence/SC-44/sc44-playback-rate-20261201.md` §4 | PASS | SC-44 worker | 2026-12-01 |
| 3 | 灰度用户首次可播放率有统计值（需要真实灰度数据） | 核查事件层有无播放尝试/成功事件与灰度数据 | **无统计值，不硬编**。两重缺口：① 事件层只有 log / crash / video_error，没有任何播放尝试/成功事件（契约 §3 与 telemetry_sink 均无），“首次可播放率 = 首次播放成功 / 首次播放尝试”缺分母与分子；② 灰度未跑（0.13.0 上线冻结；SC-34 #5 同款 BLOCKED：缺测试服/生产灰度真实数据）；`first_playable_rate` 扫不到尝试类事件即返回 rate=None + 缺口原因（已测试）；证据：`docs/evidence/SC-44/sc44-playback-rate-20261201.md` §5 | BLOCKED | SC-44 worker | 2026-12-01 |
| 4 | 第 4 周比第 2 周提升（需要连续数周真实数据） | 核查有无连续数周真实观测 | **无比较可做**。灰度未跑，无第 2 周/第 4 周真实观测点；`week_over_week_delta` 只比失败事件数、且两周缺一即返回 reason=missing_week（已测试）。fixture 的 3 周（11-16/11-23/11-30）是造数据，且 11-30 周只有 11-30 当天、不完整，首末周 delta −41 不能读作“提升”；证据：`docs/evidence/SC-44/sc44-playback-rate-20261201.md` §5 | BLOCKED | SC-44 worker | 2026-12-01 |
| 5 | 每个修复有回归测试 | 跑新增测试（pytest 与 manage.py test 双路径） | `dashboard/tests_playback_rate.py` 17 项全过：pytest `17 passed in 0.04s`（exit 0）；`manage.py test dashboard.tests_playback_rate -v 1`（DJANGO_DEBUG=false + 假密钥 + 临时库）`Ran 17 tests in 0.005s OK`（exit 0）；覆盖分类三键兜底、未知原因码、周切分、Top3 排序与并列、周间 delta、缺口判定、h2 fixture 精确回归、负例 fixture 全进 unknown 类；证据：`docs/evidence/SC-44/sc44-playback-rate-20261201.md` §6 | PASS | SC-44 worker | 2026-12-01 |

## 备注

- 口径来源：5 条验收标准按 `docs/evidence/PDF_COVERAGE_20261201.md` 摘要（SC-44-1~5）；任务书原文在 `文件库/板块交付/20261125_任务书/05_黄君御_任务书_v2_20261125.md` 与 `00_分工总表_20261125.md` 里只写到“SC-44 只做 SC-12 日志口径，统计口径走黄君御 metrics.md；本期不做每周修 Top3”——**本次实现与任务书 v2“本期不做”口径冲突，是按总协调 2026-12-01 任务执行的**，建议总管确认是否同步更新任务书口径（或把本次实现记为“提前做、待上线”）。
- 依赖已满足：SC-12 日志落地 5/5 PASS（`plans/SC-12-verify.md`）；SC-34 看板读 `telemetry.ClientEvent` 真实入库数据、21 测试全过（`docs/evidence/SC-34/sc34-1-blocked-verify-20261201.md`）。SC-44 分类层直接复用同一事件形态，未另造数据源。
- 6 类分类法未另造一套：三值原因码来自 `docs/client_errors_api.md` §3（L4 约定），兜底键顺序与 `dashboard/repair_queue.py` 一致（failure_reason → reason_code → reason），失败事件集合与 `dashboard/error_analytics.py` 的 ERROR_EVENT_TYPES 一致。
- 3/4 解锁条件：① 灰度跑起来（测试服/生产灰度用户真实事件流入，两个版本同时有数据）；② 客户端上报首次播放尝试/成功事件（新 event_type，如 video_played）+ 灰度 cohort 标识；③ 连续观测：第 2 周与第 4 周两个观测点齐了才能比提升。② 是新增埋点需求，需铭浩/廖一涵拍板（L3 客户端侧）。
- 本卡当前通过率：3/5（#1、#2、#5 PASS；#3、#4 BLOCKED）。
- 未动项：未改任何红级文件；未提交 git；未动生产服务与数据库；未生成/停用任何令牌；未建 PR；未碰 `docs/handover/*`；未改 `docs/evidence/PDF_COVERAGE_20261201.json/.md`。
