## 2026-11-20 下午 — Codex 状态栏 / 更新大提醒 / 跨路径数据接入（0.12.0）

### 一、Codex 自查状态写成四种，顶栏能直接看到

学生原话：「把 codex 自查的状态写明确一点」「搞一条 ui 设计相同的，在顶端的状态栏」。

改前 `_codex_status()` 只判「命令路径找不找得到」，三种完全不同的处境被压成一句
「已检测到本地 Codex」：能用、装了一半起不来、检测本身出错，界面上长得一样。
学生按这句话去点「一键修复」，直到最后一档兜底才发现跑不通，只能看到一句
「请检查是否已登录、额度是否用尽」—— 排查方向全错。

现在复用 `codex_setup.check_cli()`（会真的执行 `codex --version`）的细分结论：

| 状态 | 含义 | 界面怎么做 |
|---|---|---|
| `ready` | 命令可用 | 绿点「Codex 可用」 |
| `missing` | 没装（含 Node 缺失） | 琥珀「Codex 未安装」 |
| `launch_failed` | 装了起不来（半装 / PATH 里不可执行） | 红「Codex 起不来」 |
| `probe_error` | 检测本身出错，**无法判断**，不是没装 | 红「Codex 检测出错」 |

- `scan()["summary"]` 新增 `codex_state` / `codex_label` / `codex_detail`
- 新增 `GET /api/codex/status`（只读，60 秒进程内缓存；`?refresh=1` 强制重探）
- 顶部 `.top-actions` 加一条 `.sync-pill.codex-pill`，与「最近同步」同款玻璃底、
  同款圆角，只换指示灯颜色；点一下重新检测，修完 Codex 后自动刷新
- 体检面板那句「已检测到本地 Codex」也换掉：只有真有 Codex 才修得了的项时
  才提 Codex 状态，否则是噪音
- `repair()` 的兜底结论按状态分支：不再把「装了起不来」说成「没有找到 CLI」

### 二、软件更新弹一个大提醒

改前只有原生 `window.confirm` 的一行字，学生看不出「更新了什么、点完会怎样」。

新增 `#updateDialog`（与 confirmDialog 同一套 dialog 骨架，620px 宽）：

- 版本对比条：`当前 v0.11.3 → 新 v0.12.0` + 状态徽标（可更新 / 已下载）
- 更新日志区（可滚动，最长 260px）
- 说明这一版会怎样生效：已预热完成时说「关掉再打开就是新版本，进度不受影响」
- 「稍后提醒」只压 24 小时，不永久静音（安全修复必须还能再弹）

两处触发：点「检查更新」发现新版本；启动时后台自动更新已到 `ready`。

### 三、跨路径 / 跨机器：换盘、换用户名都能把数据接进来

用户原话：「这个版本更新要向前兼容，不论哪个版本更新都能数据接入进去」；
随后补充现场：「C 盘装不下，我把 md 换到 D 盘，点选择学习任务导入 D 盘那份，
它就显示我的原文件不在原位置」。

三个独立缺口，现在都补上：

**1) 旧机器绝对路径（`storage/path_context.py`）**

课程记录里存的是 `C:\Users\Lenovo\AppData\Local\StudyCheck\user_data\imports\xxx.md`，
当前用户不是 `Lenovo`，`is_file()` 永远为假。新增 `remap_foreign_user_data()`：
只认路径结构里的 `StudyCheck/user_data` 相邻两段，后面的部分按子目录归位；
原路径能读到就不动（学生可能真装了两份）。

**2) 换盘重新导入（`workflows/import_md.py`）**

同一份内容从 D 盘导入后，旧记录仍指着 C 盘。新增
`repoint_same_content_courses()`：内容哈希（`content_key`）相同才改，
旧文件仍存在就不动 —— 绝不按文件名猜，两门课可能同名。

**3) 源文件按名字兜底（`locate_markdown`）**

导入时会把 md 复制成 `<原名>-<内容哈希前10位>.md`，重新导入后缀会变。
新增 `_strip_import_suffix` + `locate_imported_markdown()`：先精确匹配，
再按「去掉后缀后同名」，**同名多份不猜**（认错会把别人的答案读进来）。

三处调用方统一走 `path_context.locate_markdown()`：体检（`self_repair`）、
状态快照（`state.py`）、课程视图（`course_view.py`）。以前各写一套，
会出现「体检说能找到、界面说文件丢了」。

### 四、半截视频文件也算「没下载完」

廖奕桢原话：「视频一直下载不完全，视频点不进去」。

`is_non_empty_media_file()` 从「`>0` 字节」改为「`>=32 KB`」：断网留下的
4 KB mp4 大小非零，旧判据当成已下载 → 永远不重下 → 点开黑屏。
32 KB 是保守下限（十几秒 480p 也有几百 KB，32 KB 连 moov 头都放不下）。

体检项 `unplayable_media` 文案同步区分「0 字节空壳」与「只有 N KB，没下载完」。

### 五、题号变了，答案不能「明明填了却说没有」

方梓霖原话：「答案填写完成，自查不通过说视频缺少答案」。

根因：课程重新解析后 `homework_fields[].key` 会变，而保存作业时
`answers = {field["key"]: existing[field["key"]] for field in fields}` 只保当前
key —— 学生再点一次保存，之前填的答案被静默丢弃；附件更直接：
`_normalize_attachments(..., fields)` 把不在当前 key 里的附件整批过滤掉。

- `save_video_homework()`：保留所有旧 key 的答案与附件（不再丢），
  但「空作业」校验仍只看当前字段
- `_homework_sections()`：对不上号的答案原样附在材料末尾，并明确写
  「不得据此判定「缺少答案」」—— 判分方不再两眼一抹黑

### 六、测试

- 新增 `03_前端/tests/test_cross_version_data.py`（11 条）：跨用户名路径重映射、
  本机路径不被误改、下载目录同样重映射、按名兜底、同名不猜、体检不报源文件缺失、
  换盘后记录跟着搬、旧文件仍在不动、首页恢复任务、历史答案可见、当前答案优先
- `test_self_repair_and_version_takeover.py` +6：Codex 四态（ready / missing /
  launch_failed / probe_error）、summary 带状态、半截文件也算坏
- 回归：客户端 **209 passed / 10.96s**、联调全量 **995 passed / 8 skipped**
  （唯一 1 failed 为 `test_v072_frontend_assets` 的缓存戳断言，属发版时统一版本号
  的维护项，与业务逻辑无关）

### 七、界面布局重排（不改配色，只重排信息层级）

学生要求：「把 UI 布局变得更合理一些，但是依旧是要全功能实现才能改」
「ui 不改配色和设计，改布局」。

全部改动收在 `body.layout-v13` 作用域里，老规则一条没删 —— 出问题把这个
class 去掉就能整体回退。

- **首页顺序**：当前任务 + 关键指标并排 → 智能任务中心 → 学习流程 →
  两列（课程清单 | 三层状态 + 最近动态）→ 番茄钟。
  番茄钟原本占首屏最大版面，实际是辅助功能，现在退到首页末尾，完整可用。
- **顶栏**：拆成「标题区 / 状态区 / 更多」。`同步云端`、两条状态 pill、
  教师反馈岛留在明面；`体检修复`、`检查更新`、`切换主题`、`全屏` 收进
  `<details class="topbar-more">` 抽屉（纯 CSS，不加 JS）。
- **侧栏**：学习罗盘与学习日历包进 `<details data-fold>`，罗盘默认收起、
  日历默认展开；主导航仍是 6 项，一个没少。
- **缓存戳**：16 处本地资源统一 `20261120-v013`，同步
  `tests/test_v072_frontend_assets.py` 的 `RELEASE_STAMP`。
  此前只 bump 了 styles.css，会出现「新布局配旧脚本」的混版。
- 回归：**996 passed / 8 skipped**（联调）、**209 passed**（客户端）、门禁 6 项全过；
  `index.html` 的 id 集合 201 → 212（新增均为 Codex/更新弹窗），**丢失 0**。

### 八、版本行「联系管理员」入口（内嵌二维码）

学生要求：「在版本里增加一个联系方式，遇到困难连线管理员，嵌套我的二维码」。

- **两个入口，同一个弹窗**：页脚版本行右侧新增胶囊按钮
  「✆ 遇到困难？联系管理员」；顶栏「更多」抽屉里再加一个「联系管理员」。
  点哪个都打开 `#contactDialog`（`<dialog>` + `showModal()`，ESC 可关）。
- **二维码内嵌为本地资源**：`assets/admin-wechat-qr.png`
  （从 888×1131 截图裁出二维码本体 600×600，留 60px 静区，
  转单色 480×480，**3.8 KB**）。离线安装包、断网环境同样能扫，
  不依赖任何外链。底色固定 `#fff` 不跟主题变暗——反色二维码部分手机扫不出。
- **版本号自动带入**：弹窗内「当前版本」直接读页脚 `#appVersion` 的文本，
  不额外请求接口，也不动 `app.js` 的状态机（逻辑写在 index.html 末尾的
  内联脚本里，与顶栏「更多」抽屉同一处）。
- **弹窗内容**：管理员昵称/地区、加好友备注话术、四条报障提示
  （卡在哪一步 / 带截图 / 说第几条 / 换电脑带新旧版本号）。
- **缓存戳**：`styles.css` 变了，按整组换戳约定从 `20261120-v013`
  升到 `20261120-v014`（16 处），`test_v072_frontend_assets.RELEASE_STAMP` 同步。
  不换戳的话运行中的客户端会继续用缓存旧样式，新弹窗没有版式。
- 回归：读界面的 7 个测试文件 **64 passed**；id 集合 212 → 215（新增
  `contactDialog` / `contactVersion` / `contactAdminButton`），**丢失 0**；
  HTML 标签闭合校验无错；内联脚本 `new Function` 编译通过。

### 九、批改：评分量表真正参与打分（分项打分 + 自动汇总）

学生要求：「先处理落实」。上一轮对标调研发现的最大落差是——量表数据一直
在库里，却从来没被用来打分。

**改前**：`TeacherFeedbackForm` 只有 `decision / teacher_score / ai_weight_percent / comment`，
`teacher_score` 是一个 0–100 的总分。作业里的 `rubric` 是教师手填的自由 JSON，
除了 `md_library` 校验「分项之和 = 题分」时读过一次，平时没有任何入口。

**改后**：
- `dashboard/rubric.py`（新）：把各种历史写法收敛成同一形状，**不碰旧数据**。
  兼容 `{"items":[...]}` / `{"dimensions":[...]}` / 裸数组 / `{"准确性":40}` 映射；
  条目名取 `name/title/point/label`，分值取 `max_score/score/points/weight`。
  认不出来就返回空列表，调用方回退「只打总分」——**绝不让格式不认识卡死打分**。
- `TeacherFeedback.rubric_scores`（新字段，JSON）：存
  `[{"name","score","max_score"}]`，迁移 `0018`。
- `TeacherFeedbackForm(rubric_items=...)`：按维度生成 `rubric_score_<i>` 输入框，
  `teacher_score` 变成只读的「分项合计」，**后端重新求和**（不信任前端 POST 的总分）；
  单维度超满分、或合计超 100 都会拦下并提示具体维度名。
- `submission_detail.html`：量表区渲染各维度输入 + 前端实时汇总（只影响显示，
  最终以后端计算为准）；历史反馈逐条显示「分项得分：准确性 32/40 · 完整性 18/20」。
- 教师录入处（`teacher_wizard.html` / `teacher_assignments.html`）补格式说明与
  placeholder，否则教师不知道怎么写，功能等于没启用。
- 没配量表的作业：**行为与旧版完全一致**（仍只打总分），已用测试锁住。

### 十、联系弹窗内嵌「问题备注表」

学生要求：「学习平台备注，请有相关问题填表备注，我们方便统一处理」。

- 弹窗内二维码上方新增「问题备注表 · 统一处理」卡片，按钮直连
  `https://365.kdocs.cn/l/csBzPcokknSs`，`target="_blank" rel="noopener noreferrer"`。
- **不做 iframe 嵌套**：该链接是金山文档的共享表格（Sheet1），未登录只有「立即登录」
  提示，iframe 里会显示登录墙、点了也没法填；新窗口打开才能正常登录并写入。
- 页脚胶囊按钮文案改为「有问题？填表备注」，先引导填表，加不上微信再扫码。
- 按钮配色跟随本主题口径（玻璃底 + 深色字），**没有用 `var(--accent)` 做底色**：
  默认「粉百合」主题的 accent 是 `#e0d0d8`，配白字完全看不清——这是踩过的坑。
- **打开方式走主进程**：客户端是 pywebview/WebView2 窗口时，`target="_blank"`
  不一定能开出新窗口。新增 `POST /api/open/contact-form`（写死地址、不收前端传参），
  由 `actions.open_contact_form()` 调系统默认浏览器；接口不通时前端再退回
  `window.open`，网页版也能用。
- 地址**单源**：后端 `actions.CONTACT_FORM_URL` 与 `index.html` 的 `href` 必须一致，
  已加契约测试钉死（`test_http_route_contract` 新增 3 条：路由已在 `do_POST` 注册、
  排在兜底 404 之前、两处地址相同）。
