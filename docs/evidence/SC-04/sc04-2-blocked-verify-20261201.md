# SC-04-2 改判核实：FAIL → 建议 BLOCKED（2026-12-01）

> 核实人：C 组改判 worker（Muse 子代理）｜分支 release/0.13.0，HEAD b423cca｜只读核实，未改业务代码
> 验收项：超过频率限制返回 429；未带令牌返回 401；上传超过 5MB 返回 413（`plans/SC-04-verify.md` #2，原结论 FAIL）
> 结论先行：**建议 BLOCKED**——429/413 服务端实现+单测齐全；401 服务端实现+单测也有，但验收要的 `curl -i` 原始输出拿不到，因为 401 属于 L3 接口边界、廖一涵客户端联调未合入，且可 curl 的服务端（测试服）尚未安装。

## 1. 核实结果（逐腿）

| 负例 | 服务端代码 | 单元测试 | curl 原始输出 |
|---|---|---|---|
| 429 超限 | `telemetry/views.py:155` 注释"超限返回 429"、`:164 status=429` | `telemetry/tests.py:130 test_rate_limit_31st_event_per_machine_429`，`:135 assertEqual 429` | 无（与 401 同因，见下） |
| 413 超 5MB | `telemetry/views.py:302 status=413` | `telemetry/tests.py:188 test_upload_over_5mb_413`，`:191 assertEqual 413` | 无 |
| 401 未带令牌 | `telemetry/views.py:47` 注释"必须带令牌——无令牌 401"、`:64 JsonResponse 401`、`:341 JsonResponse 401` | `telemetry/tests.py:76 test_no_token_returns_401`、`:82 test_wrong_token_returns_401`、`:182 test_upload_without_token_401`；另 `telemetry/tests_merge.py::test_07_no_token_401_unconfigured_503`（`docs/evidence/SC-04/telemetry-merge.md` §5，11/11 通过） | **无——本项缺的就是这一腿** |

## 2. 401 拿不到原始输出：两层阻塞，均已核实

### 2a. L3 客户端联调未合入（谁：廖一涵）

- `git log --oneline --all --grep=L3 -i`：**0 提交**（ssh exit 0，输出为空）。
- 本地分支：`dev/muse-fix-download-20261129`、`dev/muse-fix-duration-20261129`、`dev/muse-fix-playback-20261129`、`dev/muse-taskbook`、`main`、`release/0.13.0`——无任何 L3/廖一涵联调分支。
- 服务端 M5 提交 `f361d83` 信息即 `M5: SC-04b 错误回传服务端（telemetry app，待上线）`。
- 客户端 `telemetry_sink.py` 已入库（`8363c6a R3(T-C1C2C3): 客户端telemetry真接入，9例测试通过`），但其 `flush()` 语义是"401 永久失败整批丢弃"（`docs/evidence/SC-04/client-integration.md` §2.1）——真实 401 只有在"跑起来的服务端 + 走 L3 客户端联调"的真链路上才能产生并留原始输出，两者皆无。
- `docs/evidence/SC-04/` 现只有 `client-integration.md` 与 `telemetry-merge.md`，两份均无任何 `curl -i` 输出；plan 自述"未取得验收级原始输出"属实。

### 2b. 可 curl 的服务端不存在（测试服未安装 + 上线冻结）

- 与 SC-09-1/#5 同一根因：测试服未安装（见 `sc09-5-blocked-verify-20261201.md`）；本地 Django test client 能跑单测，但那不是验收口径要的"真实接口 curl 输出"。

### 附：路由名出入（不影响结论，供总管注意）

- plan #2 操作栏写 `POST /api/client-errors/`，但仓库实际路由是 `POST /api/telemetry/events/`（`telemetry/urls.py`，`post_events`），另有 `api/telemetry/log-packages/`（上传包，413 腿）。补 curl 负例时须按实际路由打，不要按任务书旧称打。

## 3. 阻塞条件原文（改判 BLOCKED 的依据）

> 401 负例的验收级原始输出（`curl -i` 无令牌调真实接口，返回 401）无法产生，因为：① 廖一涵的 L3 客户端联调尚未合入（全库无 L3 提交、无 L3 分支，M5 服务端仍"待上线"）；② 可供 curl 的真实服务端不存在（测试服未安装、上线冻结中）。
> 解锁路径：廖一涵 L3 联调合入 → 测试服安装 + 冻结解除 → 对真实接口跑 `curl -i` 三个负例（429/401/413）并留原始输出。解锁责任人：廖一涵（L3 联调）、铭浩（冻结解除/测试服安装拍板）。

## 4. 口径不对称提醒（不影响 BLOCKED 结论）

- plan 对 429/413 凭"实现+单测"即记"已实现有测"，对 401 却要求 curl 原始输出——同一验收项内两条证据标准并不对称。如总管认为应统一标准（要么三腿都认单测、要么三腿都要 curl），请总管定夺；无论哪种，401 腿今天缺原始输出是事实，BLOCKED 成立。

## 5. 核实命令与退出码（均 2026-12-01 在 MING 实跑，ssh exit 0 除注明外）

| 命令 | 结果 |
|---|---|
| `findstr /N "429" telemetry/views.py` | `:155` 注释、`:164 status=429` |
| `findstr /N "413" telemetry/views.py` | `:302 status=413` |
| `findstr /N "401" telemetry/views.py` | `:47` 注释、`:64`、`:341` 均为 401 |
| `findstr /N "429"/"413"/"401" telemetry/tests.py` | 429→`:130/:135`；413→`:188/:191`；401→`:76/:82/:182`，另 `:209`（下载 403/401 腿，#3 已 PASS） |
| `git log --oneline --all --grep=L3 -i` | 0 提交 |
| `git branch -a` | 无 L3 分支 |
| `git ls-files .../services/telemetry_sink.py` + `git log --oneline -3 -- <同文件>` | 已入库，`8363c6a` |
| `git log --oneline --all --grep=client-errors -i` | 0 提交（旧称无迹可查，实际路由见 §2 附） |
