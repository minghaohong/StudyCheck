# 干净机矩阵报告：0.13.0（stable）

> 生成时间：2026-12-01T12:36:09+08:00｜工具：tools/verify/clean_machine_matrix.py
> 结论：**BLOCKED**｜共 66 格：PASS 0 / FAIL 0 / BLOCKED 0 / NOT RUN 66

## 候选包

- 版本：0.13.0｜源码 VERSION：0.13.0
- 安装包：StudyCheckSetup-v0.13.0.exe｜状态 PASS｜路径 D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheckSetup-v0.13.0.exe｜sha256 057022cc919eea9988b4ff8b5f00ab3eaa2d446c15e6a115fec077669e44f419
- 便携包：StudyCheck-v0.13.0-portable.zip｜状态 PASS｜路径 D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\release安装包\StudyCheck-v0.13.0-portable.zip｜sha256 410a8c00898b12026e1f2dfb88a3b8f57aaa25a5d17ca5011dc0d0368b685efd｜包内版本标记 0.13.0
- 更新清单：D:\Dev\StudyCheck\源码工作区\v0714-independent-20261024\03_前端\update_manifest.json｜清单版本 0.13.0｜状态 PASS

## 矩阵（6 行 x 11 步）

| 机器 | S01 安装 | S02 首启引导 | S03 导入 MD | S04 在线播放 | S05 下载播放 | S06 作答 | S07 自查 | S08 提交 | S09 回执 | S10 检查更新 | S11 一键反馈 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| M1 Win11 管理员英文名 | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN |
| M2 Win11 非管理员中文名 | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN |
| M3 Win10 无 WebView2 | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN |
| M4 Defender＋国产杀软 | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN |
| M5 代理＋限速 1Mbps | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN |
| M6 4GB 内存从上一正式版升级 | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN | — NOT RUN |

## 签字栏

- 执行人：待填
- 独立复跑人（不得与首执人相同）：待填
- 质量签字（冯思语）：待填
- 发版签字（不得与质量签字为同一人）：待填

## 口径

- 机器口径出处：任务书 `03_冯思语_任务书_v2_20261125.md` F6（6 个虚拟机快照 M1–M6）；任务简报所写 Hyper-V 4 + 实机 2 与任务书不一致，以任务书为准。
- 步骤口径出处：任务书 F5（11 步）；每步的操作/期望现象/出错时看什么日志以 SC-21 的 `docs/smoke_checklist.md` 为准，该文件已于 2026-12-01 03:15 合入真源。
- P0 未核清前从严：任何 FAIL 均按否决发版处理；P0 清单以 SC-21 `docs/release_gate.md` 为准。
