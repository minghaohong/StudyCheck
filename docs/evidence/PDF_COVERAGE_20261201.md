# PDF 覆盖审计（29 卡全量逐条）· 2026-12-01

> **【2026-12-01 08:10 主控订正 · 数字以本段为准】**
> 本文件内各表数字为 04:22–05:46 多轮手工改判的遗留快照，**彼此不一致，且无法与 `plans/SC-*-verify.md` 逐行状态对齐**，不得作为发版判据引用。
> 权威口径：以 24 张 `plans/SC-*-verify.md` 逐行「结论」列为唯一数据源，用 `py -3.14 scripts/verify_count.py` 重算（结果落盘 `docs/evidence/verify-count-20261201.json`）：
> **24 卡 / 106 条 / 计分 97 / PASS 59、FAIL 15、BLOCKED 23、NOT RUN 0、N/A 9 → 验收级 PASS 率 60.8%**；
> 卡级 4 PASS（SC-02/06/07/31）、9 FAIL（SC-01/04/05/09/11/12/24/34/41）、10 BLOCKED（SC-03/08/13/21/22/23/25/33/42/45）、1 N/A（SC-15）。
> 下表保留原样作为历史判定过程留痕；引用数字时一律以重算结果为准。**发版结论仍为 NOT READY，Gate 8 仍 FAIL**（15 FAIL + 23 BLOCKED 未清）。
> 另：2026-12-01 06:10 本地 CI 收口复跑发现联调 1 项既有失败（`test_timer_session_reuse_keeps_effective_seconds`），Gate 1 的「本地全绿」表述已作废，见 `docs/evidence/SC-03/local-ci-closeout-20261201.md`。


> 编制：pdf-coverage agent（Muse 覆盖审计线）｜时间：2026-12-01 04:22
> 验收标准来源：**《StudyCheck 项目组·项目说明与改进任务书》（2026-11-21，PDF）** 第六部分逐卡编号化验收条
> 分支：`release/0.13.0`｜**发版结论：NOT READY（8 条门禁 2 PASS / 5 FAIL / 1 BLOCKED）**
> 主控修订：2026-12-01 04:58，SC-31-4、SC-42-1/2/4 按当前源码树事实改判；主控再次修订后 PASS 40 / FAIL 38 / BLOCKED 11 / NOT RUN 22 / N/A 17，验收级 PASS 率 40/111 = 36.0%。
> 机器可读版：`docs/evidence/PDF_COVERAGE_20261201.json`（结构：generated_at / source / summary / cards / gates / remaining_actions）

---

## 〇、口径声明（先读这段再读表）

1. **PDF 是验收标准**；MD 个人任务书只用于归属，不改变验收条原文。SC-24 第 5 条（难度档位）按 PDF 口径判 FAIL，MD 缩范围口径（N/A）作为备选注记，待主控裁定。
2. **状态只用五档**：PASS / FAIL / BLOCKED / NOT RUN / N/A。
   - PASS：有验收级原始证据（命令输出 / 测试原始输出 / 独立复算 / 机器判矩阵对应行）。
   - FAIL：未达验收。基线判 PARTIAL 的一律映射为 FAIL 并在证据列写明已达成部分与缺口（本审计不给半档分）。
   - BLOCKED：验收动作被外部条件阻塞（无 remote CI、无真机 GUI、无干净机、无候选包）。
   - NOT RUN：验收未发生且无证据（含 SC-14/32/35/43/44 五张本期不做卡）。
   - N/A：被正式决策取消（OVERRIDE）或按 2026-11-25 分工不属实施方/需他人执行的条目，不计分母。
3. **没有原始证据不能 PASS；代码存在只能算实现，不算验收 PASS**——全部 PASS 均给出可复核证据位置。
4. **覆盖范围**：29 卡全量 **128 条**验收原文（基线口径 109 条计分 + 19 条 N/A 不计分母；本审计因 SC-25 拆分口径与 SC-44/45 的 N/A 重分类，N/A 记 17 条、计分条 111 条）。逐条判定吸收 2026-11-30 五份分人验收底稿，并按 2026-12-01 新证据（本地 CI 复跑、R1/R2/R3 机器判 15/15、H1/H2 隔离见证、H2 fixture 修正、Gate 6/7 转绿）逐条更新。
5. 与既有数字的关系：本审计主控修订后 PASS 率（40/111 = 36.0%）是**验收级口径**，比主控"保守实现分"（61.5/109 = 56.4%）严格——PARTIAL 与"实现完成但验收未闭合"在这里都不算 PASS。两口径并列，不可互相替代。

---

## 一、表 A · 卡片总览（29 卡全量）

| 卡 | 标题 | 负责人 | 优先级 | 条数 | P | F | B | NR | NA | 卡状态 | 主要缺口（一句话） |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---|---|
| SC-01 | 泄露令牌轮换与交付包清理 | 洪铭浩 | P0 | 5 | 2 | 2 | 0 | 0 | 1 | FAIL | gitleaks 已归零（Gate 6 绿），剩 8 个 .bak-日期 变体与历史 zip 处置 |
| SC-02 | 更新清单自动生成+版本一致性 | 洪铭浩 | P0 | 4 | 3 | 0 | 0 | 0 | 1 | PASS | 仅剩干净机热更新（无 0.13.0 候选包） |
| SC-03 | 建立 CI | 洪铭浩 | P0 | 4 | 0 | 1 | 3 | 0 | 0 | FAIL | 本地六类作业全绿，remote Actions 零运行 |
| SC-04 | 错误回传服务端（洪半边） | 洪铭浩 | P0 | 5 | 3 | 1 | 0 | 0 | 1 | FAIL | 401 负例属 L3 边界未证；其余存储/限流/权限/保留全过 |
| SC-05 | 学生身份与设备令牌 | 洪铭浩 | P1 | 4 | 1 | 3 | 0 | 0 | 0 | FAIL | 客户端重新激活提示、旧令牌设备数统计、设计评审欠账 |
| SC-06 | 后端生产安全配置 | 洪铭浩 | P1 | 3 | 2 | 1 | 0 | 0 | 0 | FAIL | 压测脚本未留档，无法复跑 |
| SC-07 | 0.12.1 收尾与代码真源 | 洪铭浩 | P0 | 3 | 2 | 1 | 0 | 0 | 0 | FAIL | CHANGELOG 已补；"可复现数字的交付说明"仍缺 |
| SC-08 | 升级前数据快照与失败回退 | 冯思语 | P1 | 4 | 0 | 2 | 2 | 0 | 0 | FAIL | 快照/磁盘检查代码缺失；实机崩溃回退与真机恢复 BLOCKED |
| SC-09 | 云端环境：测试服/部署/备份/监控 | 洪铭浩 | P1 | 5 | 0 | 4 | 0 | 0 | 1 | FAIL | 测试服未安装、deploy.sh 无回滚、webhook 为空 |
| SC-11 | 论文板块合入主干 | 廖一涵 | P1 | 5 | 1 | 4 | 0 | 0 | 0 | FAIL | 功能已在主干且可用；证据链全空（无 PR/前后输出/截图） |
| SC-12 | 客户端统一日志与崩溃捕获 | 廖一涵 | P0 | 5 | 4 | 1 | 0 | 0 | 0 | FAIL | R3 已落双入口钩子；剩启动耗时前后对比 |
| SC-13 | 一键反馈与日志包自动回传 | 廖一涵 | P0 | 4 | 1 | 3 | 0 | 0 | 0 | FAIL | sink 已落（dbcb1c7）；缺 5 分钟定时补报/打包清单/上报开关 |
| SC-14 | 学习记录器 | 廖一涵 | P2 | 5 | 0 | 0 | 0 | 5 | 0 | NOT RUN | 本期不做（分工总表 2026-11-25） |
| SC-15 | 开发者版与发布通道 | （归属调整） | P1 | 4 | 0 | 0 | 0 | 0 | 4 | N/A | 11-25 分工标本期不做、非廖的活；洪 f471b5b 交付未逐条核验 |
| SC-21 | 发版门禁清单与冒烟清单 | 冯思语 | P1 | 3 | 1 | 0 | 0 | 0 | 2 | PASS | 清单已入库+预检 PASS；独立真机执行与实测用时未发生 |
| SC-22 | 干净机矩阵测试 | 冯思语 | P1 | 4 | 1 | 2 | 0 | 0 | 1 | FAIL | 工具可拦可放行实测过；66 格全 NOT RUN、feedback_id 全空 |
| SC-23 | 完成率口径统一（金标准） | 黄恩琪（实施）/冯思语（复核） | P0 | 4 | 1 | 2 | 1 | 0 | 0 | FAIL | 名单统一已闭环（R2-B2）；"三处"字面与 16 处审计未成立 |
| SC-24 | 错误提示/反馈入口/难度选择界面 | 冯思语 | P1 | 5 | 2 | 2 | 0 | 0 | 1 | FAIL | ID 检查与反馈 UI 过；难度档位仅占位、2 名学生未试用 |
| SC-25 | 错误值班制度与缺陷分派 | 冯思语 | P1 | 4 | 0 | 0 | 0 | 0 | 4 | N/A | 制度文本齐备；4 条验收全部需连续运行/到期后才能验 |
| SC-31 | 指标定义表 | 黄恩琪 | P1 | 7 | 6 | 0 | 0 | 0 | 1 | PASS | 六指标齐且已入源码树；金标准复算待第二人 |
| SC-32 | 信任分 v1 | 黄恩琪 | P2 | 3 | 0 | 0 | 0 | 3 | 0 | NOT RUN | 本期不做 |
| SC-33 | 有效学习时长判定规则 | 黄恩琪 | P1 | 3 | 1 | 1 | 1 | 0 | 0 | FAIL | 8 序列+接线已闭环；后台配置缺、端到端待真机 |
| SC-34 | 研发错误看板 | 黄恩琪 | P1 | 5 | 3 | 2 | 0 | 0 | 0 | FAIL | 展示层三项过；仍读造数据 fixture、灰度真链路未做 |
| SC-35 | 学生/教师学习仪表盘 | 黄恩琪 | P2 | 4 | 0 | 0 | 0 | 4 | 0 | NOT RUN | 本期不做 |
| SC-41 | MD 校验进 CI+B站分P核对 | 黄君御 | P1 | 7 | 0 | 6 | 1 | 0 | 0 | FAIL | 本地 CI MD 体检已跑通；主干缺 --verify-remote/缓存/远端门 |
| SC-42 | MD 制作 Skill 并入主干 | 黄君御 | P1 | 4 | 3 | 0 | 1 | 0 | 0 | BLOCKED | 唯一 Skill 与 --verify-remote 已入源码树；真实远端未跑 |
| SC-43 | 难度分档 A/B/C | 黄君御 | P2 | 4 | 0 | 0 | 0 | 4 | 0 | NOT RUN | 本期不做（界面仅留占位，与 SC-24#5 呼应） |
| SC-44 | 视频可播放率 | 黄君御 | P2 | 5 | 0 | 0 | 0 | 5 | 0 | NOT RUN | 本期不做（仅留 SC-12 埋点） |
| SC-45 | 依赖锁定+新机一条命令 | 黄君御 | P1 | 6 | 3 | 0 | 2 | 1 | 0 | FAIL | lock/bootstrap/硬编码清零已落（R1-E1）；README 乱码未复核、干净机 30 分钟未跑 |
| **合计** | **29 卡** | — | — | **128** | **37** | **44** | **8** | **22** | **17** | **2 PASS 卡 / 20 FAIL / 5 NOT RUN / 2 N/A** | — |

计分口径：计分条 111（=128−17 N/A），主控修订后 PASS 40 → **验收级 PASS 率 36.0%**。
参考口径（不互替）：基线（11-30）45.0/109 = 41.3%；主控保守实现分（12-01）61.5/109 = 56.4%；按 §7.6"已合并+已核查"严格口径仍以 8 条门禁与 24 张 verify 结论为准。

---

## 二、表 B · 逐条验收（128 条全量）

### SC-01 泄露令牌轮换与交付包清理（洪铭浩，P0）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-01-1 | 旧三令牌调用全部 401 | N/A | OVERRIDE 决策卡 `知识卡片/决策/20261126-183039`（轮换永久冻结，被决策取消） | 无（除非决策改口） |
| SC-01-2 | gitleaks 全历史 0 泄露（附报告） | PASS | `docs/evidence/SC-01/gitleaks-after.txt`（EXIT=0/0 leaks）；基线 217 行 `docs/evidence/SC-01/gitleaks-baseline-215-20261201.md`；`R1_R2_verify_matrix.md` R1-F1；Gate 6 PASS | 维持基线 |
| SC-01-3 | 仓库无 *.db/logs/*.bak/build_log | FAIL | 字面 4 项 0 命中，但 8 个 `.bak-<日期>` 备份变体仍被跟踪（`_分人验收/01_洪铭浩.md` SC-01#3） | 清理 8 个备份变体 |
| SC-01-4 | 新令牌不在任何 Git 跟踪文件 | FAIL | 未生成新令牌（`hmh_1130/04.md:5`、`05.md:5`）；9 个历史 zip 现行 api_token 属门禁外暴露面（KI-10） | zip 包单列处置意见（谁持有、何时收回） |
| SC-01-5 | 《交付包生成规范》一页入 docs/ | PASS | `docs/交付包生成规范.md` 47 行（提交 `851176d`） | 无 |

### SC-02 更新清单自动生成+版本一致性（洪铭浩，P0）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-02-1 | 三处一致时清单字段全部正确 | PASS | `update_manifest.json` portable_url/sha 与实算一致；`docs/evidence/SC-02/version-consistency.txt`（0.12.1 口径三处一致+两产物 sha256） | 抬版 0.13.0 后重跑 |
| SC-02-2 | 版本不一致退出码非 0 | PASS | `hmh_1130/06.md:98`（VERSION=0.12.0 → exit 1 且不写文件） | 0.13.0 抬版后复跑 |
| SC-02-3 | 测试 ≥4 例 | PASS | `tools/release/tests/test_make_manifest.py` 9 例（4 例正对题目）；本地 CI 全绿（`docs/evidence/SC-03/local-ci-rerun-20261201.md`） | 无 |
| SC-02-4 | 干净机 0.12.0 热更新 stage=ready | N/A | 无干净机 0.12.0 环境（`hmh_1130/06.md:112`）；核查人为冯思语（他人+实机） | 0.13.0 候选包构建后由独立核查人执行 |

### SC-03 建立 CI（洪铭浩，P0）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-03-1 | 故意失败测试 PR 红 | BLOCKED | `git remote -v` 为空、Actions 零运行；本地六类作业全绿（`docs/evidence/SC-03/local-ci-rerun-20261201.md`） | 配 remote 推送后跑首轮 Actions |
| SC-03-2 | CI 绿且日志含两端测试数 | BLOCKED | 本地：后端 518 passed / 学生端 328 passed / 联调 987 passed / 11 skipped（同上）；remote 未跑 | 同上 |
| SC-03-3 | 单次 CI ≤20 分钟 | BLOCKED | `ci.yml` 四作业 timeout 20min；本地合计约 9 分钟，未在 Actions 计时 | Actions 首跑后计时 |
| SC-03-4 | README 徽章+本地复现 CI 说明 | FAIL | 徽章为占位 `<ORG>/<REPO>`；无"本地复现 CI"章节（`_分人验收/01_洪铭浩.md` SC-03#4） | 补 README 徽章与本地复现章节 |

### SC-04 错误回传服务端·洪半边（洪铭浩，P0）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-04-1 | 同异常 10 次只 1 指纹计数 10 | N/A | "显示"属聚合视图（黄恩琪 H2/H3）；存储侧 `test_same_crash_10_times_one_fingerprint_count_10` 在（`telemetry/tests.py:120`） | 聚合侧随 H2/看板验收 |
| SC-04-2 | 429 / 401 / 413 | FAIL | 429/413 已实现有测（`telemetry/views.py:145-154`、`:216-220`）；401 属 L3 接口边界，未取得验收证据（基线 PARTIAL→FAIL） | L3 合入后补 401 负例原始输出 |
| SC-04-3 | 日志包下载教师 403 | PASS | `telemetry/views.py:259-261` + `test_download_teacher_403_admin_200_anonymous_401`（`tests.py:209`） | 无 |
| SC-04-4 | 测试覆盖 ≥8 个 | PASS | `telemetry/tests.py` 18 例；本地 CI 后端 518 passed（`local-ci-rerun-20261201.md`） | 无 |
| SC-04-5 | 保留 90 天+purge 命令 | PASS | `telemetry/management/commands/purge_client_errors.py` 默认 90 天 + 专测（`tests.py:229`） | 排定时任务（待定项） |

### SC-05 学生身份与设备令牌（洪铭浩，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-05-1 | A 令牌提交写 B 姓名归 A | PASS | `receiver/test_device_auth.py` 12 项 E2E（`hmh_1130/08.md:74-78`） | 无 |
| SC-05-2 | 撤销设备 401+客户端重新激活提示 | FAIL | 401 已实现；客户端无重新激活提示（`cloud_submit.py:134-135` 仅 403 文案；基线 PARTIAL→FAIL） | 补客户端激活入口 |
| SC-05-3 | 老版本只读过渡+旧令牌设备数统计页 | FAIL | 只读开关在；统计页给的是提交量非设备数（`device_token_views.py:225-228`） | 改统计口径或补设备数 |
| SC-05-4 | 先设计评审后写码 | FAIL | 无任何 SC-05 设计文档（`git ls-tree` 0 命中） | 补设计文档与评审记录（流程欠账） |

### SC-06 后端生产安全配置（洪铭浩，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-06-1 | 缺 env 拒启、DEBUG False | PASS | `settings.py:18/:23`；实测 `ImproperlyConfigured` exit=1（`09.md:35`） | 无 |
| SC-06-2 | check --deploy 无高危告警 | PASS | 4 WARNING / 0 ERROR / exit=0 且逐条列明理由（`09.md:42`） | 无 |
| SC-06-3 | 50 并发无 database is locked | FAIL | WAL 组 0 locked 实测过；但压测脚本未入库无法复跑（基线 PARTIAL→FAIL） | 压测脚本入库留档 |

### SC-07 0.12.1 收尾与代码真源（洪铭浩，P0）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-07-1 | main 上 0.12.1 tag | PASS | `v0.12.1` = `fe16ef1` 且含 main | 无 |
| SC-07-2 | CHANGELOG 有 0.12.1 条目 | PASS | 2026-12-01 已补 0.12.1 条目与 0.13.0 进行中节；`R1_R2_verify_matrix.md` R1-F2；Gate 7 PASS | 第二人复核 |
| SC-07-3 | 交付说明数字可一条命令复现 | FAIL | 无交付说明文件（grep `测试数/passed/复现` 0 命中） | 写交付说明并附复现命令 |

### SC-08 升级前数据快照与失败自动回退（冯思语，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-08-1 | backups 目录出现快照（不含视频） | FAIL | `version_manager.py` 704 行无任何 user_data 压缩（zip/make_archive/backups 0 实现命中） | 实现快照生成 |
| SC-08-2 | 崩溃版第 2 次启动自动回退+上报错误事件 | FAIL | 回退机制+36 项测试实跑通过（`test_two_start_failures_trigger_auto_rollback` 等）；"上报错误事件"未接、无实机崩溃版验证（基线 PARTIAL→FAIL） | 接错误上报 + 实机演练（Gate 4 联动） |
| SC-08-3 | 快照恢复后文件哈希一致 | FAIL | 无快照即无恢复；设置页无恢复入口 | 随快照实现补恢复功能与对比记录 |
| SC-08-4 | 磁盘不足跳过快照不阻塞 | FAIL | 无 disk_usage 检查逻辑 | 随快照实现补空间检查 |

### SC-09 云端环境（洪铭浩，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-09-1 | 干净服务器 ≤2h 搭测试服（廖实操） | N/A | 需廖一涵实操+真实安装，被上线冻结挡住（`11.md:77-78`） | 解冻后实操并记录用时 |
| SC-09-2 | /health/ 失败自动回滚 | FAIL | `deploy/deploy.sh` 无备份无回滚（grep rollback/回滚/备份 0 命中） | 改造 deploy.sh（备份→自检→回滚） |
| SC-09-3 | 昨日备份恢复到新机 | FAIL | 无恢复执行记录（`10.md:112` 需人工排期） | 排期恢复演练 |
| SC-09-4 | receiver 停止 2 分钟企微告警 | FAIL | `wecom_webhook_url` 值为空（`10.md:96-98`） | 接 webhook 并实测告警 |
| SC-09-5 | 测试服/正式服配置完全不同 | FAIL | 隔离设计在但域名占位、测试服从未安装（基线 PARTIAL→FAIL） | 安装测试服后核配置 |

### SC-11 论文板块合入主干（廖一涵，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-11-1 | PR diff 无清单外改动 | FAIL | 无 PR（`6718a71` 直接提交）；含清单外文件（CHANGELOG +1、05_文档 +62；基线 PARTIAL→FAIL） | 审计人补 diff 核对记录 |
| SC-11-2 | 合入前后全量测试原始输出 | FAIL | "合入前"输出不存在；主干回归 10/10 实跑过；本地 CI 全绿可作合入后侧（基线 PARTIAL→FAIL） | 补齐前后对比证据 |
| SC-11-3 | 真实链路+13 项功能逐项留证 | FAIL | 13 项文档在；截图 0 张（占位说明.txt）；板块无提交→回执环节（基线 PARTIAL→FAIL） | 真机链路留证（Gate 3 联动） |
| SC-11-4 | Codex 不可用明确提示 | PASS | `thesis_service.py:27-78` `_codex_failure_hint` + analyze/explain 状态回传 | 无 |
| SC-11-5 | ID 检查通过+回滚说明在 PR | FAIL | `ui_id_check.py --allow-new` PASS（0 问题）但默认模式 82 新增；回滚说明不在 PR 且已过期（基线 PARTIAL→FAIL） | 更新回滚说明并入 PR 描述 |

### SC-12 客户端统一日志与崩溃捕获（廖一涵，P0）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-12-1 | 三源异常进 app.log 带堆栈 | PASS | 2026-12-01 R3 主控红级 REQ PASS（app_logging + 双入口钩子 + 本地桥接端点）；app_logging 12 例通过（`R1_R2_verify_matrix.md` R3 行） | 真机日志片段随 Gate 3 冒烟复核 |
| SC-12-2 | 6×5MB 只留 5 个轮转 | PASS | 34MB 实测 6 文件（`studycheck.log` + `.1`~`.5`）（`_分人验收/02_廖一涵.md` SC-12#2） | 无 |
| SC-12-3 | Bearer/cookie/用户名路径脱敏 | PASS | `test_app_logging.py:86-122` + 5 类脱敏实测（Bearer/cookie/Win 路径/Home 路径/手机号全盖） | 无 |
| SC-12-4 | 启动耗时增加 ≤100ms | FAIL | `setup_logging()` 0.00285s 实测，但未接入启动序列、无前后对比（基线 PARTIAL→FAIL） | 接入后补启动前后对比数据 |
| SC-12-5 | 日志位置不变 | PASS | `0002` 补丁纯新增、不动 root logger | 无 |

### SC-13 一键反馈与日志包自动回传（廖一涵，P0）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-13-1 | 断网不卡界面+联网 5 分钟补报 | FAIL | `telemetry_sink.py` 有 pending+flush（`dbcb1c7`，三层兜底）；未见"5 分钟内"定时器（`20261130_整体完成进度.md` §10.1 判 PARTIAL→FAIL） | 补定时补报并计时验证 |
| SC-13-2 | 反馈包清单合规不含 token | FAIL | 崩溃包字段齐；"最近 3 个日志+update_state+环境"打包清单未见（§10.1 判 PARTIAL→FAIL） | 补打包清单与解压目录列表证据 |
| SC-13-3 | 后台按反馈编号找包 | PASS | `LogPackage.package_id`（FB-日期-序号）+ admin 按 package_id 搜索 + 测试（§10.1 判 PASS） | 无 |
| SC-13-4 | 关闭自动上报后不再发送 | FAIL | 未见开关证据（§10.1 判 FAIL） | 实现开关+服务端计数验证 |

### SC-14 学习记录器（廖一涵，P2 · 本期不做）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-14-1 ~ SC-14-5 | 链断裂校验 / MD 统计一致 / 教师端下载 / 单日 ≤2MB / 隐私约束 | NOT RUN ×5 | 本期不做（分工总表 2026-11-25）；基线口径 A 记 0 分；全库 0 实现（`prev_hash` 等 0 命中，`_分人验收/02_廖一涵.md` SC-14） | 本期范围外 |

### SC-15 开发者版与发布通道（归属调整，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-15-1 ~ SC-15-4 | 学生版无开发者入口 / dev 版阻止写正式服 / rollout 8–12% / beta-stable 通道分流 | N/A ×4 | 11-25 分工标本期不做、非廖的活；基线总表整卡 N/A；洪 `f471b5b` 交付未逐条核验 | 归属方定性是否补逐条验收 |

### SC-21 发版门禁清单与冒烟清单（冯思语，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-21-1 | 清单写全 11 步每步三要素 | PASS | `docs/smoke_checklist.md:13-25` S01–S11（`23ddfdd` 入库）；`docs/release_gate.md` G01–G12；无 GUI 前置预检 PASS（`docs/evidence/SC-21/smoke-precheck-20261201.md`，`602431`） | 无 |
| SC-21-2 | 另一成员独立执行一次零提问 | N/A | 需他人执行；H1 隔离见证 11/11 BLOCKED（当时清单未入库+无 GUI，`docs/evidence/SC-WITNESS/H1_smoke.md`） | 独立成员按当前清单真机执行并签字 |
| SC-21-3 | 单次执行 ≤15 分钟 | N/A | 仅预算 570 秒，无实测 | 执行后记实测耗时 |

### SC-22 干净机矩阵测试（冯思语，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-22-1 | 每候选版本 6×11 矩阵报告 | FAIL | `quality_gate.py` 双向实测可拦可放行；66 格全 NOT RUN、候选版本不存在（基线 PARTIAL→FAIL） | 构建候选包后跑矩阵 |
| SC-22-2 | 附反馈编号 | FAIL | 66 格 `feedback_id` 全空（无正式反馈通道） | 反馈通道建立后回填 |
| SC-22-3 | P0 不通过即否决发版 | PASS | `release_gate.md:11/:35` + `quality_gate.py:115-116` 三重落地 | 无 |
| SC-22-4 | 六个虚拟机快照实跑 | N/A | 本机无六个 Windows 快照（`matrix_testing.md:46`） | 准备快照资源 |

### SC-23 完成率口径统一（黄恩琪实施/冯思语复核，P0）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-23-1 | 三处数值一致 | FAIL | 32 项金标准实跑 OK、同值断言在（看板=报表=导出），但 `progress.py`/`roster_progress.py` 无 completion_rate，字面三处不成立（基线 PARTIAL→FAIL） | 拍板"三处"口径或补齐第三处 |
| SC-23-2 | 测试进入 CI | BLOCKED | `ci.yml:59` 会收集 dashboard 测试；测试文件已随分支合入、本地 CI 全绿（518 passed）；remote Actions 未跑 | Actions 首跑确认 |
| SC-23-3 | 名单查询统一 selectors | PASS | `R1_R2_verify_matrix.md` R2-B2：两处私有过滤清零（analytics.py:95 / reports.py:152-157） | 无 |
| SC-23-4 | 审计 16 处调用点 | FAIL | 实测外部调用 7 处（凑不到 16），无审计记录无签字 | 出审计清单（按实际调用点数修正验收目标） |

### SC-24 错误提示/反馈入口/难度选择界面（冯思语，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-24-1 | ID 检查通过 | PASS | `ui_id_check.py` PASS 问题数 0（缺失 0）；R3-D2D3 `ui_markers=4`（`R1_R2_verify_matrix.md`） | 无 |
| SC-24-2 | 三种窗口宽度截图无错位 | FAIL | 错误/反馈 10 张齐；难度档位仅 600 一张、缺 1440/900（基线 PARTIAL→FAIL） | 补难度档位三宽截图 |
| SC-24-3 | 文案 2 名学生试用并记录 | N/A | `student_usability.md:9-10` 全"未验证"；需真实学生 | 招募 2 名学生试用 |
| SC-24-4 | 错误提示/反馈表单/编号展示 UI | PASS | `support_ui_contract` + `support.js/css` + 47 测试实跑；R3-D2D3 `categories=8` PASS | 无 |
| SC-24-5 | 难度档位选择与说明 UI | FAIL | 仅禁用占位（`support_ui_contract.md:14` 本期不写难度配置）；按 PDF 口径 FAIL，MD 缩范围口径 N/A 备选，待主控裁定 | 主控裁定口径；如按 PDF 则补实现 |

### SC-25 错误值班制度与缺陷分派（冯思语，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-25-1 | 连续 2 周每个新指纹有状态 | N/A | 需连续两周运行（`oncall.md:49` 自判阻塞） | 值班启动后观察 2 周 |
| SC-25-2 | 连续 2 周每个新指纹有负责人 | N/A | 同上 | 同上 |
| SC-25-3 | 周报按时产出 | N/A | 首两期截止 2026-12-04 / 12-11，尚未到期 | 12-04 后核首期周报 |
| SC-25-4 | 抽查 3 个已修复指纹有回归测试+版本号 | N/A | 样本不足（无已修复样本可抽） | 产生修复样本后抽查 |
| 备注 | 制度文本（排班/巡检/定级/周报骨架）基线判 PASS（`oncall.md` 五节齐 + 10 周排班 CSV），属正文要求，未计入上表 4 条。 |

### SC-31 指标定义表（黄恩琪，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-31-1 | 覆盖完成率，八项齐 | PASS | `metrics.md:23-36` 与代码核对一致（`selectors.py:36`） | metrics.md 入源码树 |
| SC-31-2 | 覆盖按时率，八项齐 | PASS | `metrics.md:40-65`；行号抽核全对（`on_time_rate:235`、阈值 `:94-95`） | 同上 |
| SC-31-3 | 覆盖有效时长，八项齐 | PASS | `metrics.md:69-81` | 同上 |
| SC-31-4 | 覆盖正确率，八项齐 | PASS | `02_后端/docs/metrics.md` §4：正确率按题计数口径定稿；公式/分母/数据源/边界/消费方/反例齐 | 未来实现逐题判分时复用该口径 |
| SC-31-5 | 覆盖剩余，八项齐 | PASS | `metrics.md:105-123` | 入源码树 |
| SC-31-6 | 覆盖风险，八项齐 | PASS | `metrics.md:127-157`（含 7 参数阈值表） | 同上 |
| SC-31-7 | 冯思语金标准复算一致 | N/A | 复算未发生（依赖他人复核） | 安排复算并留对比表 |
| 备注 | `R1_R2_verify_matrix.md` R2-B4：6 指标 / 30 字段 PASS。 |

### SC-32 信任分 v1（黄恩琪，P2 · 本期不做）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-32-1 ~ SC-32-3 | 5 学生信任分排序 / 分项依据可查 / 冻结后修改留痕 | NOT RUN ×3 | 本期不做（分工总表）；全库 `trust_score` 0 命中 | 本期范围外 |

### SC-33 有效学习时长判定规则（黄恩琪，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-33-1 | 8 种心跳序列与手算一致 | PASS | `test_timer_decision_sc33.py` 13 项 OK（8 序列断言+手算值）；2026-12-01 R2-B3 接线 PASS、18 例专项通过、心跳复算缺陷已修复并精确复跑通过（`local-ci-rerun-20261201.md`） | 无 |
| SC-33-2 | 参数后台可配+修改留痕 | FAIL | `DecisionParams`+`*.audit.jsonl` 审计在；无 admin/管理命令/页面（"后台"不存在；基线 PARTIAL→FAIL） | 补后台配置入口 |
| SC-33-3 | 学生端与服务端一致 ≤5 秒 | BLOCKED | 代码与单测层闭合（KI-08）；"真实客户端心跳—落库—教师端展示"端到端需真机矩阵复核 | Gate 3 / Gate 5 真机链路复核 |

### SC-34 研发错误看板（黄恩琪，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-34-1 | 在 SC-04 数据之上做看板 | FAIL | 看板+17 测试实跑过，但读造数据 fixture（`ERROR_FIXTURE_PATH`）非 SC-04 真实入库数据（基线 PARTIAL→FAIL） | 接测试服/生产真实数据 |
| SC-34-2 | 按版本展示错误率 | PASS | `error_analytics.py:378 _version_rates` + 测试断言（0.12.0=1.0/0.12.1=5/50） | 无 |
| SC-34-3 | Top10 指纹与趋势 | PASS | `:441` 截 10 条 + 双轴趋势 + 测试 | 无 |
| SC-34-4 | 受影响学生数 | PASS | `_distinct(student_id)` + 页面区块断言（实测 affected_students=42） | 无 |
| SC-34-5 | 灰度期回答新版本错误率是否更高 | FAIL | `compare_versions()` 能力在；无灰度真实数据、页面需手工 `?a=&b=`（基线 PARTIAL→FAIL） | 真链路计时证据（Gate 5）+默认配对 |
| 备注 | H2 fixture 已契约化修正：修正前 27 组 / 7 个整组消失（`SC-WITNESS/H2_recompute.md` 独立复算），修正后 **34 组 / 0 个整组消失**（`docs/evidence/SC-34/h2-fixture-corrected-20261201.md`，26 passed）。证据链风险解除。 |

### SC-35 学生/教师学习仪表盘（黄恩琪，P2 · 本期不做）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-35-1 ~ SC-35-4 | 金标准验证 / 200×20 ≤2s / A 令牌取 B 数据 403 / 风险学生说明 | NOT RUN ×4 | 本期不做（分工总表）；全库无仪表盘视图 | 本期范围外 |

### SC-41 MD 校验进 CI+B站分P核对（黄君御，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-41-1 | --verify-remote 参数 | FAIL | 主干全仓 0 命中；仅独立包有（`md_studio/tools/verify/check_episode_md.py:307`） | 并入主干 |
| SC-41-2 | ±2 秒容差逐卡比对 | FAIL | 独立包 `remote_video_verify.py:16`；主干无（基线 PARTIAL→FAIL） | 并入主干 |
| SC-41-3 | 结果缓存 24 小时 | FAIL | 独立包 `bilibili_pagelist.py:19`；主干无（基线 PARTIAL→FAIL） | 并入主干 |
| SC-41-4 | CI 只对改动过的 MD 运行 | BLOCKED | 本地 CI MD 体检正向 0 ERROR / 负向预期报红（`local-ci-rerun-20261201.md`）；remote 未跑；`paths:` 触发过滤未证 | remote 真跑 + 补 paths 过滤 |
| SC-41-5 | 教师后台"可下发"要求远端核对通过 | FAIL | `md_library.py:235-249` approve 只看本地 validation，无远端核验字段 | 补远端核验门 |
| SC-41-6 | 附录 A.5 MD 报 11 张不匹配 | FAIL | 检出能力证（synthetic_bad 11 张 exit 1）；但原件实测仅 2 张错配（P008/P035），验收目标需更正（基线 PARTIAL→FAIL） | 主控裁定更正后的验收目标并留档 |
| SC-41-7 | 6 条反例各有一个测试 | FAIL | tests 内 grep 6 类反例 0 命中 | 补 6 类反例测试 |

### SC-42 MD 制作 Skill 并入主干（黄君御，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-42-1 | Skill 并入主干 skills/ | PASS | 当前源码树唯一副本已入库：`源码工作区/v0714-independent-20261024/skills/video-study-md-builder/`（8 个跟踪文件） | 无 |
| SC-42-2 | 只保留一份 | PASS | `git ls-files | grep video-study-md-builder` = 8，均为当前源码树；旧交付 zip 为归档 | 无 |
| SC-42-3 | Skill 生成 10 集 MD 体检 0 ERROR | PASS | `docs/evidence/SC-42/generated_10ep/` 正向样例 10 集 / 10 个评分块（`SC-WITNESS/H1_smoke.md` S03 实测）；本地 CI MD 正向 0 ERROR；R2 组文本判据 PASS | 主控复核"Skill 生成链"归属 |
| SC-42-4 | 远端核对全部通过 | BLOCKED | `--verify-remote` 已入源码树；本地 fixture 核对通过；真实 B 站远端未跑 | 真实远端核对全绿并留证 |

### SC-43 难度分档 A/B/C（黄君御，P2 · 本期不做）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-43-1 ~ SC-43-4 | 老 MD 一致 / 三档解析 / 后台分组 / 规范 v2 | NOT RUN ×4 | 本期不做（分工总表）；解析器无档位概念；界面仅留禁用占位（与 SC-24#5 呼应） | 本期范围外 |

### SC-44 视频可播放率（黄君御，P2 · 本期不做）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-44-1 ~ SC-44-5 | 6 类失败统计 / 每周 Top3 / 灰度统计值 / 第 4 周提升 / 回归测试 | NOT RUN ×5 | 本期不做（仅留 SC-12 埋点）；基线口径 A 记 0 分 | 本期范围外 |

### SC-45 依赖锁定+新机一条命令（黄君御，P1）

| 条 | 验收标准（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| SC-45-1 | requirements-lock.txt 固定版本 | PASS | 仓根 `requirements-lock.txt` 3005B 实测存在（`SC-WITNESS/H1_smoke.md` S01 ls）；`R1_R2_verify_matrix.md` R1-E1 PASS | 无 |
| SC-45-2 | scripts/bootstrap.ps1 | PASS | `scripts/bootstrap.ps1` 6950B 实测存在（同上）；R1-E1 PASS | 干净机实跑一次留证 |
| SC-45-3 | 写死 D:\Dev 改参数/相对路径 | PASS | R1-E1：hardcoded=0（2026-12-01 机器判） | 无 |
| SC-45-4 | README 乱码修复（UTF-8） | NOT RUN | 2026-12-01 无复核证据（11-30 实测 19 处乱码） | 核 U+FFFD 并修复 |
| SC-45-5 | 冯在干净机 30 分钟内启动 | BLOCKED | 前置件（lock/bootstrap）已存在；需干净机+他人执行 | 安排执行并计时 |
| SC-45-6 | 全量测试数与 CI 一致 | BLOCKED | 本地 518/328/987 全绿（`local-ci-rerun-20261201.md`）；remote CI 基准缺失 | Actions 首跑后比对 |

---

## 三、表 C · 8 条发版门禁（§7.3）

| # | 门禁原文（摘要） | 状态 | 证据 | 剩余动作 |
|---|---|---|---|---|
| 1 | CI 全绿；两端测试数 ≥ 上版 | **BLOCKED（本地 PASS / remote BLOCKED）** | 本地六类作业全绿：后端 518 passed、学生端 328 passed、联调 987 passed / 11 skipped（`docs/evidence/SC-03/local-ci-rerun-20261201.md`，5 个历史失败已修复）；`git remote -v` 为空、Actions 零运行 | 配 remote → 推送 → 首轮 Actions 真跑 → 改 PASS |
| 2 | 清单三处版本+包内标记+sha256 一致 | **FAIL（0.13.0 发布口径；0.12.1 口径 PASS）** | 0.12.1：`docs/evidence/SC-02/version-consistency.txt`（三处一致+两产物 sha256 实算）；0.13.0：VERSION/APP_VERSION/manifest 仍 0.12.1、无 0.13.0 产物（KI-06） | 抬版 0.13.0 → `make_manifest.py` 重新生成并核实 |
| 3 | 冒烟 11 步 M1/M2 通过；矩阵 M3–M6 无 P0 | **FAIL（真机 11 步 BLOCKED）** | 无 GUI 预检 PASS（`smoke-precheck-20261201.md`）；H1 隔离见证 11/11 BLOCKED、0 PASS（`SC-WITNESS/H1_smoke.md`）；矩阵 66 格 NOT RUN、feedback_id 全空；清单已入库（`23ddfdd`） | 独立成员按 `docs/smoke_checklist.md` 真机执行 M1/M2 并签字；候选包后跑 M3–M6 |
| 4 | 上两版升级数据完整+快照+回滚演练 | **FAIL** | 回滚纸面方法 `docs/release/rollback-0.13.0.md` 已写；无真实演练记录；SC-08 快照机制未实现（SC-08-1/3/4 FAIL） | 0.12.1 → 0.13.0 → 回滚 0.12.1 干净机演练留记录；先实现快照 |
| 5 | 故意触发异常 5 分钟内看板可见 | **FAIL** | telemetry/看板实现已落；`?a=&b=` 手工带参；无真链路计时证据（KI-04/KI-09：本地桥接"入队即成功"） | 测试服走真链路（触发→回传→聚合→看板，计时）留时间戳证据 |
| 6 | gitleaks 0 泄露 | **PASS** | `docs/evidence/SC-01/gitleaks-after.txt`（EXIT=0/0 leaks）+ 基线 217 行（`gitleaks-baseline-215-20261201.md`）+ R1-F1；与 OVERRIDE 零冲突 | 维持；KI-10（9 个历史 zip 现行 api_token）单列处置，不混入门禁 |
| 7 | CHANGELOG/已知问题/回滚已写 | **PASS（待第二人复核）** | `CHANGELOG.md` 0.12.1 条目 + 0.13.0 节；`docs/release/known-issues-0.13.0.md`；`docs/release/rollback-0.13.0.md` 三件齐 | 第二人复核后修订（复核缺口已在 checklist 标注） |
| 8 | 本版所有卡有 verify.md 且结论通过 | **FAIL** | `plans/SC-*-verify.md` 24 份骨架在（R1-F4 count=24）；结论栏全部待核；`git grep -l PASS -- plans/` 0 命中 | 逐卡填结论（可引用本审计表 B 逐条判定作输入）；SC-33 另需三行对照与幂等复核 |

**汇总：PASS 2（#6、#7）｜FAIL 5（#2、#3、#4、#5、#8）｜BLOCKED 1（#1）｜发版结论：NOT READY。**

---

## 四、表 D · 剩余动作排序（按解锁门禁的杠杆大小）

| 序 | 动作 | 解锁 | 关联条目 |
|---|---|---|---|
| 1 | 配置 remote、推送 `release/0.13.0`、跑首轮 Actions（含故意失败→红→修复→绿的验证） | Gate 1、Gate 8 部分 | SC-03-1/2/3、SC-23-2、SC-41-4、SC-45-6 |
| 2 | 抬版 0.13.0（VERSION/APP_VERSION/manifest 三处）+ `make_manifest.py` 重跑版本一致性并落盘证据 | Gate 2 | SC-02-1/2、KI-06 |
| 3 | 独立成员按 `docs/smoke_checklist.md` 真机执行 M1/M2 十一步并签字（每步截图/日志/回执） | Gate 3 前半 | SC-21-2/3、SC-11-3、SC-12-1 复核 |
| 4 | 构建 0.13.0 候选包后跑 M3–M6 六机矩阵（quality_gate.py 已备） | Gate 3 后半 | SC-22-1/2/4 |
| 5 | 0.12.1 → 0.13.0 → 回滚 0.12.1 的干净机演练留记录；先实现 SC-08 user_data 快照 | Gate 4 | SC-08-1/2/3/4、SC-02-4、SC-45-5 |
| 6 | 测试服真链路：触发异常 → 回传 → 聚合 → 看板可见，计时 ≤5 分钟留时间戳；配好后端 URL/令牌后做外网真发 | Gate 5 | SC-34-1/5、KI-04、KI-09 |
| 7 | 逐卡填 24 张 `plans/SC-*-verify.md` 结论（PASS/FAIL/BLOCKED/NOT RUN + 证据命令与原始输出），可引用本审计表 B | Gate 8 | 全部 24 卡 |
| 8 | Gate 7 三件文档第二人复核并修订 | Gate 7 收口 | SC-07-2 |
| 9 | 卡级收口包（不直接挡门禁但挡 verify 全绿）：SC-01-3 清 .bak 变体、SC-03-4 README、SC-05-2/3/4、SC-06-3 压测脚本入库、SC-07-3 交付说明、SC-09-2/3/4、SC-13-1/2/4、SC-23-1/4、SC-24-2/5、SC-31 金标准复算、SC-33-2、SC-41 反例测试/附录原件、SC-45-4 | Gate 8 | 对应条目 |
| 10 | KI-10：9 个历史 zip 现行 api_token 单列处置意见（谁持有、何时收回）；SC-25 值班运行启动（12-04 首期周报到期） | 门禁外 | SC-25-1~4、KI-10 |

---

## 五、主要 blocker 前 10 项（浓缩版）

1. 无 remote CI（仓库无 remote，Actions 零运行）——挡 Gate 1 及 6 个 BLOCKED 条目。
2. 0.13.0 版本未抬、无候选包与清单——挡 Gate 2。
3. 真机 GUI 冒烟 11 步从未发生（H1 见证 11/11 BLOCKED）——挡 Gate 3。
4. SC-08 user_data 快照机制未实现、升级/回滚演练未做——挡 Gate 4。
5. 异常→看板 5 分钟真链路无计时证据——挡 Gate 5。
6. 24 张 verify 结论全部待核——挡 Gate 8。
7. SC-41 六类反例测试未补、附录原件缺失；SC-42 真实远端未跑；SC-45 README复核与干净机实录缺——挡收口。
8. SC-13 客户端侧收口缺（5 分钟定时补报、打包清单、上报开关）——挡 SC-13 三条。
9. SC-09 测试服未安装（deploy.sh 无回滚、webhook 空、域名占位）——挡 SC-09 四条与 Gate 5 前置。
10. SC-23"三处"字面不成立 + 16 处审计缺失；SC-31 金标准复算待第二人；SC-41 六类反例测试未补——挡收口。

---

## 六、证据来源与口径注记

- 基线量化：`文件库/板块交付/20261130_汇总/20261130_按项目任务书_整体完成进度.md`（29 卡 / 109 计分条 / 基线 45.0 分 / 41.3%）
- 逐条底稿：同目录 `_分人验收/01_洪铭浩.md` ~ `05_黄君御.md`（五路独立核验，基线判定与证据行号来源）
- 本期核查表：`plans/SC-*-verify.md` 24 份（结论栏全部待核；SC-14/32/35/43/44 无 verify，属本期不做）
- 机器判：`docs/evidence/R1_R2_verify_matrix.md`（15/15 PASS）；`docs/evidence/PROGRESS_R1_R2_R3_20261201.md`（主控快照：A 口径 61.5/109 = 56.4% 保守实现分）
- 本地 CI：`docs/evidence/SC-03/local-ci-rerun-20261201.md`（2026-12-01 02:32–02:40，六类作业全绿）
- 隔离见证：`docs/evidence/SC-WITNESS/H1_smoke.md`（11/11 BLOCKED）、`H2_recompute.md`（修正前 15 字段 / 27 组 / 7 整组消失独立复算成立）
- H2 修正：`docs/evidence/SC-34/h2-fixture-corrected-20261201.md`（修正后 34 组 / 0 整组消失，26 passed）
- 发版三件：`docs/release/release-checklist-0.13.0.md`、`known-issues-0.13.0.md`（KI-01~KI-10）、`rollback-0.13.0.md`
- 与基线的口径差：本审计 N/A 17 条（基线 19 条口径差来自 SC-25 拆分与 SC-44/45 N/A→NOT RUN/BLOCKED 重分类）；基线 PARTIAL 全部映射 FAIL；SC-42-3、SC-12-1、SC-23-3、SC-45-1/2/3、SC-01-2、SC-07-2 为 2026-12-01 新证据升级条目。
- 本审计为只读核验，未执行任何 git 写操作，未修改业务代码。
