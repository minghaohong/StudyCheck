# SC-23-1 复核证据 · 三处数值一致（2026-12-01）

- 复核人：SC-23 复核 worker（A2 组，只复核）
- 仓库：`D:\Dev\StudyCheck`，分支 `release/0.13.0`，HEAD `b423ccafbf523364aa011384e00d2d67401a6b77`
- 原结论：FAIL（progress.py / roster_progress.py 无 completion_rate）→ **本次复核：PASS**
- 依据文件：`源码工作区/v0714-independent-20261024/02_后端/homework_web/dashboard/` 下
  `selectors.py` / `analytics.py` / `reports.py` / `group_learning_analytics.py`

## 结论

完成率单一实现在位，10 处看板调用点全部收敛于它；71 测试实跑全绿。判 **PASS**。

## 唯一实现（已读源码）

`dashboard/selectors.py:68`：

```python
def completion_rate(done, total):
    denominator = _count(total)
    if not denominator:
        return None
    return round(100 * _count(done) / denominator, 1)
```

`_count` 统一集合（set/list/tuple/dict 按长度计）与数字入参；分母 0 返回 `None`
（不是 0.0）；否则 `round(100 * n / d, 1)`。与旧内联写法的分母非 0 数值逐值一致。

## 10 处调用点（本次用 git grep 全仓复核，与审计 JSON 一致）

| # | 文件 | 行 | 调用 |
|---|---|---|---|
| 1 | dashboard/selectors.py | 303 | `completion_rate(matrix_cells_done, matrix_cells_total)`（日矩阵） |
| 2 | dashboard/analytics.py | 207 | `selectors.completion_rate(submitted_count, student_rows)`（总览） |
| 3 | dashboard/analytics.py | 251 | `selectors.completion_rate(len(done & target_set) if target_set else len(done), total)`（作业对比） |
| 4 | dashboard/analytics.py | 271 | `selectors.completion_rate(len(done), total)`（本地导入作业对比） |
| 5 | dashboard/analytics.py | 294 | `selectors.completion_rate(len(done), eligible_members)`（分组对比） |
| 6 | dashboard/reports.py | 306 | `selectors.completion_rate(len(submitted), students)`（总览） |
| 7 | dashboard/reports.py | 452 | `selectors.completion_rate(len(done), members)`（分组对比） |
| 8 | dashboard/reports.py | 475 | `selectors.completion_rate(len(done & scope) if scope else len(done), total)`（作业对比） |
| 9 | dashboard/group_learning_analytics.py | 61 | `completion_rate(done, target)`（逐学生视频完成率） |
| 10 | dashboard/group_learning_analytics.py | 86 | `completion_rate(completed, target)`（分组/总览） |

看板路径内联散写已清零（`grep round(100` 看板路径只剩 `selectors.py` 实现本体一行；
其余 `100 *` 命中均为审计 JSON 登记的非看板口径：分数换算/及格率/占比/学生端进度）。

## 实跑测试（本次独立跑）

```text
cwd: D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\02_后端\homework_web
环境变量：DJANGO_SECRET_KEY=test-fake-secret-key-local-ci-only-20261201（测试专用假密钥）、
  DJANGO_DEBUG=true、DJANGO_DATABASE_PATH=%TEMP%\test-django-sc23-recheck.db、
  REVIEW_DATABASE_PATH=%TEMP%\test-review-sc23-recheck.db（未指仓库真实库）
命令：D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe manage.py test dashboard.tests_sc23_completion_rate dashboard.tests_sc23_active_students dashboard.tests_p2 dashboard.tests_p2_day_matrix dashboard.tests_v060 -v 2
结果：Ran 71 tests in 33.881s，OK，退出码 0
```

断言覆盖（9 个新测试 + 62 个既有回归）：分母 0 → None（集合/数字/混合四种入参）、
四舍五入 1/3→33.3、2/3→66.7、1/6→16.7、1/8→12.5、0/5→0.0、3/3→100.0、
集合与数字入参结果一致、日矩阵 inactive 学生与非学生角色不计分母、一半完成 50.0、
无在册学生 None、看板总览无目标 None、报表 2 名在册学生无提交 0.0；
既有回归断言 p2 100.0 / 50.0、日矩阵 50.0 / None、v060 100.0 全过。

## 口径说明

- “三处数值一致”的保证是结构性的：三模块（analytics / reports / group_learning_analytics）
  加日矩阵共 10 处调用点全部调同一个函数，不同输入之外不可能出现口径分歧。
  没有一个测试用同一份 fixture 同时喂三个模块再逐值比对输出——一致性由单一函数 +
  上述回归值共同保证，特此说明。
- 旧证据所指的 `progress.py` / `roster_progress.py`：其中的 `progress_percent` 是学生端
  进度口径（审计 JSON 已逐条标注不收敛），不是教师看板 completion_rate，不在本项收敛范围。
- 遗留 REQ-1（模板空分母显示 `None%`，`teacher_analytics.html:64/104`、
  `teacher_reports.html:98`）仍 open，不在本项内，待主控定夺。

## 剩余动作

REQ-1 模板空分母显示待主控定夺；其余无。

## 未碰

红级文件、生产服务与数据库、令牌：均未动；未提交 git。
