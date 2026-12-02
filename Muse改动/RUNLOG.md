# Muse 改动 · 任务书执行记录

> 任务书：`文件库\板块交付\20261125_任务书\01_洪铭浩_任务书_M1-M9_20261125.md`
> 总表：`文件库\板块交付\20261125_任务书\00_分工总表_20261125.md`
> 启动：2026-11-26 14:20，铭浩亲口授权：按任务书跑，前后端都可改，前提是不能改炸；服务器上传自己跑。
> 工作分支：`dev/muse-taskbook`（主干 main 不动，改完先在分支上验）
> 范围更新（2026-11-26 14:42，铭浩令）：M1–M9 按书里顺序与验收一路做到 0.13.0 发版（M9）；书里写明的本期不做（M6 推 0.14.0、SC-15、M8 第 2 段测试服）留下一期，除非他另外开口。
> 上线冻结（2026-11-26 14:43，铭浩亲口定）：全部活做到位、验到位，但有关于线上的都不要上线——不发 0.13.0（不改线上清单、不传安装包、不写发布）、不向生产部署任何东西、不动生产服务、不动生产数据库；每张卡状态记为“已做好、待上线”，等他点头再发。M9 只到分支合完、全量测试全绿、发版包本地备好为止；M7 只改代码加文档、不应用到生产；M2 清单脚本本地验、不推服务器 /opt/studycheck-updates；M4 端点本地验（MING 上跑后端测）、不上生产 Django。
> 完成报告：跑完后放他小米桌面 C:\Users\hong2\Desktop\Muse任务书执行完成报告_20261126.md，写清每张卡做了什么、测试证据、还剩什么、哪些是下一期的；过程文件仍留 Muse改动。
> 活数据源——线上团队知识库（服务器 /opt/team-kb，夏望是管理员兼评审员）：每波次边界复查两处——改动评审队列（系统/.review/*.json）与收件箱新上传（成员任务书、交接包、问题单）。队列里出现与任务书相关的改动单子，先报给夏望、由他评审，协调员与执行员不要自己批。2026-11-26 14:45 核实：队列为空；收件箱/上传为空；收件箱最新为 11-25 17:56《论文板块可复用的最小契约》。另收件箱 11-25 17:07《按时率统计接口口径七条》已转 M4 执行员作交叉证据（端点未挂载）。

## 决策（按任务书 §四的建议执行，铭浩可随时推翻）

1. 错误上报不带学生姓名/学校，统一 student_id，姓名仅后台可选展示。
2. 合入顺序先黄恩琪后冯思语，冯逐文件去重重出补丁。
3. 基线标识统一 b12cb5f。
4. M1b 移出本期；「已修复」状态本期不对学生展示。
5. K5 覆盖单学生请假；推送沿用「系统生成、人点确认、才推送」。

## 本周不做

- M6（SC-05 令牌改造，5 天）推 0.14.0；M8 第 2 段（测试服）；SC-15。

## 本周顺序（D1–D5）

- D1 上午：定 5 决策（已按建议定，见上）；回黄恩琪 12 问中的字段口径。
- D1 下午：M4 核冯思语是否已挂只读端点，能复用就复用（最高优先）。
- D2：M2 补清单便携包地址＋make_manifest.py。
- D3：M1 令牌盘点与轮换窗口评估（只盘点，先不切换）。
- D4：催黄君御 SC-45＋SC-42（M3 CI 前置）。
- D5：M9 合黄恩琪 9 补丁（第一步）。

## 铁律

- 动生产代码前备份；改完跑测试（后端 manage.py test / 前端 pytest），全绿才算完。
- 不改现有接口/路由/输出口径；新增只做加法；不碰学生 user_data、服务器数据库、人工校准值。
- 不整包覆盖主干；只交增量＋回滚说明。
- 服务器操作走 sudo -n；env/密钥文件绝不 cat 内容；令牌只经 stdin/服务端文件流转，不进聊天、日志、记忆。
- 每次动手前 git status 确认工作区干净；改动提交到 dev/muse-taskbook，写清改了什么、怎么验的。

## 进度

- 2026-11-26 14:21：文件夹已建，RUNLOG 已立；M4/M2/M1 三路并行启动。
- 2026-11-26 14:40：**旧令牌永久冻结（铭浩亲口令）**：旧令牌千万不要停，很多学院在用——M1 只做盘点，轮换/停用永久冻结，除非他本人改口。M1 报告已按冻结令修订：第 5 节轮换窗口与前置步骤作废留档；新增 1.5 节现行令牌生效环境与用量（近 7 天 87 学生/6 校/1,820 提交；近 30 天 119 学生/6 校/6,020 提交；按令牌拆分给不出，因请求不记所用令牌；设备 distinct 数给不出，因库里无设备标识）。M4、M2 不受影响，继续。
- 2026-11-26 14:42：范围扩大到 M1–M9 全跑通到 0.13.0 发版（M9）；本期不做（M6、SC-15、M8 第 2 段）仍留下一期。
- 2026-11-26 14:43：**上线冻结（铭浩亲口定）**：全部做到位、验到位，最后一公里停住——不发 0.13.0、不向生产部署、不动生产服务与数据库；每张卡状态“已做好、待上线”。M4、M2 两路已收到冻结令（本地验、不上生产），继续；M9 只到分支合完、全量测试全绿、发版包本地备好为止。
- 2026-11-26 15:03：D1 三路全部完成。M4：冯思语声称的 4 个端点全部不存在，新建 GET /api/assignments/insights/ 与客户端本地 GET /api/learning/insights，提交 c155e7d（12 文件，+4235 行），后端 475→485 项全绿，生产零改动，状态已做好、待上线。M2：make_manifest.py＋测试＋build_installer.ps1 调用＋便携包字段，提交 e9ab442（4 文件，+446/−1），6 例测试全过、故意改错版本号退出码 1、冯思语失败项通过、verify_all 全绿；注意：服务器线上清单 4 个便携包字段是在冻结令之前补的，备份在服务器（.bak-20261126-m2），回滚等铭浩点头。M1：盘点报告已按冻结令修订（第 5 节作废、新增 1.5 节用量）。
- 2026-11-26 15:03：第二波启动：M7（只改代码加文档）、M8 第 1 段（每日备份＋/health 告警，定时任务只备文件不安装）、M1 收尾（gitleaks＋交付包规范＋40 个 zip 补扫）、M9 就绪核查（合入就绪＋门禁核对＋CHANGELOG 草稿，不合并不发版）。第二波执行员一律不自己 git commit，改完写 COMMIT_MANIFEST，由协调员顺序提交。

- 2026-11-26 15:14–15:18：第二波全部完成。M9 就绪核查：廖一涵已合入（6718a71／b12cb5f 在 main 祖先链）；黄恩琪 9 补丁、冯思语 7 补丁、黄君御 K1／K2／K3 均未到，无法合；门禁 1 通过／3 不通过／5 未知；报告＋CHANGELOG 0.13.0 草稿已备，未合并不发版。M8 第 1 段：备份＋告警脚本与 4 个 unit 文件已备，未安装、未启用；磁盘 89%／剩 4.2G；告警 webhook 待铭浩提供。M7：settings.py DEBUG 默认 False、WAL＋busy_timeout、deploy.sh 加 check --deploy，本地全绿；待上线；发现 deploy.sh 默认 ENV_FILE（/etc/homework-web.env）服务器上不存在、评审库 WAL 需 receiver／reporter 各补一行。
- 2026-11-26 15:30：M1 收尾完成。gitleaks 全历史 54 条、0 条涉三令牌（任务书验收“0 条”未达成，54 条待人工处置）；交付包规范 docs/交付包生成规范.md 已写；板块交付外 zip 补扫 247 个→126 独立内容，61 命中，其中 9 个包命中服务端现行值（1 个还含现行 admin_token），冻结令下只盘点不处理。收尾执行员未碰 4 个未提交文件、未改 RUNLOG、未 commit。
- 2026-11-26 15:35：团队库复查：系统/.review/ 为空，今日无新上传（收件箱最新仍为 11-25 文件）；无与任务书相关的改动单子需报夏望评审。
- 2026-11-26 15:35：M5／M3 未开始：M5 等廖一涵 L3（未开始）；M3 等黄君御 SC-45／SC-42（未开始）且无 org 远端；是否由我们代做等铭浩定。M9 合入卡住：三路补丁未到。
- 2026-11-26 15:40：协调员顺序提交（分支 dev/muse-taskbook）：M7 dacd5ce、M8 4051d11、M1 交付包规范 851176d；收尾一笔（M2 报告、M9 报告＋0.13.0 草稿、OVERRIDE、RUNLOG）随后提交。4 个铭浩未提交文件原样未动、未提交。
- 2026-11-26 15:40：完成报告已放小米桌面 C:\Users\hong2\Desktop\Muse任务书执行完成报告_20261126.md。

## 第二轮范围扩大（2026-11-26 18:22，铭浩令）
- 任务书全部功能全部实现：之前“本期不做”的 M6（SC-05）、SC-15、M8 第 2 段（测试服）现在也要做。M1–M9 全量 + SC-15，全部实现、全部验过。
- 其他铁律不变：上线冻结（不发版、不部署生产、不动生产服务与数据库）、旧令牌冻结、主干 main 不动、铭浩未提交的 4 个文件绝不碰。
- 铭浩每半小时看一次进度（定时任务读 RUNLOG.md 与 git log）：每完成一个有意义的步骤立刻更新 RUNLOG（做了什么、测试结果、还卡在哪），不要攒到最后。
- 新增第四路：M6 + SC-15 + M8 第 2 段。
- 2026-11-26 18:23：M3 启动。已读任务书 M3 节、首轮报告、RUNLOG、黄君御 v2；MING 分支 dev/muse-taskbook，HEAD 09e304f，4 个铭浩未提交文件原样未动。确认库里无 .github、无 requirements.txt、无 skills/（SC-45/SC-42 仍未交付）。团队库评审队列为空，收件箱最新仍 11-25 17:56，无新单。正在摸清双端测试命令。
- 2026-11-26 18:24 M9 第二轮启动：分支 dev/muse-taskbook，HEAD 09e304f；库里仅 main 与 dev/muse-taskbook，无 remote，无 huangenqi/fengsiyu 分支。4 个铭浩未提交文件原样未动、未提交。
- 2026-11-26 18:24 M9 团队库复查：系统/.review/ 为空（0 单），收件箱最新仍 11-25 17:56《论文板块可复用的最小契约》，待导入为空；自首轮后无新上传、无与任务书相关的改动单子，无事需报夏望评审。MING 全盘重扫进行中。
- 2026-11-26 18:27 M9 跟踪文件核查（git ls-files，2603 个）：docs/交付包生成规范.md 已入库（851176d），首轮门禁 8 的“规范不存在”已解决；verify.md 仍 0 个；.github/workflows 仍无；collect_patch.py 仍无；*.patch 跟踪文件 0 个；K*_MDS_*.zip 0 个。VERSION 仍 0.12.1 未改，正确；迁移最大仍 0018，0019 可用。MING 全盘重扫已改 WMI 脱离会话重跑，待结果。
- 2026-11-26 18:30 M5 启动：已读任务书 M5、廖一涵 L3 v2、首轮报告；活后端定位在 源码工作区/v0714-independent-20261024/02_后端/homework_web（M4 端点同处）；团队库复查：系统/.review/ 为空，收件箱最新仍为 11-25 文件，无与 M5 相关的改动单子。下一步：建 telemetry/ app（ClientEvent、指纹、限流、日志包、90 天清理）+ 契约文档。
- 2026-11-26 18:29 M9 三路补丁重扫完成：仍全部未到。统一库无 remote、无 huangenqi/fengsiyu/黄君御分支，跟踪文件 *.patch 0 个、collect_patch.py 0 个、K*_MDS_*.zip 0 个；D:\Dev 全树与桌面/下载/文档 *.patch 仅命中 Go 工具链 9 个与 11-18 播放修复 2 个（均无关）；文件库 15:15 后无新文件；任务书目录仍只有 00-05 六个文件。门禁 2 重跑 make_manifest.py --check-only 退出码 0，三处 0.12.1，sha 与首轮一致。CHANGELOG 0.13.0 草稿已按第二轮复核更新（gitleaks 54 条、交付包规范已入库 851176d、门禁 1 通过/5 不通过/3 未知）。
- 2026-11-26 18:33：M3 CI 文件已建：.github/workflows/ci.yml（4 作业：后端 manage.py test dashboard、学生端 pytest 03_前端/tests、联调 pytest 04_测试与联调/tests、版本一致性 make_manifest --check-only、MD 体检待 SC-42 跳过告警），YAML 校验通过（4 作业）；README 加徽章（<ORG>/<REPO> 占位，待组织仓库地址）；提交 0a2baf1（2 文件 +111 行）。SC-45 锁文件仍无，安装步骤先用现行 requirements.txt 兜底。下一步：在 MING 本地跑 CI 的测试任务。
- 2026-11-26 18:32 M9 本路提交 f19e26a（4 文件：RUNLOG_M9_20261126.md、CHANGELOG 0.13.0 草稿、m9_search_r2.ps1、m9_search_r2.txt）。补记：M3 路在我查库之后提交了 0a2baf1，.github/workflows/ci.yml 现已入库；门禁 1 仍不通过（有工作流文件、无 CI 运行记录），总分仍为 1 通过/5 不通过/3 未知。三路补丁仍未到，合入继续卡住，等协调员定夺找谁要。
## M9 第二轮完成（2026-11-26 18:30）
- 三路补丁重找一遍，全部仍未到，合入无法开始（与首轮一致）：黄恩琪 9 补丁、冯思语 7 补丁、黄君御 K1/K2/K3 均无；团队库收件箱自首轮后无新上传，评审队列为空。
- 准备工作做完：门禁重核 通过 1/不通过 5/未知 3；CHANGELOG 0.13.0 草稿补全（工作区，未入正本）；发版包未构建（VERSION 仍 0.12.1，正确）。
- 提交：f19e26a、451883d（dev/muse-taskbook）。搜索脚本与输出已提交（Muse改动/m9_search_r2.ps1、m9_search_r2.txt）。
- 注意：M3 路提交了 0a2baf1（CI 工作流已建，无 CI 运行记录）；补丁缺口关键在微信附件——需三人把补丁放到 MING 或团队库收件箱才能合。
## 收尾要求补充（2026-11-26 18:31，铭浩令，经主 agent）
- 第二轮做完后，把产出的报告/文档传到团队知识库：服务器 POST /api/upload-kb（http://127.0.0.1:8765/api/upload-kb），token 服务器端取 TOKEN=$(sudo cat /etc/team-kb-muse.token)，绝不进文件/日志/聊天；上传 by 写“洪铭浩”。
- 现成脚本：服务器 /tmp/kb-upload-20261126/kb_upload_server.py（用法：python3 脚本 <装 md 文件的文件夹>）；第一轮 15 份已用它传完并核验（771→786 篇，活动 by=洪铭浩）。
- 传完把结果写进 RUNLOG 并报主 agent。
- 2026-11-26 18:45 M5 代码已落盘：新建 telemetry/ app（ClientEvent/EventFingerprint/LogPackage、指纹 sha1、每机每小时 30 条限流、日志包 ≤5MB 返回 FB-日期-编号、purge_client_errors 90 天清理）+ 契约文档 homework_web/docs/client_errors_api.md；settings/urls 只做加法。迁移 0001 已生成。telemetry 测试 18/18 全绿（RC=0）。下一步：跑全量后端回归，确认无改炸，再提交。
- 2026-11-26 18:36：M3 本地实跑第一轮：版本一致性 exit 0（1s）；学生端 03_前端/tests 296 passed（15s，exit 0）；后端 manage.py test dashboard 与联调 04/tests 均失败，根因相同：M7 把 DEBUG 默认改 False 后缺 DJANGO_SECRET_KEY 即拒绝启动（settings.py:24），04 有 1 个收集错误 test_v052_answer_gate_and_timer.py。已按 M7 报告的隔离口径给 CI 两个作业补测试环境变量（测试专用假 SECRET_KEY、DJANGO_DEBUG=false、两库路径指临时目录），提交 ec4de77；正用同样环境变量在 MING 全量重跑。

- 2026-11-26 18:35: 第四路启动（M6 + SC-15 + M8 第 2 段）。侦察结论：SC-15 在统一库/团队库里无详细定义，只有总表一句话“开发者版与发布通道，需要构建体系改造”——验收口径由本路按现有更新链路拟定，写进报告等铭浩确认；团队库系统/.review/ 为空，收件箱无新改动单子（18:30 上传的只是第一轮报告），无事需报评审。
- 2026-11-26 18:35: M6 锚点已定：共享令牌在 receiver authorized()（Bearer/X-Homework-Token，对 api_tokens），身份取请求体 student_name/student_id（cloud_submit.py 发，receiver save_payload 前未校验归属）；Django 侧 accounts 仅 0001 迁移，设备令牌新模型走 0002；settings.py 与 homework_web/urls.py 正被 M5 路改动（未提交），本路不碰这两个文件，令牌校验密钥走环境变量现读（M5 同款做法）。
- 2026-11-26 18:35: M8 第 2 段锚点已定（服务器只读实查）：生产 7 服务全 running，端口 18790/18800/18820/18830/18840 在用，189xx 空闲；web 根目录 /srv/studycheck/current/cloud_services/homework_web，env /srv/studycheck/secrets/staging.env，receiver 配 /srv/studycheck/runtime/config/receiver.json。测试服拟用 web 18880 + receiver 18791、独立库/独立 env/独立服务名 sc-test-*，只备文件不安装。
- 2026-11-26 18:52 M5 已提交 f361d83（telemetry/ 16 文件，+992 行），telemetry 测试 18/18 全绿；全量后端回归 Ran 551 tests in 178.363s，OK，RC=0，未改炸。状态已做好、待上线。等廖一涵 L3 客户端联调与负责人定 TELEMETRY_API_TOKEN 取值；本路日志在 Muse改动/RUNLOG_M5_20261126.md。
## M5 第二轮完成（2026-11-26 18:52）
- 错误回传服务端已做好、待上线：新建 telemetry/（ClientEvent / EventFingerprint / LogPackage 模型、指纹 sha1(类型+堆栈前5帧去行号)、POST /api/telemetry/events/ 批量≤50+幂等+每机每小时30条限流、POST /api/telemetry/log-packages/ ≤5MB、管理员下载、purge_client_errors 90天清理、契约文档 docs/client_errors_api.md）。
- 提交：f361d83（dev/muse-taskbook，16 文件 +992 行）。
- 测试（MING 本地，绝未碰生产）：telemetry 18/18 全绿；全量后端回归 551 项全绿。
- 口径决策：端点不要求 Django 登录，但要求 Authorization: Bearer <TELEMETRY_API_TOKEN>（新环境变量，不复用三旧令牌；未配置返 503）；幂等键用客户端 dedup_key，不用指纹当幂等键。
- 端到端验收待廖一涵 L3 客户端联调；TELEMETRY_API_TOKEN 取值与清理定时任务排期待负责人定。团队库复查 18:30：评审队列为空，收件箱无新上传。
- 2026-11-26 18:42：M3 本地实跑第二轮（带 CI 同款测试环境变量）：后端 manage.py test dashboard exit 0，485 项 OK（154.5s，与 M4 基线一致）；学生端 03_前端/tests exit 0（12s）；版本一致性 exit 0。联调 04/tests 仍在跑（1005 项，进度约 21% 时已见 2 个 F，跑完再报）。
- 2026-11-26 18:47：M3 本地实跑全部完成：后端 485 项 OK（158s）、学生端 03_前端/tests 296 passed（12s）、版本一致性 exit 0；联调 04/tests exit 1（379s）：2 failed / 994 passed / 9 skipped，两项失败都在 test_v0711_update_manifest_direct.py（更新器走 http_compat 双路后测试假设过期，与 M3 无关，修不修等协调员定）。CI 文件本身已完成（提交 0a2baf1、ec4de77），状态已做好、待上线；线上验证、分支保护、徽章真实地址均待组织仓库。
## M3 第二轮完成（2026-11-26 18:47）
- CI 已做好、待上线：新建 .github/workflows/ci.yml（4 个作业：backend-tests、frontend-tests、version-consistency、md-check 待 SC-42 跳过 stub）+ README 徽章（<ORG>/<REPO> 占位，未猜地址）；YAML 校验通过。
- 提交：0a2baf1、ec4de77、ddf4510（dev/muse-taskbook；ddf4510 为本路日志 RUNLOG_M3_20261126.md）。
- 测试（MING 本地，CI 同款环境变量）：版本一致性 exit 0；后端 dashboard 485 项 OK；03 前端 296 passed；04 套件 994 passed、9 skipped、2 failed——2 项先天失败（test_v0711_update_manifest_direct.py，测试假设 fetch 走默认 urlopen/build_opener，现行实现走 http_compat 双路，假设已过期；与 M3 无关，本路未改源码与测试；修不修等铭浩定）。
- 待 SC-45（requirements-lock.txt、bootstrap.ps1 未交付，CI 先用现行 requirements.txt + warning）、SC-42（md-check 接线待定稿）。无 GitHub 远端，Actions 未真实跑过；分支保护待组织仓库建好后配置。
- 团队库复查两次：评审队列为空，收件箱最新仍 11-25 文件。
[2026-11-26 19:10] R2-M6 完成并提交 a6474d2：SC-05 设备令牌（Django DeviceToken/ActivationCode + 接收端核验 + 客户端激活）。测试：后端 accounts 25 项 OK，全量 568 项 OK；前端 24 项 OK；接收端 12 项 OK。只读开关默认关，待铭浩定开启时机；客户端激活入口待 Django 公网 origin 确认后再接线；旧令牌一枚未动。
[2026-11-26 20:05] R2-SC-15 完成（待提交）：开发者版与发布通道（清单 channel 门禁 + dev 清单独立文件 + dev 构建 -Channel dev -DevBuild N + 热更新排序通道感知）。测试：前端全量 314 项 OK；发布清单 9 项 OK；版本自检通过；构建头抽取 dev 0.13.0-dev.3 / stable 0.13.0 / 回写 0.13.1 均对。卡片无验收，口径是我定的 7 条、等铭浩确认；dev 安装包全量构建未跑，留到第一次发 dev 版时按报告操作。
2026-11-26 约21:40 [M8第2段-测试服] 完成并提交。docs/cloud.md 已写（域名/端口/目录/服务/环境变量名/隔离表）；测试服套件 8 个文件已备好（sc_test_web/receiver.service、env/receiver.json/Caddy 模板、preflight/install/verify 三脚本），端口 18880/18791、独立空库、独立令牌、独立服务名。验证：bash -n 三脚本过、preflight 服务器干跑 exit 0（7 个生产服务全 active、端口空闲）、systemd-analyze verify 两单元 exit 0（/tmp 替身）、MING Django 测试 env check 无问题、migrate 全应用、空库建成。未装未启未碰生产。待定：测试域名 test.和美绣品.top 待铭浩定；安装启动待点头；≤2h 重建首次安装时计时；Uptime Kuma 仍未做（不在第2段）。
## 第二轮收尾：M4/M7 遗留项（2026-11-26，协调员）
- M4 比例来源定稿：保持 v1 取云档案 watch_summary；切计时表只需改 _episode_ratios 一个函数（切换点已写进 M4 报告），上线前不切。
- M4 按时判定：暂定 0.85/0.90 + 有回执 + 不晚于截止时间；需求定稿五条未在统一库找到原文，正式定义等铭浩/冯思语确认。
- M7 env：deploy.sh 默认 ENV_FILE 改为 /srv/studycheck/secrets/staging.env（与生产一致；可用 ENV_FILE 环境变量覆盖），只改代码，未应用生产。
- M7 评审库 WAL：receiver_server.py 与 report_worker.py 的 init_db 各补一行 PRAGMA journal_mode=WAL；功能验证：真实 init_db 在临时库上跑，journal_mode 均为 wal（Muse改动/test_m7_wal.py，WAL_TEST PASS）。忙等待仍用各连接自带 timeout；review_hub 的只读/写连接未动（同库文件已是 WAL，读连接自动走 WAL）。
- 提交：fb75678（M7 代码）。
## 第二轮收尾：团队库上传完成（2026-11-26 19:45）
- 第二轮产出 10 份 md 已传团队知识库（POST /api/upload-kb，by=洪铭浩；脚本 /tmp/kb-upload-20261126/kb_upload_server.py）：完成报告第二轮版、RUNLOG_M3/M5/M9/R2、M6 报告、SC-15 报告、M8 第 2 段报告、CHANGELOG 0.13.0 草稿、COMMIT_MANIFEST_M8_2。
- 核验：10/10 OK、fail=0；篇数 793→803（+10）；文件已在 收件箱/上传（20261126-194549/50）；上传前扫过 10 份，无 11 位数字串、无令牌值、无口令。
- 注意：传之前篇数已是 793（第一轮传完是 786），中间团队成员又传了 7 篇。
