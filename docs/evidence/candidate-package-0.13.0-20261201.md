# 0.13.0 候选包构建收口 · 2026-12-01

## 1. 联调白名单修复

- 失败：`04_测试与联调\tests\test_integrated_modules.py::test_integrated_frontend_contract`（line 126），`查询了不存在的 id：['snapshotRestoreSection']`。
- 根因：`snapshotRestoreSection` 由 app.js:2447 `section.id = 'snapshotRestoreSection'` 动态创建，不在 index.html 静态 markup 里，也不在 `id="..."` 字面量里；契约测试的 `ids` 集合只认 `id="..."`，故判缺。经全量核查：app.js 里 `querySelector('#...')` 共 159 个 id，缺失的仅此 1 个；其余 `.id = '...'` 动态 id 中，answerWindowBadge 虽被该测试查询（app.js:650 `querySelector('#answerWindowBadge')`），但 index.html:171 已有静态 `id="answerWindowBadge"` 字面量，测试的 ids 集合已包含它，无需补白名单；其余 5 个（resetCustomGlass、djangoBaseUrlInput、snapshotRestoreButton、snapshotRestoreList、snapshotRestoreStatus）均未被该测试查询，无需补。v06.js 不在该测试读取范围内。
- 修复：仅改测试白名单，`ids |= {"snapshotRestoreSection"}` + 注释（来源 SC-05/SC-08 前端接线）；未动产品代码（v06.js/app.js/index.html），未改断言逻辑。文件：`04_测试与联调\tests\test_integrated_modules.py`（+4 行）。
- 验证：单测 1 passed in 0.14s；联调全量 1008 passed、11 skipped、4 subtests passed in 253.44s，0 失败（脱离会话 WMI 跑，Django 测试环境变量与 12:04 全量回归一致）。日志：`tmp\fix-whitelist-20261201\`（STATUS.txt、01-single.log、02-integration-full.log）。
- 全量回归综合（同一源码树）：后端 572 OK（12:04 跑，165s）、前端 358 passed（12:04 跑，10.69s）、联调 1008 passed（12:23 跑，253.44s）。后端/前端在白名单修复前跑的，修复只改联调测试文件，不影响这两套结果。
- 事故记录：第一轮验证 runner 失败（exit 4，1 秒）：.ps1 文件无 UTF-8 BOM，PowerShell 5.1 按 GBK 读文件，中文路径被破坏；补 BOM 后重跑通过。教训：所有含中文路径的 .ps1 必须带 UTF-8 BOM。

## 2. 候选包构建

- 命令：`03_前端\build_installer.ps1`（默认 stable，未加 STUDYCHECK_WRITE_MANIFEST=1），脱离会话 WMI 跑，2026-12-01 12:24:38–12:29:16，exit 0。日志：`tmp\build-0130-20261201\build.log`（5321 行）。
- 产物（`release安装包/`）：
  - `StudyCheckSetup-v0.13.0.exe`，172,895,559 B（≥95MB），sha256 `057022cc919eea9988b4ff8b5f00ab3eaa2d446c15e6a115fec077669e44f419`
  - `StudyCheck-v0.13.0-portable.zip`，185,324,605 B，sha256 `410a8c00898b12026e1f2dfb88a3b8f57aaa25a5d17ca5011dc0d0368b685efd`，2108 条目、仅含 `system/`，`system/version.json` = `{"version": "0.13.0"}`
- 哈希双重核对：构建脚本打印值与独立重算值一致。
- 未发布：产物只在 MING 本地仓库，未复制到 /opt/studycheck-updates，未建 GitHub release，未部署、未动生产。

## 3. 清单重生成

- 障碍：`make_manifest.py` 对“已存在但值不同”的 sha256/大小字段报硬错误（拒绝静默覆盖描述不同 bits 的清单）。当前清单 version 已是 0.13.0，但 4 个哈希/大小字段仍是 0.12.1 的值（抬版时明确定下等包打好再生成，见 CHANGELOG 09:47 行）。
- 做法（脚本认可的缺失字段路径）：先备份清单到 `tmp\build-0130-20261201\update_manifest_before.json`，再删 4 个残留字段（sha256、file_size_bytes、portable_sha256、portable_size_bytes），其余字段原样保留；`make_manifest.py --check-only` exit 0 → 正式生成 exit 0 → 手工改 changelog 为 0.13.0 内容、updated_at 推进到 2026-12-01 12:33:18+08:00 → 再 `--check-only` exit 0。
- 结果：version 0.13.0，sha256/大小与产物一致（见 §2），changelog 为 0.13.0 七条，updated_at 2026-12-01 12:33:18+08:00。`verify_version.py --installer ... --channel stable`：VERSION / APP_VERSION / manifest.version 全 0.13.0，版本一致性通过。
- 未动字段（脚本不碰）：download_url（GitHub 在前）/ fallback_url（自有服务器在前）——与 11-24“主源走自有服务器”决策仍不一致；只有走发布流程（STUDYCHECK_WRITE_MANIFEST=1，build_installer.ps1 内联块）才会对齐，本次未走发布流程，留待发版时定。

## 4. Gate 4 演练（本地部分）

- dry-run：P1/P2 PASS，exit 0。
- 真实演练：`upgrade_rollback_drill.py --version 0.13.0 --from-version 0.12.1 --execute --workdir %TEMP%/studycheck-drill-0130 --json --report`，2026-12-01 12:33:51–12:33:59，exit 0。P1 PASS、P2 PASS、D1 PASS（E1–E6：解压 0.12.1 基线→建 5 文件合成 user_data→备份→解压 0.13.0 候选→覆盖 2108 程序文件→升级后 user_data 哈希全部一致）、D2 PASS（E7：回退后 user_data 与升级前基线哈希全部一致）。证据：`docs/evidence/SC-08/upgrade-rollback-drill-20261201.json/.md`（覆盖 04:30 自测版）。
- 真机步骤 R1–R5 全部 NOT RUN；Gate 4 仍 BLOCKED，等真机闭合。

## 5. SC-22 矩阵

- 预检重跑：PASS 9 / FAIL 0 / BLOCKED 0（此前 7/2，只缺两件包；现包已打好）。
- 模板已生成：`docs/evidence/SC-22/clean-machine-matrix-0.13.0.json/.md`，6 台 × 11 步 = 66 格，全部 NOT RUN，结论 BLOCKED；snapshot_id 全空，feedback_id 全空。
- 66 格跑不了的原因：6 台干净机快照（M1–M6）不存在；MING 为 Windows 11 家庭中文版，无 Hyper-V 服务，无法承载快照。矩阵保持 BLOCKED，等干净机就绪。

## 6. 门禁与口径同步（同日另行落盘）

- Gate 2：候选包已打、清单已重生成、verify_version 通过 → 由 FAIL 改 PASS（见 release-checklist）。
- Gate 4：本地演练 D1+D2 通过，真机 R1–R5 未做 → 仍 BLOCKED。
- SC-08 #2/#3：仍 BLOCKED（R3/R4 未跑），证据文案已同步为 12:33 真实 0.13.0 演练。
- verify 口径：`scripts/verify_count.py` 最新重算（见 docs/evidence/verify-count-20261201.json）。
