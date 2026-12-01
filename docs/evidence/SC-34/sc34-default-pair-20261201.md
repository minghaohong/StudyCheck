# SC-34 默认版本配对实现证据（2026-12-01）

> 任务：SC-34 #5 FAIL 的“默认版本配对未实现”部分。只做这一项；真实灰度数据与教师浏览器 GUI 仍为外部条件（BLOCKED），不在本次范围。

## 结论

**默认版本配对已实现并测试通过。** SC-34 #5 的三个缺口中，代码缺口（默认版本配对）已闭合；其余两个缺口（真实灰度数据、教师浏览器 GUI）为外部条件，仍 BLOCKED。

## 改了什么文件（仅 SC-34 相关）

| 文件 | 改动 |
|---|---|
| `源码工作区/v0714-independent-20261024/02_后端/homework_web/dashboard/error_analytics.py` | 新增 `default_version_pair(events)` + `_version_key`：取事件里 distinct 的 app_version，按版本号升序取最后两个，返回 (旧版本 a, 新版本 b)；不足两个版本返回 None。版本号按数字段数值比（0.12.10 > 0.12.9）。 |
| `源码工作区/v0714-independent-20261024/02_后端/homework_web/dashboard/error_dashboard.py` | 视图层：不带 from_version/to_version 时自动用默认配对返回 compare；显式传参仍优先；只传一个参数时 compare 仍为 None。 |
| `源码工作区/v0714-independent-20261024/02_后端/homework_web/dashboard/tests_error_dashboard.py` | 更新 `test_teacher_gets_200_with_expected_keys`（原断言“不带参数 compare 为 None”改为断言默认配对）；新增 3 个测试：默认配对取最新两个版本、单版本时配对为 None、单版本 API 不给 compare。 |

未碰：receiver/timer_store.py（P0-1，主控的）、红级文件、其他 SC 卡文件。未提交 git（只改工作区）。

## 测试命令与原始输出

命令（MING 上跑，Django 测试环境变量：测试专用假密钥、DJANGO_DEBUG=false、两个库指系统临时目录）：

```
Set-Location <02_后端/homework_web>
$env:DJANGO_SECRET_KEY = "test-fake-secret-key-local-ci-only-20261201"
$env:DJANGO_DEBUG = "false"
$env:DJANGO_DATABASE_PATH = <TEMP>\test-django-sc34.db
$env:REVIEW_DATABASE_PATH = <TEMP>\test-review-sc34.db
python manage.py test dashboard.tests_error_dashboard -v 1
```

原始输出（尾部）：

```
Ran 21 tests in 2.906s

OK
Destroying test database for alias 'default'...
Found 21 test(s).
System check identified no issues (0 silenced).
```

退出码：0。21 个测试全过（原 18 个 + 新增 3 个）。

## 默认配对行为验证（测试覆盖）

- `test_default_version_pair_picks_latest_two`：版本 0.12.9 / 0.12.10 / 0.13.0 → 配对 (0.12.10, 0.13.0)，证明数字段按数值比（0.12.10 > 0.12.9，不是字符串比）。
- `test_default_version_pair_none_when_single_version`：只有一个版本或无事件时配对为 None。
- `test_teacher_gets_200_with_expected_keys`（已更新）：不带 from/to 时自动对比最新两个版本。0.12.0（1 log + 1 crash → 50.0）vs 0.12.1（1 log → 0.0），compare = {a: "0.12.0", b: "0.12.1", rate_a: 50.0, rate_b: 0.0, delta: -50.0, direction: "down"}。
- `test_single_version_no_default_compare`：只有一个版本时，不带 from/to 也不给 compare。
- `test_admin_gets_200_and_compare_paired`（原有）：显式传 from/to 仍优先，行为不变。

## 仍 BLOCKED（外部条件，非代码缺口）

1. **真实灰度数据**：compare 的默认配对逻辑已实现并用 ClientEvent 真实形态测试，但生产/测试服灰度真实数据尚未产生；等灰度跑起来后，默认配对会在真实数据上生效。
2. **教师浏览器 GUI**：教师浏览器真实登录渲染链路未跑（Gate 5 GUI 证据），需真人真机。

## SC-34 各条目状态（改前 → 改后）

| # | 验收标准 | 改前 | 改后 |
|---|---|---|---|
| 1 | 按版本展示错误率 | PASS | PASS（未动） |
| 2 | 按版本展示 Top10 指纹 | PASS | PASS（未动） |
| 3 | 按版本展示趋势 | PASS | PASS（未动） |
| 4 | 按版本展示受影响学生数 | PASS | PASS（未动） |
| 5 | 灰度期间能回溯新版本错误率是否高于旧版 | FAIL（缺真实灰度数据、默认版本配对未实现、教师浏览器 GUI 未跑） | **代码部分完成**：默认版本配对已实现并测试通过；真实灰度数据、教师浏览器 GUI 仍 BLOCKED。卡级结论仍为 FAIL（待主控按 verify 口径复核是否改判）。 |

注：本证据只写代码实现与测试结果；plans/SC-34-verify.md 的结论栏改判由主控/复核方做，本 worker 不改。
