# StudyCheck 0.14.0 Phase 1 收尾验证证据

- 日期：2026-12-04
- 分支：`release/0.14.0`
- 最终 HEAD：`7476b27e991732234a5c042213bd14dce902e2d5`
- `main`：`a2ff9d63`（未动）；`release/0.13.0`：`100b9d70`（未动）
- 状态：**已做好、待上线**（不发版、不部署、不动生产服务与数据库、不停旧令牌）

## 1. 落盘提交（100b9d70 → 7476b27）

| 提交 | 内容 |
| --- | --- |
| `4356a7f` | 后端：任务书库 7 个新接口 + 2 张新表（0019）+ 种子命令与清单 + 教师端页面 |
| `0d470c6` | 延期同步 |
| `8435862` | manifest 版本 |
| `65c3e87` | CSRF：三个写接口按既有令牌接口口径补 `@csrf_exempt`（中间件 CSRF 使真机 POST 一律 403） |
| `0197b30` | 前端：认领/同步/代理链路 + `library_client.py` |
| `50a0147` | 种子：13/28 项上架临时库（15 项卡在远端核对门，见 §6） |
| `5efe4b6` | P08：`load_task_config` 单 choke point 自愈（连梓浩报告，播放页入口） |
| `42ee847` | P09：旧解析器版本配置卡死时重解析归位下载目录（郑仰博 Z2） |
| `71ceff3` | P10：脏观看数据持久化修复（郑仰博 Z3） |
| `af250a3` | P11：旧用户目录 `markdown_path` 归一化到真实文件（苟少杰 G1） |
| `7476b27` | 兼容实测：PLAN §7.1 的 7 个新测试（`03_前端/tests/test_library_compat/`） |

问题总数 58 → 65 项（全量扫查新增郑仰博 Z1/Z2/Z3、苟少杰 G1、教师后台 UI T1/T2/T3）；已修已落盘 27 项，已修未落盘 2 项（P06、W09），其余见 §6。

## 2. 全量回归（最终 HEAD 7476b27，MING 真机）

| 套件 | 结果 |
| --- | --- |
| 后端 `manage.py test dashboard` | 649 passed，0 failed（254.248 s；含 `tests_library` 41 个） |
| `makemigrations --check` | exit 1，仅既有 telemetry 漂移（`0003_alter_clientevent_event_type_and_more`，3 处 Alter field；`100b9d70` 基线已有，只记录、不修） |
| 前端 `pytest 03_前端/tests` | 447 passed，0 failed（23.69 s；440 基线 + 7 个新增兼容测试） |
| 联调 `pytest 04_测试与联调/tests` | 1025 passed，9 skipped，4 subtests passed（全量重跑，315.71 s，exit 0；首轮 1 败见下方附注） |
| 版本一致性 `verify_version.py` | exit 0（VERSION / `_build_version.py` / manifest 均为 0.14.0） |
| 现场联调（本地 18080 + 临时库） | HTTP 断言 28/28，代理断言 12/12，0 失败 |

联调附注（首轮 1 败，属传输层抖动，非产品逻辑失败）：最终 HEAD 首轮全量回归（END 02:07:16）联调为 1 failed、1024 passed、9 skipped、4 subtests passed、325.54 s、exit 1，唯一失败用例为 `04_测试与联调/tests/test_v0913_authz.py::test_plan_fetch_with_no_token_is_rejected`。服务端日志显示该请求已正确返回 401（`[2026-12-04 02:05:44] 127.0.0.1 "POST /api/study-plan HTTP/1.1" 401 -`），客户端在读响应时 socket 被中止（`ConnectionAbortedError: [WinError 10053]`）。单文件诊断重跑 8 passed in 5.83 s（含失败用例本身）；两轮 CI 的“学生端 + 联调测试（pytest）”job 均 success。按协调员决定全量联调重跑一遍（START 02:22:39，END 02:27:55）：1025 passed，9 skipped，4 subtests passed in 315.71 s，exit 0，与 af250a3 基线（1025 passed / 0 failed）一致，0 失败。


## 3. 客户端兼容实测（PLAN §7.1，6 步）

方法：手造旧版 `user_data`（2 门进行中课程、2 份 Codex `task_config`、1 条已提交记录、旧版 Assignment 缓存；身份为合成的“测试学生甲/测试学校”，不含真实学生姓名学号）；隔离 `tmp_path/user_data`，不碰真实数据。7 个测试一次通过（6.51 s）。

| 步 | 测什么 | 结果 |
| --- | --- | --- |
| ① 快照 | 旧版值：课程 A 1/2（50%）、课程 B 0/2；task_config 的 `source_content_key`；提交 1 条；已导入课程清单 2 门 | 全部记录在案，数值与预期一致 |
| ② 模拟更新 | 只切代码到 0.14.0，user_data 不动 | 无文件被改动 |
| ③ 打开 | `/api/state` OK；`learning_progress.json` 不变；task_config 三道门全过、无需重导；已导入课程清单不变；进行中任务仍在“我的任务”且可点 | 通过（打开前后快照逐项比对一致） |
| ④ 接着做 | 看一集：进度 +1 且落盘（1/2 → 2/2，100%）；提交一次：自查 → 本地库落盘 → 进入待上传队列（pending_count 0 → 1）；旧提交仍在结果卡片里 | 通过 |
| ⑤ 认领新链 | 认领 P0-4 C++Qt：桩服务按服务端契约应答——首次 201、重复认领幂等、第 4 门 409 `claim_limit_reached`、离线时 `network` 提示且不写本地状态；认领后同步 → 激活 → 进度/提交能跑；必修任务计入 3 门上限 | 通过；现场联调（真后端，临时库 4 项）HTTP 28/28、代理 12/12 再验一次 |
| ⑥ 改名/移动回归 | MD 文件改名后 `course_adoption` 按内容哈希（末 12 位内容摘要）重链旧进度 | 通过（进度 2/2 保留，`course_key` 不变）；已知边界：`runtime_context.load_task_config` 本身不做内容查找（既有行为，未改） |

硬约束核对（PLAN §6.2–6.3）：`LEARNING_TASK_CONFIG_SOURCE_POLICY` 仍为 `md-codex-explicit-v3`；`learning_course_key` / `learning_course_content_key` 算法与 task_config 文件名/目录零改动（`progress_store.py`、`runtime_utils.py`、`path_context.py` 在 `100b9d70..7476b27` diff 中未出现）；更新时不删 `learning_task_configs/` 下文件；不给旧 task_config 加默认值回填。

## 4. 后台平滑升级验收（铭浩 20:40 硬要求）

- diff 核对（`100b9d70..7476b27`）：后端 11 个文件全部纯加行、零删除（`models.py` +104/-0、`urls.py` +24/-0，其余 9 个为新文件）；`views/api.py`、`md_library.py`、`views/common.py`、`views/pages.py`、`views/actions.py` 零改动；种子提交只加 3 个新文件。
- 0019 迁移：2 个 `CreateModel`（LibraryItem、ClaimRecord），零 `AlterField`、零 `DeleteModel`，现有 0018 个迁移文件一个不动；旧 Assignment 行保持 NULL-deadline = 开放语义，无数据迁移。
- 新接口（只增不改）：学生侧 7 个——`api/library/`（列表）、`api/library/<id>/`（详情）、`api/library/<id>/claim`（认领）、`api/library/my-claims/`、`api/library/claims/<claim_id>/`、`.../withdraw`、`.../extend`；教师侧 4 个——`teacher/library/`、`teacher/library/claims/`、`teacher/library/extend-requests/`、`.../decide/`。`my-claims` 排在 `<library_item_id>` 之前（顺序注释在位）。无必填新字段、无旧字段含义改动、无旧接口删除。
- 旧版客户端流程冒烟：以后端 Django test-client 跑旧接口用例为准——全量 649 里含 `tests_assignment_delivery`、`tests_md_library`、`tests_student_token_scope`、`tests_learning_dashboard`、`tests_teacher_api` 等旧接口模块，全过即算冒烟通过。
- 诚实说明：没有真实旧版客户端二进制在手，端到端旧客户端实测跑不了——该部分按接口契约逐项核对，记为“未实测、只核对了契约”。

## 5. 两轮 CI 全绿（workflow_dispatch，`release/0.14.0`）

| 轮次 | 主 CI（CI） | MD Check |
| --- | --- | --- |
| 第 1 轮 | run 47167529952，success（后端测试、学生端 + 联调测试、版本一致性，三 job 全 success） | run 47169054476，success（MD 体检 SC-41 / SC-42 真门禁 success） |
| 第 2 轮 | run 47169209149，success（三 job 全 success） | run 47170846664，success（MD 体检 success） |

链接：
- https://github.com/minghaohong/StudyCheck/actions/runs/47167529952
- https://github.com/minghaohong/StudyCheck/actions/runs/47169054476
- https://github.com/minghaohong/StudyCheck/actions/runs/47169209149
- https://github.com/minghaohong/StudyCheck/actions/runs/47170846664

CI 是核对，MING 本地跑是权威；两轮均在最终 HEAD `7476b27` 上触发。4 个 run 均已用 `gh run view --json jobs` 直查复核：结论均为 success，headSha 均为 `7476b27e991732234a5c042213bd14dce902e2d5`，event 均为 workflow_dispatch。

## 6. 仍阻塞 / 待他定的项

- 15 包远端核对门：种子 13/28 上架，15 项卡住（抖音单元为工具系统性限制、codex W1 两个视频 B 站 62002、QB-U05/U06 卡上缺时长）；是否放宽门待他定，绝不擅自绕过。
- 三包 validate FAIL 的 MD/校验器：激光、C++Qt、PCB。
- Y02：打开/重启课程时是否自动重扫，待他拍板。
- X17：播放未验（钰莹与连梓浩两例都只验到任务页加载，未实际播放）；不要直接微信问她。
- `watch_log.json` 里 1200 旧事件仍是 follow-up（P10）。
- `P11_VERIFICATION.md` 需更正的两处。
- 原 manifest 哈希过期。
- P11 方案 (b)（`progress_store._load_task_config` 入口归一化 +9 行，覆盖其他调用方拿旧路径的同类失败；三轮全绿、已备好验好）要不要单独立项跟进——已落的 (a) 只修播放页入口。
- gitleaks：R 组是公开代码里的共享客户端 key，吊销未执行（换值需发版级迁移，等他定）；SC-05:49 一条真值令牌（临时库内有效、生产不受影响）整改二选一等他定；29 条可扩基线条目已备好，待追加进仓库根 `.gitleaksignore`。
