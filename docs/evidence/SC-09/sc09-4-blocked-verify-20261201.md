# SC-09-4 改判核实：FAIL → 建议 BLOCKED（2026-12-01）

> 核实人：C 组改判 worker（Muse 子代理）｜分支 release/0.13.0，HEAD b423cca｜只读核实，未改业务代码，未配任何 webhook
> 验收项：停止 receiver 服务，2 分钟内企业微信群收到告警（`plans/SC-09-verify.md` #4，原结论 FAIL）
> 结论先行：**建议 BLOCKED**——告警代码两缺陷已修，真实 webhook 地址确实未配置（仓库内无任何已配地址值），且 timer 未安装、真机实测未做。

## 1. 核实结果

### 1a. 代码修复属实（我读源码核实）

`Muse改动/sc_health_alert.sh`（工作区，未提交）：
- 缺陷 A 已修：`post_wecom` 里 payload 为空时记 WARN、return 1、不发空体；`send_alert` 只在 POST 成功后才记 `LAST_ALERT`，失败则下轮重试（失败不再压住 1 小时重试）。
- 缺陷 B 已修：`:84` payload 用 `ensure_ascii=True`（纯 ASCII `\uXXXX` 转义，任何 locale 下都是合法 JSON）。
- 退出码：0 三项全通 / 1 任一不通；状态文件 `/var/lib/sc-health-alert.state`（新故障报一次、持续故障每小时复报）。

### 1b. webhook 地址确实未配置（不是猜的）

- 脚本头注释（2026-11-26 实查结论）原文：服务器配置 `/srv/studycheck/runtime/config/reporter-dry-run.json` 里 `wecom_webhook_url` 键**值为空**，未配置真实地址；其余命中 "webhook" 字样的只是 reporter 示例配置与 dry-run 代码，没有可用的已配 webhook。告警通道待定，需铭浩提供，写服务器端 `/etc/sc-health-alert.env`（一行 `WECOM_WEBHOOK_URL=<地址>`，0600 root 可读，不进任何仓库与聊天记录）。
- 我独立复核仓库侧：`git grep -l "WECOM_WEBHOOK_URL=" -- .` 全库仅命中两处——`Muse改动/sc_health_alert.sh`（从服务器端 env 文件读值，`WEBHOOK_URL="${WECOM_WEBHOOK_URL:-}"`，无赋值）与 `Muse改动/M8_云环境第一段_20261126.md`（文档）。**仓库内不存在任何已配的 webhook 地址值。**我没有、也不会自行配置。
- timer 未安装：`Muse改动/sc_health_alert.timer` 文件在仓库存在，但脚本头注释明确"待上线，未安装"；无任何安装/启用记录。

## 2. mock 计数差异（照实记录，不影响 BLOCKED 结论）

- closeout 称 mock webhook python3 可用 **4/4** + 不可用 **3/3**（含 log-only），合计 7 项；任务简报称 **5/5**。两者不一致。
- mock 脚本与原始输出未落盘在仓库（`docs/evidence/SC-09/` 只有 closeout 一文件），我无法重跑完整 mock 复核计数——计数属 worker 自述。

## 3. 阻塞条件原文

> 真机告警实测无法做，缺三件：① 真实企业微信 webhook 地址（需铭浩提供，写服务器端 `/etc/sc-health-alert.env`，不进仓库）；② 上线安装 `sc_health_alert.timer`；③ 真机停 receiver 服务后核对 2 分钟内群里收到告警。
> 解锁路径：铭浩提供 webhook 地址 → 安装 timer → 真机停 receiver 实测并记录告警时间。解锁责任人：铭浩（提供地址、批准安装与实测）。

## 4. 口径张力提醒（供总管定夺，不改 BLOCKED 结论）

- 验收要求"2 分钟内"收到告警，但脚本头注释建议的运行方式是 systemd timer **每 5 分钟**（或 cron 每 5 分钟）。停服后首次发现的最长延迟是 5 分钟（等下一轮触发），不是 2 分钟。
- 解锁时须二选一并留记录：把 timer 周期改到 ≤2 分钟，或由铭浩/主控确认接受 5 分钟发现延迟并相应调整验收口径。否则即使地址配好、timer 装好，真机实测仍可能在"2 分钟"这一字上不过。

## 5. 核实命令与退出码（均 2026-12-01 在 MING 实跑，ssh exit 0）

| 命令 | 结果 |
|---|---|
| `findstr /N wecom_webhook_url/ensure_ascii sc_health_alert.sh` | `:16` 头注释（值为空）；`:84 ensure_ascii=True` |
| `git grep -l "WECOM_WEBHOOK_URL=" -- .` | 仅 `Muse改动/sc_health_alert.sh`、`Muse改动/M8_云环境第一段_20261126.md` |
| `dir /B Muse改动\sc_health_alert.timer` | 文件存在（仓库内，未安装） |
