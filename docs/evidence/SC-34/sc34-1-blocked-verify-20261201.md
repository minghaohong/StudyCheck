# SC-34-1 核实：任务简报前提不成立，不建议改判 BLOCKED（2026-12-01）

> 核实人：C 组改判 worker（Muse 子代理）｜分支 release/0.13.0，HEAD b423cca｜只读核实，未改业务代码
> 任务简报原命题：SC-34-1「在 SC-04 数据之上做看板」——看板+17 测试据称实跑过，但读的是造数据 fixture（`ERROR_FIXTURE_PATH`）而非 SC-04 真实入库数据，要接测试服/生产真实数据。
> 结论先行：**该命题不成立。本核实建议 SC-34-1 不改判 BLOCKED，维持 `plans/SC-34-verify.md` 现状（#1~#4 PASS）；真正的 BLOCKED 在 #5（真实灰度数据 + 教师浏览器 GUI），且 #5 在 plan 里已是 BLOCKED。** 下面是核实依据，数字以我实跑为准。

## 1. "看板读 fixture"不成立：`ERROR_FIXTURE_PATH` 只出现在两句否认它的注释里

全库 `findstr /S /M "ERROR_FIXTURE_PATH"`（02_后端 `dashboard/*.py`）仅命中 2 个文件，且两处都是** docstring 否认句**，不是数据源：

- `dashboard/error_analytics.py` 头注释："数据源是 `telemetry.ClientEvent` 真实入库数据——**不使用任何 fixture**（`ERROR_FIXTURE_PATH` 在当前源码树不存在，本模块也不引入该机制）。"
- `dashboard/tests_error_dashboard.py:5`：同款否认句。

仓库内不存在任何名为 `ERROR_FIXTURE_PATH` 的变量定义、文件路径或读取逻辑。

## 2. 看板数据源确是 SC-04 真实入库数据（我读源码核实）

`dashboard/error_dashboard.py`（教师/管理员只读 JSON 端点 `GET /teacher/api/error-dashboard`）：

```python
events = list(
    ClientEvent.objects.filter(created_at__gte=since)
    .order_by("created_at")
    .values("event_type", "student_id", "app_version", "payload", "fingerprint", "created_at")[:MAX_EVENTS]
)
```

即直接查 `telemetry.ClientEvent` 入库表（SC-04 的存储），默认窗口最近 30 天、上限 20000 条；聚合函数（`version_rates` / `top_fingerprints` / `trend` / `affected_students` / `compare_versions` / `default_version_pair`）均为纯函数，接受 ClientEvent 实例或同形 dict。测试喂的是构造的 ClientEvent 行/dict（单测手段），不是看板运行时的数据源——"测试用造数据"不等于"看板读 fixture"。

## 3. 测试数：我实跑 21 项全过（不是简报的 17，也不是旧证据的 18）

- 我实跑（MING，2026-12-01，`DJANGO_DEBUG=true`）：`python.exe manage.py test dashboard.tests_error_dashboard -v 1`
  → `Found 21 test(s)` … `Ran 21 tests in 2.948s` `OK`，exit 0。
- 18→21 的差额是默认版本配对（`default_version_pair`）的测试，plan 已记"默认版本配对代码已实现并复核通过（21 测试全过）"，与我实跑一致。简报的"17 测试"无出处，应以实跑 21 为准。
- 另：Gate 5 本地链路证据（引用，`docs/evidence/SC-34/dashboard-visibility-20261201.md`）称真实 HTTP telemetry 投递 0.470s 可见 + 教师只读路由 200/JSON——本地真数据已流过看板端点。

## 4. 真正的 BLOCKED 在哪里（#5，已是 BLOCKED，不用我改判）

`plans/SC-34-verify.md` #5（灰度期间回答"新版本错误率是否高于旧版本"）仍 BLOCKED，缺两件：

> ① 测试服/生产灰度真实数据（两个版本同时有真实事件流入，才能算出有意义的版本对比）；② 教师浏览器 GUI 链路（当前实现是 JSON 端点，页面未做；测试用 force_login 不等于浏览器冒烟）。
> 解锁路径：测试服/生产进入灰度并产生真实双版本数据 → 教师浏览器打开看板核对结论并截图。解锁责任人：铭浩（灰度/测试服拍板）、黄恩琪（卡负责人）。

## 5. 给总管的建议

- 若"在 SC-04 数据之上"指的是"真实灰度数据流过看板"，缺口在 **#5** 而非 #1——改判对象应为 #5（已是 BLOCKED），#1 不应背这个锅。请不要把 #1 写成 BLOCKED，否则会与已验证的代码（ClientEvent 直查）与实跑（21 测试全过）矛盾。
- 简报命题的来源可能是 05:40 修订前的旧 PDF 覆盖表（当时看板确曾被记为"读造数据 fixture"）；05:40 修订后数据层已改以 ClientEvent 为依据（`plans/SC-34-verify.md` 备注栏）。请总管以本次实跑为准更新口径。

## 6. 核实命令与退出码（均 2026-12-01 实跑，ssh exit 0 除注明外）

| 命令 | 结果 |
|---|---|
| `findstr /S /M "ERROR_FIXTURE_PATH" …\dashboard\*.py` | 仅 `error_analytics.py`、`tests_error_dashboard.py`（均为否认句） |
| `findstr /N "FIXTURE" tests_error_dashboard.py` | `:5` 否认句 |
| `manage.py test dashboard.tests_error_dashboard -v 1` | `Ran 21 tests in 2.948s` `OK`，exit 0 |
