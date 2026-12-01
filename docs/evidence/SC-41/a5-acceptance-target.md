# SC-41 · 附录 A.5 验收目标更正归档

日期：2026-12-01　任务：SC-41 #1 收口（P1 第 11 项）
归档目的：把“附录 A.5 验收目标”从错误的 11 张更正为原件实测 2 张（P008/P035），并锁定证据链。更正后 plans/SC-41-verify.md #1 由 FAIL 改为 PASS。

## 更正后的验收目标（权威）

**用附录 A.5 原件 MD 跑 `check_episode_md.py --verify-remote`，工具应报告 2 张卡不匹配：P008、P035。**

- P008：本地 953s vs 远端 732s（fixture），偏差超 ±2s
- P035：本地 732s vs 远端 262s（fixture），偏差超 ±2s
- 判定：远端校验未通过，禁止出稿，CLI EXIT=1

## 为什么不是 11 张

- “11 张”出自自制模拟样本 `K1_模拟11张卡错链.md`（`03_阶段验收数据/K2/k2_acceptance.json` 的 `synthetic_bad`），是人为把最后 11 张卡改错构造出来的，不能代表附录 A.5 原件。
- 原件实测：`k2_acceptance.json` 的 `first_attached`（第一版原件，sha256 `A3DD…B96EB7`）结果为 `verified 37/39, mismatch 2`，即原件只有 2 张错配。
- `05_黄君御.md:343` 与 `:342` 自述：“11 张错配是自制样本，原件仅 2 张错配”；`:97` 因此把该条判 PARTIAL 而非 FAIL。
- 结论：11 张保留为“工具检出能力上限”（模拟样本数据），不写进原件验收口径。原件验收口径为 2 张。

## 证据链（逐条可追溯）

1. 更正论证：`docs/evidence/SC-41/correction.md`（2026-12-01，任务 T-E2E3E4）
2. 六类反例与复核：`docs/evidence/SC-41/negative-tests-20261201.md`（2026-12-01，任务 0460）
3. 本次复跑（2026-12-01，SC-41 收口）：
   - 负向聚焦样本 `docs/evidence/SC-41/negative_wrong_link.md`（11 集，P008 改为 `?p=35`、P035 改为 `?p=36`）+ fixture `docs/evidence/SC-41/remote-fixture.json`：
     - 命令：`python tools\verify\check_episode_md.py docs\evidence\SC-41\negative_wrong_link.md --verify-remote --remote-fixture docs\evidence\SC-41\remote-fixture.json`
     - 输出：`[失败] negative_wrong_link.md：11 集，ERROR 2，WARN 1`，P008 与 P035 各 1 条远端 ERROR，`[出稿拦截] 远端校验未通过 2 项，禁止出稿（EXIT=1）`，退出码 1。**恰好 2 条，与更正后目标一致。**
   - 六类反例测试：`pytest test_check_episode_md_negative_cases.py test_v20261109_md_spec_contract.py -q` → **19 passed in 1.36s**（12 反例 + 7 契约）。
   - fixture 真值（取自 `BV1tDsgzxECr` 的真实 view 接口）：p=8=953s、p=9=777s、p=35=732s、p=36=262s。
4. 工具能力：`--verify-remote` / ±2s / 24h 缓存已在当前源码树；CI md-check 正向 0 ERROR、负向预期报红（见 `docs/evidence/SC-03/local-ci-rerun-20261201.md` 05a/05b/05c）。

## 明确的局限（不编造）

- **附录 A.5 整本原件（39 集）未在本仓留存**，整本原件复核未跑，记为 NOT RUN，不编造。本归档的“2 张”来自 `k2_acceptance.json` 的 `first_attached` 原件实测记录（37/39 verified, 2 mismatch），以及负向聚焦样本的复跑（恰好 2 条 ERROR），不是拿整本原件跑出来的。
- remote Actions 未跑（无 GitHub remote），与本条无关，另见 Gate 3 / SC-03。

## 改动

- 增：本归档文件 `docs/evidence/SC-41/a5-acceptance-target.md`
- 改：`plans/SC-41-verify.md` #1 行——结论 FAIL → PASS，证据栏补本归档与本次复跑，备注补更正说明
- 未改：红级文件、`check_episode_md.py`、`md_spec.py` / `md_parser.py`、生产服务与数据库（上线冻结：未发版、未部署）
