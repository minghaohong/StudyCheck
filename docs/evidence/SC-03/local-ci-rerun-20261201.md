# 本地 CI 复跑全量证据（Gate 1）

- 采集时间：2026-12-01 02:32–02:40（本机 MING）
- 仓库：`D:\Dev\StudyCheck`
- 分支 / 开始 HEAD / 结束 HEAD：`release/0.13.0` / `1c8bedd` / `1c8bedd`
- 中间是否出现新提交：**无**（运行期间 `git log 1c8bedd..HEAD` 为空）。注意：复跑开始前主控已推两提交 `bfa0368`（R3 文档：SC-24 资产戳证据同步为统一戳）、`1c8bedd`（CI 修复：联调套件单用例也可导入前端包）——这两提交是本次复跑要验证的修复本身，属于基线，不属于运行中干扰；**不影响结论**。
- 工作区：开始时仅 1 个未提交改动——本次任务做的 `tools/verify/check_episode_md.py` 输出编码修复（未提交、未 push）；另有未追踪目录 `docs/evidence/SC-03/`（上一轮证据）。
- 工作根：`D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024`
- Python：`D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe`（Python 3.14.10 / pytest 9.2.0）
- Django 测试环境变量：`DJANGO_SECRET_KEY=ci-test-only-dummy-secret-key-not-for-production-…`（测试专用假密钥，非生产密钥）；`DJANGO_DEBUG=false`；两个库路径指向系统临时目录，测试不碰仓库真实库文件。
- 原始日志：`D:\Dev\StudyCheck\tmp\local-ci-rerun-20261201\`（每作业一个 `.log` + `summary.json` + `STATUS.txt`）。注：个别日志为 UTF-8/GBK 混合字节（pytest 输出的 rootdir 行按 GBK 编码），用 errors="replace" 读取即可，内容完整。
- 约束遵守：未 push、未 commit、未改 remote；未改 `.gitleaksignore`（基线当下实查 215 行，不再引用上一轮的 58 行）、`settings.py`、`urls.py`、`index.html`、`web_desktop_app.py`；未在结果里输出完整密钥。
- 编码修复：`tools/verify/check_episode_md.py` 启动时把 stdout/stderr 强制为 UTF-8（不可用时回退 errors="replace"，绝不抛错）；GBK 控制台（chcp 936）下实跑负向样例验证：✗ 正常输出、无 UnicodeEncodeError、负向仍报红 EXIT=1；复跑的 05-md-negative.log 里 ✗ 行正常打印、无 traceback。

## 汇总表

| 作业 | 退出码 | 通过 / 失败 | 耗时 |
|---|---|---|---|
| 00 失败项精确复跑（6 个） | 0 | 6 passed, 0 failed | 4.2 秒 |
| 01 后端测试 | 0 | 518 passed | 158.9 秒 |
| 02 学生端全量 | 0 | 328 passed | 10.1 秒 |
| 03 联调全量 | 0 | 987 passed, 11 skipped, 4 subtests passed | 257.0 秒 |
| 04 版本一致性 | 0 | 通过 | 0.3 秒 |
| 05a MD 正向（严格体检） | 0 | 1 份，ERROR 0，WARN 0 | 0.1 秒 |
| 05b MD 正向（远端核对） | 0 | 1 份，ERROR 0，WARN 0，远端校验通过 | 0.1 秒 |
| 05c MD 负向 | 1（预期：负向报红即通过） | 1 份，ERROR 2，WARN 1 | 0.2 秒 |
| 06 gitleaks | 0 | 104 commits scanned, no leaks found, findings 0 | 4.7 秒 |

## 0. 失败项精确复跑

- 工作目录：`源码工作区\v0714-independent-20261024`
- 命令：`python -m pytest -v` + 6 个失败用例节点 ID
- 退出码：**0**
- 耗时：4.2 秒
- 结果：**6 passed in 3.67s**，上一轮 6 个失败全部通过：
  - `test_pit033_all_asset_stamps_share_one_release_value` PASSED
  - `test_release_stamp_constant_matches_html` PASSED
  - `test_timer_session_reuse_keeps_effective_seconds` PASSED
  - `test_fetch_update_manifest_works_with_dead_system_proxy` PASSED
  - `test_fetch_update_manifest_opener_bypasses_system_proxy` PASSED
  - `test_all_asset_stamps_are_well_formed` PASSED

## 1. 后端测试

- 工作目录：`源码工作区\v0714-independent-20261024\02_后端\homework_web`
- 命令：`D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe manage.py test dashboard telemetry -v 1`
- 退出码：**0**
- 耗时：158.9 秒
- 结果：**518 个测试，全部通过**（`Ran 518 tests in 156.862s` / `OK`；`Found 518 test(s). System check identified no issues (0 silenced).`）
- 关键输出行与上一轮一致：测试中出现 `Review data query failed: database_unavailable` 警告（测试库隔离下的预期现象，不影响通过）。

## 2. 学生端测试

- 工作目录：`源码工作区\v0714-independent-20261024`
- 命令：`D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe -m pytest 03_前端\tests -q`
- 退出码：**0**
- 耗时：10.1 秒
- 结果：**328 passed in 9.48s**（上一轮 326 passed + 2 failed；版本戳统一为 `20261120-v016` 后两失败消除）

## 3. 联调测试

- 工作目录：`源码工作区\v0714-independent-20261024`
- 命令：`D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe -m pytest 04_测试与联调\tests -q`
- 退出码：**0**
- 耗时：257.0 秒
- 结果：**987 passed, 11 skipped, 4 subtests passed in 256.23s**（上一轮 984 passed + 3 failed）
- 测试隔离说明（回应反馈第 4 点）：本次跑的是**全量** `04_测试与联调\tests`，不是只跑失败用例；3 个曾失败用例在精确复跑（00 作业）和全量套件里都通过，未观察到前序 monkeypatch 导致的全量差异。

## 4. 版本一致性

- 工作目录：`源码工作区\v0714-independent-20261024`
- 命令：`D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe tools\release\make_manifest.py --check-only`
- 退出码：**0**
- 耗时：0.3 秒
- 结果：**通过**（`校验通过，--check-only，未写文件`）
- 关键输出行（与上一轮一致，未变）：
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
- 工具：`tools\verify\check_episode_md.py`（本轮已修复输出编码，见顶部）

### 5a. 正向样例（严格体检）

- 命令：`python tools\verify\check_episode_md.py D:\Dev\StudyCheck\docs\evidence\SC-42\generated_10ep --strict`
- 退出码：**0**
- 耗时：0.1 秒
- 关键输出：`[通过] 26-E2E-001_SC42…md：10 集，ERROR 0，WARN 0`；合计 1 份，ERROR 0，WARN 0。

### 5b. 正向样例（远端核对，固定 fixture）

- 命令：`python tools\verify\check_episode_md.py D:\Dev\StudyCheck\docs\evidence\SC-42\generated_10ep --verify-remote --remote-fixture D:\Dev\StudyCheck\docs\evidence\SC-41\remote-fixture.json --strict`
- 退出码：**0**
- 耗时：0.1 秒
- 关键输出：远端核对通过（fixture 模式，不依赖外网）；`[出稿校验] 远端校验通过，允许出稿`。

### 5c. 负向样例（P008/P035 错链，必须报红）

- 命令：`python tools\verify\check_episode_md.py D:\Dev\StudyCheck\docs\evidence\SC-41\negative_wrong_link.md --verify-remote --remote-fixture D:\Dev\StudyCheck\docs\evidence\SC-41\remote-fixture.json`
- 退出码：**1**（预期：负向样例报红，退出码非 0 即为体检通过）
- 耗时：0.2 秒
- 关键输出：`[失败] negative_wrong_link.md：11 集，ERROR 2，WARN 1`；`✗ P008 …` / `✗ P035 …` 两行正常打印，**无 UnicodeEncodeError**（编码修复在全量运行中得到验证）；`[出稿拦截] 远端校验未通过 2 项，禁止出稿（EXIT=1）`。

## 6. gitleaks

- 工作目录：`D:\Dev\StudyCheck`
- 命令：`tmp\m1-gitleaks\gitleaks.exe detect --source . --log-opts=--all --report-format json -r tmp\m1-gitleaks\local-ci-rerun-20261201.json --redact`
- 退出码：**0**
- 耗时：4.7 秒
- 结果：**104 commits scanned，~124.68 MB，no leaks found**；JSON 报告 findings 为 0。
- 基线：仓库根 `.gitleaksignore` 当下实查 **215 行**（未改动）。

## Gate 1 结论

**本地 PASS，remote BLOCKED** —— 本地六类作业全部通过，上一轮 5 个测试失败全部消除（精确复跑 6/6 + 全量套件全绿）；按任务要求，Gate 1 仍只能标“本地 PASS，remote BLOCKED”，不能判整门禁 PASS。remote 侧待主控确认。
