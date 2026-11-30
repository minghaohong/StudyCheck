# SC-23 完成率单一实现收口 · 证据

> 日期：2026-12-01｜任务：`20261201-0459-sc23-completion-rate.md`
> 代码工作目录：`源码工作区/v0714-independent-20261024/02_后端/homework_web`
> 审计表（JSON）：`docs/evidence/SC-23/completion-rate-audit-20261201.json`
> 测试原始输出：`docs/evidence/SC-23/test-run-20261201.log`
> 口径补充：不按“三处/16 处”硬凑字面，验收实质是“完成率单一实现 + 全库审计不散写”（WorkBuddy 主控反馈 REQ-1 裁决）。

## 一、唯一实现

**`dashboard/selectors.py:68` 的 `completion_rate(done, total)` 是全平台完成率的唯一实现**，与 SC-23 分母唯一实现 `active_students()` 并列在同一文件。

```python
def completion_rate(done, total):
    denominator = _count(total)
    if not denominator:
        return None
    return round(100 * _count(done) / denominator, 1)
```

- 入参：`done` / `total` 可传集合（set/list/tuple/dict，按长度计）或直接传数字。
- 规则：分母 0 → `None`（不是 0.0）；否则返回 `round(100 * numerator / denominator, 1)`。
- 不引入数据库 schema 变更；不改生产服务与数据库。

## 二、收敛的 10 处调用点（看板路径内联散写已清零）

| # | 文件 | 旧写法（行号为改前） | 新调用点（改后行号） |
|---|---|---|---|
| 1 | `dashboard/selectors.py` | `:274` `(100.0 * matrix_cells_done / matrix_cells_total) if matrix_cells_total else None` | `:303` `completion_rate(matrix_cells_done, matrix_cells_total)` |
| 2 | `dashboard/analytics.py` | `:206` 总览 `round(100.0 * submitted_count / len(student_rows), 1) if student_rows else 0.0` | `:207` `selectors.completion_rate(submitted_count, student_rows)` |
| 3 | `dashboard/analytics.py` | `:250` 作业对比 `round(100.0 * (len(done & target_set) if target_set else len(done)) / total, 1) if total else 0.0` | `:251` 同上口径 |
| 4 | `dashboard/analytics.py` | `:270` 本地导入作业对比 `round(100.0 * len(done) / total, 1) if total else 0.0` | `:271` 同上口径 |
| 5 | `dashboard/analytics.py` | `:293` 分组对比 `round(100.0 * len(done) / len(eligible_members), 1) if eligible_members else 0.0` | `:294` 同上口径 |
| 6 | `dashboard/reports.py` | `:305` 总览 `round(100.0 * len(submitted) / len(students), 1) if students else 0.0` | `:306` `selectors.completion_rate(len(submitted), students)` |
| 7 | `dashboard/reports.py` | `:449` 分组对比 `round(100.0 * len(done) / len(members), 1)`（旧写法无分母 0 守卫） | `:452` 同上口径 |
| 8 | `dashboard/reports.py` | `:472` 作业对比 `round(100.0 * (len(done & scope) if scope else len(done)) / total, 1) if total else 0.0` | `:475` 同上口径 |
| 9 | `dashboard/group_learning_analytics.py` | `:59` `round(100 * done / target, 1) if target else 0.0` | `:61` `completion_rate(done, target)` |
| 10 | `dashboard/group_learning_analytics.py` | `:84` `round(100 * completed / target, 1) if target else 0.0` | `:86` `completion_rate(completed, target)` |

改后复核（`grep round(100`）：看板路径只剩 `selectors.py:81` 唯一实现本体一行；其余 `100 *` 命中均为审计表里登记的非看板口径（分数换算/及格率/占比/学生端进度），见审计 JSON。

## 三、行为变化（只有一处，且是任务规定的口径）

- 分母为 0 时，`analytics` / `reports` / `group_learning_analytics` 的完成率由旧的 `0.0` 改为 `None`，与任务规定的函数口径一致，也与既有日矩阵 `None` 口径一致（`tests_p2_day_matrix.py:167` 早已断言 `None`）。
- 分母非 0 时数值与旧写法逐值一致（同一条 `round(100 * n / d, 1)` 公式）。
- 导出路径（xlsx/CSV）已把 `None` 写成空串，不会把 "None" 写进文件。
- `reports.py:449` 旧写法无分母守卫，现由函数统一守卫（该处 `members` 已由 `if not members: continue` 保证非空，此前未触发过除零）。

## 四、测试

新增 `dashboard/tests_sc23_completion_rate.py`，9 个测试：

| 场景 | 测试函数 | 结果 |
|---|---|---|
| 分母 0 → None（集合/数字/混合四种入参） | `test_zero_denominator_returns_none` | PASS |
| 正常四舍五入（1/3→33.3、2/3→66.7、1/6→16.7、1/8→12.5、0/5→0.0、3/3→100.0） | `test_rounding_to_one_decimal` | PASS |
| 集合与数字入参结果一致 | `test_set_and_int_inputs_agree` | PASS |
| 日矩阵：inactive 学生不计分母 | `test_inactive_student_not_in_denominator` | PASS |
| 日矩阵：非学生角色（教师/管理员）不计分母 | `test_non_student_roles_not_in_denominator` | PASS |
| 日矩阵：一半完成 → 50.0 | `test_half_done_matrix_rate` | PASS |
| 日矩阵：无在册学生 → None | `test_no_active_students_rate_is_none` | PASS |
| 看板总览：无目标时完成率是 None（不再是旧 0.0） | `test_analytics_summary_rate_is_none_without_targets` | PASS |
| 报表总览：2 名在册学生无提交 → target_count=2、完成率 0.0（inactive 与教师不计） | `test_reports_summary_rate_is_zero_with_students_no_submissions` | PASS |

回归套件（同一次运行，`DJANGO_DEBUG=true`，内存测试库）：

```
python manage.py test dashboard.tests_sc23_completion_rate dashboard.tests_sc23_active_students dashboard.tests_p2 dashboard.tests_p2_day_matrix dashboard.tests_v060 -v 2
Ran 71 tests in 33.287s

OK
```

9 个新测试 + 4 个 SC-23 分母测试 + p2 / day_matrix / v060 既有测试，全部通过。完整原始输出见 `test-run-20261201.log`（140 行）。

新测试 9 个原始输出（第一次单独运行）：

```
Found 9 test(s).
test_analytics_summary_rate_is_none_without_targets (dashboard.tests_sc23_completion_rate.BoardSummaryDenominatorTests.test_analytics_summary_rate_is_none_without_targets) ... ok
test_reports_summary_rate_is_zero_with_students_no_submissions (dashboard.tests_sc23_completion_rate.BoardSummaryDenominatorTests.test_reports_summary_rate_is_zero_with_students_no_submissions) ... ok
test_rounding_to_one_decimal (dashboard.tests_sc23_completion_rate.CompletionRateFunctionTests.test_rounding_to_one_decimal) ... ok
test_set_and_int_inputs_agree (dashboard.tests_sc23_completion_rate.CompletionRateFunctionTests.test_set_and_int_inputs_agree) ... ok
test_zero_denominator_returns_none (dashboard.tests_sc23_completion_rate.CompletionRateFunctionTests.test_zero_denominator_returns_none) ... ok
test_half_done_matrix_rate (dashboard.tests_sc23_completion_rate.DayMatrixDenominatorTests.test_half_done_matrix_rate) ... ok
test_inactive_student_not_in_denominator (dashboard.tests_sc23_completion_rate.DayMatrixDenominatorTests.test_inactive_student_not_in_denominator) ... ok
test_no_active_students_rate_is_none (dashboard.tests_sc23_completion_rate.DayMatrixDenominatorTests.test_no_active_students_rate_is_none) ... ok
test_non_student_roles_not_in_denominator (dashboard.tests_sc23_completion_rate.DayMatrixDenominatorTests.test_non_student_roles_not_in_denominator) ... ok

----------------------------------------------------------------------
Ran 9 tests in 1.439s

OK
```

## 五、禁改清单遵守情况

未改动 `homework_web/urls.py`、`dashboard/urls.py`、`settings.py`、`index.html`、`web_desktop_app.py`、`migrations/**`、`.gitleaksignore`。
只改了 `dashboard/selectors.py`、`dashboard/analytics.py`、`dashboard/reports.py`、`dashboard/group_learning_analytics.py`，新增 `dashboard/tests_sc23_completion_rate.py`。
未发版、未部署、未动生产服务与数据库（测试用内存测试库）。

## 六、REQ（需主控/铭浩定夺）

- **REQ-1：模板空分母显示。**`templates/dashboard/teacher_analytics.html:64/104` 与 `teacher_reports.html:98` 把 `{{ summary.completion_rate }}` / `{{ learning_groups.summary.completion_rate }}` 直接拼 `%` 显示；分母为 0 的极端情况下会显示 `None%`（`{% if x < 60 %}` 对 `None` 按 False 处理，不会崩；导出已处理 `None` 为空串）。建议加 default 显示（如 `—`）或 `is not None` 判断。本次未改模板：任务范围是 Python 实现 + 审计 + 测试，且 `index.html` 在禁改清单里，模板改动请主控定夺。
- **REQ-2：无。**未涉及 `urls.py` / `settings.py` / `index.html` / `web_desktop_app.py` / `migrations` / `.gitleaksignore`；无数据库 schema 变更。
