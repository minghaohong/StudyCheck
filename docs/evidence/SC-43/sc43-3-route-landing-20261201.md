# SC-43-3 路由落盘改判证据（2026-12-01）

> 分支 `release/0.13.0`｜HEAD `b423cca`｜落盘人：主控（红级文件，agent 未碰）
> 改判：SC-43-3 BLOCKED → PASS；SC-43 卡 BLOCKED → PASS（4/4）

## 1. 落了什么

文件：`源码工作区/v0714-independent-20261024/02_后端/homework_web/dashboard/urls.py`（红级）

- 落盘前 153 行，落盘后 168 行，diff +15 行 / -0 行（三条路由合计；本机副本 `~/workspace/pdf100/routes-live/urls.py.landed`，diff 已核对）。
- 改动 1：顶部 import 行之后另起一行（第 4 行）：`from . import difficulty_views`。
- 改动 2：MD 库路由组 publish 行之后新增一行（第 33 行）：

```python
path("teacher/md-library/difficulty/", difficulty_views.difficulty_board, name="teacher-md-difficulty"),
```

`"difficulty"` 不是整数，不与 `teacher/md-library/<int:item_id>/...` 冲突；不改动现有三条 MD 库路由。

- 落盘脚本：`~/workspace/pdf100/routes/land_SC-43-3.py`（主控执行，幂等：路由名已存在则跳过；落盘后自校验重读断言 + compile）。
- 裁决：`plans/REQ-SC43-routes.md` 已闭合（路由落盘）。

## 2. 验证（MING，2026-12-01）

验证日志：`~/workspace/pdf100/routes-live/verify-routes-20261201.log`（MING 后台 `run_verify.ps1` 全量输出，总 exit=0）。
工作目录：`D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\02_后端\homework_web`；
Python：`D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe`；
环境变量（run_verify.ps1 实测值）：DJANGO_SECRET_KEY='test-only-routes-verify-20261201'，DJANGO_DEBUG='false'，测试库 `C:\Users\hong2\land_routes\test_verify.sqlite3` / `test_verify_review.sqlite3`（真实 DB 未碰）。

| 步骤 | 命令 | 结果 |
|---|---|---|
| manage.py check | `python.exe manage.py check` | `System check identified no issues (0 silenced).` exit=0 |
| 视图测试 | `python.exe manage.py test dashboard.tests_difficulty_views -v 1` | Ran 6 tests in 0.139s，OK，exit=0 |
| 路由反查 | `python.exe manage.py shell -c "from django.urls import reverse; print(reverse('teacher-md-difficulty'))"` | 输出 `/teacher/md-library/difficulty/`，exit=0 |

6 例覆盖：`test_board_renders_groups`（200、含“A 档”、两条目标题、“共 2 份资料”、空组保留展示）、`test_falls_back_to_source_markdown_for_old_items`（老条目无汇总时现算回退）等（见 plans/SC-43-verify.md #3）。
注：日志里 "Creating test database" 一行的 NativeCommandError 是 PowerShell 转 stderr 的显示 artifact，退出码为 0、OK 已打印，不影响结论。

## 3. 口径区分（不要夸大）

- `tests_difficulty_views` 用 RequestFactory 直接调 `difficulty_board`，不经过路由：跑绿只证明视图 + 分组渲染，不直接证明路由。
- 路由本身由两项证实：① `reverse()` 是对真实 urlconf 跑的，命中 `/teacher/md-library/difficulty/`；② `manage.py check` 全量 import 真实 urlconf，0 issues。
- 残留：教师浏览器真机目视（A/B/C/未分档四组齐全、空组保留标题）仍未做，列为后续复验，不阻塞本项（主控本次改判口径）。
- verify 口径说明：SC-43-3 在 verify 口径下此前已是 PASS（视图 + 测试已验），本次落盘只改 PDF 口径 BLOCKED → PASS；verify 重算数字只因 SC-14-3 一项变化。

## 4. 未追踪文件提醒

- `dashboard/difficulty_views.py`、`dashboard/tests_difficulty_views.py` 与模板 `templates/dashboard/teacher_md_difficulty.html` 目前是 git 未追踪文件（`??`，2026-12-01 20:xx `git status --porcelain` 核实）；`dashboard/urls.py` 为 M（本次唯一改动的已追踪文件）。
- 落盘只在 MING 本机有效：提交时需一并 `git add` 上述三个未追踪文件，否则新环境 import 路由模块会失败。但提交本身不在本次任务内，等铭浩定（README 徽章改动与工作区未提交改动一并押后，2026-12-01 10:39 铭浩令）。

## 5. 改判

- SC-43-3：BLOCKED → PASS（2026-12-01，三路由落盘同步）。
- SC-43 卡：BLOCKED → PASS（#1/#2/#3/#4 全 PASS）。
