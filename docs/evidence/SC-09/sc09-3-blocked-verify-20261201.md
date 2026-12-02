# SC-09-3 改判核实：FAIL → 建议 BLOCKED（2026-12-01）

> 核实人：C 组改判 worker（Muse 子代理）｜分支 release/0.13.0，HEAD b423cca｜只读核实，未改业务代码
> 验收项：从昨天的备份恢复到一台新机器，教师后台数据完整（`plans/SC-09-verify.md` #3，原结论 FAIL）
> 结论先行：**建议 BLOCKED**——恢复工具已实现，只剩真机恢复演练（排期 + 新机器 + 教师后台核数）。

## 1. 核实结果

- `Muse改动/sc_restore.py` 存在（未提交）：`dir` 实查 5,462 字节，2026/12/01 08:49；137 行。
- 行为与 closeout 所述一致（我读源码核实）：
  - 读 `daily-YYYYMMDD/manifest.json`，逐文件验 sha256，任一不符即中止、不写任何文件；
  - 目标已有同名文件且无 `--force` 则拒绝覆盖（exit 2，防误覆盖生产库）；
  - 复制三库（accounts.sqlite3、review_results.sqlite3、learning_sessions.db）→ 权限 0600 → 逐库 `PRAGMA integrity_check`，任一非 ok 即中止；
  - 退出码：0 成功 / 1 参数或校验或恢复失败 / 2 目标已有文件且未给 `--force`。
- 我实跑：本地 `python3 -m py_compile sc_restore.py` exit 0；`python3 sc_restore.py --help` exit 1（--help 不是合法参数：以 `--` 开头的参数被过滤后实参数为 0 个≠2 个，打印用法到 stderr 后返回 1；用法文本本身与上述一致。2026-12-01 主控用 subprocess 实测 RC=1，源码 `main()` 的 `len(args) != 2` 分支可证）。
- 已知限制（closeout 已记，我确认属实）：`sc_backup_daily.py` 顶行 `import fcntl`（Unix 专属），无法在 MING（Windows）上跑——备份脚本自身的执行是服务器端步骤；mock 用的是手工按 exact 格式建的备份目录。

## 2. mock 计数差异（照实记录，不影响 BLOCKED 结论）

- closeout 称 mock **17/17**；任务简报称 **15/15**。两者不一致。
- mock 脚本与原始输出未落盘在仓库（`docs/evidence/SC-09/` 只有 closeout 一文件），我无法重跑完整 mock 复核计数——计数属 worker 自述。
- BLOCKED 结论不依赖该计数：即使 mock 全过，验收要的仍是"昨日备份 → 新机器 → 教师后台核数"的真机演练。

## 3. 阻塞条件原文

> 真机恢复演练无法排期执行：需一台新机器 + 一次从昨日备份恢复并登录教师后台核对数据完整的实操；目前无排期、无新机器。
> 解锁路径：铭浩排期并提供/指定一台新机器 → 在新机上跑 sc_restore.py 恢复昨日备份 → 登录教师后台核对数据完整并留记录。解锁责任人：铭浩（排期与机器拍板）。

## 4. 核实命令与退出码（均 2026-12-01 实跑）

| 命令 | 结果 |
|---|---|
| `dir "D:\Dev\StudyCheck\Muse改动\sc_restore.py"`（MING，ssh exit 0） | 5,462 字节，2026/12/01 08:49 |
| 本地 `grep -n manifest\|sha256\|integrity_check\|force sc_restore.py` | `:80-101` manifest+sha256 预校验；`:61` integrity_check；`:69` force；`:29` 退出码说明 |
| 本地 `python3 -m py_compile` / `--help` | py_compile exit 0；--help exit 1（未定义参数，见 §1） |
