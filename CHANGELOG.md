# CHANGELOG — 改动流水账

> 每次改动追加一行到表格顶部（最新在最上）。
> 验证状态只能填：`未构建` / `单测通过` / `联调通过` / `已发版`

| 时间 | 工具 | 类型 | 摘要 | 涉及文件 | 验证状态 |
|---|---|---|---|---|---|
| 2026-11-19 17:05 | WorkBuddy | 测试 | 收编 11-17 批次的播放验证材料进仓库：新增 `03_前端/tests/playback_suite/`（9 条业务链路 + 21 条播放器 JS + 1 条控件计数 = 11 个 pytest 用例），自带 conftest 强制 `STUDYCHECK_USER_DATA_DIR` 指向临时目录并做安全闸（拿不到隔离目录直接报错，不写真人数据）；JS 用例改为**从活源重渲染**并跑在 tmp 副本里，不再写回 `fixtures/player_fixed.js`；接进 `verify_all.py` 成为第 5 项门禁；`pytest tests` 默认不收集该目录（`tests/conftest.py` 按调用目标判定） | `03_前端/tests/playback_suite/*` `03_前端/tests/conftest.py` `tools/verify/verify_all.py` | 单测通过（常规 140 + 播放链路 11；门禁 5 项全绿 63.3s） |
| 2026-11-19 17:05 | WorkBuddy | 修复 | 附件上行校验收口到 `services/user_messages`：新增 `check_file_size`（按 MB 取整）与 `promise` 覆盖参数——文件类错误不再说"输入内容没有被截断"，改用"原文件没有被改动，请换一个文件或压缩后重试"；`learning/progress_store.upload_homework_attachment` 的 20MB 上限与文件名缺失两处改走统一文案 | `03_前端/services/user_messages.py` `03_前端/learning/progress_store.py` `03_前端/tests/test_engineering_baseline.py` | 单测通过（新增 3 条，覆盖真实上传入口） |
| 2026-11-18 22:45 | WorkBuddy | 基建 | 落地 A 的工程做法并加度量：新增 `services/server_clock.py`（服务端时间+单调时钟锚点，stale 标记、解析失败抛错而不返回 None）、`services/single_flight.py`（同 key 后台任务只跑一份，异常共享但不缓存）、`services/user_messages.py`（校验文案统一口径：字段+上限+「内容没有被截断」）；新增 `tools/verify/check_module_contract.py` 量化「模块 docstring 契约」并接进 `verify_all.py`（默认只统计，`--contract-min` 才当门槛），首次基线为完整率 4.5%（5/112，另 30 部分、77 缺，明细见 `04_测试与联调/module_contract_baseline_20261118.json`）；新增 15 条单测 `tests/test_engineering_baseline.py` | `03_前端/services/server_clock.py` `03_前端/services/single_flight.py` `03_前端/services/user_messages.py` `tools/verify/check_module_contract.py` `tools/verify/verify_all.py` `03_前端/tests/test_engineering_baseline.py` | 单测通过（客户端全套 137 通过；`verify_all.py` 4 项全绿） |
| 2026-11-18 22:45 | WorkBuddy | 修复 | 修两处门禁自身的毛病：①`verify_all.py` 把 `verify_version.py` 的「通过但有警告（exit 2）」当成失败，导致抬版后到发版前每次自检都红——改为 `allow_codes=(0,2)`；②`test_v0714_v10_course_book.py` 里「裸解析必然多扫出目录/候选链接（>180）」的前提已被 0.11.4 的候选卡过滤推翻，改为守真正的不变式「裸解析 url ⊆ 下载范围」 | `tools/verify/verify_all.py` `04_测试与联调/tests/test_v0714_v10_course_book.py` | 门禁 4 项全绿（46s） |
| 2026-11-18 22:30 | WorkBuddy | 文档 | 出对标 A 的产品升级路线（与发版手册分开）：先定"参考/不参考"边界，再给 7 项能力记分卡（37/70，数据大多已有、缺最后一段路），把 A 的 11 条工程做法拆进各版本而不是单开重构版，给出 0.12.0 收件箱→0.13.0 待办→0.12.1 课表 CSV→0.13.1 反馈行动→0.14.0 资源中心的顺序与依赖，每版带"做完的定义"和反向用例；核实两处事实修正：课表只有 `export_csv` 无导入、换机恢复页（`p1.js`）已具备导出/按清单恢复，只缺按课程聚合的同步状态 | `05_文档/20261118_产品升级方案_对标A_分版本路线.md` | 不适用（仅文档） |
| 2026-11-18 22:10 | WorkBuddy | 文档 | 出 0.11.4 起的版本升级方案：现状核实（源码 0.11.4 已入库 `c35028e`、仓库 manifest 仍 0.11.3、线上 0.11.3、无 0.11.4 安装包）；定版本号口径（y 位只放修复、x 位放功能，`VERSION` 是唯一手改入口、manifest 由构建生成）；给 0.11.4 的发版门禁、构建与发版执行手册（照 0.11.3 实际记录，含清单备份与回滚）、0.12.0 收件箱、0.13.0 个人待办的分版计划与红线用例、风险清单与可打印检查单 | `05_文档/20261118_版本升级方案_0.11.4起.md` | 不适用（仅文档，未构建未发版） |
| 2026-11-18 21:30 | WorkBuddy | 文档 | 读 A 产品的 7 项功能反编译包（收件箱/个人待办/课表/云备份/专注/教师反馈/资源中心），产出 B 的落地方案：结论是 P0 只做「收件箱聚合 + 个人待办」（都不碰观看核验与提交资格口径），课表 CSV 与课程备份状态为 P1，资源中心单独立项，学生投稿/教务抓取/桌面宠物明确不做；方案里同时给出 A 的可借鉴机制证据（`inbox_notice_store` 已见 id 集合、`learning_cloud_store` 的 courses/events 期望态+outbox、`plan_sync` 校验口径、`teacher_reviews` 只写评价列）与 B 现有代码差距对照 | `05_文档/20261118_A功能学习与B落地方案.md` | 不适用（仅文档，未改代码） |
| 2026-11-18 21:10 | WorkBuddy | 修复 | 落地微信交付的播放修复补丁（20261117 批次）到活源，覆盖 7 项：缓冲/暂停被误报卡住、恢复后提示不消失、连续重试泄漏 `loadedmetadata` 监听器并回跳到 0、进度条与精灵图每帧重复读布局、观看记录接口异常后二次 `UnboundLocalError` 断连、本地卡住被服务器墙钟补足观看时长、会话恢复把 `online_mode=False` 变成字符串 `"False"` 而误开在线模式；4 个文件按仓库既有换行约定写入，内容与交付 `after_sha256` 对齐（`playback_page_service.py` 保持 Git 已有的 LF，其余 3 个 CRLF）；真实对照：同一批用例跑原始代码 7 失败、跑修复后 9 通过，JS 用例 21 通过 + 控件用例 1 通过；未构建安装包、未改 MD/视频/观看门槛 | `03_前端/services/playback_page_service.py` `03_前端/services/playback_http_service.py` `03_前端/services/playback_service.py` `03_前端/desktop/playback_controller.py` | 单测通过 |
| 2026-11-17 00:15 | Codex | 功能·发布 | 撤销教师端“智能分析/基础看板”双入口，将个人逐集作业按真实 StudentGroup 归集，在原数据看板统一展示组目标、观看、作答、提交、剩余、风险和组内个人下钻；未入正式组者保留为待同步学习组 | `dashboard/group_learning_analytics.py` `dashboard/personal_lineage.py` `dashboard/views.py` `dashboard/analytics_bridge.py` `templates/base.html` `templates/dashboard/teacher_analytics.html` | 已发版 |
| 2026-11-16 22:35 | Codex | 功能·发布 | 将教师作业分析 v2.4.1 通过受保护 Django 桥接接入生产；适配正式作业、历史导入、分组、视频卡提交去重与请假；修复大班级请求行过长 503 | `dashboard/analytics_source.py` `dashboard/analytics_bridge.py` `dashboard/urls.py` `templates/base.html` `06_运维/*analytics_v241*` 服务器 `studycheck-analytics.service` | 已发版 |
| 2026-11-15 23:35 | Codex | 修复 | 作业接续统计跨 MD 去重：先校验 `video_url` 与本地视频 ID 的 SHA1 对应，再按 B 站 BV 号 + 分P 去重，同一视频换 MD 后 URL/ID 变化不再重复加一，不可信 URL 不参与归并；生产只读对账 62 人 808 条回执，变更前后冻结作业基线均 2248.35、新增有效提交均 989、当前进度均 3181.35，个人统计无变化；新逻辑仅对带可信 URL 的后续客户端回执生效 | `dashboard/homework_baseline.py` `06_运维/audit_homework_dedupe_v0115.py` | 已发版（单测 8 项通过，`ok=true degraded=false`） |
| 2026-11-15 23:31 | Codex | 功能·发布 | 视频进度跨版本识别：后台逐集统计新增 `video_url` + 其 SHA1 前 10 位视频 ID 双重校验识别视频卡，URL 与 ID 不一致时不认定以避免误算；学生端源码已写入上传证据 `video_url`，但尚未构建/发布客户端，新字段需新版客户端才会提交；89 人 720 条回执/90 份云端档案只读检查，校准零回退、剩余数零增加，59 条历史回执仍待核对（57 条旧 ID 不在当前快照、1 条无云端课程、1 条无视频 ID） | `dashboard/course_lineage.py` `06_运维/audit_progress_v0115.py` | 已发版（单测 6 项通过） |
| 2026-11-15 23:11 | Codex | 修复 | 云端视频卡 ID 读取修正：学生云端快照 `courses[*].items` 的视频 ID 在字典键上，旧统计却读条目内不存在的 `id` 字段，漏掉大量已提交卡；改为优先读 `id`、缺省读字典键，多门课同 ID 指向不同 URL 时不自动认定；89 人 719 条回执/90 份云端档案核对，可确认提交卡学生 12→58 人、无法安全对应历史回执 524→59 条，人工校准零回退 | `dashboard/course_lineage.py` | 已发版（单测 4 项通过） |
| 2026-11-15 23:06 | Codex | 修复 | 教师后台逐集进度统计对账修正：统计页补入可确认的视频卡提交数与无法安全归属的回执数，查询纳入逐集/逐视频等作业名称，产品经理学习小组可筛选；89 人 719 条回执/90 份云端档案只读对账，12 人找到额外可归属提交卡、新增 735 个进度认定计数，524 条历史回执缺可靠视频卡对应关系仍列待核对、不自动算完成 | `dashboard/homework_baseline.py` `dashboard/personal_lineage.py` `dashboard/views.py` `templates/dashboard/teacher_analytics.html` `06_运维/audit_progress_v0115.py` | 已发版（单测 2 项通过） |
| 2026-11-14 23:05 | Codex | 发布 | 发布 v0.11.3 双通道在线更新：补齐本地身份确认路由缺失的 `actions.save_profile`；安装包 154316010 字节 SHA256 `5fdfe1832456cfc47985de608969505a1bc9bd6c1ee9dd6c4bc57f205495e9a6`、便携包 166671581 字节 SHA256 `a5b6f9fcdc5a029173098139022a9092b23d0a22c53e22ea09fb948fc619af17`；GitHub Release 与服务器 `/opt/studycheck-updates/` 双份上传且 `sha256sum` 一致，公网文件 HEAD 200、便携包 Range 206；公网清单切 v0.11.3（GitHub 主、服务器备），v0.11.2 与 v0.9.21 均判定为可更新；按"保留近三版"移除 v0.9.17，保留 v0.9.18/v0.9.21/v0.11.3；未改教师后端或学生业务数据，未在学生设备实测，公网下载可达性未从学生网络验证 | `03_前端/update_manifest.json` `06_运维/CHANGELOG_ENTRY_v0.11.3_20261114.md` `06_运维/RELEASE_NOTES_v0.11.3.md` `06_运维/update_manifest.v0.11.3.json` | 已发版（2 项路由测试通过） |
| 2026-11-09 22:30 | WorkBuddy | 基建 | 目录中文化改名同步 Git：磁盘已把 `work/` 改名成 `源码工作区/` 但索引没跟上（2305 删除 + 2268 未跟踪的错位状态），本次按内容相似度识别 2265 处重命名并分类提交；根目录 39 个散件退出跟踪（项目文档→文件库、非本项目杂物→`D:\Dev\个人归档`）；补 `.gitignore` 明文口令排除；打基线 tag `devlib-20261109` | `.gitignore` `AGENTS.md` `CLAUDE.md` `HANDOVER.md` `PROJECT_STATE.md` `README.md` | 工作区 `git status` 干净；`git log` 20 提交 |
| 2026-11-09 22:30 | WorkBuddy | 功能 | 逐集 MD 标准格式落地：新增 `learning/md_spec.py`（规格块编解码/生成/对账），`md_parser` 认识 `STUDYCHECK_MD_SPEC` 并在导入期与解析结果对账（不一致写进导入摘要 `issues`）；逐集卡补 `duration_seconds`（分集行真实时长） | `03_前端/learning/md_spec.py` `03_前端/learning/md_parser.py` | 单测通过（新增 7 项契约测试） |
| 2026-11-09 22:30 | WorkBuddy | 新增 | 统一逐集 MD 体检工具 `tools/verify/check_episode_md.py`：四部分（分集行/题面/评分块/规格块）逐项检查，支持单文件、目录批量、`--summary` 摘要模式、`--write-spec` 补写规格块，输出 Markdown + JSON 报告 | `03_前端/../tools/verify/check_episode_md.py` | 库内 288 份 md 批量体检 0 ERROR |
| 2026-11-09 22:30 | WorkBuddy | 修复 | 学生包打包脚本在目录改名后失效（硬编码 `work/` 路径与 AI 会话目录产物位置）：改为仓库内相对路径、产物落到 `源码工作区/deliverable/`；生成端补写隐藏规格块；校验加入规格对账 | `tools/pack/build_student_packs.py` | 光学包 92 集 + Codex 周包 121/27/23/12 集全部通过（0 ERROR） |
| 2026-11-09 22:30 | WorkBuddy | 修复 | 两份真实 MD 导入测试的 fixture 路径在统一开发库整理后失效（仍指向已搬走的 `output/`），改为解析文件库新位置并保留旧路径兼容；补回整理时漏归档的郑思洁 v2 母本（从发放 zip 解出） | `04_测试与联调/tests/test_v20261104_real_md_import.py` `04_测试与联调/tests/test_v20261104_episode_question_scope.py` | 单测通过 |
| 2026-11-09 22:30 | WorkBuddy | 文档 | 写清逐集 MD 标准格式（分集行＋题面＋`STUDYCHECK_EVAL_V1` ＋可选 `STUDYCHECK_MD_SPEC`）：字段表、正反例、生成与校验流程、常见故障、版本兼容；另出全库体检结论（288 份 md 0 ERROR；仅 4 名学生现役包带题面与判分依据） | `05_文档/逐集作业MD格式规范_v1_20261109.md` `文件库/测试样例/20261109_逐集MD现状结论.md` | 不适用 |
| 2026-11-09 14:55 | WorkBuddy | 修复 | 源码树缺 `web_ui_probe/app.js`（`index.html` 引用它，`api`/`showToast`/`loadLocalState`/`openHomework` 全局函数全在里面），页面能显示但作业弹窗、导入、自查、提交全部失效；从 0911 补丁恢复并首次纳入版本库 | `03_前端/web_ui_probe/app.js` | `node --check` 通过；112 处页面 id 引用零缺失；38 个前端 API 与后端路由全匹配；三包真实 HTTP 实测 PASS |
| 2026-11-09 14:55 | WorkBuddy | 文档 | 核实「网页端答题」真实形态：本机 `127.0.0.1` 客户端窗口，非公网网站；三个学生包只含 MD，补写客户端前置条件与两个答题入口（作业弹窗 / 播放页），并修正「单集 20 分钟」易被误读成观看门槛的措辞；仅更新 00_ 说明后重打包，作业 MD 字节未变 | 桌面 `发放清单_三个学生包_20261109.md`、三个学生包 `00_…说明.md` | 三包隔离数据目录实测：弹窗题数 1/3/3、播放页题目框 1/3/3、答案保存回显全通过 |
| 2026-11-09 14:40 | WorkBuddy | 修复 | 个人进度口径放宽：作业名含「逐集」/「逐视频」、或提交带 `progress_marker`/`answers` 任一命中即计入（原来只认「逐集个人作业」，光学包与 Codex 周包能提交却不进进度） | `02_后端/homework_web/dashboard/homework_baseline.py` `dashboard/tests_homework_baseline.py` | 后端 8 项测试通过；光学包实测 49/165 |
| 2026-11-09 14:40 | WorkBuddy | 修复 | 桌面端提交补进度与答案：新增 `day_submit_store.submission_extras()`，自查成功与「无 Codex 直接提交」两条路径都写 `progress_marker`/`answers`（原来桌面记录里永远为空） | `03_前端/learning/day_submit_store.py` `03_前端/workflows/day_submit.py` `03_前端/desktop/submit_controller.py` | tk 桩下实测，标记与答案均写入 |
| 2026-11-09 14:20 | WorkBuddy | 修复 | 源码树缺 `learning/day_submit_store.py` 与 `learning/file_locator.py`，`web_desktop.actions` 一 import 就 ImportError（学生端 Web 界面/自查/提交全不可用）；从 0911 补丁包恢复，并补 `video_ids` 多选、`progress_marker`、逐卡答案结构 | `03_前端/learning/day_submit_store.py` `03_前端/learning/file_locator.py` | 真实链路通过 |
| 2026-11-09 14:20 | WorkBuddy | 功能 | Codex 无额度时允许“跳过自查直接提交”：Web 端 `run_self_check` 与桌面端一致，按 `allow_submit_when_codex_unavailable` 走 unavailable 报告 + 本地提交 + 上云待人工复核；载荷带 submission_version、进度标记、逐卡答案 | `03_前端/web_desktop/actions.py` `03_前端/workflows/submit_review.py` | 真实 receiver 入库 needs_manual_review |
| 2026-11-09 14:20 | WorkBuddy | 修复 | `codex_service.unavailable_result` 文案“作业不会提交”与事实相反（已提交待复核时教师端会误判）；receiver 源码缺 `student_profile_store.py` 导致本地起不来，已补 | `03_前端/services/codex_service.py` `02_后端/receiver/student_profile_store.py` | 真实链路通过 |
| 2026-11-09 14:20 | WorkBuddy | 新增 | 真实提交链路自检 `tools/verify/e2e_submit_no_codex.py`（起临时 receiver，导入→进度→题目→识别→跳过自查→提交→入库→云端计数），并接进 `verify_all.py --with-submit` | `tools/verify/e2e_submit_no_codex.py` `tools/verify/verify_all.py` | 65.7s 全绿 |
| 2026-11-09 13:30 | WorkBuddy | 修复 | 逐集 MD 被误判成课程册（`episode_card_count>=2` 现优先判 `single_card`），修 `_load_cached_config_sanitized` 自调用导致的无限递归，逐集任务补 `video_duration_seconds/watch_required_seconds`（按分集行真实时长），`course_view` 把时长投影到课程项与任务索引 | `03_前端/learning/md_parser.py` `03_前端/workflows/task_config_generate.py` `03_前端/workflows/course_view.py` `03_前端/workflows/import_md.py` | 单测通过（6 项新增） |
| 2026-11-09 13:30 | WorkBuddy | 新增 | 模型/本地解析一致性对账 `compare_task_configs`（任务顺序、每集时长、题目绑定），不一致自动回退本地；新增 `tools/verify/verify_md_spec.py` 校验 MD 规格块与解析结果 | `03_前端/workflows/task_config_generate.py` `tools/verify/verify_md_spec.py` `AGENTS.md` | 单测通过 |
| 2026-11-09 13:30 | WorkBuddy | 运维 | 新增学生基线对齐脚本 `align_personal_baseline_20261109.py`（manifest + 作业基线，幂等、自动备份、不改进度分界点），并生成吴金镇 26-FD-003 的补丁条目 | `06_运维/align_personal_baseline_20261109.py` | 本地演练通过 |
| 2026-11-09 13:10 | WorkBuddy | 修复 | 课程册导入不再卡死：`ensure_task_config` 的 course_archive 分支原无条件调 Codex（未登录/额度用尽时会阻塞到 300 s），改为默认本地确定性解析并在 parse_warnings 说明，需模型复核时设 `STUDYCHECK_ARCHIVE_CODEX=1`；实测导入 92 卡从"卡住 >120 s"变为 1.1 s | `03_前端/workflows/task_config_generate.py` | 单测通过 |
| 2026-11-09 13:10 | WorkBuddy | 文档 | 新增学生包打包脚本与端到端自检脚本（临时目录隔离，覆盖导入/观看/答题/自查/低分重做/多卡） | `tools/pack/build_student_packs.py` `tools/verify/e2e_student_flow.py` | 单测通过 |
| 2026-11-09 12:50 | WorkBuddy | 基建 | 版本号收敛 + 提交前快跑集：构建脚本回写 `VERSION` 并在末尾调 `verify_version.py` 校验 manifest；新增 `tools/verify/verify_all.py`（版本+后端3组+前端3项，实测 52 s）；AGENTS 写明"VERSION 唯一入口"与"全量测试不作门槛" | `03_前端/build_exe.ps1` `03_前端/build_installer.ps1` `tools/verify/*` `AGENTS.md` | 单测通过 |
| 2026-11-09 12:50 | WorkBuddy | 功能 | 服务端权威计时落地：新增 `learning/timer_client.py`（建立/恢复会话、心跳、结束，断网不伪造时长，重启跳过服务端已知 seq）；播放门槛抽成 `resolve_required_seconds`，云端规则与卡内声明取较小值，修掉 41 秒短片继承 1200 秒门槛；补 11 项测试 | `03_前端/learning/timer_client.py` `03_前端/desktop/playback_controller.py` `03_前端/workflows/task_config_generate.py` `04_测试与联调/tests/test_v20261109_learning_timer.py` | 单测通过 |
| 2026-11-09 12:05 | WorkBuddy | 基建 | 版本三方对齐：`VERSION` 0.9.18→0.9.21；仓库 `update_manifest.json` 由 0.9.15 同步为线上 0.9.21 快照（sha256 `52ab113f…`、154786782 B、2026-11-05 00:52）。根因：`build_exe.ps1` 构建时只把版本写进 `storage/_build_version.py`（已是 0.9.21），没有回写 `VERSION` | `03_前端/VERSION` `03_前端/update_manifest.json` | 不适用 |
| 2026-11-09 11:52 | WorkBuddy | 文档 | 接管归档：把 11-06/11-07 已上线但未入库的源码与运维记录分组提交；新增 PII 与本地运行时忽略规则 | `CHANGELOG.md` `.gitignore` `dashboard/*` `03_前端/*` `06_运维/*` | 单测通过 |
| 2026-11-09 11:00 | WorkBuddy | 修复 | 课程册形态也能读隐藏评分块：`_parse_archive_card` 解析 `STUDYCHECK_EVAL_V1` 块；`build_episode_question_scope` 在无逐集卡时回退到课程册卡，并支持一卡多题（原来只取第一题），自查输入现含三题＋参考要点＋评分标准 | `03_前端/learning/md_parser.py` `03_前端/workflows/submit_review.py` | 单测通过 |
| 2026-11-07 23:48 | Codex | 运维 | 补入艾昱学生账号（服务器 accounts.sqlite3，含备份），并复核旧版 API 兼容入口；记录见 `work/chat-audit-aiyu-20261107/CHANGELOG_ENTRY.md` | 服务器数据 + 审计脚本 | 已发版 |
| 2026-11-07 23:18 | Codex | 修复 | 公网 apex Caddy 新增旧客户端 `/api/*` 兼容分流（仅带 `X-Homework-Token` 才转 Receiver），修掉旧版客户端 404 | 服务器 Caddy 配置 + `work/server-connectivity-fix-20261107/` | 已发版 |
| 2026-11-06 23:41 | Codex | 功能 | 导入 62 人作业进度基线并按作业卡接续累计；教师端"个人逐集续学进度"新增作业接续表；批量提交按卡数量累计、重复提交去重 | `dashboard/homework_baseline.py` `dashboard/personal_lineage.py` `homework_web/settings.py` `templates/dashboard/personal_lineage.html` | 已发版 |
| 2026-11-05 17:22 | WorkBuddy | 文档 | 新增 HANDOVER.md AI 接手说明书，梳理最后任务状态与三个易错坑 | `HANDOVER.md` `README.md` `AGENTS.md` | 不适用 |
| 2026-11-05 17:45 | WorkBuddy | 基建 | 正式建立 Git 仓库，首次提交 a710502，纳入 2257 个源码与文档文件 | `.gitignore` `.git/` | 不适用 |
| 2026-11-05 03:45 | WorkBuddy | 文档 | 建立统一开发库，写入 AGENTS/PROJECT_STATE/CHANGELOG/CLAUDE | 根目录 4 个 md | 不适用 |
| 2026-11-05 03:40 | WorkBuddy | 迁移 | 项目从 C:\Users\hong2\Documents\ChatGPT 迁至 D:\Dev\StudyCheck，原路径改为 junction | — | 不适用 |

---

## 历史记录（2026-11-05 之前）

> 本项目在统一开发库建立前没有版本化的改动记录，只有逐次交接文档。
> 历史按"版本说明 md"归档，位置：
> - `01_处理过程/`（各版本说明、测试报告、根因分析）
> - `D:\C盘迁移归档\2026-10-27\学习实验平台开发\outputs\`（历史交付包）
> - `E:\UserData\DesktopArchive\Docs\`（桌面历史文档，2026-11-05 归档）

已知的关键历史节点：

| 日期 | 事件 |
|---|---|
| 2026-10-08 | v0.1.8 / v0.1.9 交付 |
| 2026-10-10 | v0.3.3 ~ v0.3.8 连续交付，含全量测试报告 |
| 2026-10-12 | v0.4.7 修复补丁、v0.4.8 全量交接（后端上线） |
| 2026-10-22 | v0.7.4 全量交接包（当前 D 盘基线来源）；v0.7.7 Release |
| 2026-10-23 | v0.7.8 ~ v0.7.12 连续 5 版；后端 sc-010/sc-011 |
| 2026-10-24 | v0.7.13/0.7.14 抖音下载引擎改造 |
| 2026-11-05 | 源码统一到 D:\Dev\StudyCheck，建立交接体系 |
