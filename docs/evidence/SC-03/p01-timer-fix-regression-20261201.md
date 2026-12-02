# P0-1 计时复用缺陷修复与全量回归证据（2026-12-01）

## 结论

- 计时复用缺陷已修好并经全量回归验证：联调 **999 passed、11 skipped、0 失败**，279.31s，EXIT:0。
- `test_timer_session_reuse_keeps_effective_seconds` 通过；18 例 SC-33 专项全过。
- Gate 1 本地部分已全绿；remote 仍缺，Gate 1 整体仍为 BLOCKED。

## 缺陷与修复

- 缺陷（接管手册 `AI_TAKEOVER_HANDOVER.md` §7）：`test_timer_session_reuse_keeps_effective_seconds`——`get_or_create_session` 后两次 `apply_heartbeat`（client_timestamp=1000.0/1005.0、seq=1/2）应累计 5 秒，实际 0.0。08:10 在 `4f3417a` 上复现：`assert 0.0 == 5 ± 0.01`，1 failed，EXIT=1。
- 根因：`apply_heartbeat` 的 delta 逻辑没错，但末尾 SC-33 重算从 `learning_heartbeats` 重建 facts 后调 `evaluate_effective_seconds(facts, params=sc33_params)` 覆盖 `effective_seconds`。`sc33_params` 默认 `missing_field_policy="conservative"`，用例心跳没传 `interaction_ok` 和 `speed`，`_instant_ok` 在 conservative 下 C3（交互）/C4（倍速）对缺字段直接 hard_fail，整段不计 → 0.0。
- 修复：只改 `02_后端/receiver/timer_store.py` 一处——`apply_heartbeat` 的 SC-33 重算调用改为 `params=_replace(sc33_params, missing_field_policy="lenient")`，并加注释。lenient 只对缺字段宽容（仍标 low_confidence），显式坏值（`interaction_ok=False`、speed 超限）照样拦。改动未提交（工作区状态，`git diff --stat` 计 7 行）。

## 验证（全部真实跑过）

### 单用例

- 命令：`python -m pytest tests/test_v060_student_flow.py::test_timer_session_reuse_keeps_effective_seconds -q`（04_联调与验收）
- 结果：`1 passed in 0.37s`，EXIT:0（2026-12-01 复跑）

### SC-33 专项 18 例

- 命令：`python -m unittest receiver.test_timer_decision_sc33`（02_后端）
- 结果：`Ran 18 tests in 0.216s`，OK，EXIT:0（2026-12-01 复跑）

### 全量联调回归

- 命令：`python -m pytest` 全量（04_联调与验收）
- 环境变量：`DJANGO_SECRET_KEY=test-fake-secret-key-local-ci-only-20261201`（测试专用假密钥）、`DJANGO_DEBUG=false`、`DJANGO_DATABASE_PATH` 与 `REVIEW_DATABASE_PATH` 均指 tmp/系统临时目录（绝不指向仓库真实库）
- 结果：`999 passed, 11 skipped, 4 subtests passed in 279.31s (0:04:39)`，EXIT:0
- 原始日志：`C:\Users\hong2\pytest-full.log`（退出码 `C:\Users\hong2\pytest-full.exit`，内容 `EXIT:0`）
- 运行方式：WMI `Win32_Process.Create` 脱离（PID 57488），因 SSH 前台跑长测试会 Broken pipe
- 基线：HEAD `b423cca`（交接收口：长文本彻底脱敏+基线224）＋未提交的 `timer_store.py` lenient 补丁
- 注意：回归运行时工作区另有其他 worker 的未提交改动（SC-11 基线、SC-12/SC-34/SC-41 verify 卡、P2 数字统一等），均不涉及 `timer_store.py` 与计时用例，不影响计时结论。

## verify_count.py（本次收尾时重跑）

- 退出码：0
- 总计行：PASS=61  FAIL=12  BLOCKED=24  NOT RUN=0  N/A=9
- SC-03 在 verify-count JSON 中的片段：
```
   "pass_rate": 1.0,
      "card_status": "PASS"
    },
    {
      "card_id": "SC-03",
      "items_total": 4,
      "PASS": 1,
      "FAIL": 0,
      "BLOCKED": 3,
      "NOT_RUN": 0,
      "N_A": 0,
      "scored": 4,
      "pass_rate": 0.25,
      "card_status": "BLOCKED"
    },
    {
      "card_id": "SC-04",
      "items_total": 5,
      "PASS": 3,
      "FAIL": 1,
      "BLOCKED": 0,
      "NOT_RUN": 0,
      "N_A": 1,
      "scored": 4,
      "pass_rate": 0.75,
      
```
- 输出尾部：
```
9  (61/97)

�𿨣�
  SC-01     5  P=3  F=1  B=0  NR=0  NA=1   FAIL
  SC-02     4  P=3  F=0  B=0  NR=0  NA=1   PASS
  SC-03     4  P=1  F=0  B=3  NR=0  NA=0   BLOCKED
  SC-04     5  P=3  F=1  B=0  NR=0  NA=1   FAIL
  SC-05     4  P=3  F=1  B=0  NR=0  NA=0   FAIL
  SC-06     3  P=3  F=0  B=0  NR=0  NA=0   PASS
  SC-07     3  P=3  F=0  B=0  NR=0  NA=0   PASS
  SC-08     4  P=2  F=0  B=2  NR=0  NA=0   BLOCKED
  SC-09     5  P=0  F=4  B=0  NR=0  NA=1   FAIL
  SC-11     5  P=1  F=4  B=0  NR=0  NA=0   FAIL
  SC-12     5  P=5  F=0  B=0  NR=0  NA=0   PASS
  SC-13     4  P=3  F=0  B=1  NR=0  NA=0   BLOCKED
  SC-15     4  P=0  F=0  B=0  NR=0  NA=4   N/A
  SC-21     3  P=0  F=0  B=3  NR=0  NA=0   BLOCKED
  SC-22     4  P=1  F=0  B=3  NR=0  NA=0   BLOCKED
  SC-23     4  P=3  F=0  B=1  NR=0  NA=0   BLOCKED
  SC-24     4  P=1  F=1  B=2  NR=0  NA=0   FAIL
  SC-25     4  P=0  F=0  B=4  NR=0  NA=0   BLOCKED
  SC-31     7  P=6  F=0  B=0  NR=0  NA=1   PASS
  SC-33     3  P=2  F=0  B=1  NR=0  NA=0   BLOCKED
  SC-34     5  P=4  F=0  B=1  NR=0  NA=0   BLOCKED
  SC-41     7  P=7  F=0  B=0  NR=0  NA=0   PASS
  SC-42     4  P=3  F=0  B=1  NR=0  NA=0   BLOCKED
  SC-45     6  P=4  F=0  B=2  NR=0  NA=0   BLOCKED

```

## 关联订正

- `docs/release/known-issues-0.13.0.md`：KI-01（本地已全绿，remote 仍缺）、KI-08（计时复用缺陷已闭合，端到端真机复核仍待做）
- `docs/release/release-checklist-0.13.0.md`：Gate 1（本地 PASS / remote BLOCKED）；汇总行“BLOCKED 3（1、4、5）”条数不变
- 未动：`plans/SC-03-verify.md`（SC-03 卡本身是否改判由主控定）；Gate 8 的汇总数字（P2 数字统一 worker 在处理）；生产服务与数据库；红级文件
