## 2026-11-07

### 2026-11-07 23:18 — 恢复旧版学生端 API 兼容入口（Codex）
- 改动：在公网 apex Caddy 入口新增旧客户端 `/api/*` 兼容分流；仅当请求携带 StudyCheck 专用 `X-Homework-Token` 时转发到 Receiver，避免影响公司官网原有 `/api/*`。同时将 `/api/health` 明确转发到 Receiver。新版 `/studycheck-api/*`、官网及教师端路由保持不变。
- 原因：铭浩反馈仍有部分学生无法连接。排查确认新版客户端正常同步，但旧版客户端仍访问 `/api/*`，此前会落到公司官网 Flask 接口并返回404。
- 文件：修改 `/etc/caddy/conf.d/30-apex-and-studycheck.caddy`；修改前备份 `/srv/studycheck/backups/30-apex-and-studycheck.caddy.before-legacy-api-20261107-231032`。
- 验证：Caddy候选及全量配置验证通过并热重载；`/api/health` 与 `/studycheck-api/api/health` 均返回 Receiver 200；带StudyCheck令牌的旧版 `/api/student-profile` 已进入Receiver并按缺失身份返回预期403；无令牌的公司 `/api/*` 仍由公司后台处理；官网根路径和www均200。中国北京、香港公网探针解析到124.221.116.108、TLS验证通过并取得200；修复后服务器持续收到多名学生的状态、心跳和档案同步200响应。
- 回滚：恢复上述Caddy备份文件到原路径，执行 `caddy validate` 后 `systemctl reload caddy`。

