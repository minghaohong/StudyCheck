# StudyCheck 云环境（cloud.md）

> 任务书 M8（SC-09）第 1 项。只写域名、端口、目录、服务清单、环境变量名；
> **不写任何变量值、令牌、密码、密钥**。值只存在服务器端文件里，
> 本文件与仓库里任何位置都不出现。
>
> 核实时间：2026-11-26（服务器 100.125.159.7，只读实查；M8 第 1 段报告、
> 生产单元文件 `systemctl cat`、代码库 `settings.py` 与
> `receiver/config.example.json`）。
> 磁盘：`/` 40G，可用 4.2G（90%），与 M8 第 1 段实查一致。

## 1. 域名

| 域名 | 用途 | 备注 |
|---|---|---|
| `和美绣品.top`（`xn--0trse316ksta.top`） | 生产主域名 | 更新清单 `/updates/update_manifest.json`、后端 API `/studycheck-api`、个人进度查询站 `/progress-query/login/` |
| `test.和美绣品.top` | **测试服域名，待定** | M8 第 2 段预留；域名未定、DNS 未配。定下后见 `Muse改动/sc_test_caddy_snippet`（模板），在 Caddy 里加反代并把测试服 `DJANGO_ALLOWED_HOSTS` 加上该域名。在此之前测试服只监听 127.0.0.1，需 SSH 隧道访问 |
| （无） | 团队知识库 | 不走公网域名；本机服务 127.0.0.1:8765，Caddy 只反代 `/team-kb/*` |

## 2. 端口（全部只监听 127.0.0.1，对外由 Caddy 反代）

| 端口 | 服务 | 环境 |
|---|---|---|
| 18800 | `studycheck-web`（Django 作业站） | 生产 |
| 18790 | `studycheck-receiver`（作业接收端） | 生产 |
| 18820 | `studycheck-e-web`（E 受限测试站，另一套已在跑的测试环境） | 生产机上的开发测试 |
| 18830 | `studycheck-progress-portal`（个人进度查询站） | 生产 |
| 18840 | `studycheck-analytics`（教师作业分析 v2.4.1） | 生产 |
| 8765 | 团队知识库 web 服务 | 生产机 |
| **18880** | `sc-test-web`（测试服 Django） | **测试服，未安装** |
| **18791** | `sc-test-receiver`（测试服接收端） | **测试服，未安装** |

`studycheck-e-task-runner` 与 `studycheck-collaboration-watcher` 不占端口
（分别是 `manage.py run_ops_tasks --loop` 与目录监听进程）。
测试服端口 18880/18791 已在服务器上实查为空闲；18820 已被 E 受限测试站占用，
测试服不得用 18820。

## 3. 目录（服务器）

```
/srv/studycheck/
├── current/                  生产代码（cloud_services/homework_web、cloud_services/receiver）
├── runtime/
│   ├── config/receiver.json  生产接收端配置（root 专属权限）
│   ├── data/                 生产三库：
│   │   ├── accounts.sqlite3        Django 库（15 个迁移已应用）
│   │   ├── review_results.sqlite3  接收端库（WAL 模式）
│   │   └── learning_sessions.db    计时/心跳库
│   ├── logs/                 生产日志（web-access.log、web-error.log 等）
│   └── venv/                 生产 venv（gunicorn 等）
├── secrets/
│   ├── staging.env           生产环境变量文件（root 专属权限）
│   ├── analytics-v241.env    分析服务环境变量文件
│   └── progress-portal.env   进度查询站环境变量文件
├── backups/                  备份目录（M8 第 1 段：daily-YYYYMMDD）
├── releases/  reports/  state/   发布物、报告、状态
├── analytics-v241/           分析服务代码
├── progress-portal/          进度查询站代码
└── test/                     测试服根目录（M8 第 2 段，未安装）
    ├── current/cloud_services/{homework_web,receiver}   代码副本（与生产同层级）
    ├── runtime/{config/receiver.json,data/,logs/}       测试配置、三库、日志
    ├── secrets/test.env      测试环境变量文件（0600 root，安装时现生成）
    └── venv/                 测试 venv（安装时现建）
/opt/heimei-backup/           备份与健康检查脚本目录（M8 第 1 段脚本目标位置）
/etc/systemd/system/          单元文件位置
```

测试服目录与生产**同层级、同深度**：`test/current/cloud_services/homework_web`
与生产 `current/cloud_services/homework_web` 的相对深度一致，这是故意的——
Django 的 `OPS_STATUS_DIR` 等默认值是按 `BASE_DIR` 的相对层级推导的，
同深度才能保证默认值落在测试服树内，不会漏写到生产路径。

## 4. 服务清单（systemd）

生产 7 服务（全部 `active (running)`，2026-11-26 实查）：

| 服务 | 说明 | 端口/备注 |
|---|---|---|
| `studycheck-web` | Django 作业站（gunicorn 2 workers） | 18800 |
| `studycheck-receiver` | 作业接收端（`receiver_server.py`） | 18790 |
| `studycheck-analytics` | 教师作业分析 v2.4.1 | 18840 |
| `studycheck-progress-portal` | 个人进度查询站 | 18830 |
| `studycheck-e-web` | E 受限测试站 | 18820 |
| `studycheck-e-task-runner` | 任务执行器（ops tasks 循环） | 无端口 |
| `studycheck-collaboration-watcher` | 协作发布监听器 | 无端口 |

另在跑：`caddy`、`heimei-admin`（与 StudyCheck 无关，不动）。
M8 第 1 段新增（待上线，未安装）：`sc_backup_daily.{service,timer}`、
`sc_health_alert.{service,timer}`。
M8 第 2 段新增（待上线，未安装）：`sc-test-web.service`、
`sc-test-receiver.service`（见 `Muse改动/`）。

## 5. 环境变量名（只写名，不写值）

### 5.1 Django（`homework_web/settings.py` 读取）

| 变量名 | 用途 | 测试服取值方式 |
|---|---|---|
| `DJANGO_SECRET_KEY` | Django 密钥（DEBUG=false 时必填，不可为 `django-insecure-` 开头） | 安装时现生成随机值，写 `test.env`（0600） |
| `DJANGO_DEBUG` | 调试开关（默认 false，M7 改后） | `false`（与生产一致） |
| `DJANGO_ALLOWED_HOSTS` | 允许的 Host（默认 `127.0.0.1,localhost,testserver`） | `127.0.0.1,localhost`，定域名后追加测试域名 |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | CSRF 信任来源 | 定域名后填 `https://<测试域名>` |
| `DJANGO_DATABASE_PATH` | Django 库路径 | `/srv/studycheck/test/runtime/data/accounts.sqlite3` |
| `REVIEW_DATABASE_PATH` | 接收端库路径（Django 侧只读引用） | `/srv/studycheck/test/runtime/data/review_results.sqlite3` |
| `DJANGO_STATIC_ROOT` | 静态文件收集目录 | `/srv/studycheck/test/runtime/staticfiles` |
| `PERSONAL_LINEAGE_MANIFEST_PATH` / `PERSONAL_LINEAGE_SCHEDULE_PATH` / `PERSONAL_HOMEWORK_BASELINE_PATH` | 个人进度谱系文件 | 默认值（随 `REVIEW_DATABASE_PATH` 的父目录走，进测试服树内） |
| `SUBMISSION_FILES_DIR` / `COLLAB_UPLOAD_DIR` / `COLLAB_UPLOAD_MAX_BYTES` | 提交文件与协作上传 | 默认值（进测试服树内） |
| `UPDATES_MANIFEST_PATH` / `UPDATES_FILES_DIR` | 更新清单与更新文件目录 | 默认值（进测试服树内） |
| `OPS_STATUS_DIR` / `OPS_RELEASE_MANAGER_PATH` / `OPS_RUNNER_TIMEOUT` | 运维状态与发布器 | 默认值（同深度保证落在测试服树内） |
| `TELEMETRY_RETENTION_DAYS` / `TELEMETRY_MAX_EVENTS_PER_HOUR` / `TELEMETRY_MAX_BATCH_EVENTS` / `TELEMETRY_MAX_LOG_PACKAGE_BYTES` / `TELEMETRY_LOG_PACKAGES_DIR` | 遥测（M5） | 默认值（进测试服树内） |
| `DEVICE_TOKEN_VERIFY_SECRET` | 设备令牌核验共享密钥（M6，接收端与 Django 共用） | 安装时现生成随机值，写 `test.env`（0600），接收端与 Django 用同一份 |

### 5.2 接收端（`receiver.json` 的键名，见仓库 `config.example.json`）

`host`、`port`、`database_path`、`api_token`、`admin_token`、
`teacher_feedback_db_path`、`submission_files_dir`、
`auto_close_after_final`、`auto_close_time`、
`auto_close_check_interval_seconds`、`device_token_verify_url`、
`legacy_token_read_only`。

测试服取值：`port=18791`；
`database_path=/srv/studycheck/test/runtime/data/review_results.sqlite3`
（`learning_sessions.db` 由该路径的父目录自动派生，不另配）；
`api_token` / `admin_token` 安装时现生成随机值（**绝不从生产复制**）；
`teacher_feedback_db_path` 指向测试服 Django 库（只读打开，但指生产会漏
学生数据，必须指测试库）；
`device_token_verify_url=http://127.0.0.1:18880/api/auth/device-tokens/verify/`；
`legacy_token_read_only=false`。

### 5.3 生产 `staging.env` 的变量名

与 §5.1/§5.2 相同的一套变量名，值在服务器端
`/srv/studycheck/secrets/staging.env`（root 专属权限）。
本文件不列值、不猜值；测试服的值一律现生成，不从生产复制。

## 6. 测试服与生产隔离清单

| 隔离项 | 生产 | 测试服 |
|---|---|---|
| 端口 | 18800 / 18790 | 18880 / 18791 |
| 数据库文件 | `/srv/studycheck/runtime/data/` 三库 | `/srv/studycheck/test/runtime/data/` 三库（全新空库，`migrate` 现建，**不复制生产数据**） |
| 令牌/密钥 | `staging.env` + 生产 `receiver.json` | 安装时现生成（`test.env` 0600 + 测试 `receiver.json`） |
| 服务名 | `studycheck-*` | `sc-test-*` |
| 代码目录 | `/srv/studycheck/current/...` | `/srv/studycheck/test/current/...`（副本） |
| 域名 | `和美绣品.top` | `test.和美绣品.top`（待定，见 §1） |
| 备份 | M8 第 1 段 daily 备份只备生产三库 | 测试服三库不在备份范围内（测试数据，丢了重建） |

安装前置检查见 `Muse改动/sc_test_preflight.sh`（只读，可随时跑）；
安装步骤见 `Muse改动/sc_test_install.sh`（默认只装不启动）；
装后核查见 `Muse改动/sc_test_verify.sh`。
三者都未在生产上跑过——安装与启动等铭浩点头（上线冻结）。
