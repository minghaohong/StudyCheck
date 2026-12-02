# Data contracts

## Episode manifest (`episodes.json`)

JSON array. Required fields:

```json
{"key":"BV11X4Y1J7SI?p=26","course_id":"stm32-iron","episode":26,"title":"5.2 按钮驱动程序编写","duration":"23:18","url":"https://www.bilibili.com/video/BV11X4y1j7si/?p=26","transcript":""}
```

`key` is the stable join key. Bilibili BV letters are normalized to uppercase. Other platforms use a stable video ID when available, otherwise the normalized URL.

## Project config (`project.json`)

```json
{"title":"study plan","episodes_file":"episodes.json","questions_file":"questions.json","output_dir":"output","students":[{"student_id":"26-XX-001","name":"Example","school":"Example University","direction":"Embedded systems","course_ids":["stm32-iron"],"start_after":{"stm32-iron":25},"completed_keys":[]}]}
```

- Include only listed `course_ids`.
- Exclude episodes at or below `start_after[course_id]`.
- Exclude every key in `completed_keys`.
- Use `completed_keys` for non-contiguous progress.

## Questions (`questions.json`)

Object keyed by episode key. Each value has `question`, 2–4 `reference_points`, and a `rubric` on the 100-point system (`题目 60` + `作业 40`). The rubric points must sum to the evaluator block's outer `points` (100); `total` is kept as a backward-compatible alias also equal to 100.
