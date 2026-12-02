# SC-41 · 远端分 P 核对：--verify-remote / ±2s / 24h 缓存 / 教师后台核验门

- 日期：2026-12-01　分支：release/0.13.0（HEAD b423cca）　作者：SC-13 B 组实现 worker
- 结论：**SC-41-1/2/3 PASS**（已在主干，补回归测试并实跑）；**SC-41-5 PASS**
  （远端核验门已实现并实跑）；附录 A.5 原件整本复核仍为 NOT RUN（原件未入库）。

## 41-1/2/3 · 主干现状：三项已在，无需“并入”

旧证据说“主干全仓 0 命中，仅独立包 `md_studio/tools/verify/` 有”。实查 HEAD：

- 独立包 `md_studio/` 在本仓不存在（全仓搜 `md_studio`、`remote_video_verify.py`、
  `bilibili_pagelist.py` 均 0 命中）。
- 主干工具 `源码工作区/v0714-independent-20261024/tools/verify/check_episode_md.py`
  已有三项（2026-12-01 入主干，见 `plans/SC-41-verify.md` 修订备注）：
  - `--verify-remote`（第 649 行；`--help` 里只出现 1 次，有专门的 usage 注释）；
  - `TOLERANCE_SECONDS = 2`（第 69 行），超 ±2s 记 ERROR 并打印“出稿拦截”；
  - `CACHE_TTL_SECONDS = 24 * 3600`（第 70 行），缓存落 `tools/verify/.cache/`，
    `RemoteResolver` 按 fixture → 24h 缓存 → 真实网络顺序解析。
- 本轮未改工具源码，只补回归测试（新文件
  `04_测试与联调/tests/test_check_episode_md_remote.py`，9 个用例）。

## 41-1/2/3 · 实跑命令与原始结果

工作目录 `源码工作区/v0714-independent-20261024`，Python
`D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe`：

```
D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe -m pytest "04_测试与联调\tests\test_check_episode_md_negative_cases.py" "04_测试与联调\tests\test_check_episode_md_remote.py" -q
```

- 退出码：**0**；`21 passed in 1.52s`（12 个六类反例 + 9 个新增远端用例）。
- 新增 9 例：`--help` 里 `verify-remote` 恰好 1 次；fixture 正向 2/2 通过；
  错链（P001 挂 `?p=2`）报 1 条远端 ERROR 含“±2s”；容差边界：差 2 秒（287s vs 289s）
  放行、差 3 秒（286s）报 ERROR；`CACHE_TTL_SECONDS == 86400` 且
  `TOLERANCE_SECONDS == 2`；离线模式缓存命中返回 `source == "cache"`；
  缓存过期（`fetched_at` 为 2 小时前、TTL 1 小时）后离线取不到；
  CLI `--verify-remote` 正向 exit 0 且含“远端校验通过”，错链 exit 1 且含“[出稿拦截]”。

CLI 另跑（仓库 fixture `docs/evidence/SC-41/remote-fixture.json`）：

```
python tools\verify\check_episode_md.py docs\evidence\SC-41\negative_wrong_link.md --verify-remote --remote-fixture docs\evidence\SC-41\remote-fixture.json
python tools\verify\check_episode_md.py %TEMP%\sc13-valid2.md --verify-remote --remote-fixture docs\evidence\SC-41\remote-fixture.json
```

- 负向：退出码 **1**（预期），`[失败] negative_wrong_link.md：11 集，ERROR 2，WARN 1`，
  与 `docs/evidence/SC-41/a5-acceptance-target.md` 更正后的验收目标（P008/P035 各 1 条）
  一致。
- 正向：退出码 **0**，`[提醒] sc13-valid2.md：2 集，ERROR 0，WARN 3`
  （WARN 是缺规格块与缺评分块，与远端无关）。

## 41-5 · 教师后台远端核验门（本轮实现）

旧证据：`md_library.py:235-249` 的 `approve` 只看本地 validation，无远端核验字段。

### 改动

| 文件 | 改动 |
|---|---|
| `02_后端/homework_web/dashboard/md_library.py`（+51 行） | 新增 `remote_verification_record` / `record_remote_verification` / `remote_verification_ok`：核对结果记在 `validation["remote_verification"]`（JSON 字段，不新增模型字段、不跑迁移），含 `status`（passed/failed/not_checked）、`source`、`checked_at`、`errors`、`mismatches`、`source_sha256`；`approve()` 在本地校验与备注之后加一道门：记录须为 `passed` 且绑定摘要与当前一致，否则拦截并提示跑核对命令 |
| `02_后端/homework_web/dashboard/management/commands/md_library_remote_verify.py`（新增） | 管理命令：对一条库条目跑 `check_episode_md.check_file` + `RemoteResolver`（与 `--verify-remote` 同款逻辑），`--fixture`（CI 离线）/ `--offline` / `--cache-dir` / `--dry-run`；核对通过记 `passed`、未通过记 `failed` 后以退出码 1 结束；stdout 只出机器可读 JSON 摘要 |
| `02_后端/homework_web/dashboard/tests_md_library.py`（+131 行） | 既有 3 个 approve 用例先记一条已通过的远端核对再 approve；新增 `RemoteVerificationGateTests`（7 个用例） |

### 门的行为（测试断言）

- 未核对 / 核对 failed / 核对后内容摘要变了 → approve 拦截，状态保持 `VALIDATED`；
- 核对 passed 后 → approve 放行，状态变 `APPROVED`；
- 管理命令 `--fixture` 正向：2/2 通过，记 `passed`，随后 approve 放行；
- 管理命令错链（本地 286s vs 远端 289s）：记 `failed`（ERROR 含“±2s”），命令退出码 1，
  approve 仍被拦截；
- `--dry-run` 不写库。

### 实跑命令与原始结果

```
D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe manage.py test accounts.test_device_tokens dashboard.tests_sc33_config dashboard.tests_md_library -v 1
```

- 退出码：**0**；`Ran 51 tests in 8.803s` / `OK`。
- 其中 `dashboard.tests_md_library` 15 个全部通过（原 8 + 新增 7）。

## 剩余动作

- 附录 A.5 整本原件（39 集）未在本仓留存，整本原件复核仍为 NOT RUN，不编造。
- remote Actions 未跑（无 GitHub remote），见 Gate 3 / SC-03。
- `md_library_import --approve-note` 仍可直接标可下发，不走远端核验门
  （批量导入路径，未动；如需收口，由总管另定）。
- 教师后台页面未加“远端核对状态”列（模板未动）；拦截时错误消息已写明去跑核对命令。
