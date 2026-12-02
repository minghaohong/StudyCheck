# SC-45 依赖锁定与新机一条命令启动 · 核查表

> 负责人：黄君御｜优先级：P1｜复核人：verify-conclusions agent｜创建：2026-12-01｜结论核定：2026-12-01

| # | 验收标准（任务书原文） | 操作 | 证据 | 结论 | 复核人 | 日期 |
|---|---|---|---|---|---|---|
| 1 | 把 requirements.txt 中被注释的依赖（pywebview、playwright、yt-dlp 等）整理成 requirements-lock.txt（固定版本，必要时附哈希） | `grep -c "==" requirements-lock.txt`，核三个包在内 | 仓根 `requirements-lock.txt` 3005B 实测存在（`docs/evidence/SC-WITNESS/H1_smoke.md` S01 ls）；`R1_R2_verify_matrix.md` R1-E1 PASS | PASS | verify-conclusions agent | 2026-12-01 |
| 2 | 新增 scripts/bootstrap.ps1 完成 venv 创建、依赖安装和自检 | `powershell -File scripts/bootstrap.ps1` | `scripts/bootstrap.ps1` 6950B 实测存在（同上 S01 ls）；R1-E1 PASS；干净机实跑留证缺（随 #5） | PASS | verify-conclusions agent | 2026-12-01 |
| 3 | 工具脚本中写死的 D:\Dev\… 改为参数或相对路径 | `grep -rn "D:\\\\Dev" --include=*.py --include=*.ps1 .` | R1-E1：hardcoded=0（2026-12-01 机器判） | PASS | verify-conclusions agent | 2026-12-01 |
| 4 | 修复 README 乱码（统一 UTF-8） | 读 `03_前端/README.md`，查 U+FFFD | 2026-12-01 全量实查 24 个 README：全文 strict UTF-8、U+FFFD=0、零 mojibake；仅 03_前端/README.md 带 BOM，已去 BOM（1732→1729B，正文 SHA-256 不变）；回归 scripts/check_readme_encoding.py 24/24 PASS。证据：`docs/evidence/SC-45/readme-utf8-fix-20261201.md`（旧单文件复核见 readme-utf8-check-20261201.txt） | PASS | WorkBuddy 主控 | 2026-12-01 |
| 5 | 冯思语在一台从未装过本项目的电脑上，只按 README 操作，30 分钟内启动成功 | 干净机计时 | 前置件（lock/bootstrap）已存在；需干净机 + 他人执行，实录未发生 | BLOCKED | verify-conclusions agent | 2026-12-01 |
| 6 | 全量测试通过数与 CI 一致 | 本地全量 vs CI 日志对比测试数 | 本地 518 / 328 / 987 全绿（`docs/evidence/SC-03/local-ci-rerun-20261201.md`）；remote CI 基准缺失，无法比对 | BLOCKED | verify-conclusions agent | 2026-12-01 |

## 备注

- 本卡当前通过率：66.7%（PASS 4 / 6，计分 6；verify_count.py 现场重算）
- 验收原文出处：`sc_split/05_黄君御.md:30-31`（2026-11-21 项目任务书 第六部分）
- 拆分说明：原文验收为一句两段，前半的 4 项交付要求按分号拆行。
- 2026-12-01 修订：#4 README 全量复核通过（24 文件 strict UTF-8、U+FFFD=0，去 BOM 后回归全绿）。卡级：PASS 4 / BLOCKED 2。
- 剩余动作：安排干净机 30 分钟执行并计时留证；Actions 首跑后比对测试数。
