# H1 · 独立冒烟见证（隔离 agent）

> **复核人**：隔离 agent（全新会话、只读、无任何开发上下文；未复用他人结论数字）
> **日期**：2026-12-01
> **分支/提交**：`release/0.13.0` @ `22a0191`（开工前后 `git status --short` 均为空）
> **工作目录**：`D:/Dev/StudyCheck`（Git Bash）
> **硬纪律执行声明**：未执行任何 git 写操作、未切分支、未改任何业务文件；只写 `docs/evidence/SC-WITNESS/` 下两个证据文件；未读取 `dashboard/selectors.py`、`dashboard/analytics.py`、`dashboard/reports.py`、`dashboard/on_time_readonly.py` 的实现源码；下文所有数字均来自本 agent 当场执行命令的原始输出。

---

## 0. 前置 P0：清单文件定位（红灯 1）

任务要求「按 `smoke_checklist.md` 独立执行 11 步」。隔离 agent 先定位清单本体——**它不在工作区，也不在任何提交历史里**。

**命令（P0）**
```bash
echo "docs/smoke_checklist.md exists=$(test -f docs/smoke_checklist.md && echo yes || echo no)"
echo "git_history_hits=$(git log --all --oneline -- docs/smoke_checklist.md 2>/dev/null | wc -l)"
```

**原始输出**
```text
docs/smoke_checklist.md exists=no
git_history_hits=0
```

**耗时**：388 ms

**结论**：清单原文（每步的「操作／期望现象／出错时看什么日志」）**无法取得**，无法按原文逐步执行。旁证显示它只以引用形式存在：`文件库/板块交付/20261130_汇总/_分人验收/03_冯思语.md:83` 记有 `smoke_checklist.md:13-25` 恰好 S01–S11 十一行、`:7` 日志位置约定，但文件本体属未提交文件，从未进真源（同文件 `:87` 自述「交付物在真源不存在，需先合入才有清单可执行」）。因此 11 步的**名称与顺序**改由任务书原文确定：`文件库/板块交付/20261125_任务书/03_冯思语_任务书_v2_20261125.md:50` —— 安装 → 首启引导 → 导入 MD → 在线播放 → 下载播放 → 作答 → 自查 → 提交 → 回执 → 检查更新 → 一键反馈。

---

## 1. 11 步执行记录

**执行口径**：本环境为只读 CLI 会话，无桌面客户端进程、无法安装/点击 GUI；清单原文又缺失。故每步执行的是「该步对应的仓库工件／能力探针」，并逐步记录**命令、未改写的原始输出、实测耗时**。按方案 B §一「截图、自述、『AI 说已完成』都不作为依据」，静态探针**不构成** GUI 冒烟，所以 11 步一律判 **BLOCKED**，没有一步冒充 PASS。

### S01 安装

- **清单期望**：不可得（清单缺失）；任务书动作 = 安装。
- **命令**
```bash
ls -l requirements-lock.txt scripts/bootstrap.ps1; echo "portable_zips=$(find 文件库/老版本备份 -iname '*portable.zip' 2>/dev/null | wc -l)"
```
- **原始输出**
```text
-rw-r--r-- 1 hong2 197609 3005 Dec  1 00:29 requirements-lock.txt
-rw-r--r-- 1 hong2 197609 6950 Dec  1 00:30 scripts/bootstrap.ps1
portable_zips=47
```
- **耗时**：1540 ms
- **结论**：BLOCKED。仅确认安装/引导工件存在（`requirements-lock.txt`、`scripts/bootstrap.ps1`、47 个历史 portable 包），未真正安装，无安装日志，无截图。

### S02 首启引导

- **清单期望**：不可得；任务书动作 = 首启引导。
- **命令**
```bash
grep -c "首启\|引导\|onboarding\|first_run" "源码工作区/v0714-independent-20261024/03_前端/web_ui_probe/app.js" docs/*.md 2>/dev/null || echo "0 命中"
```
- **原始输出**
```text
源码工作区/v0714-independent-20261024/03_前端/web_ui_probe/app.js:4
docs/cloud.md:0
docs/h2_repair_queue_contract.md:0
docs/交付包生成规范.md:0
```
- **耗时**：157 ms
- **结论**：BLOCKED。`app.js` 有 4 处文本命中，但无首启向导可执行、无清单原文可对照期望现象。

### S03 导入 MD

- **清单期望**：不可得；任务书动作 = 导入 MD。
- **命令**
```bash
f="docs/evidence/SC-42/generated_10ep/26-E2E-001_SC42正向样例_逐集个人作业.md"
echo "size_bytes=$(wc -c < "$f")"; echo "episode_lines=$(grep -c '^- P[0-9]' "$f")"; echo "eval_blocks=$(grep -c 'STUDYCHECK_EVAL_V1' "$f")"
```
- **原始输出**
```text
size_bytes=10311
episode_lines=10
eval_blocks=10
```
- **耗时**：317 ms
- **结论**：BLOCKED。样例逐集 MD 存在（10 集 / 10 个评分块），但未在客户端执行导入，无导入后界面或日志证据。

### S04 在线播放

- **清单期望**：不可得；任务书动作 = 在线播放。
- **命令**
```bash
grep -c "video\|play\|bilibili" "源码工作区/v0714-independent-20261024/03_前端/web_ui_probe/app.js" 2>/dev/null
echo "video_error_py=$(grep -rl 'video_error' --include='*.py' '源码工作区/v0714-independent-20261024/02_后端/homework_web' 2>/dev/null | head -3 | tr '\n' ' ')"
```
- **原始输出**
```text
72
video_error_py=源码工作区/v0714-independent-20261024/02_后端/homework_web/dashboard/repair_queue.py 源码工作区/v0714-independent-20261024/02_后端/homework_web/dashboard/tests_repair_queue.py 源码工作区/v0714-independent-20261024/02_后端/homework_web/telemetry/migrations/0001_initial.py
```
- **耗时**：458 ms
- **结论**：BLOCKED。存在播放相关代码与 video_error 聚合代码，但未启动播放器、未产生真实播放请求。

### S05 下载播放

- **清单期望**：不可得；任务书动作 = 下载播放。
- **命令**
```bash
grep -n "download" "源码工作区/v0714-independent-20261024/03_前端/web_ui_probe/app.js" 2>/dev/null | head -5
```
- **原始输出**
```text
25:let downloadRunning = false;
26:let downloadStartedAt = 0;
27:let downloadProgress = { done: 0, total: 0, currentMb: 0 };
39:    downloadProgress.done = Math.max(0, index - 1);
40:    if (total > 0) downloadProgress.total = total;
```
- **耗时**：240 ms
- **结论**：BLOCKED。只见下载进度状态变量，未触发下载、未播放本地文件。

### S06 作答

- **清单期望**：不可得；任务书动作 = 作答。
- **命令**
```bash
grep -n "submit\|answer\|作答" "源码工作区/v0714-independent-20261024/03_前端/web_ui_probe/app.js" 2>/dev/null | head -5
```
- **原始输出**
```text
81:  const answers = {};
82:  form.querySelectorAll('[data-homework-key]').forEach(field => { answers[field.dataset.homeworkKey] = field.value; });
83:  try { localStorage.setItem(homeworkDraftKey(form.dataset.itemId), JSON.stringify({answers, saved_at: new Date().toISOString()})); } catch { /* storage may be unavailable */ }
617:  if (!draft || !draft.answers || !Object.keys(draft.answers).length) return;
619:    if (draft.answers[field.dataset.homeworkKey] != null) field.value = draft.answers[field.dataset.homeworkKey];
```
- **耗时**：184 ms
- **结论**：BLOCKED。存在作答草稿逻辑，未产生真实作答数据。

### S07 自查

- **清单期望**：不可得；任务书动作 = 自查。
- **命令**
```bash
grep -c "STUDYCHECK_EVAL_V1" "docs/evidence/SC-42/generated_10ep/26-E2E-001_SC42正向样例_逐集个人作业.md"
grep -m1 '^- P[0-9]' "docs/evidence/SC-42/generated_10ep/26-E2E-001_SC42正向样例_逐集个人作业.md"
```
- **原始输出**
```text
10
- P001 Python 入门第 1 讲｜04:49｜https://www.bilibili.com/video/BV1tDsgzxECr/?p=1
```
- **耗时**：220 ms
- **结论**：BLOCKED。样例含 10 个 `STUDYCHECK_EVAL_V1` 评分块，分集行/评分块 URL 形态可见，但未在客户端执行自查评分。

### S08 提交

- **清单期望**：不可得；任务书动作 = 提交。
- **命令**
```bash
grep -n "submit\|提交\|upload" "源码工作区/v0714-independent-20261024/03_前端/web_ui_probe/app.js" 2>/dev/null | head -5
```
- **原始输出**
```text
528:  // select 仍是要提交的数据源（其它逻辑都读 selectedOptions），
641:/* 2) 提交前达标清单 + 作业截止时间 */
701:    `<li class="fail"><span class="readiness-mark">!</span><span>提交条件读取失败<small>${escapeHtml(readinessError)}</small></span></li>`;
712:    if (list) list.innerHTML = `<li class="fail"><span class="hr-mark">!</span><span>提交条件读取失败<small>${escapeHtml(readinessError.slice(0, 56))}</small></span></li>`;
738:    const payload = await api(`/api/submit-readiness?${query.toString()}`, {}, 90000);
```
- **耗时**：179 ms
- **结论**：BLOCKED。存在提交前达标检查与 `/api/submit-readiness`，未发生真实提交请求。

### S09 回执

- **清单期望**：不可得；任务书动作 = 回执。
- **命令**
```bash
echo "logs_dir_exists=$(test -d tmp/sc032_probe/app/user_data/logs && echo yes || echo no)"
echo "report_files=$(find tmp -path '*user_data/reports*' -type f 2>/dev/null | wc -l)"
```
- **原始输出**
```text
logs_dir_exists=yes
report_files=0
```
- **耗时**：2149 ms
- **结论**：BLOCKED。日志目录存在，但 `user_data/reports/` 下 0 个回执文件；无提交回执可查。

### S10 检查更新

- **清单期望**：不可得；任务书动作 = 检查更新。
- **命令**
```bash
head -12 "源码工作区/v0714-independent-20261024/03_前端/update_manifest.json"
```
- **原始输出**
```text
{
  "version": "0.12.1",
  "download_url": "https://github.com/minghaohong/StudyCheck/releases/download/v0.12.1/StudyCheckSetup-v0.12.1.exe",
  "fallback_url": "https://xn--0trse316ksta.top/updates/StudyCheckSetup-v0.12.1.exe",
  "file_name": "StudyCheckSetup-v0.12.1.exe",
  "sha256": "6d0ca0aca51a593fde9ff928bddafc3f7f87c84395c8762e49ac0e0352a5c006",
  "file_size_bytes": 166387523,
  "changelog": "v0.12.1：①修复手动与自动更新同时下载抢文件；②学习计时改走 5 秒心跳、门槛对齐 85%；③自查索引上限提到 2 万字、超限会被守卫拦下；④失效直链自动重解析、卡住自动重试；⑤片长回填与体检防清零、一键修复一次清完；⑥同步失败给对症提示；⑦自查守卫补数评分块与 T 编号；⑧yt-dlp 依赖补齐。",
  "force_update": false,
  "updated_at": "2026-11-21 18:18:26+08:00",
  "portable_url": "https://xn--0trse316ksta.top/updates/StudyCheck-v0.12.1-portable.zip",
  "portable_fallback_url": "https://github.com/minghaohong/StudyCheck/releases/download/v0.12.1/StudyCheck-v0.12.1-portable.zip",
```
- **耗时**：162 ms
- **结论**：BLOCKED。未执行在线更新检查。观察项（非本见证判定）：该 manifest 仍为 `0.12.1`，与当前分支 `0.13.0` 不一致，与方案 B §5.3 F02 所述「update_manifest.json 为无人维护的陈旧副本」口径一致，此处仅如实记录，不改文件。

### S11 一键反馈

- **清单期望**：不可得；任务书动作 = 一键反馈。
- **命令**
```bash
echo "feedback_hits_appjs=$(grep -c 'feedback' '源码工作区/v0714-independent-20261024/03_前端/web_ui_probe/app.js' 2>/dev/null)"
echo "feedback_submit_js=$(find . -path '*web_ui_probe*' -name 'feedback_submit.js' 2>/dev/null | head -3 | tr '\n' ' ')"
```
- **原始输出**
```text
feedback_hits_appjs=31
feedback_submit_js=
```
- **耗时**：12313 ms
- **结论**：BLOCKED。`app.js` 有 31 处 feedback 文本命中，但仓库内未找到 `feedback_submit.js`（R3 T-D2D3 正在新建），未点击反馈按钮、无反馈工单回执。

---

## 2. 汇总与红灯

| 项 | 结果 |
|---|---|
| 11 步是否齐全 | **齐全**：S01–S11 逐步均有命令 + 未改写原始输出 + 实测耗时 |
| 逐步结论 | 11/11 **BLOCKED**，0 个 PASS（静态探针不冒充 GUI 冒烟） |
| 11 步命令累计实测耗时 | 17919 ms ≈ 17.9 s；含前置 P0 共 18307 ms ≈ 18.3 s |
| 是否 ≤ 15 分钟 | 探针耗时远小于 15 分钟，但**这不是冒烟实测耗时**，不能据此判 SC-21#3 PASS |
| 卡住时问了谁 | **无人**。隔离 agent 全程不提问（方案 B 手段 1 要求「全程不提问」）；卡点已定位为下列红灯 |

**红灯原因**

1. **红灯 1（阻断级）**：`docs/smoke_checklist.md` 在工作区与 `git log --all` 历史中均 0 命中。11 步的原文「操作／期望现象／出错时看什么日志」不可得，无法按清单独立执行——这本身就是方案 B 所说「卡住就是文档没写清」的实证。
2. **红灯 2（环境级）**：隔离会话只有只读 CLI，无桌面客户端进程、无 GUI 交互能力，无法完成安装、首启、导入、播放、作答、提交、回执、更新、反馈任一真实动作；无法产出方案 B §四要求的截图/录屏/真实 HTTP 响应。
3. **红灯 3（数据级）**：S09 `user_data/reports/` 下 0 个回执文件；S11 无 `feedback_submit.js`。与 `03_冯思语.md:84` 所述「签字栏三行全待填、独立冒烟从未发生」一致。

**复核人**：隔离 agent
**日期**：2026-12-01
