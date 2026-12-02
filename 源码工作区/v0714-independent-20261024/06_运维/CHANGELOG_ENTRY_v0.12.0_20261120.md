## 2026-11-20 全天 — StudyCheck v0.12.0 发版总记录

> 本条为 0.12.0 的**归档总账**：汇总当天各批次 CHANGELOG_ENTRY 与工作日志，
> 供发版核对用。分项细节见同目录 `CHANGELOG_ENTRY_*_20261120.md` 与工作日志。

### 发版身份

- 源码版本：**0.12.0**（`03_前端/VERSION` 与 `storage/_build_version.py` 的 `APP_VERSION` 一致）
- 线上旧版：0.11.3（2026-11-14 发布）
- 前端资源戳：`20261120-v016`（16 处本地资源统一，测试 `RELEASE_STAMP` 同步）
- 更新通道：客户端读 `https://xn--0trse316ksta.top/updates/update_manifest.json`
  - 主源：GitHub Release `minghaohong/StudyCheck`
  - 备用源：腾讯云 `/opt/studycheck-updates/`（服务器 `sync_updates_from_github.sh` 从 GitHub 校验 SHA 后同步）

### 一、学生端功能（当天各批次）

1. **5 个学生反馈一次修完**：学习时长按真实片长算（不再 20 分钟兜底）、
   下载失败自动重试并限次、0 字节/半截视频判为未下载完并自动重下、
   换电脑/换盘后重新导入自动接回历史数据、题号重解析后已填答案不再丢。
2. **首页/顶栏布局重排**（只改布局，不动配色设计）：全部收在 `body.layout-v13`
   作用域，老规则一条没删（去掉 class 即整体回退）。首页顺序改为当前任务+指标
   并排 → 智能任务中心 → 学习流程 → 两列 → 番茄钟垫底；顶栏拆标题/状态/更多，
   `体检修复/检查更新/切换主题/全屏` 收进 `<details>` 抽屉；侧栏罗盘默认收起。
3. **版本行联系管理员 + 内嵌二维码**：页脚胶囊 + 顶栏抽屉两个入口开同一个
   `#contactDialog`；二维码内嵌为本地资源 `assets/admin-wechat-qr.png`（480×480 单色
   3.8 KB），离线可扫；版本号自动读 `#appVersion`；底色固定白色不跟随暗色主题。
4. **批改 rubric 分项打分**：`dashboard/rubric.py` 收敛历史量表写法，
   `TeacherFeedback.rubric_scores` 新字段（迁移 0018），表单按维度生成输入框、
   后端重新求和（不信前端总分）；没配量表的作业行为与旧版完全一致。
5. **问题备注表入口**：联系弹窗内按钮直连金山表格，新窗口打开（不做 iframe，
   未登录只显示登录墙）；新增 `POST /api/open/contact-form` 由主进程调系统浏览器，
   地址单源后端/前端一致性有契约测试钉死。
6. **从 v0.3.2（Qt 老版）借鉴 4 项并全功能落地**：
   - 首启引导卡（4 步、状态由 `/api/state` 驱动，`#onboardDialog`）
   - 番茄钟前移到首屏 + 完成提醒卡（`#focusDoneCard`，"开始 5 分钟休息/下一轮"）
   - 首屏「提交前检查」卡（`#homeReadiness`，复用 `/api/submit-readiness` 同一份数据）
   - 空状态补下一步按钮 + 提交前自评（`/api/self-check` → `report_store` 上传
     `extra.student_self_assessment` → 教师端详情可见）

### 二、发版前试用暴露的 4 个问题与修复（当天夜里）

1. **界面空响应 `127.0.0.1 未发送任何数据`**：根因是两个 StudyCheck 进程同时抢
   8765 端口、共用 WebView2 用户目录串台。新增 `storage/single_instance.py`
   （Windows named mutex 进程级互斥，进程退出自动释放），`main()` 在所有初始化前
   持锁；保留端口探活作第二道防线。测试 `tests/test_single_instance.py` 4 条。
2. **云端同步超时误报**：账号「1」云端档案约 20 MB、传输极慢（实测 120s 仅 2.7 MB），
   原 15s 一次性 `read()` 读不完即超时。`workflows/cloud_profile.py` 改流式分块读 +
   总预算（180s）+ 单块超时，新增 `CloudProfileReadTimeout`（走对症分支，不重试、
   不误报"无法连接"）。测试 `tests/test_cloud_profile_read.py` 5 条。
   **注**：20 MB 档案是测试账号脏数据，治本需服务端瘦身（接口不在本仓库）。
3. **错误文案串台**：`web_desktop_app._job_failure` 原无条件套 `write_guard.explain`
   ("写入失败 + 修复权限")，网络/超时错误被错误归类。改为按类型精确分流
   （`ConnectionError/TimeoutError/URLError/CloudProfileError` 都是 `OSError`/`ValueError`
   子类，不能用宽泛判断），网络类透传对症文案、写盘类保留原路径与修复指引。
   测试 `tests/test_job_failure_message_kind.py`。
4. **保存了作业却提交不了**（用户视频反馈）：当前课程进度里 143 个视频 `task_dir`
   全空、`homework_files` 全空（历史"本地数据清理"后遗症），但磁盘答案文件完好。
   readiness 判定 `_homework_json_candidates` 在 task_dir 空时直接 `return []` →
   判"没保存"；而面板数"已保存"看 `homework_status`（completed），两条链路口径不一
   致才出现"121 已保存 vs 0 可提交"的矛盾。`learning/day_submit_store.py` 新增
   `_course_download_dir_for_item`/`_reconstructed_task_dirs`：task_dir 空时按课程下载
   目录 + `DayNN/VideoNNN_*` 前缀重建任务目录（只认真实存在目录、不造路径），
   `_course_for_markdown` 返回前调 `_annotate_items_for_homework_lookup` 补溯源字段
   （只补空字段、不回写 progress）。测试 `tests/test_homework_lookup_missing_task_dir.py` 4 条。
   **真实数据验证**：day01 从 submitted=0/ready=False → submitted=1/ready=True。

### 三、验证与测试

- 客户端全量：**255 passed**；播放链路：**13 passed**；门禁 6 项全绿；后端/联调见分项记录。
- 知识库驱动回归：新增 `tests/test_kb_reflection_regression.py`（15 条历史坑/反思回访，
  守 PIT-032~039 + 假绿/契约单边/日期敏感等），`tests/test_historical_pitfalls.py` 等。
- 变异测试（证明非假绿）：圆角归零/去 pomodoro 戳/重建函数 return [] → 对应用户变红，
  恢复后转绿。
- 前端契约：`tests/test_v016_student_facing_flows.py`；资源戳 `test_v072_frontend_assets.py`。
- 知识库提交：`cb4edf4`（反思层+PIT-037/038/039）→ `520d0b0`（基线 235）→ 后续基线 255。

### 四、已知未处理（与本次发版无关）

- Codex_V11 课程 task_config 因"课程册解析器已升级"失效，`get_learning_course(sync=True)`
  报 ValueError 需重新导入——用户要用那门课需单独重导。
- 云端 20 MB 档案需服务端瘦身才能秒同步；客户端已保证不误报、不挂死、提示清晰。

### 五、产物

- `StudyCheckSetup-v0.12.0.exe`（安装包）
- `StudyCheck-v0.12.0-portable.zip`（热更新便携包，含 `system/StudyCheck.exe`）
- 均在 `源码工作区/v0714-independent-20261024/release安装包/`
- 安装包 166,386,002 B / SHA256 `689d074d355556683e68f80474ab8fc3a275e1d87b44d8aeb09fbe0a049ed8a7`
- 便携包 178,802,559 B / SHA256 `efbadb1c3d0f75ca5e0225252c612e8c51f012e80a78516a736a1316c24525b9`
- 构建于 2026-11-20 23:04；包内核验：v016 戳 + 引导/就绪卡/番茄完成卡 + 三个 task_dir 修复函数 + CloudProfileReadTimeout 全在。详见 `RELEASE_NOTES_v0.12.0.md`
