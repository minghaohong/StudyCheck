# StudyCheck 0.13.0 发版门禁与 P0 清单

> 依据：《StudyCheck项目组_项目说明与改进任务书》§7.3 八条发版门禁。  
> 结论词：`GO` / `NO-GO` / `BLOCKED`。  
> 纪律：任何 P0 失败直接 `NO-GO`；非 P0 失败需要负责人书面豁免才能进入下一轮，不得默认放行。

## 一、8 条发版门禁

| # | 门禁 | P0 | PASS 标准 | 当前证据 | 当前状态 |
|---|---|---|---|---|---|
| 1 | CI 全绿；两端测试通过数 ≥ 上版 | 是 | remote Actions 全部作业成功；后端/学生端通过数不低于 0.12.1 | `docs/evidence/SC-03/local-ci-rerun-20261201.md`（本地全绿） | **BLOCKED**：无 remote/Actions |
| 2 | 清单三处版本＋包内标记＋sha256 一致 | 是 | `VERSION`、`APP_VERSION`、`manifest.version`、包内 `system/version.json`、安装/便携包哈希全部 0.13.0 一致 | `docs/evidence/SC-02/version-consistency.txt` 为 0.12.1 口径 | **FAIL**：0.13.0 未抬版/未构建 |
| 3 | 冒烟 11 步在 M1/M2 通过；矩阵 M3–M6 无 P0 | 是 | `docs/smoke_checklist.md` M1/M2 11/11 PASS；M3–M6 矩阵无 P0 FAIL | `docs/evidence/SC-WITNESS/H1_smoke.md` 11/11 BLOCKED | **FAIL** |
| 4 | 上两版升级数据完整＋快照＋回滚演练 | 是 | 0.12.0→0.13.0、0.12.1→0.13.0 各一次真实升级；关键数据 diff 空；回滚后可启动 | `docs/release/rollback-0.13.0.md` 仅纸面步骤 | **FAIL** |
| 5 | 故意触发异常，看板 5 分钟内可见 | 是 | 真实事件投递→看板可见 ≤300s；带事件 ID、时间戳、接口响应 | 未做真链路 | **FAIL** |
| 6 | gitleaks 0 泄露 | 是 | 全历史扫描 `EXIT=0` 且 `no leaks found` | `docs/evidence/SC-01/gitleaks-baseline-215-20261201.md`，217 行基线 | **PASS** |
| 7 | CHANGELOG／已知问题／回滚方法已写 | 是 | 三件齐且第二人读过并确认能照做 | `CHANGELOG.md`、`docs/release/known-issues-0.13.0.md`、`docs/release/rollback-0.13.0.md` | **PASS（待第二人复核）** |
| 8 | 本版所有卡有 verify.md 且结论通过 | 是 | 24 张 verify 每条结论有证据；无未豁免 FAIL/BLOCKED | `plans/SC-*-verify.md` 骨架已建，结论未全绿 | **FAIL** |

## 二、P0 快速否决项

在完整 11 步冒烟之外，以下任一项失败即为 `NO-GO`：

1. 安装/解压后程序无法启动，或首启崩溃。
2. 导入合法逐集 MD 失败、集数/题数与源 MD 不一致。
3. 视频播放/下载链路完全不可用；或本地下载文件不可播放。
4. 作答保存失败、自查结果被清零、分数明显错乱。
5. 完整作业无法提交；提交成功但本地/服务端回执缺失。
6. 检查更新误报成功、哈希校验失败仍放行。
7. 反馈链路断网/服务端失败时误报“已受理”。
8. 升级后学习进度、作答记录、提交回执丢失。
9. 回滚后无法回到上一版或数据不完整。
10. `VERSION` / `APP_VERSION` / `manifest.version` / 包内版本标记不一致。
11. gitleaks 出现真实凭据命中；测试样例假值必须能解释。
12. 本地服务把作答正文、隐藏评分块、凭据写入反馈包。

## 三、发版判定

- **GO**：8 条门禁 PASS；11 步 M1/M2 全 PASS；M3–M6 无 P0 FAIL；四栏签字齐。
- **NO-GO**：任一 P0 FAIL；任一门禁 FAIL 且无负责人书面豁免。
- **BLOCKED**：缺候选包、缺 remote、缺真机、缺清单原文、缺签字人等，尚未形成完整判定。

## 四、签字

| 项 | 姓名 | 时间 | 结论 |
|---|---|---|---|
| 执行人 | | | |
| 独立复跑人 | | | |
| 质量签字 | | | |
| 发版签字 | | | |
