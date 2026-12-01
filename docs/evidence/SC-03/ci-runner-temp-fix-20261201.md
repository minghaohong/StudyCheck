# SC-03 CI 首次运行失败修复：job 级 env 的 runner 上下文不可用

- 日期：2026-12-01
- 仓库：minghaohong/StudyCheck（GitHub 公开仓，默认分支 main）
- 分支：release/0.13.0，HEAD b423cca（`交接收口: 长文本彻底脱敏+基线224，Gate6保持0泄露`）
- 失败 run：46561816211（https://github.com/minghaohong/StudyCheck/actions/runs/46561816211）
- 修复文件：`.github/workflows/ci.yml`（唯一改动文件；另加本证据 1 份）
- 状态：已修复、已落盘、未提交（提交押后令仍在）；**未 push，未重跑，CI 是否变绿未知**

## 1. 根因

`.github/workflows/ci.yml` 里两个 job（backend-tests、frontend-tests）的 job 级 `env:` 用了 `${{ runner.temp }}`：

- 第 42 行：`DJANGO_DATABASE_PATH: ${{ runner.temp }}/m3_ci_accounts.sqlite3`
- 第 43 行：`REVIEW_DATABASE_PATH: ${{ runner.temp }}/m3_ci_review_results.sqlite3`
- 第 70、71 行：frontend-tests 里同样的两行

`runner` 上下文在 job 级 `env:` 里不可用（该上下文只在 `run` / `uses` 步骤一级可用）。GitHub 在处理 workflow 文件时直接报错，run 0 秒失败、0 个 job、没有任何 job 日志。

文件本身没别的问题：YAML 合法、无 BOM、无 Tab、LF 换行；修复前工作树里的文件与 HEAD blob 一致（`git diff -- .github/workflows/ci.yml` 为空，修复前已核对）。

## 2. GitHub 原文报错

GitHub 页面报错（主控 2026-12-01 核实，逐字）：

```
(Line: 42, Col: 29): Unrecognized named-value: 'runner'. Located at position 1 within expression: runner.temp
```

另 43、70、71 行同错。

API 实测核对（2026-12-01，公开仓免鉴权接口）：

- run 46561816211：`event=push`，`head_branch=release/0.13.0`，`head_sha=b423cca`（= 本地 HEAD），`run_number=1`（该 workflow 在仓库里的第 1 次运行），`status=completed`，`conclusion=failure`，`created_at=updated_at=2026-12-01T02:32:10Z`（北京时间 10:32:10；与口头说的 10:37 差约 5 分钟，以 API 时间为准）
- jobs：`total_count=0`；check-runs：0 个（处理级失败，未产生任何 check run，页面上无 job 日志可看）
- 全仓库仅此 1 个 run；仓库 `pushed_at=2026-12-01T02:31:58Z`（run 创建于 push 后 12 秒）
- 注：处理级失败的报错只在 GitHub 页面上可见，API 的 jobs/check-runs 里拉不到这段文字，故上文报错以主控核实的页面原文为准

## 3. 修复

只改 `.github/workflows/ci.yml` 一个文件：

- 两处 job 的 `DJANGO_DATABASE_PATH` / `REVIEW_DATABASE_PATH` 从 job 级 `env:` 里拿掉；
- 改为在 3 个测试步骤的 `run` 脚本（pwsh，windows-latest 默认 shell）开头用 `$env:RUNNER_TEMP` 拼出：
  - `$env:DJANGO_DATABASE_PATH = "$env:RUNNER_TEMP\m3_ci_accounts.sqlite3"`
  - `$env:REVIEW_DATABASE_PATH = "$env:RUNNER_TEMP\m3_ci_review_results.sqlite3"`
- `DJANGO_SECRET_KEY`（测试专用假密钥，原文不动）与 `DJANGO_DEBUG: "false"` 仍放 job 级 env（纯字符串，无表达式）；
- 其余步骤（checkout / setup-python / 安装 / 测试命令）一字不动；`on:` 触发器未改；version-consistency 与 md-check 两个 job 未动。

完整 diff（修复前 -> 修复后，本地 `diff -u` 实测输出）：

```diff
--- /tmp/ci-orig-check.yml
+++ /tmp/ci.yml
@@ -39,8 +39,6 @@
     env:
       DJANGO_SECRET_KEY: "ci-test-only-dummy-secret-key-not-for-production-0123456789abcdef0123456789"
       DJANGO_DEBUG: "false"
-      DJANGO_DATABASE_PATH: ${{ runner.temp }}/m3_ci_accounts.sqlite3
-      REVIEW_DATABASE_PATH: ${{ runner.temp }}/m3_ci_review_results.sqlite3
     steps:
       - uses: actions/checkout@v4
       - uses: actions/setup-python@v5
@@ -58,7 +56,10 @@
           }
       - name: 后端测试
         working-directory: 源码工作区/v0714-independent-20261024/02_后端/homework_web
-        run: python manage.py test dashboard
+        run: |
+          $env:DJANGO_DATABASE_PATH = "$env:RUNNER_TEMP\m3_ci_accounts.sqlite3"
+          $env:REVIEW_DATABASE_PATH = "$env:RUNNER_TEMP\m3_ci_review_results.sqlite3"
+          python manage.py test dashboard
 
   frontend-tests:
     name: 学生端 + 联调测试（pytest）
@@ -67,8 +68,6 @@
     env:
       DJANGO_SECRET_KEY: "ci-test-only-dummy-secret-key-not-for-production-0123456789abcdef0123456789"
       DJANGO_DEBUG: "false"
-      DJANGO_DATABASE_PATH: ${{ runner.temp }}/m3_ci_accounts.sqlite3
-      REVIEW_DATABASE_PATH: ${{ runner.temp }}/m3_ci_review_results.sqlite3
     steps:
       - uses: actions/checkout@v4
       - uses: actions/setup-python@v5
@@ -86,10 +85,16 @@
           }
       - name: 学生端测试（03_前端/tests）
         working-directory: 源码工作区/v0714-independent-20261024
-        run: python -m pytest 03_前端/tests -q
+        run: |
+          $env:DJANGO_DATABASE_PATH = "$env:RUNNER_TEMP\m3_ci_accounts.sqlite3"
+          $env:REVIEW_DATABASE_PATH = "$env:RUNNER_TEMP\m3_ci_review_results.sqlite3"
+          python -m pytest 03_前端/tests -q
       - name: 联调测试（04_测试与联调/tests）
         working-directory: 源码工作区/v0714-independent-20261024
-        run: python -m pytest 04_测试与联调/tests -q
+        run: |
+          $env:DJANGO_DATABASE_PATH = "$env:RUNNER_TEMP\m3_ci_accounts.sqlite3"
+          $env:REVIEW_DATABASE_PATH = "$env:RUNNER_TEMP\m3_ci_review_results.sqlite3"
+          python -m pytest 04_测试与联调/tests -q
```

## 4. 验证

本地实测（修复后文件，逐项拉回核对过，非脚本自报）：

- YAML 能解析（PyYAML 6.0.1 `yaml.safe_load` 通过）；4 个 job 齐全（backend-tests / frontend-tests / version-consistency / md-check）；`on.push.branches` 仍为 `[main]`，触发器未变
- 全文 grep：`${{` 出现 0 次；`runner.` 出现 0 次
- `$env:RUNNER_TEMP` 出现 6 次，只在 3 个测试步骤的 `run` 脚本内：行 60-61（后端测试）、行 89-90（学生端测试）、行 95-96（联调测试）
- job 级 env 核对：两个 job 均只剩 `DJANGO_SECRET_KEY`（原文不动）+ `DJANGO_DEBUG: "false"`；3 条测试命令原文一字未变
- 文件格式：7997 字节（修复前 7755 字节），UTF-8 无 BOM，CRLF 0，TAB 0
- MING 落盘校验：`certutil` SHA256 `6276a6a123d680a4e0a4769e47f4c7858fcdd7df85930e50cc2fa2f02c7f2d07`，与本地修复后文件逐字节一致；`git diff --stat`：1 file changed, 12 insertions(+), 7 deletions(-)；`git status` 仅 ci.yml 新增修改（其余工作树改动为本次任务前已存在，未动）

本地无法跑 GitHub Actions，**不声称 CI 已通过**。根因消除与否，最终以 push 后 Actions 重跑结果为准。

## 5. 触发机制调查：push 到 release/0.13.0 为什么触发了 CI

事实（API 实测）：

- run 46561816211 确实是 `push` 事件触发，`head_branch=release/0.13.0`，`head_sha=b423cca`，且是全仓库唯一的一次 run（`run_number=1`）。
- 但 ci.yml 的 `on.push.branches` 只有 `[main]`；按 GitHub 文档的 filter 规则（push 只在分支匹配 `branches` 时运行），这次 push 本不应触发。
- 另：`origin/main` 上根本没有 `.github/workflows/ci.yml`（`git ls-tree -r origin/main` 无 `.github`，`git show origin/main:.github/workflows/ci.yml` 报错）；该 workflow 从未上过默认分支。

候选解释（均未获官方文档逐字证实，按可能性排序；外部无法进一步断定）：

1. 首次注册/验证运行：这是 GitHub 第一次见到这个 workflow（`run_number=1`，此前从未注册、从未跑过）。GitHub 在首次收到含新 workflow 文件的 push 时注册该 workflow 并生成一次运行来处理/校验文件，这次初始处理不走常规分支过滤；文件级表达式错误正是在处理阶段抛出的（0 job、0 秒失败、check-run 为 0），与此吻合。
2. 过滤器取自默认分支副本：触发判断读的是默认分支上的 workflow 文件副本，而 main 上根本没有这个文件，无过滤器可供排除，等同于不过滤；与“main 上无 ci.yml”吻合。

两种解释都指向同一前提：workflow 从未上过默认分支。但它们对“修复后再次 push 到 release/0.13.0 是否触发”给出相反预测：

- 解释 1 预测**不再触发**（workflow 已注册，后续走常规过滤，`[main]` 会拦住 release/0.13.0 的 push）；
- 解释 2 预测**继续触发**（main 上仍无此文件，前提未变）。

结论：修复后的 push 本身就是判别实验，事先无法断定。

- 若触发：解释 2 成立，且 CI 得以重跑验证（最好结果）。
- 若不触发：属正常过滤行为（符合文档），CI 验证需另寻触发方式。备选（均需另行批准，本次未做、未改）：一是 workflow 已有过一次运行的前提下，用 `gh workflow run ci.yml --ref release/0.13.0` 做 API 手动触发（据文档及第三方实测总结，一次运行之后可对任意分支 dispatch，即使文件不在默认分支）；二是把触发分支改成含 release/0.13.0（改 `on:`，需批准）。

`on:` 触发器本次未改。

## 6. SC-03-1 结论：PR 无比较基准，无法执行

核实（本地 + GitHub API）：

- 本地：`git merge-base HEAD origin/main` 为空；HEAD b423cca，origin/main 599f99a（main 仅 3 个提交：599f99a / 5fb4e2e / 8e894d1）。
- GitHub compare API：`GET /repos/minghaohong/StudyCheck/compare/main...release/0.13.0` 返回 404，`message: "No common ancestor between main and release/0.13.0."`，`merge_base_commit: null`。
- 结论：本地 release/0.13.0 与远端 main 无共同祖先，GitHub 上没有比较基准，无法开出有意义的 PR；SC-03-1 验收项“故意失败测试 PR 显示红色无法合并”在当前分支结构下**无法执行**——不是代码问题，是分支历史结构问题。
- 未尝试建 PR。
- 解决方向（仅建议，需定夺）：把 release/0.13.0 的内容以 main 为基底重建/变基，或先把 release/0.13.0 合并进 main 使两者产生共同祖先，再开 PR；或改验收方式（不走 PR，改用 push 触发的 run 红绿做等价验证——但本次 push 的触发机制本身也不确定，见第 5 节）。

## 7. 闭合条件与改判建议

- 仍需 push + Actions 重跑变绿才能闭合本次修复；在此之前，**SC-03-1 / SC-03-2 / SC-03-3、SC-23-2、SC-41-4、SC-45-6、Gate 1 仍是 BLOCKED**。
- 其中 SC-03-1 即使 CI 变绿也不能单靠变绿翻盘，还需先解决第 6 节的分支结构问题（或改验收方式并获批）。
- 改判建议只写在本证据与本次回报里；**未改 `docs/evidence/PDF_COVERAGE_20261201.json/.md`**（总协调统一落盘）。

## 8. 本次改动范围

- 改：`.github/workflows/ci.yml`（1 个文件，见第 3 节 diff）
- 新增：本证据 `docs/evidence/SC-03/ci-runner-temp-fix-20261201.md`
- 未做：未提交 git；未改触发器；未碰红级文件；未动生产；未生成/停用令牌；未建 PR；未碰 `docs/handover/*`；未改 `docs/evidence/PDF_COVERAGE_20261201.json/.md`
