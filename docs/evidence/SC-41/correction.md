# SC-41 · 「11 张错链」更正为原件实测 2 张（P008 / P035）

日期：2026-12-01　任务：T-E2E3E4

## 更正声明（不静默改数字）

`plans/SC-41-verify.md` 第 1 条验收原文写的是「用附录 A.5 中『39 集指向 31P』的那份 MD，
工具应报告 11 张卡不匹配」。**该「11 张」出自自制模拟样本，不是原件实测值。**
本次按原件实测口径更正为 **2 张（P008 / P035）**，理由如下，逐条可追溯。

## 理由

1. `05_黄君御.md:106`：11 张能检出，但「样本是他自己造的，不是原文指定的那份」；
   `03_…/阶段验收数据/K2/k2_acceptance.json` 中 `synthetic_bad`（文件名
   `K1_模拟11张卡错链.md`）→ `mismatch_count = 11`；`K2_验收记录.md:8` 自述
   「模拟样本由现有 K1 工程复制产生，仅将最后 11 张卡改为错误分 P」。
   即：11 是模拟样本的构造结果，不能代表附录 A.5 原件。
2. `05_黄君御.md:343`：`k2_acceptance.json` → `first_attached.mismatch_count = 2`；
   `:342`：`11 张错配是自制样本`，`原件只 2 张错配`。
   `first_attached` 即「第一版」原件（sha256 `A3DD…2B96EB7`），结果 `verified 37/39, mismatch 2`。
   `05_黄君御.md:97` 因此把该条判为 PARTIAL 而非 FAIL；同文件 `:19` 与
   `plans/SC-41-verify.md:19` 备注一致：「§9.5 记第 6 条为 PARTIAL，原件实测仅 2 张错配
   （P008/P035），验收目标需更正」。
3. `second_attached`（39/39）与 `synthetic_bad`（11 张）都不是原文指定的原件，
   均不得作为「原件应报 11 张」的依据。

**结论**：验收目标应为「原件报 2 张错配（P008 / P035）」；11 张保留为工具能力上限的
模拟样本数据，不写进原件验收口径。

## 本次实测对齐

- 负向样例 `docs/evidence/SC-41/negative_wrong_link.md`：P008 改为 `?p=35`（远端 732s，
  声明 953s），P035 改为 `?p=36`（远端 262s，声明 732s）。
- `check_episode_md.py --verify-remote` 输出 **恰好 2 条远端 ERROR**，EXIT=1，
  与原件实测 2 张一致（见 `docs/evidence/SC-41/verify-commands.txt`）。
- 原文「39 集指向 31P」的整本原件未在本仓留存；本次用 11 卡聚焦样本复现 P008/P035 两处错配，
  并在 `remote-fixture.json` 中锁定真值（p=8=953s、p=9=777s、p=35=732s、p=36=262s，
  取自 `BV1tDsgzxECr` 的真实 view 接口），避免把模拟数据冒充原件。

## old_url 规则复用

`docs/h2_repair_queue_contract.md §3.6.2 / §3.6.3` 的 8 条 URL 规范化规则与 8 例向量已在
`check_episode_md.py::normalize_video_url()` 实现并逐例通过（8/8，见
`docs/evidence/SC-41/verify-commands.txt`）。用它先归一写法再取 BV/p，
保证「只抹写法差异、不抹 BV 与 p」，错配仍会被拦住。
