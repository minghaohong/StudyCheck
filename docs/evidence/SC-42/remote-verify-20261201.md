# SC-42-4 · 远端核对全部通过：真实 B 站远端核对实跑

- 日期：2026-12-01 16:18 CST　分支：release/0.13.0（HEAD b423cca）　核查人：SC-42-4 调查 worker
- 结论：**SC-42-4 建议改判 PASS**（真实远端核对全绿，见下）

## 1. “远端”到底指什么

### 定义

“远端” = **B 站公开视频信息接口**，不是 StudyCheck 自己的服务器、不是生产数据库、不是任何需要登录/令牌的服务：

- 接口：`https://api.bilibili.com/x/web-interface/view?bvid=<BV号>`（`tools/verify/check_episode_md.py` `RemoteResolver._fetch_live`，第 185–210 行）
- 认证：**无凭证**——匿名 GET，只带 `User-Agent: Mozilla/5.0 (compatible; StudyCheck-MD-Validator/1.0)` 与 `Referer: https://www.bilibili.com/`；不登录、不带 Cookie、不生成/使用任何令牌。
- 核对内容：对 MD 里每集分集行（`P001…P010`，形如 `- P001 标题｜时长｜https://www.bilibili.com/video/BV…/?p=N`），取本地时长与远端该分 P 的 `duration` 对比；另校验链接可解析、有视频卡。
- 成功标准：全部集数 `ok`，即本地时长与远端时长偏差 **≤ ±2 秒**（`TOLERANCE_SECONDS = 2`，第 69 行），且无远端 ERROR；出口打印 `[出稿校验] 远端校验通过，允许出稿`，退出码 0。

### 解析顺序（`RemoteResolver.resolve`，第 213–222 行）

```
fixture（--remote-fixture 指定时，全程不联网）
  → 24h 缓存（tools/verify/.cache/ 或 --remote-cache-dir，TTL 86400 秒）
  → 真实网络（_fetch_live，10 秒超时；成功后写缓存）
```

### 两种“远端核对”必须区分

| | 固定 fixture 本地核对（CI 已跑） | 真实远端核对（SC-42-4 要的） |
|---|---|---|
| 数据源 | `docs/evidence/SC-41/remote-fixture.json`（写死的 12 个分 P：BV1tDsgzxECr 的 p1–p10、p35、p36） | B 站 view 接口实时返回的全部分 P（本次 172 个分 P） |
| 联网 | 不联网 | 联网（匿名，无凭证） |
| 证据 | `docs/evidence/SC-03/local-ci-rerun-20261201.md` 05b：exit 0 | 本文件（2026-12-01 16:18 实跑） |
| 能否证明远端一致 | 不能——只证明工具逻辑与 fixture 自洽 | 能——证明 MD 里的时长与 B 站当前真实数据一致 |

### 附带说明：先前一次“真实网络”跑法不算数

`docs/evidence/SC-41/verify-commands.txt` 的 “V4b 负向 + 真实网络（非 fixture）”一节虽然没带 fixture，但 2 条远端 ERROR 均标注来源 `(cache)`——命中了 2026-11-30 17:11 UTC 的一次真实拉取留下的 24h 缓存（`tools/verify/.cache/remote_5cbd094206a2e40f.json`，172 个分 P），当时并未重新联网。本次跑法用全新空缓存目录，强制重新联网，补上了这个缺口。

## 2. 实跑：真实远端核对（无 fixture、全新缓存目录）

工作目录：`源码工作区\v0714-independent-20261024`
Python：`D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe`
核对对象：SC-42-3 生成的 10 集 MD——`docs/evidence/SC-42/generated_10ep/26-E2E-001_SC42正向样例_逐集个人作业.md`（BV1tDsgzxECr，p1–p10）

### 命令原文

```cmd
cd /d "D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024"
rmdir /s /q %TEMP%\sc42-live-cache-20261201
D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe tools\verify\check_episode_md.py "..\..\docs\evidence\SC-42\generated_10ep\26-E2E-001_SC42正向样例_逐集个人作业.md" --verify-remote --remote-cache-dir %TEMP%\sc42-live-cache-20261201 --json %TEMP%\sc42-live-remote.json
```

要点：**没带 `--remote-fixture`**；`--remote-cache-dir` 指向跑前刚清空的 `%TEMP%\sc42-live-cache-20261201`，排除旧缓存命中；`--json` 报告落 `%TEMP%`（不在仓库里写报告）；缓存也落 `%TEMP%`，不污染仓库 `tools/verify/.cache/`。

### 原始输出

```
[远端校验] 缓存 C:\Users\hong2\AppData\Local\Temp\sc42-live-cache-20261201；fixture 无；模式 联网+24h缓存
[通过] 26-E2E-001_SC42正向样例_逐集个人作业.md：10 集，ERROR 0，WARN 0

合计：1 份，ERROR 0，WARN 0
[出稿校验] 远端校验通过，允许出稿
EXIT=0
```

### 逐集核对结果（`--json` 报告，`%TEMP%\sc42-live-remote.json`，原文抄录）

| 集 | 本地（秒） | 远端（秒） | 偏差 | 来源 | ok |
|---|---|---|---|---|---|
| P001 | 289 | 289 | 0 | live | ✓ |
| P002 | 519 | 519 | 0 | cache | ✓ |
| P003 | 427 | 427 | 0 | cache | ✓ |
| P004 | 633 | 633 | 0 | cache | ✓ |
| P005 | 471 | 471 | 0 | cache | ✓ |
| P006 | 543 | 543 | 0 | cache | ✓ |
| P007 | 912 | 912 | 0 | cache | ✓ |
| P008 | 953 | 953 | 0 | cache | ✓ |
| P009 | 777 | 777 | 0 | cache | ✓ |
| P010 | 826 | 826 | 0 | cache | ✓ |

- 10/10 通过，偏差全为 0 秒（容差 ±2 秒）；ERROR 0，WARN 0。
- 来源说明：P001 标注 `live`——本次运行内第一次解析 BV1tDsgzxECr 时真实联网拉取；P002–P010 标注 `cache`，是**同一次运行内**第一次拉取后写下的缓存被复用（一个 BV 只拉一次是工具设计，见 `_fetch_live` 成功后 `_write_cache`），不是旧缓存。
- JSON 报告全文另存：`docs/evidence/SC-42/remote-verify-20261201.json`（与本 md 同目录）。

### “确实走了真实网络”的三重验证

1. **缓存目录是全新的**：跑前 `rmdir /s /q` 清空，跑后目录里只有一个新写的文件 `remote_5cbd094206a2e40f.json`（65,080 字节）。
2. **新缓存的拉取时间就是运行时间**：`fetched_at = 2026-12-01 08:18:42 UTC`（= 16:18:42 CST，与运行时刻一致），`bvid = BV1tDsgzxECr`，含 **172 个分 P**（fixture 只有 12 个分 P，旧缓存虽也是 172 个分 P，但 `fetched_at` 是 2026-11-30 17:11 UTC，两者可区分）。
3. **新缓存与旧缓存分 P 数据一致**：172 个分 P 的 `page/duration` 与 2026-11-30 17:11 UTC 那次真实拉取逐项相同——两次独立真实拉取结果互相印证，B 站侧数据未变、MD 时长与真实数据一致。

## 3. 未做的事与原因

- **管理命令 `md_library_remote_verify` 未另跑 live 版**：它与 `--verify-remote` 复用同一套 `check_file` + `RemoteResolver` 逻辑（`dashboard/management/commands/md_library_remote_verify.py`），区别只在跑完后把结果写进库条目的 `validation["remote_verification"]`。SC-41-5 的 fixture 版管理命令已实跑通过（`docs/evidence/SC-41/sc41-remote-verify-20261201.md`：正向 2/2 通过、错链记 failed、exit 1、approve 拦截）。SC-42-4 的验收原文是 `check_episode_md.py --verify-remote` 全绿，不要求再写库；live 版管理命令需要一条真实库条目并写 Django 库，超出本卡验收范围，故不另跑。
- **`dashboard/md_library_remote_verify.py` 不存在**：任务书提到的该路径在 HEAD b423cca 上没有此文件（全仓只找到管理命令版 `dashboard/management/commands/md_library_remote_verify.py`）；远端核验门在 `dashboard/md_library.py` 的 `approve()` / `record_remote_verification` 里，SC-41-5 证据已覆盖。
- 未改任何实现代码，未碰红级文件，未提交 git，未动生产服务与数据库，未生成/停用任何令牌（本次核对匿名、无需凭证）。

## 4. 改判建议

- **SC-42-4：BLOCKED → PASS。** 剩余动作“真实远端核对全绿并留证”已完成：10 集 MD 对 B 站真实接口全绿（exit 0，ERROR 0，WARN 0，偏差 0 秒），证据为本文件 + `remote-verify-20261201.json`。
- `plans/SC-42-verify.md` #4 已同步更新；本卡通过率由 75.0%（PASS 3 / BLOCKED 1）变为 **100%（PASS 4 / 4）**。
- 提示：远端数据是快照——本次核对证明的是 2026-12-01 16:18 CST 这一刻 MD 时长与 B 站一致；若 B 站侧以后改分 P 时长，需重新核对（24h 缓存过期后自动重新拉取）。
