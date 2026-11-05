# StudyCheck 测试小组彻查报告

日期：2026-11-04 02:00–03:00。方式：按测试小组分工（功能 / 边界 / 并发 / 数据完整性 / 安全 / 兼容），
静态审查 + 自动化用例 + 真实 0.9.11.2 数据验证。**所有结论都对应可重跑的用例或真实文件观测。**

---

## 一、测试小组分工与执行结果

| 角色 | 负责面 | 手段 | 结果 |
|---|---|---|---|
| T1 权限与身份 | 越权、跨校、角色隔离、匿名访问 | Django 权限矩阵（3 入口 × 4 场景） | 发现 1 个状态码缺陷（已修） |
| T2 输入边界 | 超长参数、类型错、空值、超限 | 参数化用例 | 通过（1 处提示不清，已修） |
| T3 路径与文件 | 路径穿越、任意文件读取、文件名注入 | 5 类恶意路径 | 全部正确拒绝 |
| T4 并发与一致性 | 多进程写、多设备同步、幂等 | 真进程并发 + 云端合并 | 通过（并发丢卡问题此前已修） |
| T5 数据完整性 | 迁移、备份、恢复、字段保留 | 真实 18 MB 档案副本迁移 | **发现 P0：迁移会丢数据（已修）** |
| T6 容量与性能 | 快照体积、大班级渲染 | 真实档案测量 + 200 人构造 | **发现 P1：18 MB 超限（已修）** |
| T7 安全静态审查 | 输入点 → sink 追溯 | `sink_tracer` 扫 6 个模块 | 0 中高危，5 类待人工确认（结论见下） |
| T8 兼容 | 0.9.11.2 平移升级 | 真实安装目录结构比对 | 结论见第五节 |

技能：`engineering-skills`（四要素问题清单 / Given-When-Then）、`secure-code-reviewer`（只读 sink 追溯）。

---

## 二、静态审查（sink 追溯）

扫描范围：`learning` `storage` `workflows` `web_desktop` `update` `desktop` `receiver`
`dashboard` `accounts`，共 **148 个文件**。

```
命中（中高危）：0
待运行时验证：24 条
```

逐条结论（按 skill 要求「抑制必须留痕」）：

| 类型 | 位置 | 结论 | 依据 |
|---|---|---|---|
| OPEN-REDIRECT | `dashboard/views.py:186` | 低危、可加固 | `request.path` 不含 scheme/host；但 `//host` 形态仍理论可行，建议改成固定路由。**未修**（不在本轮范围，已记录） |
| SSRF-FETCH | `workflows/module_update.py:181/233`、`desktop/update_controller.py:218`、`dashboard/schedule_ai.py:167` | 抑制 | URL 来自本地配置 / 更新清单，非 HTTP 输入；攻击者需先能改配置。不额外加内网封禁（会挡住内网部署） |
| UPLOAD-UNSAFE | `submission_store.py` ×4、`actions.py` ×2、`download_video.py` ×3、`student_profile_store.py` ×3 等 | 抑制 | 均为**写自己目录下的文件**或 sqlite 写入；`f-string` 拼的是模块常量列名，值走占位符 |
| PATH-TRAVERSAL | `storage/file_lock.py:66` | 抑制 | 目标路径由内部构造（进度文件、作业 JSON），不接受外部输入；锁文件与目标同目录 |
| SQL-CONCAT | `dashboard/tests_p1_views.py:475` | 抑制 | 仅测试代码 |

`needs_runtime_verification` 里没有一条能在静态层面证明可达；附件预览的路径校验由 T3 用例实测覆盖。

---

## 三、测试执行

| 套件 | 数量 | 结果 |
|---|---|---|
| 前端定向回归（`04_测试与联调`，43 个文件） | **308** | 全部通过 |
| 教师端 `manage.py test dashboard` | **425** | 全部通过 |
| 编译检查（学生端 16 + 后端 6 个文件） | — | 通过 |
| `node --check app.js` + 播放页脚本校验 | — | 通过 |

新增测试文件（本轮）：

| 文件 | 项数 | 覆盖 |
|---|---|---|
| `test_v20261104_path_traversal.py` | 8 | 5 类恶意路径、绝对路径、非法后缀、缺失文件 |
| `test_v20261104_snapshot_limits.py` | 9 | 超限、类型错、身份缺失、恢复码错、窗口上限 |
| `test_v20261104_cloud_snapshot_slim.py` | 6 | 裁剪效果、字段白名单、回写保护本机路径 |
| `test_v20261104_answer_upload.py` | 5 | 答案抽取、截断、总量限制、垃圾输入 |
| `dashboard/tests_card_progress_permissions.py` | 7 | 跨校、角色、匿名、超长参数、空结果 |
| `dashboard/tests_card_progress.py`（扩充） | +3 | 答案与评分展示、限量、CSV |

---

## 四、发现的问题（按严重度）

### P0-1 迁移会丢学生数据（已修）

`legacy_migration` 原实现按「作业名」自动合并多个课程。用本机真实 0.9.11.2 档案（副本）实测：

| 指标 | 迁移前 | 迁移后（合并版） |
|---|---|---|
| 课程数 | 106 | 103（-3） |
| 卡片数 | 12514 | **12127（-387）** |
| 已完成卡 | 10 | **8（-2）** |

原因：同名不等于同一份内容（不同学期/批次导入都可能同名），卡片 key 相同的两张卡可能是不同视频；
`setdefault` 保留新卡时把旧卡状态（含 completed=True）直接丢弃。

修复：**默认不合并**，只把疑似重复组写进 `duplicate_groups` 报告；`merge_duplicates=True` 才合并。
修后同一份真实档案：106 / 12514 / 10 **完全一致**，结构修复 16914 项，二次迁移被跳过（幂等）。

### P0-2 学生答案没有上传（已修）

教师端只能看到「已填写」，看不到「答了什么」，无法在批改前掌握作业质量。
补全链路：`regenerate_day_submission` 抽逐卡答案（只含本次选中的卡、单字段 2000 字）
→ `run_self_check` 放进结果 → `report_store` 白名单化（每卡 ≤20 字段、总量 ≤256 KB）
→ 云端 `extra.answers` → 教师端逐卡页折叠展示 + 附件清单。

评分本来就在提交结果顶层（`score` / `max_score` / `status` / `grade`），现在教师端逐卡页
也会显示「最近评分 88 / 100」。

### P1-1 云端快照 18 MB，超接口上限（已修）

真实档案 23.5 MB（文件字节），紧凑 JSON 18 MB，而 HTTP 层曾写死 3 MB、快照校验默认 20 MB。

体积构成（字段级实测）：

| 字段 | 占比 | 是否该上云 |
|---|---|---|
| `item.note` 6.30 MB | 38.4% | 否（学生笔记） |
| `item.watch_summary` 3.23 MB | 19.7% | 只留比率 |
| `course.task_config` 2.68 MB | 16.3% | 否（本地缓存） |
| `item.task_dir` 1.90 MB | 11.6% | 否（本机绝对路径） |
| `item.files` 0.82 MB | 5.0% | 否 |

修复：`build_cloud_snapshot` 上传前裁剪，实测 18 MB → 5.9 MB（真实数据），构造样本压到 32.6%；
HTTP 上限统一为 `MAX_REQUEST_BYTES = MAX_SNAPSHOT_BYTES + 1 MB`，超限提示带 MB 数。

### P1-2 裁剪后的快照回写会抹掉本机路径（已修）

云端快照不含 `task_dir` / `files` / `task_config`，`save_progress` 回写时按「云端覆盖本地」
处理，换台设备同步一次就找不到视频目录。修复：课程级字段按「本地有、云端没有」补齐，
`updated_at` 取较新者。

### P2-1 教师端页面跨校查询返回 200（已修）

同一越权请求，JSON 与 CSV 正确返回 403，页面却返回 200（内容为空但状态码骗人，监控与前端都分不清）。
修复：`render(..., status=status)`。

### P2-2 大班级逐卡页渲染量（已修）

200 人 × 121 卡 = 24200 行。页面默认每人 40 张并标注「仅显示前 40 张，共 121 张」，
可切「显示全部」；JSON 与 CSV 仍给全量。

### P3 待办（未改）

- `views.py:186` 的 `redirect(request.path)`：建议改固定路由。
- 教师端逐卡页在真实浏览器/缩放下的验收（需真机）。
- 播放页卡顿、音画不同步的真机复现（需设备与样本）。

---

## 五、0.9.11.2 平移兼容结论

用本机真实安装（`%LOCALAPPDATA%\StudyCheck\versions\0.9.11.2`，`current.json` 确认激活）只读比对：

| 结构事实 | 0.9.11.2 实际 | 当前代码处理 |
|---|---|---|
| 顶层字段 | 只有 `courses`，无 `schema_version` | 迁移按「无版本 = 0」处理，写入 `migration` 段 |
| 课程数 | 106（105 有 `markdown_path`，1 个仅 `items` 的早期占位） | 归一保留，占位课程标记 `courses_untouched` |
| 卡片 key | dict key 即视频 id，卡片**无 `id` 字段** | 迁移补 `id`（幂等） |
| 观看记录 | 只有 `watch_summary`，**无 `watch_sessions`** | 不重建（不猜），保留原 summary |
| 课程级字段 | 含 `content_key` / `task_config` / `download_dir` | 云端裁剪不带，本地保留 |
| 文件体积 | 23.5 MB / 12514 卡 | 云端裁剪到约 6 MB |

迁移在真实档案副本上的结果：**零丢失、零改动语义、幂等、有备份**。

---

## 六、仍无法在本机验证的

1. 真机 WebView2：全屏黑框、四主题 × 缩放、播放卡顿与音画不同步。
2. 真实学生端到端试用（5 人）。
3. 更新通道的断点续传与服务隔离（需发布环境）。
4. 华硕机型复现与两台设备对照。
5. iOS/Android 无（本项目仅 Windows 客户端 + Django 后端）。

---

## 七、复跑命令

```bash
# 前端
cd 04_测试与联调 && py -3.14 -m pytest -q tests/test_v20261104_*.py tests/test_cloud_*.py

# 教师端
cd 02_后端/homework_web && py -3.14 manage.py test dashboard

# 安全静态审查（只读）
py -3.14 <secure-code-reviewer>/scripts/sink_tracer.py --dir <模块目录>
```
