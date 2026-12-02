# SC-05-4 复核证据 · 先交设计文档并评审再写码（2026-12-01）

- 复核人：SC-05 复核 worker（A2 组，只复核）
- 仓库：`D:\Dev\StudyCheck`，分支 `release/0.13.0`，HEAD `b423ccafbf523364aa011384e00d2d67401a6b77`
- 原结论：FAIL（无任何设计文档）→ **本次复核：BLOCKED**
- 依据文件：`docs/design/sc05-device-token-design-20261201.md`

## 结论

设计文档确实在 git 跟踪内且内容完整；只剩真人评审签字，agent 不能代签。
判 **BLOCKED**。

## 核查（本次独立跑）

```text
命令：git -C D:\Dev\StudyCheck log --oneline -1 21b0cf3
结果：21b0cf3 SC05证据: Muse补齐完整测试链与设计文档，退出码 0
命令：git -C D:\Dev\StudyCheck ls-files docs/design/sc05-device-token-design-20261201.md
结果：docs/design/sc05-device-token-design-20261201.md（在跟踪内），退出码 0
命令：git -C D:\Dev\StudyCheck log --oneline --follow -- docs/design/sc05-device-token-design-20261201.md
结果：21b0cf3（新）/ 8bf1274（旧），退出码 0；工作区对该文件无未提交修改
命令：wc -l（本地拉回的副本）
结果：168 行
```

行数说明：任务简报称设计文档“106 行”，实测 HEAD 版为 **168 行**——内容更完整
而非更少，简报数字与实测不符，特此更正。

## 内容完整性（已读全文 168 行）

- §1 模型：`DeviceToken`（`accounts/models.py:66`，字段 user / device_id / device_label /
  token_hash / auth_mode / created_at / last_used_at / revoked_at，方法 issue / revoke /
  mark_used / hash_token）与 `ActivationCode`（同文件 `:138`），迁移
  `accounts/migrations/0002_activationcode_devicetoken.py`；
- §8 评审表：评审人一栏为“（待签字）”，结论栏为“**BLOCKED，待评审人签字**”，
  并注明“本次只补了设计文档与评审表骨架；无真人评审，不编造评审人姓名、日期与结论。
  评审人签字后，SC-05-4 才算闭环”；
- 文件头状态行亦写明“评审结论 **BLOCKED，待评审人签字**（见第 8 节，无真人评审，不编造）”。

## 为什么不是 PASS

验收要求是“先交设计文档**并经评审**，再写代码”。文档已补，但评审未发生：
评审人、评审日期、评审结论三栏均为空白，无真人签字。agent 不能代签评审人。

另记一笔时序欠账（不影响 BLOCKED 判定，供主控参考）：代码先于设计文档写成，
“先设计后写码”的时序事后无法消除——真人签字闭合的是“评审”，不是时序本身；
是否接受事后评审闭环，由主控/铭浩定夺。

## 剩余动作（外部条件）

真人评审人审阅本文档并签字（姓名 + 日期 + 结论），签字后由主控/复核方改判。

## 未碰

红级文件、生产服务与数据库、令牌：均未动；未提交 git。
