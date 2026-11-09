# StudyCheck 夜间开发与验收结果（2026-10-29）

> 执行：单一会话连续开发，未并行改同一模块｜时间：2026-10-29 01:55 – 03:00（Asia/Hong_Kong）
> 依据：`StudyCheck_WorkBuddy方向纠正与验收方案_20261029.md`、夜间总提示词、用户反馈汇总 docx
> 状态口径：待定位／已定位／已修未测／测试通过／已部署／真实流程验收通过／外部阻塞

---

## 一、结论先行

1. **线上后端已从 050 升到 051**（`sc-20261029-051-identity`），无数据库迁移，旧客户端写入实测通过。
2. **纠正了 0.9.8 的一个规则越界**：隔天重看不再自动发新 20 分钟窗口，改为「过期冻结 + 已保存内容仍可提交 + 补写走教师审批」。
3. **「评分消失」找到了两条真实成因并修掉**：本地同内容重查失败会整行覆盖已通过记录；前端按作业名合并云端状态，导致同一天两份提交互相串状态。
4. **「翻旧账」修掉了**：自查只审「本次新增/修改」的视频，已通过且没改的直接跳过，改过的照常重查。
5. **身份与回执都加了严格性**：`姓名@学校` 能补位但留痕；跨校同名拒绝回显；回执只有 `strict` 才能被客户端当成「交上了」。
6. **客户端 0.9.9 已构建**（安装包 + 便携包），自检通过、真实进程启动后**不再用占位身份请求云端**。
7. **没有切公网更新清单**（当前仍 0.8.7）：真实 UI 双视频流程与图片/AI 自查因 Codex 代理 502 无法验收，按规则不发布。

---

## 二、问题状态表

| # | 问题 | 状态 | 证据 |
|---|---|---|---|
| 1 | 自查跨任务误报（翻旧账，CvBN/🌻） | **测试通过**（单元/隔离），真实 UI 未验收 | `test_v099_self_check_scope.py` 7 passed；`learning/day_submit_store.py::_passed_and_unchanged` |
| 2 | 提交记录 / 评分未落地（闪闪、CvBN） | **测试通过**，真实 UI 未验收 | `test_v099_score_preservation.py` 4 passed；`tests/frontend/merge-results.test.js` 5 passed |
| 3 | 「8 个查询接口 200」不足以证明旧版能提交 | **真实流程验收通过（写入路径）** | 旧版真实 POST 落库、反查 strict、按身份查询、库内有行、清理 1→0 |
| 4 | 0.9.8 隔天自动开新窗口绕过限时 | **测试通过**，跨天真实 UI 未验收 | 回退代码 + `test_v098_answer_window_rollover.py` 5 passed |
| 5 | 身份补位可能跨校同名串数据 | **已部署 + 线上实测通过** | 精确 2 条；`@` 写法 2 条且 `normalized=True`；独立学院 0 条 + `SCHOOL_MISMATCH`；不带学校多校同名 → `AMBIGUOUS_IDENTITY` |
| 6 | 回执放宽后可能命中错误历史记录 | **已部署 + 线上实测通过** | `strict=True` 仅提交号精确命中；作业名前缀/学校放宽一律 `strict=False`，客户端拒绝据此确认成功 |
| 7 | 看板「众数日」用 set 丢次数 | **已部署 + 测试通过** | `evidence_dates` 改 list；新增用例 10-26×5 > 10-28×4 时锚点必须 10-26；线上 10-28/10-29 均 13/10/7/3/1/2 |
| 8 | 图像识别不准 / 未送入模型 | **外部阻塞（未验证）** | Codex 代理 502，无法真实调用；未改动该路径，也未把它标成通过 |
| 9 | 多版本 42 行 | **已核查，未改代码** | 教师评分队列用 `list_latest_records`（每任务最新一条）；评分带 `submission_version` 与 `expected_version` 冲突校验；`teacher_versions.html` 提供历史入口 |
| 10 | 定向提醒端到端 | **待定位（未排期）** | 本次仅修了提醒弹窗的测试断言方式，未做送达/已读闭环 |
| 11 | 安全审计三份报告 | **待定位（缺材料）** | 未找到 `security-audit.md` 等实物，未做任何「已修复」声明 |
| 12 | UI 设置不记忆 / 移动盘 | **未处理** | 优先级 P2，未验证不宣称 |

---

## 三、实际变更（前后端成对）

### 后端（051，仅 3 文件，无迁移）

| 文件 | 变更 |
|---|---|
| `cloud_services/receiver/receiver_server.py` | `student_identity_variants` / `schools_are_compatible` / `list_student_status_with_identity`；`identity` + `identity_warning`（PLACEHOLDER / NORMALIZED / SCHOOL_RELAXED / SCHOOL_MISMATCH / NO_RECORD / AMBIGUOUS_IDENTITY）；复盘四表与档案导出按姓名补位；回执新增 `strict` 与逐条 `match` 明细 |
| `cloud_services/homework_web/dashboard/today_board.py` | `evidence_dates` 由 `set` 改 `list`，众数恢复真实计数 |
| `dashboard/tests_today_board.py` | 新增「众数必须数次数」用例（10-26 5 条 vs 10-28 4 条） |

### 前端（0.9.9）

| 文件 | 变更 |
|---|---|
| `learning/day_submit_store.py` | 新增内容指纹与 `self_check_state`（放数据目录，不进作业目录）；`_submitted_items(skip_unchanged_passed=True)`；全部未变时返回 `unchanged_only` |
| `web_desktop/actions.py` | 通过后写指纹；`unchanged_only` 转人话；`remote_status` 透传身份告警、区分「连不上」与「没记录」 |
| `storage/submission_store.py` | 同内容重查失败不再覆盖已通过行 |
| `web_ui_probe/core/review.js` | 新增 `mergeResults`：只按提交号合并，作业名仅在本地唯一时作退路 |
| `web_ui_probe/app.js` | 合并改走 core 层；云端状态文案优先显示身份告警 |
| `web_ui_probe/v06.js` | 身份改读 `snapshot.profile`；未绑定不请求云端（修掉「拿界面占位文案当身份」） |
| `web_desktop_app.py` | 三处 `姓名@学校` 改为纯姓名 |
| `services/playback_service.py` | 隔天旧窗口不再清空重开；`reopenable` 恒 False |
| `services/playback_page_service.py` | 删除「重看会重开窗口」承诺，改为「已保存可提交、补写请申请放行」 |
| `workflows/submission_bus.py` | 只认 `strict` + 提交号逐字一致 |
| `VERSION`、`storage/_build_version.py` | 0.9.8 → **0.9.9** |

---

## 四、测试结果与证据

| 层 | 命令 | 结果 |
|---|---|---|
| 后端单元/集成 | `manage.py test dashboard`（在 051 发布目录内，**切换前**跑） | **Ran 300 tests, 2 errors**（均为服务器缺 `03_前端` 的 loader 错误，与改动无关） |
| 后端看板专项 | `manage.py test dashboard.tests_today_board` | **10 passed** |
| 客户端隔离测试 | `py -3.14 -m pytest -q "04_测试与联调/tests" --ignore=...test_v052...` | **468 passed / 9 failed in 786.72s**；9 条中 1 条为过时断言（已改为断言真实文案，单独复跑 **6 passed**），其余 **8 条均为 Codex 代理 502**（`test_v0710_md_truncation` 2、`test_v0712_day_assignment` 3、`test_v078_md_import` 2、`test_v085_real_course_one_day` 1） |
| 前端逻辑 | `node --test 04_测试与联调/tests/frontend/*.test.js` | **89 pass** |
| 客户端自检 | `StudyCheck.exe --self-check`（0.9.9 便携包解压后） | `self-check ok`，`startup_state.app_version = 0.9.9` |
| 线上兼容 | 0.9.0 八条接口比对 050 vs 051 | 状态码与 `ok` **8/8 一致**；`/api/status` 新增 `identity` 字段（加法） |
| 线上旧版写入 | `06_运维/verify_legacy_write_051.py` | **5/5 PASS**：写入 200、反查 `strict=True`、按身份 count=1、`姓名@学校` 也 count=1、库内有行；清理 1→0、残留 0 |
| 线上看板 | `collect_boards(2026-10-28/29)` | 两天均 13/10/7/3/1/2，锚点均 10-28 |
| 客户端真实进程 | 便携包启动 + 服务端日志 | 进程存活、`app_version=0.9.9`；3 分钟内服务端 **0 条**请求、占位身份 **0 次**（旧版会发 `学生用户@本地安全模式`） |

证据文件：
- `06_运维/夜间开发进度_20261029.md`
- `06_运维/build_099.log`
- `06_运维/verify_legacy_write_051.py`
- 服务器 `/tmp/sc051-dashboard.log`、`/tmp/api-baseline-050.txt`、`/tmp/api-baseline-051.txt`

---

## 五、线上状态

| 项 | 值 |
|---|---|
| 当前发布 | `/srv/studycheck/current` → `sc-20261029-051-identity` |
| `state/current_release` | `sc-20261029-051-identity` |
| `STUDYCHECK_RELEASE_ID` | `sc-20261029-051-identity`（三处一致） |
| 回滚目标 | `/srv/studycheck/releases/sc-20261029-050-board-anchor` |
| 服务 | studycheck-web / studycheck-receiver 均 active |
| `/health/` | `ok:true`，`migrations.pending:[]` |
| 数据库 | 无迁移、无结构变更；测试数据已清零（`submissions` / `review_results` 残留 0） |
| 公网更新清单 | **仍 0.8.7，未切换** |

回滚命令（051 无迁移，纯代码回切）：

```bash
sudo ln -sfn /srv/studycheck/releases/sc-20261029-050-board-anchor /srv/studycheck/current
sudo sh -c 'echo sc-20261029-050-board-anchor > /srv/studycheck/state/current_release'
sudo sed -i 's|^STUDYCHECK_RELEASE_ID=.*|STUDYCHECK_RELEASE_ID=sc-20261029-050-board-anchor|' /srv/studycheck/secrets/staging.env
sudo systemctl restart studycheck-web studycheck-receiver
```

切换前备份：`/srv/studycheck/backups/pre-051-20261029/`（`staging.env.bak` + 050 目录副本，权限 700）。

---

## 六、客户端产物

| 产物 | 路径 | 大小 | SHA256 |
|---|---|---|---|
| 安装包 | `release安装包/StudyCheckSetup-v0.9.9.exe` | 136,182,619 | `81176b7fd9d42d328868359a7d9c223b59b3f281aa43452686dc920faf4b19b0` |
| 便携包 | `release安装包/StudyCheck-v0.9.9-portable.zip` | 148,430,433 | `ffbd1f3c3a58b84fe36445667d548505973a4976d81f06a46d560b8444bf4e99` |
| 源码包 | `StudyCheck_源码_0.9.9_20261029.zip`（658 文件 / 7.3MB） | — | 归档在桌面 `02_完整交付包与源码包` |

已归档到 `C:\Users\hong2\Desktop\StudyCheck_历史版本汇总_20261022\01_安装包`（含补登的 0.9.8）。

> 备注：构建日志末尾 PowerShell 报了一次非零退出（stderr 被当成错误记录），但脚本已打印两枚 SHA256 与 `PORTABLE_BYTES`，实物哈希复核与打印值一致，产物完整。

---

## 七、真实 UI / AI 验收覆盖（必须如实说明）

| 场景 | 覆盖情况 |
|---|---|
| 客户端启动、本地服务、版本、身份门禁 | **已覆盖**（真实进程） |
| 双视频：先通过、后失败、旧成绩保留 | **未覆盖**（需真实 Codex 自查，当前 502） |
| 图片附件真实送入模型 | **未覆盖**（同上；未改该路径） |
| 补时申请 → 教师审批 → 当前页刷新 | **未覆盖**（接口层有历史测试，真实 UI 未跑） |
| 提醒弹出/打开作业/已读回执 | **未覆盖**（仅修了测试断言方式） |
| 教师端看板/评分真实点击 | **未覆盖**（接口与数据层已验证） |

这些未覆盖项**不计入通过**，也不作为发布依据。

---

## 八、仍待处理

1. **Codex 代理 502**：8 条 md 导入/解析测试无法通过；真实双视频与图片验收被阻塞。需要可用模型通道后补跑。
2. **提醒端到端**：教师按学生/组发送、离线补收、去重、已读状态，尚未排期。
3. **安全审计**：缺三份报告实物；找到后按已复现问题修，不把「被逆向」当已证实漏洞。
4. **图像自查**：需在模型通道恢复后，用真实图片验证「看不清 / 内容不符 / 未送入」三种情况。
5. **公网更新**：等真实 UI 验收通过后再切 GitHub 主源 / 腾讯云备用源与清单。

---

## 九、一句话交接

这轮把「身份、回执、成绩、自查范围、限时语义」五条主线的**规则边界**收紧了：不再自动送时间、不再用宽查询确认成功、不再让失败覆盖通过、不再跨校串数据、不再把已通过的旧任务拉回来重判。剩下没做完的都卡在同一个外部原因上——Codex 通道不可用，凡涉及真实自查的验收都必须等它恢复。
