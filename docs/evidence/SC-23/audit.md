# SC-23 学生分母口径审计表

> 分支：`release/0.13.0`｜范围：只统一「在册学生分母」，不触碰 `completion_rate`（属另一验收条）。
> 代码工作目录：`源码工作区/v0714-independent-20261024/02_后端/homework_web`。

## 一、分母口径唯一实现

**`dashboard/selectors.py:44` 的 `active_students()` 是全平台「在册学生分母」的唯一实现。**

口径固定为：

```
role = Profile.Role.STUDENT  AND  user__is_active = True
```

并按 `(school_name, student_name, user__username)` 排序、`select_related("user")`。
本次把 `analytics.py` / `reports.py` 两处私有重写删掉，全部改为调用它；
两个调用点只做返回类型适配，**不再保留任何一份 `Profile.objects.filter(role=Profile.Role.STUDENT, ...)` 片段**，
不存在第三份过滤逻辑。

说明：`dashboard/audience.py:43` 的 `active_students()` 是历史平行定义（用于发布范围解析），
按任务卡禁改要求本次未做任何修改；它不改变本次两个调用点的分母来源。

## 二、旧写法 → 新调用点

| # | 文件 | 旧写法（已删除） | 新调用点 | 最小适配 |
|---|---|---|---|---|
| 1 | `dashboard/analytics.py`（原 92–95 行） | `Profile.objects.filter(role=Profile.Role.STUDENT, user__is_active=True).values("user_id", "school_name", "student_name")` | `dashboard/analytics.py:93-100` → `for item in selectors.active_students()` | `Profile` 对象 → `dict(user_id, school_name, student_name)`，下游 `.strip()` 逻辑不变 |
| 2 | `dashboard/reports.py`（原 150–159 行，`_active_profiles()`） | `Profile.objects.filter(role=Profile.Role.STUDENT, user__is_active=True).values("school_name", "student_name")` | `dashboard/reports.py:150-155` → `for item in selectors.active_students()` | `Profile` 对象 → `dict(school, name)`，沿用 `_clean()` 清洗并过滤空姓名 |

两文件的 `from accounts.models import Profile` 因不再使用一并移除；
`from . import ..., selectors` 加入导入。未改动 `selectors.py`、`audience.py` 的函数语义。

## 三、统一后的分母语义

| 规则 | 口径 |
|---|---|
| 角色 | 仅 `role=STUDENT`；教师、管理员不计 |
| 账号状态 | 仅 `user.is_active=True`；停用账号不计 |
| 空学校 | `school_name=""` 的学生仍计入分母（不因学校字段为空丢人） |
| 身份与同名 | 身份键为 strip 后的 `(学校, 姓名)`；同名不同校算两个独立学生，不合并 |

## 四、四个测试场景（V4 逐行对应）

证据文件：`dashboard/tests_sc23_active_students.py`（4 个测试，全部通过）。

| 场景 | 测试函数 | 断言要点 | 结果 |
|---|---|---|---|
| inactive 学生 | `test_inactive_student_excluded_from_all_denominators` | 停用学生「停用学校/停用学生」不出现在 `selectors.active_students()`、analytics 学校下拉项与 reports 分母中；reports `target_count=1` | PASS |
| 非学生角色 | `test_non_student_roles_excluded_from_all_denominators` | 教师/管理员（教师学校、管理学校）被排除；唯一实现、analytics、reports 三处均只剩「学生学校/学生甲」 | PASS |
| 空学校 | `test_empty_school_student_kept_in_denominator` | `("", "无校学生")` 保留在唯一实现与 reports 分母中；analytics 主流程不因空学校报错，`target_count=2` | PASS |
| 同名不同校 | `test_same_name_different_schools_are_distinct` | `("甲校","同名")` 与 `("乙校","同名")` 均存在且不被合并；analytics 学校项含两校，reports `target_count=2` | PASS |

## 五、验收命令与原始输出

工作目录：`源码工作区/v0714-independent-20261024/02_后端/homework_web`。

```text
$ grep -rn "Profile.objects.filter(role=Profile.Role.STUDENT" dashboard/analytics.py dashboard/reports.py | wc -l
0

$ grep -rn "active_students" dashboard/analytics.py dashboard/reports.py | wc -l
4
dashboard/analytics.py:91:    # SC-23：学生分母口径唯一实现见 selectors.active_students()，此处只做
dashboard/analytics.py:99:        for item in selectors.active_students()
dashboard/reports.py:150:    # SC-23：学生分母口径唯一实现见 selectors.active_students()，此处只把
dashboard/reports.py:154:        for item in selectors.active_students()

$ DJANGO_SECRET_KEY="ci-test-only-dummy-secret-key-not-for-production-0123456789abcdef0123456789" DJANGO_DEBUG="false" python manage.py test dashboard.tests_sc23_active_students -v 1
Found 4 test(s).
System check identified no issues (0 silenced).
Creating test database for alias 'default'...
....
----------------------------------------------------------------------
Ran 4 tests in 1.544s

OK
Destroying test database for alias 'default'...
```

> 环境变量说明：`settings.py:23-24` 在 `DEBUG=False` 且使用默认 insecure key 时会拒绝启动；
> `.github/workflows/ci.yml:38-39` 同样注入 `DJANGO_SECRET_KEY` 与 `DJANGO_DEBUG`，此处沿用 CI 的测试专用值。
