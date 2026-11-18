# StudyCheck v0.3.2 逆向对比报告

- 分析对象：`StudyCheckSetup-v0.3.2.exe`（微信收到的文件，SHA256 记录见第 8 节）
- 分析方式：静默安装到隔离目录 `D:\ToolData\_sc032`（`$env:LOCALAPPDATA` 重定向）→ 取载荷 → 读 PYZ code object → 分析完静默卸载、还原本机
- 分析时间：2026-11-15
- 我方基准：`v0714-independent-20261024/03_前端`，版本 0.11.2（安装包 0.11.1）

---

## 0. 结论先行（三句话）

1. **0.3.2 不是外部竞品，是同源分支。** 同一个 Inno AppId、同一套安装布局、`services/codex_result_parser.py` / `services/codex_cli_runtime.py` / `system/rules/` / `system/schemas/` 模块名逐个重合。所以「逆向」实为**看自己另一条分支走到了哪**，抄得毫无心理负担。

2. **他们的领先集中在「AI 输出怎么呈现给学生」和「系统文件怎么自证」两块**，尤其：AI 输出硬上限、复读去重、反馈写作规范、系统文件全量清单、多入口更新查询、更新后启动自证。

3. **我们领先的是「坏了怎么救」与「包怎么验」**：9 项体检 + 三档修复（auto/codex/manual）+ 多版本共存 + 两次失败自动回滚 + 更新包强制 SHA-256/大小双校验/断点续传，0.3.2 里体检与修复**完全没有对应物**（他们只有一个只读诊断报告，并明确写着「未自动修复」）。

4. **量化（第 10 节）**：12 个共有能力维度按判据计分，**他们 79.0% / 我们 55.9%**（等权）；加权后 79.0% / 54.8%；换四种口径差值稳定在 23–36 个百分点，**无一种口径翻盘**。但归因很重要：**他们净领先的 18.8 分里有 12.5 分（66%）集中在三个「AI 输出怎么呈现给学生」维度**——也就是学生每次都要看的那一层，而这层补齐不到 200 行代码。

> 一句话取舍：**把他们的「事前防」搬过来，保住我们的「事后救」。**

---

## 1. 同源判定证据

| 证据 | 0.3.2 | 0.11.2（我方） | 判定 |
|---|---|---|---|
| Inno AppId | `{B9E20C6C-1D87-4D9A-8D8B-6C5892C1D2A0}` | 同 | 同一产品身份，装一个会顶掉另一个 |
| DefaultDirName | `{reg:HKCU\Software\StudyCheck,InstallDir\|{localappdata}\StudyCheck}` | 同 | 同一套模板 |
| 主程序路径 | `{app}\system\StudyCheck.exe` | 同 | 同 |
| 安装器版本 | Inno 6.7.0 | Inno 6.7.3 | 同代 |
| 模块名重合 | `services/codex_result_parser` `services/codex_cli_runtime` `services/codex_input_index` `storage/_build_version` `workflows/update_check` | 全有 | 同源 |
| 外置契约 | `system/schemas/` 3 份 + `system/rules/` 2 份 | `system/schemas/` 4 份 + `system/rules/` 2 份 | 同源同设计 |

**附带风险（实操结论）**：两个分支共用 AppId，装 0.3.2 会**改写** `HKCU\...\Uninstall\{B9E20C6C-...}_is1` 并把它指向自己的目录。本次分析就发生了，已用备份还原。以后任何交叉安装实验，必须先备份这个键。

---

## 2. 可直接拿来用的（按性价比排序）

### 2.1 【最高】AI 输出硬上限：schema 与解析器双端对齐

**他们怎么做**（`system/schemas/codex_review_result.schema.json` 原文特征）：

```json
"additionalProperties": false
"summary": { "type": "string", "maxLength": 150 }
"issues":  { "type": "array", "maxItems": 3 }
```

并且 schema 里带 `$comment`，明确写着「上限与 `debug/services/codex_result_parser.py` 的 `REVIEW_LIST_LIMITS` 保持一致」——**契约和代码互相指认，改一个必须改另一个**。

解析器侧不只是截断，而是一整套降噪：
- `_squash_repeated_sentences`：「模型跑飞时会把同一句话写好几遍（尤其评分理由），学生看到的字数翻几倍，信息量却没变。这里只做『完全相同就只留第一遍』，**不合并近义句——改写语义是模型的事，程序不该猜**。」
- `_coarse_text`：「压平换行、去掉重复句子，超长时**尽量在句末截断（别把话砍半句）**。」
- `_coarse_list`：「去空、去重、限长、限条数；**保留模型给出的先后顺序（前面的更重要）**。」

**我们现状**：`system/schemas/codex_review_result.schema.json` 有 `additionalProperties: false`，但 `summary` **无 `maxLength`**，`issues`/`suggestions`/`evidence`/`warnings` **全部无 `maxItems`**。`services/codex_result_parser.py`（427 行）里**没有任何长度/条数上限常量**（grep `LIMIT|MAX_|[:3]|[:40]|[:150]` 零命中）。

**拿走什么**：
1. 四个 schema 补齐 `maxLength` / `maxItems`；
2. 在 parser 里加 `REVIEW_LIST_LIMITS` 常量并在 schema `$comment` 里互相指认；
3. 移植 `_squash_repeated_sentences`（这一条独力解决「AI 复读机」观感）；
4. 截断走「优先句末」，不要硬切半句。

**为什么最高**：这是纯新增、不动现有逻辑、效果立刻可见，且能挡住模型跑飞时学生看到几千字的场面。

---

### 2.2 【最高】反馈写作规范：`student_check.md` 补一节「反馈怎么写」

**他们怎么做**：`system/rules/student_check.md`（4,411 B）在 12 条检查项之后，有独立一段约束「怎么说话」：

- 截图 / 附件**一律选填**，不能因为没交截图判不合格
- **多次修改不算问题**
- **不暗示作弊**
- **不逐题复述**（这一条最关键）
- 每类问题**最多 3 条**
- 每条**不超过 40 字**

**我们现状**：`system/rules/student_check.md` 只有 38 行 / 3,402 B，且开头就是占位话术——「请把老师 PDF 中"学生自查""提交前检查""交付任务"的要求整理到这里」，正文是 6 条通用检查项。关键词自检结果：

```
逐题  0    复述  0    作弊  0    选填  0    多次修改  0
```

**也就是说：「不逐题复述」「不暗示作弊」「截图选填」「多次修改不算问题」这四条边界，我们一条都没有。**

**拿走什么**：整段搬「反馈怎么写」，并按我们的提交形态改写（我们是 web 端提交，截图场景比他们桌面端更少，反而更该强调选填）。顺带把我们那 6 条模板补到 12 条量级。

**为什么值得**：这几条不是格式洁癖，是**学生心理安全**问题——暗示作弊、逐题点名复述，都是真实投诉来源。

---

### 2.3 【高】系统文件全量清单：`bundle_manifest.py`

**他们怎么做**：`installer/bundle_manifest.py`，模块 docstring 一句话说清定位——**「Complete system-file inventory, shared by packaging and the updater.」**（打包和更新器共用同一份清单）。实现要点：

- `validate_manifest`：强制 `layout == "onedir-internal"`、版本号必须匹配 `\d+(?:\.\d+){1,3}`、sha256 必须匹配 `[0-9a-f]{64}`、拒绝重复路径与递归包含、**文件数上限 100000**
- `inventory`：打包时生成，明确**「System bundles cannot contain links」**——拒绝 junction/symlink（防目录穿越与循环）
- `verify_manifest`：更新器侧逐文件比 size + sha256，失败信息「System file is missing or damaged: 」
- `write_manifest`：**同时写两份**，`bundle-manifest.json`（给程序读）+ `bundle-manifest.tsv`（给人/脚本看，utf-8-sig 带 BOM，首列 `StudyCheck\t`）
- CLI 入口：`--system-dir --version`

实测他们产物：`bundle-manifest.json` 592,451 B / `.tsv` 3,024 行。

**我们现状**：`installer/` 下只有 `StudyCheck.iss` + 图标 + 语言文件，**无 `bundle_manifest.py`**。我们有 `tools/verify_version.py`（跑出「通过，有警告」），但那是版本号校验，不是**逐文件完整性**校验。

**拿走什么**：整个 `bundle_manifest.py` 可以近乎原样移植（它只依赖 hashlib/json/pathlib）。收益：
- 打包时能自证「这 3000 个文件就是这次要发的全部」；
- 更新后能自证「装完的文件一个没坏」；
- `.tsv` 版本让运维不用写代码就能 diff 两个版本差了什么。

**注意**：他们绑定 `layout == "onedir-internal"`（他们是 `--onedir`），我们是 `--onefile`，`layout` 枚举需要扩展（如 `onefile`），或者干脆只对 `system/` 子目录做清单、不管 onefile 打包。

---

### 2.4 ~~【高】更新包必须验 SHA-256~~ —— **本条已撤回，判断错误**

> **撤回说明（2026-11-15 复核）**：初版报告称「我们更新包零校验」，依据是 `update/version_manager.py` 里 grep `sha256|hashlib` 零命中。**这是错的**——更新逻辑不在 `version_manager.py`（那个模块只管多版本切换与回滚），而在 `workflows/update_check.py` + `desktop/update_controller.py`。
>
> 实测我方**已有且有强制校验**：
> - `workflows/update_check.py:127` —— `download_url` 存在但 sha256 不是 64 位 hex 时**直接抛错**（`Update manifest has an invalid SHA-256 checksum.`）
> - `desktop/update_controller.py:191-194` —— 下载完 `_sha256_file()` 比对，不一致**删除临时文件并抛错**
> - `:195-197` —— 再比 `file_size_bytes`，不一致同样删包
> - `:209-226` —— **断点续传**（`Range: bytes={existing}-` + 206 判定）、512 MiB 安全上限
> - `:185-206` —— 主源/备用源轮询，逐个源聚合错误
> - `update_check.py:96-102` —— 更新检查走**空 ProxyHandler 直连**，避免学生机本地代理（如 127.0.0.1:7897）不通导致查不到清单
>
> 对比 0.3.2 的 `_download_verified`：他们有「缺 digest 拒绝下载」「校验通过无需重复下载」，**但没有断点续传、没有 `file_size` 二次校验、没有代理直连处理**。**这一项我方实际略优。**
>
> **真正该拿的是下面的多入口发现与增量补丁**，不是校验。

### 2.4b 【高】更新发现的多入口冗余（这个我们确实只有一条路）

**他们怎么做**（`services/app_update_service.py`）：

| 入口 | 用途 | 特点 |
|---|---|---|
| GitHub API | 主 | 结构化，但有 60 次/小时限流 |
| 更新接口镜像 | 备 1 | 限流时换 |
| `releases/latest` 网页 | 备 2 | `_release_from_page` docstring：「从 releases/latest 网页和资产片段读取发布信息（**不占 API 额度**）」 |
| `releases.atom` | 备 3 | docstring：「没有资产列表，但**能可靠拿到最新正式版本号和更新说明**」 |

失败分类是真分类，不是一把抓：
- `_http_error`：「404 是发布信息问题，限流和 5xx 换下一个入口」
- `_network_reason`：「把网络异常翻成用户能看懂的一句话」
- `_ReleaseSourceError`：「这个更新查询入口暂时不可用，可以换下一个入口；**不代表发布信息本身有问题**」

**我们现状**：`workflows/update_check.py:76` `resolve_manifest_url()` 只有**单一入口**（`config.update_manifest_url`，缺省回落到 `DEFAULT_UPDATE_MANIFEST_URL`）。下载侧有主/备两源，但**「去哪问版本」只有一条路**——那条路挂了，学生就永远看不到更新。

**拿走什么**：把「查版本」做成有序入口列表 + 每入口独立解析 + 失败原因分类。不需要像他们做 4 个，**2 个就够**（我们的 manifest + GitHub releases atom 兜底）。

### 2.4c 【中高】增量补丁：`--onefile` 下做不到，但差额分发可以做

**他们怎么做**：`patch-v{from}-to{to}.zip`，内含 `pkg.json`（声明 `from`/`to`）+ `base-manifest.json` + `target-manifest.json` + `files/`。三条硬拒绝：
- `_verify_patch_package`：「补丁必须声明『从哪个版本到哪个版本』，**对不上就不许动安装目录**」
- 「增量更新包的起始版本与当前版本不一致，请改用完整安装包」
- `patch_usable`：「补丁只对已安装版本有意义，且必须明显小于完整包才值得走这条路」

还有一条很聪明的降级：`patch_blocked()` —— 「**上一次同一个版本应用补丁失败过，就不再重试补丁，直接用完整安装包**」。

**我们现状**：无补丁机制。但我们有 `portable.zip` 热更新通道（`UpdateManifest.portable_urls()` + `hot_update_ready`：「有它就能『下载→解压→自检→下次启动生效』，不用跑安装向导」）——158 MB 整包替换。

**谁更好**：整包热更新 vs 增量补丁。他们省流量，我们省一次安装向导。**我们 `--onefile` 打包方式让细粒度增量不现实**（每次都是新 exe），所以这条不该硬追，但 `patch_blocked` 那个「**失败过就不再试**」的降级思路可以套到我们的 portable 通道上。

**他们怎么做**：`services/app_update_service.py`，docstring——**「Read official GitHub Releases and stage a verified Windows installer.」**

- `_download_verified`：「按『镜像优先、原链兜底』把文件下到 updates 目录并**校验 SHA-256**」
- **缺 digest 就拒绝下载**：`'缺少有效 SHA-256，已停止下载。'`
- 已下过且校验通过的：`'校验通过，无需重复下载。'`（断点续传友好）
- 文件名白名单正则：`StudyCheckSetup-v\d+(?:\.\d+){1,3}\.exe`
- 下载中校验 `Content-Length`，超限即停

**我们现状**：`update/version_manager.py`（678 行）grep `sha256|hashlib` → **0 命中**。grep `github|releases.atom|mirror|镜像` → **0 命中**。

我们有 `VersionManagerError` / `InvalidVersionError` / `VersionNotFoundError` / `NothingToRollbackError`，有 `activate` / `mark_bad` / `rollback` / `startup_plan` / `consume_start_marker` / `detect_base_from_exe`——**但完全没有「更新包从哪来、是不是真的」这一层**。这一层在 0.3.2 里是 `app_update_service`。

**拿走什么**：**至少把 SHA-256 校验补上**。这是安全底线，不是体验优化——现在任何人替换掉 `updates\` 里的安装包，我们都会照装。多入口/镜像/增量可以后置，但「缺 digest 拒绝下载」必须马上有。

---

### 2.5 【中高】更新的「自证成功」：不是数失败次数，是新版本证明自己健康

**他们怎么做**（`app_update_service`）：

```python
def confirm_healthy_startup():
    """Only the running new application can confirm an update as successful."""
```

流程：
1. `launch_installer` 只返回 `True` 时才让旧进程退出（docstring：`Return True only when the installed student app should exit for replacement.`）
2. 写 `run_update.ps1`（utf-8-sig），`phase = "waiting"`
3. 新版本启动 → `confirm_healthy_startup` 比对清单与版本 → 写 `phase = "succeeded"` 或 `"verification_failed"`
4. 下次启动 `installation_status()` 读结果，docstring：**「Read next-start recovery status; do not execute or trust cached executable paths.」**（不信任缓存的可执行路径——这条很清醒）
5. 四态：`waiting` / `applied` / `succeeded` / `failed`

**我们现状**：`startup_plan` 走的是**失败计数**路线——首次接管 → 失败一次 retry（`fail_count=1`）→ 失败两次 rollback（`rolled_back_from=0.11.1`）。已验证闭环可用，且 `user_data` 零触碰。

**谁更好**：**这两个不是一回事，都要有。**
- 我们的强项：真回滚（把指针切回 0.9.11.2 并确认可执行）；
- 他们的强项：**「装完能开」不等于「装完没问题」**——清单校验、版本比对才叫完成。我们缺这一步：只要进程起来了就算成功，哪怕文件坏了一半。

**拿走什么**：在 `record_start_result(ok=True)` 之前插入一次 `verify_manifest(system_dir)`，清单不过就按失败处理（走到我们的 rollback 分支）。**这是「我们的回滚 + 他们的自证」最有价值的组合点。**

---

### 2.6 【中】路径解析的「同一操作内复用」约定（路径集中我们已有）

> **更正（复核）**：初版报告称「我们路径解析散在各处」，**不准确**。我方 `storage/path_context.py` 有 197 行，`workflows/update_check.py:8` 就是 `from storage import path_context`，`PACKAGE_DIR` / `USER_DATA_DIR` 等已集中。且我们另有 `storage/file_lock.py`、`storage/write_guard.py`、`learning/legacy_migration.py`。

真正值得看的是他们 `path_context` 里的**两条约定**：

- `runtime_path_batch()`：**「Reuse legacy root resolution within one operation, never across refreshes.」** —— 同一次操作内复用「旧根解析」结果，但**绝不跨刷新复用**。这句话精确描述了一类隐蔽 bug：长会话里缓存了启动时的路径，用户迁移目录后仍往旧地方写。
- `_legacy_runtime_roots()`：显式维护「历史根目录」列表，而不是靠运行时猜。

另有一条安全注释值得抄：`'Owner is a portal/user digest; never expose identifiers in filenames.'` —— 文件名里绝不出现身份标识。

**我们现状**：有 `path_context` 和 `legacy_migration`，但**没有「同一次操作内 batch 复用」这个概念**。而我们的 P0 根因 D（`detect_base_from_exe` 返回 `None` → 回退 `%LOCALAPPDATA%` 指针 → `startup_plan` 误判 handoff）恰恰是从**最不可靠的信息**（exe 位置）去推**最需要可靠的东西**（数据根）。

**拿走什么**：不是抄文件——是抄「**路径解析必须有一次操作的生命周期**」这个约束。它比「从 exe 反推」这种猜法可靠得多。

---

### 2.7 【中】诊断报告：只读 + 脱敏白名单 + 绝不自动修

**他们怎么做**：`services/diagnostics.py`，docstring——**「Diagnostic allowlist: never export credentials, paths or free-form student content.」**

- sqlite 以 `?mode=ro` 打开 + `PRAGMA quick_check(1)`，**不写库**
- 失败文案：「完整性检查未通过，请保留原数据并从备份核对；**未自动修复**。」
- 报告正文明确声明：「仅含技术状态；不包含身份、令牌、Cookie、服务器地址、绝对路径、作业正文、AI 原始输出、教师评语或日志原文。」
- 导出用独占创建（`'x'` 模式）：**「preserve existing files; save exactly the previewed snapshot」**——防止悄悄覆盖
- 「报告不自动上传；请预览后自行决定是否分享。」

**我们现状**：我们有 `self_check_orphan` 体检项和 `repair-backups` 目录，但**没有「可安全外发的脱敏报告」这个产物**。学生报障时我们只能要日志/要截图。

**拿走什么**：加一个「导出诊断报告」按钮，产出脱敏 md。这条对我们特别值——我们现在支持成本很高，每次都靠人工要信息。

**注意一个立场差异**：他们「不自动修复」，我们「三档自动修」。**这不是谁对谁错**：他们是桌面端激进修改风险高，我们有备份 + 回滚才敢修。保留我们的主张，但**借用他们的脱敏报告**。

---

### 2.8 【中】并发控制三层：简单到可以直接抄

**他们怎么做**：`control/` 三个文件，每个都很小（从 code object 看，`rate_limiter` 只有 4 个名字）：

- `RateLimiter(max_per_second=2)` → `acquire()`
- `RetryHandler(max_retries=2)` → `execute_with_retry(func)`，日志 `'Attempt %d failed: %s, retrying in %ds...'`
- `QueueManager(max_workers)` → `process_tasks` / `download_batch`，`asyncio.gather(return_exceptions=True)`

**我们现状**：无 `control/` 目录。抖音下载、视频下载的并发/限速/重试是散在各处的。

**拿走什么**：这三个类加起来不到 100 行，**原样移植成本几乎为零**，收益是「所有外部 IO 都有统一的限速与重试行为」。限速默认 2 QPS 这个数也值得抄——学生端批量下载时对目标站点的礼貌值。

---

### 2.9 【中】纯逻辑与 UI 框架解耦（这条是方法论，不是代码）

**他们怎么做**：`learning/task_state.py` 的模块 docstring 是一段完整的重构自述：

> 原先这些函数住在 `desktop/task_center.py` 里，但那个模块顶层 import 了 tkinter，导致任何非 Tk 的界面（例如 Qt 试点）都无法复用同一套口径。这里把纯逻辑拆出来，`desktop/task_center.py` 反过来从本模块导入，Tk 与 Qt 两条界面因此共用同一份阶段推导与统计。
> 本模块不导入 tkinter，也不持有任何控件引用——只做「给定状态 -> 输出结论」。

而且同一文件里，`snapshot()` 的 docstring 直接回应了我们踩的「口径分叉」坑：

> 任务卡按**当前学习日**算（提交本来就是按学习日走的），右栏「学习进度」按**整个课程**算，**两者口径不同但都能从本地状态直接得出**。

看，他们**没有消灭两个口径，而是把「为什么是两个」写进 docstring**。我们的「完成判定口径分叉」（结构性错位 C）本质一样，处理方式值得学：先承认，再写清，别硬统一。

同一文件里还有个 `download_hint()` 的 docstring，读起来就是我们 1200 秒那个 bug 的镜像：

> 原先不管下了几个都写「还没下载完整」，学生看到 16 个任务里已经下好 7 个，也不知道能不能先看——只能干等。这里只要有一个下完，就改成说清楚「已下载 X/Y 个，双击即可先看」。

**这条不用改代码，改的是习惯**：把「为什么这么算」写进 docstring，比写在提交信息里管用——因为下一个人一定会打开这个文件。

---

## 3. 他们做得比我们好的（结构性，5 条）

| # | 他们的做法 | 我们的现状 | 差距性质 |
|---|---|---|---|
| 1 | 查版本有 **4 个入口**（API / 镜像 / releases 网页 / atom），并对 404 与限流分类处理 | 只有 1 个 manifest 入口（下载侧有主备 2 源）。**校验侧我们还略强**：sha256 强制 + 大小二次校验 + 断点续传 + 512 MiB 上限 + 代理直连 | **冗余度不足一层** |
| 2 | 打包与更新共享同一份文件清单（`bundle_manifest`） | 打包靠 `.iss` 显式列表，更新靠版本号 | **无单一事实来源** |
| 3 | AI 输出在上限上被三重约束：schema `maxLength/maxItems` + 解析器 `REVIEW_LIST_LIMITS` + 规则里「每条 40 字/最多 3 条」 | 三重全无 | **完全缺失** |
| 4 | 多 AI provider 抽象（`local_ai_store.PROVIDERS` 覆盖 `@openai/codex`、`@anthropic-ai/claude-code`、`@qwen-code/qwen-code`、`OpenCode`），每个 provider 有 `runner`/`commands`/`headless`/`login`/`model_flag`/`docs`/`install`/`package` 八个字段描述 | 只有 codex 一条硬路径 | **抽象层级差一级** |
| 5 | Node.js 环境由软件自己负责：`_install_node` 从 nodejs.org 官方 `releases.json` 拉 LTS、按架构挑包、`_download` 校验**重定向必须仍在 `https://nodejs.org/`**（防投毒）、5 分钟超时、大小上限 | 我们 `check_node_available` 只**检测**并提示用户装，不代劳 | **体验断层** |

第 5 条特别值得说：他们的 `_download` 里那句 `'Node.js 下载被重定向到非官方来源。'` 是一个很小的判断，但挡住的是「自动安装被中间人替换成木马」这类事故。**我们只要做自动下载，就必须有这一句。**

---

## 4. 我们比他们强的（不要退让，5 条）

| # | 我们的做法 | 0.3.2 有没有 | 说明 |
|---|---|---|---|
| 1 | `learning/self_repair.py` 949 行 / 43 KB：9 项体检 + 三档修复（`auto` → `codex` → `manual`）+ `LEGACY_FALLBACK_SECONDS` | **完全没有**。他们只有 `diagnostics`（只读报告），且明写「未自动修复」 | 我们的核心资产 |
| 2 | 多版本共存 + 两次失败自动回滚（`versions/` 目录实测 4,214 文件 / 420 MB，指针可切回 0.9.11.2） | 无多版本机制，`updates/` 只是暂存区 | 真回滚 > 只标记 |
| 3 | `--onefile` 单文件 | `--onedir` + `_internal/` **460 MB**，其中 `Qt6WebEngineCore.dll` 单文件 203 MB | 安装包 146 MB vs 他们 477 MB（注册表 EstimatedSize 实测） |
| 4 | Codex **失败诊断 + 人工兜底链**：`classify_failure` / `_derive_status` / `apply_manual_review_fallback` / `_diagnostic_lines` / `_http_status_codes` | 有 `failure_result` + `client_upgrade_required` + Node 缺失特判，但无「人工兜底」这一档 | 互补，非重叠 |
| 5 | 装完不动真实数据：`user_data` 8912 文件 / 15.4 GB 全量实测零触碰 | 未验证（他们 `user_data` 装完是 7 个空目录） | 我们的安装脚本更谨慎 |

第 3 条要诚实标注**代价**：`--onefile` 每次启动要解压 127 MB，冷启动慢；`--onedir` 启动快但占空间、且**热更新单文件回滚更难**。他们选 `--onedir` 其实和「增量补丁只替换变化文件」是配套的——`--onefile` 做不了细粒度增量。所以这一条**不是纯粹我们赢**，是「我们选了体积、他们选了可增量」。

---

## 5. 互补地图（一张表看清全部）

```
                  事前防                       事后救
              ┌──────────────────────┬──────────────────────┐
   更新通道   │ 他们：多入口/SHA256/  │ 我们：多版本共存/     │
              │ 增量补丁/启动自证     │ 两次失败自动回滚      │
              ├──────────────────────┼──────────────────────┤
   数据层     │ 他们：bundle_manifest │ 我们：9 项体检/       │
              │ 全量清单/拒 junction  │ 三档修复/repair-backup│
              ├──────────────────────┼──────────────────────┤
   AI 输出    │ 他们：schema 硬上限/  │ 我们：失败分类/       │
              │ 复读去重/写作规范     │ 人工兜底链            │
              ├──────────────────────┼──────────────────────┤
   可运维性   │ 他们：脱敏诊断报告/   │ 我们：（相对薄弱，    │
              │ 路径集中化/并发三层   │ 靠人工要日志）        │
              └──────────────────────┴──────────────────────┘
```

**最值钱的两个交叉点**：

- **「他们的自证」+「我们的回滚」**：新版本启动后先过 `verify_manifest`，不过就当失败，直接进我们的 rollback。这一条同时修掉「装完能开就算成功」的盲区。
- **「他们的 agent 规则」+「我们的修复引擎」**：把「反馈怎么写」搬进 `student_check.md`，我们的 codex 修复输出质量立刻上一个档，且不需要改一行代码。

---

## 6. 不建议照搬的

| 项 | 理由 |
|---|---|
| `qt_ui/`（62 个模块）+ PySide6 | 引 Qt6 全家桶 = 460 MB、`Qt6WebEngineCore` 203 MB；我们是 web UI，搬过来等于重写前端 |
| `qt_ui.desktop_pet` / `pet_behavior` / `pet_skin` / `dreamskin_store` / `skin_library` | 桌面宠物与皮肤商城，产品定位不同 |
| `core/`（抖音下载器 23 个模块）+ `services/douyin_*` + `utils/abogus` / `utils/xbogus`（签名逆向） | 与学习场景弱相关，且签名逆向有合规风险 |
| `server/` FastAPI 常驻服务 | 我们是 web UI 内嵌 `playback_http_service`，够用。但他们 `server/jobs.py` 的思路可以用——docstring：「纯 Python 的后台下载任务模型，不依赖 FastAPI。将 job 生命周期从 HTTP 层解耦，便于被 CLI 以外的入口复用（如未来的 MCP server）」，`max_jobs=500`、`job_ttl_seconds=86400`、TTL + 容量双剪裁 |
| `services.school_portal_browser` / `school_timetable` | 校园门户抓取，强绑定具体学校，通用性差 |

---

## 7. 落地清单

> **本清单已按第三节量化评分重排**（原 P0 第 1 条「补 SHA-256」已撤回——我方已有强制校验，见 2.4 更正说明）。

### P0（这周，都是小改动高收益，全部是「学生每次都会看到」的那一层）

1. **四个 schema 补 `maxLength` / `maxItems`**，并在 `$comment` 里指认解析器常量（`codex_review_result` 10 个属性当前**限值覆盖率 0%**）
2. **parser 加 `REVIEW_LIST_LIMITS` + `_squash_repeated_sentences` + 句末截断**（现无任何长度/条数上限）
3. **`system/rules/student_check.md` 补「反馈怎么写」**（选填 / 不逐题复述 / 最多 3 条 / 每条 40 字 / 多次修改不算 / 不暗示作弊），并把 6 条模板补到 12 条量级

### P1（两周内）

4. 移植 `installer/bundle_manifest.py`，`layout` 枚举加 `onefile` 分支；打包时生成、启动时校验
5. 把 `verify_manifest` 接进 `record_start_result(ok=True)` 之前——**自证 + 回滚合体**
6. 「查版本」做成有序入口列表（2 个即可：本 manifest + GitHub releases atom）+ 失败原因分类
7. 移植 `control/` 三件套（< 100 行）
8. 加「导出脱敏诊断报告」（借 `diagnostics` 的白名单思路）

### P2（有余力再看）

9. `path_context` 加「同一次操作内 batch 复用」约束 + legacy 根显式列表（治根因 D 的正确方向）
10. Node.js 自动安装（含 `https://nodejs.org/` 重定向白名单）
11. 多 provider 抽象（先只做「能切换」的骨架，不急着接 Claude/Qwen）
12. portable 热更新通道加「**失败过就不再试**」的降级（借 `patch_blocked` 思路）

---

## 8. 证据边界（哪些是观察、哪些是推断、哪些不知道）

**静态观察（可直接复核）**
- 安装器头字段、Inno 版本、注册表键值、文件尺寸、`bundle-manifest.tsv` 3,024 行
- PYZ 453 个模块名与包结构（`qt_ui` 62 / `services` 41 / `storage` 21 / `workflows` 19 / `learning` 14 / `control` 4 / `auth` 3 / `server` 3 / `installer` 2）
- 所有引号内的字符串、docstring 均为 code object 里的 `co_consts` 原文
- 我方模块的行数、关键词命中数、缺项，均为本次实际 grep 结果

**推断（合理但未运行验证）**
- 「`--onedir` 与增量补丁配套」——从 `patch_usable()` 的 docstring「补丁只对已安装版本有意义，且必须明显小于完整包才值得走这条路」与 `_verify_patch_package` 的 `base-manifest.json` / `target-manifest.json` 结构推出
- 「他们不做自动修复」——`diagnostics` docstring 明写「未自动修复」，且全模块列表无 `self_repair` / `repair` 类模块；但**不排除有未打包的修复逻辑**

**未知（本报告不做结论）**
- 入口 `student_app` **本轮未取得**。~~原记「marshal 版本不兼容」~~ —— **更正**：他们装的是 `python314.dll`（install.log 实测），与本机 3.14.10 **同一大版本**，marshal 完全兼容。真实原因是入口脚本存在 **CArchive 的 script 段**而不是 PYZ，用 `ZlibArchiveReader` 读 PYZ 自然取不到。故启动流程、页面路由仍**未窥见**，但**技术上可取得**（见第 11 节）
- 他们的 9 项（或 N 项）体检若存在，只在入口或未提取模块里
- 运行时行为（真实安装后的更新流程、Codex 真实调用）未测——本次只做了静态分析 + 安装/卸载
- 0.3.2 ↔ 0.11.2 的版本先后关系未确认（AppId 相同、版本号小，但用了更新的 Python 与 Qt 重写，可能是重起炉灶的新分支）

**分析痕迹保留处**：`D:\ToolData\_sc032_backup\`（`their_PYZ.pyz` 4.48 MB、`install.log` 1.15 MB、`uninstall_key.json` 注册表备份、`dump_co.py` 转储脚本）。确认报告无误后可整体删除。

---

## 9. 已完成的清理

| 动作 | 结果 |
|---|---|
| 静默安装 0.3.2 到 `D:\ToolData\_sc032` | exit 0，`$env:LOCALAPPDATA` 已重定向，未污染真实 `%LOCALAPPDATA%` |
| 静默卸载 | `unins000.exe /VERYSILENT` exit 0，安装目录自删 |
| 卸载项被改写 | 已确认 `DisplayName` 变 `StudyCheck 0.3.2`、`InstallLocation` 变 `D:\ToolData\_sc032\`，**已用备份还原为 `StudyCheck 0.11.2`** |
| `HKCU\Software\StudyCheck` 主键 | 全程未被污染，始终 `InstallDir=C:\Users\hong2\AppData\Local\StudyCheck` / `Version=0.11.2` |
| `D:\ToolData\_sc032_localappdata` | 0 文件，已随卸载清空 |
| 真实 `user_data` | 8912 文件 / 15.4 GB / 最后写入 2026-11-13 01:30，**零触碰** |

**遗留提示**：两分支共用 Inno AppId，`HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\{B9E20C6C-1D87-4D9A-8D8B-6C5892C1D2A0}_is1` 是唯一记录，**装任何一个都会顶掉另一个的记录**。若将来真要并行装两个版本，AppId 必须分开。

---

## 10. 量化评分：谁做得更好

### 10.1 方法论与偏差披露（先认自己的偏向）

**怎么算**：只比「**两边都该做**」的共有能力，分 12 个维度，每维度拆成 2–5 条**二值判据**（做到 = 1，没做到 = 0，半成品 = 0.5）。维度得分 = 达成数 / 判据数。再算两次总分：等权平均、和按「学生可感知度」加权。

**为什么不用代码行数/模块数排名**：那是体量不是质量。他们 207 个自研模块 vs 我们 181 个，他们 460 MB vs 我们 146 MB——这些数字只说明**他们摊子更大**，不说明更好。

**已知偏差，必须说清**：

1. **判据来源不对称（最主要）**。我是先读他们的代码，再从「他们做了什么」反推判据，D1/D4/D5/D6/D8/D10/D11 七个维度的判据天然偏向他们的实现方式；D7/D9/D12 三个维度是从我方代码反推的，偏向我们。缓解办法：每条判据只问「这件事有没有做到位」，不问「用什么方式做到」；两侧判据条数尽量对等。
2. **权重是我定的**，不是客观量。所以我给了**等权**版本作为无主观基线，两个版本都报。
3. **他们是「静态可读」，我们是「源码 + 可运行」**。他们跑不起来（装完 `user_data` 是空目录，无数据可测），所以任何「运行期表现」都不计分——这对他们**不利**（他们的队列/限流/重试实际跑起来可能没问题），也对**有利**（我无法验证他们是否有缺陷）。
4. **`docstring` 覆盖率这类指标我没放进评分**，因为测出来是打平甚至我们略输（详见 10.2），放进去只会稀释信号。

---

### 10.2 硬数字对照（全部可复核，不含判断）

| 指标 | 0.3.2（他们） | 0.11.2（我们） | 谁多 |
|---|---|---|---|
| 自研 Python 模块数 | **207** | 181 | 他们 +14% |
| Python 总行数 | 未单独统计（含 Qt 62 模块） | **30,330** | — |
| 交付物内测试模块 | **0**（PYZ 453 模块中 `test/conftest/pytest/unittest` 零命中） | **16 文件 / 2,873 行 / 118 passed** | **我们** |
| 端到端探针 | 无 | **58 项全过** | **我们** |
| docstring 覆盖率（模块级） | **61.7%**（127/206） | 56.5%（100/177） | 他们 +5.2pp |
| docstring 覆盖率（函数级） | 28.9%（1533/5300） | **40.5%**（1222/3018） | **我们 +11.6pp** |
| JSON Schema 份数 | 3 | **4** | 我们 |
| Schema 属性限值覆盖率 | 至少 `summary.maxLength:150`、`issues.maxItems:3` 两处硬限值 | **6/35 = 17.1%**，且面向学生的 `codex_review_result` 10 个属性**限值为 0** | **他们** |
| 规则文件 | 2 份，`student_check.md` 4,411 B / 12 条 + 反馈规范 | 2 份，`student_check.md` 3,402 B / 38 行 / 6 条 + 占位话术 | **他们** |
| 体检项数 | **0** | **9** | **我们** |
| 安装包体积 | 477 MB（注册表 `EstimatedSize` 实测 477,262 KB） | **146.2 MB** | **我们** |
| 装后磁盘占用 | `_internal` 460 MB（`Qt6WebEngineCore.dll` 单文件 203 MB） | `system` 225.6 MB | **我们** |
| 冷启动成本 | 免解压（onedir） | 每次解压 127 MB exe（onefile） | **他们** |
| 系统文件清单 | **3,024 条**（`bundle-manifest.tsv`） | 无 | **他们** |
| 更新源个数（查版本） | **4**（API/镜像/网页/atom） | 1 | **他们** |
| 更新下载源个数 | 2（镜像优先 + 原链） | 2（主 + 备） | 平 |
| 更新包校验 | sha256 + Content-Length | sha256 + `file_size_bytes` + 断点续传 + 512 MiB 上限 | **我们** |
| 多版本共存 + 回滚 | 无 | **有**（实测回滚到 0.9.11.2，`user_data` 零触碰） | **我们** |
| AI provider 支持数 | **4**（Codex / Claude Code / Qwen Code / OpenCode） | 1（Codex） | **他们** |

> docstring 这一项特别说明：我原以为「他们注释写得好」，实测**只有模块级略高、函数级反而低 11.6 个百分点**。他们的长处不是「写得多」，是**在关键处写清为什么**（如 `_squash_repeated_sentences`、`confirm_healthy_startup`），而不是普遍覆盖。

---

### 10.3 十二维判据矩阵

`●` 达成　`◐` 部分　`○` 未达成

| # | 维度 | 判据 | 他们 | 我们 | 他们得分 | 我们得分 |
|---|---|---|---|---|---|---|
| **D1** | 更新发现 | ①≥3 个查版本入口 ②主备多下载源 ③失败原因分类（404 vs 限流） ④网络环境适配（本地代理） | ● ● ● ○ | ○ ● ○ ● | 3/4 = **0.75** | 2/4 = **0.50** |
| **D2** | 更新包完整性 | ①sha256 强制 ②缺校验码即拒 ③大小二次校验 ④断点续传 ⑤体积安全上限 | ● ● ● ○ ● | ● ● ● ● ● | 4/5 = **0.80** | 5/5 = **1.00** |
| **D3** | 更新后自证 | ①新版本清单校验 ②启动存活确认 ③失败自动回滚 ④失败降级策略 | ● ● ○ ● | ○ ● ● ● | 3/4 = **0.75** | 3/4 = **0.75** |
| **D4** | 系统文件清单 | ①存在全量清单 ②拒绝 junction ③机读+人读双格式 | ● ● ● | ○ ○ ○ | 3/3 = **1.00** | 0/3 = **0.00** |
| **D5** | AI 输出契约 | ①`additionalProperties:false` ②长度/条数硬上限 ③契约与代码互指 | ● ● ● | ● ○ ○ | 3/3 = **1.00** | 1/3 = **0.33** |
| **D6** | AI 输出降噪 | ①复读去重 ②句末截断 ③列表去重限条 | ● ● ● | ○ ○ ○ | 3/3 = **1.00** | 0/3 = **0.00** |
| **D7** | AI 失败处理 | ①结构化失败结果 ②环境缺失特判(Node) ③人工兜底 ④HTTP/限流分类 ⑤命令日志脱敏 | ● ● ○ ○ ● | ● ● ● ● ● | 3/5 = **0.60** | 5/5 = **1.00** |
| **D8** | 反馈写作规范 | ①规则非占位 ②长度/条数规范 ③心理安全边界（不暗示作弊等） | ● ● ● | ◐ ○ ○ | 3/3 = **1.00** | 0.5/3 = **0.17** |
| **D9** | 数据体检修复 | ①多项体检 ②分级修复 ③修复前备份 ④只读诊断模式 | ○ ○ ○ ● | ● ● ● ● | 1/4 = **0.25** | 4/4 = **1.00** |
| **D10** | 诊断可运维 | ①脱敏报告导出 ②只读完整性检查 ③报告不含路径/身份 | ● ● ● | ○ ● ○ | 3/3 = **1.00** | 1/3 = **0.33** |
| **D11** | 路径与并发 | ①路径集中 ②legacy 根兼容 ③并发限速/重试分层 ④标识不进文件名 | ● ● ● ● | ● ● ○ ◐ | 4/4 = **1.00** | 2.5/4 = **0.63** |
| **D12** | 自我验证 | ①自动化单测 ②端到端探针 ③机器可读契约 | ○ ○ ● | ● ● ● | 1/3 = **0.33** | 3/3 = **1.00** |

**等权平均**

| | 得分 |
|---|---|
| 0.3.2（他们） | **79.0%**（9.48 / 12） |
| 0.11.2（我们） | **55.9%**（6.71 / 12） |
| 差 | **23.1 个百分点** |

---

### 10.4 加权与敏感性分析

权重按「**学生能不能感知 + 出问题有多严重**」定：D3/D5/D6/D8/D9 = 5 分，D4/D7/D11 = 4 分，D2/D12 = 3 分，D1/D10 = 2 分（合计 45）。

| 维度 | 权重 | 他们 | 我们 | 他们加权 | 我们加权 | 差值归属 |
|---|---|---|---|---|---|---|
| D1 更新发现 | 2 | 0.75 | 0.50 | 1.50 | 1.00 | 他们 +0.50 |
| D2 更新包完整性 | 3 | 0.80 | 1.00 | 2.40 | **3.00** | **我们 +0.60** |
| D3 更新后自证 | 4 | 0.75 | 0.75 | 3.00 | 3.00 | 平 |
| D4 系统文件清单 | 3 | 1.00 | 0.00 | **3.00** | 0.00 | 他们 +3.00 |
| D5 AI 输出契约 | 5 | 1.00 | 0.33 | **5.00** | 1.65 | 他们 +3.35 |
| D6 AI 输出降噪 | 5 | 1.00 | 0.00 | **5.00** | 0.00 | 他们 +5.00 |
| D7 AI 失败处理 | 5 | 0.60 | 1.00 | 2.40 | **4.00** | **我们 +1.60** |
| D8 反馈写作规范 | 5 | 1.00 | 0.17 | **5.00** | 0.85 | 他们 +4.15 |
| D9 数据体检修复 | 5 | 0.25 | 1.00 | 1.25 | **5.00** | **我们 +3.75** |
| D10 诊断可运维 | 2 | 1.00 | 0.33 | 2.00 | 0.66 | 他们 +1.34 |
| D11 路径与并发 | 4 | 1.00 | 0.63 | 4.00 | 2.50 | 他们 +1.50 |
| D12 自我验证 | 3 | 0.33 | 1.00 | 1.00 | **3.00** | **我们 +2.00** |
| **合计** | **45** | 79.0% | 54.8% | **35.55** | **24.66** | 净差 **−10.89**（−24.2pp） |

**我们领先的只有 4 个维度**（D2 +0.6、D7 +1.6、D9 +3.75、D12 +2.0，合计 +7.95）；**他们领先 6 个**（D1 +0.5、D4 +3.0、D5 +3.35、D6 +5.0、D8 +4.15、D10 +1.34、D11 +1.5，合计 +18.84）；D3 打平。

**关键归因**：他们净领先 18.84 分里，**D5 + D6 + D8 = 12.50 分（占 66%）全集中在「AI 输出怎么呈现给学生」这一层**。这三条判据加起来不到 200 行代码就能全部补齐。

**敏感性（换口径会不会翻盘）**

| 口径 | 他们 | 我们 | 差 |
|---|---|---|---|
| 等权（无主观权重） | 79.0% | 55.9% | 23.1pp |
| 加权（学生可感知） | 79.0% | 54.8% | 24.2pp |
| **剔除 D12**（他们测试可能只是没打包，对我不公平） | 77.1% | 51.9% | **25.2pp**（差距**更大**） |
| 仅「学生可感知」6 维（D3/D5/D6/D7/D8/D9） | 77.3% | 51.8% | 25.5pp |
| 仅「工程基础设施」5 维（D1/D2/D4/D10/D11） | 80.6% | 44.8% | **35.8pp**（差距**最大**） |

**结论稳健：换四种口径，方向一致、量级稳定在 23–36 个百分点区间。没有任何一种算法能让总分翻盘。**

---

### 10.5 那到底谁做得好

**分开说，因为「好」有三种意思：**

**① 比工程规范完整度 —— 他们赢，且赢得很稳。**
23–36 个百分点，四种口径不翻盘。尤其在「工程基础设施」5 个维度上他们 80.6% vs 我们 44.8%，差距最大。这不是某个功能落后，是**「同一件事他们考虑到的边界比我们多」**：更新有 4 个入口、清单有 3024 条、schema 有硬上限、诊断有白名单、补丁失败过就不再试。

**② 比「学生数据坏了能不能自己救回来」—— 我们赢，且他们没有对应物。**
这是唯一一个他们**得 0 分**的维度梯队：9 项体检、三档修复、修复前备份、两次失败自动回滚。他们不是做得差，是**根本没做**（`diagnostics` 里明写「未自动修复」）。这一块的差距不是百分点能表达的——是**能力有无**。

**③ 比「学生实际体验」—— 综合看我们目前更差，但差得可以快速补。**
原因是权重最高的三项（D5/D6/D8，各 5 分）我们全在 0–0.33 区间，而这三项恰好是**学生每次提交都会看到的东西**：AI 反馈的长度、重复、措辞边界。他们花了不到 200 行代码解决这件事，我们一行没做。

**一句话**：**他们在「怎么不犯错」上比我们成熟一档；我们在「犯了错怎么救」上有他们没有的东西；而「学生每天看到的那一屏」我们目前是空的——这是最不划算的落后，因为它最便宜。**

> **补充一个必须标注的未知**：0.3.2 版本号比我们小，但用了更新的 Python 与 Qt 重写。**无法确定它是「我们的后一代」还是「另起炉灶的并行分支」。** 如果是后一代，那么它踩过的坑我们还没踩，这个 79% 是「多走了一段路」的结果，不必看太重；如果是并行分支，那这 23 个百分点就是真实的工程水平差。

---

## 11. 能不能逆向出源码

### 11.1 一句话

**能，且已验证到可运行。但不是「一键反编译出原文」，是「按字节码还原出等价实现」。** 差别在于：注释永久丢失，变量名和行号保留，逻辑 100% 还原。

### 11.2 技术前提（已实测确认）

| 项 | 实测结果 |
|---|---|
| 对方 Python | `python314.dll`（`install.log` 里），与本机 3.14.10 **同一大版本** |
| marshal 兼容性 | **完全兼容**。PYZ 内 207 个自研模块中 **206 个成功解出 code object**，仅 `installer`（空 `__init__`）返回 `None` |
| 可读的元数据 | `co_filename`（原文件相对路径如 `control\rate_limiter.py`）、`co_firstlineno`（行号）、`co_varnames`（含局部变量名）、`co_consts`（全部字符串/数字常量）、`co_names`、`co_flags`、**docstring**、**类型注解**（3.14 特有 `__annotate__` 机制，注解原文可完整还原）、**默认参数值** |
| 入口脚本 | `student_app` 在 **CArchive 的 script 段**，不在 PYZ。用 `ZlibArchiveReader` 取不到，需另用 `CArchiveReader` 读目录后按脚本条目取（技术上可达，本轮未做） |

### 11.3 反编译器生态：不支持 3.14

| 工具 | 状态 |
|---|---|
| `uncompyle6` | 未安装；只支持到 Python 3.8 |
| `decompyle3` | PyPI 最新 **3.9.3**，字节码支持到 3.8 左右，**不支持 3.14** |
| `pycdc`（Decompyle++） | 本机未安装；C++ 项目需自行编译；对 3.13+ 仅实验性支持，3.14 不可靠 |

**结论：不存在「装上就能跑」的一键反编译路径。** 3.14 的字节码改动（`LOAD_SMALL_INT`、`LOAD_FAST_BORROW`、`LOAD_FAST_BORROW_LOAD_FAST_BORROW`、`SET_FUNCTION_ATTRIBUTE`、`__annotate__` 延迟注解）都是新版 opcode，现有反编译器前端解析不了。

### 11.4 实际做到的程度（已交付可运行代码）

按 `dis` 反汇编 + `co_consts` 逐条还原，把 `control/` 三个模块（3 个类 / 7 个方法）完整还原：

```
D:\ToolData\_sc032_backup\recovered\
  control\rate_limiter.py     RateLimiter.__init__ / acquire
  control\retry_handler.py    RetryHandler.__init__ / execute_with_retry
  control\queue_manager.py    QueueManager.__init__ / process_tasks / download_batch
  utils\logger.py             仅为跑通而写的 stub
  _selftest.py                15 项行为断言
```

**自测 15/15 通过**（并发峰值=2、退避序列、return_exceptions 收集、异常对象透传、结果保序）。

**还原过程暴露了三条只看函数名看不到的真实设计**：

1. `RetryHandler(max_retries=3)`（不是 2）→ `total_attempts = max_retries + 1 = 4`
2. 退避表 `retry_delays = [1, 2, 5]`，取用时 `self.retry_delays[min(attempt, len-1)]` —— **用 `min` 钳制而不是取模**，意味着超过 3 次的重试一律等 5 秒，不会回落到 1 秒
3. `RateLimiter.acquire` 在**间隔已满足的情况下仍然 `await asyncio.sleep(random.uniform(0, 0.5))`** —— 无条件随机抖动。实测 3 次 acquire 耗时 1015 ms（若只按 `min_interval` 算应为 200 ms）。这是**刻意的反节律特征**设计，只看接口完全看不出来

### 11.5 成本估算

| 范围 | 体量 | 实际耗时 |
|---|---|---|
| 已验证样本（control 三件套） | ~100 行 | 约 10 分钟 |
| 我方缺的 6 个模块（`bundle_manifest` / `app_update_service` / `local_ai_store` / `local_ai_runtime` / `diagnostics` / `path_context`） | 约 3,000–4,000 行 | 半天到一天 |
| 全量 207 模块 | 估 3 万行量级 | 不现实，也**没必要** |

### 11.6 该不该做：三条该、三条不该

**该做的理由**

1. **边界条件无法从 docstring 获得**。上面第 2、3 条（`min` 钳制、无条件抖动）就是例子——docstring 一句没提，但直接影响行为。
2. **契约细节精确**。`bundle_manifest.validate_manifest` 的正则、`layout` 枚举、junction 拒绝逻辑，逐条都能拿到，比看描述可靠。
3. **他们的 docstring 模块级覆盖 61.7%**，等于自带设计文档。字节码 + docstring 一起读，理解成本远低于纯反汇编。

**不该做的理由**

1. **数据结构不同**。他们 Qt 桌面 + `desktop/` 目录，我们 web UI + `web_desktop/`。直译过去必须重写，收益打折。
2. **已有等效实现时，抄不如对齐**。`codex_cli_runtime` 我们 793 行、他们拆成 `local_ai_runtime` + `codex_cli_runtime`；这种情况应该对齐职责划分，而不是搬代码。
3. **性价比**。第 10 节算出来最大的失分项（D5+D6+D8）补齐**不到 200 行**，比逆向 3,000 行快一到两个数量级。**先把便宜的补完，再决定要不要花一天逆向。**

**建议顺序**：先做 P0 那三条（schema 限值 / 输出降噪 / 反馈规范）→ 再逆向 `bundle_manifest` + `diagnostics` 两个（我们真没有、且是纯逻辑、无 UI 依赖）→ 其余看 docstring 即可。

### 11.7 合规提醒

同源分支（同 AppId、同模块名），但不能据此推定代码可自由使用。**如果 0.3.2 是同一团队/同一作者的作品，无问题；如果是外部交付物或第三方分支，直接复制代码进产品有著作权风险。** 稳妥做法：**读字节码理解思路，用自己的结构重写实现**——上面还原的三个模块，价值也主要在「知道他们怎么处理边界」，不在于那 100 行代码本身。

### 11.8 可复用工具

`D:\ToolData\_sc032_backup\dump_co.py` —— 从 PyInstaller PYZ 提取 code object 并打印类/函数/签名/默认值/docstring/常量，只依赖 `PyInstaller`（用 `py -3.14` 运行，系统 `python` 没装）。

用法：

```bash
py -3.14 dump_co.py installer.bundle_manifest services.app_update_service
```

对任意 PyInstaller 打包的 Python 程序通用（同 Python 大版本前提下）。


