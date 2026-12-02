# SC-33-2 · 规则参数后台可配且修改有审计（管理命令入口）

- 日期：2026-12-01　分支：release/0.13.0（HEAD b423cca）　作者：SC-13 B 组实现 worker
- 结论：**PASS**（管理命令入口已实现并实跑验证；HTTP 入口的路由仍待主控落，见 §4）

## 背景

- 旧证据：`DecisionParams` + `*.audit.jsonl` 审计在 receiver 侧已有，
  但无 admin / 管理命令 / 页面，判 FAIL。
- 此前进展（不在本轮改动内）：教师端 HTTP 入口已实现——
  `dashboard/sc33_config.py`（`sc33_params` 视图，GET 读 / POST 改，教师/管理员，
  校验先行、非法不写配置不写审计）与 `dashboard/tests_sc33_config.py`（11 个用例）；
  路由在红级文件 `dashboard/urls.py`，由主控落（`plans/REQ-GATE33-sc33-config-routes.md`）。
- 本轮补的是**第二种后台入口**：Django 管理命令 `manage.py sc33_params`，
  与 HTTP 入口共用同一委托（`receiver/timer_store.py` 的 `load_decision_params` /
  `update_decision_params`）与同一审计文件，不另立校验规则。

## 本轮改动

| 文件 | 改动 |
|---|---|
| `02_后端/homework_web/dashboard/management/commands/sc33_params.py`（新增） | 管理命令：`get`（读当前参数/配置路径/最后审计）、`set`（改参数并写审计，`--actor` 必填，非法值报 `CommandError` 且不写文件）、`audit --last N`（读审计记录） |
| `02_后端/homework_web/dashboard/sc33_config.py`（7 行） | 修 `_receiver_dir()` 的回退路径：旧写法 `from . import project_layout` 在 `SC33_RECEIVER_DIR` 未设置时必报 `ImportError`（`dashboard/project_layout.py` 不存在；且 sys.path 上的 `homework_web` 是内层 settings 包，同样没有 `project_layout`——2026-12-01 实查报错原文为证）。改为按本文件相对路径算 `02_后端/receiver`，不 import |
| `02_后端/homework_web/dashboard/tests_sc33_config.py`（+91 行） | 新增 `Sc33ParamsCommandTests`（6 个用例）+ `import sys` |

## 实跑命令与原始结果

### 1. Django 测试（含 HTTP 入口 11 例 + 管理命令 6 例）

工作目录 `源码工作区/v0714-independent-20261024/02_后端/homework_web`，
环境变量 `DJANGO_DEBUG=true`、
`DJANGO_SECRET_KEY=ci-test-only-dummy-secret-key-not-for-production`、
`DJANGO_DATABASE_PATH` 与 `REVIEW_DATABASE_PATH` 指向 `%TEMP%\sc13-test\`：

```
D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe manage.py test accounts.test_device_tokens dashboard.tests_sc33_config dashboard.tests_md_library -v 1
```

- 退出码：**0**；`Ran 51 tests in 8.803s` / `OK`。
- 其中 `dashboard.tests_sc33_config` 17 个全部通过（HTTP 入口 11 + 管理命令 6）。
- 管理命令 6 例：`get` 读默认值与路径且不写文件；`set` 写配置 + 审计 1 条
  （actor/reason/changes 一致）；非法值/未知字段不写文件；`--actor` 必填；
  `audit` 列出 2 条；**`SC33_RECEIVER_DIR` 未设置时 `get` 走回退路径仍能读**
  （回归旧 ImportError 的用例，跑前曾复现该 ImportError，修复后通过）。

### 2. 管理命令 CLI 端到端（临时配置，不碰真实文件）

环境变量另加 `SC33_DECISION_PARAMS_PATH=%TEMP%\sc13-test\timer_decision_config.json`、
`SC33_RECEIVER_DIR=…\02_后端\receiver`：

```
python manage.py sc33_params get
python manage.py sc33_params set --set gap_seconds=25 --reason "SC-13收口实测" --actor "sc13-verify"
python manage.py sc33_params audit --last 5
python manage.py sc33_params set --set gap_seconds=0 --actor "sc13-verify"
```

- 前三条退出码均为 **0**：`get` 输出默认值（`gap_seconds: 30.0` 等 5 项）与配置路径；
  `set` 输出 before/after（`gap_seconds: 30.0 → 25.0`），其余参数未被波及；
  `audit` 输出 1 条记录（actor `sc13-verify`、reason、changes）。
- 第四条退出码 **1**（预期）：`CommandError: 参数不合法，未写入：gap_seconds 取值不合法: 0`。

## 剩余动作

- **HTTP 路由待主控落**：`dashboard/urls.py`（红级）追加
  `path("teacher/api/sc33-params", sc33_config.sc33_params, ...)`，
  见 `plans/REQ-GATE33-sc33-config-routes.md`。路由落下后，HTTP 入口 11 例
  已用“完整站点 urlconf + 本路由”验证过同一路由形态，预期直接通过。
- 判定算法本身未动；`update_decision_params` 的审计格式与 receiver 一致。
