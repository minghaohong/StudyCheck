# StudyCheck WorkBuddy 接管文档｜稳定性与自查多选

日期：2026-11-04。状态：源码开发中，未构建、未部署、未发布。请以本文路径中的工作区为基线继续，不以旧安装包或服务器程序覆盖。

## 1. 本轮目标与优先级

用户要求一次性处理近一周反馈文档中的保存、自查、提交、更新、MD 迁移、视频与环境问题，并补充：全屏黑框、主题切换后左侧黑区、云端头像、逐作业卡进度与教师统计、学生自选任意数量的作业卡自查，明确标记已自查和未自查。前后端可一起修改。

需求来源：`05_文档/StudyCheck_近一周微信反馈与下版本任务_深度版_20261104.md`。实施拆解：工作区根目录 `docs/superpowers/plans/2026-11-04-studycheck-stability-and-card-progress.md`（**实际不存在**：本文档留档时该路径下没有该文件，接管后按本文第 5 节顺序直接执行）。用户当前要求把已做内容交给 WorkBuddy 接管。

## 2. 工作区与约束

- 项目根：`C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024`
- 学生端：`03_前端`；后端：`02_后端`；测试：`04_测试与联调/tests`。
- 先读 `03_前端/AGENTS.md` 与 `02_后端/AGENTS.md`。真实学生数据、安装目录和正式服务器未在本轮测试中写入。
- 当前根 Git 仓库将整个 `work/v0714-independent-20261024/` 显示为未跟踪目录；不要用 `git add .` 或清理命令。可能有其他协作者改动，先对比文件时间和内容。
- 现有正式线上版本与本轮源码状态不可直接等同；本轮没有上线授权的执行记录。

## 3. 本轮已修改

### A. 本地进度文件恢复

`03_前端/learning/progress_io.py`：写入临时文件后 fsync、替换主文件；替换前备份有效旧主文件到 `.bak`。主文件缺失或损坏时从有效备份恢复，并把损坏主文件保留为 `.damaged`。隔离测试验证“损坏→恢复→再次保存”。

待补：真正断电中断、备份本身损坏、并发多进程、作业答案 JSON 的同等保护。当前只覆盖学习进度 JSON；不能称全部保存问题修复。

### B. 作业卡多选自查

`03_前端/learning/day_submit_store.py`、`workflows/day_submit.py`、`web_desktop/actions.py`、`web_desktop_app.py`、`web_ui_probe/app.js`：新增 `video_ids: list[str]` 参数，经提交条件接口和自查任务一路传递；旧的单个 `video_id` 参数保留。页面的作业卡选择框改成多选，提交条件和正式材料只取选中卡。未知卡 ID 会拒绝，不会静默退回全天自查。

`03_前端/web_desktop/state.py` 在课程卡片中输出 `self_check_status`（checked、stale、unchecked），选择框显示中文标记。当前 stale 仅按作业保存时间与自查时间比较；若附件被外部直接替换而时间字段未更新，界面可能暂时显示“已自查”，但正式自查的内容指纹仍会重新检查。建议下一步统一使用指纹或显式状态版本。

多选目前是原生 `<select multiple>`，Ctrl/Shift 可操作但易用性不足。建议改为逐卡复选框，显示卡片名称、保存状态、自查状态和已选数量。注意只在“自查板块”选择，不要改变视频学习范围。不同学习日暂不跨日合并，仍需明确日范围。

### C. 云端逐卡合并与头像

`02_后端/receiver/student_profile_store.py`：云端快照合并 `progress.courses[*].items`，保留不同设备的卡片，并用 `homework_updated_at` 等时间字段保护较新的作业状态；加入 `save_avatar`，只接受不超过 128 KB 的 JPEG data URL。`receiver_server.py` 和 `receiver_server_current.py` 增加 `action=avatar`。

`03_前端/workflows/cloud_profile.py`、`web_desktop/actions.py`、`web_desktop_app.py`、`web_desktop/state.py`、`web_ui_probe/index.html` 和 `app.js`：学生可选择图片，浏览器裁剪成 256×256 JPEG，提交云端并显示；绑定云档案时回读头像。

待补：教师端逐卡统计接口与页面尚未做；云端合并的观看时长汇总、并发写冲突、不同格式时间戳、头像尺寸和真实图片解码验证还需完善。现有统一恢复码机制身份强度弱，不适合声称头像或进度具备强身份保护。云端快照接口正文限制 3 MB，长期课程进度可能触顶。

## 4. 已执行验证

- `test_v0910_single_video_self_check.py` 加入双卡选择用例，10 passed。
- `test_cloud_card_merge_20261104.py` 验证旧设备不覆盖新卡、头像更新不清空进度，2 passed。
- 与云档案及学习流程相关的 `test_v070_profile_restore.py`、`test_v090_profile_identity.py`、`test_v0913_cloud_sync_network_fixes.py`、`test_v079_learning_flow.py`：47 passed。
- `node --check` 检查 `app.js`，相关 Python 文件 `compileall` 通过。
- 本地临时目录做了进度文件“损坏→恢复→再次保存”检查。未访问正式服务器，未安装客户端，未改真实学生记录。

这些只证明源码局部行为；**尚未做完整学生 UI 操作、真实后端联调或发布验收**。

## 4.5 接管后复核补充（2026-11-04，WorkBuddy）

按第 5 节第 1 步复核多卡链路时，发现 3 个真实缺陷，已修并有测试钉住：

1. **逐卡「已自查」记录从来没写成功。** `web_desktop/actions.py` 调用
   `workflows.day_submit.mark_day_self_check_passed`，但 `workflows/day_submit.py`
   只导出了 `regenerate_day_submission`。每次自查通过后都抛 `AttributeError`，
   又被 `except Exception: pass` 整段吞掉——结果是：界面永远显示未自查、
   下次提交把没改过的卡再判一遍（「翻旧账」回归），且没有任何日志。
   修复：补上转发函数；把吞异常改成带回 `self_check_state_error` 字段，
   写记录失败不挡云端提交但界面能看到原因。
2. **空选择被静默当成整天自查。** `video_ids=[]` 与 `None` 走同一分支，
   多选面板取消全部勾选（或旧前端发空数组）会把当天所有已保存作业的卡一起提交。
   修复：`None` = 老的单卡/整天口径，显式空列表一律拒绝（`mark_day_self_check_passed`
   传空列表则一条都不标记）；HTTP 层区分「没带 video_ids」与「带了但为空」，
   避免老接口被误拦成 400。
3. **`course_day_readiness` 用 `item in items` 判断归属。** 那是按 dict 内容比较，
   既慢又可能在不同卡之间串味。改为按 video_id 比较，并先校验所选 ID 都属于本学习日。

新增 `04_测试与联调/tests/test_v20261104_multi_card_self_check.py`（12 项），
按真实调用关系覆盖：选卡 → 条件清单 → 正式提交材料 → 逐卡通过记录 → 云端提交；
边界含空列表、重复 ID、跨学习日 ID、未知 ID、已通过未修改卡与新卡混选、
全部已通过（unchanged_only）、选了没保存作业的卡、答案改动后必须重查。
除 Codex CLI 与云端 HTTP 外全部走真实现，文件落临时目录。

已执行（2026-11-04）：

- 新测试 12 passed。
- 相关回归 134 passed：`test_v0910_single_video_self_check`、`test_multiday_day_submission`、
  `test_v090_submit_partial_scope`、`test_v092_split_submit_units`、`test_v097/v099_self_check_scope`、
  `test_v079_learning_flow`、`test_v0713_answer_window_timeline`、`test_cloud_card_merge_20261104`、
  `test_v070_profile_restore`、`test_v090_profile_identity`、`test_v0913_cloud_sync_network_fixes`、
  `test_v0913_resubmit_stability`、`test_v080_codex_unavailable_submit`、`test_v086_review_quarantine`。
- `compileall` 通过 `learning/day_submit_store.py`、`workflows/day_submit.py`、
  `web_desktop/actions.py`、`web_desktop_app.py`；`node --check web_ui_probe/app.js` 通过（本轮未改前端）。
- 环境限制：`test_v0712_day_assignment.py` 3 项需要本机 Codex CLI 才能导入完整课程册，
  本机未安装，运行时报「未找到 Codex CLI」；与本次改动无关，未计入通过。
- 未访问真实服务器、未安装客户端、未改真实学生数据；未做 UI/WebView2 交互验证。

仍然待补（口径不变）：多选控件仍是原生 `<select multiple>`，逐卡复选框与「已选 N 张」
计数未做；`self_check_status` 仍只按时间字段比较（直接改文件不刷新时间时会暂时显示已自查）；
教师端逐卡统计、云端合并事务/并发、作业答案 JSON 原子写、MD 版本迁移、全屏黑框与主题黑区未动。

## 4.6 第二步推进（第 2 步：云端合并 / 教师端逐卡 / 头像）

### A. 云端快照合并（`02_后端/receiver/student_profile_store.py`）

1. **读-改-写收进一个 `BEGIN IMMEDIATE` 事务**，加忙等重试（默认 15 s、4 次）。
   原实现先 `bind_profile`（一条连接）再另一条连接 UPDATE，中间没有事务；
   两台设备同时同步会各自读到同一份旧快照，后写的一方覆盖前者的卡。
   实测旧写法 4 线程并发写 32 张卡**丢了 24 张**，新写法 32 张齐全。
   `save_avatar` / `save_answer_windows` 也走同一事务，顺带消除"先读后写"的检查竞态。
2. **时间比较改成解析归一**（`_time_key`）。原来直接比字符串：`"2026-11-04 9:00:00"`
   字典序比 `"2026-11-04 12:00:00"` 大，实际更早，于是旧状态被当成新状态覆盖。
   现在支持空格/T 分隔、毫秒、`+08:00`/`Z` 时区，解析不出来的一律当最旧。
3. **观看汇总重算**。会话按 session 逐条合并（同一 session 取 `updated_at` 较新者），
   再按前端同一公式（有效观看 ≥ 85%、最大进度 ≥ 90%）重算 `watch_summary`。
   不重算的结果是：两台设备各看一半、合计已达标，教师端却一直显示没看完。
4. **逐卡状态按维度保护**：作业、完成、自查各用自己的时间字段。补了自查维度
   （`self_check_status` / `self_check_updated_at` / `self_check_submission_id`）。
5. **空头像不再清空已有头像**（真缺陷）。之前 `bind_and_sync` 无条件回传
   `avatar_data_url`，新设备没头像时带空串，后端 `{**previous, **incoming}`
   直接把它抹掉——学生换台电脑一次同步，头像就没了。后端改为空值不覆盖，
   前端也只在真拿到头像时才带这个字段。

### B. 逐卡自查状态与「综合进度」口径

- `learning/day_submit_store.py`：自查通过后，除原有指纹文件外，把
  `self_check_status` / `self_check_updated_at` / `self_check_submission_id`
  写进学习进度的逐卡字段（`progress_io.mark_items_self_check_state`）。
  原先只写 `DATA_DIR/self_check_state/*.json`，那份文件**不进云快照**，
  所以换机或教师端永远看不到「已自查」。
- 新增 `remember_progress_marker`：把「本次上传的最新卡位置」记到课程上。
- 提交材料 `regenerate_day_submission` 返回 `progress_marker`
  （卡 id、卡号、卡名、全局位置、课程总卡数、本次提交数、时间），
  经 `report_store` 白名单收敛后放进云端提交记录 `extra.progress_marker`。
- **综合进度 = 最新上传卡的位置 ÷ 课程总卡数**，不再用「完成卡数 ÷ 总卡数」。
  口径依据用户要求：「综合进度根据学生上传的最新一张卡标记位置进度来核对后台」。
  两个细节：卡号在每个学习日都从 1 开始，位置排序必须 `(day_key, video_number)`；
  分母取 `max(marker 自称卡数, 档案推断卡数)`，否则档案只同步了前 5 张时，
  「学到第 5 张」会被算成 100%。
- 教师端读取顺序：提交记录里的 marker（最新上传那一刻的值）优先，
  其次云档案的 `last_progress_marker`；两者都没有就不做位置推断。

### C. 教师端逐卡

- `dashboard/progress.py`：`_progress_marker_summary` / `_seen_progress` 支持
  位置口径并在返回里标注 `basis=latest_uploaded_card`，同时保留 `completed_cards`。
- 新增 `GET /teacher/api/card-progress` 与页面 `/teacher/card-progress/`：按学生 × 卡名
  列出看完、观看比例、作业状态、自查状态（已自查 / 改了待重查 / 未自查），
  并高亮「最新上传」那张卡。JSON 接口与页面共用同一实现，避免两处口径分叉。
- `homework_progress.html` 增加「按最新上传卡：第 N 张 …」说明和逐卡明细入口。

### D. 本轮验证

- 新增前端测试：
  `test_cloud_profile_merge_hardening_20261104.py`（8）、
  `test_v20261104_progress_marker.py`（8）、
  `test_v20261104_avatar_roundtrip.py`（6）、
  `test_v20261104_homework_json_atomic.py`（7）。
- 新增教师端测试：`02_后端/homework_web/dashboard/tests_card_progress.py`（8）。
- 回归：教师端 `manage.py test dashboard` **415 passed**；前端定向回归
  **211 passed / 3 failed**，3 项失败均为既有环境或既有缺陷：
  `test_v0710_md_truncation` 2 项与 `test_v060_student_flow::test_diagnose_blocks_returned_until_resubmitted`
  1 项——前者需要本机 Codex CLI（报「未找到 Codex CLI」），后者失败在
  `student_flow.diagnose` 的教师退回拦截（本次未改该模块，属既有失败），
  两项都不计入本轮通过。
- 仍未做：教师端逐卡页面的真实浏览器/缩放验收、云端合并的跨进程压力测试、
  MD 版本迁移、全屏黑框与主题黑区。

## 4.7 第三步推进（第 3 步前半：作业答案原子写与损坏恢复）

`03_前端/storage/runtime_utils.py`、`learning/progress_store.py`、
`learning/day_submit_store.py`：

1. `write_json_if_changed` 由「直接覆盖写」改为「写临时文件 → fsync → 备份旧主文件为
   `.bak` → 原子替换」。原实现写到一半被杀/断电/盘满，`student_work.json`
   就是截断 JSON，学生打开看到空白、旧内容也已丢失。
2. 新增 `read_json_with_backup`：主文件读不出来时用 `.bak` 恢复，并把坏文件留成
   `.damaged`（以便事后追查），恢复结果写回主文件——否则下一次保存又是以坏文件
   为基准合并，刚恢复的答案会再丢一次。
3. 接入三处读取：`progress_store._load_homework_payload`（保存时合并旧答案）、
   `progress_store.load_video_homework`（答题区回显）、
   `day_submit_store._read_homework_json`（自查与条件检查）。
   修复前这三种场景都会把「读不出来」当成「学生没填过」，表现为「明明填过却要求先填」
   或「自查说没做作业」。
4. `task.json` 原来用不带 fsync、不带备份的临时替换，现统一到同一实现，
   读取也走备份恢复（重启后状态错乱的常见来源）。

仍未做（第 3 步剩余）：真实崩溃注入（断电/进程被杀）、并发多进程压测、
把真实错误码与可复制诊断透出到界面。

## 5. 下一个执行顺序

1. ~~先复核本轮改动并补隔离业务测试~~（已完成，见 §4.5）。
2. ~~完善云端合并、教师端逐卡统计、头像跨设备回读~~（已完成，见 §4.6）。
3. ~~修保存→重启→自查及答题区读取失败；作业答案文件原子写、备份、恢复~~
   （已完成主体，见 §4.7；真实崩溃注入与诊断透出未做）。
4. 修旧版升级与 MD 版本迁移：以任务稳定 ID 对齐，旧版个人答案、观看时长、申请与提交记录不能丢。用 0.9.11、补丁版、0.9.11.2 隔离数据验证。
5. 更新通道与容量：GitHub 主源、腾讯云备用、续传校验、失败回滚；下载流量与提交服务隔离。不得直接修改正式更新清单后宣称上线。
6. 复现并修全屏黑框、主题左侧黑区与选择组件；最好在真实 WebView2 窗口和不同显示缩放下验证。视频无声、卡顿与下载质量另做明确链接样本验证。
7. 最后完成五名真实学生无需开发者指导的端到端试用，再决定版本号、构建与发布。

## 6. 当前发布判断

**不可发布。** 本轮是开发中的源码变更。§4.6 / §4.7 之后，「选哪张交哪张」「逐卡记录写得进」
「多设备同步不丢卡」「教师端能按卡核进度」「答案文件写坏能恢复」这几条支路已有测试钉住，
但**仍然没有**：真实 WebView2 窗口的界面验收、教师端页面在真实数据与不同缩放下的验收、
五名真实学生无指导试用、更新通道与 MD 迁移的端到端验证、真实崩溃注入。
不要把局部通过表述为全量稳定版，也不要在未重新构建与验收前改动正式更新清单。
