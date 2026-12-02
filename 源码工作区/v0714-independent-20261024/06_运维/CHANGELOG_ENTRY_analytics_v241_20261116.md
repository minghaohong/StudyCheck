## 2026-11-16 22:35 — 教师作业智能分析 v2.4.1 接入生产（Codex）

- 改前读取 `/srv/studycheck/CHANGELOG.md`；交接包 48 项 SHA256 全部一致，原分析引擎 60/60 回归测试通过。
- 新增回环服务 `studycheck-analytics.service`（127.0.0.1:18840）。教师仅能经现有 Django 登录与角色校验后访问 `/teacher/advanced-analytics/`；分析服务和数据源使用两组独立服务端密钥，`/internal/*` 未经 Caddy 公开。
- 新增 StudyCheck 数据适配层：正式发布作业复用统一受众名单；提交拆解 `answers` / `answer_window_evidence` / `progress_marker` 并按视频卡去重；请假记录转为已批准请假日；教师评分按百分制传入质量分析。
- 提交库中没有 Django `Assignment` 的历史/本地导入作业，不伪造数据库记录，而是按“学校＋作业名”只读归并为 158 个逻辑作业；加上 12 个正式作业，线上选项共 170 个。
- 生产联调发现并修复大班级查询串超过 Gunicorn 4094 字节导致 503：数据源批量由 100 降为 20；提交库目录按数据库 mtime/size 进程内缓存，避免同一分析请求重复全库扫描。
- 生产只读验证：170 个选项可加载；12 个正式＋3 个历史样本的概览全部返回；风险筛选可用；CSV 26064 字节且带 UTF-8 BOM；Django 已登录页面与选项 API 均 200，未登录公网请求 302 跳转登录。
- `studycheck-web`、`studycheck-analytics`、`studycheck-receiver`、`caddy` 均为 active；备份位于 `/srv/studycheck/backups/analytics-v241-20261116-220944`、`analytics-v241-menu-20261116-222104`、`analytics-v241-history-20261116-222628`。未修改学生档案、提交、评分、人工校准或客户端更新通道。
