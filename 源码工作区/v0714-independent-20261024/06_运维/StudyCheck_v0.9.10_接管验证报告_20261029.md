# StudyCheck v0.9.10 接管验证报告

**时间**：2026-10-29 09:20 ~ 10:05
**接管人**：WorkBuddy 会话（接手 `StudyCheck_v0.9.10_测试接管与问题对照_20261029.md`）
**结论先行**：产物真实、包体干净、三条红线完好；但**12 项汇总里的两个数字需要更正**，
**三个新功能当时零测试覆盖（已补 9 项全过）**，**发现并修掉一处真实密钥泄漏**，
**断网恢复链路（content_sha256）已对真实线上端到端验证 6/6 通过**。
**仍不建议切公网更新清单**——真实 UI 验收（含 Codex 通道）还没做。

---

## 一、产物与包体验证 ✅

| 项 | 结果 |
|---|---|
| `StudyCheckSetup-v0.9.10.exe`（137,223,907 字节） | 存在，SHA256 `afe041c2…f663a` **与清单一致** |
| `StudyCheck-v0.9.10-portable.zip`（149,459,592 字节） | 存在，SHA256 `3856a1a3…92d21ef4` **与清单一致** |
| 源码 `03_前端/VERSION` | `0.9.10` ✓ |
| ZIP 条目数 | **2107**（与声明一致） |
| `__pycache__` / `.pyc` | **0 / 0** ✓ |
| `user_data`（非空用户数据） | **无** ✓ |
| 自检 `StudyCheck.exe --self-check` | **`self-check ok`，退出码 0** ✓ |

**「Cookie、令牌和密钥文件：0」声明核实**：敏感模式扫出 16 个文件，逐个核对全部是
误报——npm 库文件（`npm-token.md`、`cookies/*.js` 等）和抖音下载器的**源码模块**
（`cookie_manager.py` 等），**没有任何真实凭证**。声明成立。

---

## 二、三条红线未被 0.9.10 破坏 ✅（重点核查项）

| 红线 | 核查结果 |
|---|---|
| 不自动发作答时间 | `playback_service.py:163/273` **`"reopenable": False`** 保持恒定 ✓ |
| 回执只认 `strict` | `submission_bus.py:133` `if lookup.get("strict") is not True: return None` 保持 ✓ |
| 20 分钟窗口 | `LEARNING_SESSION_SECONDS = 20 * 60` 未动 ✓ |
| 上传协议 | `schema_version = "1.0"` 仍在 `report_store`/`codex_result_parser` ✓ |

---

## 三、对原接管文档的两处**数字更正**

### 更正 1：客户端基线不是「485 通过 / 7 项旧断言冲突」

实跑（全量 `04_测试与联调/tests`，排除 `test_v052_high_risk_ui`）：

```
484 passed / 8 failed  （13 分 34 秒）
```

8 个失败**全部是同一个环境原因**：Codex 代理 502
（`Proxy connection failed: HTTP CONNECT failed with status 502, url: wss://chatgpt.com/backend-api/codex/responses`），
涉及 `test_v0710_md_truncation`×2、`test_v0712_day_assignment`×3、`test_v0718_md_import`×2、`test_v085_real_course_one_day`×1。
**不是「旧断言冲突」**——断言冲突只有历史遗留的 `test_v0713_cloud_sync_button_e2e::test_c1` 一条，
它在本轮**通过了**（未出现在失败列表）。原文档把环境失败说成断言冲突，会误导接管人去改断言。

### 更正 2：「单视频自查及兼容测试 81 项」无法按原口径复现

实跑相邻版本兼容子集（v097 课程认领 + v098 回执/窗口 + v099 身份/评分/升级）：

```
60 passed in 28.99s
```

加上本轮补写的 9 项（见下）为 69。**81 这个数没有对应的可复现口径**，建议文档改用上面的实际数字。

其余声明复核：前端 JS **89 pass** ✓；便携包 2107 条目 ✓。

---

## 四、补齐测试覆盖（原 0.9.10 改动**零新增测试**）

与 0.9.9 源码包逐文件 diff 确认：0.9.10 只改了 12 个文件，**没有新增任何测试**
（v099 系列全是 0.9.9 旧用例；旧测试里附件用绝对路径，全部落在
`outside-homework-dir` 分支，**新的 SHA256 分支从未被执行过**）。

已补 `04_测试与联调/tests/test_v0910_single_video_self_check.py`，**9 项全过**：

| 覆盖 | 用例 |
|---|---|
| 附件指纹 = 真实 SHA256 | 同名同大小换内容必须重查（反馈正主）；同内容挪目录指纹不变（路径不入指纹）；附件被删不得沿用通过状态；附件越界不得沿用通过状态 |
| 单视频自查 | `regenerate_day_submission(video_id=…)` 只装所选视频；不存在的 video_id 给可操作提示 |
| 断网重试 | `unchanged_only` 时重试云端而不是报错；重试再失败返回结构化结果不打爆 UI；无历史提交号维持原提示 |

顺带修了一个测试基建问题：`test_v052_answer_gate_and_timer.py` 顶层硬 `import django`，
让没有 Django 的机器**收集阶段就崩**、整个套件跑不起来。已改为 `pytest.importorskip`，
并在本机装上与服务端同版本的 `django==5.2.17`（该用例现已真实运行并通过）。

---

## 五、发现并修复：**真实服务端密钥泄漏在客户端源码树里** 🚨

`03_前端/user_data/config/settings.json` 里存的是**服务器的 `RECEIVER_API_TOKEN`**
（与 `staging.env` 中的值一致），另外两份交接文档也写了完整令牌。

- **已发出去的 0.9.10 包是干净的**：构建脚本强制把种子令牌替换成公开的
  `studycheck-public-v086`，实测便携包 `system/config/settings.json` 里就是公开令牌 ✓。
- 但**真实密钥躺在源码树里**。以前就有「打包源码做交接」的先例（0.9.9 源码包），
  再来一次就会把服务器密钥带出去。这属于问题台账 N6（安全）的实际落点之一。

**已修复**（本地 3 处 → 0 处，复查确认）：
1. `03_前端/user_data/config/settings.json` → 换成公开令牌 `studycheck-public-v086`
   （已实测所有学生端接口都接受它，不影响本地联调）；
2. `00_全量同步交接_20261023.md` → 完整令牌替换为截断引用 + 指明唯一存放位置；
3. `00_全任务接管开发_START_HERE_20261024.md` → 原文已是截断写法，无需改动。

**遗留建议（需要你拍板，未动）**：在服务器上轮换 `RECEIVER_API_TOKEN`。
本地副本已清，但该密钥曾以明文形式存在过，轮换是唯一能彻底作废旧值的办法。
轮换会同时影响用旧密钥的教师端工具，需要一起改，所以没敢单方面做。

---

## 六、断网恢复链路（content_sha256）真实线上验证 ✅ 6/6

0.9.10 的 `_confirm_landed()` 新增要求：反查回执时必须 `match.content_sha256 == "exact"`。
这依赖服务端（1）把 `extra.content_sha256` 落库、（2）回显、（3）本地重算哈希与线上一致。
线上是 051，**已确认支持**（`list_submission_receipts` 带 `content_sha256` 参数）。

新增 `06_运维/verify_content_hash_recovery_0910.py`，对真实线上执行：

| # | 步骤 | 结果 |
|---|---|---|
| 1 | 带内容哈希 `POST /api/review-results` | **PASS** HTTP 200，落库成功 |
| 2 | 拿到真实提交号 | **PASS** `E2E-HSH-051-sub-1` |
| 3 | 反查（提交号+正确哈希） | **PASS** `strict=True`，`match.content_sha256="exact"`，库内哈希与本地一致 |
| 4 | 反查（提交号+错误哈希） | **PASS** 客户端确认条件不成立（`found=False`）——宽查询洗白不了 |
| 5 | 反查（仅提交号，0.9.9 旧口径） | **PASS** `strict=True`，向后兼容不破坏 |
| 6 | 数据库 `content_sha256` 与本地一致 | **PASS** `5ce39d58…` 两端相同 |

测试数据已精确清理：`submissions 1 → 0`，`review_results 残留 0`。
第二轮运行返回 `duplicate_count=1`（第一轮失败保留的行），**内容级去重再次被证实生效**。

**实现说明（记入运维注意）**：服务端把哈希放进 `WHERE` 过滤，哈希不符时**整行不返回**
（`found=false`），而不是返回 `match=mismatch`。对客户端同样安全，但运维排查时
这种响应区分不出「提交号不存在」和「同号不同内容」。若要在教师端/运维侧区分这两种情况，
需要后端把哈希校验从 WHERE 移到行内标记——属于可选改进，不阻塞上线。

---

## 七、12 项汇总的逐条复核结论

| # | 原声明 | 复核 |
|---|---|---|
| 1 | 自查改单条视频模式 | ✅ 属实（`day_submit_store.regenerate_day_submission(video_id=…)` + UI 强制选择） |
| 2 | 学习日下可选具体视频 | ✅ 属实（`selfCheckVideoSelect` + `/api/self-check` 透传 `video_id`） |
| 3 | 附件指纹改真实 SHA256 | ✅ 属实（`attachment_fingerprint` 逐 MB 读文件算哈希） |
| 4 | 文字对图片错仍可能满分——部分修复 | ✅ 如实。指纹只保证「图片变了会重查」，语义判断仍等 Codex 通道 |
| 5 | 上传失败可复用自查结果 | ✅ 属实（`unchanged_only` → `submission_bus.retry`，本次已补 3 项测试） |
| 6 | 提交成功但后台没记录——已修需断网实测 | ✅ **本轮已做**：线上 6/6（见 §六） |
| 7 | 评分消失/旧覆盖新 | ✅ 代码属实（`submission_store` 保护 + `mergeResults` 只认提交号）；教师端真实评分回传仍待验 |
| 8 | 跨校同名串号 | ✅ 属实（051 身份归一 + `AMBIGUOUS_IDENTITY`） |
| 9 | UI 记忆 | ⚠️ 学习日/视频选择记忆在（`renderSelfCheckVideos` 保留 previous）；**重启实测仍需人工** |
| 10 | 移动硬盘/虚拟机 | ❌ 未验证（如实）；指纹路径无关性已由测试锁定，实机仍待做 |
| 11 | 弹窗提醒闭环 | ❌ 未实现（如实） |
| 12 | 服务端 AI 分析 | ❌ 未实现（如实，P2） |

---

## 八、当前状态与放行条件

| 项 | 状态 |
|---|---|
| 本地正式构建 | ✅ 完成，哈希复核一致 |
| 自动化回归 | ✅ 客户端 484+9、JS 89、兼容子集 60 全过（8 个 Codex 环境失败除外） |
| 服务端联动 | ✅ content_sha256 链路线上 6/6 |
| **上传 GitHub / 腾讯云** | ⏸ 未做（按计划等人工验收） |
| **切换公网更新清单** | ⏸ **未做，仍 0.8.7** |

**放行前仍欠的人工项**（与原接管文档一致，本轮无法替代）：
1. 真实安装 + 覆盖升级后**重启**看 UI 记忆（第 9 条）；
2. 真实双视频流程：先通过 → 改第二个 → 确认第一个不被翻出来（Codex 通道恢复后）；
3. 真实图片附件送审（第 4 条的语义判断）；
4. 教师端真实评分回传（第 7 条）；
5. 移动硬盘/虚拟机实机（第 10 条）。

---

## 附：本轮改动的文件清单

| 文件 | 改动 |
|---|---|
| `04_测试与联调/tests/test_v0910_single_video_self_check.py` | **新增**，9 项，覆盖 0.9.10 三个新功能 |
| `04_测试与联调/tests/test_v052_answer_gate_and_timer.py` | Django 缺失时优雅跳过（不再炸收集阶段） |
| `03_前端/user_data/config/settings.json` | 真实令牌 → 公开令牌（防泄漏） |
| `00_全量同步交接_20261023.md` | 完整令牌 → 截断引用 |
| `06_运维/verify_content_hash_recovery_0910.py` | **新增**，线上端到端验证脚本（6/6） |

未改动任何业务代码——0.9.10 的实现本身经复核是干净的。

---

# 第二轮：真实前后端全功能联调 + 数据完整迁移（10:05 ~ 10:35）

按「真实连通性、兼容 0.9.0、本地数据完整迁移」三项要求补做的实测。

## R1. 真机 0.9.10 ↔ 真实线上 ✅

- 隔离目录解压 0.9.10 便携包，预置 **0.9.0 时代数据**（`v090_homework.db` + 旧课程进度 + 旧配置），真实启动。
- 进程存活，`startup_state.app_version = 0.9.10`，storage check 通过。
- **线上握手：服务端日志出现 `GET /api/health 200`**（10:10:05）。
- 本地 API：`/api/health 200`；业务端点要求 `X-StudyCheck-Session` 会话令牌（401 拒绝未授权调用——**这是安全设计，非故障**；已授权路径由 484 项 pytest 覆盖同一代码）。
- 迁移机制确认：`main()` 里 `submission_store.init_db()` 会在接收自检任务前**升级保留的旧库**（"keeps existing homework and submissions while adding newly required tables"）。

## R2. 数据迁移完整性（0.9.0 → 0.9.10）✅

| 检查 | 结果 |
|---|---|
| 0.9.0 夹具库被 0.9.10 真实接管 | `submissions` **22 列不变**，三张表齐全，`integrity ok` |
| `learning_progress.json` 旧课程键 | **原样保留** |
| `client_settings.json` 自定义键 | **原样保留** |
| 真实安装器覆盖升级 0.9.0→0.9.10 | exit 0；进度/库 **SHA 逐字节不变**；exe 哈希 == 便携包内 exe；self-check ok |
| **带数据行**的库经 0.9.10 启动迁移 | **插入的行原样保留**，22 列不变，integrity ok（迁移只加表/列，不重写数据） |

## R3. 🚨 发现并修复：E2E 清理从不清 `review_uploads` 表

**现象**：复跑 0.9.0 旧版写入回归时 4 步全 FAIL——POST 返回 `duplicate_count=1`
但 `submissions` 里没有行。

**根因**：接收端去重依据是 `review_uploads` 表，而历次 E2E 清理只删
`submissions` + `review_results`，**这张表从来没清过**（175 行里 9 行 E2E 残留，
包括今天凌晨联动测试 supposed 已清理的 2 行和早上兼容回归的 2 行）。
重复 `upload_id` → 判重复 → 不落库 → 后续步骤全部查空。

**修复**：
1. 两份验证脚本（`verify_legacy_write_051.py`、`verify_content_hash_recovery_0910.py`）
   ① `upload_id` 改为每次运行唯一（带时间戳）；② 清理步骤补删 `review_uploads`；
2. 新增 `cleanup_e2e_uploads_20261029.py`，按模式清理今天全部 E2E 上传残留
   （175 → 169，只删带 E2E 标记的合成数据，**10-04/10-10/10-16 的历史联测行未动**）；
3. 复查：三张表 E2E 残留 **0**，`integrity ok`。

## R4. 修复后两条真实链路复跑 ✅

| 链路 | 结果 |
|---|---|
| **0.9.0 旧版写入回归**（schema 1.0、无 extra、`姓名@学校` 写法） | **5/5 PASS**，accepted=1，strict 反查命中，按身份 count=1，清理 1→0 |
| **0.9.10 内容哈希回归**（`extra.content_sha256` 落库→反查 exact→错误哈希拒认→旧口径兼容） | **6/6 PASS**，accepted=1，库内哈希与本地一致，清理 1→0 |

## R5. 第二轮改动的文件

| 文件 | 改动 |
|---|---|
| `06_运维/verify_legacy_write_051.py` | upload_id 唯一化 + 清理补 `review_uploads` |
| `06_运维/verify_content_hash_recovery_0910.py` | 同上 |
| `06_运维/cleanup_e2e_uploads_20261029.py` | **新增**，E2E 上传残留清理工具 |
| `06_运维/inspect_e2e_leftovers.py` | **新增**，残留定位工具 |

## R6. 当前可用性结论

**真实连通性已闭环**：0.9.0 老客户端、0.9.10 新客户端对同一线上 051 的写入/反查/身份补位全部实测通过；本地数据从 0.9.0 升到 0.9.10 走**真实安装器**不丢一字节。

**仍未做（不阻塞本地构建，阻塞公网发布）**：真实 UI 人工验收清单不变——覆盖升级后重启看 UI 记忆、真实双视频自查（Codex 通道）、真实图片送审、教师端真实评分回传、移动硬盘/虚拟机实机。

---

# 第三轮：全功能深度测试（R1–R3 已执行，10:30 ~ 11:30）

计划见《全功能深度测试计划_0.9.10_20261029.md》。R1/R2/R3 已完成，R4–R6 待续。

## R1 客户端本地全功能 API 联调 ✅ 16/16

**解锁手段**：隔离源码目录 + 已知会话令牌启动真实 0.9.10 服务（复刻 `main()` 的服务器启动段）。

- `/api/health` 200；无/错令牌 401（`compare_digest` 抗时序）✓
- `/api/state` 结构完整（app/profile/course/results/assignments/sync_queue/capabilities）
- **身份写入→读回一致，`recovery_code`（SC-923D-9CC1-1B81）真实生成** ✓
- 未导入课程时 readiness/self-check 全部给友好中文错误，不崩 ✓
- **`cloud/status` 真实回传 051 的 `identity_warning: NO_RECORD`**——NEW1 修复的端到端闭环
- **`update/check` 正确判定 remote 0.8.7 < local 0.9.10 → 不误装** ✓
- 全部操作后旧库 22 列 + integrity ok ✓

## R2 补时申请全链路 ✅（含一个必须上报的发现）

- 边界：<5 / >180 分钟被拒（`INVALID_WINDOW`）✓
- **真实业务规则被发现**：服务器要求「本视频已有原始作答窗口」才接受补时申请——正确逻辑，测试据此先造了真实过往窗口（playback_sessions.json，与真实结构一致）
- 申请 → 服务端落 `answer_window_requests` → 批准 → 客户端 grant 时长 1800s、起止差 ±0s、**`window_index=2` 真实递增**（服务器正确识别第二个窗口）✓
- pending 期间重复申请：因窗口已生效被正确拒绝 ✓

### 🚨 必须上报：线上补时自动批准开关处于开启状态

`STUDYCHECK_RESUBMIT_AUTO_APPROVE_UNTIL=2026-11-01T15:59:59Z`（staging.env 实测）——
**到 11 月 1 日 23:59（北京时间）前，所有补时申请自动批准、不经教师**（teacher_note=「本周申请自动通过」）。
这是显式配置的临时开关，过期后自动恢复人工审批。但在当前窗口内，
「补时由教师批准」这条红线实际处于暂停状态，且 0.9.3~0.9.6 期间未向用户明示。**需要产品确认是否有意保留到 11-01。**

## R3 断网 → 恢复 → 回执兜底 ✅（发现并修复 2 个真实客户端缺陷）

**真实链路结果（修复后，全部 PASS）**：
断网提交 → outbox 排队、服务器 0 条 → 网络恢复 → `retry()`（真实 UI 按钮）→ 服务器落库（按提交号精确 count=1）、回执 `SC-20261029-9BBEFF` → 本地回执落地 →
**模拟「响应丢失」→ `_confirm_landed` 用提交号+内容哈希反查恢复（`recovered_by_lookup=True`）** → 哈希不符拒绝恢复（防串号）✓

### 🚨 修复缺陷 1：retry 产生 outbox 影子行
`retry()` 从 submissions 表重建 submission 时**丢失 `learning_day_key`**（该表没有此列）→ `_enqueue` 幂等键改变 → 同一次提交出现两行：旧行永远滞留退避循环直至死信。
**修复**：`retry()` 把出队行携带的 `learning_day_key/content_sha256/assignment_key` 盖回重建对象。

### 🚨 修复缺陷 2：进程崩溃导致提交永久卡死
`claim()` 标 uploading 后若进程崩溃/被杀，该行无任何回收机制——自动补传静默失效。
**修复**：`claim()` 先回收 `uploading` 超过 **30 分钟**（`STALE_UPLOAD_SECONDS`）的行；服务端内容级去重保证重发不产生重复。

**回归**：新增 `test_v0910_outbox_shadow_and_stale.py` **3 项全过**（影子行/过期回收/新鲜 uploading 不被抢）；相邻回执/评分/单视频回归 **36 项全过**。

## 版本推进

因源码包含上述两个真实修复，按版本纪律 **0.9.10 存档不动，重建为 0.9.11**（构建结果见下轮追加）。0.9.10 已发布哈希继续有效，但其便携/安装包不含这两个修复。


---

# 0.9.11 构建结果（含 R3 两个修复）

| 产物 | 大小 | SHA256 |
|---|---|---|
| `StudyCheckSetup-v0.9.11.exe` | 136,194,094 | `b9073e004e4d588ab1a4031f56619d47e78877ed3cc58e9ad1c57472e93e3b09` |
| `StudyCheck-v0.9.11-portable.zip` | 148,434,268 | `d88cdf29497e21c7adff80802fd347975696ddd40cafcd4f683def6d0da95771` |

- 便携包：2107 条目、0 `__pycache__`、0 `.pyc`、0 user_data；`--self-check ok`
- `update_manifest.json` 已更新为 0.9.11（哈希与实物逐字一致；**仍未上传公网**）
- 源码包 `StudyCheck_源码_0.9.11_20261029.zip`（529 文件）已归档桌面 `02_完整交付包与源码包`
- 两产物已同步桌面 `01_安装包`；`release安装包/` 留有原件
- 桌面 `03_版本说明与测试文档` 建议补一份 0.9.11 RELEASE_NOTES（内容=0.9.10 全部 + outbox 两修复）

**构建注意**：`build_installer.ps1` 末尾退出码 1（脚本管道收尾怪癖，0.9.7 起已知），产物哈希与脚本打印一致，实物完整。

**遗留提醒**：`03_前端/user_data` 现有 194MB 运行时数据（含 V10 课程下载）。已无密钥（本轮清理），但仍是源码树打包交接时的体积隐患，建议择期迁出。
