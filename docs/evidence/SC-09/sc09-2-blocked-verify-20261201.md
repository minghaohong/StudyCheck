# SC-09-2 改判核实：FAIL → 建议 BLOCKED（2026-12-01）

> 核实人：C 组改判 worker（Muse 子代理）｜分支 release/0.13.0，HEAD b423cca｜只读核实，未改业务代码
> 验收项：部署一个故意让 /health/ 失败的版本，脚本自动回滚，服务恢复（附输出）（`plans/SC-09-verify.md` #2，原结论 FAIL）
> 结论先行：**建议 BLOCKED**——回滚代码已在工作区实现并通过语法检查，只剩真机部署演练（故意弄坏 /health/ 后跑 `deploy.sh` 看自动回滚），而演练要的测试服尚未安装、上线冻结未解除。

## 1. 核实结果

- 三函数均已落盘（工作区，未提交）：
  `源码工作区/v0714-independent-20261024/02_后端/homework_web/deploy/deploy.sh`
  - `backup_deploy()` :21（部署前快照：代码 + 两库 + service/nginx 配置，快照 `BACKUP_ROOT/deploy-YYYYMMDD-HHMMSS/`）
  - `rollback_deploy()` :51（从快照恢复代码 + 两库 + 配置并修正属主/权限）
  - `prune_backups()` :70（只留最近 3 份，按快照名排序删旧）
  - 接线：`:132` 调 `backup_deploy`；`:196` 成功分支调 `prune_backups`；`:199` 失败分支调 `rollback_deploy`。
- 改前对照：`git show HEAD:<同路径>`（HEAD 版）grep `rollback|备份|回滚` **0 命中**，且 Linux `bash -n` exit 0——HEAD 版确实无备份无回滚，与 plan 改前记录一致。
- 语法：MING Git Bash `bash -n deploy.sh` **exit 0**（我实跑）。
- 行尾注意（不影响结论，供部署时核对）：工作区版是 CRLF（208/208 行）；仓库 `.gitattributes` 规定 `*.sh text eol=lf`，`core.autocrlf=false`——入库后即为 LF。服务器端部署须以入库后的 LF 版为准，不要直接拷工作区 CRLF 版上服务器（Linux bash 对 `backup_deploy() {\r` 会报 syntax error，我在本地 Linux 实测 `bash -n` exit 2；Git Bash 的 MSYS bash 容忍 CRLF，故 exit 0）。

## 2. mock 计数差异（照实记录，不影响 BLOCKED 结论）

- `docs/evidence/SC-09/sc09-closeout-20261201.md` 称 mock **11/11**；任务简报称 **12/12**。两者不一致。
- mock 脚本与原始输出**未落盘**在仓库（`docs/evidence/SC-09/` 只有 closeout 一文件），我无法重跑完整 mock 复核计数——计数属 worker 自述。
- BLOCKED 结论不依赖该计数：即使 mock 全过，验收要的仍是真机演练输出。

## 3. 阻塞条件原文

> 真机部署演练无法做：需在测试服上故意弄坏 /health/ 后跑 deploy.sh，观察自动回滚与服务恢复并贴输出；但测试服尚未安装（P0-3 候选包 + 安装未发生），且 0.13.0 处于"已做好、待上线"冻结期。
> 解锁路径：铭浩解除上线冻结 / 批准演练 → 测试服安装完成 → 在测试服上做故意弄坏 /health/ 的回滚演练并留原始输出。解锁责任人：铭浩（冻结/演练拍板）、测试服安装负责人。

## 4. 核实命令与退出码（均 2026-12-01 在 MING 实跑）

| 命令 | 结果（ssh exit 0） |
|---|---|
| `findstr /N backup_deploy/rollback_deploy/prune_backups deploy.sh` | `:17` 注释、`:21`、`:51`、`:70` 定义，`:132`、`:196`、`:199` 调用 |
| Git Bash `bash -n deploy.sh` | exit 0 |
| `git show HEAD:…/deploy/deploy.sh > %TEMP%\deploy-head.sh` 后本地 `grep -c $'\r'` / `bash -n` / `grep rollback\|备份\|回滚` | CR 行 0；`bash -n` exit 0；回滚相关 0 命中 |
| 本地 Linux `bash -n` 工作区版（CRLF） | exit 2（行尾问题，见 §1） |
| `git config core.autocrlf` + `type .gitattributes` | `false`；`*.sh text eol=lf` |
