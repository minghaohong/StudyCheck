# 云端作业审查结果服务

本目录是独立于本地作业审查程序的云端服务。它只接收本地程序上传的审查结果 JSON，不依赖 `debug` 或 `release安装包` 中的任何代码。

## 架构边界

```text
原本本地作业审查程序
  只负责：审查作业，按接口文档 POST JSON
  不需要导入 cloud_services 里的代码

cloud_services/receiver
  只负责：接收 JSON，按需校验 Token，校验字段，写入数据库
  不负责：企业微信推送、定时汇总、作业审查

cloud_services/reporter
  只负责：读取数据库里未推送的数据，生成评价图和缺交图，并推送企业微信
  不负责：接收 HTTP 上传、作业审查
```

`receiver` 和 `reporter` 之间没有代码导入关系。它们唯一共享的是数据库文件和表结构：

```text
cloud_services/data/review_results.db
```

后续部署到服务器时，也可以把这个 SQLite 数据库替换成 MySQL 或 PostgreSQL；两个程序仍然保持各自独立。

## 目录结构

```text
cloud_services/
├── receiver/
│   ├── receiver_server.py
│   ├── config.json
│   ├── config.example.json
│   └── start.ps1
├── reporter/
│   ├── report_worker.py
│   ├── config.json
│   ├── config.example.json
│   ├── start.ps1
│   └── start_once_dry_run.ps1
├── samples/
│   ├── review_results_upload.json
│   └── student_roster.csv
└── data/
```

## 1. 启动接收程序

```powershell
cd C:\Users\admin\Desktop\软件开发\cloud_services\receiver
.\start.ps1
```

默认监听：

```text
http://127.0.0.1:8790
```

健康检查：

```powershell
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8790/api/health"
```

上传接口：

```text
POST http://127.0.0.1:8790/api/review-results
```

请求头：

```http
Content-Type: application/json; charset=utf-8
```

Token 是可选项。`api_token` 留空时，云端接收器不会校验 token；如果后续需要加一层简单鉴权，再在这里配置：

```text
cloud_services/receiver/config.json
```

## 2. 安全冒烟测试

测试只使用合成数据、系统临时目录和本机随机端口，不读取真实服务器配置：

```powershell
cd D:\软件开发
py -3.14 -m pytest -c .\smoke_tests\pytest.ini .\smoke_tests\cloud_services
```

示例数据：

```text
cloud_services/samples/review_results_upload.json
```

上传格式的完整规范：

```text
D:\软件开发\项目资料\文档\作业审查结果上传格式.md
```

## 3. 运行汇总程序

生成汇总文本和三张 PNG 图片，不发送企业微信：

```powershell
cd C:\Users\admin\Desktop\软件开发\cloud_services\reporter
python report_worker.py --config config.json --once --dry-run
```

如果本机还没有配置 `OPENAI_API_KEY`，可以先只预览前两张确定性汇总图：

```powershell
python report_worker.py --config config.json --once --dry-run --skip-total-review
```

图片默认输出到：

```text
cloud_services/data/reports
```

模拟发送成功并标记为已推送：

```powershell
python report_worker.py --config config.json --once --dry-run --mark-dry-run
```

正式定时运行：

```powershell
.\start.ps1
```

默认每 300 秒检查一次，可在这里修改：

```text
cloud_services/reporter/config.json
```

## 4. 企业微信配置

汇总程序默认使用企业微信应用消息，正式运行时会向固定老师发送图片消息：

```json
{
  "roster_csv_path": "../samples/student_roster.csv",
  "output_dir": "../data/reports",
  "task_start_date": "2026-05-21",
  "task_end_date": "2026-06-01",
  "report_mode": "auto",
  "total_review_model": "gpt-5.4-mini",
  "wecom_send_mode": "app",
  "wecom_corp_id": "",
  "wecom_agent_id": "",
  "wecom_agent_secret": "",
  "wecom_to_user": ""
}
```

配置位置：

```text
cloud_services/reporter/config.json
```

建议不要把 `wecom_agent_secret` 写入代码或提交包，部署时优先使用环境变量：

```powershell
$env:WECOM_CORP_ID = "企业ID"
$env:WECOM_AGENT_ID = "应用AgentID"
$env:WECOM_AGENT_SECRET = "应用Secret"
$env:WECOM_TO_USER = "接收老师UserID"
```

程序会先从 `config.json` 读取，字段为空时再读这些环境变量。如果企业微信配置缺失，正式发送会失败并保留 `reported_at` 为空，避免误标记为已推送。

如果后续要退回群机器人 Webhook，可以把 `wecom_send_mode` 改成 `webhook`，并配置 `wecom_webhook_url`。

完整学生名单用于计算缺交名单，CSV 表头固定为：

```csv
school_name,class_name,student_id,student_name
示例中学,高一3班,20260103,张三
```

云端不会二次批改或改写本地 Codex 的评价。评价图使用本地上传的 `summary` 原文；如果 `extra.grade`、`extra.level`、`extra.rating` 或 `extra.rank` 存在，会把它作为 A/B/C/D 等级显示在评价开头。没有等级字段时，汇总程序才会按分数生成一个兜底等级。

缺交图按 `task_start_date` 到 `task_end_date` 做区间累计，显示的是“到当天为止还没交的人”。如果你要展示 5.21 到 6.1 的累计缺交，就把这两个日期写进配置。

`report_mode` 支持：

- `auto`：任务结束日前只发日常缺交提醒；到 `task_end_date` 当天及之后才发最终汇总。
- `daily`：只发日常缺交提醒。
- `final`：只发最终汇总。

日常提醒只生成缺交图，并写入 `reminded_at`，不会影响最终汇总。最终汇总才生成评价图、缺交图和总评图，并写入 `reported_at`。

第三张总评图只在最终汇总时调用模型，只根据前面已有的学生评价和汇总数据生成 2 到 4 句总评，不重新批改。正式运行前需要在服务器环境变量里配置：

```powershell
$env:OPENAI_API_KEY = "你的 OpenAI API Key"
```

## 每个作业的日期来源

`reporter` 会优先使用每次上传批次里自带的日期：

```json
{
  "batch": {
    "task_start_date": "2026-05-21",
    "task_end_date": "2026-06-01"
  }
}
```

这样同一个数据库里可以同时存在不同学校、班级、MD 作业和不同持续时间的任务。`cloud_services/reporter/config.json` 里的 `task_start_date`、`task_end_date` 只作为旧数据没有日期字段时的兜底。

当 `report_mode` 为 `auto` 时，每个作业分组会独立判断：结束日前只发送累计未交名单图，并写入 `reminded_at`；到达 `task_end_date` 当天及之后，才发送评价图、累计未交名单图和模型生成的总评图，并写入 `reported_at`。

## 5. 本地验证结果

已验证：

- `receiver` 可独立启动。
- `/api/health` 正常返回。
- 示例 JSON 可上传并入库。
- 相同 `upload_id` 重复上传不会重复入库。
- `reporter` 可读取未推送数据并生成汇总图片；第三张总评图需要 `OPENAI_API_KEY`。
- 日常提醒成功后写入 `reminded_at`，最终汇总成功后写入 `reported_at`，再次运行不会重复推送同一阶段。

## 6. 部署服务器时

接收程序配置建议：

```json
{
  "host": "0.0.0.0",
  "port": 8790,
  "database_path": "../data/review_results.db",
  "api_token": ""
}
```

服务器上建议：

- 使用反向代理和 HTTPS。
- 防火墙只开放必要端口。
- `api_token` 可以留空，留空时学生端只需要填写云端地址；如果后续需要限制来源，再改成足够长的随机字符串。
- 企业微信 Webhook 只放在 `reporter/config.json`，不要放在本地审查程序里。
- 数据量变大后，把 SQLite 换成 PostgreSQL 或 MySQL。
