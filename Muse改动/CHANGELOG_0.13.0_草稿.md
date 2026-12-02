# StudyCheck 0.13.0 CHANGELOG 草稿（M9，2026-11-26）

> **草稿，未入 `CHANGELOG.md`**。`CHANGELOG.md` 是铭浩未提交的文件，本草稿单独存放，绝不覆盖它。
> 状态：**已做好、待上线**（铭浩 2026-11-26 14:43 冻结令：不发 0.13.0、不向生产部署、不动生产服务与数据库）。
> 版本号未改：`03_前端/VERSION`、`storage/_build_version.py` 的 `APP_VERSION`、包内 `system/version.json` 仍为 `0.12.1`；
> 0.13.0 安装包与便携包尚未构建，`update_manifest.json` 尚未为 0.13.0 生成。
> 以下条目按 `CHANGELOG.md` 表格口径写，合入完成后由协调员并入正本并补齐“验证状态”列。

## 第二轮复核（2026-11-26 晚，M9，未合入、无发版动作）

- 三路补丁仍未到：2026-11-26 18:25–18:26 重扫——统一库 `git log --all`／`git branch -a`／`git remote -v`（无 remote，仅 main 与 dev/muse-taskbook）、跟踪文件 `*.patch` 0 个、`collect_patch.py` 0 个、`K*_MDS_*.zip` 0 个；D:\Dev 全树与桌面／下载／文档全树 `*.patch` 仅命中 Go 工具链 race 补丁 9 个（无关）与 11-18 播放修复补丁 2 个（旧物，无关）；文件库 15:15 后无新文件；20261125_任务书目录仍只有 00–05 六个文件（11-25 22:43–44）；团队库系统/.review/ 为空、收件箱最新仍 11-25 17:56、待导入为空。微信附件同步不过来是已知限制，本轮仍未绕过。
- 门禁重核（2026-11-26 晚）：**通过 1／不通过 5／未知 3**。通过：清单三处一致（本次重跑 `make_manifest.py --check-only` 退出码 0，三处 0.12.1，安装包／便携包 sha 与首轮一致）。不通过：CI 全绿（仍无 `.github/workflows`，M3 第二轮代做进行中，未入库）；从 0.12.0／0.12.1 升级数据完整（仍无干净机，未验证）；gitleaks 0（M1 收尾已跑完：全历史 54 条、0 条涉三令牌，验收“0 条”未达成，待铭浩定处置）；CHANGELOG／已知问题／回滚方法已写（0.13.0 条目仍只有本草稿；但 `docs/交付包生成规范.md` 已入库 `851176d`，首轮缺口之一已闭合）；本版所有卡有 `verify.md`（仍 0 个）。未知：冒烟 11 步（仍无证据）、M3–M6 无 P0（M3／M5 第二轮代做进行中、M6 已纳入第四路，均无 P0 清单）、异常 5 分钟看板可见（M5 进行中，看板未建）。
- 范围更新（铭浩 2026-11-26 18:22 令）：M6（SC-05）、SC-15、M8 第 2 段（测试服）纳入本轮，由第四路负责；上线冻结与旧令牌冻结不变；VERSION 仍 0.12.1 未改，正确。
- 本草稿仍未入 `CHANGELOG.md`；合入完成后补记三路补丁的文件清单与测试数。

| 时间 | 工具 | 类型 | 摘要 | 涉及文件 | 验证状态 |
|---|---|---|---|---|---|
| 2026-11-26 | Muse | 功能 | **新增只读按时率洞察端点（M4/SC-04a）**：服务端 `GET /api/assignments/insights/` 与客户端本地 `GET /api/learning/insights`，只读，不改现有接口/路由/输出口径。冯思语声称的 4 个端点实查全部不存在，本次为新建。 | `02_后端/homework_web/dashboard/urls.py` `dashboard/views/` 等 12 文件 | 单测通过（后端 475→485 项全绿，M4 报告） |
| 2026-11-26 | Muse | 功能 | **更新清单自动生成（M2/SC-02）**：新增 `tools/release/make_manifest.py`，从 `VERSION` 读版本、从构建产物算 sha256 与大小、校验三处版本一致才写清单；补 `update_manifest.json` 便携包 4 字段（`portable_url` / `portable_fallback_url` / `portable_sha256` / `portable_size_bytes`）；`build_installer.ps1` 发布流程接调用。 | `tools/release/make_manifest.py` `tools/release/tests/test_make_manifest.py` `03_前端/build_installer.ps1` `03_前端/update_manifest.json` | 单测通过（新测试 6 例全过；`--check-only` 退出码 0；故意改错版本号退出码 1；冯思语失败项通过；`verify_all` 全绿，M2 报告） |
| 2026-11-26 | Muse | 文档 | **令牌盘点（M1/SC-01，只盘点）**：旧令牌永久冻结——只做盘点，不轮换、不停用（铭浩 2026-11-26 14:40 亲口令）。近 7 天 87 学生/6 校/1,820 提交；近 30 天 119 学生/6 校/6,020 提交。 | `Muse改动/M1_令牌盘点报告_20261126.md` | 未构建（盘点报告） |
| 2026-11-23 | WorkBuddy | 功能 | **收编廖一涵论文学习板块**：微信交接包（2026-11-23 23:59，基线 `baseline-0.12.1`，其副本 head `b95eb2f78f5d8`）8 文件收编；损坏 docx 崩溃修复，报告改为页面预览与复制。论文回归 10/10、HTTP 端到端 14/14、45 个元素 ID 全对；13 项功能可用。 | `03_前端/services/thesis_service.py` `services/guide_service.py` `web_ui_probe/thesis*.{js,css}` 等 | 单测通过（前端 288 passed / 3 skipped；版本戳回归 15 passed） |
| 2026-11-24 | WorkBuddy | 修复 | **更新器网络容错双路化**：`_update_urlopen` 委托 `services.http_compat.urlopen`，直连优先、失败切系统代理，修复校园网更新失败；函数签名与全部调用点不变。 | `03_前端/workflows/update_check.py` `03_前端/web_desktop/actions.py` | 单测通过（新增 4 条双路用例；更新相关回归 28 passed；全套 281 passed，1 失败为 11-23 thesis 版本戳遗留、与本次无关） |

## 待合入后补记（M9 第 2、3、4 步，补丁未到，条目先占位）

- **黄恩琪 9 补丁（先合）**：H1 完成率口径统一（含按时率）联调、H2 回传数据整理与归纳。补丁未到库，合入后补文件清单与测试数。
- **冯思语 7 补丁（后合，逐文件去重）**：`analytics.py`／`selectors.py`／`models.py`／`urls.py` 双改，先黄后冯，保留黄恩琪纯函数签名；迁移用 `0019`（已核实可用，当前最大 `0018_teacherfeedback_rubric_scores.py`）。补丁未到库，合入后补文件清单与测试数。
- **黄君御 K1/K2/K3（接入主项目后再合）**：K2 先接（`tools/verify/check_episode_md.py` 加 `--verify-remote`／24h 缓存／出稿拦截）、K1 再接（`03_前端/learning/md_builder.py`）、K3 最后（等黄恩琪 H2 正式 JSON）。每接一个走 `collect_patch.py` 出补丁＋主项目实跑验收。接入包未到库，合入后补文件清单与测试数。

## 已知问题（0.13.0 发版前必须闭环或写入发版说明）

1. **CI 未建**：M3 未开始，仓库无 `.github/workflows`；本地 `tools/verify/verify_all.py` 曾全绿（M2，2026-11-26），但不是 CI；上版 v0.12.1 全量 278 passed，当前分支未跑过对等全量。
2. **干净机升级未验证**：从 0.12.0 与 0.12.1 升级、热更新到 `stage=ready`、`user_data` 完好，均未验证（无干净机，M2 报告 §5）。
3. **gitleaks 未清零**：M1 收尾已跑完，全历史 54 条（52 条前端测试 `content_key`、1 条冒烟测试、1 条部署复核脚本），0 条涉三令牌；任务书验收“0 条”未达成，54 条待铭浩定处置（进基线或整改）。
4. **冒烟 11 步无记录**：M1/M2/M4 报告中均无“冒烟 11 步”测试证据；M3–M6 无 P0 清单可查（M3/M5 未开始，M6 本期不做）。
5. **异常上报看板未建**：M5 错误回传服务端未开始；SC-34 研发错误看板未开始（依赖 H2）。“故意触发异常 5 分钟内看板可见”无验证记录。
6. **`docs/交付包生成规范.md` 已入库**（`851176d`，M1 收尾补写并提交）：SC-07 收尾此项已闭合；对外只给「仓库地址＋提交号＋构建产物 sha256」的口径已成文。
7. **本版无 `verify.md`**：仓库内 `verify.md` 为 0 个；M1/M2/M4 只有报告 md。

## 回滚方法（草稿，合入完成后按实际提交号修订）

- **分支代码（未合 main）**：`git revert <M9 各合入提交>`，或丢弃 `dev/muse-taskbook` 分支；单独回滚清单：`git checkout HEAD -- 源码工作区/v0714-independent-20261024/03_前端/update_manifest.json`。
- **服务器线上清单**：如铭浩决定还原 M2 冻结前状态，`sudo -n cp /opt/studycheck-updates/update_manifest.json.bak-20261126-m2 /opt/studycheck-updates/update_manifest.json`，再 curl 核对 `portable_url` 字段已消失、其余字段不变。回滚本身也是生产写入，需铭浩点头再执行。
- **0.13.0 发版回滚（待发版时补）**：线上清单指回 0.12.1、GitHub Release 保留 0.12.1 附件、客户端已升级者按既有回滚流程处理；具体步骤待构建产物出来后与清单一起写。
