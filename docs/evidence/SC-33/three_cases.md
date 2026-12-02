# SC-33 / FL-02 三行对照证据（原始输出）

## 运行命令

```
$ cd D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\02_后端
$ D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe -m unittest receiver.test_timer_decision_sc33 -v
```

## 三行原始输出（41 秒卡 / 4609 秒卡 / duration=0）

以下三行由 `FL02ThreeCaseTests.test_three_lines_raw_output` 用真实数值实跑打印，
后端走 `timer_store.resolve_duration_seconds`、前端走
`workflows.course_view._d1_duration_resolution`，两者都按 D1 优先级
（配置 duration → `video.duration` → 平台接口）解析；`required` 是独立门槛字段，
始终不作分母。**三行均无固定秒数兜底**：

```
case=41s卡         backend.denominator=      41s front.declared=      41s source=config    duration_unknown=False required_is_separate=90s
case=4609s卡       backend.denominator=    4609s front.declared=    4609s source=config    duration_unknown=False required_is_separate=90s
case=duration=0   backend.denominator=       0s front.declared=       0s source=unknown   duration_unknown=True  required_is_separate=90s
```

说明：

- D2 收紧（按拍板口径）：分母未知时库里 `duration_seconds` 留 **NULL**，只写
  `duration_unknown=true`；对外返回 0（D1），用标志区分“未知”与“真 0 秒”。
  测试 `test_d2_unknown_never_persists_zero` 已断言落库为 NULL。
- 41 秒卡：分母解析为 **41s**，不再被撑成 20 分钟级门槛。
- 4609 秒卡：分母解析为 **4609s**，长片不截断。
- `duration=0`：`duration_unknown=True`，分母留 **0（未知）**，绝不猜、绝不回落
  `required`（本例 required=90s 仅作独立门槛展示，未参与分母）。

## 完整测试原始输出

```
test_second_call_does_not_write_again (receiver.test_timer_decision_sc33.CourseViewIdempotencyTests.test_second_call_does_not_write_again) ... ok
test_d1_priority_and_no_guess (receiver.test_timer_decision_sc33.D1D2D3Tests.test_d1_priority_and_no_guess) ... ok
test_d2_unknown_never_persists_zero (receiver.test_timer_decision_sc33.D1D2D3Tests.test_d2_unknown_never_persists_zero)
拍板口径：未知只写 duration_unknown=true；库里 duration 留 NULL，绝不写 0。 ... ok
test_d3_low_supervision_position_zero (receiver.test_timer_decision_sc33.D1D2D3Tests.test_d3_low_supervision_position_zero) ... ok
test_three_lines_raw_output (receiver.test_timer_decision_sc33.FL02ThreeCaseTests.test_three_lines_raw_output) ... ok
test_config_update_and_audit (receiver.test_timer_decision_sc33.SC33MissingFieldAndConfigTests.test_config_update_and_audit) ... ok
test_invalid_param_rejected (receiver.test_timer_decision_sc33.SC33MissingFieldAndConfigTests.test_invalid_param_rejected) ... ok
test_lenient_policy_counts_with_low_confidence (receiver.test_timer_decision_sc33.SC33MissingFieldAndConfigTests.test_lenient_policy_counts_with_low_confidence) ... ok
test_missing_field_low_confidence_no_crash (receiver.test_timer_decision_sc33.SC33MissingFieldAndConfigTests.test_missing_field_low_confidence_no_crash) ... ok
test_server_time_vs_client_timestamp (receiver.test_timer_decision_sc33.SC33MissingFieldAndConfigTests.test_server_time_vs_client_timestamp) ... ok
test_01_normal_watching (receiver.test_timer_decision_sc33.SC33SequenceTests.test_01_normal_watching) ... ok
test_02_idle_foreground_no_interaction (receiver.test_timer_decision_sc33.SC33SequenceTests.test_02_idle_foreground_no_interaction) ... ok
test_03_background_playback (receiver.test_timer_decision_sc33.SC33SequenceTests.test_03_background_playback) ... ok
test_04_fast_playback (receiver.test_timer_decision_sc33.SC33SequenceTests.test_04_fast_playback) ... ok
test_05_seek_forward (receiver.test_timer_decision_sc33.SC33SequenceTests.test_05_seek_forward) ... ok
test_06_offline_replay_by_timestamp (receiver.test_timer_decision_sc33.SC33SequenceTests.test_06_offline_replay_by_timestamp) ... ok
test_07_repeat_watch_limit (receiver.test_timer_decision_sc33.SC33SequenceTests.test_07_repeat_watch_limit) ... ok
test_08_dual_window_no_double_count (receiver.test_timer_decision_sc33.SC33SequenceTests.test_08_dual_window_no_double_count) ... ok

----------------------------------------------------------------------
Ran 18 tests in 0.576s

OK
```

## 幂等断言（V4）原始输出

```
test_second_call_does_not_write_again (receiver.test_timer_decision_sc33.CourseViewIdempotencyTests.test_second_call_does_not_write_again) ... ok
```

断言逻辑：把 `course_view.LEARNING_PROGRESS_PATH` 指到临时文件，monkeypatch
`repair_durations.patch_course_changes` 计数；连续两次调用 `_build_course_view`
后计数仍为 1，证明第二次没有额外写库。

## 验收命令与结果

对固定兜底秒数（20 分钟级）做计数，三处均为 0；`evaluate_effective_seconds`
在 timer_store.py 中出现 4 次：

```
$ grep -c "<固定兜底秒数>" 源码工作区/v0714-independent-20261024/02_后端/receiver/timer_store.py   → 0
$ grep -c "evaluate_effective_seconds" 源码工作区/v0714-independent-20261024/02_后端/receiver/timer_store.py   → 4
$ grep -c "<固定兜底秒数>" docs/evidence/SC-33/_raw_run.txt   → 0
```

V1=0 ✅；V2=4（≥3）✅；V3 三行无兜底 ✅；V4 幂等断言 ok ✅。
