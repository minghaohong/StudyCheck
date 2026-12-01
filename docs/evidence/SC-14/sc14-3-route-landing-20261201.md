# SC-14-3 路由落盘改判证据（2026-12-01）

> 分支 `release/0.13.0`｜HEAD `b423cca`｜落盘人：主控（红级文件，agent 未碰）
> 改判：SC-14-3 BLOCKED → PASS；SC-14 卡 BLOCKED → PASS（5/5）

## 1. 落了什么

文件：`源码工作区/v0714-independent-20261024/02_后端/homework_web/dashboard/urls.py`（红级）

- 落盘前 153 行，落盘后 168 行，diff +15 行 / -0 行（三条路由合计；本机副本 `~/workspace/pdf100/routes-live/urls.py.landed`，diff 已核对）。
- 改动 1：顶部 import 行（第 3 行）按字母序加入 `learning_record_views`。
- 改动 2：SC-34 区块之后追加 SC-14 路由块（第 59-66 行，8 行）：

```python
path(
    "teacher/api/learning-records/<str:student_id>/week-pack",
    learning_record_views.week_pack,
    name="teacher-api-learning-records-week-pack",
),
```

- 落盘脚本：`~/workspace/pdf100/routes/land_SC-14-3.py`（主控执行，幂等：路由名已存在则跳过；落盘后自校验重读断言 + compile）。
- 裁决：`plans/REQ-SC14-ROUTE.md` 已闭合（路由落盘）。

## 2. 验证（MING，2026-12-01）

验证日志：`~/workspace/pdf100/routes-live/verify-routes-20261201.log`（MING 后台 `run_verify.ps1` 全量输出，总 exit=0）。
工作目录：`D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\02_后端\homework_web`；
Python：`D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe`；
环境变量（run_verify.ps1 实测值）：DJANGO_SECRET_KEY='test-only-routes-verify-20261201'，DJANGO_DEBUG='false'，测试库 `C:\Users\hong2\land_routes\test_verify.sqlite3` / `test_verify_review.sqlite3`（真实 DB 未碰）。

| 步骤 | 命令 | 结果 |
|---|---|---|
| manage.py check | `python.exe manage.py check` | `System check identified no issues (0 silenced).` exit=0 |
| 端点测试 | `python.exe manage.py test dashboard.tests_learning_record -v 1` | Ran 15 tests in 3.297s，OK，exit=0 |
| 路由反查 | `python.exe manage.py shell -c "from django.urls import reverse; print(reverse('teacher-api-learning-records-week-pack', kwargs={'student_id':'stu-001'}))"` | 输出 `/teacher/api/learning-records/stu-001/week-pack`，exit=0 |

15 例覆盖：教师/管理员 200、包内恒 7 个 MD、文件名含学生与周起止、未登录 302、学生 403、不存在学生 404、非法 week_start 400、POST 405（见 plans/SC-14-verify.md #3）。
注：日志里 "Creating test database" 一行的 NativeCommandError 是 PowerShell 转 stderr 的显示 artifact，退出码为 0、OK 已打印，不影响结论。

## 3. 口径区分（不要夸大）

- `tests_learning_record.py` 用临时 urlconf（同形路由）：跑绿只证明视图 + 路由形态，不直接证明真实 urlconf。
- 路由本身由两项证实：① `reverse()` 是对真实 urlconf 跑的，命中 `/teacher/api/learning-records/stu-001/week-pack`；② `manage.py check` 全量 import 真实 urlconf，0 issues。
- 残留：教师端浏览器 GUI 真下载仍未验，列为后续复验，不阻塞本项（主控本次改判口径：路由落盘 + 端点测试 + 真实 urlconf 反查即闭合）。

## 4. 未追踪文件提醒

- `dashboard/learning_record_views.py` 与 `dashboard/tests_learning_record.py` 目前是 git 未追踪文件（`??`，2026-12-01 20:xx `git status --porcelain` 核实）；`dashboard/urls.py` 为 M（本次唯一改动的已追踪文件）。
- 落盘只在 MING 本机有效：提交时需一并 `git add` 上述两个未追踪文件，否则新环境 import 路由模块会失败。但提交本身不在本次任务内，等铭浩定（README 徽章改动与工作区未提交改动一并押后，2026-12-01 10:39 铭浩令）。

## 5. 改判

- SC-14-3：BLOCKED → PASS（2026-12-01，三路由落盘同步）。
- SC-14 卡：BLOCKED → PASS（#1/#2/#3/#4/#5 全 PASS）。
