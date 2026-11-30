# SC-08 user_data 快照/恢复/空间检查/回退错误上报 · 代码层实现记录（2026-12-01）

> 实施人：sc08-snapshot agent｜分支：`release/0.13.0`（未做任何 git 写操作）｜范围：仅代码层，不冒充真机演练
> 结论：**代码层实现完成（13 项新测试 + 341 项全量默认轮全绿）；真机崩溃回退与真实升级演练仍 NOT RUN/BLOCKED（Gate 4 联动）。**

## 1. 交付文件

| 文件 | 动作 | 说明 |
|---|---|---|
| `源码工作区/v0714-independent-20261024/03_前端/services/user_data_snapshot.py` | 新增（约 430 行） | SC-08-1/3/4 主体：快照生成、恢复、磁盘空间检查、保留份数、回退错误上报 |
| `源码工作区/v0714-independent-20261024/03_前端/update/version_manager.py` | 修改（+30 行） | SC-08-2 接线：`record_start_result` 与 `startup_plan` 的 rollback 分支懒加载调用 `report_rollback_error`；新增 `_notify_rollback` 辅助函数 |
| `源码工作区/v0714-independent-20261024/03_前端/tests/test_user_data_snapshot.py` | 新增 | 13 项测试，全部临时目录，不写真实 user_data |
| `docs/evidence/SC-08/user-data-snapshot-tests-raw-20261201.txt` | 新增 | 测试原始输出（13 passed） |

注：任务书中的 `services/version_manager.py` 实际不存在，版本管理模块位于 `update/version_manager.py`（704 行，与 SC-08-verify.md #1 引用一致），以其为准。未触碰 `web_desktop_app.py`、`index.html`、`settings.py`、`urls.py`、`migrations/**`、`.gitleaksignore`。

## 2. 验收条覆盖情况（对应 plans/SC-08-verify.md / PDF_COVERAGE SC-08-1/2/3/4）

### SC-08-1 快照生成（原 FAIL → 代码层已补，验收待真机）

- 快照落 `<user_data>/backups/user_data_snapshot_<YYYYMMDD-HHMMSS>/`，目录复制 + `manifest.json`（相对路径、大小、sha256、created_at；逐条含单文件 sha256）。
- **排除规则**（代码常量 + 测试锁住）：整目录排除 `downloads/ logs/ runtime/ backups/ __pycache__/`；按扩展名排除视频大媒体 `.mp4 .mkv .avi .mov .flv .wmv .webm .m4v .ts .mpg .mpeg`；单文件 >64 MB 记为 skipped 不进快照。`os.walk` 目录剪枝，视频目录不枚举。
- 保留最近 N 份，默认 3，可配置（`keep` 参数）；清理白名单：只删 backups 目录直属且名字严格匹配 `user_data_snapshot_数字8位-数字6位` 的条目，其余任何路径一概不碰（测试锁住）。

### SC-08-3 恢复（原 FAIL → 代码层已补，验收待真机）

- `restore_snapshot(snapshot, target)`：只写 manifest 登记的文件；**不删除未跟踪文件**（升级期间新产生的视频原样保留，测试锁住）。
- 恢复前记录目标文件 sha256（`hashes_before`）、恢复后（`hashes_after`），并逐条与快照 manifest 比对，全一致返回 `matched_snapshot=True`。
- 安全项：快照文件哈希与 manifest 不符时不写回（`snapshot_file_corrupt`）；manifest 相对路径做防穿越校验（`path_escape`，测试锁住）。
- 说明：设置页恢复入口属 UI 改动，未在本次范围（原 verify 表备注项）；恢复函数可供入口/启动器调用。

### SC-08-4 磁盘空间检查（原 FAIL → 代码层已补，验收待真机）

- 快照前 `shutil.disk_usage` 检查剩余空间，要求 ≥ 估计快照体积 + `MIN_FREE_MARGIN_BYTES`（默认 50 MB，可配）；不足时返回 `skipped_low_disk`、记 warning、**不抛异常不阻塞升级**（测试锁住，含 disk_usage 抛 OSError 场景）。
- 未使用 `shutil.rmtree` 删除任何用户根目录；rmtree 仅出现在快照清理且必须通过白名单正则。

### SC-08-2 回退错误上报（"上报事件未接"→ 代码层已接，实机演练仍 NOT RUN）

- 回退触发点：`update/version_manager.py` 的 `record_start_result`（连启 2 次失败自动回退）与 `startup_plan`（启动期回滚）两处 rollback 分支，各调 `_notify_rollback`。
- 上报走 `services.user_data_snapshot.report_rollback_error` → `services.telemetry_sink.report_event("log", ...)`，payload 含 kind=auto_rollback、level=error、from/to 版本，detail 经 sink.redact 脱敏，dedup_key 按天+版本对去重。
- 遥测禁用（`STUDYCHECK_TELEMETRY_ENABLED=0`）→ sink 直接返回 None，零采集零落盘零请求（测试锁住 pending 文件不存在）；sink 抛异常 → 静默吞掉，回退本身不受影响（测试锁住）。
- `report_rollback_error` 在 `version_manager` 中为**懒加载 + try/except 全包**：独立脚本/打包场景 services 导不进来时什么都不做，不破坏该模块"不碰网络"的独立性。

## 3. 测试证据（2026-12-01 实测，Python 3.14.10 / pytest 9.2.0，cwd=03_前端）

| # | 命令 | 结果 |
|---|---|---|
| 1 | `py -3.14 -m pytest tests/test_user_data_snapshot.py -v --basetemp=tmp/pytest-sc08-raw` | **13 passed in 4.61s**（原始输出：`docs/evidence/SC-08/user-data-snapshot-tests-raw-20261201.txt`） |
| 2 | `py -3.14 -m pytest tests/test_user_data_snapshot.py tests/test_self_repair_and_version_takeover.py tests/test_auto_updater.py tests/test_telemetry_sink.py --basetemp=tmp/pytest-sc08b` | **66 passed in 6.06s**（快照 13 + 回退/接管回归 33 + 自动更新 11 + 遥测 9） |
| 3 | `py -3.14 -m pytest tests --basetemp=tmp/pytest-sc08-full -q`（全量默认轮，不含 playback_suite） | **341 passed in 25.01s**，无失败无错误 |

13 项新测试覆盖清单：

1. `test_create_snapshot_writes_backups_with_manifest` —— 快照目录/命名/manifest 逐条 sha256
2. `test_snapshot_excludes_videos_logs_runtime_and_backups` —— 视频/日志/运行时/backups 排除 + 任意目录下 .mkv 排除
3. `test_snapshot_keep_limit_prunes_oldest` —— 保留份数上限 + 清理白名单（非快照名目录不动）
4. `test_restore_hashes_match_baseline_and_keep_untracked_files` —— 恢复哈希与基线一致 + 未跟踪视频不删
5. `test_restore_rejects_corrupt_snapshot_files` —— 坏快照文件不写回（partial）
6. `test_restore_blocks_path_escape` —— manifest 路径穿越拦截
7. `test_low_disk_skips_snapshot_without_blocking` —— 空间不足跳过 + warning + 不阻塞
8. `test_disk_usage_error_skips_snapshot` —— disk_usage 异常同样收敛为跳过
9. `test_rollback_report_silent_when_telemetry_disabled` —— 遥测禁用时静默、pending 队列零写入（零请求）
10. `test_rollback_report_enqueues_when_enabled` —— 开启时入队 + detail 脱敏
11. `test_rollback_report_survives_sink_crash` —— sink 炸掉不外抛
12. `test_two_start_failures_trigger_rollback_and_report` —— 连启 2 次失败 → 自动回退 + 恰好 1 条错误事件
13. `test_rollback_report_failure_never_breaks_rollback` —— 上报异常不影响回退结果

## 4. 边界与仍需真机/主控的事项

**本次只是代码层实现，以下仍 NOT RUN/BLOCKED，不构成 SC-08-2/3 验收通过：**

- [NOT RUN] R3（演练记录口径）：构造启动即崩溃的测试版本，连启 2 次在真机自动回退，且服务端能看到错误事件 —— 需 0.13.0 候选包 + 真机（Gate 4 联动，`docs/evidence/SC-08/upgrade-rollback-drill-20261201.md` 总结论仍 BLOCKED）。
- [NOT RUN] R4：回退后从快照恢复真实 user_data 并在真机比对哈希 —— 本实现的哈希对比是函数返回值，真机演练时须把它落盘留证。
- **2026-12-01 05:20 主控接线**：`web_desktop/actions.py::prepare_hot_update` 已在下载前调用 `_snapshot_user_data_before_hot_update()`；结果作为 `user_data_snapshot` 字段返回。快照失败/磁盘不足不阻塞更新。相关 38 例测试通过。
- [NOT RUN] 真实 0.13.0 热更新演练仍需候选包与真机；本接线不构成 Gate 4 通过。
- [REQ·主控] 若需在启动入口（`web_desktop_app.py`，红级）接线快照或上报，按规矩只提 REQ，未改。
- [REQ·主控] 设置页"从快照恢复"UI 入口未做（SC-08-3 verify 表备注项，属 UI 范围）。

## 5. 与既有证据的关系

- `plans/SC-08-verify.md`：#1/#4 的"代码层缺失"（FAIL 根因）已补齐，复核时建议改判口径为"代码层 PASS + 真机验收待 Gate 4"；#2/#3 仍 BLOCKED（真实演练未发生，与本记录第 4 节一致）。
- `rollback-0.13.0.md` §4「已升客户端无法降级：不得让用户自行重装覆盖（会丢 user_data）」——本快照机制落地后，该处置路径有了数据保障，但演练仍未做。
