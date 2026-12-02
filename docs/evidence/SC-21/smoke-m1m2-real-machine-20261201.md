# 真机冒烟 M1/M2（MING，2026-12-01）

> 清单：`docs/smoke_checklist.md`（S01–S11）｜机器：MING（小米笔记本，`hong2@100.112.31.66`）
> 仓库 `D:\Dev\StudyCheck`，分支 `release/0.13.0`，HEAD `b423cca`
> 授权：用户洪铭浩 2026-12-01 16:08 亲口授权“可以直接远程用我电脑去弄”。
> M1 = 本台 MING；M2 需第二台机器，本次未做（报告里注明）。
> 冒烟安装：`D:\gate4-drill-20261201\smoke-install\StudyCheck\`（先装 0.12.1 再用 0.13.0 安装包 /SILENT 覆盖；user_data 用安装目录自带的，已隔离）。冒烟版 `system/config/settings.json`：backend_base_url → `http://127.0.0.1:9/`（死地址，零生产写入）；update_manifest_url 保持生产地址（S10 需要真实清单）；token 是默认公开值 `studycheck-public-v086`，未改动。该 settings.json 带 UTF-8 BOM，读时须用 utf-8-sig。
> 机器全程空闲（GetLastInputInfo 17:44 为 167840 秒），GUI 步骤经 Cua 桥 Session 1 执行；打字遵 shared_desktop_typing_discipline（确认前台窗口、人速、不粘贴、用户活动即停）。
> 执行时间：17:44:02（S01 开始）→ 18:41（S11 提交），约 57 分钟，超单台 15 分钟预算（见 S03/S07 用时分析与 plans SC-21-verify #3）。
> 截图：本机 `~/workspace/studycheck-gate4-20261201/shot-s0*.png`（+ `-small` 缩略版）。

## 总表

| 步 | 名称 | 结论 | 要点 |
|---|---|---|---|
| S01 | 安装 | PASS | 0.12.1 /SILENT 装 + 0.13.0 /SILENT 覆盖，两次 EXIT 0，version.json=0.13.0（同时就是 Gate 4 R1） |
| S02 | 首启引导 | PASS | 升级弹窗 → 身份确认（冒烟测试/冒烟测试大学，恢复码留空）→ 四步引导 → 离线模式弹窗（预期，后端是死地址）→ 主界面 |
| S03 | 导入 MD | PASS（带重大过程发现） | SC-42 样例 10 集导入成功；但 Codex 403 导致约 11 分钟无进度提示，顶栏却一直显示“Codex 可用” |
| S04 | 在线播放 | PASS | P001 Bilibili 在线播放 25 秒，画面/时间码正常 |
| S05 | 下载播放 | PASS（下载已验证；离线播放在播放器内未单独隔离） | P001 `video.mp4` 10,402,473 B，ffprobe 288.671 秒，与视频时长一致；播放器联网时走在线流 |
| S06 | 作答 | PASS | 题 1 答案保存且落盘，草稿自动保存，答案回显正常 |
| S07 | 自查 | **FAIL** | 自查执行出错 `incomplete_input_index`：提交 MD 无可识别题号，0 分，未调用 Codex，不可重试 |
| S08 | 提交 | BLOCKED | 未获授权向生产库提交测试作业 |
| S09 | 回执 | BLOCKED | 同 S08（依赖提交） |
| S10 | 检查更新 | PASS（带小缺口） | 启动时自动检查已拉真实清单、stage=up_to_date；但“检查更新”菜单项两次点击均无任何可见反馈、未刷新 checked_ts |
| S11 | 一键反馈 | PASS | 反馈进本地遥测队列（kind=feedback，category=video_playback，内容完整） |

## S01 安装 — PASS

- 17:44:02：`install-smoke.ps1`（WMI），0.12.1 安装包 /SILENT，EXIT 0，"Installation process succeeded"，version.json=0.12.1。
- 17:44:58：0.13.0 安装包 /SILENT 覆盖，EXIT 0，"Installation process succeeded"，version.json=0.13.0，exe=145,730,694 B（与热更新 staging 的 0.13.0 exe 字节一致）。
- 注：`/DIR=` 会被追加 `\StudyCheck`（实测）。

## S02 首启引导 — PASS

- 17:46–17:48：经 Cua 桥 Session 1 拉起冒烟版 0.13.0（PID 61600 → 窗口 PID 38404，标题“StudyCheck 学习实验平台”，3120×1984）。
- 依次出现：①“升级完成：学习记录已适配”弹窗（点关闭）→ ②身份确认弹窗（姓名/学校/云端恢复码），填测试身份“冒烟测试”/“冒烟测试大学”、恢复码留空，点“同步并进入学习平台” → ③“四步走完，这一轮学习就闭环了”引导（第 1 步确认身份已完成）→ ④因后端是死地址，同步失败，弹出“已进入离线模式”（“暂时无法连接学习平台云端，本地学习仍可继续，联网后请重试同步”），点关闭后进入主界面。
- **离线模式弹窗是预期行为**（后端被我故意指到死地址），应用处理正确：本地学习继续。主界面右上角显示“Codex 可用”与“同步失败 17:51”（后者每分钟重试更新）。身份已保存（结果反馈页右侧“提交身份”显示冒烟测试/冒烟测试大学）。
- 注意：17:48 桌面右下角出现一条微信语音通话邀请（李智鑫|26级|新华），**我没有点它、没有碰微信**，仅记在此。

## S03 导入 MD — PASS（带重大过程发现）

- 17:50–18:03：点引导里的“导入学习任务” → 文件对话框 → 输入完整路径 `D:\Dev\StudyCheck\docs\evidence\SC-42\generated_10ep\26-E2E-001_SC42正向样例_逐集个人作业.md` → 点打开。文件被拷到 `smoke-install\StudyCheck\user_data\imports\26-E2E-001_SC42…_逐集个人作业-9de5fbf629.md`（10,311 B），但任务配置迟迟不生成。
- 原因：导入走 Codex 解析，而 MING 上 Codex 登录已坏——`codex_invocations.jsonl` 显示 4 次调用全部 rc=1，stderr 反复 `Failed to refresh token status=403 Forbidden`（另有 “Model is not available for this group / HTTP 404”），每次耗时 142–241 秒；应用在 Codex 失败后重试/走 enrich 补调用，约 11 分钟内烧了 4 次 Codex，期间 UI 上没有任何导入进度提示（课程任务页一直显示“尚未导入任务”），顶栏却一直显示“Codex 可用”（**误导性指示**：Codex 实际不可用）。
- 转折：18:02 左右我杀掉应用派生的 codex 子进程 PID 48764（`codex.exe exec …`，父进程是 StudyCheck PID 38404）强制 Codex 调用快速失败，本地解析降级随即触发，任务配置落盘：`learning_task_configs/26-E2E-001_SC42…-9de5fbf629_0a98bf3fb7_task_config.json`（11,263 B，generated_by=local，video_tasks=10，warnings 里记了 Codex 不可用及 403 详情）+ `learning_progress.json`（26,805 B）+ review_requirements 侧车。UI 显示“学习任务已导入（本地解析），视频 10 个 / 任务 10 个”，课程“SC42正向样例 | 个人课程逐集学习作业”，P001–P010 列出。
- **S03 功能结论 PASS，但须记三点：耗时约 11 分钟（超冒烟单台 15 分钟预算的大头）、Codex 403 时无进度提示、“Codex 可用”指示失实。**
- 注意：PID 4896 的 codex.exe 是用户自己的 Codex app-server（2026-11-29 19:09:21 启动，`…\WindowsApps\OpenAI.Codex_…\app\resources\codex.exe … app-server`），**绝对不要碰**。我杀的只是 48764。
- 我的两次重试点击可能多排了一个导入任务（reports 里出现两个 task-config id：`4f96498592…` 与 `b5d675d55a…`，各带 debug 日志），这是我操作造成的重复提交，记在此。
- 另：`user_data/update_state.json` 显示 stage=up_to_date、current_version=0.13.0（启动时 auto_updater 已查过真实清单，无更新）——这是 S10 的旁证，但 S10 仍需在 UI 里点“检查更新”。

## S04 在线播放 — PASS

- 约 18:08–18:10：课程任务页点 P001 的“先下载这条”按钮后打开学习播放器（StudyCheck · 学习与作业），内嵌 Bilibili 播放器加载出视频（标题“python零基础教程，Python入门到大神，AI人工智能必备 p01 001_课程简介（Python发火了？）”，URL `https://www.bilibili.com/video/BV1tDsgzxECr/?p=1`，时长 4:48/289 秒）。点播放后 25 秒截图：时间码 0:26/4:48，画面正常（TIOBE 排行页），“已累计有效播放 26 秒，播放位置 9%”。
- 注意：“先下载这条”按钮实际打开的是在线播放器，并未在界面上触发可见的下载动作——但后台已开始下载（见 S05）。

## S05 下载播放 — PASS（下载已验证；离线播放在播放器内未单独隔离）

- 下载已验证：P001 的 `video.mp4` 落在 `user_data\downloads\26-E2E-001_SC42…-9de5fbf629_0a98bf3fb7\Day01\Video001_P001_…\video.mp4`，10,402,473 B，写入 18:08:35（即点“先下载这条”后后台下载）；ffprobe 验证 duration=288.671043 秒、size=10,402,473，与 Bilibili 视频时长 4:48 一致，文件完整有效。
- 点击“先下载这条”后按钮文案变为“播放并作业”——下载完成后按钮状态随之改变。
- 未隔离验证的部分：播放器在联网时走 Bilibili 在线流；断网后播放器是否切本地文件，未单独测试（不断网、不改网络配置是本次演练的自我约束）。本地文件本身是完整有效的 mp4，任何标准播放器均可离线播放。
- 附带观察：`_trash\20261201_181941_mismatch_Video002_P002_…\video.mp4`（15,323,486 B，18:19:40）——P002 的视频被下载后又以 "mismatch" 为名移入 _trash（疑似后台预取下一集后发现不匹配而丢弃）。原因未深究，记在此。

## S06 作答 — PASS

- 18:11：在播放器右侧作业填写区，题 1（“P001 Python 入门第 1 讲：第 1 讲：结合本集内容，说明一个核心概念并给出可验证的操作步骤。”）填入答案（核心概念：Python 是解释型、动态类型语言；可验证操作：`python --version` 与 `python -c "print(你好，Python)"`——注意答案里 `print(你好，Python)` 缺少内层引号，是个小瑕疵，我当时没改；不影响保存/回显判定），草稿自动保存（“草稿：已保存”），点“保存作业”后出现“作业已暂存。请先看完视频通过核验，系统会自动开启 20 分钟作答窗口……”与“去自查”按钮。
- 磁盘验证：`Day01/Video001_P001_…/homework/SC42…json`（8,489 B，18:11:38 写入）含答案文本（'解释型' 与 'python --version' 均在）。
- 回显：重开播放器后答案仍显示在文本框内（“已恢复本地草稿”），且自查结果 JSON 里的 answers 含同一答案（见 S07）。
- **S06 结论：PASS（答案保存且落盘；回显正常）。**

## S07 自查 — FAIL

### 过程

- 18:12–18:14：点“去自查”进入结果反馈页：学习日“第 1 天”，本次自查作业卡 1 张（P001，状态“未自查”），已勾选（“已选 1 / 1 张”）。提交前自查条件：✓ 本次提交的视频、✓ 题目填写情况（已完成视频共 1 道必做）、✓ 附件文件完整、✓ P001·20分钟作答窗口；**! 唯一待处理：已提交视频的观看达到标准——“1 个已提交视频未达标”**（视频只看了 25%，未达 85%/90% 核验线）。“自查并提交”按钮在页面下方（UIA frame (614, 2133, 945x101)，超出 2080 高的屏幕/1984 高的窗口，需滚动才能点到）。桥的 `invoke_element` 与 `key_press` 均被策略拒绝（无 reviewed risk classification）；用桥的 `scroll`（direction=down）把按钮滚入视野（y=2133→1533）再点。
- 点“自查并提交”后弹“还不能开始自查”：! 已提交视频的观看达到标准——“1 个已提交视频未达标”，“请先完成本视频观看核验”。点“返回继续修改”回结果反馈页。
- 回播放器把 P001 看完（1x，不快进）：1:13（73 秒，25%）→ 2:10（130 秒，45%）→ 3:35（215 秒，74%）→ 4:48 播完（288 秒，99%，播放位置 100%）。视频播完后出现“自动标记失败：服务端学时尚未达标（0/246 秒），暂不能完成本视频。（15 秒后自动重试，也可以点「完成观看」立即重试）”——**本地 288 秒已达标，但服务端学时为 0**，因为冒烟后端是死地址、观看时长同步不到服务端；点“完成观看”重试后文案不变。**这是演练隔离（死后端）的直接后果，不是产品缺陷**；真实部署有后端时服务端学时会随观看同步。
- 再点“自查并提交”：这次通过门禁，弹“确认开始自查”（“本次只检查并提交 1 张作业卡……自查通常需要几分钟，开始后请不要关闭窗口”）→ 点“开始自查” → 弹“提交前，说一句自己的判断”（学习自评，选填，留空）→ 点“开始自查”。
- 18:28:34：自查执行出错（见下）。
- 附带：结果反馈页的“1 项待处理”在视频播完后一度仍显示（页面状态未刷新），但点“自查并提交”时的实时门禁已通过——页面条件列表是陈旧状态，实时门禁以点击时为准。另记：暂停点击疑似未生效/有延迟（点暂停后视频仍从 0:26 播到 1:13 才停）。

### 失败详情（已取证）

- 弹窗“自查执行出错”：“索引不完整：提交 MD 共 0 题，索引摘录提交 MD 无可识别题号（既无‘第 N 题’，也无 T 编号/评分块），无法确认摘录是否含全部题目。摘录 13518 字 / 提交 MD 3040 字，未调用 Codex。技术错误码：incomplete_input_index。建议：请缩小提交范围或检查提交 MD 是否完整后重试；如问题持续请转人工复核。提交状态：未提交云端（本次自查未通过，未向云端提交。）”
- 落盘结果（`user_data\reports\`，18:28:34）：
  - `self-check-冒烟测试-26-E2E-001_SC42…-8289d4fb11a3.json`：passed=false，status=error，score 0.0/100，duration_seconds=0，return_code=null，raw_output=""，engine=codex（但 Codex 未调用）；input_index_stats：file_count=6，index_chars=17380，excerpt_chars=13518，submission_md_total_chars=3040，index_complete=false，incomplete_reason=`no_recognizable_question_ids`，missing_eval_blocks=0；technical_error={code=`incomplete_input_index`，retryable=false}；attempt_id=`585cb75b0bba46ba94520bcc13e018a5`；submission_id=`8289d4fb11a3`；content_sha256=`a56b2d12d3b183babe4dbe203b620eb87f2f19606e13d8991c9189ecb53bd525`。
  - `review-results-冒烟测试-26-E2E-001_SC42…-8289d4fb11a3.json`：score 0.0，status=error，completed_questions=[]，missing_items=[索引不完整…]；answers 里答案键为 `T001_q1`。
  - `codex-input-index-ecd1119dd13e432fb312ff247d189c97.md`（25,858 B）：索引摘录。
  - `Day01\05_submit\Day01_正式提交作业.md`（1,730 B，3040 字）：提交 MD 全文见下。
- 根因（已定位）：提交 MD 由应用自己从任务配置生成，题目行写的是“**P001 Python 入门第 1 讲：第 1 讲：结合本集内容，说明一个核心概念并给出可验证的操作步骤。：** …答案…”，其中既无“第 N 题”（只有“第 1 讲”与“视频 1”），也无 T 编号（答案键 `T001_q1` 存在于任务配置/结果 JSON 里，但渲染进 MD 时没带出来），也无 STUDYCHECK_EVAL_V1 评分块。索引器要求三者其一，三个都没有 → `no_recognizable_question_ids` → 自查在调 Codex 之前就失败。**这个失败与 Codex 403 无关**（索引检查在 Codex 调用之前，有 Codex 也一样失败）；也不是我的答案内容造成的（答案是纯文本，题号缺失是 MD 生成器的渲染问题）。
- **S07 结论：FAIL。** 影响：降级自查（无 Codex 时的唯一路径）在清单自带样例上确定性失败，学生无法完成自查、无法提交；且 retryable=false，只能转人工复核。修复方向：提交 MD 生成时带上题号（例如把 `T001_q1` 渲染为“T001 第 1 题：…”），或让索引器识别“第 N 讲/视频 N”这类已有标记。

## S08 提交 / S09 回执 — BLOCKED

- 未获授权向生产库提交测试作业（不动生产服务与数据库；S07 失败也导致无可提交内容——自查未通过，未向云端提交）。缺什么：铭浩定测试账号/测试环境（或明确授权用冒烟测试身份向生产提交一次），再重跑 S07→S08→S09。
- **S08/S09 结论：BLOCKED。**

## S10 检查更新 — PASS（带小缺口）

- 链路已验证：启动时 auto_updater 已拉**真实**生产清单（冒烟版 update_manifest_url 保持生产地址），`user_data\update_state.json`：stage=`up_to_date`，current_version=`0.13.0`，ready_version=""，failures=0，checked_ts=1796118416.24（= 2026-12-01 17:46:56，即启动时检查），next_check_ts=1796140016.24（23:46:56）。真实清单当前是 0.12.1，本地已是 0.13.0，“无更新”的结论正确，链路有效。
- 小缺口：UI 里“··· 更多”→“检查更新”点了两次（18:34、18:37，均点中菜单项、菜单随即关闭），两次均**无任何可见反馈**（无 toast、无弹窗），且 `update_state.json` 的 checked_ts 与文件 mtime 均未刷新（仍停在 17:46:56）。手动检查项疑似无操作或静默失败——与自动检查的链路本身无关，是手动入口的 UX 缺口，值得跟进。
- **S10 结论：PASS（更新检查链路有效），手动“检查更新”入口无反馈记为缺口。**

## S11 一键反馈 — PASS

- 18:38–18:41：“··· 更多”→“提交反馈”弹框（“反馈只带定位信息（版本、任务编号、集号、当前页面），不会附带作答正文、隐藏评分块或凭据。未登录也能提交。”）；分类下拉默认“视频播放”，问题描述填“冒烟测试反馈：自查执行出错 incomplete_input_index，提交 MD 无可识别题号，0.13.0 降级自查无法完成。”；点“提交反馈”后显示绿字“反馈已提交，感谢你帮助我们改进。”，描述框清空。
- 队列验证：`user_data\data\telemetry_pending.json` 恰有 1 条事件：kind=`feedback`，category=`video_playback`，content=上述原文，student_id=`anonymous`，dedup_key=`30e66d0e362b4f5086ec54f6282d77f4`，correlation_id=`1270b9df14874bed9d6fd74fcf735fe7`，context={app_version=`0.13.0`，current_page=`homework`}。后端是死地址，事件正确留在本地队列、未外发。
- 附带：分类下拉的选项（视频播放/下载与文件/AI 自查/作业提交/登录与同步/界面显示/卡顿与性能/其他）经桥点击三次均未改值（仍为“视频播放”）——桥的合成点击打不中 WebView2 原生 select 弹窗的选项，**这是操控桥的限制，不是应用缺陷**；反馈内容本身已把自查问题写清，分类错配不影响本次判定。
- **S11 结论：PASS。**

## Cua 操作要点（本次实测，供后续复核）

- **不要凭截图估算坐标**：小图换算的点击多次打偏。正确做法：先用 `get_window_state`（本机 `~/workspace/studycheck-gate4-20261201/winstate.py`，把完整 JSON 存文件再解析）拿 UIA 元素的精确 frame 再点。
- 已确认精确坐标（UIA frame，屏幕绝对坐标）：播放器播放按钮 (207,1491,61x61) 中心 (237,1521)；保存作业 (2093,730,164x72) 中心 (2175,766)；去自查 (2732,654,145x72) 中心 (2804,690)；自查卡片复选框 (652,1181,665x88) 中心 (984,1225)；自查并提交 (614,2133,945x101)（屏外，需滚动）；关闭播放器 (2929,136,64x64)；答案文本框 (1901,1196,942x293) 中心 (2372,1342)；课程任务页“查看任务要求” (1811,390,237x87)；P001 按钮 (2784,725,150x57)（文案随状态变：“先下载这条”→“播放并作业”）。
- 桥的 click 须带 `"scope": "desktop"`；`bring_to_front` 须带 pid + window_id；`key_press` 与 `invoke_element` 被桥策略拒绝（无 reviewed risk classification），不要再试；`type_text` 可用（打字走 global_input；按 shared_desktop_typing_discipline：确认前台窗口、人速、不粘贴、用户活动即停——MING 一直空闲）。
- 滚动用桥的 `scroll`（须带 `direction` 字段，如 `{"direction": "down", "x": 1500, "y": 1200, "scope": "desktop"}`）；页面滚动会连带侧栏滚动，点侧栏导航前先滚回顶部并用 winstate 重取 frame。
- 截图后用 PIL 缩到 1560×1040 再读（原图 3120×2080 直接读偶尔无内容返回）。
- 冒烟应用窗口：PID 38404，window_id 1907166，标题“StudyCheck 学习实验平台”；父启动进程 PID 61600。本地服务 127.0.0.1:8765；`/health` 路由不存在（404），`/api/jobs/<id>` 需 session token（无 token 返回 `{"ok": false, "error": "本地会话无效，请重新打开 StudyCheck。"}`）。session token 只存本地 winstate 文件，不要写进证据。
- 侧栏导航会随页面滚动移位：点“课程任务”前务必先滚回顶部并重取 frame（本次曾因侧栏已滚动而误点进“提交追踪”）。

## 清理

见 Gate 4 证据 `docs/evidence/SC-08/gate4-real-machine-20261201.md` §7：冒烟与演练安装均已卸载（exit=0），`D:\gate4-drill-20261201` 已删，本地 HTTP 已杀，注册表已恢复为探针路径，探针安装完好，无 StudyCheck 进程，`%LOCALAPPDATA%\StudyCheck` 为空。冒烟 user_data 已随安装目录删除；本次冒烟产生的测试数据（冒烟测试身份、P001 作答、自查失败记录、反馈事件）均只存在于已删除的演练目录内，未进生产。

## 改判建议

- **S07 FAIL 是 0.13.0 的确定性缺陷**（提交 MD 生成器与自查索引器不匹配），应在发版前修复并重跑 S07；修复后 S08/S09 仍需铭浩定测试账号/环境才能跑。
- **S03 的三点**（Codex 403 时无进度提示、顶栏“Codex 可用”失实、导入耗时 11 分钟）建议修：Codex 不可用时应早降级本地解析并给进度提示；顶栏指示应反映实际可用性。
- **S10 手动“检查更新”无反馈**建议修：手动检查应有明确结果提示（已是最新/发现更新/检查失败）并刷新 checked_ts。
- **单台 15 分钟预算**：本次实测约 57 分钟，主因是 S03 的 Codex 重试（~11 分钟）+ 完整看完一个 4:48 视频（~5 分钟）+ 自查流程；即使 Codex 正常，完整跑完 11 步也很难压进 15 分钟——建议清单拆“快速冒烟”（S01/S02/S03/S06/S10/S11）与“完整冒烟”（含 S04/S05/S07），或把 15 分钟预算放宽到 30 分钟。
- **M2**：需第二台机器，未做；建议在另一台干净机器上复跑 S01–S11（尤其 S07 修复后）。
