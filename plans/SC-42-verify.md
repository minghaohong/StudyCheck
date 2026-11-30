# SC-42 MD 制作 Skill 并入主干 · 核查表

> 负责人：黄君御｜优先级：P1｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 把 skills/video-study-md-builder/ 从论文板块包独立出来并入主干 skills/ | `ls skills/video-study-md-builder/` | 主干无 skills/ 目录（find 0 命中） | FAIL | verify-conclusions agent | 2026-12-01 |
| 2 | 只保留一份 | `git ls-files \| grep -c video-study-md-builder` | 磁盘 2 份（打包区，md5 全同），均不在主干 | FAIL | verify-conclusions agent | 2026-12-01 |
| 3 | 用 Skill 生成一份 10 集 MD，体检结果为 0 ERROR | 生成后跑 `check_episode_md.py`，核 `ERROR 0` | `docs/evidence/SC-42/generated_10ep/` 正向样例 10 集 / 10 个评分块（`docs/evidence/SC-WITNESS/H1_smoke.md` S03 实测：size=10311B、episode_lines=10、eval_blocks=10）；本地 CI MD 正向 0 ERROR（`docs/evidence/SC-03/local-ci-rerun-20261201.md` 05a）；R2 组文本判据 PASS | PASS | verify-conclusions agent | 2026-12-01 |
| 4 | 远端核对全部通过 | `check_episode_md.py --verify-remote` 全绿 | 本地 fixture 远端核对通过（`local-ci-rerun-20261201.md` 05b：exit 0，"远端校验通过，允许出稿"）；但真实 B 站远端核对未跑、`--verify-remote` 未入主干（PDF 口径判 FAIL）——有本地证据、缺真实远端 | BLOCKED | verify-conclusions agent | 2026-12-01 |

## 备注

- 本卡当前通过率：0%（进度报告 §二 总表）
- 验收原文出处：`sc_split/05_黄君御.md:10-11`（2026-11-21 项目任务书 第六部分）
- 拆分说明：原文验收为一句两段。
- 2026-12-01 核定小结：PASS 1（#3 10 集样例 0 ERROR）/ FAIL 2（#1、#2 主干合入）/ BLOCKED 1（#4 真实远端）。
- 口径注记：本表 #4 按"有本地 fixture 证据但缺真实远端"判 BLOCKED；PDF 审计判 FAIL（--verify-remote 主干不可用）。两口径并列，共同结论是远端验收未闭合。
- 剩余动作：skills/ 并入主干后删多余副本；跑真实远端核对全绿并留证；主控复核"Skill 生成链"归属。
