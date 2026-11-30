# SC-42 MD 制作 Skill 并入主干 · 核查表

> 负责人：黄君御｜优先级：P1｜复核人：自查｜创建：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 把 skills/video-study-md-builder/ 从论文板块包独立出来并入主干 skills/ | `ls skills/video-study-md-builder/` | | 待核 | 自查 | |
| 2 | 只保留一份 | `git ls-files \| grep -c video-study-md-builder` | | 待核 | 自查 | |
| 3 | 用 Skill 生成一份 10 集 MD，体检结果为 0 ERROR | 生成后跑 `check_episode_md.py`，核 `ERROR 0` | | 待核 | 自查 | |
| 4 | 远端核对全部通过 | `check_episode_md.py --verify-remote` 全绿 | | 待核 | 自查 | |

## 备注

- 本卡当前通过率：0%（进度报告 §二 总表）
- 验收原文出处：`sc_split/05_黄君御.md:10-11`（2026-11-21 项目任务书 第六部分）
- 拆分说明：原文验收为一句两段。
