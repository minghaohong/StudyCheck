# 本地 CI 收口复跑证据（R3/SC 收口后，任务 20261201-0545）

- 采集时间：2026-12-01 06:02–06:10（本机 MING）
- 仓库：`D:\Dev\StudyCheck`
- 分支 / HEAD：`release/0.13.0` / `4f3417a`（开始与结束一致，工作区干净，运行中无提交）
- 工作根：`D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024`
- Python：`D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe`（Python 3.14.10 / pytest 9.2.0）
- Django 测试环境变量：`DJANGO_SECRET_KEY=ci-test-only-dummy-secret-key-not-for-production-…`（测试专用假密钥，非生产密钥）；`DJANGO_DEBUG=false`；两个库路径指向系统临时目录，测试不碰仓库真实库文件。
- 原始日志：`D:\Dev\StudyCheck\tmp\local-ci-closeout-20261201\`（每作业一个 `.log` + `summary.json` + `STATUS.txt` + `HEAD.txt`）
- 约束遵守：未 push、未 commit、未改 remote；未改 `.gitleaksignore`、未改红级文件；未在结果里输出完整密钥。

## 与上次（2026-12-01 01:58，HEAD 5c7864a）对比

- 上次：5 个失败（学生端 2 个版本戳 + 联调 3 个）。
- 本次：**1 个失败**（仅联调计时复用 1 个，既有问题，与上次完全相同）。
- 已修复的 4 项：学生端版本戳统一（2 个）、联调更新清单代理回退（1 个）、thesis.css 版本戳格式（1 个）。
- 结论：**收口改动未引入任何新回归**；新增测试全部通过（后端 518→556，学生端 328→355，联调 987→999）。

## 0. 定向精确复跑（任务点名的 11 个测试）

### 0a. 后端定向

- 工作目录：`源码工作区\v0714-independent-20261024\02_后端\homework_web`
- 命令：`manage.py test dashboard.tests_error_dashboard dashboard.tests_sc33_config dashboard.tests_sc23_completion_rate dashboard.tests_sc23_active_students dashboard.tests_repair_queue accounts.test_device_tokens -v 1`
- 退出码：**0**，耗时 12.9 秒
- 结果：**Ran 61 tests，OK**（SC34 错误看板、SC33 配置、SC23 完成率/在读学生、修复队列、设备 token 全部通过）

### 0b. 前端定向

- 首次调用（工作根为 cwd、直接点名 5 个文件）退出码 2：`test_user_data_snapshot.py` 收集时 `ModuleNotFoundError: No module named 'services'`。这是**调用方式问题，不是测试失败**：从工作根点名文件时 `03_前端` 不在 sys.path 上。
- 正确调用：cwd 改为 `03_前端`，`pytest tests/test_user_data_snapshot.py tests/test_feedback_bundle.py tests/test_telemetry_sink.py tests/test_device_token.py tests/test_app_logging.py -q`
- 退出码：**0**，耗时 2.6 秒
- 结果：**56 passed**（用户数据快照、反馈包、telemetry sink、设备 token、应用日志全部通过）

## 1. 后端测试

- 工作目录：`源码工作区\v0714-independent-20261024\02_后端\homework_web`
- 命令：`manage.py test dashboard telemetry -v 1`
- 退出码：**0**，耗时 164.0 秒
- 结果：**Found 556 test(s)，全部通过**（上次 518 个；新增 38 个，含 SC34/SC33 相关）

## 2. 学生端测试

- 工作目录：`源码工作区\v0714-independent-20261024`
- 命令：`python -m pytest 03_前端\tests -q`
- 退出码：**0**，耗时 12.6 秒
- 结果：**355 passed**（上次 326 passed + 2 failed；版本戳已统一，失败清零）

## 3. 联调测试

- 工作目录：`源码工作区\v0714-independent-20261024`
- 命令：`python -m pytest 04_测试与联调\tests -q`
- 退出码：**1**，耗时 278.0 秒
- 结果：**1 failed, 998 passed, 11 skipped, 4 subtests passed**（上次 3 failed, 984 passed）

### 唯一失败：test_timer_session_reuse_keeps_effective_seconds

- 文件：`04_测试与联调\tests\test_v060_student_flow.py:262`
- 错误：`assert after["effective_seconds"] == pytest.approx(5, abs=0.01)`，实际 `assert 0.0 == 5 ± 0.01`
- 判定：**既有问题，非本次收口改动导致**——上次（HEAD 5c7864a）同一用例、同一断言、同一实际值 0.0 已失败；本次 HEAD 前进 8 个提交后表现完全一致。
- 最小修复建议（REQ，不直接改）：检查 `timer_store.apply_heartbeat` 在会话复用路径下是否正确累计 `effective_seconds`（心跳序列 1、时间戳 1000.0 的场景）。

### 本次已修复的 2 个联调失败

- `test_fetch_update_manifest_works_with_dead_system_proxy`：系统代理失效时更新清单抓取现已走直接 opener，通过。
- `test_all_asset_stamps_are_well_formed`：thesis.css 版本戳格式已合规，通过。

## 4. 版本一致性

- 工作目录：`源码工作区\v0714-independent-20261024`
- 命令：`python tools\release\make_manifest.py --check-only`
- 退出码：**0**，耗时 3.6 秒
- 结果：**通过**（`校验通过，--check-only，未写文件`）
- 关键输出行：
  - `VERSION = 0.12.1`
  - `channel = stable`
  - `effective version = 0.12.1`
  - `_build_version.py = 0.12.1`
  - `installer.sha256 = 6d0ca0aca51a593fde9ff928bddafc3f7f87c84395c8762e49ac0e0352a5c006`
  - `installer.size = 166387523`
  - `portable.sha256 = 1ff2fe11efa37c18a55be7ea1a38e78559c465bdd564f9a14b5dec069aa25845`
  - `portable.size = 178806232`

## 5. MD 体检

- 工作目录：`源码工作区\v0714-independent-20261024`
- 工具：`tools\verify\check_episode_md.py`

### 5a. 正向样例（严格体检）

- 命令：`python tools\verify\check_episode_md.py D:\Dev\StudyCheck\docs\evidence\SC-42\generated_10ep --strict`
- 退出码：**0**，耗时 0.1 秒
- 关键输出：`[通过] 26-E2E-001_SC42…md：10 集，ERROR 0，WARN 0`；合计 1 篇，ERROR 0，WARN 0。

### 5b. 正向样例（远端核对，固定 fixture）

- 命令：`python tools\verify\check_episode_md.py D:\Dev\StudyCheck\docs\evidence\SC-42\generated_10ep --verify-remote --remote-fixture D:\Dev\StudyCheck\docs\evidence\SC-41\remote-fixture.json --strict`
- 退出码：**0**，耗时 0.1 秒
- 关键输出：远端核对通过（fixture 模式，不依赖外网）。

### 5c. 负向样例（P008/P035 错链，必须报红）

- 命令：`python tools\verify\check_episode_md.py D:\Dev\StudyCheck\docs\evidence\SC-41\negative_wrong_link.md --verify-remote --remote-fixture D:\Dev\StudyCheck\docs\evidence\SC-41\remote-fixture.json`
- 退出码：**1**（预期：负向样例报红，退出码非 0 即为体检通过）
- 耗时：0.1 秒
- 关键输出：`[失败] negative_wrong_link.md：11 集，ERROR 2，WARN 1` —— 错链已报红，符合预期。

## 6. gitleaks

- 工作目录：`D:\Dev\StudyCheck`
- 命令：`tmp\m1-gitleaks\gitleaks.exe detect --source . --log-opts=--all --report-format json -r tmp\m1-gitleaks\local-ci-closeout-20261201.json --redact`
- 退出码：**0**，耗时 4.9 秒
- 扫描器：gitleaks 8.30.1（`tmp/m1-gitleaks/gitleaks.exe`），基线为仓库根 `.gitleaksignore`
- 关键输出行：
  - `142 commits scanned.`
  - `scanned ~125472712 bytes (125.47 MB) in 4.55s`
  - `no leaks found`
- 报告条数：**0**

## 汇总表

| 作业 | 退出码 | PASS | FAIL | 关键证据行 |
|---|---|---|---|---|
| 0a. 后端定向（6 模块） | 0 | 61 | 0 | `Ran 61 tests in 11.180s / OK` |
| 0b. 前端定向（5 文件） | 0 | 56 | 0 | `56 passed in 2.61s`（首次 exit=2 为调用方式问题，已用正确方式补跑） |
| 1. 后端测试 | 0 | 556 | 0 | `Found 556 test(s)` |
| 2. 学生端测试 | 0 | 355 | 0 | `355 passed` |
| 3. 联调测试 | 1 | 998 | 1 | `1 failed, 998 passed, 11 skipped`；仅计时复用既有失败 |
| 4. 版本一致性 | 0 | 1 | 0 | `校验通过，--check-only`；版本 0.12.1 全站一致 |
| 5. MD 体检 | 0/0/1* | 正向 0 ERROR；负向已报红 | 0 | 正向 `ERROR 0`；负向 `ERROR 2`（报红符合预期） |
| 6. gitleaks | 0 | 0 泄漏 | 0 | `142 commits scanned. no leaks found` |

\* MD 体检负向样例退出码 1 是**预期**的（报红即通过），不计为失败。

## 收口结论：无新增回归，仍有 1 个既有失败

- R3/SC 收口的 8 个新提交（HEAD 5c7864a → 4f3417a，含 SC34、SC33、R1/R2/R3 矩阵复跑）**未引入任何回归**：上次 5 个失败中 4 个已修复，新增测试全部通过。
- 唯一剩余失败是计时会话复用的既有问题，两次运行表现完全一致，需负责人定夺修复方案（见 REQ）。
- 未跳过任何作业，定向 + 六类全部跑完。

## REQ 清单（需负责人定夺）

1. **REQ-1**：修计时会话复用逻辑（`test_timer_session_reuse_keeps_effective_seconds`，`effective_seconds` 应为 5，实际 0.0；`timer_store.apply_heartbeat` 会话复用路径未累计）。既有问题，非收口改动导致。
