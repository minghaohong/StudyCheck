# SC-44 视频可播放率：分类统计 + 每周 Top3（2026-12-01）

> 分支 release/0.13.0，HEAD b423cca｜执行人：SC-44 worker（Muse 子代理）｜日期：2026-12-01
> 结论先行：SC-44-1/2/5 已实现并实测通过；SC-44-3/4 BLOCKED（缺真实灰度数据 + 缺播放尝试/成功事件埋点），未硬编任何统计值。
> 口径来源：5 条验收标准按 `docs/evidence/PDF_COVERAGE_20261201.md` 摘要；任务书原文见 `文件库/板块交付/20261125_任务书/05_黄君御_任务书_v2_20261125.md`（§一、§七）与 `00_分工总表_20261125.md:106`——任务书 v2 写的是“SC-44 本期不做，只保留日志埋点，不做每周修 Top3”，本次实现是按总协调 2026-12-01 任务执行的，与任务书 v2 口径冲突，见 `plans/SC-44-verify.md` 备注。

## 1. 摸底：失败事件现在长什么样

事件形态（`telemetry/models.py`，`ClientEvent`）：

| 字段 | 说明 |
|---|---|
| `event_type` | 三值：`log` / `crash` / `video_error`（`ClientEvent.EventType`） |
| `payload` | JSON 对象，事件内容（服务端只存不校验） |
| `student_id` / `machine_id` / `assignment_id` / `app_version` | 学生 ID（不含姓名/学校）、匿名机器 ID、作业 ID、客户端版本 |
| `fingerprint` / `dedup_key` / `correlation_id` | 指纹（sha1）、幂等键、反馈工单关联 ID |
| `client_event_at` / `created_at` | 客户端事件时间 / 服务端接收时间（+08:00 口径） |

`video_error` 的 payload（`docs/client_errors_api.md` §3，L4 约定；上报端 `03_前端/services/telemetry_sink.py` 的 `report_video_error` 一致）：`{course, bvid, p, failure_reason}`，原因码仅三值：

- `invalid_video_link`（无效视频链接）
- `video_unavailable`（视频不可用）
- `non_video_direct_link`（非视频直链）

`crash` 的 payload：契约写的是 `{app_version, os, traceback, recent_actions}`；实测 H2 fixture 里的 170 条 crash 实际键为 `{device_id, exc_type, traceback}`——与契约 §3 不完全一致（数据质量观察，不影响本次分类：crash 类只按事件类型归类，不读 payload 细节）。

既有聚合层（复用，不另造一套）：
- `dashboard/error_analytics.py`（SC-34）：`ERROR_EVENT_TYPES = {error, crash, video_error}`；错误率 = 该版本 error/crash/video_error 事件数 / 该版本全部 telemetry 事件数；`top_fingerprints` / `trend` / `affected_students` / `compare_versions` / `default_version_pair`。21 测试全过（2026-12-01 实跑，见 `docs/evidence/SC-34/sc34-1-blocked-verify-20261201.md`）。
- `dashboard/repair_queue.py`（H2 待修复清单）：原因码主因优先级 `video_unavailable > non_video_direct_link > invalid_video_link`；契约键 `failure_reason`，兜底 `reason_code` → `reason`；`invalid_reason` 计数（原因码非法/缺失）。
- 依赖状态：SC-12 日志落地 5/5 PASS（`plans/SC-12-verify.md`）；SC-34 看板读 `ClientEvent` 真实入库数据（非 fixture），#5 BLOCKED 只缺真实灰度数据 + 教师浏览器 GUI。

## 2. SC-44-1：6 类失败分类法

分类法对齐现有键名，未另造一套。闭合性：每个 error/crash/video_error 事件恰落一类；`log` 事件不是失败，不计入分类（单独计数备查）。

| # | 类别 key | 含义 | 判定（按现有键名） |
|---|---|---|---|
| 1 | `video_unavailable` | 视频不可用 | video_error 且原因码 = video_unavailable |
| 2 | `non_video_direct_link` | 非视频直链 | video_error 且原因码 = non_video_direct_link |
| 3 | `invalid_video_link` | 无效视频链接 | video_error 且原因码 = invalid_video_link |
| 4 | `video_error_unknown_reason` | 原因码缺失或未知 | video_error，但经 `failure_reason` → `reason_code` → `reason` 三键兜底后仍无有效三值码（与 repair_queue 的 `invalid_reason` 同口径） |
| 5 | `client_crash` | 客户端崩溃致播放中断 | event_type = crash。事件层没有“是否发生在播放中”的字段，故本类按事件类型归类，不假装能区分 |
| 6 | `other_error` | 其他错误类型（预留） | event_type = error。error_analytics 已预留该类型，当前 `ClientEvent.EventType` 枚举里尚无此值，今日计数恒为 0；口径先立住，未来新增类型直接落入，不用改分类法 |

实现位置：`源码工作区/v0714-independent-20261024/02_后端/homework_web/dashboard/playback_rate.py`（新文件，纯函数，不查库、不依赖 Django ORM、不读 fixture）：
- `classify_event(event)`：单个事件归类，非失败事件（log / 未知类型）返回 None。
- `classify_counts(events, version=None)`：6 类全列（计数 0 也列出），每类含 count / share_pct（占总失败数，两位小数）/ affected_students（student_id 去重，空白不计，与 error_analytics 同口径）；另出 `total_events` / `total_failures` / `excluded_log_events` / `excluded_unknown_type_events`。
- `weekly_top3(events, version=None, limit=3)`：按 ISO 周聚合（周一为始，+08:00），每周 Top `limit` 条，按 count 降序、并列按 class 键升序（输出稳定）；每条含 class / label / count / share_pct / affected_students。
- `week_over_week_delta(weekly, week_a, week_b)`：两周失败总数变化（b − a）+ direction；任一周缺失 → delta/direction 为 None，reason=`missing_week`。
- `first_playable_rate(events)`：缺口判定，见 §5。
- `build_weekly_report(events)` / CLI：`python -m dashboard.playback_rate --sample=<fixture> --out=<json>`，输出自带 fixture 来源标注。

## 3. SC-44-1 实测：H2 fixture 分类数（造数据回归值）

用仓库内 H2 fixture（`02_后端/homework_web/fixtures/h2_error_fixture.json`，原注“全部为造数据，姓名位置用 student_id 占位，不含任何真实学生信息。234 条 = 64 条视频事件 + 170 条 crash 事件”）跑 `classify_counts`：

| 类别 | count | share_pct | affected_students |
|---|---|---|---|
| video_unavailable | 17 | 7.26 | 12 |
| non_video_direct_link | 16 | 6.84 | 14 |
| invalid_video_link | 31 | 13.25 | 21 |
| video_error_unknown_reason | 0 | 0.0 | 0 |
| client_crash | 170 | 72.65 | 44 |
| other_error | 0 | 0.0 | 0 |
| **合计** | **234** | 100 | — |

total_events=234，total_failures=234，excluded_log_events=0，excluded_unknown_type_events=0。以上是 fixture 回归值（测试里写死断言，见 §6），不是真实统计值。

## 4. SC-44-2：每周修复 Top3 样例输出

样例输出：`docs/evidence/SC-44/sc44-weekly-top3-sample-20261201.json`（2026-12-01 16:24 生成，234 条 fixture 事件；文件内 `source.kind=fixture`，注明“全部为造数据，不是真实灰度统计值；仅演示分类与 Top3 生成逻辑”）。fixture 事件日期 2026-11-17~11-30，分属 3 个 ISO 周：

| 周（周一~周日） | total_failures | Top1 | Top2 | Top3 |
|---|---|---|---|---|
| 2026-11-16 ~ 11-22 | 75 | client_crash 49（65.33%，29 人） | non_video_direct_link 10（13.33%，9 人） | invalid_video_link 8（10.67%，7 人） |
| 2026-11-23 ~ 11-29 | 125 | client_crash 92（73.6%，40 人） | invalid_video_link 21（16.8%，15 人） | video_unavailable 7（5.6%，7 人） |
| 2026-11-30 ~ 12-06 | 34 | client_crash 29（85.29%，未单列） | invalid_video_link 2 | video_unavailable 2（与 invalid 并列，按 class 键升序排后） |

注意：11-30 周只有 11-30 当天 34 条数据、不是完整周；首末周失败数 delta −41（75 → 34）是 fixture 数字，不能读作“提升”，见 §5。生成命令：

```bat
cd 02_后端\homework_web
D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe -m dashboard.playback_rate --sample=fixtures/h2_error_fixture.json --out=..\..\..\..\docs\evidence\SC-44\sc44-weekly-top3-sample-20261201.json
```

## 5. SC-44-3/4：缺口说明与解锁条件

### SC-44-3 灰度用户首次可播放率有统计值——BLOCKED，无统计值

两重缺口，缺一不可：

1. **事件层缺分母与分子**。首次可播放率 = 首次播放成功人次 / 首次播放尝试人次。当前事件空间只有 log / crash / video_error，没有任何播放尝试/成功事件（`client_errors_api.md` §3 与 `telemetry_sink.py` 均无此类上报；`telemetry_sink.py` 只有 `report_event` / `report_video_error` / `report_feedback` / crash 包）。只拿失败事件算不出“可播放率”——失败数下降不等于可播放率上升（分母可能是尝试量本身在变）。`first_playable_rate` 的行为：扫描输入，扫不到尝试类事件即返回 `{"rate": None, "reason": "no_playback_attempt_events", "attempts": 0, "successes": 0}` + 解锁条件（已测试，见 §6）。
2. **灰度未跑**。0.13.0 上线冻结（全部做到位、验到位，不发版、不部署、不动生产）；SC-34 #5 同款 BLOCKED：缺测试服/生产灰度真实数据（两个版本同时有真实事件流入）+ 教师浏览器 GUI。没有灰度 cohort，就没有“灰度用户”这个分母人群。

### SC-44-4 第 4 周比第 2 周提升——BLOCKED，无比较可做

灰度未跑，无第 2 周/第 4 周真实观测点。`week_over_week_delta` 只比较失败事件数，且两周缺一即返回 reason=`missing_week`（已测试）。fixture 的 3 周不是真实观测，更不能当第 2/4 周：① 全是造数据；② 11-30 周不完整（只有 1 天）；③ fixture 里失败数上升（75 → 125）主要反映造数据量本身在变，与真实播放质量无关。

### 解锁条件（按顺序）

1. 灰度跑起来：测试服/生产灰度用户真实事件流入，两个版本同时有数据（与 SC-34 #5 同一解锁条件；拍板人：铭浩）。
2. 客户端上报首次播放尝试/成功事件：新增 event_type（如 `video_played` / `playback_start` / `playback_success`）+ 灰度 cohort 标识（新增埋点；拍板人：铭浩/廖一涵 L3 客户端侧；`first_playable_rate` 已预留 `PLAYBACK_ATTEMPT_EVENT_TYPES` 集合，埋点落地后直接扩这里）。
3. 连续观测：第 2 周与第 4 周两个观测点齐了，才能按同一口径比提升（观测点责任人：黄君御）。

## 6. SC-44-5：回归测试（17 项，全过）

测试文件：`源码工作区/v0714-independent-20261024/02_后端/homework_web/dashboard/tests_playback_rate.py`（新文件，`unittest.TestCase`，pytest 与 `manage.py test` 双路径可跑；不需数据库、不碰生产）。

| 命令（MING，2026-12-01 实跑） | 结果 |
|---|---|
| `D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe -m pytest dashboard/tests_playback_rate.py -q -p no:cacheprovider`（工作目录 `02_后端/homework_web`） | `17 passed in 0.04s`，exit 0 |
| `DJANGO_SECRET_KEY=ci-test-only-dummy-secret-key-not-for-production-20261201 DJANGO_DEBUG=false DJANGO_DATABASE_PATH=%TEMP%\sc44-test-db.sqlite3 REVIEW_DATABASE_PATH=%TEMP%\sc44-review.db python.exe manage.py test dashboard.tests_playback_rate -v 1` | `Found 17 test(s)`，`System check identified no issues`，`Ran 17 tests in 0.005s OK`，exit 0 |

覆盖（17 项）：
- 三值原因码归类；三键兜底顺序 failure_reason > reason_code > reason（与 repair_queue 一致）；
- 原因码缺失/空串/非法值 → video_error_unknown_reason；crash → client_crash；log 不计入；error → other_error；未知类型不计入；
- classify_counts 总量/占比/受影响学生去重（空白不计）/版本过滤/空输入（share 为 None）；
- weekly_top3：ISO 周切分（周日 11-22 与周一 11-23 分属两周）、Top3 排序与并列稳定（count 相同按 class 键升序）、limit、空输入；
- week_over_week_delta：两周齐全出 delta 与 direction（down/flat）；缺一周 reason=missing_week；
- first_playable_rate：fixture 与空输入均返回 rate=None + reason=no_playback_attempt_events；
- 回归：h2 fixture 234 条分类精确值（31/17/16/0/170/0）与 3 周划分（11-16/11-23/11-30，周合计 234）；负例 fixture 3 条非法原因码全进 unknown 类。

## 7. 改判建议（供总协调落盘 PDF_COVERAGE，不直接改该文件）

| 条目 | 现状 | 建议改判 |
|---|---|---|
| SC-44-1 | NOT RUN（5） | **PASS**：6 类分类统计已实现（新模块 `dashboard/playback_rate.py`），fixture 回归精确值 + 17 测试全过 |
| SC-44-2 | NOT RUN（5） | **PASS**：每周 Top3 生成逻辑已实现，3 周样例输出已生成（fixture 标注，非真实值） |
| SC-44-3 | NOT RUN（5） | **BLOCKED**：缺真实灰度数据 + 缺播放尝试/成功事件埋点；解锁条件见 §5 |
| SC-44-4 | NOT RUN（5） | **BLOCKED**：缺连续数周真实观测（第 2/4 周观测点）；解锁条件见 §5 |
| SC-44-5 | NOT RUN（5） | **PASS**：17 项回归测试双路径全过 |

另请总协调注意：任务书 v2（黄君御）写 SC-44“本期不做”，本次是按 2026-12-01 总协调任务提前做的 1/2/5；若采纳本次实现，建议同步更新任务书口径，或把本次实现记为“已做好、待上线”（与 M1–M9 的上线冻结口径一致：代码已做好，不发版、不部署、不动生产）。

## 8. 未动项与核对

- 未改任何红级文件（未碰 `homework_web/urls.py`、`homework_web/settings.py`、`dashboard/urls.py`、`migrations/**`、`web_desktop_app.py`、`desktop_app.py`、`web_ui_probe/index.html`、`.gitleaksignore`、`.git/**`）；未提交 git；未动生产服务与数据库；未生成/停用任何令牌；未建 PR；未碰 `docs/handover/*`；未改 `docs/evidence/PDF_COVERAGE_20261201.json/.md`。
- 新增文件（4 个）：`02_后端/homework_web/dashboard/playback_rate.py`、`02_后端/homework_web/dashboard/tests_playback_rate.py`、`docs/evidence/SC-44/sc44-weekly-top3-sample-20261201.json`、`docs/evidence/SC-44/sc44-playback-rate-20261201.md`；另 `plans/SC-44-verify.md`（核查表）。
- 核查表：`plans/SC-44-verify.md`（#1 PASS、#2 PASS、#3 BLOCKED、#4 BLOCKED、#5 PASS）。
