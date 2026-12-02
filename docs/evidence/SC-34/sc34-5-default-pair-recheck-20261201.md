# SC-34-5 复核证据 · 灰度期回答新版本错误率是否高于旧版本（默认版本配对）（2026-12-01）

- 复核人：SC-34 复核 worker（A2 组，只复核）
- 仓库：`D:\Dev\StudyCheck`，分支 `release/0.13.0`，HEAD `b423ccafbf523364aa011384e00d2d67401a6b77`
- 原结论：FAIL（无灰度真实数据、需手工 `?a=&b=`）→ **本次复核：BLOCKED**
  （默认版本配对代码已落地并实跑通过；剩下的只是外部条件）
- 依据文件：`源码工作区/v0714-independent-20261024/02_后端/homework_web/dashboard/`
  `error_analytics.py` / `error_dashboard.py` / `tests_error_dashboard.py`

## 结论

默认版本配对**确实落地**（代码 + 视图层 + 21 测试全过，本次独立实跑）。
本项仍判 **BLOCKED**，因为剩下的两个缺口——真实灰度数据、教师浏览器 GUI——
均为外部条件，不是代码缺口。

## 查到的实现（已读源码）

- `error_analytics.py:286` `default_version_pair(events)`：取事件里 distinct 的
  `app_version`，按版本号升序取最后两个，返回 `(旧版本 a, 新版本 b)`；不足两个版本返回 None。
- `error_analytics.py:275` `_version_key`：版本号按数字段数值比（0.12.10 > 0.12.9，
  不是字符串比），非数字段按字符串比。
- `error_analytics.py:250` `compare_versions(events, a, b)`：返回 rates + delta（b−a）+
  direction（`up` 新版本错误率更高 / `down` / `flat`）；任一版本分母为 0 则 delta /
  direction 为 None。
- `error_dashboard.py:92-94` 视图层：不带 `from_version`/`to_version` 时自动用默认配对
  返回 compare；显式传参仍优先；只传一个参数时 compare 仍为 None。

## 实跑测试（本次独立跑）

```text
cwd: D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\02_后端\homework_web
环境变量：DJANGO_SECRET_KEY=test-fake-secret-key-local-ci-only-20261201（测试专用假密钥）、
  DJANGO_DEBUG=false、DJANGO_DATABASE_PATH=%TEMP%\test-django-sc34-recheck.db、
  REVIEW_DATABASE_PATH=%TEMP%\test-review-sc34-recheck.db（未指仓库真实库）
命令：D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe manage.py test dashboard.tests_error_dashboard -v 1
结果：Ran 21 tests in 2.862s，OK，退出码 0
```

默认配对相关测试（已读测试源码，均在 21 项内通过）：

- `test_default_version_pair_picks_latest_two`：版本 0.12.9 / 0.12.10 / 0.13.0 →
  配对 (0.12.10, 0.13.0)，证明数字段按数值比；
- `test_default_version_pair_none_when_single_version`：只有一个版本或无事件时配对为 None；
- `test_teacher_gets_200_with_expected_keys`（已更新）：不带 from/to 时自动对比最新两个版本，
  0.12.0（1 log + 1 crash → 50.0）vs 0.12.1（1 log → 0.0），
  compare = `{a: "0.12.0", b: "0.12.1", rate_a: 50.0, rate_b: 0.0, delta: -50.0, direction: "down"}`；
- `test_single_version_no_default_compare`：只有一个版本时，不带 from/to 也不给 compare；
- `test_admin_gets_200_and_compare_paired`（原有）：显式传 from/to 仍优先，行为不变。

## 状态说明

- 上述三文件在工作区为**未提交修改**（`git status` 为 `M`），验证针对工作区现状；
  未提交 git 是前置 worker 的状态，本复核不代提交。
- 本次复核只验证默认配对落地；SC-34 #1–#4（错误率/Top10/趋势/受影响学生数）不在本项内。

## 剩余动作（外部条件，判 BLOCKED 的原因）

1. **真实灰度数据**：compare 的默认配对逻辑已实现并用 ClientEvent 真实形态测试，
   但生产/测试服灰度真实数据尚未产生；等灰度跑起来后，默认配对会在真实数据上生效。
2. **教师浏览器 GUI**：教师浏览器真实登录渲染链路未跑（Gate 5 GUI 证据），需真人真机。

两项闭合后可由主控/复核方改判 PASS。

## 未碰

红级文件、生产服务与数据库、令牌：均未动；未提交 git。
