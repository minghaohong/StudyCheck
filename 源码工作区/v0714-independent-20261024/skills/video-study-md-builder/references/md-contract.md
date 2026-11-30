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
