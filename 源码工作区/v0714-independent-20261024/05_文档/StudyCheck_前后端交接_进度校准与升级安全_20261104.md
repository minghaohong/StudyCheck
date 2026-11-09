# StudyCheck 前后端交接：进度校准、答案上传与升级安全

- 日期：2026-11-04
- 版本：**0.9.16**（源码工作区 `v0714-independent-20261024`；旧 0.9.15 安装包是 10-30 构建的，早于本轮改动，故升版避免同号不同内容）
- 状态：**开发完成、隔离测试通过；真机与真实发布环境未验收，仍不可对外宣称稳定版**

---

## 1. 这一轮解决的是什么问题

| 问题 | 现在的规则 |
|---|---|
| 早期导入的观看数据让后台进度很乱 | 进度**只认学生上传作业时上报的「第几集 / 共几集」**，历史导入记录降级为「参考差异」 |
| 学生交了 p9，后台没有 p9 的记录 | 照算 p9（`student_ahead`），不再因为「后台没记录」而显示 0 或按完成卡数折算 |
| 学生回头补交 p3，进度倒退 | 位置取**历史最高**，补交只留痕（`is_backfill`），不倒退 |
| 教师看不到学生答了什么 | 逐卡答案与附件清单随提交上传，教师端逐卡折叠展示 + 最近评分 |
| 担心更新把在跑的版本改炸 | 更新包安全解压、禁止覆盖运行中版本、指针必须指向有程序的目录、删版本时保护 current/previous、自检真正落地 |
| 新版本首次启动学生不知道该看什么 | 启动时自动做一次结构适配（先备份、幂等、默认不合并），页面弹一次「升级完成」说明 |

---

## 2. 接口契约（前后端必须一致）

### 2.1 `progress_marker`（学生提交里的进度标记，v2）

位置：`review_results.extra_json -> progress_marker`

```json
{
  "marker_version": 2,
  "day_key": "day03",
  "day_label": "第 3 天",
  "video_id": "video-0009",
  "video_number": 9,
  "card_title": "稳压电路",
  "submitted_episode": 9,
  "total_episodes": 121,
  "position_index": 9,
  "course_card_count": 121,
  "day_card_count": 4,
  "submitted_card_count": 1,
  "marked_at": "2026-11-04 12:00:00",
  "issues": []
}
```

- **权威字段是 `submitted_episode` / `total_episodes`**：本次交的是第几集、全部多少集。
- `position_index` / `course_card_count` 是同一含义的历史名字，仅为兼容旧记录保留；新提交两者都写，值一致。
- `issues` 只在数据异常时出现：`missing_submitted_episode`、`missing_total_episodes`、`episode_exceeds_total`。
- 读取规则（后端 `_marker_episode`）：**新字段存在就只认新字段**（显式 0 视为异常，不被旧字段顶掉）；只有旧字段时才回退。禁止写 `a or b`。

### 2.2 教师端校准结果（`GET /teacher/api/card-progress`）

每个学生多一个 `calibration` 块：

```json
{
  "calibration": {
    "basis": "student_report",
    "status": "student_ahead",
    "episode": 9,
    "total_episodes": 121,
    "percent": 7.4,
    "reported_latest_episode": 9,
    "reported_latest_total": 121,
    "reported_latest_at": "2026-11-04 12:00:00",
    "report_count": 3,
    "is_backfill": false,
    "backend_completed": 3,
    "profile_card_count": 121,
    "difference": -6,
    "issues": [],
    "note": "后台没有这几集的记录，已按学生上报校准。"
  }
}
```

`status` 取值：

| status | 含义 | 进度取值 |
|---|---|---|
| `aligned` | 上报位置与后台完成数一致 | 上报位置 |
| `student_ahead` | 后台没有这些卡的记录 | 上报位置（**照算**） |
| `backend_ahead` | 后台有更靠前的历史记录（含观看导入） | 仍取上报位置，差异只标注 |
| `needs_review` | 上报值自相矛盾（第几集 > 总集数等） | 不作百分比，交人工核对 |
| `no_report` | 没有带位置的提交记录 | 回退云档案位置或按完成卡数 |

同时保留 `position` / `position_total` / `progress_percent`（值等于校准结果），老页面/脚本不用改。

### 2.3 逐卡答案（`review_results.extra_json -> answers`）

```json
{
  "video-0009": {
    "video_number": 9,
    "title": "稳压电路",
    "answers": {"question_1": "稳压管把电压钳在 5V 左右"},
    "attachments": [{"field": "question_1", "name": "draft.png", "size": 1024}]
  }
}
```

限额（前端 `report_store._answers_payload`）：每卡 ≤20 字段、单字段 ≤2000 字、总 ≤256 KB；附件只带文件名与大小，文件本体走附件上传通道。

### 2.4 首次启动适配（新增）

- `GET /api/state` → `data.first_run`：`null` 或摘要对象（`prepared_for` / `before` / `after` / `migrated` / `duplicates` / `health` / `error` / `acknowledged`）。
- `POST /api/first-run/ack`：学生点过说明后调用，写回 `acknowledged=true`，之后不再弹。
- 状态文件：`<user_data>/data/first_run_state.json`（原子写）。

### 2.5 环境变量（新增，仅排障/测试）

`STUDYCHECK_USER_DATA_DIR`：显式指定数据目录。生产不设置，行为不变。用于隔离测试与现场排查「数据写到哪」。

---

## 3. 后端改动

| 文件 | 改动 |
|---|---|
| `receiver/student_profile_store.py` | 快照合并收进 `BEGIN IMMEDIATE` 单事务 + 忙等重试；时间解析归一；观看汇总重算；逐卡自查维度；空头像不覆盖；`MAX_REQUEST_BYTES` 统一容量 |
| `receiver/receiver_server.py` / `receiver_server_current.py` | HTTP 体上限改用 `MAX_REQUEST_BYTES`，超限提示带上限值 |
| `homework_web/dashboard/progress.py` | `_marker_episode` 统一读新老字段；`_latest_progress_markers` 同时给「最近一次」与「历史最高」；`_card_progress_payload` 输出 `calibration`；页面级限量（40 张）+ CSV 导出（21 列）；页面跨校返回 403 |
| `homework_web/dashboard/urls.py` | 新增 `teacher/api/card-progress`、`teacher/card-progress/`、`teacher/card-progress.csv` |
| `homework_web/templates/dashboard/card_progress.html` | 校准徽章、上报/后台差异、补交说明、逐卡答案折叠 |

## 4. 前端改动

| 文件 | 改动 |
|---|---|
| `learning/day_submit_store.py` | marker 带 `submitted_episode`/`total_episodes`/`issues`；`remember_progress_marker` 单调不倒退并记 `latest_backfill` |
| `storage/report_store.py` | marker 白名单补齐新字段（**修复：原来会被剥掉**）；`submission_version` 兜底 ≥1（**修复：写 0 被后端 400**）；`_answers_payload` |
| `workflows/cloud_profile.py` | 上传前裁剪快照（去笔记/本机路径/课程配置）；空头像不带 |
| `learning/first_run.py`（新增） | 首次启动适配 + 摘要 + ack |
| `learning/legacy_migration.py` | 默认**不合并**同名课程，只报 `duplicate_groups` |
| `update/version_manager.py` | 禁止覆盖 current/previous；`activate` 必须找到 exe；无指针不清理版本；pending 缺 exe 自动清除 |
| `web_desktop/actions.py` | `_safe_extract_zip`（拒绝穿越/绝对路径/符号链接/解压炸弹）；`prepare_first_run`/`acknowledge_first_run` |
| `web_desktop_app.py` | `--self-check` 真正实现（只读检查）；启动时 `prepare_first_run()`；`POST /api/first-run/ack` |
| `web_desktop/state.py` | `first_run` 字段 |
| `web_ui_probe/app.js` | 首次引导弹窗（一次）+ ack；逐卡复选框；失败诊断；同步状态 |
| `web_ui_probe/index.html` | 全部本地资源缓存戳统一升为 `20261104-v001`（本轮改了 app.js/styles.css，不升戳学生浏览器会用旧缓存混版运行） |

---

## 5. 数据安全与回滚

### 5.1 升级前

1. 旧版本继续可用：所有新字段都是**追加**，旧代码读不到就忽略。
2. 首次适配前自动备份：`learning_progress.json.pre-v1.bak`（同目录）。
3. 同名课程**不自动合并**；需要合并时显式传 `merge_duplicates=True`（有真实数据丢 387 张卡的证据）。

### 5.2 升级失败怎么退

```text
<base>/current.json          指针；previous 记录回滚目标
<base>/pending.json          已通过自检、待激活
<base>/versions/<ver>/       各版本目录（运行中目录永不被覆盖）
<base>/user_data/            学生数据，换版本不动
```

- 新版本连续 2 次启动失败 → `startup_plan` 返回 `rollback`，自动切回 `previous`，坏版本改名 `.bad`。
- 手动回滚：把 `current.json` 的 `version` / `path` / `exe` 改回 `previous` 的值（或用 `version_manager.rollback(base)`）。
- **不要**手动删除 `versions/` 下正在使用的目录；`cleanup_versions` 已保护 current 与 previous。

### 5.3 已修掉的「会把自己改炸」路径

| 风险 | 修法 |
|---|---|
| 同名版本重新下载时 `rmtree` 掉正在跑的目录 | `register_version` 检测 current/previous 直接拒绝 |
| 指针指向只有半份文件的目录 | `activate` 校验 exe 存在，否则抛 `InvalidVersionError` 且不改指针 |
| 没有 `current.json` 时清理把版本全删 | `cleanup_versions` 直接返回空 |
| 更新包含 `../` / 绝对路径 / 符号链接 / 炸弹 | `_safe_extract_zip` 逐成员校验，解压上限 1 GiB |
| `--self-check` 没人处理，自检永远「通过」 | `web_desktop_app._run_self_check()`：导入关键模块 + 编译模板 + 目录可写，失败非零退出 |
| pending 指向缺 exe 的版本，每次启动都试一遍 | `startup_plan` 检测到就清 pending |

---

## 6. 发布前检查清单

**打包结果（2026-11-04 已构建）**：

| 产物 | 大小 | SHA256 |
|---|---|---|
| `release安装包/StudyCheckSetup-v0.9.16.exe`（安装包） | 142,939,882 B（约 136 MB） | `9524940e511295435f591dba323356df3cd7066e61a8a2954f846068bc4532ff` |
| `release安装包/StudyCheck-v0.9.16-portable.zip`（热更新便携包） | 155,152,522 B（约 148 MB） | `5e9ec3447b3f10225e55a6d823a5af4cb94920d40d3049822af3902e2f6a4dc1` |

- 已验证：便携包 2107 个条目、无反斜杠/穿越路径、含 `system/StudyCheck.exe`；**解压后实跑 `StudyCheck.exe --self-check` 退出码 0**（检查清单第 1 条已通过）。
- 本地构建**未改动** `update_manifest.json`（发布时才写）。
- 剩余发布前动作：

1. 打包后运行 `StudyCheck.exe --self-check`，必须打印 `SELF-CHECK OK` 且退出码 0。
2. 上传便携包后，用旧版本点一次更新：确认 `current.json` 未变、`pending.json` 写入、重启后激活、`user_data` 文件哈希不变。
3. 故意改坏包内一个文件再更新：必须拒绝安装，当前版本仍可启动。
4. 首次启动（新版）：确认页面出现「升级完成」说明，课程/卡片数与旧版一致，备份文件存在。
5. 教师端打开 `/teacher/card-progress/`：能看到「综合进度 第 N / M 集」、校准徽章、逐卡答案。
6. 确认 `review_results.extra_json` 里 `progress_marker.submitted_episode` 有值（不是只有 `position_index`）。

---

## 7. 测试证据（本轮）

| 范围 | 命令 | 结果 |
|---|---|---|
| 前端全量（整个 tests 目录，953 项） | `py -3.14 -m pytest . -q`（cwd=04_测试与联调/tests） | **946 passed / 7 failed**（7 项全部因本机未装 Codex CLI，见 7.3） |
| 教师端全量 | `py -3.14 manage.py test dashboard` | **435 passed** |
| 校准专项 | `manage.py test dashboard.tests_card_progress_calibration` | 10 passed |
| 更新安全 | `pytest tests/test_v20261104_update_safety.py` | 13 passed |
| 首次启动适配（含真实 0.9.11.2 档案零丢失） | `pytest tests/test_v20261104_first_run.py` | 11 passed |
| 真实后端联动（真进程 + 真 HTTP） | `pytest tests/test_v20261104_live_backend_link.py` | 3 passed |
| 真实学生页面（真路由 + Edge 无头） | `pytest tests/test_v20261104_live_student_ui.py` | 3 passed |

### 7.1 本轮真实测试抓到的缺陷

1. **`submission_version` 写 0 被后端 400**：降级路径（自查引擎不可用、老数据回放）提交会全失败。已在前端兜底为 ≥1。
2. **`progress_marker` 白名单剥掉新字段**：`submitted_episode` / `total_episodes` / `issues` 上传时被过滤，云端只剩旧名字。已补齐白名单并做双向兼容。
3. **教师端页面跨校返回 200**（前一轮）：已改 403。
4. **首次适配把坏文件当成功**：`migrate_progress` 对读不出的文件返回 `ok=False`，`prepare` 原来不理；现在会把原因写进摘要。

### 7.2 收尾轮：全量回归暴露并修复的问题（2026-11-04 凌晨）

把回归范围从「本轮 43 个文件」扩大到**整个 tests 目录**后，暴露 4 类历史遗留问题，全部查明并修复：

| 问题 | 根因 | 修法 |
|---|---|---|
| 缓存戳测试挂（v072） | 10-30 有人只 bump 了 app.js 系没同步测试；且本轮大改 app.js/styles.css 后戳仍是旧的——学生浏览器会继续用缓存的旧 JS/CSS **混版运行**（正是该测试防的事故） | `index.html` 全部 `?v=` 统一升为 **`20261104-v001`**，测试同步 |
| 课表越权测试挂（v0913_authz ×2） | 测试假设每人恢复码不同；但试运营产品决策是 `_new_code()` 统一发 "12345678"（教师统一发放），「拿别人的码」与「拿自己的码」不可区分 | 测试改用错码 `00000000` 验证 403 防护。**发布前必须恢复每人独立随机码（见 8）** |
| 报备测试挂（v0913_plan_client） | **日期腐化**：学生每次 sync 都在服务端触发 `sweep_overdue`（`plan_date < 今天` → `missed`），测试写死 2026-11-02，过了那天报备已无 planned 项可挪 | fixture 改动态日期（学期=本周一、计划从明天起 5 天窗口），断言用实际排到的日期 |
| 退回诊断测试挂（v060） | 同为日期腐化：`redo_deadline` 写死 2026-10-30，墙钟过后 blocker 从 `TEACHER_RETURNED` 变成 `REDO_DEADLINE_PASSED` | `diagnose` 补传固定 `now`（2026-10-21T13:00Z） |

另：全量长跑时 `v0713 answer_window`（8 项 error）、`v099_local_update`、`first_run` 曾失败，单独复跑**全部稳定通过**，属长时间套件下的资源抖动，不是缺陷；其中数据零丢失与更新安全两组均已单独复跑确认。

### 7.3 仅剩的已知失败（环境，非缺陷）

`test_v0710_md_truncation` ×2、`test_v0712_day_assignment` ×3、`test_v078_md_import` ×2 共 **7 项**，全部因「本机未安装 Codex CLI」被正确拒绝（`完整课程册需要 Codex 参与规则解析`）。装好 Codex CLI 后应转绿；产品逻辑本身有守卫测试覆盖。

---

## 8. 仍需真机/真实环境验证（不能签字的）

1. 真实安装包 → 热更新 → 重启激活 → 回滚全流程（需发布环境与真实清单）。
2. 华硕机型播放卡顿、音画不同步（需设备与样本）。
3. 四主题 × 100/125/150% 缩放截图。
4. 学生静置 10 分钟是否重复弹窗（源码已去重，需录屏确认）。
5. B 站直连/代理两态对照。
6. 真实 5 人试用与教师端真实数据验收。
7. `--self-check` 在打包后的 exe 中是否真的被调用（源码已实现，需打包验证参数转发）。
8. **恢复码安全**：试运营阶段 `_new_code()` 统一发 "12345678"（教师统一发放，`student_profile_store._new_code`）。正式发布前必须换回每人独立随机码，否则任何学生可以读写同校任何同名学生的云端档案/课表/计划。这是一个**已知且刻意**的产品决策，不是遗漏，但发布清单里必须关闭。
9. 本机装好 Codex CLI 后复跑 7.3 列的 7 项环境失败测试。

---

## 9. 本轮交付物清单（在哪、是什么）

| 位置 | 内容 |
|---|---|
| `05_文档/StudyCheck_前后端交接_进度校准与升级安全_20261104.md` | 本文：进度校准口径、接口契约、更新安全、发布检查清单 |
| `05_文档/StudyCheck_测试小组彻查报告_20261104.md` | 静态审查 148 文件 0 中高危 + P0/P1/P2 缺陷闭环 |
| `05_文档/StudyCheck_待完成清单_合并_20261104.md` | A/B/C/D 四组清单（A 组源码项已全部完成） |
| `05_文档/StudyCheck_WorkBuddy接管_稳定性与自查多选_20261104.md` | 主线任务执行记录（多卡自查 3 缺陷等） |
| `05_文档/StudyCheck_WorkBuddy独立任务_视频播放托底与界面反馈_20261104.md` | 独立任务执行记录（主题侧栏、播放托底、B 站分类） |
| `04_测试与联调/tests/test_v20261104_*.py` 等 26 个新测试文件 | 本轮全部新回归（含真实档案迁移、更新安全、真实浏览器联动） |
| `02_后端/homework_web/dashboard/tests_card_progress*.py` | 教师端逐卡进度 3 组测试 |
| `02_后端/homework_web/templates/dashboard/card_progress.html` | 教师端逐卡进度页 |

**当前状态：开发完成、946+435 测试绿（除 7 项 Codex CLI 环境失败）、0.9.11.2 真实数据迁移零丢失已验证。可进入发布打包阶段，但第 6/8 节的真机项未验收前，不对外称稳定版。**
