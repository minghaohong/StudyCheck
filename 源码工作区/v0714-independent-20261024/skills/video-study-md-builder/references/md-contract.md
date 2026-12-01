# Study MD contract

Default episode block:

```markdown
- P026 Episode title｜23:18｜https://example/video?p=26
  - 题目：episode-specific question
  - 学生作答（正式作答以软件内本集答题窗口为准）：

    <!-- STUDENT_ANSWER_START:T001 -->
    请在这里填写答案。
    <!-- STUDENT_ANSWER_END:T001 -->

<!--STUDYCHECK_EVAL_V1:BASE64URL_JSON-->
```

Do not wrap the episode URL as a Markdown link unless the importer has been tested with that syntax. The evaluator payload stores `task_id`, `episode_key`, reference points, rubric, and `points: 100` (`total: 100` alias). The rubric is the 100-point system `题目 60 + 作业 40`, and its entries must sum to `points`. It is obfuscation, not encryption.

## Difficulty tier (SC-43, spec v2)

Optional one line per episode, after the question line and before the eval block:

```markdown
  - 难度：B
```

Tiers are A (基础巩固), B (进阶提升), C (挑战冲刺) — the same set as the
frontend difficulty selector (`web_ui_probe/app.js` `DIFFICULTY_LEVELS`).
Only `A`/`B`/`C` count (case-insensitive, trailing `档`/`级` accepted);
anything else is ignored and the episode counts as ungraded.
Do not put the tier inside the eval payload — the parser only reads the
visible line. When a spec block is written, the tier travels with the card
(`md_spec.build_spec_from_cards`); reconcile only checks it when the spec
declares one. Full rules and a three-tier example:
`05_文档/逐集作业MD格式规范_v2_20261201.md`.
