# SC-22 矩阵改判核实：FAIL → 建议 BLOCKED（2026-12-01）

> 核实人：C 组改判 worker（Muse 子代理）｜分支 release/0.13.0，HEAD b423cca｜只读核实，未打候选包，未改业务代码
> 验收项：SC-22-1 每个候选版本出一份《矩阵报告》（6 行 × 冒烟 11 步，三态判定）与 SC-22-2 每格附反馈编号（`plans/SC-22-verify.md` #1/#2/#3，原 PDF 口径 FAIL；plan 已按"外部条件缺失"记 BLOCKED）
> 结论先行：**建议 BLOCKED**——0.13.0 候选包不存在，矩阵 66 格全 NOT RUN、`feedback_id` 全空，逐格核实如下。

## 1. 核实结果（矩阵文件现状，我读 JSON 核实）

`docs/evidence/SC-22/clean-machine-matrix-20261201.json`（生成时间 2026-12-01T03:06:29+08:00）：

- `summary`：`{total: 66, passed: 0, failed: 0, blocked: 0, not_run: 66}`；`verdict: BLOCKED`。
- `"NOT RUN"` 全文出现 **66** 次；`"feedback_id": ""` 全文出现 **66** 次（66 格反馈编号全空）。
- `machines`：M1–M6 六行齐全（M1 Win11 管理员英文名、M2 Win11 非管理员中文名、M3 Win10 无 WebView2、M4 Defender＋国产杀软、M5 代理＋限速 1Mbps、M6 4GB 内存从上一正式版升级）。
- `candidate`：安装包 `StudyCheckSetup-v0.13.0.exe` path/sha256 均空、status BLOCKED；便携包 `StudyCheck-v0.13.0-portable.zip` path/sha256/package_version 均空、status BLOCKED；`manifest.version: 0.12.1`（生成时）、`source_version: 0.12.1`。

## 2. 候选包确实不存在（三重核实）

| 核实 | 结果（ssh exit 0） |
|---|---|
| 仓库根 `dir StudyCheckSetup-v0.13.0.exe` / `dir StudyCheck-v0.13.0-portable.zip` | 均"找不到文件" |
| `git ls-files \| findstr v0.13.0` | 0 命中（无任何 0.13.0 产物被跟踪） |
| `dir /B 06_运维` | 只有到 v0.12.1 的清单快照（`update_manifest.v0.12.1.json`），无 0.13.0 产物 |

## 3. 阻塞条件原文

> 0.13.0 候选包不存在（安装包与便携包均无、sha256 均无），六快照 M1–M6 未就绪、无正式反馈通道——66 格无一格可填，`feedback_id` 无一格可附。
> 解锁路径：构建 0.13.0 候选包（安装包 + 便携包 + 清单，含 sha256）→ 六快照就绪 → 按 `docs/evidence/SC-22/clean-machine-matrix-plan-20261201.md` 跑满 66 格并回填反馈编号。解锁责任人：候选包构建负责人/主控、矩阵执行人（卡负责人冯思语）、反馈通道负责人（plan §6 阻塞项 7：无正式反馈通道）。

## 4. 变化点提醒（不影响 BLOCKED 结论）

- 矩阵文件生成后，工作区发生了抬版：`03_前端/VERSION` 现为 `0.13.0`，`update_manifest.json` 的 `version` 现为 `0.13.0`（两者均未提交）。因此矩阵 JSON 里"manifest 0.12.1"的记录已过期——但这不改变 BLOCKED：清单版本号变了，**产物仍不存在**，仍无东西可装到干净机上。
- 另：`docs/release/release-checklist-0.13.0.md:12` 与 `known-issues-0.13.0.md` 的 KI-06 仍写"0.13.0 未抬"，与工作区已抬版的现状不符——那是另一 worker 的文件，我未碰，请总管同步。
- 本项我未打候选包（任务明确"不用你打"），只核实到"不存在"为止。

## 5. 核实命令与退出码（均 2026-12-01 实跑）

| 命令 | 结果 |
|---|---|
| 本地 `python3 -c` 读矩阵 JSON | summary 66/0/0/0/66，verdict BLOCKED；candidate 两产物 path/sha256 全空 |
| 本地 `grep -o 'NOT RUN' … \| wc -l` / `grep -c feedback_id` | 66 / 66 |
| MING `dir` 两候选包 | 均"找不到文件"（ssh exit 0） |
| MING `git ls-files \| findstr v0.13.0` | 0 命中 |
| MING `findstr "version" update_manifest.json` | `"version": "0.13.0"`（工作区，未提交） |
