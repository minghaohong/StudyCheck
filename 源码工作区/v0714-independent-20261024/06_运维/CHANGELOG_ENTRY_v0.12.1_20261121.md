## 2026-11-21 — StudyCheck v0.12.1 版本抬升记录

> 本条为 0.12.1 的修复记录：六路产品修复已落地并验证通过后，只抬版本号
> 与版本说明文档，不动产品修复代码、不动测试代码。分项验证细节见验证报告。

### 发版身份

- 源码版本：**0.12.1**（`03_前端/VERSION`、`storage/_build_version.py` 的 `APP_VERSION`
  与 `update_manifest.json` 的 `version` 字段一致）
- 线上旧版：0.12.0（2026-11-20 发布）
- 更新通道：客户端读 `https://xn--0trse316ksta.top/updates/update_manifest.json`
  - 主源：GitHub Release `minghaohong/StudyCheck`
  - 备用源：腾讯云 `/opt/studycheck-updates/`（服务器 `sync_updates_from_github.sh` 从 GitHub 校验 SHA 后同步）
- 本次只改版本号与版本说明文档，未改产品代码、未打包、未发布、未部署。

### 一、六路修复

1. **更新器双线程抢文件竞态**：手动检查更新与自动检查更新并发下载时抢同一个
   固定临时名。改为唯一临时名 + 两路共用 SingleFlight 锁（只真正下载一次）；
   `replace` 失败退避重试；WinError 32（文件被占用）给中文提示。
2. **计时饿死**：学习计时改走 5 秒独立心跳（`heartbeat_only`，不写盘）；
   启用心跳循环并修 `except-break` 自杀逻辑（心跳报错不再杀死循环）；
   计时门槛对齐 85%；「完成观看」按钮本地模式可用。
3. **自查索引截断**：单文件上限 5000 字→20000 字、总预算 40000 字→100000 字；
   增加缺题守卫校验，超限截断会被标记并拦下，不再静默送 Codex 判 failed。
4. **死链与卡顿**：403/410 失效直链重解析；解析放后台不卡界面；读超时与
   stall 3 次自动重试；报错文案按网络/写盘分流。
5. **片长回填**：导入期调平台接口补视频片长，下载后回写，支持多轮回填
  （`MAX_BACKFILL_ROUNDS=10`）。
6. **同步弹窗**：同步失败按失败项给下一步操作；flush 显示剩余条数；
   身份验证步骤遇网络问题自动重试。

### 二、验证与测试

- 客户端全量：**261 passed**（基线 255 + 新增 6）；播放链路：**26 passed**
  （基线 13 + 新增 13）；hot_update 6 passed；sc0121_fixes 13 passed；
  自查索引实测 3/3；心跳复核 4/4。
- 补记轮（2026-11-21 晚）后全量：**278 passed**（261 + 自查守卫 9 +
  体检缺口 8），见第五节。
- 唯一缺口：`test_concurrent_manual_and_auto_download_only_once` 单独跑 6 次
  失败 2 次，实证为测试固件时间戳竞态（`_fake_portable_zip` 跨秒边界建包，
  sha 变化致校验拒绝），不是产品回归；单飞去重本身工作正常（served 列表
  恰好 1 条）。修固件需铭浩点头，本轮未动。

### 三、已知未处理 / 注意事项

- 历史已少记的服务端秒数不重算，往后正常计。
- 单文件超 2 万字仍会截断，但会被守卫拦下，不再静默送审。
- 杀软误报根治需 OV 代码签名证书，本次未做。
- 并发测试固件抖动已修（`_fake_portable_zip` 时间戳钉死为 2026-01-01，
  hot_update 单独跑 6/6 全绿）。

### 四、产物

- 本次未打包；安装包与便携包待打包后补文件名、字节数与 SHA-256。
- `update_manifest.json` 的 `version` 字段已抬到 0.12.1；下载地址、sha256、
  changelog、`updated_at` 仍指向 0.12.0 产物，打包发版时必须随新产物重新
  生成，不可直接发布当前 manifest。

### 五、补记：三项缺口修复（2026-11-21 晚，铭浩令「继续干完修复」）

1. **体检防清零**：`learning/progress_io.py::_merge_current_item_state`
   从不保护 `video_duration_seconds`，旧进度副本一保存就把磁盘卡片片长
   清零（实测 284 跌回 3），而体检优先信配置声明，清零完全不可见。
   修法：新增 `_merge_duration_state` 保护合并（出方向为 0 而磁盘有正数
   时保磁盘值）；体检新增 `duration_mismatch` 告警（只数「配置已声明、
   卡上却是 0」的卡）；`repair` 的 `duration_gap` 分支在内存里循环调
   `backfill_course_from_media` 直到某轮补 0（上限复用
   `MAX_BACKFILL_ROUNDS=10`），一次点击清完 281；回填 `unknown` 拆成
   预算耗尽与探针失败两项（`unknown` 保留为两者之和）；课程视图与体检
   的 `duration_missing_count` 口径统一（差 1 的根因是无链接卡，视图侧
   按体检口径排除）。
   验证（合成数据，隔离 user_data）：基线 gap 287、mismatch 0；单次
   repair fixed 282，gap 287→6，281 张卡逐值零错位；旧副本保存对抗后
   磁盘 285 张有片长、配置 284，零清零；人工造 5 张不一致，mismatch
   报 5、一次修复值原样恢复；连续 3 次体检 gap 6、6、6 收敛。
2. **自查守卫补洞**：`check_index_completeness` 只数「第 N 题」，真实
   143 题 MD 一个「第 N 题」都没有，截掉 121/143 仍报 complete=True。
   修法：也数 T 编号与 `STUDYCHECK_EVAL_V1` 评分块（三路并集判定）；
   两种口径都识别不到且提交 MD 非空时保守报不完整，不再默认放行。
   验证（真实 143 题 MD 副本）：源 143 / 摘录 22，缺失 T023–T143 共
   121 题，complete=False，`call_codex` 门禁拦下未调 Codex；P001–P014
   切片 14/14 全含，照常放行。
3. **yt-dlp 依赖**：`requirements.txt` 里 `# yt-dlp>=2024.8` 取消注释
   （版本号原样保留），MING 已装 2026.10.26，import 通过。

- 本轮新增测试 17 个（守卫 9 + 体检缺口 8），全量 **278 passed**。
- 注意：新 `duration_mismatch` 告警是 warn，0.11.x 之后片长只存在配置
  里是正常形态，这类课程体检会多出一项警告，一键修复同步即清；是否
  降为 info 由铭浩定。自查守卫保守规则会拦下无编号的自由文本提交 MD，
  需补编号或缩小范围后重试。
