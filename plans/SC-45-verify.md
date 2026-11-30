# SC-45 依赖锁定与新机一条命令启动 · 核查表

> 负责人：黄君御｜优先级：P1｜复核人：自查｜创建：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 把 requirements.txt 中被注释的依赖（pywebview、playwright、yt-dlp 等）整理成 requirements-lock.txt（固定版本，必要时附哈希） | `grep -c "==" requirements-lock.txt`，核三个包在内 | | 待核 | 自查 | |
| 2 | 新增 scripts/bootstrap.ps1 完成 venv 创建、依赖安装和自检 | `powershell -File scripts/bootstrap.ps1` | | 待核 | 自查 | |
| 3 | 工具脚本中写死的 D:\Dev\… 改为参数或相对路径 | `grep -rn "D:\\\\Dev" --include=*.py --include=*.ps1 .` | | 待核 | 自查 | |
| 4 | 修复 README 乱码（统一 UTF-8） | 读 `03_前端/README.md`，查 U+FFFD | | 待核 | 自查 | |
| 5 | 冯思语在一台从未装过本项目的电脑上，只按 README 操作，30 分钟内启动成功 | 干净机计时 | | 待核 | 自查 | |
| 6 | 全量测试通过数与 CI 一致 | 本地全量 vs CI 日志对比测试数 | | 待核 | 自查 | |

## 备注

- 本卡当前通过率：0%（进度报告 §二 总表）
- 验收原文出处：`sc_split/05_黄君御.md:30-31`（2026-11-21 项目任务书 第六部分）
- 拆分说明：原文验收为一句两段，前半的 4 项交付要求按分号拆行。
