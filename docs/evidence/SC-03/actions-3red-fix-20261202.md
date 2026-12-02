# Actions 三红修复落盘 + SC-03 裁决改判（2026-12-02）

- 首跑：run 46808910637（head 890c514，2026-12-02T04:18:29Z，手动 dispatch，1 绿 3 红，总耗时 8 分 25 秒）。
  链接：https://github.com/minghaohong/StudyCheck/actions/runs/46808910637
- 诊断：三红全部是既有 CI 设计问题，与 958b595→890c514 落盘的 5 份补丁无关
  （触发文件 ci.yml、make_manifest.py、两个 conftest 在两提交间 0 改动）。
  诊断报告：`~/workspace/actions-diag-20261202/ACTIONS-3RED-DIAGNOSIS-20261202.md`
  （VM 侧；日志 `logs/run-46808910637.log`，1077 行）。

## 首跑逐作业结果

| 作业 | 结果 | 关键事实 |
|---|---|---|
| 后端测试（manage.py test dashboard） | success | Ran 608 tests in 421.270s，OK (skipped=1) |
| MD 体检（SC-41/SC-42 真门禁） | failure（约 13 秒） | 正向样例 10 集 ERROR 0/WARN 0；负向样例正确报红（P008/P035，ERROR 2/WARN 1）；步骤打印“md-check 通过”后仍 exit 1——负向校验的 exit 1 被 runner 追加行 `exit $LASTEXITCODE` 当成步骤失败 |
| 版本一致性（make_manifest.py --check-only） | failure（约 13 秒） | 找不到 `03_前端/storage/_build_version.py`：该文件被 `03_前端/.gitignore` 排除（生成文件），runner 全新 checkout 必然缺失 |
| 学生端 + 联调测试（pytest） | failure（约 66 秒） | `pytest 03_前端/tests -q` 在收集 `tests/playback_suite` 时触发 conftest.py:37 隔离闸 RuntimeError，0 个测试执行；`04_测试与联调/tests` 那步因前一步失败根本没跑到 |

## 三处修复落盘（本轮，HEAD 890c514 → 待提交）

| # | 修复 | 文件 | 落盘核对 |
|---|---|---|---|
| F1 | md-check 作业末尾（:169 行后）加 1 行 `exit 0` | `.github/workflows/ci.yml` | 归一化 sha256 `583336ad…`（F1 后） |
| F2 | version-consistency 作业新增一步按 `build_exe.ps1` L42–46 格式生成 `storage/_build_version.py`（读 `03_前端/VERSION`，写 `APP_VERSION` / `APP_CHANNEL = "stable"`），检查命令从 `make_manifest.py --check-only` 换成仓库自带的 `verify_version.py`（硬错误 exit 1、仅警告 exit 2，当前清单已是最新所以应 exit 0；未加容忍）；作业名同步改为“版本一致性（verify_version.py）” | `.github/workflows/ci.yml` | 归一化 sha256 `85de6d61…`（F1+F2 后） |
| F3 | `03_前端/tests/playback_suite/conftest.py:36` 闸两边都 resolve；`03_前端/tests/conftest.py:22` 的 `collect_ignore_glob` 从 `["playback_suite/*"]` 改成 `["playback_suite"]` | 两个 conftest | 归一化 sha256 `a63e22ef…` / `3bd0949e…` |

- 落盘方式：备份原件 → `git apply` → 拉回逐字节核对（ALL APPLIED+VERIFIED），三份全过；
  备份在 MING `C:\Users\hong2\actions-fix-20261202\backup\F1|F2|F3`。
- 未动：SC-21-3、gitleaks 正式版、A21 mcp.json、KI-10、SC-11-1、webhook、R5、催人；
  未发版、未部署、未动生产服务与数据库、未停旧令牌、未删东西、未碰 `docs/handover/*`；
  ci.yml 触发分支未动（仍只触发 main，本次仍是手动 dispatch）。

## SC-03 裁决改判（铭浩 2026-12-02 点选“按建议执行”）

裁决口径：BLOCKED = 判据尚未能被检验（前置条件缺失）；FAIL = 跑过/验过，判据不满足；PASS = 判据验过且满足。
卡级状态取下属条目最差者。

| 条目 | 改判 | 理由 |
|---|---|---|
| SC-03-1 故意失败测试 PR 显示红色无法合并 | 维持 BLOCKED | 首跑是手动 dispatch，无 PR、无分支保护配置（ci.yml 头注：main 保护待组织仓库建好后配置），判据从未被检验 |
| SC-03-2 恢复后 CI 绿，日志含学生端和后端测试数 | BLOCKED→FAIL | 首跑已检验：CI 不绿（3 红 1 绿），判据“CI 绿”不满足。红的原因是 CI 步骤设计缺陷，不是产品测试失败——后端 608 通过、MD 检查内容本身全过——但判据是 CI 结果，失败就是失败；三份修复落盘 + 重跑翻绿后可再改判 |
| SC-03-3 CI 单次运行不超过 20 分钟 | BLOCKED→PASS | 首跑已计时：全程 8 分 25 秒，最长作业后端 421 秒 ≈ 7 分钟，四作业均在 20 分钟 timeout 内 |
| SC-23-2 测试进入 CI | BLOCKED→PASS | 首跑已检验：后端作业 `manage.py test dashboard` 远端跑通，608 tests OK，含 SC-23 的 dashboard 完成率测试 |
| SC-41-4 CI 中只对改动过的 MD 运行 | 维持 BLOCKED | (a) MD 体检进 CI——首跑已跑，内容检查全过，但作业因 exit 码逻辑红了；(b)“只对改动过的 MD”（paths 过滤）——ci.yml 的 md-check 作业无 paths 过滤，仍未证 |

- 卡级：SC-03 BLOCKED→FAIL、SC-23 BLOCKED→PASS、SC-41 维持 BLOCKED。
- 门禁：Gate 1“CI 全绿；两端测试通过数 ≥ 上版”BLOCKED→FAIL（首跑已检验且不绿；后端 608 ≥ 本地 518 满足，前端 0 执行 vs 本地 328 不满足）。
- 数字对照（各独立重算两遍）：PDF 87/1/21/0/19 = 79.8% → **89/2/18/0/19 = 81.7%**；
  verify 86/2/26/0/10 = 75.4% → **88/3/23/0/10 = 77.2%**；门禁 3/2/3 → **3/3/2**，仍 NOT READY。
- 重跑验证：对新 HEAD 手动 dispatch 一次，见本轮执行记录（总协调交回报告）。
