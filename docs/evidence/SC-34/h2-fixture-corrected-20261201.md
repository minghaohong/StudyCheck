# H2 fixture 契约化修正证据（SC-34，2026-12-01）

- 任务：`20261201-0157-h2-fixture-correct`（WorkBuddy ↔ 夏望任务桥）
- 执行：Muse（夏望），主控授权，不等黄恩琪
- 依据：`docs/contracts/OPEN-ISSUES.md` OI-03 §3.6 裁决 A（改 fixture，契约不放宽）
- 仓库根：`D:\Dev\StudyCheck\`；代码在 `源码工作区\v0714-independent-20261024\02_后端\homework_web\`；契约与证据在 `D:\Dev\StudyCheck\docs\`

## 改了什么

| 文件 | 改动 |
|---|---|
| `02_后端\homework_web\fixtures\h2_error_fixture.json` | 64 条视频事件的 `payload.reason_code` 全改为契约键 `failure_reason`；12 条 `BV1XXXXXXXX`（9 位）改为 `BV1XXXXXXXXX`（10 位）；`unexpected_new_code` 那条（`dedup-sc34-0233`）改为 `video_unavailable`；`assignment_id` / `p` / `dedup_key` / `created_at` 未动；顶层 `note` 明确 234 条 = 64 条视频事件 + 170 条 crash，64 条视频事件全部契约合法 |
| `02_后端\homework_web\fixtures\h2_error_fixture_negative.json`（新建） | 负例 fixture：3 条视频事件的原因码全不在三值白名单，其中第 1 条为原 `unexpected_new_code` 事件原样保留；仅用于演示非法原因码整批拒收/告警，不得用于正式投递 |
| `02_后端\homework_web\dashboard\tests_repair_queue.py` | 真 fixture 回归 27 组 → 34 组（按 `(assignment_id, bvid, p)` 复算）；正式 fixture 不触发 `KEY_FALLBACK`、无整组消失；fallback 与整组消失逻辑改由小 fixture 覆盖（新增 `test_bad_bvid_loses_whole_group`）；负例 fixture 增加整批拒收测试（`test_negative_fixture_illegal_reason_rejected_as_batch`）；英语精读按课程导出 4 组 → 7 组；原有小 fixture / 合成测试全部保留 |
| `docs/contracts/OPEN-ISSUES.md` | OI-03 状态改为"已修正"，新增 §3.7 修正记录；§3.1–§3.6 历史分析原样保留 |

未改：契约正文、`.gitleaksignore`、红级文件；无 git 写操作（未 commit / push / 改 remote）。

## 验证（均在 MING 上实跑，`py -3.14`）

### 1. pytest 全过

```
cd D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\02_后端\homework_web
py -3.14 -m pytest dashboard/tests_repair_queue.py -q
26 passed in 0.14s
```

### 2. 全量聚合（234 条）

```
events=234 video_events=64 crash_events=170
groups_total=34
groups_exported=34
per_course={"视觉学习第一期（造数据）": 14, "算法入门（造数据）": 13, "英语精读（造数据）": 7}
reason_dist={"invalid_video_link": 13, "video_unavailable": 10, "non_video_direct_link": 11}
FULL_CHECK_OK
```

告警仅两条，且均为预期行为：

- `OLD_URL_SYNTHESIZED: 23 of 34 items`——fixture 未给显式 `old_url`，按契约 §3.6.1 合成，修正前即存在，非本次引入。
- `SKIPPED_EVENTS: 170 条事件未进入清单 {'non_video': 170, 'invalid_key': 0, 'invalid_reason': 0, 'no_timestamp': 0}`——170 条是 crash 事件，契约 §1.3 规定不进视频队列；视频事件跳过数为 0，无"整组消失"，无 `KEY_FALLBACK`。

### 3. 按课程 CLI 实跑（契约要求一课程一文件；无 `--course` 时多课程会拒绝导出）

| 课程 | 命令输出 |
|---|---|
| 算法入门（造数据） | `events=19 / mode=full / groups_total=13 / groups_exported=13 / fields_per_item=[15 × 13] / dedupe_max_per_key=1`，退出码 0 |
| 英语精读（造数据） | `events=12 / mode=full / groups_total=7 / groups_exported=7 / fields_per_item=[15 × 7] / dedupe_max_per_key=1`，退出码 0 |
| 视觉学习第一期（造数据） | `events=33 / mode=full / groups_total=15 / groups_exported=15 / fields_per_item=[15 × 15] / dedupe_max_per_key=1`，退出码 0 |

三门课视频事件合计 19 + 12 + 33 = 64 条，全部进清单；三份输出均无 `KEY_FALLBACK`、无 `SKIPPED_EVENTS`（仅 `OLD_URL_SYNTHESIZED` 合成提示）。按课程分文件合计 35 组次，全局去重后 34 组，差 1 组即 OI-03 §3.4 那例跨课程三元组 `ASSIGN-DEMO-002 / BV1ZZZZZZZZZ / p=9`（造数据产物，未改）。

### 4. 负例 CLI 实跑

```
events=3 / mode=full / groups_total=0 / groups_exported=0 / fields_per_item=[] / dedupe_max_per_key=0
WARNING KEY_FALLBACK: 1/3 条视频事件使用 payload.reason_code（契约键为 failure_reason），请上游修正
WARNING SKIPPED_EVENTS: 3 条事件未进入清单 {'non_video': 0, 'invalid_key': 0, 'invalid_reason': 3, 'no_timestamp': 0}
```

3 条事件全部因非法原因码被挡，0 组产出，演示整批拒收/告警成立。其中 `KEY_FALLBACK 1/3` 来自原样保留的那条旧事件（仍用 `reason_code` 键），属负例本身的保留原貌，不是正式 fixture 的问题。

CLI 输出文件在 MING：`C:\Users\hong2\workbuddy-muse\verify-20261201-0157\`（`algo.json` / `english.json` / `visual.json` / `negative.json` 及各 `.err.txt`）。

## 遗留问题

1. **完成标准里的"无 `SKIPPED_EVENTS`"按字面无法成立**：170 条 crash 事件按契约 §1.3 本来就不进视频队列，全量聚合时 `SKIPPED_EVENTS` 必然出现（`non_video: 170`）。实际达成的是"视频事件 0 跳过"（`invalid_key` / `invalid_reason` / `no_timestamp` 全为 0，无整组消失）。按课程 CLI 实跑时 crash 事件不带课程名、被 `--course` 过滤掉，那三份输出里确实无 `SKIPPED_EVENTS`。
2. **偏差 5 未改**：`assignment_id` 与 `course` 不是 1:1（同一三元组跨两个课程文件，实测 1 例）。按 OI-03 §3.4 属造数据产物，不需要改；将来若真出现跨课程作业，才需要升 v2 引入 `course_id`。
3. **`OLD_URL_SYNTHESIZED` 仍有 23/34**：fixture 未给显式 `old_url`，属 H2 导出侧的已知缺口（OI-03 §3.5 第 6 项建议的导出自检未做），不在本次任务范围内。
