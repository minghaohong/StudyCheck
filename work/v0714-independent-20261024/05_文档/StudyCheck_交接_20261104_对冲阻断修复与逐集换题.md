# StudyCheck 交接文档 · 2026-11-04 · 对冲阻断修复 + 四位学生逐集换题

- 日期：2026-11-04
- 代码工作区：`C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024`
- 交付物输出区：`C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\output\`
- 版本状态：源码 `VERSION` 已置 `0.9.17`；**安装包尚未重打**（`release安装包` 里仍是 v0.9.16，不含今天修复）

---

## 0. 今天做了什么（一句话）

用**学生现役的「最新后端进度版」包**做基底，给四位学生重制了逐集换题版续学 md；
同时修掉了一批**逻辑对冲型阻断**（要求互相打架导致正常操作走不通），
并把**逐集题目与隐藏评分口径真正接进 Codex 自查**。

---

## 1. 修复清单

### 1.1 真实导入测试抓到的三个应用侧缺陷

| # | 现象 | 位置 | 修法 |
|---|---|---|---|
| 1 | 用 `[标题](url)（时长 X）` 写法时，导入后每条任务 URL 变成 `?p=16)（时长` → 播放/下载全挂 | `03_前端/learning/md_parser.py`（三处 URL 正则：159/203/257 行附近） | 行内 URL 终止符补 `)` 与 `）`；Markdown 链接 `](url)` 现可正确截断 |
| 2 | **P0**：223KB 的大 md 撞「文件 >200KB 且无分天任务 = 旧课程册缓存」保护，导入直接报错；而 >22000 字符的 md **生产本来就走本地全量解析**，同样会踩中 | `03_前端/workflows/task_config_generate.py` → `generate_local_config` | 本地降级配置也生成**分天 `video_tasks`**（每 ≤20 集一天，142 集自动分 8 天），大 md 不再被误判为旧缓存 |
| 3 | 任务标题带脏尾巴：`视频：[P026 …]( )（时长 21:35）` | `03_前端/learning/video_items.py` → `line_title_from_video_url` | 支持**嵌套方括号**的 Markdown 链接解包；剥掉 `（时长 X）`/`｜X｜` 尾巴；去掉行首「视频：」→ 现在是 `P026 5.2 [番外] 按钮驱动程序编写` |

### 1.2 对冲阻断修复（本轮主题）

| # | 对冲（两边互相打架） | 位置 | 修法 |
|---|---|---|---|
| 4 | **要求「看完才能交」× 提供「用系统播放器看」**：系统播放器不计时 → 学生卡死交不了 | `03_前端/services/playback_page_service.py`（卡顿/解码失败 → `degraded_playback` 标记）、`03_前端/desktop/playback_controller.py`（`record_progress`） | 内置播放器连续卡住 ≥2 次或解码失败时，**降级为「低监管」计时**（服务端权威墙钟），观看时长照常累计、闸门照常可用 |
| 5 | **课表按日期排的任务** vs 硬闸门：日期体系后台还在开发，却用「超过截止日」拦住提交 | `03_前端/learning/day_submit_store.py`（`day_readiness` 的 deadline 检查） | deadline 检查改为 **advisory**：只提示、只写进提交包给老师看，不参与 `ready`，不拦提交 |
| 6 | **云端身份 403 死循环**：云端说「没这个人的档案」→ 界面只让「回首页重同步」，而首页带的还是同一个被拒的码 → 课表/计划/补交/进度全线不可用 | 新增 `03_前端/services/cloud_identity.py`；接入 `services/study_plan_service.py`、`services/schedule_service.py`、`services/resubmit_gate.py`、`workflows/cloud_profile.py` | 云端返回 `IDENTITY_NOT_FOUND` → **清码重建并重试一次**（首次建档语义，允许不带码）；码错时给出「向老师确认恢复码」的可执行指引，不再让人反复点首页 |
| 7 | **参考答案泄漏到学生界面**：`card_rubrics` 写进 `task_config`，而 `task_config` 会随课程视图返回前端 | `03_前端/workflows/task_config_generate.py`、`03_前端/workflows/submit_review.py` | 评分口径**不落配置**，改为自查时从 md 现场解析；`task_config` 只保留学生该看到的逐集题目 |
| 7b | **自愈递归无上限**：云端在「无码建档」时若仍回同一错误码，会无限递归 | `services/study_plan_service.py`、`services/schedule_service.py`、`services/resubmit_gate.py` | 加 `self_heal_attempted` 标志，自愈只做一次 |
| 8 | **md 作答区 × 软件答题窗**双通道：两边都能填 → 学生不知道填哪边，自查判缺项 | `output/续学MD重制_20261104/generate_mds_v2.py` | md 作答区改写为「正式作答以软件内的本集答题窗口为准；这里可写草稿」 |

### 1.3 后端（接收端）配合修改

| # | 内容 | 位置 |
|---|---|---|
| 9 | `IDENTITY_NOT_FOUND` 由 **400** 映射为 **403**（语义是身份问题；前端按 `error_code` 判断，不依赖状态码） | `02_后端/receiver/receiver_server.py` |
| 10 | **建档时把新恢复码随响应带回**（`/api/study-plan`、`/api/student-schedule`）——否则客户端「清码重建」后本地没码，再也发不出带码请求，自愈断在半路 | `02_后端/receiver/receiver_server.py`（`handle_study_plan` / `handle_student_schedule`） |

### 1.4 逐集题目 + 隐藏评分口径接入 Codex 自查

| # | 内容 | 位置 |
|---|---|---|
| 11 | 新增**逐集作业卡解析**：兼容现役包的裸 URL 分集行 `- P027 标题｜30:09｜url` 与卡片格式 `### T001｜P016 标题`；解码 `STUDYCHECK_EVAL_V1` 隐藏块 | `03_前端/learning/md_parser.py` → `extract_episode_cards` / `decode_eval_payload` |
| 12 | **每集题目按 `video_url` 绑到那一集** → 每集答题窗口只显示本集那一道题 | `03_前端/workflows/task_config_generate.py` → `generate_local_config` |
| 13 | Codex 自查输入新增「**本次提交的逐集题目与判分口径**」段落（本集题目 + 判分参考要点 + 评分标准 + 满分） | `03_前端/workflows/submit_review.py` → `build_episode_question_scope`；`03_前端/services/codex_input_index.py` |
| 14 | 大 md 导入时**课程级语义规则由 Codex 解析**（提交范围/自查口径/教师评审口径/红线/截止时间），Codex 不可用时优雅降级、不阻断导入 | `03_前端/workflows/task_config_generate.py` → `_enrich_episode_config_with_codex` / `_episode_policy_excerpt` |

> 说明：本地解析只负责**确定性结构**（分集、视频、分天、每集题目），**语义规则归 Codex**；
> 自查判定始终由 Codex 执行（`codex_service.run_student_check`）。

---

## 2. 文件位置总表

### 2.1 改动的源码（今天）

| 文件 | 改了什么 |
|---|---|
| `03_前端/learning/md_parser.py` | URL 终止符补 `)）`；新增逐集作业卡解析 + 隐藏块解码 |
| `03_前端/learning/video_items.py` | 标题提取：嵌套方括号、剥时长尾巴、去「视频：」 |
| `03_前端/learning/day_submit_store.py` | deadline 检查降级为 advisory（只提醒不拦截） |
| `03_前端/workflows/task_config_generate.py` | 本地配置补分天 `video_tasks`；逐集题目按 `video_url` 绑定；Codex 语义规则富化 |
| `03_前端/workflows/submit_review.py` | 新增 `build_episode_question_scope`（逐集题目与判分口径） |
| `03_frontend/workflows/cloud_profile.py`（实为 `03_前端/workflows/cloud_profile.py`） | 身份同步自愈（`IDENTITY_NOT_FOUND` → 清码重建） |
| `03_前端/services/codex_input_index.py` | Codex 输入索引新增逐集口径段落 |
| `03_前端/services/cloud_identity.py` | **新增**：恢复码存取/清除、错误码判定、可执行指引文案 |
| `03_前端/services/resubmit_gate.py` | 自愈重试 + 指引文案；`remember_recovery_code` 转调 `cloud_identity` |
| `03_前端/services/study_plan_service.py` | 同上 |
| `03_前端/services/schedule_service.py` | 同上 |
| `03_前端/services/playback_page_service.py` | 播放页卡顿/解码失败 → 标记降级播放 |
| `03_前端/desktop/playback_controller.py` | 降级播放 → 按服务端权威墙钟记低监管证据 |
| `02_后端/receiver/receiver_server.py` | 错误码→403 映射；建档时回传恢复码 |
| `03_前端/VERSION` | `0.9.15` → `0.9.16` → `0.9.17`（**尚未打包**） |

### 2.2 新增/更新的测试

| 文件 | 覆盖 |
|---|---|
| `04_测试与联调/tests/test_v20261104_real_md_import.py` | 4 份 md 真实导入（结构/集数/URL 唯一/字段/幂等） |
| `04_测试与联调/tests/test_v20261104_episode_question_scope.py` | 逐集题目绑定、评分口径不落配置、Codex 输入含逐集口径、Codex 不可用降级、有 Codex 时语义归 Codex |
| `04_测试与联调/tests/test_v20261104_live_schedule_plan.py` | 课表 push/pull 往返、计划 sync/mark 往返、**身份自愈**、码错指引 |

### 2.3 逐集换题交付物

```
C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\output\续学MD重制_20261104_v2\
├── 发放说明_20261104.md                      ← 先看这份
├── 生成报告.json
├── 01_可发放续学MD\
│   ├── 26-GH-039_李雅锐_逐集个人作业_续学版.md   （28 集）
│   ├── 26-XH-023_郑思洁_逐集个人作业_续学版.md   （64 集）
│   └── 26-GH-030_林梓佳_逐集个人作业_续学版.md   （69 集）
└── 08_换课重建_1人\
    └── 26-FD-001_曾镜源_逐集个人作业_续学版.md   （142 集，换方向）
```

- 分发包：`output\续学MD重制_20261104_v2.zip`（180 KB）
- 生成脚本：`output\续学MD重制_20261104\generate_mds_v2.py`
- 专项校验：`output\续学MD重制_20261104\validate_v2.py`
- **旧版已挪走**：`output\续学MD重制_20261104\旧版_勿发放_与现役包不兼容\`（旧格式，勿发）
- 基底来源包：`input_bundle_20261104_后端进度版\StudyCheck_个人逐集续学_汇总大包_20261102\`（= 学生现役包）

---

## 3. 逐集换题版的关键口径

| 学生 | 基线（后端最新） | 起点 | 集数 | 位置 |
|---|---|---|---|---|
| 李雅锐 26-GH-039 | 26 集（汇报 25，后端多 1） | 铁头山羊 P27 | 28 | `01_` |
| 郑思洁 26-XH-023 | 9 集（叶江航前 5 + 铁头前 4） | 铁头 P5 + 叶江航 P6 | 64 | `01_` |
| 林梓佳 26-GH-030 | 22 集（非连续） | 明德扬/小梅哥 | 69 | `01_` |
| 曾镜源 26-FD-001 | 换方向（旧方向 8 集作废） | 翁恺 C 语言 P29 | 142 | `08_换课重建_1人/` |

- **视频行沿用包的裸 URL 格式**（旧客户端唯一认的形态）；结构（课程与原表要求表、课程入口与核对依据、Day 阶段、作业填写项 3 项、自查规则、续学版本说明）全部沿用现役 md。
- 每集加三件套：**题目**（743 条精校题库按 URL 精确匹配）、**作答区**、**隐藏评分块**（HTML 注释 + Base64URL(JSON)：参考要点 + 4/4/2 十分制）。
- 曾镜源新方向：翁恺 C 语言 P29–P97 → 叶江航 P1–P19 → 铁头山羊 P1–P54（PDF 指南确认：AI 主课=叶江航、基础课三选一=铁头山羊）。

---

## 4. 验证证据

| 验证 | 结果 |
|---|---|
| 隐藏评分块专项校验（`validate_v2.py`，8 项：结构/task_id 三处一致/可解码/评分合计=10/要点 2–4 条/题目与题库一致/可见正文无泄漏/`https://` 次数==集数/行格式） | **4 份全过** |
| **包自带导入校验脚本**（`06_脚本与测试/verify_all_continuation_import.py`，真实客户端解析器） | **IMPORT_ALL_PASS**：解析集数 == 映射剩余集数、作业填写项非空（28+3 / 64+3 / 69+3 / 142+3） |
| 客户端解析器命中逐集题目与评分块 | 69/28/64/142 **全部命中** |
| 课表 push/pull 往返 + 计划 sync/mark 往返（真 receiver 进程、临时库） | **通过** |
| 身份自愈：云端无档案 → 自动建档并换上新码；码错 → 指引找老师 | **通过** |
| 2026-11-04 早前全量回归（今天改动之前） | 946 passed / 7 failed（7 项均为本机未装 Codex CLI 的已知环境失败） |

**中断未完成的**（接手后请补）：
- 今天改动后的**全量回归**未跑完（被中断）；
- `test_v20261104_real_md_import.py` / `test_v20261104_episode_question_scope.py` 在「评分口径不落配置」改动后的**复验被中断**；
- **v0.9.17 未打包**。

---

## 5. 未完成与风险（接手必读）

1. **必须重跑全量回归**：`py -3.14 -m pytest . -q`（`04_测试与联调/tests`），确认今天改动零回归。
2. **必须重打包 v0.9.17**：`03_前端\build_installer.ps1`（脚本需 `-ExecutionPolicy Bypass`）。
   当前 `release安装包` 里的 v0.9.16 **不含今天任何修复**；学生要用上「逐集题目进软件表单 / 卡顿降级计时 / 身份自愈」必须先发新版。
3. **旧客户端看不到逐集题目**：现役客户端只认分集行，不会把 md 里的题目放进软件表单，
   学生只能按「作业填写项」3 项作答；升级后才是「一集一题」。
4. **隐藏块不是加密**：学生拿到 md 原文即可解出参考要点与评分标准（Base64URL，非加密）。需要严格保密请另约分发作答方式。
5. **恢复码统一问题仍在**：`02_后端/receiver/student_profile_store.py` 的 `_new_code()` 试运营期固定返回 `12345678`，
   意味着任何知道学校+姓名的人都能读写该生云端档案。**正式发布前必须改回每人独立随机码**。
6. **发放前重算基线**：老师若在这期间又更新了后端进度，起点要跟着重算（包里已有现成脚本可跑）。
7. **自愈重试已封顶**（今天补做）：`study_plan_service._post` / `schedule_service._post` /
   `resubmit_gate._request_cloud` 均加 `self_heal_attempted` 标志，自愈只做一次，
   云端若在「无码建档」时仍回同一错误码，不会无限递归。

---

## 6. 复现命令

```bash
# 逐集 md 重新生成 + 专项校验
cd "C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\output\续学MD重制_20261104"
py -3.14 generate_mds_v2.py
py -3.14 validate_v2.py

# 用包里自带的导入校验脚本验证（需先备好候选目录：manifest + 已核对候选MD）
cd "...\StudyCheck_个人逐集续学_汇总大包_20261102\06_脚本与测试"
CAND_DIR=<候选目录> py -3.14 verify_all_continuation_import.py     # 期望 IMPORT_ALL_PASS

# 前端全量回归 + 关键新测试
cd "...\v0714-independent-20261024\04_测试与联调\tests"
py -3.14 -m pytest . -q
py -3.14 -m pytest test_v20261104_real_md_import.py test_v20261104_episode_question_scope.py test_v20261104_live_schedule_plan.py -v

# 打包
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "...\03_前端\build_installer.ps1"
```
