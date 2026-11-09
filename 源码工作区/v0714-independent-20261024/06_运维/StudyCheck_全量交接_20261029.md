# StudyCheck 全量交接（2026-10-29 08:30）

> 用途：换人接手时只看这一份就能核对「现在是什么状态、改过什么、怎么验、哪里不能碰」。
> 所有结论都有证据路径；没验的会明确写「未验收」，不含糊。

---

## 0. 一页速览

| 项 | 值 |
|---|---|
| 线上地址 | `https://xn--0trse316ksta.top`（Caddy 反代） |
| 后端发布 | `/srv/studycheck/current` → `releases/sc-20261029-051-identity` |
| 上一个可用版本 | `releases/sc-20261029-050-board-anchor` |
| 服务 | `studycheck-web`（18800）、`studycheck-receiver`(18790)，均 active + enabled |
| 健康 | `/health/` → `ok:true`、`migrations.pending:[]`、依赖 ok |
| 客户端源码 | `C:\Users\hong2\Documents\ChatGPT\学习实验平台开发\work\v0714-independent-20261024` |
| 客户端版本 | **0.9.9**（`03_前端/VERSION` 与 `storage/_build_version.py` 同步） |
| 安装包 | `release安装包/StudyCheckSetup-v0.9.9.exe`（136,182,619 B） |
| 便携包 | `release安装包/StudyCheck-v0.9.9-portable.zip`（148,430,433 B） |
| 公网更新清单 | **仍是 0.8.7，未切**（真实 UI/AI 未验收） |
| 数据库 | `runtime/data/{accounts,review_results,learning_sessions}`，本轮无迁移 |

---

## 1. 系统组成

```
学生端 StudyCheck.exe（Electron 壳 + 本地 Python 服务）
  ├─ 本地 HTTP（127.0.0.1 随机端口，带 session 校验）→ 页面 /api/*
  ├─ user_data/data/homework.db           本地作业库（submissions/outbox/attempts）
  ├─ user_data/data/learning_progress.json 学习进度
  └─ 云端调用 ──HTTPS──► /studycheck-api/* ──Caddy──► receiver(18790) / Django(18800)

服务端
  ├─ receiver  18790：提交接收、回执反查、状态查询、复盘四表、每日提醒、学生档案
  ├─ Django    18800：教师端（看板 / 评分 / 分组 / 补时审批 / 提醒）、账号
  └─ 数据：review_results.sqlite3（submissions + review_results）、accounts.sqlite3（教师/名单/看板设置）
```

关键目录：

| 路径 | 内容 |
|---|---|
| `/srv/studycheck/releases/sc-*` | 版本化发布目录（current 为符号链接） |
| `/srv/studycheck/state/current_release`、`previous_release` | 当前/上一版记录 |
| `/srv/studycheck/secrets/staging.env` | 生产环境变量（含 `STUDYCHECK_RELEASE_ID`） |
| `/srv/studycheck/backups/` | 发布前备份（DB / 配置 / 旧 release） |
| `/srv/studycheck/runtime/data/` | 三个数据库与日志 |

---

## 2. 本轮改了什么（按层）

### 2.1 后端（051，只有 3 个文件，无迁移）

| 文件 | 变更 | 解决什么 |
|---|---|---|
| `cloud_services/receiver/receiver_server.py` | 身份补位 + 身份告警 + 回执严格性 + 复盘/档案补位 | 「姓名@学校」查不到、占位身份静默 200、跨校同名串数据、宽查询被当成提交成功 |
| `cloud_services/homework_web/dashboard/today_board.py` | `evidence_dates` 由 `set` 改 `list` | 「提交众数日」退化成「取更晚那天」，看板锚点不可信 |
| `dashboard/tests_today_board.py` | 新增众数用例 | 让上面的 bug 不会再静默复发 |

身份相关接口现在的返回：

| 场景 | 状态码 | 关键字段 |
|---|---|---|
| 精确命中 | 200 | `identity.matched_*`，无 warning |
| `姓名@学校` 命中 | 200 | `identity.normalized=true`、`identity_normalized=true`、warning `IDENTITY_NORMALIZED` |
| 占位身份（学生用户@本地安全模式） | 200 | `count=0`、warning `IDENTITY_PLACEHOLDER` |
| 缺身份 | 400 | 仍是 `MISSING_STUDENT_ID`（0.9.0 依赖）+ 告警 |
| 同校写法差异（校区） | 200 | `identity.school_relaxed=true`、warning `SCHOOL_RELAXED` |
| 独立学院 / 别校同名 | 200 | `count=0`、warning `SCHOOL_MISMATCH`，只回学校名不回数据 |
| 不带学校且多校同名 | 200 | `count=0`、warning `AMBIGUOUS_IDENTITY` |

回执反查（`GET /api/submission-receipt`）新增：

- 顶层 `strict`：只有「提交号精确 + 学校未放宽 + 作业名非前缀猜测」才为 true；
- 每条 `match: {submission_id, assignment_name, content_sha256, school_relaxed}`；
- 客户端只认 `strict=true` 且提交号逐字一致，**宽查询结果不得用于确认成功**。

### 2.2 前端（0.9.9）

| 文件 | 变更 |
|---|---|
| `learning/day_submit_store.py` | 内容指纹 + `self_check_state`（存 `DATA_DIR`，不进作业目录）；`_submitted_items(skip_unchanged_passed=True)`；全部未变返回 `unchanged_only` |
| `web_desktop/actions.py` | 通过后写指纹；`unchanged_only` 转人话；`remote_status` 透传身份告警、区分「连不上/没记录」 |
| `storage/submission_store.py` | 同内容重查失败不再覆盖已通过的本地行 |
| `web_ui_probe/core/review.js` | 新增 `mergeResults`：只按提交号合并，作业名仅本地唯一时作退路 |
| `web_ui_probe/app.js` | 合并走 core 层；云端状态优先显示身份告警 |
| `web_ui_probe/v06.js` | 身份改读 `snapshot.profile`；未绑定不请求云端（根因：拿界面占位文案当身份） |
| `web_desktop_app.py` | 三处 `姓名@学校` 改为纯姓名 |
| `services/playback_service.py` | **回退**隔天自动重开窗口；`reopenable` 恒 False |
| `services/playback_page_service.py` | 删除「重看会重开窗口」承诺，改为「已保存可提交、补写请申请放行」 |
| `workflows/submission_bus.py` | 只认 `strict` + 提交号逐字一致 |
| `VERSION` / `storage/_build_version.py` | 0.9.8 → 0.9.9 |

### 2.3 运维与测试资产

| 文件 | 用途 |
|---|---|
| `06_运维/make_update_manifest.ps1` | 参数化生成更新清单，**默认只生成不发布**；含产物/便携包/源码三重自检 |
| `06_运维/update_manifest.v0.9.9.json` | 0.9.9 候选清单（未发布） |
| `06_运维/verify_legacy_write_051.py` | 0.9.0 旧版写入回归（带标记、跑完清零） |
| `06_运维/verify_compat_090_099.py` | 0.9.0 与 0.9.9 两端写入契约回归 |
| `04_测试与联调/fixtures/upgrade/v090_homework.db` | 0.9.0 真机库夹具（40KB），保证换机可复现 |
| `06_运维/夜间开发进度_20261029.md` | 夜间检查点 |
| `06_运维/StudyCheck_夜间开发与验收结果_20261029.md` | 夜间验收结论 |
| `06_运维/本地更新验证_20261029.md` | 本地更新/升级验证记录 |
| `06_运维/版本兼容矩阵_090_099_20261029.md` | 0.9.0–0.9.9 兼容矩阵 |

---

## 3. 测试与证据

| 层 | 命令 | 结果 |
|---|---|---|
| 本轮相关测试（9 个文件） | `py -3.14 -m pytest -q <9 个文件>` | **60 passed / 77s** |
| 客户端全量 | `py -3.14 -m pytest -q "04_测试与联调/tests" --ignore=...test_v052...` | 468 passed / 9 failed（8 条 Codex 502；1 条过时断言已修并单跑通过） |
| 前端逻辑 | `node --test 04_测试与联调/tests/frontend/*.test.js` | 89 passed |
| 后端全量 | `manage.py test dashboard`（051 目录内、切换前） | 300 项 / 2 error（服务器缺 `03_前端`，环境问题） |
| 线上 0.9.0 基线 | 8 条接口 050 vs 051 比对 | 状态码 + `ok` 8/8 一致 |
| 线上写入回归 | `verify_legacy_write_051.py` / `verify_compat_090_099.py` | 5/5 + 6/6，测试数据清零 |
| 看板 | `collect_boards(10-28 / 10-29)` | 均 13/10/7/3/1/2，锚点 10-28 |

证据文件：服务器 `/tmp/sc051-dashboard.log`、`/tmp/api-baseline-050.txt`、`/tmp/api-baseline-051.txt`；本机 `06_运维/build_099.log`。

---

## 4. 兼容性（0.9.0–0.9.9）

详细矩阵见 `06_运维/版本兼容矩阵_090_099_20261029.md`，结论：

- 0.9.0 最小 payload 与 0.9.9 完整 payload **都能真写进 051**，回执 `strict=true`；
- 0.9.9 能直接打开 0.9.0 的本地库（22 列一致，读写正常）；
- 0.9.0 覆盖装 0.9.9：进度 SHA 不变、设置保留、exe 确实是 0.9.9；
- 0.9.6/0.9.7/0.9.8 真机启动均能连线上（200）；
- 0.9.1/0.9.2/0.9.5 无产物、0.9.3/0.9.4 仅安装包，**未实跑**，按「POST 契约未变 + 两端实测」推断覆盖。

---

## 5. 产物与归档

| 产物 | 路径 | SHA256 |
|---|---|---|
| 安装包 0.9.9 | `release安装包/StudyCheckSetup-v0.9.9.exe` | `81176b7fd9d42d328868359a7d9c223b59b3f281aa43452686dc920faf4b19b0` |
| 便携包 0.9.9 | `release安装包/StudyCheck-v0.9.9-portable.zip` | `ffbd1f3c3a58b84fe36445667d548505973a4976d81f06a46d560b8444bf4e99` |
| 源码包 | `work/StudyCheck_源码_0.9.9_20261029.zip`（658 文件） | 归档在桌面 `02_完整交付包与源码包` |
| 候选清单 | `06_运维/update_manifest.v0.9.9.json` | 含安装包/便携包哈希与大小 |

桌面归档：`C:\Users\hong2\Desktop\StudyCheck_历史版本汇总_20261022\{01_安装包,02_完整交付包与源码包,03_版本说明与测试文档}`。

---

## 6. 已知问题与待办

| # | 事项 | 状态 | 说明 |
|---|---|---|---|
| 1 | Codex 通道 502 | **外部阻塞** | 8 条 md 导入/解析测试失败；真实双视频、图片自查无法验收 |
| 2 | 公网更新清单 | **未发布** | 仍 0.8.7；等真实 UI 验收通过再切，顺序：产物上传→校验→最后换清单 |
| 3 | 提醒端到端 | 待排期 | 教师发送→客户端弹出→打开作业→已读回执→离线补收 |
| 4 | 图片自查 | 待通道恢复 | 需区分「看不清 / 内容不符 / 未送入模型」 |
| 5 | 安全审计 | 缺材料 | 未找到三份报告；不把「被逆向」当已证实漏洞 |
| 6 | UI 设置记忆 / 移动硬盘 | 未验证 | 优先级 P2，未宣称已修 |
| 7 | 多版本展示 | 现状可接受 | 教师评分队列取每任务最新记录、评分绑定 `submission_version`、`teacher_versions.html` 可查历史；未改代码 |
| 8 | 0.9.3/0.9.4 实装 | 未做 | 同 AppId 会覆盖本机真实安装，需隔离环境 |
| 9 | 仓库无 git 提交 | 未做 | 需先确认 5G 安装包哪些不进库 |

---

## 7. 运维手册（可直接复制）

```bash
# 部署新版本（以当前为基座）
R=/srv/studycheck/releases
sudo mkdir -p $R/sc-<新号> && sudo cp -a $R/$(sudo cat /srv/studycheck/state/current_release)/. $R/sc-<新号>/
# 覆盖改动文件后：
sudo chown -R studycheck-deploy:studycheck-deploy $R/sc-<新号>
sudo ln -sfn $R/sc-<新号> /srv/studycheck/current
sudo sh -c "echo sc-<新号> > /srv/studycheck/state/current_release"
sudo sed -i 's|^STUDYCHECK_RELEASE_ID=.*|STUDYCHECK_RELEASE_ID=sc-<新号>|' /srv/studycheck/secrets/staging.env
sudo systemctl restart studycheck-web studycheck-receiver
curl -s -H "Host: xn--0trse316ksta.top" http://127.0.0.1:18800/health/

# 回滚（051 无迁移，纯代码回切）
sudo ln -sfn /srv/studycheck/releases/sc-20261029-050-board-anchor /srv/studycheck/current
sudo sh -c 'echo sc-20261029-050-board-anchor > /srv/studycheck/state/current_release'
sudo sed -i 's|^STUDYCHECK_RELEASE_ID=.*|STUDYCHECK_RELEASE_ID=sc-20261029-050-board-anchor|' /srv/studycheck/secrets/staging.env
sudo systemctl restart studycheck-web studycheck-receiver
```

日志：

```bash
sudo journalctl -u studycheck-receiver --since "10 minutes ago" --no-pager
sudo journalctl -u studycheck-web --since "10 minutes ago" --no-pager
```

---

## 8. 红线（不要做）

1. **不删真实学生数据、不改真实成绩**；测试写入必须带 `E2E-` 标记，删除前三重条件确认。
2. **不自动发放作答时间**：过期只能冻结 + 申请，补时由教师批准。
3. **不撤销旧版兼容**：`schema_version=1.0`、旧认证头、`POST /api/review-results` 的老字段一个都不能改。
4. **不拿宽查询结果确认提交成功**：客户端只认 `strict`。
5. **不在未验收真实 UI 的情况下切更新清单**。
6. 系统内核/发行版升级需单独维护窗口，不与业务发布混做。

---

## 9. 建议的下一步顺序

1. Codex 通道恢复后：跑真实双视频（先通过→再失败→旧成绩保留→修好再交→教师评分回传）。
2. 补图片自查的真实样本（正确文字配错误图片必须不得满分）。
3. 提醒闭环（含离线补收、去重、已读状态）。
4. 通过后：上传产物到主/备源 → 校验哈希与下载 → 最后切 `update_manifest.json` → 观察一轮在线更新。
5. 建立 git 首个提交（以线上 051 为基线，先写 `.gitignore` 排除安装包与学生数据）。
