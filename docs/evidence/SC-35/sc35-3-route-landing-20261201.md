# SC-35-3 路由落盘改判证据（2026-12-01）

> 分支 `release/0.13.0`｜HEAD `b423cca`｜落盘人：主控（红级文件，agent 未碰）
> 改判：SC-35-3 BLOCKED → PASS；SC-35 卡仍 BLOCKED（SC-35-1 正确率无逐题数据未动）

## 1. 落了什么

文件：`源码工作区/v0714-independent-20261024/02_后端/homework_web/dashboard/urls.py`（红级）

- 落盘前 153 行，落盘后 168 行，diff +15 行 / -0 行（三条路由合计；本机副本 `~/workspace/pdf100/routes-live/urls.py.landed`，diff 已核对）。
- 改动 1：顶部 import 行（第 3 行）按字母序加入 `learning_dashboard_views`。
- 改动 2：`path("api/assignments/insights/", ...)` 一行之后插入 SC-35 路由块（第 40-44 行，5 行），排在 `api/assignments/<str:assignment_id>/` 之前，与 `teacher/api/student-submissions` 前缀不同，无冲突：

```python
path("api/student/learning-dashboard", learning_dashboard_views.student_learning_dashboard, name="student-learning-dashboard"),
```

- 落盘脚本：`~/workspace/pdf100/routes/land_SC-35-3.py`（主控执行，幂等：路由名已存在则跳过；落盘后自校验重读断言 + compile）。
- 裁决：`plans/REQ-SC35-ROUTE.md` 已闭合（路由落盘）。

## 2. 验证（MING，2026-12-01）

验证日志：`~/workspace/pdf100/routes-live/verify-routes-20261201.log`（MING 后台 `run_verify.ps1` 全量输出，总 exit=0）。
工作目录：`D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\02_后端\homework_web`；
Python：`D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe`；
环境变量（run_verify.ps1 实测值）：DJANGO_SECRET_KEY='test-only-routes-verify-20261201'，DJANGO_DEBUG='false'，本组测试改用 DJANGO_DATABASE_PATH='D:\r2\sc35\test_route.sqlite3'、REVIEW_DATABASE_PATH='D:\r2\sc35\no-such-review.db'（真实 DB 未碰）。

| 步骤 | 命令 | 结果 |
|---|---|---|
| manage.py check | `python.exe manage.py check` | `System check identified no issues (0 silenced).` exit=0 |
| 端点测试 | `python.exe manage.py test dashboard.tests_student_token_scope -v 1` | Ran 9 tests in 4.106s，OK，exit=0 |
| 路由反查 | `python.exe manage.py shell -c "from django.urls import reverse; print(reverse('student-learning-dashboard'))"` | 输出 `/api/student/learning-dashboard`，exit=0 |

9 例覆盖：A 令牌取 A 数据 200（只含 A 的行：2 条记录、完成率 50.0%、低分风险 1 条）、B 令牌取 B 数据 200（完成率 100.0%、无风险）、**A 令牌请求 B 的数据 403**（姓名与学校参数都测）、撤销后 401、无令牌 401、空 Bearer、伪造令牌 401、教师令牌 403、指定作业只返回该作业（key-A 100.0% / key-B 0.0% / 未知作业 404）、正确率一律 None（见 plans/SC-35-verify.md §SC-35-3）。
注：日志里 "Creating test database" 一行的 NativeCommandError 是 PowerShell 转 stderr 的显示 artifact，退出码为 0、OK 已打印，不影响结论。

## 3. 口径区分（不要夸大）

- `tests_student_token_scope.py` 用临时 urlconf（同形路由）：跑绿只证明视图 + 路由形态，不直接证明真实 urlconf。
- 路由本身由两项证实：① `reverse()` 是对真实 urlconf 跑的，命中 `/api/student/learning-dashboard`；② `manage.py check` 全量 import 真实 urlconf，0 issues。
- 残留：测试在真实 urlconf 下重跑尚未做（是否把测试文件内的临时 urlconf 改回真实 urlconf 由主控定，见 REQ 文件 §四），列为后续复验，不阻塞本项（主控本次改判口径）。
- verify 口径说明：SC-35-3 在 verify 口径下此前已是 PASS（端点 + 测试已验），本次落盘只改 PDF 口径 BLOCKED → PASS；verify 重算数字只因 SC-14-3 一项变化。

## 4. 未追踪文件提醒

- `dashboard/learning_dashboard_views.py` 与 `dashboard/tests_student_token_scope.py` 目前是 git 未追踪文件（`??`，2026-12-01 20:xx `git status --porcelain` 核实）；`dashboard/urls.py` 为 M（本次唯一改动的已追踪文件）。
- 落盘只在 MING 本机有效：提交时需一并 `git add` 上述两个未追踪文件，否则新环境 import 路由模块会失败。但提交本身不在本次任务内，等铭浩定（README 徽章改动与工作区未提交改动一并押后，2026-12-01 10:39 铭浩令）。

## 5. 改判

- SC-35-3：BLOCKED → PASS（2026-12-01，三路由落盘同步）。
- SC-35 卡：仍 BLOCKED（#1 正确率无逐题数据，#2/#3/#4 PASS）。
