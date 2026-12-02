# SC-42 MD 制作 Skill 并入主干 · 核查表

> 负责人：黄君御｜优先级：P1｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 把 skills/video-study-md-builder/ 从论文板块包独立出来并入主干 skills/ | `ls 源码工作区/v0714-independent-20261024/skills/video-study-md-builder/` | 已入当前源码树（`008a1b2`）：`skills/video-study-md-builder/SKILL.md` 等 8 个跟踪文件 | PASS | WorkBuddy 主控 | 2026-12-01 |
| 2 | 只保留一份 | `git ls-files \| grep -c video-study-md-builder` | 源码树唯一副本，8 个跟踪文件；旧交付 zip 属归档，不算运行源码 | PASS | WorkBuddy 主控 | 2026-12-01 |
| 3 | 用 Skill 生成一份 10 集 MD，体检结果为 0 ERROR | 生成后跑 `check_episode_md.py`，核 `ERROR 0` | `docs/evidence/SC-42/generated_10ep/` 正向样例 10 集 / 10 个评分块（`docs/evidence/SC-WITNESS/H1_smoke.md` S03 实测：size=10311B、episode_lines=10、eval_blocks=10）；本地 CI MD 正向 0 ERROR（`docs/evidence/SC-03/local-ci-rerun-20261201.md` 05a）；R2 组文本判据 PASS | PASS | verify-conclusions agent | 2026-12-01 |
| 4 | 远端核对全部通过 | `check_episode_md.py --verify-remote` 全绿 | 真实 B 站远端核对全绿（`docs/evidence/SC-42/remote-verify-20261201.md`：2026-12-01 16:18 实跑，10 集、ERROR 0、WARN 0、偏差 0 秒、exit 0；全新空缓存目录强制联网，P001 来源 live；JSON 报告同目录 `remote-verify-20261201.json`） | PASS | SC-42-4 调查 worker | 2026-12-01 |

## 备注

- 本卡当前通过率：100%（PASS 4 / 4，计分 4）
- 验收原文出处：`sc_split/05_黄君御.md:10-11`（2026-11-21 项目任务书 第六部分）
- 拆分说明：原文验收为一句两段。
- 2026-12-01 修订：主控复核改 #1/#2 PASS（源码树唯一副本已入库）；2026-12-01 16:20 总协调改 #4 BLOCKED→PASS（真实 B 站远端核对全绿，证据 docs/evidence/SC-42/remote-verify-20261201.md）。
- 剩余动作：无。
