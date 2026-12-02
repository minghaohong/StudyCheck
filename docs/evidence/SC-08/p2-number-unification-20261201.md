# P2 数字统一证据 · 2026-12-01

任务：用 `scripts/verify_count.py` 口径统一 `SC-08-verify-summary-20261201.*` 与
`PDF_COVERAGE_20261201.*` 的汇总数字。只统一呈现，不改判定。

## 权威数字（verify_count.py 重算）

任务开始时（SC-12 刚翻绿）：

```
cards=24  items=106  scored=97
PASS=60  FAIL=14  BLOCKED=23  NOT RUN=0  N/A=9
pass_rate=0.6186  (60/97)
```

任务结束时复跑（SC-41 在任务进行中翻绿）：

```
cards=24  items=106  scored=97
PASS=61  FAIL=13  BLOCKED=23  NOT RUN=0  N/A=9
pass_rate=0.6289  (61/97)
```

卡级（结束时）：6 PASS（SC-02/06/07/12/31/41），7 FAIL（SC-01/04/05/09/11/24/34），
10 BLOCKED（SC-03/08/13/21/22/23/25/33/42/45），1 N/A（SC-15）。

## 改了什么（改前 → 改后）

### SC-08-verify-summary-20261201.md
- 文首：PASS 59、FAIL 15、60.8% → PASS 61、FAIL 13、62.9%；
  卡级 4 PASS / 9 FAIL → 6 PASS（SC-02/06/07/12/31/41）/ 7 FAIL（SC-01/04/05/09/11/24/34）。
- §〇：本汇总 39/97 = 40.2% → 61/97 = 62.9%；Gate 8 不判 PASS 一项：
  FAIL 35 / BLOCKED 22 / NOT RUN 1 → FAIL 13 / BLOCKED 23 / NOT RUN 0。
- 总览表 SC-12 行：P4/F1/0.80/FAIL → P5/F0/1.00/PASS。
- 总览表 SC-41 行：P6/F1/0.86/FAIL → P7/F0/1.00/PASS。
- 合计行：58/16/24、58/98 = 59.2%、4/10/9/1 → 61/13/23、61/97 = 62.9%、6/7/10/1。
- 计分口径行：计分条 98（106 − 8 N/A）、PASS 58、59.2% → 计分条 97（106 − 9 N/A）、PASS 61、62.9%；
  PASS 卡表加 SC-41，FAIL 卡 7 张，BLOCKED 卡表为 10 张。
- 状态汇总表：PASS 61（62.9%）、FAIL 13（13.4%）、BLOCKED 23（23.7%）、NOT RUN 0、N/A 9。
- Gate 8 行：61 PASS / 13 FAIL / 23 BLOCKED / 0 NOT RUN。
- 文首加了一行 P2 统一注记（英文 NOTE，说明按 verify_count.py 重算统一）。

### SC-08-verify-summary-20261201.json
- summary.by_status：61/13/23/0/9；scored_items 97；overall_pass_rate 0.6289；
  card_status_counts 6/7/10/1；gate_8 文本同步为 61/13/23；
  calibration.verify_scored_pass_rate 改为 "61/97 = 62.9%"。
- SC-12 卡：P5/F0/1.0/PASS；SC-41 卡：P7/F0/1.0/PASS。

### PDF_COVERAGE_20261201.md
- 只改了文首两行 verify 数字（59/15/60.8% → 61/13/62.9%，卡级 4/9 → 6/7），并加了一行注记。
- PDF 审计自身数字（29 卡/128 条、40/111 = 36.0%、表 A 各卡）一个没动。

### PDF_COVERAGE_20261201.json
- 只改了 superseded_notice.authoritative_counts：PASS 61、FAIL 13、pass_rate 0.6289。
- PDF 审计 summary（40/38/11/22/17）没动。

## 刻意没动的东西
- 两份 .md 里的历史修订日志（04:39 / 05:03 的改判记录）：那是过去的快照，留作历史。
- PDF 审计口径数字：29 卡/128 条、40/111 = 36.0% 是另一套独立审计，不与 verify 数字混同。
- R1/R2/R3 实现线数字（15/15、56.4%）：实现线，不是验收线。
- plans/SC-*-verify.md：判定结论住在这里，本任务不碰。
- receiver/timer_store.py、其他 SC 卡文件、红级文件：没碰。没有 git commit，只改了工作区。

## 结论
四份汇总文档的 verify 口径数字已与 `verify_count.py` 最新重算一致（61/13/23、62.9%）。
Gate 8 仍为 FAIL（13 FAIL + 23 BLOCKED 未清），发版结论仍为 NOT READY。

## 注意：数字是活的
任务进行中 SC-12（59→60）、SC-41（60→61）先后翻绿，说明 worker 还在并行改卡，
数字会继续变。本次统一是截至最后一次 verify_count.py 重算时的快照；
后续卡再翻绿后，用同一套脚本重跑即可重新同步（脚本在 MING 的
C:\Users\hong2\unify_numbers.py / unify_fixup.py / unify_bump.py / unify_fixup2.py）。
改前四份文件备份在 C:\Users\hong2\backup-p2-unify\。
