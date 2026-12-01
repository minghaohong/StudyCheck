# SC-41-7 复核证据 · 6 条反例各有一个测试（2026-12-01）

- 复核人：SC-41 复核 worker（A2 组，只复核）
- 仓库：`D:\Dev\StudyCheck`，分支 `release/0.13.0`，HEAD `b423ccafbf523364aa011384e00d2d67401a6b77`
- 原结论：FAIL（tests 内 grep 6 类反例 0 命中）→ **本次复核：PASS**
- 依据文件：`源码工作区/v0714-independent-20261024/04_测试与联调/tests/test_check_episode_md_negative_cases.py`
  （270 行，12 个测试）

## 结论

6 类反例全部有测试且全部通过（12 反例 + 7 契约 = 19 passed，本次独立实跑）。判 **PASS**。

## 6 类覆盖清单（已读测试源码）

| 类 | 测试 | 断言要点 |
|---|---|---|
| 缺时长 | `test_missing_duration_empty_segment`（1a，时长段为空） | `check_file()` 产生 ERROR，含可定位关键词 |
| 缺时长 | `test_missing_duration_segment`（1b，整段时长缺失） | 同上 |
| 写“约 20 分钟” | `test_approximate_duration`（2） | 同上 |
| 半角分隔 | `test_half_width_separators`（3） | 同上，另断言 episode_count == 0 |
| 章节题面 | `test_chapter_level_question_shared`（4，两集共用同一题面） | 同上 |
| 规格块未同步 | `test_spec_episode_count_mismatch`（5a，表头集数） | 同上 |
| 规格块未同步 | `test_spec_total_seconds_mismatch`（5b，总时长） | 同上 |
| 规格块未同步 | `test_spec_episode_seconds_mismatch`（5c，逐集 sec） | 同上 |
| 混合形态 | `test_mixed_episode_and_archive_cards`（6a，逐集卡与课程册卡混用） | 同上 |
| 混合形态 | `test_mixed_episode_rows_and_chapter_headings`（6b，逐集行与章节标题混排） | 同上 |

另有 2 项非反例测试：`test_valid_control_passes`（控样合规 2 集，ERROR 0，防误报）、
`test_unrecognized_file_still_only_warns`（无卡无疑似行，仍只 WARN，回归防护）。
每类至少一个测试，实际为缺时长 2、规格块 3、混合形态 2，其余各 1。

## 实跑测试（本次独立跑）

```text
cwd: D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024
环境：D:\Dev\StudyCheck\.venv-studycheck\Scripts\python.exe（Python 3.14.10 / pytest 9.2.0）
命令：python -m pytest "04_测试与联调\tests\test_check_episode_md_negative_cases.py" "04_测试与联调\tests\test_v20261109_md_spec_contract.py" -q
结果：19 passed in 1.20s，退出码 0（12 反例 + 7 契约）
```

## 剩余动作

无。本项闭合。

## 未碰

红级文件、`md_spec.py` / `md_parser.py`、生产服务与数据库、令牌：均未动；
未提交 git。
