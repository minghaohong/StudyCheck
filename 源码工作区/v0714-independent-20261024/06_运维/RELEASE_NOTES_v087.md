# StudyCheck v0.8.7

## 本版调整：20 分钟只限制「作答保存」，不再限制提交

### 原来错在哪

20 分钟作答窗口有三种拦截，全都按「窗口是否过期」判断：

1. 保存答案 / 传附件 → 拒绝（**这是对的**，要保留）
2. 自查提交入口 → 拒绝（**这是错的**）
3. 云端诊断 `ANSWER_WINDOW_EXPIRED` → 置 `can_submit=false`（**这是错的**）

第 2、3 条在多视频场景下必然误伤：学生看完第一个视频的那一刻，这个视频的 20 分钟就开始
倒计时；他接着看第二个、第三个……等全部学完再统一提交时，第一个视频的窗口早就过期了。
结果就是「前面的视频看得越早，整份作业越交不上去」，人直接被卡死。

### 现在的口径（前后端一致）

| 场景 | 行为 |
| --- | --- |
| 单个视频 20 分钟用尽后再改答案 / 传附件 | **拒绝**（冻结，防作弊语义不变） |
| 单个视频 20 分钟用尽后提交 | **放行**（已保存的内容照常自查提交） |
| 视频没通过观看核验（窗口从未开启） | **拒绝提交**（防止不看视频直接交作业） |

### 改动清单

**客户端（学生端）**

- `workflows/submit_review.py`：`ensure_learning_window_open()` 删掉 `frozen` 拒绝分支，
  只保留「未通过观看核验不允许提交」。
- `services/playback_service.py`：`frozen_text` 改为「答案和附件已冻结（不能继续修改）；
  已保存的内容不受影响，仍可正常提交与参加自查」。
- `services/playback_page_service.py`：倒计时结束后的提示、补做面板文案同步改口径
  （不再出现「窗口结束不能提交」），补做按钮改为「申请重新开放作答」。

**服务端（receiver）**

- `receiver/student_flow.py`：`ANSWER_WINDOW_EXPIRED` 由 `block` 降级为 `warn`，
  不再参与 `can_submit` 判定；`ERROR_MESSAGES` 文案同步改。
  仍会出现在诊断列表里，提示「20 分钟已用完、不能再改」。

**前端诊断面板**

- `web_ui_probe/core/diagnosis.js`：`canSubmit` 只按 `level === 'block'` 判定；
  `warn` 项转入 `warnings` 展示（提示不丢）。
- `web_ui_probe/core/task-state.js`：状态机同样只认 `block`，不会再落 `expired` 状态
  把提交按钮灰掉。

### 验证

| 层 | 用例 | 结果 |
| --- | --- | --- |
| 前端 Python | `test_v052_answer_gate_and_timer`、`test_v0711_window_semantics`、`test_v0713_answer_window_rules`、`test_v0713_answer_window_timeline`、`test_v080_codex_unavailable_submit` | 25 passed |
| 后端 Python | `test_v060_student_flow`（含窗口过期诊断） | 16 passed |
| 前端 JS | `tests/frontend/core.test.js` | 12 passed |
| 联调手算 | 只有 `ANSWER_WINDOW_EXPIRED`(warn) → `canSubmit=true`；有 `MIN_LEARNING_TIME_NOT_MET`(block) → `canSubmit=false` | 符合预期 |

## 升级方式

覆盖安装即可，`user_data`（课程、已下载视频、作答记录、提交回执）全部保留。
已经被冻结的旧作业不需要任何处理——以前因为「窗口过期」交不上去的，升级后直接提交即可。
