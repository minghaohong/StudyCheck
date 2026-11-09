# StudyCheck AI 接管交接书（0.9.11）

**生成**：2026-10-29 14:00｜**交接对象**：下一个 AI 会话（可零上下文直接接管）
**阅读顺序**：先读 §1 现状 → §3 红线 → §5 踩坑清单 → 再按任务查 §6 工具箱。
**配套深读**（都在桌面 `03_版本说明与测试文档` 与 `06_运维`）：
《版本变更全录_090_099》《版本对比_0.9.0_vs_0.9.11》《StudyCheck_v0.9.10_接管验证报告》《问题与解决落实对照表》《问题总台账_20261028》。

---

## 1. 系统现状（一句话：线上稳、客户端新、公网未推）

| 项 | 值 |
|---|---|
| **客户端最新版本** | **0.9.11**（源码 `03_前端/VERSION`）。含 0.9.10 全部 + 2 个 outbox 修复（见 §4） |
| 客户端产物 | 桌面 `01_安装包/StudyCheckSetup-v0.9.11.exe`（136,194,094 / `b9073e00…93e3b09`）、`StudyCheck-v0.9.11-portable.zip`（148,434,268 / `d88cdf29…d95771`） |
| **服务端线上** | cloud-prod `/srv/studycheck/current` → **`sc-20261029-051-identity`**；previous = `050-board-anchor`；三处发布号一致 |
| **公网更新清单** | **仍是 0.8.7，未切换**。本地 `03_前端/update_manifest.json` 已指向 0.9.11（未上传） |
| 服务端健康 | `/health/` ok:true / degraded:false / 迁移无 pending；18800(Django)/18790(receiver) |
| 客户端↔服务端兼容 | 0.9.0~0.9.11 全段实测互通；`schema_version=1.0`、公开令牌 `studycheck-public-v086`、旧字段全部未动 |
| 数据迁移 | 0.9.0 库 → 新版：22 列不变、数据行保留（真实安装器覆盖升级实测） |
| 版本控制 | **仓库零 git 提交**（NEW9 未做）；源码包按日期归档在桌面 `02_完整交付包与源码包` |

## 2. 关键路径

| 什么 | 在哪 |
|---|---|
| 客户端源码 | `C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024\03_前端`（VERSION=0.9.11） |
| 服务端源码（本地） | 同工作区 `02_后端`（已与线上 051 同步，md5 一致；孤儿文件在 `_orphaned_20261029/`） |
| 测试 | `04_测试与联调/tests`（pytest，55 文件）+ `tests/frontend`（node --test 89 项） |
| 运维脚本/验证器 | 同工作区 `06_运维`（含本轮全部测试驱动，见 §6） |
| 产物原件 | `release安装包/`（0.8.0~0.9.11 全部） |
| 桌面归档 | `StudyCheck_历史版本汇总_20261022/{01_安装包, 02_完整交付包与源码包, 03_版本说明与测试文档}` |
| 服务器 | `ssh cloud-prod`（免密 sudo）。`/srv/studycheck/{releases, current, state, secrets/staging.env, runtime/data, backups, ops}` |
| 数据库（服务器） | `runtime/data/`：`accounts.sqlite3`（Django）、`review_results.sqlite3`（**submissions / review_results / review_uploads / answer_window_requests / student_cloud_profiles**）、`learning_sessions.db` |
| 本机真实安装 | **0.8.6（与测试包同 AppId）**——任何覆盖安装实验必须用 `STUDYCHECK_INSTALLER_TEST_MODE=1` 隔离目录，或用便携包 |

## 3. 红线（违者即事故）

1. **不删真实学生数据、不改真实成绩**；测试写入必须带 `E2E-` 标记，删除前三重条件 + 精确清理。
2. **不自动发放作答时间**：过期只能冻结 + 申请教师审批。⚠️ 注意：线上 `STUDYCHECK_RESUBMIT_AUTO_APPROVE_UNTIL=2026-11-01T15:59:59Z`——**11-01 前补时自动批准，红线被临时配置暂停**，需向用户确认是否有意保留。
3. **不撤销旧版兼容**：`schema_version=1.0`、旧认证头、`POST /api/review-results` 老字段一个不能动。
4. **不拿宽查询结果确认提交成功**：客户端只认 `strict=True` 且提交号/内容哈希逐字一致。
5. **未做真实 UI 验收前不切公网更新清单**（顺序：产物上传 → 校验 → 最后换清单）。
6. 系统级升级（apt/内核）单独维护窗口，不与业务发布混做。
7. **密钥纪律**：`RECEIVER_API_TOKEN` 只存服务器 `secrets/staging.env`；客户端源码树一律用公开令牌（本轮已清理 3 处泄漏；**建议用户轮换该 token**，未做）。

## 4. 0.9.11 相对 0.9.10 的代码增量（本轮修复）

| 修复 | 文件 | 内容 |
|---|---|---|
| retry 影子行 | `workflows/submission_bus.py::retry` | 从库重建 submission 时把出队行的 `learning_day_key/content_sha256/assignment_key` 盖回——否则幂等键改变，同一提交在 outbox 出现两行，旧行死信滞留 |
| 卡死 uploading | `storage/submission_outbox.py::claim` | 新增 `STALE_UPLOAD_SECONDS=1800`：claim 时先回收 uploading 超 30 分钟的行（进程崩溃场景），服务端内容去重保证重发不重复 |

回归：`04_测试与联调/tests/test_v0910_outbox_shadow_and_stale.py` 3 项 + 相邻回执/评分/单视频 36 项全过；真实断网链路复跑全 PASS（回执 `SC-20261029-9BBEFF`）。

## 5. 踩坑清单（新 AI 必读，全是实测踩过的）

**环境**
- 本机出网**必须走系统代理**；`build_opener(ProxyHandler({}))` 直连会被拒（WinError 10061），打 127.0.0.1 目标经代理会回 502——脚本里对 localhost/外网要分开处理。
- PowerShell 跑 `.ps1` 要 `-ExecutionPolicy Bypass`；`build_installer.ps1` **末尾退出码 1 是已知怪癖**（管道收尾），看 SHA256 打印与实物为准。
- 本机装有 django 5.2.17（与服务端同版）；`test_v052_answer_gate_and_timer.py` 已改 `importorskip`。
- 凌晨跑时间相关测试要用「今天正午」锚点（`now-3600` 会落到昨天）。

**测试卫生（最容易翻车）**
- E2E 清理必须覆盖 **`review_uploads` 表**——它是服务端去重依据，漏清会让下一轮回归全部 `duplicate=1` 且查不到行（工具：`06_运维/cleanup_e2e_uploads_20261029.py`）。
- 每轮 E2E 的 `upload_id` / 内容哈希要唯一，否则命中上一轮的 sent 行直接复用回执（这是内容级去重的正确行为，但会让测试假失败）。
- 提交失败后有**指数退避**（`next_attempt_at`）：立即 `flush()` 取不到是正常的；单条重试走 `submission_bus.retry()`（UI「重试云端提交」按钮）。
- 常驻客户端进程的 outbox worker 会与驱动脚本抢行——联调前先停掉。
- 本地驱动要从隔离副本跑（参考 `06_运维/_test_launcher.py`：已知会话令牌 + `_test_port.txt`），**绝不能在开发者 `03_前端/user_data`（194MB 真实运行数据）上直接跑**。

**客户端 API 形状**
- `/api/jobs/<id>` 返回 `{"ok":true,"job":{...}}`（嵌套 job）；`/api/state` 数据在 `data` 键下；`/api/profile` 只有 POST（GET 404 正常）；`cloud_status` 值域含 `needs_manual_review` 等，判断回执落地看 `cloud_receipt_json` 是否含 `SC-`。
- 业务端点都要 `X-StudyCheck-Session` 头（令牌只在 Edge 地址栏 `?session=` 里）。

**服务端**
- `releases/` 目录只留 `cloud_services/`+`debug/`（精简布局），完整 diff 要从 `backups/releases-archive/pre-20261029-002602.tar.gz` 解。
- 回执反查的内容哈希是 **WHERE 过滤**：哈希不符时整行不返回（found=false），区分不出「号不存在」和「同号不同内容」——运维排查要知道。
- 看板判定日锚点 = 名单建立日/提交众数日，**不是最早证据**（min 会让全班变迟交）；`evidence_dates` 是 list 不是 set。
- 学校归一：独立学院绝不合并；跨校同名 `AMBIGUOUS_IDENTITY` 拒绝回显。
- `student_cloud_profiles.content_key` 尾部 hash 每人不同，只能比文件名 hash 片段。

**发布**
- 0.9.3/0.9.4/0.9.5 无任何文档，结论来自包逆向（见版本变更全录）；0.9.10 存档哈希有效但**不含 outbox 两修复**——对外一律发 0.9.11。

## 6. 工具箱（`06_运维/`，全部可直接跑）

| 脚本 | 用途 |
|---|---|
| `_test_launcher.py` | 隔离源码目录拉起真实客户端本地服务（已知令牌），R1 全功能联调用 |
| `_r2_seed_window.py` / `_r2_resubmit_driver.py` / `r2_server_approve.py` / `r2_server_cleanup.py` | 补时全链路：造真实过往窗口 → 客户端申请 → 服务端审批 → 清理 |
| `_r3_offline_driver.py` / `r3_server_cleanup.py` | 断网→恢复→回执兜底全链路 + 清理 |
| `verify_content_hash_recovery_0910.py` | content_sha256 线上端到端（6 步） |
| `verify_legacy_write_051.py` | 0.9.0 旧版写入回归（5 步） |
| `inspect_e2e_leftovers.py` / `cleanup_e2e_uploads_20261029.py` | E2E 残留定位/清理 |
| `build_installer.ps1`（在 03_前端） | 一站式构建：`STUDYCHECK_VERSION` + `STUDYCHECK_INSTALLER_RELEASE_ROOT` |

快速健康检查：
```bash
ssh cloud-prod 'curl -s http://127.0.0.1:18800/health/; curl -s http://127.0.0.1:18790/api/health'
cd 04_测试与联调 && py -3.14 -m pytest -q tests --ignore=tests/test_v052_high_risk_ui.py   # ~13 分钟
node --test tests/frontend/*.test.js   # 89 项
```

## 7. 未完成事项（按优先级）

| # | 事项 | 卡点 |
|---|---|---|
| 1 | **真实 UI 人工验收**（双视频自查、图片送审、教师评分回传、覆盖升级后重启看 UI 记忆） | Codex 代理 502 + 需真人 |
| 2 | **切公网更新清单**（上传产物→校验→换清单） | 等 #1 |
| 3 | N3 图片识别 / N4 UI 设置记忆 / T4 客户端 gzip | 纯排期（N3 还需 Codex 通道） |
| 4 | N5 移动硬盘 / NEW3 42 版本收敛 / NEW9 git 首提交 / T1 历史迁移 / T3 重复作业 | **需用户拍板** |
| 5 | N6 安全整改 + RECEIVER_API_TOKEN 轮换 | 缺 V 的三份报告 + 用户拍板 |
| 6 | 深度测试 R4–R6（教师端真实视图 / 安全健壮性 / 多客户端并发） | 计划已就绪（见《全功能深度测试计划》） |
| 7 | 提醒端到端闭环（发送→弹出→已读→离线补收） | 未排期 |
| 8 | `test_v0713_cloud_sync_button_e2e::test_c1` 断言 | 改测试还是改 UI，需用户定 |

## 8. 给新 AI 的第一句话

先跑 §6 的健康检查确认基线没变，再读《问题与解决落实对照表》确认 32 条问题状态，然后按用户当次指令从 §7 认领任务。**所有改代码的动作都要配套测试并在 0.9.11 之上推进版本号**；所有真实数据操作走 `E2E-` 标记 + §5 的清理纪律。
