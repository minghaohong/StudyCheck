# SC-42 · MD 制作 Skill 两份合并定稿（T-E2E3E4）

日期：2026-12-01　仓库：`D:/Dev/StudyCheck`　分支：`release/0.13.0`

## 1. 两份版本来源与比对

本地可找到的实体（黄君御交接包体系）：

| # | 路径 | 说明 |
|---|---|---|
| A | `打包交付区/video-study-md-framework_20261106/video-study-md-builder/` | 通用框架包，含 SKILL.md / agents / assets / references / scripts |
| B | `打包交付区/视频提取与学习MD完整交付包_20261106/01_通用框架与技能/video-study-md-builder/` | 完整交付包中的同一技能 |
| A′ | `文件库/课程资料/20261106_视频提取与学习MD制作框架.zip` 内 `video-study-md-framework_20261106/video-study-md-builder/` | A 的 zip 原件 |
| B′ | `文件库/课程资料/20261106_视频提取与学习MD完整交付包.zip` 内同名路径 | B 的 zip 原件 |
| C | `文件库/板块交付/20261121_论文板块_正式功能版v2/StudyCheck_论文板块_工作副本_正式功能版.zip` 内 `skills/video-study-md-builder/SKILL.md` | 论文板块包中的副本 |

比对命令与结果：

```bash
diff -rq \
  "打包交付区/video-study-md-framework_20261106/video-study-md-builder" \
  "打包交付区/视频提取与学习MD完整交付包_20261106/01_通用框架与技能/video-study-md-builder"
# → CONFIRMED_IDENTICAL（无差异输出）
```

A′/C 的 `SKILL.md` 与 A 的 `SKILL.md` 亦逐字节相同（`diff` 无输出）。

本地 AI 知识库检索不可用：`knowledge_search` 仅 `workbuddy_library` 可检索且无命中，
`ima` / `tencent_docs` / `tencent_drive` / `tencent_meeting` 均返回 `exchange_failed`。
故以本地交接包实体为准；未凭标题臆测知识库版本内容。

## 2. 合并落点

唯一副本：`源码工作区/v0714-independent-20261024/skills/video-study-md-builder/`

```bash
cd 源码工作区/v0714-independent-20261024
find skills -maxdepth 2 -name SKILL.md | wc -l
# → 1
```

落点选择与 V2/V3 的 `python tools/verify/check_episode_md.py` 同一工作根，也是
`05_黄君御.md:127` 所称「主干 `v0714-independent-20261024/`」；CI 的 md-check 已同步探测该路径。

## 3. 100 分制改造（原题面口径「rubric 合计 10 分」）

| 文件 | 改动 |
|---|---|
| `SKILL.md:17` | `rubrics whose points do not total 10` → `total 100` |
| `SKILL.md:19-25` | 新增「Grading rubric (100-point system)」：题目 60 + 作业 40；外层 `points`/`total` = 100；rubric 之和必须等于 `points`，禁止旧制拆分 |
| `references/data-contracts.md:26` | rubric total 10 → 100 分制，明确 rubric 和 = 外层 `points` |
| `references/md-contract.md:17` | `total 10` → `points: 100` / `total: 100` 别名 |
| `assets/question-prompt.md:9` | 「总分等于 10，优先 4/4/2」→「100 分制，题目 60 + 作业 40，合计等于外层 points」 |
| `scripts/study_md_pipeline.py:96-103` | `evaluator()` 写出 `points:100` + `total:100`，写前断言 rubric 之和 = 100 |
| `scripts/study_md_pipeline.py:153-157` | `validate()` 校验 rubric 和 = 100、外层 `points` = 100、二者相等 |

验证：

```bash
grep -n rubric skills/video-study-md-builder/SKILL.md
# 17:... total 100.
# 19:## Grading rubric (100-point system)
# 21:... 题目 60 + 作业 40 ...
# 24:- The `rubric` entries must sum to the outer `points`; never emit a legacy-scale rubric.
# 25:- Allocate rubric points as `题目 60` + `作业 40` ...
grep -rnE "10 分|10分|total 10[^0-9]" skills/video-study-md-builder
# → NO_EXACT_10_RESIDUE
```

用该 skill 生成 10 集 MD 的原始输出见 `docs/evidence/SC-42/verify-commands.txt`。
